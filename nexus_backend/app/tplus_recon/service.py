"""D5 read-only T+ vs our books dual-run reconciliation.

Daily / monthly reconciliation tasks compare our ledger trial balance with a
T+ trial-balance report (standard CSV template) or the frozen opening migration
snapshot, classifying per-account per-cent differences (missing / extra /
opening / debit / credit / closing / name) with voucher and opening-line trace.
Runs are immutable and append-only; differences are never flattened or adjusted
automatically. A zero-difference latest run may be signed off only by an
independent reviewer, and the deactivation gate blocks switching ledger
authority back to ``ours`` while differences remain or sign-off is missing.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
from datetime import date
from uuid import uuid4

from ..accounting.access import AccessControl
from ..accounting.domain import AccountingError
from ..accounting.invariants import signed_cents_to_money
from ..accounting.queries import page_bounds
from ..accounting.service import fingerprint, now
from ..posting.service import PostingService
from .formats import (
    DIFF_CATEGORY_LABELS,
    DIFF_CATEGORY_ORDER,
    DIFF_REPORT_HEADERS,
    FREQUENCIES,
    FREQUENCY_LABELS,
    REPORT_HEADERS,
    REPORT_SAMPLE,
    SOURCE_TYPE_LABELS,
    SOURCE_TYPES,
    TASK_STATUS_LABELS,
    build_diff_report_csv,
    diff_trace_summary,
    field_label,
    parse_tplus_report,
)
from .gate import deactivation_gate
from .models import BOUNDARY_NOTE, SIGN_INDEPENDENCE_NOTE

FIELD_LABELS = {
    "opening": "期初余额",
    "debit": "借方发生额",
    "credit": "贷方发生额",
    "closing": "期末余额",
    "name": "科目名称",
}
_FIELD_CATEGORY = {
    "opening": "opening_diff",
    "debit": "debit_diff",
    "credit": "credit_diff",
    "closing": "closing_diff",
}
_RUN_STATUS_LABELS = {"balanced": "差异归零", "diff": "存在差异"}


def _sha256_text(value: str) -> str:
    return hashlib.sha256((value or "").encode("utf-8")).hexdigest()


def _money(cents: int) -> str:
    return signed_cents_to_money(int(cents))


class TplusReconService:
    def __init__(self, db):
        self.db = db
        self.access = AccessControl()
        self.posting = PostingService(db)

    # --------------------------------------------------------------- helpers
    @staticmethod
    def _user_name(conn, user_id):
        if not user_id:
            return None
        row = conn.execute("SELECT name FROM users WHERE id=?", (user_id,)).fetchone()
        return row["name"] if row else None

    def _audit(self, conn, actor, book_id, action, object_id, details):
        conn.execute(
            "INSERT INTO audit_events(firm_id,book_id,user_id,action,object_id,details,created_at) "
            "VALUES(?,?,?,?,?,?,?)",
            (
                actor.firm_id,
                book_id,
                actor.user_id,
                action,
                object_id,
                json.dumps(details, ensure_ascii=False, sort_keys=True),
                now(),
            ),
        )

    def _event(self, conn, actor, company_id, book_id, task_id, run_id, action, details):
        conn.execute(
            "INSERT INTO tplus_recon_events"
            "(id,firm_id,company_id,book_id,task_id,run_id,actor_id,action,details_json,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                uuid4().hex,
                actor.firm_id,
                company_id,
                book_id,
                task_id,
                run_id,
                actor.user_id,
                action,
                json.dumps(details, ensure_ascii=False, sort_keys=True),
                now(),
            ),
        )

    def _library(self):
        return {
            "frequencies": list(FREQUENCIES),
            "frequency_labels": FREQUENCY_LABELS,
            "source_types": list(SOURCE_TYPES),
            "source_type_labels": SOURCE_TYPE_LABELS,
            "task_status_labels": TASK_STATUS_LABELS,
            "diff_category_labels": DIFF_CATEGORY_LABELS,
            "diff_category_order": list(DIFF_CATEGORY_ORDER),
            "report_headers": REPORT_HEADERS,
            "report_sample": REPORT_SAMPLE,
            "diff_report_headers": DIFF_REPORT_HEADERS,
            "field_labels": FIELD_LABELS,
        }

    # ------------------------------------------------------------ task views
    def _task_view(self, conn, row):
        return {
            "id": row["id"],
            "firm_id": row["firm_id"],
            "company_id": row["company_id"],
            "book_id": row["book_id"],
            "frequency": row["frequency"],
            "frequency_label": FREQUENCY_LABELS.get(row["frequency"], row["frequency"]),
            "period": row["period"],
            "scope_key": row["scope_key"],
            "scope_date": row["scope_date"],
            "scope_label": (
                f"{row['period']} 月度"
                if row["frequency"] == "monthly"
                else f"{row['scope_date']} 日"
            ),
            "source_type": row["source_type"],
            "source_label": SOURCE_TYPE_LABELS.get(row["source_type"], row["source_type"]),
            "status": row["status"],
            "status_label": TASK_STATUS_LABELS.get(row["status"], row["status"]),
            "latest_run_id": row["latest_run_id"],
            "latest_run_sha256": row["latest_run_sha256"],
            "latest_diff_count": int(row["latest_diff_count"]),
            "latest_balanced": bool(row["latest_balanced"]),
            "signed_run_id": row["signed_run_id"],
            "signed_by": row["signed_by"],
            "signed_by_name": self._user_name(conn, row["signed_by"]),
            "signed_at": row["signed_at"],
            "version": int(row["version"]),
            "created_by": row["created_by"],
            "created_by_name": self._user_name(conn, row["created_by"]),
            "created_at": row["created_at"],
            "updated_by": row["updated_by"],
            "updated_by_name": self._user_name(conn, row["updated_by"]),
            "updated_at": row["updated_at"],
        }

    def _signoff_view(self, conn, row):
        if row is None:
            return None
        return {
            "id": row["id"],
            "run_id": row["run_id"],
            "task_id": row["task_id"],
            "run_sha256": row["run_sha256"],
            "diff_count_at_signoff": int(row["diff_count_at_signoff"]),
            "signed_by": row["signed_by"],
            "signed_by_name": self._user_name(conn, row["signed_by"]),
            "signed_at": row["signed_at"],
            "note": row["note"],
            "signature_sha256": row["signature_sha256"],
            "created_at": row["created_at"],
        }

    def _difference_view(self, row):
        trace = json.loads(row["trace_json"] or "[]")
        return {
            "id": row["id"],
            "line_no": int(row["line_no"]),
            "account_code": row["account_code"],
            "our_account_name": row["our_account_name"],
            "tplus_account_name": row["tplus_account_name"],
            "category": row["category"],
            "category_label": DIFF_CATEGORY_LABELS.get(row["category"], row["category"]),
            "field_name": row["field_name"],
            "field_label": field_label(row["field_name"] or ""),
            "our_cents": None if row["our_cents"] is None else int(row["our_cents"]),
            "tplus_cents": None if row["tplus_cents"] is None else int(row["tplus_cents"]),
            "diff_cents": int(row["diff_cents"]),
            "blocking": bool(row["blocking"]),
            "message": row["message"],
            "trace": trace,
            "trace_summary": diff_trace_summary(trace),
        }

    def _run_view(self, conn, row):
        signoff = conn.execute(
            "SELECT * FROM tplus_recon_signoffs WHERE run_id=? AND firm_id=? AND company_id=?",
            (row["id"], row["firm_id"], row["company_id"]),
        ).fetchone()
        return {
            "id": row["id"],
            "task_id": row["task_id"],
            "firm_id": row["firm_id"],
            "company_id": row["company_id"],
            "book_id": row["book_id"],
            "frequency": row["frequency"],
            "frequency_label": FREQUENCY_LABELS.get(row["frequency"], row["frequency"]),
            "period": row["period"],
            "scope_key": row["scope_key"],
            "scope_date": row["scope_date"],
            "source_type": row["source_type"],
            "source_label": SOURCE_TYPE_LABELS.get(row["source_type"], row["source_type"]),
            "version_no": int(row["version_no"]),
            "idempotency_key": row["idempotency_key"],
            "source_name": row["source_name"],
            "source_sha256": row["source_sha256"],
            "ledger_sha256": row["ledger_sha256"],
            "report_sha256": row["report_sha256"],
            "our_totals": {
                "opening_cents": int(row["our_total_opening_cents"]),
                "debit_cents": int(row["our_total_debit_cents"]),
                "credit_cents": int(row["our_total_credit_cents"]),
                "closing_cents": int(row["our_total_closing_cents"]),
            },
            "tplus_totals": {
                "opening_cents": int(row["tplus_total_opening_cents"]),
                "debit_cents": int(row["tplus_total_debit_cents"]),
                "credit_cents": int(row["tplus_total_credit_cents"]),
                "closing_cents": int(row["tplus_total_closing_cents"]),
            },
            "account_count": int(row["account_count"]),
            "matched_count": int(row["matched_count"]),
            "diff_count": int(row["diff_count"]),
            "blocking_diff_count": int(row["blocking_diff_count"]),
            "status": row["status"],
            "status_label": _RUN_STATUS_LABELS.get(row["status"], row["status"]),
            "note": row["note"],
            "created_by": row["created_by"],
            "created_by_name": self._user_name(conn, row["created_by"]),
            "created_at": row["created_at"],
            "signoff": self._signoff_view(conn, signoff),
        }

    def _task_detail(self, conn, row):
        runs = conn.execute(
            "SELECT * FROM tplus_recon_runs WHERE task_id=? ORDER BY version_no DESC",
            (row["id"],),
        ).fetchall()
        signoff = conn.execute(
            "SELECT * FROM tplus_recon_signoffs WHERE task_id=? ORDER BY signed_at DESC",
            (row["id"],),
        ).fetchone()
        view = self._task_view(conn, row)
        view["runs"] = [self._run_summary(conn, run) for run in runs]
        view["latest_run"] = self._run_detail(conn, runs[0]) if runs else None
        view["signoff"] = self._signoff_view(conn, signoff)
        return view

    def _run_summary(self, conn, row):
        view = self._run_view(conn, row)
        return view

    def _run_detail(self, conn, row):
        view = self._run_view(conn, row)
        differences = conn.execute(
            "SELECT * FROM tplus_recon_differences WHERE run_id=? ORDER BY line_no",
            (row["id"],),
        ).fetchall()
        view["differences"] = [self._difference_view(item) for item in differences]
        return view

    # ---------------------------------------------------------- source input
    @staticmethod
    def _frozen_opening(conn, firm_id, company_id, book_id):
        batch = conn.execute(
            "SELECT * FROM tplus_opening_batches WHERE firm_id=? AND company_id=? "
            "AND book_id=? AND status='frozen' AND frozen_version IS NOT NULL "
            "ORDER BY updated_at DESC, id DESC",
            (firm_id, company_id, book_id),
        ).fetchone()
        if batch is None:
            raise AccountingError(
                "账套尚未冻结 T+ 期初迁移批次，无法生成期初对账快照", 409
            )
        version = conn.execute(
            "SELECT * FROM tplus_opening_versions WHERE batch_id=? AND version=?",
            (batch["id"], batch["frozen_version"]),
        ).fetchone()
        if version is None:
            raise AccountingError("冻结的期初迁移版本不存在", 409)
        return batch, version

    def _opening_snapshot(self, conn, book):
        batch, version = self._frozen_opening(
            conn, book["firm_id"], book["company_id"], book["id"]
        )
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
        return rows, content, source_name

    def _parse_source(self, conn, book, task, source_content, source_name):
        if task["source_type"] == "tplus_report":
            content = source_content or ""
            if not content.strip():
                raise AccountingError("T+ 对账报表内容不能为空", 422)
            if len(content) > 4_000_000:
                raise AccountingError("T+ 对账报表内容超过 4,000,000 字符上限", 422)
            rows = parse_tplus_report(content)
            name = (source_name or "").strip() or f"tplus-report-{task['scope_key']}.csv"
            return rows, content, name
        if source_content is not None and source_content != "":
            raise AccountingError(
                "期初迁移对账来源固定取冻结的期初迁移快照，无需上传对账内容", 422
            )
        rows, content, name = self._opening_snapshot(conn, book)
        return rows, content, (source_name or "").strip() or name

    # ------------------------------------------------------------- comparing
    @staticmethod
    def _filter_rows(rows, source_type):
        result = []
        for row in rows:
            if source_type == "opening_migration":
                if int(row["opening_cents"]) == 0:
                    continue
            else:
                if (
                    int(row["opening_cents"]) == 0
                    and int(row["debit_cents"]) == 0
                    and int(row["credit_cents"]) == 0
                    and int(row["closing_cents"]) == 0
                ):
                    continue
            result.append(row)
        return result

    def _trace_for_account(self, conn, book, code, account_id, scope_date):
        trace: list[dict] = []
        if account_id:
            date_clause = " AND v.voucher_date<=?" if scope_date else ""
            params = [book["firm_id"], book["company_id"], book["id"], account_id]
            if scope_date:
                params.append(scope_date)
            rows = conn.execute(
                "SELECT v.id AS voucher_id, v.voucher_no, v.voucher_type, v.voucher_date, "
                "l.line_no, l.debit_cents, l.credit_cents, l.code_snapshot, l.name_snapshot "
                "FROM voucher_lines l JOIN vouchers v ON v.id=l.voucher_id "
                "WHERE v.firm_id=? AND v.company_id=? AND v.book_id=? AND l.account_id=?"
                + date_clause
                + " ORDER BY v.voucher_date, v.voucher_type, v.voucher_no, l.line_no LIMIT 80",
                tuple(params),
            ).fetchall()
            grouped: dict[str, dict] = {}
            order: list[str] = []
            for row in rows:
                item = grouped.get(row["voucher_id"])
                if item is None:
                    item = {
                        "type": "voucher",
                        "voucher_id": row["voucher_id"],
                        "voucher_type": row["voucher_type"],
                        "voucher_no": int(row["voucher_no"]),
                        "voucher_date": row["voucher_date"],
                        "debit_cents": 0,
                        "credit_cents": 0,
                        "line_count": 0,
                    }
                    grouped[row["voucher_id"]] = item
                    order.append(row["voucher_id"])
                item["debit_cents"] += int(row["debit_cents"])
                item["credit_cents"] += int(row["credit_cents"])
                item["line_count"] += 1
            trace.extend(grouped[voucher_id] for voucher_id in order[:40])
            try:
                binding = self.posting._binding(conn, book["id"])
            except AccountingError:
                binding = None
            if binding is not None:
                opening_rows = conn.execute(
                    "SELECT line_no, opening_cents FROM opening_lines "
                    "WHERE package_version_id=? AND account_id=? ORDER BY line_no LIMIT 20",
                    (binding["package_version_id"], account_id),
                ).fetchall()
                for row in opening_rows:
                    trace.append(
                        {
                            "type": "opening_line",
                            "line_no": int(row["line_no"]),
                            "opening_cents": int(row["opening_cents"]),
                        }
                    )
        return trace

    def _compare(
        self,
        conn,
        book,
        task,
        ours_rows,
        tplus_rows,
        scope_date,
    ):
        source_type = task["source_type"]
        ours_rows = self._filter_rows(ours_rows, source_type)
        tplus_rows = self._filter_rows(tplus_rows, source_type)
        ours = {row["code"]: row for row in ours_rows}
        tplus = {row["code"]: row for row in tplus_rows}
        codes = sorted(set(ours) | set(tplus))
        differences: list[dict] = []
        matched = 0
        fields = (
            ("opening", "opening_cents")
            if source_type == "opening_migration"
            else None
        )

        def add(
            code,
            category,
            field_name,
            our_cents,
            tplus_cents,
            diff_cents,
            blocking,
            message,
            trace,
            our_account_name="",
            tplus_account_name="",
        ):
            differences.append(
                {
                    "account_code": code,
                    "our_account_name": our_account_name,
                    "tplus_account_name": tplus_account_name,
                    "category": category,
                    "field_name": field_name,
                    "our_cents": our_cents,
                    "tplus_cents": tplus_cents,
                    "diff_cents": diff_cents,
                    "blocking": blocking,
                    "message": message,
                    "trace": trace,
                }
            )

        for code in codes:
            our = ours.get(code)
            other = tplus.get(code)
            if our is None:
                trace: list[dict] = []
                add(
                    code,
                    "extra_in_tplus",
                    "",
                    None,
                    int(other["closing_cents"]),
                    -int(other["closing_cents"]),
                    True,
                    f"科目 {code} {other['name']} T+ 有、我方无（T+ 期末余额 "
                    f"{_money(int(other['closing_cents']))} 元）",
                    trace,
                    tplus_account_name=other["name"],
                )
                continue
            if other is None:
                trace = self._trace_for_account(
                    conn, book, code, our.get("account_id"), scope_date
                )
                add(
                    code,
                    "missing_in_tplus",
                    "",
                    int(our["closing_cents"]),
                    None,
                    int(our["closing_cents"]),
                    True,
                    f"科目 {code} {our['name']} 我方有、T+ 无（我方期末余额 "
                    f"{_money(int(our['closing_cents']))} 元）",
                    trace,
                    our_account_name=our["name"],
                )
                continue
            trace = None
            row_clean = True
            if fields is not None:
                for field_name, key in fields:
                    if int(our[key]) != int(other[key]):
                        row_clean = False
                        trace = self._trace_for_account(
                            conn, book, code, our.get("account_id"), scope_date
                        )
                        diff = int(our[key]) - int(other[key])
                        add(
                            code,
                            _FIELD_CATEGORY[field_name],
                            field_name,
                            int(our[key]),
                            int(other[key]),
                            diff,
                            True,
                            f"科目 {code} {our['name']} {FIELD_LABELS[field_name]}差异：我方 "
                            f"{_money(int(our[key]))} 元，T+ {_money(int(other[key]))} 元，差额 "
                            f"{_money(diff)} 元",
                            trace,
                            our_account_name=our["name"],
                            tplus_account_name=other["name"],
                        )
            else:
                for field_name in ("opening", "debit", "credit", "closing"):
                    key = f"{field_name}_cents"
                    if int(our[key]) != int(other[key]):
                        row_clean = False
                        trace = self._trace_for_account(
                            conn, book, code, our.get("account_id"), scope_date
                        )
                        diff = int(our[key]) - int(other[key])
                        add(
                            code,
                            _FIELD_CATEGORY[field_name],
                            field_name,
                            int(our[key]),
                            int(other[key]),
                            diff,
                            True,
                            f"科目 {code} {our['name']} {FIELD_LABELS[field_name]}差异：我方 "
                            f"{_money(int(our[key]))} 元，T+ {_money(int(other[key]))} 元，差额 "
                            f"{_money(diff)} 元",
                            trace,
                            our_account_name=our["name"],
                            tplus_account_name=other["name"],
                        )
            our_name = (our.get("name") or "").strip()
            tplus_name = (other.get("name") or "").strip()
            if tplus_name and our_name != tplus_name:
                row_clean = False
                add(
                    code,
                    "name_diff",
                    "name",
                    None,
                    None,
                    0,
                    False,
                    f"科目 {code} 名称不一致：我方 {our_name or '（空）'}，T+ {tplus_name}",
                    trace if trace is not None else [],
                    our_account_name=our_name,
                    tplus_account_name=tplus_name,
                )
            if row_clean:
                matched += 1
        differences.sort(
            key=lambda item: (
                item["account_code"],
                DIFF_CATEGORY_ORDER.index(item["category"])
                if item["category"] in DIFF_CATEGORY_ORDER
                else 99,
                item["field_name"],
            )
        )
        for index, item in enumerate(differences, start=1):
            item["line_no"] = index

        def totals(rows):
            return {
                "opening_cents": sum(int(r["opening_cents"]) for r in rows),
                "debit_cents": sum(int(r["debit_cents"]) for r in rows),
                "credit_cents": sum(int(r["credit_cents"]) for r in rows),
                "closing_cents": sum(int(r["closing_cents"]) for r in rows),
            }

        return {
            "differences": differences,
            "account_count": len(codes),
            "matched_count": matched,
            "our_totals": totals(ours_rows),
            "tplus_totals": totals(tplus_rows),
            "ours_rows": ours_rows,
            "tplus_rows": tplus_rows,
        }

    # --------------------------------------------------------------- creation
    def create_task(self, actor, payload):
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, payload.book_id, "edit")
        with self.db.transaction(
            write=True, actor=actor, company_id=book["company_id"], write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, payload.book_id, "edit")
            period = book["period"]
            if payload.frequency == "monthly":
                if payload.scope_date not in (None, ""):
                    raise AccountingError("月度对账任务不接受 scope_date", 422)
                scope_key = period
                scope_date = None
            else:
                raw = (payload.scope_date or "").strip()
                try:
                    valid = (
                        bool(raw)
                        and date.fromisoformat(raw).isoformat() == raw
                        and raw[:7] == period
                    )
                except ValueError:
                    valid = False
                if not valid:
                    raise AccountingError(
                        f"日核对须提供当前会计期间 {period} 内的有效日期（YYYY-MM-DD）", 422
                    )
                scope_key = raw
                scope_date = raw
            existing = conn.execute(
                "SELECT id FROM tplus_recon_tasks WHERE book_id=? AND frequency=? AND period=? "
                "AND scope_key=? AND source_type=?",
                (payload.book_id, payload.frequency, period, scope_key, payload.source_type),
            ).fetchone()
            if existing is not None:
                raise AccountingError("该范围与来源的对账任务已存在", 409)
            task_id = uuid4().hex
            stamp = now()
            conn.execute(
                "INSERT INTO tplus_recon_tasks"
                "(id,firm_id,company_id,book_id,frequency,period,scope_key,scope_date,source_type,"
                "status,version,created_by,created_at,updated_by,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    task_id,
                    actor.firm_id,
                    book["company_id"],
                    book["id"],
                    payload.frequency,
                    period,
                    scope_key,
                    scope_date,
                    payload.source_type,
                    "pending",
                    1,
                    actor.user_id,
                    stamp,
                    actor.user_id,
                    stamp,
                ),
            )
            self._event(
                conn,
                actor,
                book["company_id"],
                book["id"],
                task_id,
                None,
                "task_created",
                {
                    "frequency": payload.frequency,
                    "period": period,
                    "scope_key": scope_key,
                    "source_type": payload.source_type,
                    "note": payload.note,
                },
            )
            self._audit(
                conn,
                actor,
                book["id"],
                "tplus_recon.task_created",
                task_id,
                {
                    "frequency": payload.frequency,
                    "scope_key": scope_key,
                    "source_type": payload.source_type,
                },
            )
            row = conn.execute(
                "SELECT * FROM tplus_recon_tasks WHERE id=?", (task_id,)
            ).fetchone()
            return self._task_detail(conn, row)

    def list_tasks(
        self,
        actor,
        book_id,
        frequency=None,
        source_type=None,
        status=None,
        limit=50,
        offset=0,
    ):
        page_bounds(limit, offset)
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            clauses = ["firm_id=?", "company_id=?", "book_id=?"]
            params: list = [actor.firm_id, book["company_id"], book_id]
            if frequency:
                clauses.append("frequency=?")
                params.append(frequency)
            if source_type:
                clauses.append("source_type=?")
                params.append(source_type)
            if status:
                clauses.append("status=?")
                params.append(status)
            where = " AND ".join(clauses)
            total = int(
                conn.execute(
                    f"SELECT COUNT(*) FROM tplus_recon_tasks WHERE {where}", tuple(params)
                ).fetchone()[0]
            )
            rows = conn.execute(
                f"SELECT * FROM tplus_recon_tasks WHERE {where} "
                "ORDER BY frequency, scope_key DESC, source_type, id LIMIT ? OFFSET ?",
                tuple(params) + (limit, offset),
            ).fetchall()
            return {
                "book_id": book_id,
                "book_name": book["name"],
                "period": book["period"],
                "total": total,
                "limit": limit,
                "offset": offset,
                "tasks": [self._task_view(conn, row) for row in rows],
            }

    def get_task(self, actor, task_id):
        with self.db.transaction(actor=actor) as conn:
            row = conn.execute(
                "SELECT * FROM tplus_recon_tasks WHERE id=?", (task_id,)
            ).fetchone()
            if row is None:
                raise AccountingError("对账任务不存在或无权访问", 404)
            self.access.book(conn, actor, row["book_id"], "read")
            return self._task_detail(conn, row)

    # ------------------------------------------------------------------- run
    def _ledger_snapshot(self, conn, actor, book, task):
        as_of = task["scope_date"] if task["frequency"] == "daily" else None
        balance = self.posting.trial_balance_in_transaction(conn, actor, book["id"], as_of)
        rows = []
        for row in balance["rows"]:
            rows.append(
                {
                    "account_id": row["account_id"],
                    "code": row["code"],
                    "name": row["name"] or "",
                    "opening_cents": int(row["opening_cents"]),
                    "debit_cents": int(row["debit_cents"]),
                    "credit_cents": int(row["credit_cents"]),
                    "closing_cents": int(row["closing_cents"]),
                }
            )
        return rows

    def create_run(self, actor, task_id, payload):
        with self.db.transaction(actor=actor) as conn:
            task_row = conn.execute(
                "SELECT * FROM tplus_recon_tasks WHERE id=?", (task_id,)
            ).fetchone()
            if task_row is None:
                raise AccountingError("对账任务不存在或无权访问", 404)
            book = self._book_for_task(conn, actor, task_row, "edit")
        with self.db.transaction(
            write=True, actor=actor, company_id=book["company_id"], write_scope="company"
        ) as conn:
            task_row = conn.execute(
                "SELECT * FROM tplus_recon_tasks WHERE id=?", (task_id,)
            ).fetchone()
            book = self.access.book(conn, actor, task_row["book_id"], "edit")
            tplus_rows, content, source_name = self._parse_source(
                conn, book, task_row, payload.source_content, payload.source_name
            )
            source_sha = _sha256_text(content)
            existing = conn.execute(
                "SELECT * FROM tplus_recon_runs WHERE task_id=? AND idempotency_key=?",
                (task_id, payload.idempotency_key),
            ).fetchone()
            our_source_rows = self._ledger_snapshot(conn, actor, book, task_row)
            ledger_snapshot = json.dumps(
                {"task_id": task_id, "scope_key": task_row["scope_key"],
                 "source_type": task_row["source_type"], "rows": our_source_rows},
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
            if len(ledger_snapshot) > 4_000_000:
                raise AccountingError("我方账簿对账快照超过大小上限", 409)
            ledger_sha = _sha256_text(ledger_snapshot)
            if existing is not None:
                if (
                    existing["source_sha256"] == source_sha
                    and existing["ledger_sha256"] == ledger_sha
                ):
                    detail = self._run_detail(conn, existing)
                    detail["idempotent_replay"] = True
                    return detail
                raise AccountingError(
                    "幂等键已用于其他对账内容，请使用新的幂等键", 409
                )
            if payload.expected_version != int(task_row["version"]):
                raise AccountingError("对账任务已被更新，请刷新后重试", 409)
            compared = self._compare(
                conn,
                book,
                task_row,
                our_source_rows,
                tplus_rows,
                task_row["scope_date"],
            )
            differences = compared["differences"]
            diff_count = len(differences)
            blocking_count = sum(1 for item in differences if item["blocking"])
            status = "diff" if diff_count else "balanced"
            report_payload = {
                "task_id": task_id,
                "scope_key": task_row["scope_key"],
                "source_type": task_row["source_type"],
                "our_totals": compared["our_totals"],
                "tplus_totals": compared["tplus_totals"],
                "account_count": compared["account_count"],
                "matched_count": compared["matched_count"],
                "differences": [
                    {
                        "code": item["account_code"],
                        "category": item["category"],
                        "field_name": item["field_name"],
                        "our_cents": item["our_cents"],
                        "tplus_cents": item["tplus_cents"],
                        "diff_cents": item["diff_cents"],
                        "blocking": item["blocking"],
                        "message": item["message"],
                        "trace": item["trace"],
                    }
                    for item in differences
                ],
            }
            report_sha = fingerprint(report_payload)
            version_no = int(
                conn.execute(
                    "SELECT COALESCE(MAX(version_no), 0) + 1 FROM tplus_recon_runs "
                    "WHERE task_id=?",
                    (task_id,),
                ).fetchone()[0]
            )
            run_id = uuid4().hex
            stamp = now()
            conn.execute(
                "INSERT INTO tplus_recon_runs"
                "(id,task_id,firm_id,company_id,book_id,frequency,period,scope_key,scope_date,"
                "source_type,version_no,idempotency_key,source_name,source_sha256,source_content,"
                "ledger_sha256,ledger_snapshot_json,report_sha256,"
                "our_total_opening_cents,our_total_debit_cents,our_total_credit_cents,"
                "our_total_closing_cents,tplus_total_opening_cents,tplus_total_debit_cents,"
                "tplus_total_credit_cents,tplus_total_closing_cents,"
                "account_count,matched_count,diff_count,blocking_diff_count,status,note,"
                "created_by,created_at) VALUES "
                "(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    run_id,
                    task_id,
                    actor.firm_id,
                    book["company_id"],
                    book["id"],
                    task_row["frequency"],
                    task_row["period"],
                    task_row["scope_key"],
                    task_row["scope_date"],
                    task_row["source_type"],
                    version_no,
                    payload.idempotency_key,
                    source_name,
                    source_sha,
                    content,
                    ledger_sha,
                    ledger_snapshot,
                    report_sha,
                    compared["our_totals"]["opening_cents"],
                    compared["our_totals"]["debit_cents"],
                    compared["our_totals"]["credit_cents"],
                    compared["our_totals"]["closing_cents"],
                    compared["tplus_totals"]["opening_cents"],
                    compared["tplus_totals"]["debit_cents"],
                    compared["tplus_totals"]["credit_cents"],
                    compared["tplus_totals"]["closing_cents"],
                    compared["account_count"],
                    compared["matched_count"],
                    diff_count,
                    blocking_count,
                    status,
                    payload.note,
                    actor.user_id,
                    stamp,
                ),
            )
            for item in differences:
                conn.execute(
                    "INSERT INTO tplus_recon_differences"
                    "(id,run_id,task_id,firm_id,company_id,book_id,line_no,account_code,"
                    "our_account_name,tplus_account_name,category,field_name,our_cents,tplus_cents,"
                    "diff_cents,blocking,message,trace_json,created_at) VALUES "
                    "(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        uuid4().hex,
                        run_id,
                        task_id,
                        actor.firm_id,
                        book["company_id"],
                        book["id"],
                        item["line_no"],
                        item["account_code"],
                        (item.get("our_account_name") or ""),
                        (item.get("tplus_account_name") or ""),
                        item["category"],
                        item["field_name"],
                        item["our_cents"],
                        item["tplus_cents"],
                        item["diff_cents"],
                        1 if item["blocking"] else 0,
                        item["message"],
                        json.dumps(item["trace"], ensure_ascii=False, separators=(",", ":")),
                        stamp,
                    ),
                )
            new_version = int(task_row["version"]) + 1
            conn.execute(
                "UPDATE tplus_recon_tasks SET status=?, latest_run_id=?, latest_run_sha256=?, "
                "latest_diff_count=?, latest_balanced=?, signed_run_id=NULL, signed_by=NULL, "
                "signed_at=NULL, version=?, updated_by=?, updated_at=? WHERE id=? AND version=?",
                (
                    status,
                    run_id,
                    report_sha,
                    diff_count,
                    1 if diff_count == 0 else 0,
                    new_version,
                    actor.user_id,
                    stamp,
                    task_id,
                    int(task_row["version"]),
                ),
            )
            fresh = conn.execute(
                "SELECT * FROM tplus_recon_tasks WHERE id=?", (task_id,)
            ).fetchone()
            if fresh is None or int(fresh["version"]) != new_version:
                raise AccountingError("对账任务已被更新，请刷新后重试", 409)
            self._event(
                conn,
                actor,
                book["company_id"],
                book["id"],
                task_id,
                run_id,
                "run_created",
                {
                    "version_no": version_no,
                    "status": status,
                    "diff_count": diff_count,
                    "blocking_diff_count": blocking_count,
                    "source_type": task_row["source_type"],
                    "idempotency_key": payload.idempotency_key,
                    "report_sha256": report_sha,
                },
            )
            self._audit(
                conn,
                actor,
                book["id"],
                "tplus_recon.run_created",
                run_id,
                {
                    "task_id": task_id,
                    "version_no": version_no,
                    "status": status,
                    "diff_count": diff_count,
                    "blocking_diff_count": blocking_count,
                    "report_sha256": report_sha,
                },
            )
            run_row = conn.execute(
                "SELECT * FROM tplus_recon_runs WHERE id=?", (run_id,)
            ).fetchone()
            detail = self._run_detail(conn, run_row)
            detail["idempotent_replay"] = False
            return detail

    def _book_for_task(self, conn, actor, task_row, capability):
        return self.access.book(conn, actor, task_row["book_id"], capability)

    def list_runs(self, actor, task_id, limit=20, offset=0):
        page_bounds(limit, offset)
        with self.db.transaction(actor=actor) as conn:
            task_row = conn.execute(
                "SELECT * FROM tplus_recon_tasks WHERE id=?", (task_id,)
            ).fetchone()
            if task_row is None:
                raise AccountingError("对账任务不存在或无权访问", 404)
            self.access.book(conn, actor, task_row["book_id"], "read")
            total = int(
                conn.execute(
                    "SELECT COUNT(*) FROM tplus_recon_runs WHERE task_id=?", (task_id,)
                ).fetchone()[0]
            )
            rows = conn.execute(
                "SELECT * FROM tplus_recon_runs WHERE task_id=? "
                "ORDER BY version_no DESC LIMIT ? OFFSET ?",
                (task_id, limit, offset),
            ).fetchall()
            return {
                "task_id": task_id,
                "total": total,
                "limit": limit,
                "offset": offset,
                "runs": [self._run_summary(conn, row) for row in rows],
            }

    def get_run(self, actor, run_id):
        with self.db.transaction(actor=actor) as conn:
            row = conn.execute(
                "SELECT * FROM tplus_recon_runs WHERE id=?", (run_id,)
            ).fetchone()
            if row is None:
                raise AccountingError("对账运行不存在或无权访问", 404)
            self.access.book(conn, actor, row["book_id"], "read")
            return self._run_detail(conn, row)

    def differences_csv(self, actor, run_id):
        with self.db.transaction(actor=actor) as conn:
            row = conn.execute(
                "SELECT * FROM tplus_recon_runs WHERE id=?", (run_id,)
            ).fetchone()
            if row is None:
                raise AccountingError("对账运行不存在或无权访问", 404)
            book = self.access.book(conn, actor, row["book_id"], "read")
            differences = conn.execute(
                "SELECT * FROM tplus_recon_differences WHERE run_id=? ORDER BY line_no",
                (run_id,),
            ).fetchall()
            content = build_diff_report_csv(
                dict(row), [self._difference_view(item) for item in differences]
            )
            filename = f"tplus-recon-{book['name']}-{row['scope_key']}-v{row['version_no']}.csv"
            filename = filename.replace("/", "_").replace("\\", "_")
            return {
                "content": content,
                "media_type": "text/csv; charset=utf-8",
                "filename": filename,
            }

    # ----------------------------------------------------------------- sign
    def signoff(self, actor, run_id, payload):
        if payload.confirmed is not True:
            raise AccountingError("签认对账结果须显式确认，禁止静默签认", 422)
        with self.db.transaction(actor=actor) as conn:
            run = conn.execute(
                "SELECT * FROM tplus_recon_runs WHERE id=?", (run_id,)
            ).fetchone()
            if run is None:
                raise AccountingError("对账运行不存在或无权访问", 404)
            book = self._book_for_run(conn, actor, run, "review")
        with self.db.transaction(
            write=True, actor=actor, company_id=book["company_id"], write_scope="company"
        ) as conn:
            run = conn.execute(
                "SELECT * FROM tplus_recon_runs WHERE id=?", (run_id,)
            ).fetchone()
            book = self.access.book(conn, actor, run["book_id"], "review")
            task_row = conn.execute(
                "SELECT * FROM tplus_recon_tasks WHERE id=?", (run["task_id"],)
            ).fetchone()
            if task_row is None:
                raise AccountingError("对账任务不存在或无权访问", 404)
            if int(run["diff_count"]) > 0 or run["status"] != "balanced":
                raise AccountingError("存在差异的对账结果不能签认，须先归零", 409)
            if task_row["latest_run_id"] != run["id"]:
                raise AccountingError("只能签认对账任务的最新一次运行结果", 409)
            if int(payload.expected_version) != int(task_row["version"]):
                raise AccountingError("对账任务已被更新，请刷新后重试", 409)
            if run["created_by"] == actor.user_id:
                raise AccountingError("签认人不能是对账运行创建人，须由独立复核人签认", 403)
            existing = conn.execute(
                "SELECT id FROM tplus_recon_signoffs WHERE run_id=?", (run["id"],)
            ).fetchone()
            if existing is not None:
                raise AccountingError("该对账结果已签认，不能重复签认", 409)
            stamp = now()
            signoff_id = uuid4().hex
            signature = fingerprint(
                {
                    "task_id": task_row["id"],
                    "run_id": run["id"],
                    "run_sha256": run["report_sha256"],
                    "diff_count_at_signoff": 0,
                    "signed_by": actor.user_id,
                    "signed_at": stamp,
                    "note": payload.note,
                }
            )
            conn.execute(
                "INSERT INTO tplus_recon_signoffs"
                "(id,run_id,task_id,firm_id,company_id,book_id,run_sha256,diff_count_at_signoff,"
                "signed_by,signed_at,note,signature_sha256,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    signoff_id,
                    run["id"],
                    task_row["id"],
                    actor.firm_id,
                    book["company_id"],
                    book["id"],
                    run["report_sha256"],
                    0,
                    actor.user_id,
                    stamp,
                    payload.note,
                    signature,
                    stamp,
                ),
            )
            new_version = int(task_row["version"]) + 1
            conn.execute(
                "UPDATE tplus_recon_tasks SET status='signed', signed_run_id=?, signed_by=?, "
                "signed_at=?, version=?, updated_by=?, updated_at=? WHERE id=? AND version=?",
                (
                    run["id"],
                    actor.user_id,
                    stamp,
                    new_version,
                    actor.user_id,
                    stamp,
                    task_row["id"],
                    int(task_row["version"]),
                ),
            )
            fresh = conn.execute(
                "SELECT * FROM tplus_recon_tasks WHERE id=?", (task_row["id"],)
            ).fetchone()
            if fresh is None or int(fresh["version"]) != new_version:
                raise AccountingError("对账任务已被更新，请刷新后重试", 409)
            self._event(
                conn,
                actor,
                book["company_id"],
                book["id"],
                task_row["id"],
                run["id"],
                "signed",
                {
                    "signoff_id": signoff_id,
                    "run_sha256": run["report_sha256"],
                    "diff_count_at_signoff": 0,
                    "note": payload.note,
                },
            )
            self._audit(
                conn,
                actor,
                book["id"],
                "tplus_recon.signed",
                run["id"],
                {
                    "task_id": task_row["id"],
                    "signoff_id": signoff_id,
                    "run_sha256": run["report_sha256"],
                    "diff_count_at_signoff": 0,
                },
            )
            signoff_row = conn.execute(
                "SELECT * FROM tplus_recon_signoffs WHERE id=?", (signoff_id,)
            ).fetchone()
            detail = self._task_detail(conn, fresh)
            return {
                "task": detail,
                "signoff": self._signoff_view(conn, signoff_row),
                "signed": True,
            }

    def _book_for_run(self, conn, actor, run, capability):
        return self.access.book(conn, actor, run["book_id"], capability)

    # -------------------------------------------------------------- overview
    def overview(self, actor, book_id):
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            rows = conn.execute(
                "SELECT * FROM tplus_recon_tasks WHERE firm_id=? AND company_id=? "
                "AND book_id=? ORDER BY frequency, scope_key DESC, source_type, id",
                (actor.firm_id, book["company_id"], book_id),
            ).fetchall()
            counts = {"total": len(rows), "pending": 0, "balanced": 0, "diff": 0, "signed": 0}
            unresolved = 0
            for row in rows:
                counts[row["status"]] = counts.get(row["status"], 0) + 1
                if row["latest_run_id"] and int(row["latest_diff_count"]) > 0:
                    unresolved += 1
            return {
                "book_id": book_id,
                "book_name": book["name"],
                "company_id": book["company_id"],
                "firm_id": actor.firm_id,
                "period": book["period"],
                "counts": counts,
                "unresolved_diff_tasks": unresolved,
                "tasks": [self._task_view(conn, row) for row in rows],
                "deactivation_gate": deactivation_gate(
                    conn, actor.firm_id, book["company_id"]
                ),
                "library": self._library(),
                "permissions": book["permissions"],
                "boundary_note": BOUNDARY_NOTE,
                "sign_independence_note": SIGN_INDEPENDENCE_NOTE,
            }


__all__ = ["TplusReconService", "FIELD_LABELS"]
