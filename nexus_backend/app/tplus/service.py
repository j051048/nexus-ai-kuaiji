"""D1 company ledger authority and D3 T+ standard export batches / receipts.

D1: company-level ``ledger_authority`` (``ours`` default / ``external``)
controlled by an explicit, manager-only, audited switch. Switching never
bypasses document review, voucher approval or posting, and the mode is only a
display / confirmation boundary for reports, delivery packages and exports.

D3: T+ standard export batches. A batch is a versioned, deterministic CSV
snapshot (posted vouchers or trial balance) with an idempotency key. Rebuilding
a batch creates a new immutable version only when the content changed; the same
retry returns the existing version without duplicating rows. Receipts are
parsed strictly (T+ receipt format), compared item by item to the cent, and any
difference (amount mismatch, missing, extra, rejected) is recorded per item and
escalated to the exception pool. Differences are never auto-pushed, auto-closed
or treated as confirmation that T+ has posted anything.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from uuid import uuid4

from ..accounting.access import AccessControl
from ..accounting.domain import AccountingError, Actor
from ..accounting.invariants import signed_cents_to_money
from ..accounting.models import cents_to_money
from ..accounting.purpose import (
    book_has_payroll_lineage,
    book_is_rehearsal,
    require_formal_output_allowed,
)
from ..accounting.queries import page_bounds
from ..accounting.service import fingerprint, now, safe_csv_text
from ..exception_pool.models import POOL_STATUSES
from ..posting.service import PostingService
from ..tplus_recon.gate import deactivation_gate
from .authority import authority_summary
from .handoff import annotate, dimensions, posted_keys, bridge_mapping, external_code
from .models import (
    AUTHORITY_ACTION_LABELS,
    AUTHORITY_LABELS,
    AUTHORITY_NOTES,
    AUTHORITY_SWITCH_NOTE,
    BATCH_STATUS_LABELS,
    DATASET_LABELS,
    FORMAT_VERSION,
    RECEIPT_RESULT_LABELS,
    TPLUS_CONNECTIVITY_NOTE,
    AuthoritySwitchRequest,
    ExportBatchCreate,
    ExportBatchRebuild,
    ReceiptSubmit,
)

VOUCHER_HEADERS = [
    "对象键",
    "凭证日期",
    "凭证类型",
    "凭证字号",
    "摘要",
    "科目编码",
    "科目名称",
    "借方金额",
    "贷方金额",
    "来源类型",
    "来源单号",
    "制单人",
    "记账时间",
]
BALANCE_HEADERS = [
    "对象键",
    "科目编码",
    "科目名称",
    "科目类别",
    "余额方向",
    "期初余额",
    "借方发生额",
    "贷方发生额",
    "期末余额",
]
RECEIPT_HEADERS = [
    "批次编号",
    "批次版本",
    "内容指纹",
    "对象键",
    "外部引用",
    "借方金额",
    "贷方金额",
    "期末余额",
    "回执状态",
    "回执说明",
]
RECEIPT_STATUSES = ("成功", "失败")
MONEY_PATTERN = re.compile(r"-?\d{1,12}(?:\.\d{1,2})?")
DIFF_CATEGORY = {
    "amount_diff": "amount_mismatch",
    "missing": "source_missing",
    "extra": "source_missing",
    "rejected": "other",
}


# Keep historical voucher signatures valid while scoping supersession to one dataset.
REVIEW_ACTION = {"vouchers": "tplus_export.review", "trial_balance": "tplus_export.balance_review"}


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _row_dict(row) -> dict:
    if isinstance(row, dict):
        return dict(row)
    return {key: row[key] for key in row.keys()}


def _parse_money_cents(value: str, label: str, index: int, *, allow_negative: bool) -> int:
    if not MONEY_PATTERN.fullmatch(value or ""):
        raise AccountingError(f"回执第 {index} 行{label}格式无效：须为最多两位小数的金额", 422)
    negative = value.startswith("-")
    body = value[1:] if negative else value
    whole, _, frac = body.partition(".")
    cents = int(whole) * 100 + int((frac + "00")[:2])
    if negative and not allow_negative:
        raise AccountingError(f"回执第 {index} 行{label}不能为负数", 422)
    return -cents if negative else cents


class TplusService:
    def __init__(self, db):
        self.db = db
        self.access = AccessControl()
        self.posting = PostingService(db)

    # ------------------------------------------------------------- helpers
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

    @staticmethod
    def _authority_row(conn, firm_id, company_id):
        return conn.execute(
            "SELECT * FROM ledger_authority_settings WHERE firm_id=? AND company_id=?",
            (firm_id, company_id),
        ).fetchone()

    def _can_manage(self, conn, actor, company_id):
        if self.access.firm_role(conn, actor) in ("owner", "admin"):
            return True
        return self.access.company_role(conn, actor, company_id) in ("owner", "admin")

    def _checks(self, conn, firm_id, company_id):
        blocking = int(
            conn.execute(
                "SELECT COUNT(*) FROM exception_pool_items "
                "WHERE firm_id=? AND company_id=? AND status<>'resolved' AND severity='blocking'",
                (firm_id, company_id),
            ).fetchone()[0]
        )
        tplus_open = int(
            conn.execute(
                "SELECT COUNT(*) FROM exception_pool_items "
                "WHERE firm_id=? AND company_id=? AND source_type='tplus_export' "
                "AND status<>'resolved'",
                (firm_id, company_id),
            ).fetchone()[0]
        )
        open_batches = int(
            conn.execute(
                "SELECT COUNT(*) FROM tplus_export_batches "
                "WHERE firm_id=? AND company_id=? AND status<>'receipt_matched'",
                (firm_id, company_id),
            ).fetchone()[0]
        )
        items = [
            {
                "code": "unresolved_blocking_exceptions",
                "label": "未解决阻断异常",
                "count": blocking,
                "ok": blocking == 0,
                "hint": "需先在异常池处理全部阻断异常",
            },
            {
                "code": "unresolved_tplus_differences",
                "label": "未解决 T+ 导出差异",
                "count": tplus_open,
                "ok": tplus_open == 0,
                "hint": "T+ 回执差异需人工核对并解决",
            },
            {
                "code": "open_export_batches",
                "label": "尚未回执匹配的导出批次",
                "count": open_batches,
                "ok": open_batches == 0,
                "hint": "导出批次均需取得回执并逐项匹配",
            },
        ]
        return {"ok": all(item["ok"] for item in items), "items": items}

    def _authority_view(self, conn, actor, company_id):
        row = self._authority_row(conn, actor.firm_id, company_id)
        authority = row["authority"] if row else "ours"
        return {
            "firm_id": actor.firm_id,
            "company_id": company_id,
            "authority": authority,
            "authority_label": AUTHORITY_LABELS[authority],
            "version": int(row["version"]) if row else 0,
            "is_default": row is None,
            "reason": row["reason"] if row else "",
            "updated_by": row["updated_by"] if row else None,
            "updated_by_name": self._user_name(conn, row["updated_by"]) if row else None,
            "updated_at": row["updated_at"] if row else None,
            "created_by": row["created_by"] if row else None,
            "created_at": row["created_at"] if row else None,
            "can_manage": self._can_manage(conn, actor, company_id),
            "checks": self._checks(conn, actor.firm_id, company_id),
            "deactivate_gate": deactivation_gate(conn, actor.firm_id, company_id),
            "note": AUTHORITY_NOTES[authority],
            "mode_note": AUTHORITY_SWITCH_NOTE,
            "connectivity": "batch_file_no_realtime",
            "realtime_sync": False,
            "boundary_note": TPLUS_CONNECTIVITY_NOTE,
        }

    def _resolve_book(self, actor, book_id, capability="read"):
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, capability)
            return _row_dict(book)

    @staticmethod
    def _export_restriction_reason(conn, book):
        """返回账套用途/来源谱系对正式 T+ 导出的阻断说明；允许时返回 None。"""
        if book_is_rehearsal(book):
            return (
                "演练账套仅用于合成工资演练与内部核对，不可导出、重建或登记回执；"
                "演练输出均已标识，不能进入正式出表、导出、归档、交付或批量任务链路"
            )
        if book_has_payroll_lineage(conn, book["id"]):
            return (
                "账套包含合成工资来源记录，仅可只读盘点与人工纠错，不可导出、重建或登记回执；"
                "历史已入账记录不自动改写"
            )
        return None

    @staticmethod
    def _owned_batch(row, book):
        if (
            row["firm_id"] != book["firm_id"]
            or row["company_id"] != book["company_id"]
            or row["period"] != book["period"]
            or row["book_id"] != book["id"]
        ):
            raise AccountingError("导出批次不存在或无权访问", 404)

    def _require_export_write(self, conn, book, action):
        permissions = book["permissions"]
        if not permissions.get("review"):
            raise AccountingError("当前账号缺少复核权限，不能创建、重建或登记导出批次", 403)
        if not permissions.get("export"):
            raise AccountingError("当前账号缺少导出权限，不能创建、重建或登记导出批次", 403)
        require_formal_output_allowed(conn, book, action=action)

    def _batch_content_access(self, conn, book):
        if not book["permissions"].get("export"):
            return (
                False,
                "当前账号缺少导出权限，不能读取导出批次正文；仅可查看批次元数据",
            )
        restriction = self._export_restriction_reason(conn, book)
        if restriction is not None:
            return False, restriction
        return True, None

    # ---------------------------------------------------------- D1 authority
    def get_authority(self, actor, company_id):
        with self.db.transaction(actor=actor) as conn:
            self.access.require_user(conn, actor.user_id)
            self.access.company(conn, actor, company_id)
            return self._authority_view(conn, actor, company_id)

    def authority_history(self, actor, company_id):
        with self.db.transaction(actor=actor) as conn:
            self.access.require_user(conn, actor.user_id)
            self.access.company(conn, actor, company_id)
            rows = conn.execute(
                "SELECT * FROM ledger_authority_events WHERE firm_id=? AND company_id=? "
                "ORDER BY created_at DESC, id DESC",
                (actor.firm_id, company_id),
            ).fetchall()
            events = []
            for row in rows:
                events.append(
                    {
                        "id": row["id"],
                        "action": row["action"],
                        "action_label": AUTHORITY_ACTION_LABELS.get(row["action"], row["action"]),
                        "from_authority": row["from_authority"],
                        "from_label": AUTHORITY_LABELS.get(
                            row["from_authority"], row["from_authority"]
                        ),
                        "to_authority": row["to_authority"],
                        "to_label": AUTHORITY_LABELS.get(row["to_authority"], row["to_authority"]),
                        "actor_id": row["actor_id"],
                        "actor_name": self._user_name(conn, row["actor_id"]),
                        "reason": row["reason"],
                        "checks": json.loads(row["checks_json"] or "{}"),
                        "created_at": row["created_at"],
                    }
                )
            return {
                "company_id": company_id,
                "events": events,
                "authority": self._authority_view(conn, actor, company_id),
            }

    def switch_authority(self, actor, payload: AuthoritySwitchRequest):
        if payload.confirmed is not True:
            raise AccountingError("切换账务权威须显式确认，禁止静默切换", 422)
        with self.db.transaction(
            write=True, actor=actor, company_id=payload.company_id, write_scope="company"
        ) as conn:
            self.access.require_user(conn, actor.user_id)
            self.access.company(conn, actor, payload.company_id, manage=True)
            row = self._authority_row(conn, actor.firm_id, payload.company_id)
            current_authority = row["authority"] if row else "ours"
            current_version = int(row["version"]) if row else 0
            if payload.expected_version != current_version:
                raise AccountingError("账务权威设置已被更新，请刷新后重试", 409)
            if payload.authority == current_authority:
                raise AccountingError("账务权威已是该模式，无需切换", 409)
            checks = self._checks(conn, actor.firm_id, payload.company_id)
            if not checks["ok"]:
                blocked = "；".join(
                    f"{item['label']} {item['count']} 项"
                    for item in checks["items"]
                    if not item["ok"]
                )
                raise AccountingError(f"切换前检查未通过：{blocked}", 409)
            gate = None
            if payload.authority == "ours":
                gate = deactivation_gate(conn, actor.firm_id, payload.company_id)
                if not gate["ok"]:
                    blocked = "；".join(
                        f"{item['label']} {item['count']} 项"
                        for item in gate["items"]
                        if not item["ok"]
                    )
                    detail = f"停用 T+ 记账前检查未通过：{blocked}"
                    stale_items = gate.get("stale_recon") or []
                    if stale_items:
                        stale_hint = "；".join(
                            f"对账任务 {item['scope_key']}（任务 ID {item['task_id']}）"
                            f"签认后来源已变化，请通过重新对账入口重新运行对账并独立签认"
                            for item in stale_items[:5]
                        )
                        detail = f"{detail}。{stale_hint}"
                    error = AccountingError(detail, 409)
                    if stale_items:
                        error.code = "RECON_STALE"
                        error.details = {
                            "code": "RECON_STALE",
                            "purpose": "switch",
                            "action": "rerun_recon",
                            "action_label": "重新对账",
                            "stale_recon": stale_items,
                            "gate": gate,
                            "message": detail,
                            "note": "请重新对账并独立签认；系统不会自动调账，也不会补造历史指纹",
                        }
                    else:
                        error.code = "DEACTIVATION_BLOCKED"
                        error.details = {
                            "code": "DEACTIVATION_BLOCKED",
                            "purpose": "switch",
                            "gate": gate,
                            "message": detail,
                        }
                    raise error
            stamp = now()
            new_version = current_version + 1
            if row is None:
                conn.execute(
                    "INSERT INTO ledger_authority_settings "
                    "(firm_id, company_id, authority, version, reason, updated_by, updated_at, "
                    "created_by, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                    (
                        actor.firm_id,
                        payload.company_id,
                        payload.authority,
                        new_version,
                        payload.reason,
                        actor.user_id,
                        stamp,
                        actor.user_id,
                        stamp,
                    ),
                )
            else:
                conn.execute(
                    "UPDATE ledger_authority_settings SET authority=?, version=?, reason=?, "
                    "updated_by=?, updated_at=? WHERE firm_id=? AND company_id=? AND version=?",
                    (
                        payload.authority,
                        new_version,
                        payload.reason,
                        actor.user_id,
                        stamp,
                        actor.firm_id,
                        payload.company_id,
                        current_version,
                    ),
                )
                check_row = self._authority_row(conn, actor.firm_id, payload.company_id)
                if check_row is None or int(check_row["version"]) != new_version:
                    raise AccountingError("账务权威设置已被更新，请刷新后重试", 409)
            action = "switch_to_external" if payload.authority == "external" else "switch_to_ours"
            event_id = uuid4().hex
            event_checks = dict(checks)
            if gate is not None:
                event_checks["deactivation_gate"] = gate
            conn.execute(
                "INSERT INTO ledger_authority_events "
                "(id, firm_id, company_id, action, from_authority, to_authority, actor_id, "
                "reason, checks_json, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    event_id,
                    actor.firm_id,
                    payload.company_id,
                    action,
                    current_authority,
                    payload.authority,
                    actor.user_id,
                    payload.reason,
                    json.dumps(event_checks, ensure_ascii=False, sort_keys=True),
                    stamp,
                ),
            )
            self._audit(
                conn,
                actor,
                None,
                "ledger_authority.switched",
                payload.company_id,
                {
                    "from": current_authority,
                    "to": payload.authority,
                    "version": new_version,
                    "reason": payload.reason,
                    "event_id": event_id,
                },
            )
            view = self._authority_view(conn, actor, payload.company_id)
            view["event_id"] = event_id
            view["switched"] = True
            return view

    # ------------------------------------------------------ D3 export build
    def _request_fingerprint(self, book_id, period, dataset):
        return fingerprint(
            {
                "book_id": book_id,
                "period": period,
                "dataset": dataset,
                "format_version": FORMAT_VERSION,
            }
        )

    @staticmethod
    def current_voucher_export_matches(conn, book, batch):
        """Compare both the actual file and each frozen source including voucher identity."""
        current = TplusService._generate_vouchers(conn, book)
        return TplusService._same_build(conn, batch, current)

    @staticmethod
    def _same_build(conn, batch, current):
        if _sha256(current["content_text"]) != batch["content_sha256"]:
            return False
        frozen = conn.execute(
            "SELECT item_key,content_hash FROM tplus_export_items WHERE batch_id=? AND batch_version=?",
            (batch["id"], batch["current_version"]),
        ).fetchall()
        return sorted((r["item_key"], r["content_hash"]) for r in frozen) == sorted(
            (r["item_key"], r["content_hash"]) for r in current["items"]
        )

    @staticmethod
    def _generate_vouchers(conn, book):
        from ..opening.foundation import active_config

        setup = active_config(conn, book)
        used_numbers = set()
        vouchers = conn.execute(
            "SELECT * FROM vouchers WHERE firm_id=? AND company_id=? AND book_id=? "
            "ORDER BY voucher_date, voucher_type, voucher_no, id",
            (book["firm_id"], book["company_id"], book["id"]),
        ).fetchall()
        if not vouchers:
            raise AccountingError("当前账套没有可导出的已记账凭证", 409)
        output = io.StringIO(newline="")
        writer = csv.writer(output, lineterminator="\r\n")
        with_aux = bool(
            conn.execute(
                "SELECT 1 FROM voucher_lines l JOIN vouchers v ON v.id=l.voucher_id WHERE v.book_id=? AND l.aux_json <> '{}' LIMIT 1",
                (book["id"],),
            ).fetchone()
        )
        extra = (
            ["分录行号", "辅助核算", "内部凭证字", "外部账套", "会计期间", "审核版本"]
            if with_aux
            else []
        )
        writer.writerow(VOUCHER_HEADERS + extra)
        profile = conn.execute(
            "SELECT version,fingerprint,config_json FROM tax_pilot_profiles WHERE company_id=? AND firm_id=? AND status='confirmed' ORDER BY version DESC LIMIT 1",
            (book["company_id"], book["firm_id"]),
        ).fetchone()
        contract = dict(
            layout="local-aux-v1" if with_aux else "local-v1",
            encoding="UTF-8 BOM",
            fields=VOUCHER_HEADERS + extra,
        )
        if profile:
            config = json.loads(profile["config_json"])
            contract.update(
                profile_version=profile["version"],
                profile_hash=profile["fingerprint"],
                target=config.get("tplus_version"),
                template_hash=config.get("template_sha256"),
            )
        if setup:
            contract["setup_hash"] = fingerprint(setup)
        mapping = bridge_mapping(conn, book)
        if mapping:
            if setup and setup.get("external_id") and setup["external_id"] != mapping["target"]:
                raise AccountingError("账套设置与外部映射的目标账套不同，请先核对", 409)
            contract.update(
                mapping_version=mapping["version"],
                mapping_hash=mapping["fingerprint"],
                external_book_id=mapping["target"],
                account_pairs={},
            )
        items = []
        total_debit = 0
        total_credit = 0
        row_count = 0
        for voucher in vouchers:
            lines = conn.execute(
                "SELECT * FROM voucher_lines WHERE voucher_id=? ORDER BY line_no",
                (voucher["id"],),
            ).fetchall()
            if not lines:
                raise AccountingError(
                    f"凭证 {voucher['voucher_type']}-{voucher['voucher_no']} 缺少明细行，拒绝导出",
                    409,
                )
            debit = sum(int(line["debit_cents"]) for line in lines)
            credit = sum(int(line["credit_cents"]) for line in lines)
            if debit != credit:
                raise AccountingError(
                    f"凭证 {voucher['voucher_type']}-{voucher['voucher_no']} 借贷不平衡，拒绝导出",
                    409,
                )
            total_debit += debit
            total_credit += credit
            payload = {
                "voucher_id": voucher["id"],
                "voucher_type": voucher["voucher_type"],
                "voucher_no": int(voucher["voucher_no"]),
                "voucher_date": voucher["voucher_date"],
                "description": voucher["description"],
                "source_kind": voucher["source_kind"],
                "source_id": voucher["source_id"] or "",
                "posted_by": voucher["posted_by"],
                "posted_at": voucher["posted_at"],
                "debit_cents": debit,
                "credit_cents": credit,
                "line_count": len(lines),
            }
            if (
                voucher["status"] != "posted"
                or not voucher["review_completion_id"]
                or not voucher["review_reviewer_id"]
            ):
                raise AccountingError("存在缺少复核依据的凭证，请先补齐复核", 409)
            if with_aux or setup or profile or mapping:
                payload.update(
                    contract=contract,
                    review_version=voucher["review_policy_version"],
                    policy_version=voucher["voucher_review_policy_version"],
                    source_version=voucher["source_version"],
                    review_id=voucher["review_completion_id"],
                    voucher_hash=voucher["content_fingerprint"],
                )
            word = voucher["voucher_type"]
            if setup:
                word = setup["words"][word]
                external_key = (word, voucher["voucher_no"])
                if external_key in used_numbers:
                    raise AccountingError(
                        "合并凭证字后出现相同外部编号，请核对凭证字映射，不能覆盖或自动重编号", 409
                    )
                used_numbers.add(external_key)
                payload["external_word"] = word
                payload["external_book_id"] = setup["external_id"]
            if mapping:
                payload["external_book_id"] = mapping["target"]
                payload["contract"] = {
                    key: value for key, value in contract.items() if key != "account_pairs"
                }
            for line in lines:
                code = external_code(mapping, line["code_snapshot"])
                if mapping:
                    contract["account_pairs"][line["code_snapshot"]] = code
                extra_values = []
                if with_aux:
                    extra_values = [
                        str(line["line_no"]),
                        dimensions(conn, book, json.loads(line["aux_json"]), mapping),
                        safe_csv_text(voucher["voucher_type"]),
                        safe_csv_text(payload.get("external_book_id") or book["id"]),
                        book["period"],
                        str(payload["review_version"]),
                    ]
                writer.writerow(
                    [
                        safe_csv_text(voucher["id"]),
                        voucher["voucher_date"],
                        safe_csv_text(word),
                        str(voucher["voucher_no"]),
                        safe_csv_text(voucher["description"]),
                        safe_csv_text(code),
                        safe_csv_text(line["name_snapshot"]),
                        cents_to_money(int(line["debit_cents"])),
                        cents_to_money(int(line["credit_cents"])),
                        safe_csv_text(voucher["source_kind"]),
                        safe_csv_text(voucher["source_id"] or ""),
                        safe_csv_text(voucher["posted_by"]),
                        safe_csv_text(voucher["posted_at"]),
                        *extra_values,
                    ]
                )
                row_count += 1
            items.append(
                {
                    "item_key": voucher["id"],
                    "kind": "voucher",
                    "reference_id": voucher["id"],
                    "payload": payload,
                    "debit_cents": debit,
                    "credit_cents": credit,
                    "amount_cents": debit,
                    "content_hash": _sha256(
                        json.dumps(payload, ensure_ascii=False, sort_keys=True)
                    ),
                }
            )
        return {
            "content_text": "\ufeff" + output.getvalue(),
            "row_count": row_count,
            "contract": contract,
            "total_debit_cents": total_debit,
            "total_credit_cents": total_credit,
            "items": items,
        }

    def _generate_balance(self, conn, actor, book):
        data = self.posting.trial_balance_in_transaction(conn, actor, book["id"])
        rows = data.get("rows") or []
        if not rows:
            raise AccountingError("当前账套没有可导出的余额表数据", 409)
        output = io.StringIO(newline="")
        writer = csv.writer(output, lineterminator="\r\n")
        writer.writerow(BALANCE_HEADERS)
        items = []
        total_debit = 0
        total_credit = 0
        mapping = bridge_mapping(conn, book)
        for row in rows:
            row = _row_dict(row)
            if mapping:
                row.update(
                    local_code=row["code"],
                    mapping_hash=mapping["fingerprint"],
                    external_book_id=mapping["target"],
                    code=external_code(mapping, row["code"]),
                )
            account_id = row["account_id"]
            writer.writerow(
                [
                    safe_csv_text(account_id),
                    safe_csv_text(row["code"]),
                    safe_csv_text(row["name"]),
                    safe_csv_text(row["category"]),
                    "借" if row["direction"] == "debit" else "贷",
                    signed_cents_to_money(int(row["opening_cents"])),
                    cents_to_money(int(row["debit_cents"])),
                    cents_to_money(int(row["credit_cents"])),
                    signed_cents_to_money(int(row["closing_cents"])),
                ]
            )
            total_debit += int(row["debit_cents"])
            total_credit += int(row["credit_cents"])
            items.append(
                {
                    "item_key": account_id,
                    "kind": "account",
                    "reference_id": account_id,
                    "payload": row,
                    "debit_cents": int(row["debit_cents"]),
                    "credit_cents": int(row["credit_cents"]),
                    "amount_cents": int(row["closing_cents"]),
                    "content_hash": _sha256(json.dumps(row, ensure_ascii=False, sort_keys=True)),
                }
            )
        return {
            "content_text": "\ufeff" + output.getvalue(),
            "row_count": len(rows),
            "total_debit_cents": total_debit,
            "total_credit_cents": total_credit,
            "items": items,
        }

    def _build_export(self, conn, actor, book, dataset):
        if dataset == "vouchers":
            return self._generate_vouchers(conn, book)
        if dataset == "trial_balance":
            return self._generate_balance(conn, actor, book)
        raise AccountingError("导出数据集不支持", 422)

    @staticmethod
    def _filename(dataset, period, batch_id, version):
        return f"tplus-{dataset}-{period}-{batch_id[:8]}-v{version}.csv"

    # ------------------------------------------------- D3 batch views/lists
    def _batch_view(self, conn, row):
        return {
            "id": row["id"],
            "firm_id": row["firm_id"],
            "company_id": row["company_id"],
            "book_id": row["book_id"],
            "period": row["period"],
            "dataset": row["dataset"],
            "dataset_label": DATASET_LABELS.get(row["dataset"], row["dataset"]),
            "format_version": row["format_version"],
            "idempotency_key": row["idempotency_key"],
            "request_fingerprint": row["request_fingerprint"],
            "current_version": int(row["current_version"]),
            "status": row["status"],
            "status_label": BATCH_STATUS_LABELS.get(row["status"], row["status"]),
            "content_sha256": row["content_sha256"],
            "filename": row["filename"],
            "row_count": int(row["row_count"]),
            "total_debit_cents": int(row["total_debit_cents"]),
            "total_credit_cents": int(row["total_credit_cents"]),
            "total_debit": cents_to_money(int(row["total_debit_cents"])),
            "total_credit": cents_to_money(int(row["total_credit_cents"])),
            "authority_mode": row["authority_mode"],
            "authority_label": AUTHORITY_LABELS.get(row["authority_mode"], row["authority_mode"]),
            "note": row["note"],
            "created_by": row["created_by"],
            "created_by_name": self._user_name(conn, row["created_by"]),
            "created_at": row["created_at"],
            "updated_by": row["updated_by"],
            "updated_by_name": self._user_name(conn, row["updated_by"]),
            "updated_at": row["updated_at"],
            "version": int(row["version"]),
            "external_posted": False,
            "posting_boundary": "导出成功不代表 T+ 已入账；需凭 T+ 回执逐项核对，差异不自动重推",
        }

    def _version_view(self, row, *, include_content=False):
        data = {
            "id": row["id"],
            "batch_id": row["batch_id"],
            "version": int(row["version"]),
            "content_sha256": row["content_sha256"],
            "filename": row["filename"],
            "row_count": int(row["row_count"]),
            "total_debit_cents": int(row["total_debit_cents"]),
            "total_credit_cents": int(row["total_credit_cents"]),
            "reason": row["reason"],
            "created_by": row["created_by"],
            "created_at": row["created_at"],
        }
        if include_content:
            data["content"] = row["content_text"]
        return data

    def _item_view(self, row):
        return {
            "id": row["id"],
            "batch_id": row["batch_id"],
            "batch_version": int(row["batch_version"]),
            "item_key": row["item_key"],
            "row_no": int(row["row_no"]),
            "kind": row["kind"],
            "reference_id": row["reference_id"],
            "payload": json.loads(row["payload_json"] or "{}"),
            "debit_cents": int(row["debit_cents"]),
            "credit_cents": int(row["credit_cents"]),
            "amount_cents": int(row["amount_cents"]),
            "content_hash": row["content_hash"],
        }

    def _receipt_item_view(self, row):
        def money(value):
            return None if value is None else cents_to_money(int(value))

        exception_status = row["exception_status"] if "exception_status" in row.keys() else None
        return {
            "id": row["id"],
            "receipt_id": row["receipt_id"],
            "batch_id": row["batch_id"],
            "batch_version": int(row["batch_version"]),
            "item_key": row["item_key"],
            "external_ref": row["external_ref"],
            "reported_debit_cents": row["reported_debit_cents"],
            "reported_credit_cents": row["reported_credit_cents"],
            "reported_closing_cents": row["reported_closing_cents"],
            "reported_debit": money(row["reported_debit_cents"]),
            "reported_credit": money(row["reported_credit_cents"]),
            "reported_closing": None
            if row["reported_closing_cents"] is None
            else signed_cents_to_money(int(row["reported_closing_cents"])),
            "receipt_status": row["receipt_status"],
            "result": row["result"],
            "result_label": RECEIPT_RESULT_LABELS.get(row["result"], row["result"]),
            "note": row["note"],
            "exception_item_id": row["exception_item_id"],
            "exception_status": exception_status,
            "exception_status_label": POOL_STATUSES.get(exception_status, exception_status)
            if exception_status
            else None,
        }

    def _receipt_view(self, conn, row, *, include_items=False):
        data = {
            "id": row["id"],
            "firm_id": row["firm_id"],
            "company_id": row["company_id"],
            "batch_id": row["batch_id"],
            "batch_version": int(row["batch_version"]),
            "receipt_ref": row["receipt_ref"],
            "receipt_sha256": row["receipt_sha256"],
            # Even a pasted/uploaded CSV containing 已记账 is a human declaration.
            # The file digest proves integrity, not authenticity at the other end.
            "source": "manual_registration",
            "external_verified": False,
            "result_status": row["result_status"],
            "result_status_label": "逐项一致" if row["result_status"] == "matched" else "存在差异",
            "matched_count": int(row["matched_count"]),
            "diff_count": int(row["diff_count"]),
            "item_count": int(row["item_count"]),
            "note": row["note"],
            "received_by": row["received_by"],
            "received_by_name": self._user_name(conn, row["received_by"]),
            "received_at": row["received_at"],
        }
        if include_items:
            items = conn.execute(
                "SELECT ri.*, e.status AS exception_status "
                "FROM tplus_export_receipt_items ri "
                "LEFT JOIN exception_pool_items e ON e.id = ri.exception_item_id "
                "WHERE ri.receipt_id=? ORDER BY ri.result, ri.item_key",
                (row["id"],),
            ).fetchall()
            views = [self._receipt_item_view(item) for item in items]
            data["items"] = views
            data["differences"] = [view for view in views if view["result"] != "matched"]
        return data

    @staticmethod
    def _voucher_trace(conn, book, batch, version, items, receipts):
        # Exact batch and authorized book only. Never match on name or amount.
        refs = {}
        for rec in receipts:
            if rec["batch_version"] != version:
                continue
            for entry in rec.get("items", []):
                if entry["result"] == "matched":
                    refs.setdefault(entry["item_key"], entry["external_ref"])
        traces = {}
        for item in items:
            p = json.loads(item["payload_json"])
            key = item["item_key"]
            traces[key] = dict(
                voucher=f"{p['voucher_type']}-{p['voucher_no']}",
                external_ref=refs.get(key, ""),
                receipt_no="",
                lines=[],
                allocations=[],
            )
        args = (batch, version, book["id"])
        for line in conn.execute(
            "SELECT t.item_key,l.line_no,l.code_snapshot,l.name_snapshot,l.debit_cents,l.credit_cents "
            "FROM tplus_export_items t JOIN voucher_lines l ON l.voucher_id=t.item_key "
            "JOIN vouchers v ON v.id=l.voucher_id WHERE t.batch_id=? AND t.batch_version=? "
            "AND v.book_id=? ORDER BY t.row_no,l.line_no",
            args,
        ).fetchall():
            traces[line["item_key"]]["lines"].append(dict(line))
        for part in conn.execute(
            "SELECT t.item_key,r.receipt_no,i.original_date,a.amount_cents "
            "FROM tplus_export_items t JOIN writeoff_orders w ON w.voucher_id=t.item_key "
            "JOIN writeoff_receipts r ON r.id=w.receipt_id AND r.book_id=w.book_id "
            "JOIN writeoff_allocations a ON a.order_id=w.id AND a.book_id=w.book_id "
            "JOIN subledger_items i ON i.id=a.item_id AND i.book_id=w.book_id "
            "WHERE t.batch_id=? AND t.batch_version=? AND w.book_id=? "
            "AND w.writeoff_status='confirmed' AND w.voucher_status='posted' AND a.status='confirmed' "
            "ORDER BY i.original_date,a.id",
            args,
        ).fetchall():
            trace = traces[part["item_key"]]
            trace["receipt_no"] = part["receipt_no"]
            trace["allocations"].append(
                dict(period=part["original_date"][:7], amount_cents=part["amount_cents"])
            )
        return list(traces.values())

    def _batch_detail(self, conn, actor, row, version=None, book=None):
        if book is None:
            book = self.access.book(conn, actor, row["book_id"], "read")
        self._owned_batch(row, book)
        content_available, content_restricted_reason = self._batch_content_access(conn, book)
        if content_available and row["idempotency_key"].startswith("handoff:"):
            try:
                self._require_batch_write(conn, actor, book, row)
            except AccountingError as error:
                content_available, content_restricted_reason = False, str(error)
        current_version = int(row["current_version"])
        items_version = current_version if version is None else int(version)
        if (
            content_available
            and row["dataset"] == "vouchers"
            and (
                items_version != current_version
                or not self.current_voucher_export_matches(conn, book, row)
            )
        ):
            content_available = False
            content_restricted_reason = "凭证集合或批次版本已变化，请重新核对后生成当前版本"
        version_row = conn.execute(
            "SELECT * FROM tplus_export_versions WHERE batch_id=? AND version=?",
            (row["id"], items_version),
        ).fetchone()
        if version_row is None:
            raise AccountingError("导出批次版本不存在", 404)
        version_rows = conn.execute(
            "SELECT id, batch_id, version, content_sha256, filename, row_count, "
            "total_debit_cents, total_credit_cents, reason, created_by, created_at "
            "FROM tplus_export_versions WHERE batch_id=? ORDER BY version DESC",
            (row["id"],),
        ).fetchall()
        items = conn.execute(
            "SELECT * FROM tplus_export_items WHERE batch_id=? AND batch_version=? "
            "ORDER BY row_no, item_key",
            (row["id"], items_version),
        ).fetchall()
        receipt_rows = conn.execute(
            "SELECT * FROM tplus_export_receipts WHERE batch_id=? "
            "ORDER BY received_at DESC, id DESC",
            (row["id"],),
        ).fetchall()
        receipts = [
            self._receipt_view(conn, receipt_row, include_items=content_available)
            for receipt_row in receipt_rows
        ]
        return {
            "batch": self._batch_view(conn, row),
            "versions": [self._version_view(version_row) for version_row in version_rows],
            "items_version": items_version,
            "items": annotate(
                conn, row, items_version, [self._item_view(item) for item in items], receipts
            )
            if content_available and row["dataset"] == "vouchers"
            else [self._item_view(item) for item in items]
            if content_available
            else [],
            "content": {
                "version": items_version,
                "filename": version_row["filename"],
                "content_sha256": version_row["content_sha256"],
                "content": version_row["content_text"] if content_available else None,
            },
            "content_available": content_available,
            "content_restricted_reason": content_restricted_reason,
            "receipts": receipts,
            "voucher_trace": self._voucher_trace(
                conn, book, row["id"], items_version, items, receipts
            )
            if content_available
            and row["dataset"] == "vouchers"
            and book["permissions"].get("review")
            else [],
            "ledger_authority": authority_summary(conn, actor.firm_id, row["company_id"]),
            "connectivity": "batch_file_no_realtime",
            "realtime_sync": False,
            "boundary_note": TPLUS_CONNECTIVITY_NOTE,
        }

    def list_batches(self, actor, book_id, dataset=None, status=None, limit=20, offset=0):
        page_bounds(limit, offset)
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            where = ["firm_id=?", "company_id=?", "book_id=?"]
            params = [actor.firm_id, book["company_id"], book_id]
            if dataset:
                where.append("dataset=?")
                params.append(dataset)
            if status:
                where.append("status=?")
                params.append(status)
            clause = " AND ".join(where)
            total = conn.execute(
                f"SELECT COUNT(*) FROM tplus_export_batches WHERE {clause}", params
            ).fetchone()[0]
            rows = conn.execute(
                f"SELECT * FROM tplus_export_batches WHERE {clause} "
                "ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
                [*params, limit, offset],
            ).fetchall()
            return {
                "book_id": book_id,
                "company_id": book["company_id"],
                "batches": [self._batch_view(conn, row) for row in rows],
                "pagination": {
                    "limit": limit,
                    "offset": offset,
                    "total": int(total),
                    "has_more": offset + len(rows) < int(total),
                },
                "ledger_authority": authority_summary(conn, actor.firm_id, book["company_id"]),
                "connectivity": "batch_file_no_realtime",
                "boundary_note": TPLUS_CONNECTIVITY_NOTE,
            }

    def get_batch(self, actor, batch_id, version=None):
        with self.db.transaction(actor=actor) as conn:
            row = conn.execute(
                "SELECT * FROM tplus_export_batches WHERE id=?", (batch_id,)
            ).fetchone()
            if row is None:
                raise AccountingError("导出批次不存在或无权访问", 404)
            book = self.access.book(conn, actor, row["book_id"], "read")
            self._owned_batch(row, book)
            return self._batch_detail(conn, actor, row, version, book=book)

    def get_batch_content(self, actor, batch_id, version=None):
        with self.db.transaction(actor=actor) as conn:
            row = conn.execute(
                "SELECT * FROM tplus_export_batches WHERE id=?", (batch_id,)
            ).fetchone()
            if row is None:
                raise AccountingError("导出批次不存在或无权访问", 404)
            book = self.access.book(conn, actor, row["book_id"], "read")
            self._owned_batch(row, book)
            if not book["permissions"].get("export"):
                raise AccountingError(
                    "当前账号缺少导出权限，不能读取导出批次正文；仅可查看批次元数据",
                    403,
                )
            require_formal_output_allowed(conn, book, action="读取导出批次正文")
            if row["idempotency_key"].startswith("handoff:"):
                self._require_batch_write(conn, actor, book, row)
            target = int(version) if version is not None else int(row["current_version"])
            historical = row["dataset"] == "vouchers" and target != int(row["current_version"])
            if (
                row["dataset"] == "vouchers"
                and not historical
                and not self.current_voucher_export_matches(conn, book, row)
            ):
                raise AccountingError("凭证集合或批次版本已变化，请重新核对", 409)
            version_row = conn.execute(
                "SELECT * FROM tplus_export_versions WHERE batch_id=? AND version=?",
                (batch_id, target),
            ).fetchone()
            if version_row is None:
                raise AccountingError("导出批次版本不存在", 404)
            return {
                "batch_id": batch_id,
                "batch_version": target,
                "filename": version_row["filename"],
                "content_sha256": version_row["content_sha256"],
                "content": None if historical else version_row["content_text"],
                "note": "历史版本仅供核对摘要，请使用最新版本"
                if historical
                else "导出文件为静态标准格式快照，不代表 T+ 已入账",
            }

    def overview(self, actor, book_id):
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            restriction = self._export_restriction_reason(conn, book)
            blocked = []
            if not book["permissions"].get("review"):
                blocked.append("当前账号缺少复核权限，不能创建或重建导出批次")
            if not book["permissions"].get("export"):
                blocked.append("当前账号缺少导出权限，不能下载导出文件正文或创建、重建批次")
            if restriction is not None:
                blocked.append(restriction)
            export_blocked_reason = "；".join(blocked) if blocked else None
            counts = {
                "total": 0,
                "exported": 0,
                "receipt_diff": 0,
                "receipt_matched": 0,
            }
            for row in conn.execute(
                "SELECT status, COUNT(*) AS n FROM tplus_export_batches "
                "WHERE firm_id=? AND company_id=? AND book_id=? GROUP BY status",
                (actor.firm_id, book["company_id"], book_id),
            ).fetchall():
                counts[row["status"]] = int(row["n"])
                counts["total"] += int(row["n"])
            open_differences = int(
                conn.execute(
                    "SELECT COUNT(*) FROM exception_pool_items "
                    "WHERE firm_id=? AND company_id=? AND source_type='tplus_export' "
                    "AND status<>'resolved'",
                    (actor.firm_id, book["company_id"]),
                ).fetchone()[0]
            )
            split = self._split_role(conn, actor, book) if restriction is None else None
            grant, handoff = balance_grant, balance_handoff = (None, None)
            if split == "archive":
                grant, handoff = self._pending_grant(conn, actor, book)
                balance_grant, balance_handoff = self._pending_grant(
                    conn, actor, book, "trial_balance"
                )
            return {
                "book_id": book_id,
                "book_name": book["name"],
                "company_id": book["company_id"],
                "company_name": book["company_name"],
                "period": book["period"],
                "can_export": not blocked,
                "split_role": split,
                "balance_review_grant": balance_grant,
                "balance_handoff_batch": balance_handoff,
                "review_grant": grant,
                "handoff_batch": handoff,
                "export_blocked_reason": export_blocked_reason,
                "can_manage_authority": self._can_manage(conn, actor, book["company_id"]),
                "ledger_authority": authority_summary(conn, actor.firm_id, book["company_id"]),
                "batches": counts,
                "open_differences": open_differences,
                "connectivity": "batch_file_no_realtime",
                "realtime_sync": False,
                "boundary_note": TPLUS_CONNECTIVITY_NOTE,
            }

    def _insert_items(self, conn, rows_base, batch_id, version, items, stamp):
        for row_no, item in enumerate(items, start=1):
            conn.execute(
                "INSERT INTO tplus_export_items "
                "(id, firm_id, company_id, batch_id, batch_version, item_key, row_no, kind, "
                "reference_id, payload_json, debit_cents, credit_cents, amount_cents, "
                "content_hash, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    uuid4().hex,
                    rows_base["firm_id"],
                    rows_base["company_id"],
                    batch_id,
                    version,
                    item["item_key"],
                    row_no,
                    item["kind"],
                    item["reference_id"],
                    json.dumps(item["payload"], ensure_ascii=False, sort_keys=True),
                    int(item["debit_cents"]),
                    int(item["credit_cents"]),
                    int(item["amount_cents"]),
                    item["content_hash"],
                    stamp,
                ),
            )

    @staticmethod
    def _preview(conn, actor, book, payload, build, delegation=None):
        authority = authority_summary(conn, actor.firm_id, book["company_id"])
        identity = [
            actor.firm_id,
            actor.user_id,
            book["company_id"],
            book["id"],
            book["period"],
            authority["authority"],
            authority["version"],
            FORMAT_VERSION,
            payload.dataset,
            payload.idempotency_key,
            payload.note,
            _sha256(build["content_text"]),
            build["items"],
        ]
        if delegation:
            identity.append(delegation)
        return dict(
            book_id=book["id"],
            period=book["period"],
            dataset=payload.dataset,
            rows=build["row_count"],
            contract=build.get("contract"),
            debit=build["total_debit_cents"],
            credit=build["total_credit_cents"],
            digest=_sha256(json.dumps(identity, sort_keys=True, ensure_ascii=False)),
        )

    def _split_role(self, conn, actor, book):
        perms = book["permissions"]
        if not self.access.archive_managed(conn, book["id"]):
            return None
        if perms["review"] and not perms["export"]:
            return "review"
        if (
            perms["export"]
            and not perms["review"]
            and "archive_manager" in self.access.duty_roles(conn, actor, book["id"])
        ):
            return "archive"
        return None

    def _signing_delegation(self, conn, actor, book, signer):
        from ..accounting.review_delegations import ReviewDelegationService

        row = self.access.active_review_delegation(conn, signer, book["id"])
        if not row:
            return None
        if self.access.separation_required(conn, signer.firm_id) or not any(
            candidate["user_id"] == signer.user_id
            for candidate in ReviewDelegationService(self.db).eligible_reserves(
                conn, actor, book["id"]
            )
        ):
            raise AccountingError("替补复核资格已变化，请重新核对", 409)
        return row["id"]

    def _review_preview(self, conn, actor, book, payload):
        if self._split_role(conn, actor, book) != "review":
            raise AccountingError("仅分岗复核人可签认凭证或余额表", 403)
        require_formal_output_allowed(conn, book, action="签认 T+ 交接文件")
        delegation = self._signing_delegation(conn, actor, book, actor)
        return self._preview(
            conn,
            actor,
            book,
            payload,
            self._build_export(conn, actor, book, payload.dataset),
            delegation,
        )

    def review_preview(self, actor, payload):
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, payload.book_id, "review")
            return self._review_preview(conn, actor, book, payload)

    def authorize_export(self, actor, payload):
        book = self._resolve_book(actor, payload.book_id, "review")
        with self.db.transaction(
            write=True, actor=actor, company_id=book["company_id"], write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, payload.book_id, "review")
            preview = self._review_preview(conn, actor, book, payload)
            digest = preview["digest"]
            if digest != payload.preview_digest:
                raise AccountingError("凭证、余额表或权威版本已变更，请重新复核", 409)
            grant = payload.model_copy(update={"idempotency_key": "handoff:" + digest}).model_dump()
            previous = self._latest_review(conn, book, payload.dataset)
            if not previous or previous["object_id"] != digest:
                self._audit(
                    conn,
                    actor,
                    book["id"],
                    REVIEW_ACTION[payload.dataset],
                    digest,
                    {
                        "request": payload.model_dump(),
                        "delegation_id": self._signing_delegation(conn, actor, book, actor),
                    },
                )
            return grant

    @staticmethod
    def _latest_review(conn, book, dataset):
        return conn.execute(
            "SELECT user_id,object_id,details FROM audit_events WHERE firm_id=? AND book_id=? "
            "AND action=? ORDER BY id DESC LIMIT 1",
            (book["firm_id"], book["id"], REVIEW_ACTION[dataset]),
        ).fetchone()

    def _review_grant(self, conn, actor, book, dataset, check=False, *, include_build=False):
        from ..documents.month_end import reviewer_active

        if self._split_role(conn, actor, book) != "archive":
            raise AccountingError("须由另一名有导出权限的档案岗办理", 403)
        require_formal_output_allowed(conn, book, action="领取已复核 T+ 文件")
        row = self._latest_review(conn, book, dataset)
        if not row or actor.user_id == row["user_id"]:
            raise AccountingError("复核授权已失效，请重新交接", 409)
        reviewer = Actor(row["user_id"], book["firm_id"])
        receipt = json.loads(row["details"])
        delegation = self._signing_delegation(conn, actor, book, reviewer)
        if receipt.get("delegation_id") != delegation or (
            not delegation and not reviewer_active(conn, book, row["user_id"])
        ):
            raise AccountingError("复核授权已失效，请重新交接", 409)
        req = ExportBatchCreate.model_validate(receipt["request"])
        if (
            req.dataset != dataset
            or req.book_id != book["id"]
            or req.preview_digest != row["object_id"]
        ):
            raise AccountingError("复核依据与交接范围不符", 409)
        build = None
        if check or include_build:
            build = self._build_export(conn, actor, book, dataset)
            result = self._preview(conn, reviewer, book, req, build, delegation)
            if result["digest"] != req.preview_digest:
                raise AccountingError("复核后账簿或权威版本已变化，请重新交接", 409)
        grant = req.model_copy(
            update={"idempotency_key": "handoff:" + row["object_id"]}
        ).model_dump()
        return (grant, build) if include_build else grant

    def _matching_batch(self, conn, book, dataset, build):
        previous = conn.execute(
            "SELECT * FROM tplus_export_batches WHERE firm_id=? AND company_id=? "
            "AND book_id=? AND period=? AND dataset=? AND content_sha256=? "
            "ORDER BY created_at DESC,id DESC LIMIT 1",
            (
                book["firm_id"],
                book["company_id"],
                book["id"],
                book["period"],
                dataset,
                _sha256(build["content_text"]),
            ),
        ).fetchone()
        return (
            previous if previous is not None and self._same_build(conn, previous, build) else None
        )

    @staticmethod
    def _reauthorized(conn, actor, book, row, grant_key):
        acquired = conn.execute(
            "SELECT details FROM audit_events WHERE firm_id=? AND book_id=? AND user_id=? "
            "AND action='tplus_export.reauthorize' AND object_id=? ORDER BY id DESC LIMIT 1",
            (book["firm_id"], book["id"], actor.user_id, row["id"]),
        ).fetchone()
        return bool(acquired and json.loads(acquired["details"]).get("grant") == grant_key)

    def _pending_grant(self, conn, actor, book, dataset="vouchers"):
        try:
            grant, build = self._review_grant(conn, actor, book, dataset, include_build=True)
        except AccountingError:
            return None, None
        row = self._matching_batch(conn, book, dataset, build)
        if row is None:
            return grant, None
        if row["current_version"] != 1 or not row["idempotency_key"].startswith("handoff:"):
            return None, None
        key = grant["idempotency_key"]
        claimed = row["idempotency_key"] == key or self._reauthorized(conn, actor, book, row, key)
        return grant, {"id": row["id"], "status": row["status"], "claimed": claimed}

    def _require_batch_write(self, conn, actor, book, row):
        key = row["idempotency_key"]
        if not key.startswith("handoff:"):
            self._require_export_write(conn, book, "登记 T+ 导出回执")
            return
        grant, build = self._review_grant(conn, actor, book, row["dataset"], include_build=True)
        if row["current_version"] != 1 or not self._same_build(conn, row, build):
            raise AccountingError("批次不属于当前复核交接版本", 409)
        if key != grant["idempotency_key"]:
            # A newly authorized substitute may release identical content. Keep
            # the former batch and all receipts, but require a fresh pickup.
            if not self._reauthorized(conn, actor, book, row, grant["idempotency_key"]):
                raise AccountingError("批次不属于当前复核交接版本", 409)

    def _creation_book(self, conn, actor, payload, *, locked=False):
        if not payload.idempotency_key.startswith("handoff:"):
            book = self.access.book(conn, actor, payload.book_id, "review")
            self._require_export_write(conn, book, "创建 T+ 导出批次")
            return book
        book = self.access.book(conn, actor, payload.book_id, "export")
        if payload.model_dump() != self._review_grant(
            conn, actor, book, payload.dataset, check=locked
        ):
            raise AccountingError("仅可领取当前复核人签认的原始版本", 409)
        return book

    def preview_batch(self, actor, payload: ExportBatchCreate):
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, payload.book_id, "review")
            self._require_export_write(conn, book, "预览 T+ 导出批次")
            build = self._build_export(conn, actor, book, payload.dataset)
            return self._preview(conn, actor, book, payload, build)

    def create_batch(self, actor, payload: ExportBatchCreate):
        with self.db.transaction(actor=actor) as conn:
            book = self._creation_book(conn, actor, payload)
            pre = _row_dict(book)
        with self.db.transaction(
            write=True, actor=actor, company_id=pre["company_id"], write_scope="company"
        ) as conn:
            book = self._creation_book(conn, actor, payload, locked=True)
            request_fp = self._request_fingerprint(book["id"], book["period"], payload.dataset)
            existing = conn.execute(
                "SELECT * FROM tplus_export_batches WHERE firm_id=? AND company_id=? "
                "AND book_id=? AND idempotency_key=?",
                (actor.firm_id, book["company_id"], book["id"], payload.idempotency_key),
            ).fetchone()
            if existing is not None:
                if existing["request_fingerprint"] != request_fp:
                    raise AccountingError("导出幂等键已用于不同导出请求", 409)
                detail = self._batch_detail(conn, actor, existing, book=book)
                detail["idempotent_replay"] = True
                return detail
            build = self._build_export(conn, actor, book, payload.dataset)
            if (
                not payload.idempotency_key.startswith("handoff:")
                and payload.preview_digest is not None
                and self._preview(conn, actor, book, payload, build)["digest"]
                != payload.preview_digest
            ):
                raise AccountingError("导出来源或口径已变化，请重新预览", 409)
            # The enterprise write lock serializes concurrent keys. A duplicate file
            # may not displace its posted/unknown receipt or open another send path.
            previous = self._matching_batch(conn, book, payload.dataset, build)
            if previous is not None:
                if payload.idempotency_key.startswith("handoff:") and previous[
                    "idempotency_key"
                ].startswith("handoff:"):
                    if not self._reauthorized(conn, actor, book, previous, payload.idempotency_key):
                        self._audit(
                            conn,
                            actor,
                            book["id"],
                            "tplus_export.reauthorize",
                            previous["id"],
                            dict(
                                grant=payload.idempotency_key,
                                content_sha256=previous["content_sha256"],
                            ),
                        )
                detail = self._batch_detail(conn, actor, previous, book=book)
                detail["idempotent_replay"] = True
                return detail
            batch_id = uuid4().hex
            stamp = now()
            content_sha = _sha256(build["content_text"])
            filename = self._filename(payload.dataset, book["period"], batch_id, 1)
            authority_mode = authority_summary(conn, actor.firm_id, book["company_id"])["authority"]
            conn.execute(
                "INSERT INTO tplus_export_batches "
                "(id, firm_id, company_id, book_id, period, dataset, format_version, "
                "idempotency_key, request_fingerprint, current_version, status, content_sha256, "
                "filename, row_count, total_debit_cents, total_credit_cents, authority_mode, "
                "note, created_by, created_at, updated_by, updated_at, version) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    batch_id,
                    actor.firm_id,
                    book["company_id"],
                    book["id"],
                    book["period"],
                    payload.dataset,
                    FORMAT_VERSION,
                    payload.idempotency_key,
                    request_fp,
                    1,
                    "exported",
                    content_sha,
                    filename,
                    int(build["row_count"]),
                    int(build["total_debit_cents"]),
                    int(build["total_credit_cents"]),
                    authority_mode,
                    payload.note,
                    actor.user_id,
                    stamp,
                    actor.user_id,
                    stamp,
                    1,
                ),
            )
            conn.execute(
                "INSERT INTO tplus_export_versions "
                "(id, firm_id, company_id, batch_id, version, content_text, content_sha256, "
                "filename, row_count, total_debit_cents, total_credit_cents, reason, "
                "created_by, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    uuid4().hex,
                    actor.firm_id,
                    book["company_id"],
                    batch_id,
                    1,
                    build["content_text"],
                    content_sha,
                    filename,
                    int(build["row_count"]),
                    int(build["total_debit_cents"]),
                    int(build["total_credit_cents"]),
                    payload.note,
                    actor.user_id,
                    stamp,
                ),
            )
            self._insert_items(
                conn,
                {"firm_id": actor.firm_id, "company_id": book["company_id"]},
                batch_id,
                1,
                build["items"],
                stamp,
            )
            self._audit(
                conn,
                actor,
                book["id"],
                "tplus_export.batch_created",
                batch_id,
                {
                    "dataset": payload.dataset,
                    "batch_version": 1,
                    "content_sha256": content_sha,
                    "row_count": int(build["row_count"]),
                    "idempotency_key": payload.idempotency_key,
                },
            )
            row = conn.execute(
                "SELECT * FROM tplus_export_batches WHERE id=?", (batch_id,)
            ).fetchone()
            detail = self._batch_detail(conn, actor, row, book=book)
            detail["idempotent_replay"] = False
            return detail

    def rebuild_batch(self, actor, batch_id, payload: ExportBatchRebuild):
        pre = None
        with self.db.transaction(actor=actor) as conn:
            row = conn.execute(
                "SELECT * FROM tplus_export_batches WHERE id=?", (batch_id,)
            ).fetchone()
            if row is None:
                raise AccountingError("导出批次不存在或无权访问", 404)
            book = self.access.book(conn, actor, row["book_id"], "review")
            self._owned_batch(row, book)
            self._require_export_write(conn, book, "重建 T+ 导出批次")
            if row["idempotency_key"].startswith("handoff:"):
                raise AccountingError("交接批次必须重新复核，不能直接重建", 409)
            pre = _row_dict(book)
        with self.db.transaction(
            write=True, actor=actor, company_id=pre["company_id"], write_scope="company"
        ) as conn:
            row = conn.execute(
                "SELECT * FROM tplus_export_batches WHERE id=?", (batch_id,)
            ).fetchone()
            if row is None:
                raise AccountingError("导出批次不存在或无权访问", 404)
            book = self.access.book(conn, actor, row["book_id"], "review")
            self._owned_batch(row, book)
            self._require_export_write(conn, book, "重建 T+ 导出批次")
            if int(row["version"]) != int(payload.expected_version):
                raise AccountingError("导出批次已被更新，请刷新后重试", 409)
            if row["status"] == "receipt_matched":
                raise AccountingError("已回执匹配的批次不能重建；如确有变化请新建导出批次", 409)
            build = self._build_export(conn, actor, book, row["dataset"])
            content_sha = _sha256(build["content_text"])
            latest = conn.execute(
                "SELECT * FROM tplus_export_versions WHERE batch_id=? AND version=?",
                (batch_id, row["current_version"]),
            ).fetchone()
            if (
                latest is not None
                and latest["content_sha256"] == content_sha
                and int(latest["row_count"]) == int(build["row_count"])
                and int(latest["total_debit_cents"]) == int(build["total_debit_cents"])
                and int(latest["total_credit_cents"]) == int(build["total_credit_cents"])
            ):
                detail = self._batch_detail(conn, actor, row, book=book)
                detail["rebuilt"] = False
                detail["unchanged"] = True
                return detail
            new_version = int(row["current_version"]) + 1
            stamp = now()
            filename = self._filename(row["dataset"], row["period"], batch_id, new_version)
            conn.execute(
                "INSERT INTO tplus_export_versions "
                "(id, firm_id, company_id, batch_id, version, content_text, content_sha256, "
                "filename, row_count, total_debit_cents, total_credit_cents, reason, "
                "created_by, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    uuid4().hex,
                    row["firm_id"],
                    row["company_id"],
                    batch_id,
                    new_version,
                    build["content_text"],
                    content_sha,
                    filename,
                    int(build["row_count"]),
                    int(build["total_debit_cents"]),
                    int(build["total_credit_cents"]),
                    payload.reason,
                    actor.user_id,
                    stamp,
                ),
            )
            self._insert_items(
                conn,
                {"firm_id": row["firm_id"], "company_id": row["company_id"]},
                batch_id,
                new_version,
                build["items"],
                stamp,
            )
            conn.execute(
                "UPDATE tplus_export_batches SET current_version=?, content_sha256=?, "
                "filename=?, row_count=?, total_debit_cents=?, total_credit_cents=?, "
                "status='exported', updated_by=?, updated_at=?, version=version+1 "
                "WHERE id=? AND version=?",
                (
                    new_version,
                    content_sha,
                    filename,
                    int(build["row_count"]),
                    int(build["total_debit_cents"]),
                    int(build["total_credit_cents"]),
                    actor.user_id,
                    stamp,
                    batch_id,
                    int(row["version"]),
                ),
            )
            updated = conn.execute(
                "SELECT * FROM tplus_export_batches WHERE id=?", (batch_id,)
            ).fetchone()
            if updated is None or int(updated["version"]) != int(row["version"]) + 1:
                raise AccountingError("导出批次已被更新，请刷新后重试", 409)
            self._audit(
                conn,
                actor,
                row["book_id"],
                "tplus_export.batch_rebuilt",
                batch_id,
                {
                    "batch_version": new_version,
                    "content_sha256": content_sha,
                    "row_count": int(build["row_count"]),
                    "reason": payload.reason,
                },
            )
            detail = self._batch_detail(conn, actor, updated, book=book)
            detail["rebuilt"] = True
            detail["unchanged"] = False
            return detail

    # ---------------------------------------------------------- D3 receipts
    def _parse_receipt(self, content, batch_row, version_row, dataset):
        text = content.lstrip("\ufeff")
        try:
            rows = list(csv.reader(io.StringIO(text), strict=True))
        except csv.Error as exc:
            raise AccountingError("回执 CSV 引号或列格式错误", 422) from exc
        if not rows:
            raise AccountingError("回执文件为空", 422)
        header = [cell.strip() for cell in rows[0]]
        if header != RECEIPT_HEADERS:
            raise AccountingError(
                "回执表头不符合 T+ 回执标准格式，应为：" + ",".join(RECEIPT_HEADERS), 422
            )
        parsed = []
        seen = set()
        references = set()
        batch_version = int(batch_row["current_version"])
        for index, raw in enumerate(rows[1:], start=2):
            if not any((cell or "").strip() for cell in raw):
                continue
            if len(raw) != len(RECEIPT_HEADERS):
                raise AccountingError(
                    f"回执第 {index} 行列数不符（应为 {len(RECEIPT_HEADERS)} 列）", 422
                )
            cells = [cell.strip() for cell in raw]
            record = dict(zip(RECEIPT_HEADERS, cells))
            if record["批次编号"] != batch_row["id"]:
                raise AccountingError(f"回执第 {index} 行批次编号与批次不一致", 422)
            if record["批次版本"] != str(batch_version):
                raise AccountingError(f"回执第 {index} 行批次版本与当前版本不一致", 422)
            if record["内容指纹"].lower() != version_row["content_sha256"].lower():
                raise AccountingError(f"回执第 {index} 行内容指纹与导出版本不一致", 422)
            key = record["对象键"]
            if not key or len(key) > 200:
                raise AccountingError(f"回执第 {index} 行对象键缺失或过长", 422)
            if key in seen:
                raise AccountingError(f"回执第 {index} 行对象键重复：{key}", 422)
            seen.add(key)
            posted = dataset == "vouchers" and record["回执状态"] == "已记账"
            if posted or (dataset == "vouchers" and record["回执状态"] == "已接收"):
                record["回执状态"] = "成功"
            if record["回执状态"] not in RECEIPT_STATUSES:
                raise AccountingError(
                    f"回执第 {index} 行回执状态无效：请填写成功或失败，凭证也可填已接收或已记账",
                    422,
                )
            note = record["回执说明"]
            if len(note) > 500:
                raise AccountingError(f"回执第 {index} 行回执说明过长", 422)
            external_ref = record["外部引用"]
            if len(external_ref) > 120:
                raise AccountingError(f"回执第 {index} 行外部引用过长", 422)
            if dataset == "vouchers":
                if record["回执状态"] == "成功":
                    if not external_ref:
                        raise AccountingError(f"回执第 {index} 行缺少外部凭证号", 422)
                    if external_ref in references:
                        raise AccountingError(f"回执第 {index} 行外部凭证号重复，请核对", 422)
                    references.add(external_ref)
                if record["期末余额"] != "":
                    raise AccountingError(f"凭证回执第 {index} 行期末余额列必须留空", 422)
                debit = _parse_money_cents(
                    record["借方金额"], "借方金额", index, allow_negative=False
                )
                credit = _parse_money_cents(
                    record["贷方金额"], "贷方金额", index, allow_negative=False
                )
                closing = None
            elif dataset == "trial_balance":
                if record["借方金额"] != "" or record["贷方金额"] != "":
                    raise AccountingError(
                        f"余额表回执第 {index} 行借方金额/贷方金额列必须留空", 422
                    )
                closing = _parse_money_cents(
                    record["期末余额"], "期末余额", index, allow_negative=True
                )
                debit = None
                credit = None
            else:
                raise AccountingError("导出批次的数据集不支持回执", 422)
            parsed.append(
                {
                    "item_key": key,
                    "external_ref": external_ref,
                    "receipt_status": record["回执状态"],
                    "posted": posted,
                    "note": note,
                    "debit_cents": debit,
                    "credit_cents": credit,
                    "closing_cents": closing,
                    "row_number": index,
                }
            )
        if not parsed:
            raise AccountingError("回执没有数据行", 422)
        # A template (including older, prefilled exports) contains only internal
        # identifiers. A successful reconciliation needs an external reference.
        internal = {batch_row["id"].casefold(), version_row["content_sha256"].casefold()}
        internal.update(key.casefold() for key in seen)
        for item in parsed:
            ref = item["external_ref"]
            if item["receipt_status"] == "成功" and (not ref or ref.casefold() in internal):
                raise AccountingError(
                    f"回执第 {item['row_number']} 行请填写实际外部引用，不能使用本系统的批次、指纹或对象键",
                    422,
                )
        return parsed

    @staticmethod
    def _item_label(kind, payload, item_key):
        if kind == "voucher":
            return f"凭证 {payload.get('voucher_type', '')}-{payload.get('voucher_no', '')}".strip()
        if kind == "account":
            return f"科目 {payload.get('code', '')} {payload.get('name', '')}".strip()
        return item_key

    def _pool_event(
        self, conn, firm_id, company_id, item_id, action, actor, note, at, payload=None
    ):
        sequence = conn.execute(
            "SELECT COALESCE(MAX(sequence), 0) + 1 FROM exception_pool_events WHERE item_id=?",
            (item_id,),
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO exception_pool_events "
            "(id, firm_id, company_id, item_id, sequence, action, actor_id, note, "
            "from_status, to_status, payload_json, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,NULL,NULL,?,?)",
            (
                uuid4().hex,
                firm_id,
                company_id,
                item_id,
                int(sequence),
                action,
                actor.user_id,
                (note or "")[:1000],
                json.dumps(payload or {}, ensure_ascii=False, sort_keys=True),
                at,
            ),
        )

    def _ensure_pool_item(
        self,
        conn,
        actor,
        *,
        company_id,
        book_id,
        dedup_key,
        title,
        category,
        source_id,
        source_ref,
        detail,
        at,
    ):
        firm_id = actor.firm_id
        existing = conn.execute(
            "SELECT id FROM exception_pool_items WHERE firm_id=? AND company_id=? AND dedup_key=?",
            (firm_id, company_id, dedup_key),
        ).fetchone()
        if existing is not None:
            conn.execute(
                "UPDATE exception_pool_items SET last_seen_at=?, updated_at=?, updated_by=? "
                "WHERE id=?",
                (at, at, actor.user_id, existing["id"]),
            )
            self._pool_event(
                conn,
                firm_id,
                company_id,
                existing["id"],
                "commented",
                actor,
                f"T+ 导出差异再次登记：{detail}",
                at,
                {"source_ref": source_ref},
            )
            return existing["id"], False
        item_id = "epi_" + uuid4().hex[:24]
        title = title.strip()[:200]
        if len(title) < 2:
            title = (title + " 异常")[:200]
        detail = (detail or title)[:1000]
        conn.execute(
            "INSERT INTO exception_pool_items "
            "(id, firm_id, company_id, book_id, dedup_key, source_type, source_id, "
            "source_ref, title, category, severity, status, priority, assignee_id, "
            "due_at, first_seen_at, last_seen_at, resolved_at, resolved_by, "
            "resolution_code, resolution_note, version, created_by, created_at, "
            "updated_by, updated_at) "
            "VALUES (?,?,?,?,?, 'tplus_export', ?, ?, ?, ?, 'blocking', 'open', 'high', "
            "NULL, NULL, ?, ?, NULL, NULL, NULL, NULL, 1, ?, ?, ?, ?)",
            (
                item_id,
                firm_id,
                company_id,
                book_id,
                dedup_key[:200],
                source_id,
                (source_ref or "")[:200],
                title,
                category,
                at,
                at,
                actor.user_id,
                at,
                actor.user_id,
                at,
            ),
        )
        conn.execute(
            "INSERT INTO exception_pool_sources "
            "(id, firm_id, company_id, item_id, source_type, source_id, source_ref, "
            "detail, linked_by, linked_at) VALUES (?,?,?,?, 'tplus_export', ?, ?, ?, ?, ?)",
            (
                uuid4().hex,
                firm_id,
                company_id,
                item_id,
                source_id,
                (source_ref or "")[:200],
                detail[:1000],
                actor.user_id,
                at,
            ),
        )
        self._pool_event(
            conn,
            firm_id,
            company_id,
            item_id,
            "collected",
            actor,
            detail,
            at,
            {"source_ref": source_ref},
        )
        return item_id, True

    def _difference_text(self, dataset, result, item_row, parsed, item_payload):
        if result == "amount_diff":
            if dataset == "vouchers":
                return (
                    f"回执借方 {cents_to_money(parsed['debit_cents'])} / 贷方 "
                    f"{cents_to_money(parsed['credit_cents'])} 与导出借方 "
                    f"{cents_to_money(int(item_row['debit_cents']))} / 贷方 "
                    f"{cents_to_money(int(item_row['credit_cents']))} 不一致（逐分核对）"
                )
            return (
                f"回执期末余额 {signed_cents_to_money(parsed['closing_cents'])} 与导出期末余额 "
                f"{signed_cents_to_money(int(item_row['amount_cents']))} 不一致（逐分核对）"
            )
        if result == "missing":
            return "T+ 回执未包含该导出对象，差异未解决，不自动重推"
        if result == "extra":
            return (
                "T+ 回执多出导出中不存在的对象，"
                f"外部引用 {parsed['external_ref'] or '无'}，"
                f"回执说明 {parsed['note'] or '无'}"
            )
        if result == "rejected":
            return f"T+ 回执状态为失败：{parsed['note'] or '未说明原因'}"
        return ""

    @staticmethod
    def _carry_matches(conn, book, prior, submitted):
        # Preserve the actual CSV unchanged. Carry only verified lines from this
        # exact batch version, never outstanding, unknown or refused items.
        previous = prior[0]["id"] if prior else None
        verified = conn.execute(
            "SELECT ri.receipt_id,ri.item_key,ri.external_ref,ri.reported_debit_cents,"
            "ri.reported_credit_cents FROM tplus_export_receipt_items ri "
            "JOIN tplus_export_batches b ON b.id=ri.batch_id "
            "WHERE b.book_id=? AND b.dataset='vouchers' AND ri.result='matched' "
            "AND ri.external_ref<>''",
            (book["id"],),
        ).fetchall()
        for r in verified:
            key = r["item_key"]
            entry = submitted.get(key)
            if entry and (
                entry["receipt_status"] != "成功"
                or entry["external_ref"] != r["external_ref"]
                or entry["debit_cents"] != r["reported_debit_cents"]
                or entry["credit_cents"] != r["reported_credit_cents"]
            ):
                raise AccountingError("已匹配凭证的外部编号或金额变化，请人工查证", 409)
            if r["receipt_id"] == previous and not entry:
                submitted[key] = dict(
                    item_key=key,
                    external_ref=r["external_ref"],
                    debit_cents=r["reported_debit_cents"],
                    credit_cents=r["reported_credit_cents"],
                    closing_cents=None,
                    receipt_status="成功",
                    note="沿用同版已核对回执 " + previous,
                )
        refs = {}
        for item in submitted.values():
            if item["receipt_status"] == "成功":
                if item["external_ref"] in refs:
                    raise AccountingError("外部凭证号已用于其他凭证", 409)
                refs[item["external_ref"]] = item["item_key"]
        for r in verified:
            if r["external_ref"] in refs and refs[r["external_ref"]] != r["item_key"]:
                raise AccountingError("外部凭证号已用于其他凭证", 409)

    def submit_receipt(self, actor, batch_id, payload: ReceiptSubmit):
        with self.db.transaction(actor=actor) as conn:
            row = conn.execute(
                "SELECT * FROM tplus_export_batches WHERE id=?", (batch_id,)
            ).fetchone()
            if row is None:
                raise AccountingError("导出批次不存在或无权访问", 404)
            book = self.access.book(conn, actor, row["book_id"], "read")
            self._owned_batch(row, book)
            self._require_batch_write(conn, actor, book, row)
            pre_company = book["company_id"]
        with self.db.transaction(
            write=True, actor=actor, company_id=pre_company, write_scope="company"
        ) as conn:
            row = conn.execute(
                "SELECT * FROM tplus_export_batches WHERE id=?", (batch_id,)
            ).fetchone()
            if row is None:
                raise AccountingError("导出批次不存在或无权访问", 404)
            book = self.access.book(conn, actor, row["book_id"], "read")
            self._owned_batch(row, book)
            self._require_batch_write(conn, actor, book, row)
            batch_version = int(row["current_version"])
            receipt_sha = _sha256(payload.content)
            existing_rows = conn.execute(
                "SELECT * FROM tplus_export_receipts WHERE batch_id=? AND batch_version=? "
                "ORDER BY received_at DESC, id DESC",
                (batch_id, batch_version),
            ).fetchall()
            for existing in existing_rows:
                if existing["receipt_sha256"] == receipt_sha:
                    receipt = self._receipt_view(conn, existing, include_items=True)
                    return {
                        "batch": self._batch_view(conn, row),
                        "receipt": receipt,
                        "differences": receipt["differences"],
                        "idempotent_replay": True,
                        "ledger_authority": authority_summary(
                            conn, actor.firm_id, row["company_id"]
                        ),
                        "connectivity": "batch_file_no_realtime",
                        "boundary_note": TPLUS_CONNECTIVITY_NOTE,
                    }
            if any(item["receipt_ref"] == payload.receipt_ref for item in existing_rows):
                raise AccountingError("回执引用已使用，请核对原文件，变更需新编号", 409)
            matched = any(item["result_status"] == "matched" for item in existing_rows)
            version_row = conn.execute(
                "SELECT * FROM tplus_export_versions WHERE batch_id=? AND version=?",
                (batch_id, batch_version),
            ).fetchone()
            if version_row is None:
                raise AccountingError("导出批次版本不存在", 409)
            parsed_rows = self._parse_receipt(payload.content, row, version_row, row["dataset"])
            parsed_by_key = {entry["item_key"]: entry for entry in parsed_rows}
            if matched and (
                row["dataset"] != "vouchers" or not all(x["posted"] for x in parsed_rows)
            ):
                raise AccountingError("该批次版本回执已逐项匹配，只能补已记账依据", 409)
            if row["dataset"] == "vouchers":
                previous_posts = posted_keys(conn, batch_id, batch_version)
                if any(x["item_key"] in previous_posts and not x["posted"] for x in parsed_rows):
                    raise AccountingError("已有记账依据，不可回退状态", 409)
                if not self.current_voucher_export_matches(conn, book, row):
                    raise AccountingError("凭证集合已变化，请先人工核对旧批次及回执", 409)
                self._carry_matches(conn, book, existing_rows, parsed_by_key)
            export_items = conn.execute(
                "SELECT * FROM tplus_export_items WHERE batch_id=? AND batch_version=? "
                "ORDER BY row_no, item_key",
                (batch_id, batch_version),
            ).fetchall()
            export_by_key = {item["item_key"]: item for item in export_items}
            results = []
            for item in export_items:
                key = item["item_key"]
                payload_json = json.loads(item["payload_json"] or "{}")
                label = self._item_label(item["kind"], payload_json, key)
                parsed = parsed_by_key.get(key)
                if parsed is None:
                    result = "missing"
                    detail = self._difference_text(
                        row["dataset"], result, item, {"external_ref": "", "note": ""}, payload_json
                    )
                    results.append(
                        {
                            "item_key": key,
                            "external_ref": "",
                            "parsed": None,
                            "receipt_status": "",
                            "note": "T+ 回执未包含该对象",
                            "result": result,
                            "detail": detail,
                            "label": label,
                        }
                    )
                    continue
                if parsed["receipt_status"] == "失败":
                    result = "rejected"
                elif row["dataset"] == "vouchers":
                    if parsed["debit_cents"] != int(item["debit_cents"]) or parsed[
                        "credit_cents"
                    ] != int(item["credit_cents"]):
                        result = "amount_diff"
                    else:
                        result = "matched"
                else:
                    if parsed["closing_cents"] != int(item["amount_cents"]):
                        result = "amount_diff"
                    else:
                        result = "matched"
                detail = (
                    self._difference_text(row["dataset"], result, item, parsed, payload_json)
                    if result != "matched"
                    else ""
                )
                results.append(
                    {
                        "item_key": key,
                        "external_ref": parsed["external_ref"],
                        "parsed": parsed,
                        "receipt_status": parsed["receipt_status"],
                        "note": parsed["note"],
                        "result": result,
                        "detail": detail,
                        "label": label,
                    }
                )
            for entry in parsed_rows:
                key = entry["item_key"]
                if key in export_by_key:
                    continue
                results.append(
                    {
                        "item_key": key,
                        "external_ref": entry["external_ref"],
                        "parsed": entry,
                        "receipt_status": entry["receipt_status"],
                        "note": entry["note"],
                        "result": "extra",
                        "detail": self._difference_text(
                            row["dataset"],
                            "extra",
                            {"debit_cents": 0, "credit_cents": 0, "amount_cents": 0},
                            entry,
                            {},
                        ),
                        "label": f"对象 {key}",
                    }
                )
            matched_count = sum(1 for r in results if r["result"] == "matched")
            diff_count = len(results) - matched_count
            result_status = "matched" if diff_count == 0 else "diff"
            if matched and diff_count:
                raise AccountingError("补录记账结果必须与已接收明细一致", 409)
            stamp = now()
            receipt_id = uuid4().hex
            receipt_item_ids = [uuid4().hex for _ in results]
            exception_ids = []
            for result, receipt_item_id in zip(results, receipt_item_ids):
                if result["result"] == "matched":
                    exception_ids.append(None)
                    continue
                category = DIFF_CATEGORY[result["result"]]
                title = (
                    f"T+ 回执差异（{RECEIPT_RESULT_LABELS[result['result']]}）：{result['label']}"
                )
                dedup_key = (f"tplus_export:{batch_id}:v{batch_version}:{result['item_key']}")[:200]
                source_ref = (
                    f"T+批次 {batch_id} v{batch_version} 回执 {payload.receipt_ref} "
                    f"对象 {result['item_key']}"
                )[:200]
                pool_id, _created = self._ensure_pool_item(
                    conn,
                    actor,
                    company_id=row["company_id"],
                    book_id=row["book_id"],
                    dedup_key=dedup_key,
                    title=title,
                    category=category,
                    source_id=receipt_item_id,
                    source_ref=source_ref,
                    detail=result["detail"] or result["note"] or "T+ 回执差异",
                    at=stamp,
                )
                exception_ids.append(pool_id)
            conn.execute(
                "INSERT INTO tplus_export_receipts "
                "(id, firm_id, company_id, batch_id, batch_version, receipt_ref, "
                "receipt_sha256, content_text, result_status, matched_count, diff_count, "
                "item_count, note, received_by, received_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    receipt_id,
                    row["firm_id"],
                    row["company_id"],
                    batch_id,
                    batch_version,
                    payload.receipt_ref,
                    receipt_sha,
                    payload.content,
                    result_status,
                    matched_count,
                    diff_count,
                    len(results),
                    payload.note,
                    actor.user_id,
                    stamp,
                ),
            )
            for result, receipt_item_id, exception_id in zip(
                results, receipt_item_ids, exception_ids
            ):
                parsed = result["parsed"]
                conn.execute(
                    "INSERT INTO tplus_export_receipt_items "
                    "(id, firm_id, company_id, receipt_id, batch_id, batch_version, item_key, "
                    "external_ref, reported_debit_cents, reported_credit_cents, "
                    "reported_closing_cents, receipt_status, result, note, "
                    "exception_item_id, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        receipt_item_id,
                        row["firm_id"],
                        row["company_id"],
                        receipt_id,
                        batch_id,
                        batch_version,
                        result["item_key"],
                        result["external_ref"],
                        parsed["debit_cents"] if parsed else None,
                        parsed["credit_cents"] if parsed else None,
                        parsed["closing_cents"] if parsed else None,
                        result["receipt_status"],
                        result["result"],
                        (result["note"] or "")[:500],
                        exception_id,
                        stamp,
                    ),
                )
            new_status = "receipt_matched" if diff_count == 0 else "receipt_diff"
            conn.execute(
                "UPDATE tplus_export_batches SET status=?, updated_by=?, updated_at=?, "
                "version=version+1 WHERE id=? AND version=?",
                (new_status, actor.user_id, stamp, batch_id, int(row["version"])),
            )
            updated = conn.execute(
                "SELECT * FROM tplus_export_batches WHERE id=?", (batch_id,)
            ).fetchone()
            if updated is None or int(updated["version"]) != int(row["version"]) + 1:
                raise AccountingError("导出批次已被更新，请刷新后重试", 409)
            from ..exception_pool.inspections import schedule

            schedule(conn, actor, book)
            self._audit(
                conn,
                actor,
                row["book_id"],
                "tplus_export.receipt_registered",
                batch_id,
                {
                    "receipt_id": receipt_id,
                    "batch_version": batch_version,
                    "source": "manual_registration",
                    "external_verified": False,
                    "result_status": result_status,
                    "matched_count": matched_count,
                    "diff_count": diff_count,
                    "receipt_ref": payload.receipt_ref,
                },
            )
            receipt_row = conn.execute(
                "SELECT * FROM tplus_export_receipts WHERE id=?", (receipt_id,)
            ).fetchone()
            receipt = self._receipt_view(conn, receipt_row, include_items=True)
            return {
                "batch": self._batch_view(conn, updated),
                "receipt": receipt,
                "differences": receipt["differences"],
                "idempotent_replay": False,
                "ledger_authority": authority_summary(conn, actor.firm_id, row["company_id"]),
                "connectivity": "batch_file_no_realtime",
                "boundary_note": TPLUS_CONNECTIVITY_NOTE,
            }

    def rejected_file(self, actor, batch_id, version):
        with self.db.transaction(actor=actor) as conn:
            row = conn.execute(
                "SELECT * FROM tplus_export_batches WHERE id=?", (batch_id,)
            ).fetchone()
            if not row or row["dataset"] != "vouchers":
                raise AccountingError("找不到凭证批次", 404)
            book = self.access.book(conn, actor, row["book_id"], "read")
            self._owned_batch(row, book)
            self._require_batch_write(conn, actor, book, row)
            data = self._batch_detail(conn, actor, row, book=book)
            if not data["content_available"] or row["version"] != version:
                raise AccountingError("批次或回执已变化，请刷新核对", 409)
            keys = {item["item_key"] for item in data["items"] if item["stage"] == "rejected"}
            if not keys:
                raise AccountingError("没有明确拒收的凭证，待核实项目不得重送", 409)
            previous = conn.execute(
                "SELECT DISTINCT i.item_key FROM tplus_export_receipt_items i JOIN tplus_export_batches b ON b.id=i.batch_id WHERE b.book_id=? AND i.result='matched'",
                (book["id"],),
            ).fetchall()
            if any(x["item_key"] in keys for x in previous):
                raise AccountingError("其他回执已接收相关凭证，请先人工核实", 409)
            source = data["content"]["content"]
            if _sha256(source) != row["content_sha256"]:
                raise AccountingError("文件摘要已变化，请人工核实", 409)
            rows = csv.reader(io.StringIO(source))
            out = io.StringIO(newline="")
            writer = csv.writer(out)
            writer.writerow(next(rows))
            writer.writerows(r for r in rows if r[0] in keys)
            return dict(
                content=out.getvalue(),
                filename="rejected-" + row["filename"],
                count=len(keys),
                version=version,
            )

    def list_receipts(self, actor, batch_id):
        with self.db.transaction(actor=actor) as conn:
            row = conn.execute(
                "SELECT * FROM tplus_export_batches WHERE id=?", (batch_id,)
            ).fetchone()
            if row is None:
                raise AccountingError("导出批次不存在或无权访问", 404)
            book = self.access.book(conn, actor, row["book_id"], "read")
            self._owned_batch(row, book)
            allowed, reason = self._batch_content_access(conn, book)
            if not allowed:
                raise AccountingError(reason, 403)
            if row["idempotency_key"].startswith("handoff:"):
                self._require_batch_write(conn, actor, book, row)
            rows = conn.execute(
                "SELECT * FROM tplus_export_receipts WHERE batch_id=? "
                "ORDER BY batch_version DESC, received_at DESC",
                (batch_id,),
            ).fetchall()
            return {
                "batch_id": batch_id,
                "receipts": [
                    self._receipt_view(conn, receipt_row, include_items=True)
                    for receipt_row in rows
                ],
            }
