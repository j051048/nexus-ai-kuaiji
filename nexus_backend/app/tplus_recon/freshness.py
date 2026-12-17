"""OPT03: frozen source scope, stable fingerprints and freshness checks.

Every reconciliation run freezes the exact internal ledger snapshot, the
external source scope/version and a stable ``snapshot_fingerprint``. Sign-off
and the deactivation gate re-read the current ledger, the current opening
binding and the current external source inside the same transaction/lock as
the write, then compare them with the frozen evidence. Stale results are
refused with an actionable rerun hint. Historical runs created before this
freeze existed carry NULL freeze columns and are never backfilled: they simply
cannot be signed off or pass the gate until re-run on current sources. Nothing
here posts vouchers, adjusts balances or invents external receipts.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json

from ..accounting.domain import AccountingError
from ..accounting.invariants import signed_cents_to_money
from ..accounting.service import fingerprint
from ..posting.service import PostingService
from .formats import REPORT_HEADERS

FREEZE_VERSION = 1
RERUN_ACTION = "rerun_recon"
RERUN_ACTION_LABEL = "重新对账"
STALE_CODE = "RECON_STALE"
STALE_NOTE = "请重新对账并独立签认；系统不会自动调账，也不会补造历史指纹"


def _sha256_text(value: str) -> str:
    return hashlib.sha256((value or "").encode("utf-8")).hexdigest()


def _money(cents: int) -> str:
    return signed_cents_to_money(int(cents))


def canonical_json(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _field(row, key):
    try:
        keys = row.keys()
    except AttributeError:
        return row.get(key) if isinstance(row, dict) else None
    if key not in keys:
        return None
    return row[key]


# ----------------------------------------------------------- internal source
def ledger_snapshot_for(conn, book, task):
    """Permission-free re-computation of our ledger snapshot for one task.

    Uses the same binding checks and trial-balance aggregation as
    ``PostingService.trial_balance_in_transaction``; the caller must already
    have checked permissions (signoff/gate callers run inside the write tx).
    """

    posting = PostingService(None)
    as_of = task["scope_date"] if task["frequency"] == "daily" else None
    posting._check_read_date(book, as_of)
    binding = posting._binding(conn, book["id"])
    opening = conn.execute(
        "SELECT * FROM opening_lines WHERE package_version_id=?",
        (binding["package_version_id"],),
    ).fetchall()
    voucher_rows = conn.execute(
        "SELECT l.*,v.voucher_date,v.voucher_no,v.voucher_type FROM voucher_lines l "
        "JOIN vouchers v ON v.id=l.voucher_id WHERE v.book_id=? "
        + ("AND v.voucher_date<=? " if as_of else "")
        + "ORDER BY v.voucher_date,v.voucher_no,l.line_no",
        (book["id"], as_of) if as_of else (book["id"],),
    ).fetchall()
    balance = posting._trial_balance_rows(conn, binding, opening, voucher_rows, book["period"])
    rows = [
        {
            "account_id": row["account_id"],
            "code": row["code"],
            "name": row["name"] or "",
            "opening_cents": int(row["opening_cents"]),
            "debit_cents": int(row["debit_cents"]),
            "credit_cents": int(row["credit_cents"]),
            "closing_cents": int(row["closing_cents"]),
        }
        for row in balance["rows"]
    ]
    meta = {
        "as_of": as_of,
        "ledger_id": binding["ledger_id"],
        "binding_id": binding["id"],
        "package_version_id": binding["package_version_id"],
        "opening_fingerprint": binding["snapshot_fingerprint"],
        "row_count": len(rows),
    }
    return rows, meta


def ledger_snapshot_json(task_id, task_row, rows) -> str:
    return json.dumps(
        {
            "task_id": task_id,
            "scope_key": task_row["scope_key"],
            "source_type": task_row["source_type"],
            "rows": rows,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


# ----------------------------------------------------------- external source
def frozen_opening(conn, firm_id, company_id, book_id):
    batch = conn.execute(
        "SELECT * FROM tplus_opening_batches WHERE firm_id=? AND company_id=? "
        "AND book_id=? AND status='frozen' AND frozen_version IS NOT NULL "
        "ORDER BY updated_at DESC, id DESC",
        (firm_id, company_id, book_id),
    ).fetchone()
    if batch is None:
        raise AccountingError("账套尚未冻结 T+ 期初迁移批次，无法生成期初对账快照", 409)
    version = conn.execute(
        "SELECT * FROM tplus_opening_versions WHERE batch_id=? AND version=?",
        (batch["id"], batch["frozen_version"]),
    ).fetchone()
    if version is None:
        raise AccountingError("冻结的期初迁移版本不存在", 409)
    return batch, version


def opening_source_snapshot(conn, book):
    batch, version = frozen_opening(conn, book["firm_id"], book["company_id"], book["id"])
    account_rows = conn.execute(
        "SELECT external_key, payload_json, row_number FROM tplus_opening_records "
        "WHERE version_id=? AND category='accounts' ORDER BY external_key",
        (version["id"],),
    ).fetchall()
    names = {}
    for record in account_rows:
        try:
            payload = json.loads(record["payload_json"])
        except (TypeError, ValueError):
            continue
        if payload.get("name"):
            names[payload.get("code") or record["external_key"]] = payload["name"]
    records = conn.execute(
        "SELECT external_key, payload_json, row_number FROM tplus_opening_records "
        "WHERE version_id=? AND category='balances' ORDER BY external_key",
        (version["id"],),
    ).fetchall()
    if not records:
        raise AccountingError("冻结的期初迁移批次没有余额记录，无法对账", 409)
    aggregated: dict[str, dict] = {}
    for record in records:
        try:
            payload = json.loads(record["payload_json"])
        except (TypeError, ValueError):
            raise AccountingError("冻结期初余额记录格式无效", 409) from None
        code = str(payload.get("account_code") or "").strip()
        if not code:
            raise AccountingError("冻结期初余额记录缺少科目编码", 409)
        direction = payload.get("direction")
        opening = int(payload.get("opening_cents", 0) or 0)
        signed = opening if direction == "借" else -opening
        entry = aggregated.setdefault(
            code,
            {"code": code, "name": names.get(code, ""), "opening_cents": 0},
        )
        entry["opening_cents"] += signed
    rows = []
    for code in sorted(aggregated):
        entry = aggregated[code]
        if entry["opening_cents"] == 0:
            continue
        rows.append(
            {
                "code": code,
                "name": entry["name"],
                "opening_cents": entry["opening_cents"],
                "debit_cents": 0,
                "credit_cents": 0,
                "closing_cents": entry["opening_cents"],
            }
        )
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\r\n")
    writer.writerow(REPORT_HEADERS)
    for row in rows:
        writer.writerow(
            [
                row["code"],
                row["name"],
                _money(row["opening_cents"]),
                "0.00",
                "0.00",
                _money(row["closing_cents"]),
            ]
        )
    content = "\ufeff" + output.getvalue()
    source_name = f"期初迁移批次 {batch['id']} 版本 {version['version']}"
    meta = {
        "batch_id": batch["id"],
        "batch_version": int(version["version"]),
        "batch_fingerprint": batch["frozen_fingerprint"] or "",
        "version_id": version["id"],
        "version_snapshot_sha256": version["snapshot_sha256"],
        "version_source_fingerprint": version["source_fingerprint"],
    }
    return rows, content, source_name, meta


# ------------------------------------------------------------- freeze build
def build_freeze_document(
    *,
    task,
    book,
    version_no: int,
    source_type: str,
    source_name: str,
    source_sha256: str,
    source_scope_extra: dict,
    internal_meta: dict,
    content_chars: int,
) -> dict:
    source_scope = {
        "task_id": task["id"],
        "book_id": book["id"],
        "firm_id": book["firm_id"],
        "company_id": book["company_id"],
        "frequency": task["frequency"],
        "period": task["period"],
        "scope_key": task["scope_key"],
        "scope_date": task["scope_date"],
        "source_type": source_type,
        "source_name": source_name,
        "source_sha256": source_sha256,
        "content_chars": int(content_chars),
    }
    if source_type == "tplus_report":
        source_scope["external_version"] = int(version_no)
    source_scope.update(source_scope_extra)
    internal_scope = {
        "as_of": internal_meta.get("as_of"),
        "ledger_id": internal_meta["ledger_id"],
        "binding_id": internal_meta["binding_id"],
        "package_version_id": internal_meta["package_version_id"],
        "opening_fingerprint": internal_meta["opening_fingerprint"],
        "row_count": int(internal_meta["row_count"]),
    }
    return {
        "freeze_version": FREEZE_VERSION,
        "source_scope": source_scope,
        "internal_scope": internal_scope,
    }


def freeze_payload(
    document: dict, *, task, book, version_no, source_sha256, ledger_sha256, report_sha256
):
    return {
        "freeze_version": document["freeze_version"],
        "task_id": task["id"],
        "book_id": book["id"],
        "firm_id": book["firm_id"],
        "company_id": book["company_id"],
        "frequency": task["frequency"],
        "period": task["period"],
        "scope_key": task["scope_key"],
        "scope_date": task["scope_date"],
        "source_type": task["source_type"],
        "version_no": int(version_no),
        "source_sha256": source_sha256,
        "ledger_sha256": ledger_sha256,
        "report_sha256": report_sha256,
        "source_scope": document["source_scope"],
        "internal_scope": document["internal_scope"],
    }


def snapshot_fingerprint(document: dict, **kwargs) -> str:
    return fingerprint(freeze_payload(document, **kwargs))


def freeze_view(run) -> dict:
    raw = _field(run, "source_scope_json")
    scope = None
    if raw:
        try:
            scope = json.loads(raw)
        except (TypeError, ValueError):
            scope = None
    freeze_version = _field(run, "freeze_version")
    snap = _field(run, "snapshot_fingerprint")
    return {
        "freeze_version": None if freeze_version is None else int(freeze_version),
        "frozen_at": _field(run, "frozen_at"),
        "snapshot_fingerprint": snap,
        "frozen": bool(freeze_version and snap and scope),
        "source_scope": scope,
    }


# -------------------------------------------------------------- freshness
def _report_payload_from_rows(run, diff_rows) -> dict:
    return {
        "task_id": run["task_id"],
        "scope_key": run["scope_key"],
        "source_type": run["source_type"],
        "our_totals": {
            "opening_cents": int(run["our_total_opening_cents"]),
            "debit_cents": int(run["our_total_debit_cents"]),
            "credit_cents": int(run["our_total_credit_cents"]),
            "closing_cents": int(run["our_total_closing_cents"]),
        },
        "tplus_totals": {
            "opening_cents": int(run["tplus_total_opening_cents"]),
            "debit_cents": int(run["tplus_total_debit_cents"]),
            "credit_cents": int(run["tplus_total_credit_cents"]),
            "closing_cents": int(run["tplus_total_closing_cents"]),
        },
        "account_count": int(run["account_count"]),
        "matched_count": int(run["matched_count"]),
        "differences": [
            {
                "code": item["account_code"],
                "category": item["category"],
                "field_name": item["field_name"],
                "our_cents": None if item["our_cents"] is None else int(item["our_cents"]),
                "tplus_cents": None if item["tplus_cents"] is None else int(item["tplus_cents"]),
                "diff_cents": int(item["diff_cents"]),
                "blocking": bool(item["blocking"]),
                "message": item["message"],
                "trace": json.loads(item["trace_json"] or "[]"),
            }
            for item in sorted(diff_rows, key=lambda row: int(row["line_no"]))
        ],
    }


def evaluate_run_freshness(conn, run, task, book) -> dict:
    """Re-read current data and compare against the run's frozen evidence.

    MUST be called inside the same transaction (and lock) as the write it
    guards. Returns ``fresh`` plus human/actionable reasons; never mutates.
    """

    reasons: list[dict] = []

    def add(code: str, label: str, detail: str = ""):
        reasons.append({"code": code, "label": label, "detail": detail})

    run_id = run["id"]
    base = {
        "action": RERUN_ACTION,
        "action_label": RERUN_ACTION_LABEL,
        "task_id": task["id"],
        "book_id": book["id"],
        "run_id": run_id,
        "scope_key": task["scope_key"],
        "source_type": task["source_type"],
        "freeze_version": _field(run, "freeze_version"),
        "snapshot_fingerprint": _field(run, "snapshot_fingerprint"),
        "note": STALE_NOTE,
    }

    if (
        run["task_id"] != task["id"]
        or run["book_id"] != book["id"]
        or run["firm_id"] != book["firm_id"]
        or run["company_id"] != book["company_id"]
        or run["scope_key"] != task["scope_key"]
        or run["frequency"] != task["frequency"]
        or run["source_type"] != task["source_type"]
        or run["period"] != book["period"]
    ):
        add(
            "scope_mismatch", "对账运行与当前任务/账套/期间范围不一致，须重新对账", "scope mismatch"
        )

    freeze_version = _field(run, "freeze_version")
    snapshot = _field(run, "snapshot_fingerprint")
    raw_scope = _field(run, "source_scope_json")
    frozen_at = _field(run, "frozen_at")
    if not freeze_version or not snapshot or not raw_scope or not frozen_at:
        add(
            "missing_fingerprint",
            "缺少冻结来源范围/指纹（历史记录不得补造），须重新对账后再签认",
            "legacy run without freeze evidence",
        )
        return {**base, "fresh": False, "reasons": reasons}
    if int(freeze_version) != FREEZE_VERSION:
        add("unsupported_freeze_version", "冻结版本不受支持，须重新对账", f"v{freeze_version}")
        return {**base, "fresh": False, "reasons": reasons}
    try:
        document = json.loads(raw_scope)
        if not isinstance(document, dict):
            raise ValueError
        doc_scope = document["source_scope"]
        doc_internal = document["internal_scope"]
        if not isinstance(doc_scope, dict) or not isinstance(doc_internal, dict):
            raise ValueError
        recomputed = fingerprint(
            freeze_payload(
                document,
                task=task,
                book=book,
                version_no=run["version_no"],
                source_sha256=run["source_sha256"],
                ledger_sha256=run["ledger_sha256"],
                report_sha256=run["report_sha256"],
            )
        )
    except (TypeError, ValueError, KeyError):
        add("corrupt_freeze", "冻结范围记录损坏，须重新对账", "invalid source_scope_json")
        return {**base, "fresh": False, "reasons": reasons}
    if recomputed != snapshot:
        add(
            "fingerprint_mismatch",
            "冻结指纹校验失败（记录内容与冻结指纹不一致），须重新对账",
            "snapshot_fingerprint mismatch",
        )

    # integrity of the immutable run record itself
    if _sha256_text(run["source_content"] or "") != run["source_sha256"]:
        add("record_integrity_failed", "来源内容与来源摘要不一致，须重新对账", "source_sha256")
    if _sha256_text(run["ledger_snapshot_json"] or "") != run["ledger_sha256"]:
        add("record_integrity_failed", "账簿快照与快照摘要不一致，须重新对账", "ledger_sha256")
    diff_rows = conn.execute(
        "SELECT * FROM tplus_recon_differences WHERE run_id=? ORDER BY line_no", (run_id,)
    ).fetchall()
    try:
        recomputed_report = fingerprint(_report_payload_from_rows(run, diff_rows))
    except (TypeError, ValueError, KeyError):
        recomputed_report = None
    if recomputed_report != run["report_sha256"]:
        add("report_integrity_failed", "对账结果指纹校验失败，须重新对账", "report_sha256")

    # frozen scope must match the run/task/book it claims to freeze
    expected_scope = {
        "task_id": run["task_id"],
        "book_id": run["book_id"],
        "firm_id": run["firm_id"],
        "company_id": run["company_id"],
        "frequency": run["frequency"],
        "period": run["period"],
        "scope_key": run["scope_key"],
        "scope_date": run["scope_date"],
        "source_type": run["source_type"],
        "source_name": run["source_name"],
        "source_sha256": run["source_sha256"],
        "content_chars": len(run["source_content"] or ""),
    }
    for key, value in expected_scope.items():
        if doc_scope.get(key) != value:
            add(
                "freeze_scope_mismatch",
                "冻结范围与运行记录不一致，须重新对账",
                f"source_scope.{key}",
            )
    if run["source_type"] == "tplus_report":
        if doc_scope.get("external_version") != int(run["version_no"]):
            add(
                "freeze_scope_mismatch",
                "冻结的外部版本与运行版本不一致，须重新对账",
                "external_version",
            )
        if task["latest_run_id"] != run["id"]:
            add(
                "external_source_newer",
                "T+ 报表已上传新版本或任务已重新运行，该结果已过期，须重新对账并签认",
                "task latest run differs",
            )
    if doc_internal.get("as_of") != (task["scope_date"] if task["frequency"] == "daily" else None):
        add(
            "freeze_scope_mismatch",
            "冻结截止日期与当前任务不一致，须重新对账",
            "internal_scope.as_of",
        )

    # current internal ledger (vouchers, reversals, opening binding revision)
    try:
        current_rows, current_meta = ledger_snapshot_for(conn, book, task)
        current_snapshot = ledger_snapshot_json(task["id"], task, current_rows)
    except AccountingError as exc:
        add(
            "internal_ledger_unavailable",
            f"当前账簿无法形成对账快照（{exc.detail}），须处理后再重新对账",
            exc.detail,
        )
    else:
        if current_snapshot != (run["ledger_snapshot_json"] or ""):
            add(
                "internal_ledger_changed",
                "我方账簿在冻结后已发生变化（补记凭证、冲销或期初修订），须重新对账",
                "ledger snapshot differs from frozen snapshot",
            )
        if (
            doc_internal.get("binding_id") != current_meta["binding_id"]
            or doc_internal.get("package_version_id") != current_meta["package_version_id"]
            or doc_internal.get("opening_fingerprint") != current_meta["opening_fingerprint"]
            or doc_internal.get("ledger_id") != current_meta["ledger_id"]
        ):
            add(
                "internal_opening_changed",
                "期初绑定/期初版本在冻结后已发生变化，须重新对账",
                "opening binding differs from frozen internal scope",
            )

    # current external source
    if run["source_type"] == "opening_migration":
        try:
            _rows, current_content, _name, current_external = opening_source_snapshot(conn, book)
        except AccountingError as exc:
            add(
                "external_source_unavailable",
                f"T+ 期初迁移冻结来源不可用（{exc.detail}），须处理后再重新对账",
                exc.detail,
            )
        else:
            if current_content != (run["source_content"] or ""):
                add(
                    "external_source_changed",
                    "T+ 期初迁移来源内容在冻结后已更新，须重新对账并签认",
                    "opening source content differs",
                )
            for key in (
                "batch_id",
                "batch_version",
                "batch_fingerprint",
                "version_id",
                "version_snapshot_sha256",
                "version_source_fingerprint",
            ):
                if doc_scope.get(key) != current_external.get(key):
                    add(
                        "external_source_changed",
                        "T+ 期初迁移来源批次/版本在冻结后已更新，须重新对账并签认",
                        f"source_scope.{key}",
                    )
                    break
            if doc_scope.get("external_version") != current_external["batch_version"]:
                add(
                    "external_source_changed",
                    "T+ 期初迁移来源版本在冻结后已更新，须重新对账并签认",
                    "external_version",
                )

    return {**base, "fresh": not reasons, "reasons": reasons}


def stale_error(state: dict, purpose: str = "signoff") -> AccountingError:
    labels = "；".join(item["label"] for item in state.get("reasons", [])) or "对账来源已变化"
    scope_key = state.get("scope_key") or ""
    if purpose == "signoff":
        detail = (
            f"对账结果已过期，不能签认：{labels}。请通过重新对账入口重新运行对账"
            f"（任务 {scope_key}），差异归零后再由独立复核人签认；{STALE_NOTE}。"
        )
    else:
        detail = (
            f"对账结果已过期，不能作为停用 T+ 记账的依据：{labels}。请通过重新对账入口重新运行对账"
            f"（任务 {scope_key}）并由独立复核人签认后再切换；{STALE_NOTE}。"
        )
    error = AccountingError(detail, 409)
    error.code = STALE_CODE
    error.details = {
        "code": STALE_CODE,
        "purpose": purpose,
        "action": RERUN_ACTION,
        "action_label": RERUN_ACTION_LABEL,
        "task_id": state.get("task_id"),
        "book_id": state.get("book_id"),
        "run_id": state.get("run_id"),
        "scope_key": scope_key,
        "source_type": state.get("source_type"),
        "reasons": state.get("reasons", []),
        "message": detail,
        "note": STALE_NOTE,
    }
    return error


__all__ = [
    "FREEZE_VERSION",
    "RERUN_ACTION",
    "RERUN_ACTION_LABEL",
    "STALE_CODE",
    "STALE_NOTE",
    "build_freeze_document",
    "canonical_json",
    "evaluate_run_freshness",
    "freeze_payload",
    "freeze_view",
    "frozen_opening",
    "ledger_snapshot_for",
    "ledger_snapshot_json",
    "opening_source_snapshot",
    "snapshot_fingerprint",
    "stale_error",
]
