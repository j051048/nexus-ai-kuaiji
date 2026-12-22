"""Document chain service: headers, lines, state machine and audit events.

Approved documents can request formal vouchers through the independent manual
review chain.  Posting and reversal are recorded in
``accounting_document_vouchers`` and keep the document and voucher immutable.
"""

import json
import logging
from types import SimpleNamespace
from uuid import uuid4

from ..accounting.access import AccessControl
from ..accounting.domain import AccountingError
from ..accounting.invariants import MAX_CENTS
from ..accounting.models import cents_to_money, money_to_cents
from ..accounting.review_policy import ReviewPolicyService
from ..accounting.review_policy_models import (
    ManualReviewApproval,
    ManualReviewPost,
    ManualReviewWithdrawal,
)
from ..accounting.service import now
from ..exception_pool.telemetry import record_metric_event
from ..posting.manual_review import ManualReviewService
from ..posting.models import ManualLine, ManualVoucher
from .models import (
    ACTION_LABELS,
    DOCUMENT_TYPES,
    EXCEPTION_CATEGORIES,
    STATUS_LABELS,
    VOUCHER_KINDS,
    canonical_payload,
    DocumentReversalRequest,
    DocumentVoucherRequest,
)
from .numbering import allocate_document_number

logger = logging.getLogger(__name__)

SUBMITTABLE_STATUSES = ("draft", "rejected")
CANCELLABLE_STATUSES = ("draft", "submitted", "rejected")
REVIEW_PERMISSION = "review"
VOUCHER_STAGE_LABELS = {
    "pending": "待复核",
    "approved": "已复核待记账",
    "posted": "已记账",
    "withdrawn": "已撤回",
}
REPORT_STAGE_LABELS = {
    "not_requested": "未申请生成",
    "withdrawn": "申请已撤回",
    "pending": "待复核",
    "approved": "已复核待记账",
    "posted": "已记账",
    "reversed": "已红冲",
}


class DocumentService:
    def __init__(self, db):
        self.db = db
        self.access = AccessControl()
        self.review_policy = ReviewPolicyService(db)

    # ------------------------------------------------------------------ scope
    def _scope(self, actor, book_id, capability="read"):
        with self.db.transaction(actor=actor) as conn:
            return self.access.book(conn, actor, book_id, capability)["company_id"]

    def _require_open_period(self, conn, book_id, period):
        row = conn.execute(
            "SELECT status FROM periods WHERE book_id=? AND period=?",
            (book_id, period),
        ).fetchone()
        if row is None:
            raise AccountingError("会计期间不存在或尚未开放", 409)
        if row["status"] != "open":
            raise AccountingError("会计期间已关闭，不能新增或修改单据", 409)

    def _require_document(self, conn, book, document_id, *, for_update=False):
        sql = (
            "SELECT * FROM accounting_documents WHERE id=? AND book_id=? "
            "AND firm_id=? AND company_id=?"
        )
        if for_update and self.db.dialect == "postgres":
            sql += " FOR UPDATE"
        row = conn.execute(
            sql, (document_id, book["id"], book["firm_id"], book["company_id"])
        ).fetchone()
        if row is None:
            raise AccountingError("单据不存在或无权访问", 404)
        return row

    @staticmethod
    def _require_version(row, expected_version):
        if row["version"] != expected_version:
            raise AccountingError("单据已被更新，请刷新后重试", 409)

    @staticmethod
    def _line_total(lines):
        total = 0
        for line in lines:
            if line.direction != "debit":
                continue
            total += money_to_cents(line.amount)
            if total > MAX_CENTS:
                raise AccountingError("单据金额超出允许范围", 422)
        if total <= 0:
            raise AccountingError("单据至少需要一行借方正金额明细", 422)
        return total

    @staticmethod
    def _insert_lines(conn, firm_id, company_id, document_id, lines):
        for index, line in enumerate(lines, start=1):
            conn.execute(
                "INSERT INTO accounting_document_lines "
                "(id, firm_id, company_id, document_id, line_no, summary, "
                "account_code, direction, amount_cents, payload_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    uuid4().hex,
                    firm_id,
                    company_id,
                    document_id,
                    index,
                    line.summary,
                    line.account_code,
                    line.direction,
                    money_to_cents(line.amount),
                    canonical_payload(line.payload),
                ),
            )

    def _append_event(
        self,
        conn,
        firm_id,
        company_id,
        document_id,
        action,
        from_status,
        to_status,
        actor,
        note,
        at,
    ):
        sequence = conn.execute(
            "SELECT COALESCE(MAX(sequence), 0) + 1 FROM accounting_document_events "
            "WHERE document_id=?",
            (document_id,),
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO accounting_document_events "
            "(id, firm_id, company_id, document_id, sequence, action, from_status, "
            "to_status, actor_id, actor_firm_id, note, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                uuid4().hex,
                firm_id,
                company_id,
                document_id,
                int(sequence),
                action,
                from_status,
                to_status,
                actor.user_id,
                actor.firm_id,
                note,
                at,
            ),
        )

    # ---------------------------------------------------------------- mapping
    def _serialize(self, row, line_count):
        return {
            "id": row["id"],
            "firm_id": row["firm_id"],
            "company_id": row["company_id"],
            "book_id": row["book_id"],
            "document_type": row["document_type"],
            "document_type_label": DOCUMENT_TYPES.get(row["document_type"], row["document_type"]),
            "document_no": row["document_no"],
            "period": row["period"],
            "document_date": row["document_date"],
            "summary": row["summary"],
            "counterparty": row["counterparty"],
            "currency": row["currency"],
            "total_amount_cents": row["total_amount_cents"],
            "total_amount": cents_to_money(row["total_amount_cents"]),
            "status": row["status"],
            "status_label": STATUS_LABELS.get(row["status"], row["status"]),
            "version": row["version"],
            "reversal_of_id": row["reversal_of_id"],
            "line_count": int(line_count),
            "created_by": row["created_by"],
            "created_at": row["created_at"],
            "updated_by": row["updated_by"],
            "updated_at": row["updated_at"],
            "submitted_by": row["submitted_by"],
            "submitted_at": row["submitted_at"],
            "reviewed_by": row["reviewed_by"],
            "reviewed_at": row["reviewed_at"],
            "review_note": row["review_note"],
            "cancelled_by": row["cancelled_by"],
            "cancelled_at": row["cancelled_at"],
            "cancel_reason": row["cancel_reason"],
        }

    def _line_rows(self, conn, document_id):
        rows = conn.execute(
            "SELECT * FROM accounting_document_lines WHERE document_id=? ORDER BY line_no",
            (document_id,),
        ).fetchall()
        lines = []
        for row in rows:
            try:
                payload = json.loads(row["payload_json"])
            except (TypeError, ValueError):
                payload = {}
            lines.append(
                {
                    "id": row["id"],
                    "line_no": row["line_no"],
                    "summary": row["summary"],
                    "account_code": row["account_code"],
                    "direction": row["direction"],
                    "direction_label": "借" if row["direction"] == "debit" else "贷",
                    "amount_cents": row["amount_cents"],
                    "amount": cents_to_money(row["amount_cents"]),
                    "payload": payload,
                }
            )
        return lines

    def _event_rows(self, conn, document_id):
        rows = conn.execute(
            "SELECT * FROM accounting_document_events WHERE document_id=? ORDER BY sequence",
            (document_id,),
        ).fetchall()
        return [
            {
                "id": row["id"],
                "sequence": row["sequence"],
                "action": row["action"],
                "action_label": ACTION_LABELS.get(row["action"], row["action"]),
                "from_status": row["from_status"],
                "from_status_label": STATUS_LABELS.get(row["from_status"])
                if row["from_status"]
                else None,
                "to_status": row["to_status"],
                "to_status_label": STATUS_LABELS.get(row["to_status"]),
                "actor_id": row["actor_id"],
                "actor_firm_id": row["actor_firm_id"],
                "note": row["note"],
                "created_at": row["created_at"],
            }
            for row in rows
        ]

    # --------------------------------------------------------------- vouchers
    @staticmethod
    def _voucher_link(conn, document_id, kind):
        return conn.execute(
            "SELECT * FROM accounting_document_vouchers WHERE document_id=? AND kind=?",
            (document_id, kind),
        ).fetchone()

    @staticmethod
    def _voucher_request(conn, link):
        request = conn.execute(
            "SELECT * FROM manual_review_requests WHERE id=? AND book_id=?",
            (link["review_request_id"], link["book_id"]),
        ).fetchone()
        if request is None:
            raise AccountingError("单据凭证的手工复核请求不存在", 409)
        return request

    @staticmethod
    def _voucher_withdrawal(conn, link):
        return conn.execute(
            "SELECT * FROM manual_review_withdrawals WHERE request_id=? AND book_id=?",
            (link["review_request_id"], link["book_id"]),
        ).fetchone()

    @staticmethod
    def _posting_voucher(conn, link, request):
        if link["voucher_id"] is not None:
            voucher = conn.execute(
                "SELECT * FROM vouchers WHERE id=? AND book_id=?",
                (link["voucher_id"], link["book_id"]),
            ).fetchone()
            if voucher is None:
                raise AccountingError("单据凭证已记账但正式凭证不存在", 409)
            return voucher
        return conn.execute(
            "SELECT * FROM vouchers WHERE review_request_id=? AND book_id=?",
            (link["review_request_id"], link["book_id"]),
        ).fetchone()

    def _voucher_link_view(self, conn, link):
        request = self._voucher_request(conn, link)
        withdrawal = self._voucher_withdrawal(conn, link)
        voucher = self._posting_voucher(conn, link, request)
        if voucher is not None:
            stage = "posted"
        elif withdrawal is not None:
            stage = "withdrawn"
        else:
            stage = request["status"]
        try:
            content = json.loads(request["content_json"])
        except (TypeError, ValueError):
            content = {}
        preview_lines = []
        for line in content.get("lines") or []:
            if not isinstance(line, dict):
                continue
            account = conn.execute(
                "SELECT code, name FROM ledger_account_versions WHERE account_id=? AND version=?",
                (line.get("account_id"), line.get("account_version")),
            ).fetchone()
            preview_lines.append(
                {
                    "account_id": line.get("account_id"),
                    "account_version": line.get("account_version"),
                    "account_code": account["code"] if account else None,
                    "account_name": account["name"] if account else None,
                    "debit": line.get("debit", "0.00"),
                    "credit": line.get("credit", "0.00"),
                    "auxiliary_values": line.get("auxiliary_values") or {},
                    "source_ref": line.get("source_ref") or "",
                }
            )
        voucher_view = None
        if voucher is not None:
            amount_cents = int(
                conn.execute(
                    "SELECT COALESCE(SUM(debit_cents),0) FROM voucher_lines WHERE voucher_id=?",
                    (voucher["id"],),
                ).fetchone()[0]
            )
            voucher_view = {
                "id": voucher["id"],
                "voucher_type": voucher["voucher_type"],
                "voucher_no": int(voucher["voucher_no"]),
                "voucher_no_label": f"{voucher['voucher_type']}字{int(voucher['voucher_no'])}号",
                "voucher_date": voucher["voucher_date"],
                "period": voucher["period"],
                "description": voucher["description"],
                "status": voucher["status"],
                "amount_cents": amount_cents,
                "amount": cents_to_money(amount_cents),
                "posted_by": voucher["posted_by"],
                "posted_at": voucher["posted_at"],
            }
        return {
            "kind": link["kind"],
            "kind_label": VOUCHER_KINDS.get(link["kind"], link["kind"]),
            "attempt": int(link["attempt"]),
            "review_request_id": link["review_request_id"],
            "request_version": int(request["version"]),
            "status": stage,
            "status_label": VOUCHER_STAGE_LABELS.get(stage, stage),
            "request_status": request["status"],
            "prepared_by": request["prepared_by"],
            "prepared_name": ReviewPolicyService._name(conn, request["prepared_by"]),
            "prepared_at": request["created_at"],
            "reviewed_by": request["reviewed_by"],
            "reviewed_name": ReviewPolicyService._name(conn, request["reviewed_by"])
            if request["reviewed_by"]
            else None,
            "reviewed_at": request["reviewed_at"],
            "review_reason": request["review_reason"] or "",
            "withdrawn": withdrawal is not None,
            "withdrawal_reason": withdrawal["reason"] if withdrawal else None,
            "preview": {
                "voucher_date": content.get("voucher_date"),
                "voucher_type": content.get("voucher_type"),
                "description": content.get("description"),
                "relation_kind": content.get("relation_kind"),
                "original_voucher_id": content.get("original_voucher_id"),
                "reason": content.get("reason"),
                "lines": preview_lines,
            },
            "voucher": voucher_view,
        }

    def _existing_voucher_detail(self, conn, row, kind):
        link = self._voucher_link(conn, row["id"], kind)
        if link is None:
            return None
        request = self._voucher_request(conn, link)
        voucher = self._posting_voucher(conn, link, request)
        withdrawal = self._voucher_withdrawal(conn, link)
        if voucher is not None or withdrawal is None:
            return self._detail(conn, row)
        return None

    def _posted_voucher_detail(self, conn, row, kind):
        link = self._voucher_link(conn, row["id"], kind)
        if link is None:
            return None
        voucher = self._posting_voucher(conn, link, self._voucher_request(conn, link))
        if voucher is None:
            return None
        return self._detail(conn, row)

    def _store_voucher_request(
        self, conn, actor, book, document_id, kind, attempt, review_request_id
    ):
        link = self._voucher_link(conn, document_id, kind)
        if link is None:
            conn.execute(
                "INSERT INTO accounting_document_vouchers "
                "(id, firm_id, company_id, book_id, document_id, kind, attempt, "
                "review_request_id, created_by, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    uuid4().hex,
                    book["firm_id"],
                    book["company_id"],
                    book["id"],
                    document_id,
                    kind,
                    attempt,
                    review_request_id,
                    actor.user_id,
                    now(),
                ),
            )
            return
        if link["voucher_id"] is not None:
            raise AccountingError("单据凭证已记账，不能重新申请", 409)
        conn.execute(
            "UPDATE accounting_document_vouchers SET attempt=?, review_request_id=? WHERE id=?",
            (attempt, review_request_id, link["id"]),
        )

    def _build_document_voucher(self, conn, row, policy, attempt):
        accounts = conn.execute(
            "SELECT a.id AS account_id, a.current_version AS account_version, "
            "v.code, v.name FROM ledger_accounts a "
            "JOIN ledger_account_versions v ON v.account_id=a.id "
            "AND v.version=a.current_version "
            "WHERE a.ledger_id=? AND a.status='active' AND v.status='active' "
            "AND v.is_leaf=1",
            (policy["ledger_id"],),
        ).fetchall()
        by_code = {}
        for account in accounts:
            by_code.setdefault(account["code"], []).append(account)
        lines = self._line_rows(conn, row["id"])
        groups = {}
        order = []
        for line in lines:
            code = (line["account_code"] or "").strip()
            if not code:
                raise AccountingError(f"第 {line['line_no']} 行缺少科目编码，不能生成凭证", 422)
            choices = by_code.get(code, [])
            if not choices:
                raise AccountingError(f"科目 {code} 在当前长期账套中未启用或不是末级科目", 422)
            if len(choices) > 1:
                raise AccountingError(f"科目 {code} 在当前长期账套中不唯一，无法生成凭证", 409)
            account = choices[0]
            auxiliary = line["payload"] if isinstance(line["payload"], dict) else {}
            auxiliary_key = json.dumps(
                auxiliary, ensure_ascii=False, sort_keys=True, separators=(",", ":")
            )
            key = (account["account_id"], account["account_version"], auxiliary_key)
            group = groups.get(key)
            if group is None:
                group = {
                    "account_id": account["account_id"],
                    "account_version": account["account_version"],
                    "auxiliary_values": auxiliary,
                    "debit_cents": 0,
                    "credit_cents": 0,
                }
                groups[key] = group
                order.append(key)
            if line["direction"] == "debit":
                group["debit_cents"] += int(line["amount_cents"])
            else:
                group["credit_cents"] += int(line["amount_cents"])
        manual_lines = []
        debit_total = credit_total = 0
        for key in order:
            group = groups[key]
            if group["debit_cents"] and group["credit_cents"]:
                raise AccountingError(
                    "同一科目及辅助维度不能同时出现借贷方向，请合并或拆分单据明细", 422
                )
            debit_total += group["debit_cents"]
            credit_total += group["credit_cents"]
            manual_lines.append(
                ManualLine(
                    account_id=group["account_id"],
                    account_version=group["account_version"],
                    debit=cents_to_money(group["debit_cents"]),
                    credit=cents_to_money(group["credit_cents"]),
                    auxiliary_values=group["auxiliary_values"],
                    source_ref=row["document_no"],
                )
            )
        if len(manual_lines) < 2 or debit_total <= 0 or debit_total != credit_total:
            raise AccountingError(
                "单据分录借贷不平衡（借方 "
                f"{cents_to_money(debit_total)}，贷方 {cents_to_money(credit_total)}），"
                "不能生成凭证",
                422,
            )
        description = (
            f"{DOCUMENT_TYPES.get(row['document_type'], row['document_type'])} "
            f"{row['document_no']} {row['summary']}"
        ).strip()[:500]
        return ManualVoucher(
            command_key=f"doc-generation-{row['id']}-{attempt}",
            book_id=row["book_id"],
            voucher_date=row["document_date"],
            voucher_type="记",
            description=description,
            lines=manual_lines,
            reason="单据生成凭证",
        )

    @staticmethod
    def _build_reversal_voucher(conn, row, original, reason, attempt):
        lines = conn.execute(
            "SELECT * FROM voucher_lines WHERE voucher_id=? ORDER BY line_no",
            (original["id"],),
        ).fetchall()
        manual_lines = []
        for line in lines:
            manual_lines.append(
                ManualLine(
                    account_id=line["account_id"],
                    account_version=line["account_version"],
                    debit=cents_to_money(line["credit_cents"]),
                    credit=cents_to_money(line["debit_cents"]),
                    auxiliary_values=json.loads(line["aux_json"] or "{}"),
                    source_ref=line["source_ref"] or "",
                )
            )
        if len(manual_lines) < 2:
            raise AccountingError("原凭证缺少可红冲的分录", 409)
        prefix = f"红冲{original['voucher_type']}字{int(original['voucher_no'])}号"
        description = f"{prefix} {original['description']}".strip()[:500]
        return ManualVoucher(
            command_key=f"doc-reversal-{row['id']}-{attempt}",
            book_id=row["book_id"],
            voucher_date=row["document_date"],
            voucher_type=original["voucher_type"],
            description=description,
            lines=manual_lines,
            relation_kind="reversal",
            original_voucher_id=original["id"],
            reason=reason,
        )

    def _post_voucher_request(self, conn, actor, book_id, link, payload):
        request = self._voucher_request(conn, link)
        if self._voucher_withdrawal(conn, link) is not None:
            raise AccountingError("该单据凭证申请已撤回，不能复核或记账", 409)
        manual = ManualReviewService(self.db)
        if request["status"] == "pending":
            policy = self.review_policy.policy_in_transaction(conn, book_id)
            manual.approve_in_transaction(
                conn,
                actor,
                request["id"],
                ManualReviewApproval(
                    expected_version=request["version"],
                    expected_policy_version=policy["version"],
                    reason=payload.reason,
                ),
            )
            request = self._voucher_request(conn, link)
        elif request["status"] != "approved":
            raise AccountingError("当前单据凭证申请不能复核或记账", 409)
        if self._voucher_withdrawal(conn, link) is not None:
            raise AccountingError("该单据凭证申请已撤回，不能复核或记账", 409)
        result = manual.post_in_transaction(
            conn,
            actor,
            request["id"],
            ManualReviewPost(
                expected_version=request["version"],
                command_key=request["command_key"],
            ),
        )
        self.finalize_voucher_link_transaction(conn, actor, request["id"], result["voucher"]["id"])
        return result

    def finalize_voucher_link_transaction(self, conn, actor, review_request_id, voucher_id):
        """Called by manual review posting so a linked document stays in sync.

        Handles both requests reviewed from the document workspace and the same
        request posted from the generic manual-voucher review queue.
        """
        link = conn.execute(
            "SELECT * FROM accounting_document_vouchers WHERE review_request_id=?",
            (review_request_id,),
        ).fetchone()
        if link is None:
            return
        if link["voucher_id"] is not None:
            if link["voucher_id"] != voucher_id:
                raise AccountingError("单据凭证关联已绑定其他正式凭证", 409)
            return
        if link["kind"] == "generation":
            document = conn.execute(
                "SELECT * FROM accounting_documents WHERE id=? AND book_id=?",
                (link["document_id"], link["book_id"]),
            ).fetchone()
            if document is None:
                raise AccountingError("单据已不可用", 409)
            self._check_receivable(conn, actor, document)
            from ..subledger.income import register_posted_receivable

            register_posted_receivable(self.db, conn, actor, document, voucher_id)
        updated = conn.execute(
            "UPDATE accounting_document_vouchers SET voucher_id=? "
            "WHERE id=? AND voucher_id IS NULL",
            (voucher_id, link["id"]),
        )
        if updated.rowcount != 1:
            raise AccountingError("单据凭证关联已变化，请刷新后重试", 409)
        if link["kind"] != "reversal":
            return
        row = conn.execute(
            "SELECT * FROM accounting_documents WHERE id=? AND book_id=? "
            "AND firm_id=? AND company_id=?",
            (
                link["document_id"],
                link["book_id"],
                link["firm_id"],
                link["company_id"],
            ),
        ).fetchone()
        if row is None:
            raise AccountingError("红冲关联的单据不存在", 409)
        if row["status"] == "reversed":
            return
        if row["status"] != "approved":
            raise AccountingError("单据状态已变化，不能完成红冲记账", 409)
        at = now()
        voucher = conn.execute(
            "SELECT voucher_type, voucher_no FROM vouchers WHERE id=?", (voucher_id,)
        ).fetchone()
        request = conn.execute(
            "SELECT content_json FROM manual_review_requests WHERE id=?",
            (review_request_id,),
        ).fetchone()
        reason = ""
        try:
            reason = json.loads(request["content_json"]).get("reason", "")
        except (TypeError, ValueError, AttributeError):
            reason = ""
        note = f"红冲凭证 {voucher['voucher_type']}字{int(voucher['voucher_no'])}号"[:1000]
        if reason:
            note = f"{note}：{reason}"[:1000]
        changed = conn.execute(
            "UPDATE accounting_documents SET status='reversed', version=version+1, "
            "updated_by=?, updated_at=? WHERE id=? AND version=? AND status='approved'",
            (actor.user_id, at, row["id"], row["version"]),
        )
        if changed.rowcount != 1:
            raise AccountingError("单据状态已变化，不能完成红冲记账", 409)
        self._append_event(
            conn,
            row["firm_id"],
            row["company_id"],
            row["id"],
            "reversed",
            "approved",
            "reversed",
            actor,
            note,
            at,
        )

    def _detail(self, conn, row):
        count = conn.execute(
            "SELECT COUNT(*) FROM accounting_document_lines WHERE document_id=?",
            (row["id"],),
        ).fetchone()[0]
        detail = self._serialize(row, count)
        detail["lines"] = self._line_rows(conn, row["id"])
        detail["events"] = self._event_rows(conn, row["id"])
        detail["attachments"] = [
            {
                "id": attachment["id"],
                "filename": attachment["filename"],
                "media_type": attachment["media_type"],
                "sha256": attachment["sha256"],
                "size_bytes": attachment["size_bytes"],
                "created_by": attachment["created_by"],
                "created_at": attachment["created_at"],
            }
            for attachment in conn.execute(
                "SELECT a.id, a.filename, a.media_type, a.sha256, a.size_bytes, "
                "a.created_by, a.created_at "
                "FROM accounting_document_attachments a WHERE a.document_id=? "
                "AND NOT EXISTS (SELECT 1 FROM document_attachment_withdrawals w "
                "WHERE w.attachment_id=a.id) "
                "ORDER BY a.created_at, a.id",
                (row["id"],),
            ).fetchall()
        ]
        detail["withdrawn_attachments"] = [
            {
                "id": attachment["id"],
                "filename": attachment["filename"],
                "media_type": attachment["media_type"],
                "sha256": attachment["sha256"],
                "size_bytes": attachment["size_bytes"],
                "created_by": attachment["created_by"],
                "created_at": attachment["created_at"],
                "withdrawal": {
                    "id": attachment["withdrawal_id"],
                    "reason": attachment["reason"],
                    "withdrawn_by": attachment["withdrawn_by"],
                    "withdrawn_at": attachment["withdrawn_at"],
                },
            }
            for attachment in conn.execute(
                "SELECT a.id, a.filename, a.media_type, a.sha256, a.size_bytes, "
                "a.created_by, a.created_at, w.id AS withdrawal_id, w.reason, "
                "w.withdrawn_by, w.withdrawn_at "
                "FROM accounting_document_attachments a "
                "JOIN document_attachment_withdrawals w "
                "ON w.attachment_id=a.id AND w.document_id=a.document_id "
                "WHERE a.document_id=? ORDER BY w.withdrawn_at, w.id",
                (row["id"],),
            ).fetchall()
        ]
        detail["vouchers"] = {
            kind: self._voucher_link_view(conn, link)
            for kind in ("generation", "reversal")
            if (link := self._voucher_link(conn, row["id"], kind)) is not None
        }
        detail["exceptions"] = self._exception_rows(conn, row["id"])
        detail["source"] = self._source_view(conn, row)
        return detail

    def _exception_rows(self, conn, document_id):
        rows = conn.execute(
            "SELECT * FROM document_exception_records WHERE document_id=? "
            "ORDER BY registered_at, id",
            (document_id,),
        ).fetchall()
        return [
            {
                "id": row["id"],
                "document_id": row["document_id"],
                "category": row["category"],
                "category_label": EXCEPTION_CATEGORIES.get(row["category"], row["category"]),
                "reason": row["reason"],
                "registered_by": row["registered_by"],
                "registered_at": row["registered_at"],
            }
            for row in rows
        ]

    def _source_view(self, conn, row):
        """Original source of a workbench document, resolved from its ledger row.

        Manual workbench documents have no external source; ledger-generated
        documents keep a pointer to the immutable source row they were built
        from so the UI can jump back without guessing.
        """
        source = {
            "kind": "manual",
            "kind_label": "工作台手工制单",
            "record_id": row["id"],
            "source_ref": row["document_no"],
            "source_url": "",
            "ledger_section": None,
            "detail": "",
            "reversal_of_id": row["reversal_of_id"],
        }
        if row["document_type"] == "payment_ledger":
            entry = conn.execute(
                "SELECT id, source_type, source_ref, supplier_name, payment_date, source_url "
                "FROM payment_ledger_entries WHERE document_id=? AND book_id=? "
                "ORDER BY created_at, id LIMIT 1",
                (row["id"], row["book_id"]),
            ).fetchone()
            if entry is not None:
                source.update(
                    kind="payment_ledger",
                    kind_label="付款台账行",
                    record_id=entry["id"],
                    source_ref=entry["source_ref"],
                    source_url=entry["source_url"],
                    ledger_section="payment",
                    detail=f"{entry['supplier_name']} · {entry['payment_date']}",
                )
        elif row["document_type"] == "accrual_amortization":
            plan = conn.execute(
                "SELECT id, period, seq, source_kind, source_ref FROM accrual_plans "
                "WHERE document_id=? AND book_id=? ORDER BY period, seq LIMIT 1",
                (row["id"], row["book_id"]),
            ).fetchone()
            if plan is not None:
                source.update(
                    kind="accrual_plan",
                    kind_label="计提摊销计划",
                    record_id=plan["id"],
                    source_ref=plan["source_ref"] or f"{plan['period']} 第 {plan['seq']} 期",
                    ledger_section="accrual",
                    detail=f"{plan['period']} · 第 {plan['seq']} 期",
                )
        elif row["document_type"] == "arrears_settlement":
            profile = conn.execute(
                "SELECT document_id, customer_name, contract_ref, as_of_date "
                "FROM arrears_settlement_profiles WHERE document_id=? AND book_id=?",
                (row["id"], row["book_id"]),
            ).fetchone()
            if profile is not None:
                source.update(
                    kind="arrears_profile",
                    kind_label="欠费结算档案",
                    record_id=profile["document_id"],
                    source_ref=profile["contract_ref"] or profile["customer_name"],
                    ledger_section="arrears",
                    detail=f"{profile['customer_name']} · {profile['as_of_date']}",
                )
        return source

    # ------------------------------------------------------------------ reads
    def list(
        self,
        actor,
        book_id,
        *,
        status=None,
        document_type=None,
        period=None,
        limit=20,
        offset=0,
    ):
        with self.db.transaction(actor=actor) as conn:
            self.access.book(conn, actor, book_id, "read")
            clauses = ["d.book_id=?"]
            params = [book_id]
            if status is not None:
                clauses.append("d.status=?")
                params.append(status)
            if document_type is not None:
                clauses.append("d.document_type=?")
                params.append(document_type)
            if period is not None:
                clauses.append("d.period=?")
                params.append(period)
            where = " AND ".join(clauses)
            total = conn.execute(
                f"SELECT COUNT(*) FROM accounting_documents d WHERE {where}", params
            ).fetchone()[0]
            rows = conn.execute(
                "SELECT d.*, (SELECT COUNT(*) FROM accounting_document_lines l "
                "WHERE l.document_id=d.id) AS line_count "
                f"FROM accounting_documents d WHERE {where} "
                "ORDER BY d.created_at DESC, d.id DESC LIMIT ? OFFSET ?",
                [*params, limit, offset],
            ).fetchall()
            items = [self._serialize(row, row["line_count"]) for row in rows]
            return {
                "items": items,
                "total": int(total),
                "limit": limit,
                "offset": offset,
                "has_more": offset + len(items) < int(total),
            }

    def detail(self, actor, book_id, document_id):
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            row = self._require_document(conn, book, document_id)
            return self._detail(conn, row)

    def lookup_number(self, actor, number: str, *, offset: int = 0):
        """Find matching documents in the shared centre, including completed items.

        Number sequences are per company and period. Never collapse equal numbers
        or use a number as a global object identifier. Return only routing fields.
        """
        with self.db.transaction(actor=actor) as conn:
            rows = conn.execute(
                """SELECT d.id AS document_id,d.document_no,d.document_type,d.status,
                          d.version,d.book_id,d.company_id,d.period,b.name AS book_name,
                          c.name AS company_name,m.role AS firm_role,a.role AS book_role
                   FROM accounting_documents d
                   JOIN books b ON b.id=d.book_id AND b.company_id=d.company_id
                       AND b.firm_id=d.firm_id AND b.period=d.period
                   JOIN companies c ON c.id=b.company_id AND c.status='active'
                   JOIN firm_clients fc ON fc.company_id=b.company_id
                       AND fc.firm_id=b.firm_id AND fc.status='active'
                   JOIN memberships m ON m.firm_id=b.firm_id AND m.user_id=?
                   JOIN users u ON u.id=m.user_id AND u.active=1
                   LEFT JOIN effective_book_access a ON a.book_id=b.id
                       AND a.firm_id=b.firm_id AND a.user_id=m.user_id
                   WHERE d.firm_id=? AND d.document_no=?
                       AND (a.role IS NOT NULL OR m.role IN ('owner','admin'))
                   ORDER BY c.name,b.name,d.id LIMIT 21 OFFSET ?""",
                (actor.user_id, actor.firm_id, number, offset),
            ).fetchall()
            matches = []
            for row in rows:
                if not self.access.permissions(row["firm_role"], row["book_role"], None)["read"]:
                    continue
                matches.append(
                    {
                        "document_id": row["document_id"],
                        "document_no": row["document_no"],
                        "version": row["version"],
                        "company_id": row["company_id"],
                        "company_name": row["company_name"],
                        "book_id": row["book_id"],
                        "book_name": row["book_name"],
                        "period": row["period"],
                        "type_label": DOCUMENT_TYPES[row["document_type"]],
                        "status_label": STATUS_LABELS[row["status"]],
                    }
                )
            return {"items": matches[:20], "has_more": len(matches) > 20}

    def todos(
        self,
        actor,
        *,
        book_id=None,
        company_id=None,
        period=None,
        status=None,
        kind=None,
        limit=20,
        offset=0,
        perspective=None,
        q="",
    ):
        """Cross-book personal todo list, scoped by current database access.

        Only books the actor can currently read contribute items. Review items
        require the live ``review`` permission and exclude documents created or
        submitted by the actor (separation of duties); author items require the
        live ``edit`` permission and only include the actor's own drafts or
        rejected documents. Each item is tagged with the live permission flags
        so the UI never decides access on its own.
        """
        items = []
        counts = {"review": 0, "author": 0}
        with self.db.transaction(actor=actor) as conn:
            from ..workspace.desks import require_desk

            scoped = (
                require_desk(conn, actor, self.access.firm_role(conn, actor), perspective)
                if perspective
                else None
            )
            types = {
                "cashier": {"receipt_settlement", "payment_ledger", "arrears_settlement"},
                "tax": {"accrual_amortization"},
                "archive": set(),
                "management": set(),
            }.get(perspective)
            needle = q.strip().casefold()
            clauses = [
                "b.firm_id=?",
                "fc.status='active'",
                "c.status='active'",
            ]
            params = [actor.firm_id]
            if book_id is not None:
                clauses.append("b.id=?")
                params.append(book_id)
            if company_id is not None:
                clauses.append("b.company_id=?")
                params.append(company_id)
            if period is not None:
                clauses.append("b.period=?")
                params.append(period)
            if perspective:
                clauses.append("p.status='open'")
            # Avoid rechecking closed or empty books individually. The prefilter
            # only narrows the candidates; access and duty checks still apply.
            clauses.append(
                "EXISTS(SELECT 1 FROM accounting_documents d WHERE d.book_id=b.id "
                "AND d.status IN ('draft','rejected','submitted'))"
            )
            candidates = conn.execute(
                "SELECT b.id FROM books b "
                "JOIN companies c ON c.id=b.company_id "
                "JOIN firm_clients fc ON fc.company_id=b.company_id AND fc.firm_id=b.firm_id "
                "JOIN periods p ON p.book_id=b.id AND p.period=b.period "
                f"WHERE {' AND '.join(clauses)} ORDER BY b.id",
                params,
            )
            ids = [
                row["id"] for row in candidates.fetchall() if scoped is None or row["id"] in scoped
            ]
            for start in range(0, len(ids), 200):
                books = self.access.readable_books(conn, actor, ids[start : start + 200])
                authors = {
                    key
                    for key, b in books.items()
                    if perspective != "reviewer" and b["permissions"].get("edit")
                }
                reviewers = {
                    key
                    for key, b in books.items()
                    if perspective in (None, "reviewer") and b["permissions"].get(REVIEW_PERMISSION)
                }
                conditions = []
                values = [actor.firm_id]
                if reviewers:
                    slots = ",".join("?" for _ in reviewers)
                    conditions.append(
                        f"(d.book_id IN ({slots}) AND d.status='submitted' AND d.created_by<>? "
                        "AND COALESCE(d.submitted_by,'')<>?)"
                    )
                    values.extend([*sorted(reviewers), actor.user_id, actor.user_id])
                if authors:
                    slots = ",".join("?" for _ in authors)
                    conditions.append(
                        f"(d.book_id IN ({slots}) AND d.status IN ('draft','rejected') AND d.created_by=?)"
                    )
                    values.extend([*sorted(authors), actor.user_id])
                if not conditions:
                    continue
                rows = conn.execute(
                    "SELECT d.*, (SELECT COUNT(*) FROM accounting_document_lines l "
                    "WHERE l.document_id=d.id) AS line_count "
                    "FROM accounting_documents d WHERE d.firm_id=? AND ("
                    + " OR ".join(conditions)
                    + ")",
                    values,
                ).fetchall()
                for row in rows:
                    book_row = books[row["book_id"]]
                    if perspective and book_row["period_status"] != "open":
                        continue
                    todo_kind = "review" if row["status"] == "submitted" else "author"
                    if types is not None and row["document_type"] not in types:
                        continue
                    if needle and not any(
                        needle in (s or "").casefold()
                        for s in (
                            row["summary"],
                            row["counterparty"],
                            row["document_no"],
                            book_row["company_name"],
                        )
                    ):
                        continue
                    item = self._serialize(row, row["line_count"])
                    item["todo_kind"] = todo_kind
                    item["todo_kind_label"] = "待我复核" if todo_kind == "review" else "待我完善"
                    item["company_name"] = book_row["company_name"]
                    item["book_name"] = book_row["name"]
                    item["period_status"] = book_row["period_status"]
                    item["can_review"] = todo_kind == "review"
                    item["can_edit"] = row["book_id"] in authors
                    items.append(item)
                    counts[todo_kind] += 1
        if kind is not None:
            items = [item for item in items if item["todo_kind"] == kind]
        if status is not None:
            items = [item for item in items if item["status"] == status]
        items.sort(
            key=lambda item: (item.get("updated_at") or "", item["id"]),
            reverse=True,
        )
        if perspective:
            items.sort(key=lambda item: item["status"] != "rejected")
        total = len(items)
        page = items[offset : offset + limit]
        return {
            "items": page,
            "total": total,
            "limit": limit,
            "offset": offset,
            "has_more": offset + len(page) < total,
            "counts": counts,
            "scope": {
                "company_id": company_id,
                "period": period,
                "status": status,
                "kind": kind,
            },
        }

    # --------------------------------------------------------------- mutations
    def create(self, actor, book_id, payload):
        company_id = self._scope(actor, book_id, "edit")
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, book_id, "edit")
            return self._insert_draft(conn, actor, book, payload)

    def _insert_draft(self, conn, actor, book, payload):
        company_id = book["company_id"]
        book_id = book["id"]
        period = payload.document_date[:7]
        self._require_open_period(conn, book_id, period)
        total = self._line_total(payload.lines)
        at = now()
        document_id = uuid4().hex
        document_no = allocate_document_number(conn, book["firm_id"], company_id, period)
        conn.execute(
            "INSERT INTO accounting_documents "
            "(id, firm_id, company_id, book_id, document_type, document_no, "
            "period, document_date, summary, counterparty, currency, "
            "total_amount_cents, status, version, created_by, created_at, "
            "updated_by, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'draft', 1, ?, ?, ?, ?)",
            (
                document_id,
                book["firm_id"],
                company_id,
                book_id,
                payload.document_type,
                document_no,
                period,
                payload.document_date,
                payload.summary,
                payload.counterparty,
                payload.currency,
                total,
                actor.user_id,
                at,
                actor.user_id,
                at,
            ),
        )
        self._insert_lines(conn, book["firm_id"], company_id, document_id, payload.lines)
        self._append_event(
            conn,
            book["firm_id"],
            company_id,
            document_id,
            "created",
            None,
            "draft",
            actor,
            "",
            at,
        )
        row = self._require_document(conn, book, document_id)
        return self._detail(conn, row)

    def update(self, actor, book_id, document_id, payload):
        company_id = self._scope(actor, book_id, "edit")
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, book_id, "edit")
            row = self._require_document(conn, book, document_id, for_update=True)
            self._require_version(row, payload.expected_version)
            if row["status"] != "draft":
                raise AccountingError("只有草稿单据可以修改", 409)
            from .fleet import check_change

            check_change(conn, row, actor)
            self._require_open_period(conn, book_id, row["period"])
            summary = payload.summary if payload.summary is not None else row["summary"]
            counterparty = (
                payload.counterparty if payload.counterparty is not None else row["counterparty"]
            )
            document_date = (
                payload.document_date if payload.document_date is not None else row["document_date"]
            )
            if document_date[:7] != row["period"]:
                raise AccountingError("已编号单据不能更改所属期间；请作废后重新制单", 409)
            total = (
                self._line_total(payload.lines)
                if payload.lines is not None
                else row["total_amount_cents"]
            )
            if row["document_type"] == "income_confirmation":
                from ..connectors.income import verify_income

                verify_income(conn, row, counterparty, document_date, total, actor=actor)
            if payload.lines is not None:
                conn.execute(
                    "DELETE FROM accounting_document_lines "
                    "WHERE document_id=? AND firm_id=? AND company_id=?",
                    (document_id, book["firm_id"], company_id),
                )
                self._insert_lines(conn, book["firm_id"], company_id, document_id, payload.lines)
            at = now()
            conn.execute(
                "UPDATE accounting_documents SET summary=?, counterparty=?, "
                "document_date=?, total_amount_cents=?, version=version+1, "
                "updated_by=?, updated_at=? WHERE id=? AND version=?",
                (
                    summary,
                    counterparty,
                    document_date,
                    total,
                    actor.user_id,
                    at,
                    document_id,
                    payload.expected_version,
                ),
            )
            self._append_event(
                conn,
                row["firm_id"],
                company_id,
                document_id,
                "updated",
                "draft",
                "draft",
                actor,
                "更新草稿",
                at,
            )
            row = self._require_document(conn, book, document_id)
            return self._detail(conn, row)

    def _emit_metric_safe(self, actor, event_type, detail, *, payload=None):
        """Best-effort telemetry after a successful business transition.

        Instrumentation must never block, roll back or alter the document
        transition; any failure is logged and swallowed.
        """
        try:
            if not detail:
                return
            record_metric_event(
                self.db,
                actor,
                event_type=event_type,
                object_type="document",
                object_id=str(detail.get("id") or ""),
                firm_id=str(detail.get("firm_id") or ""),
                company_id=str(detail.get("company_id") or ""),
                book_id=detail.get("book_id"),
                document_type=detail.get("document_type"),
                period=detail.get("period"),
                payload=payload or {},
            )
        except Exception:  # noqa: BLE001 - telemetry must never block business
            logger.warning(
                "document metric telemetry %s failed and was ignored", event_type, exc_info=True
            )

    def _check_receivable(self, conn, actor, row):
        kind = row["document_type"]
        if kind not in ("arrears_settlement", "income_confirmation"):
            return
        if kind == "income_confirmation":
            from ..connectors.income import verify_income

            verify_income(
                conn,
                row,
                row["counterparty"],
                row["document_date"],
                row["total_amount_cents"],
                actor=actor,
                ready=True,
            )
        # Legacy documents have no contract key. Overlapping credits for this
        # payer are ambiguous, never proof of another income event.
        other = "income_confirmation" if kind == "arrears_settlement" else "arrears_settlement"
        if (
            row["counterparty"].strip()
            and conn.execute(
                "SELECT 1 FROM accounting_documents d "
                "JOIN accounting_document_lines prior ON prior.document_id=d.id "
                "JOIN accounting_document_lines current_line ON current_line.document_id=? "
                "AND current_line.direction='credit' AND current_line.account_code=prior.account_code "
                "WHERE d.book_id=? AND d.company_id=? AND d.firm_id=? AND d.document_type=? "
                "AND TRIM(d.counterparty)=? AND d.status IN ('submitted','approved') "
                "AND prior.direction='credit' LIMIT 1",
                (
                    row["id"],
                    row["book_id"],
                    row["company_id"],
                    row["firm_id"],
                    other,
                    row["counterparty"].strip(),
                ),
            ).fetchone()
        ):
            raise AccountingError(
                "收入与欠费来源可能重复，请核对原收入确认单，未收余额只作催收跟进", 409
            )
        if kind != "arrears_settlement":
            return
        profile = conn.execute(
            "SELECT aging_snapshot_json, collection_records_json FROM arrears_settlement_profiles "
            "WHERE document_id=? AND book_id=?",
            (row["id"], row["book_id"]),
        ).fetchone()
        if not profile:
            return
        from ..subledger.service import SubledgerService

        ledger = SubledgerService(self.db)
        snapshot = json.loads(profile["aging_snapshot_json"])
        for source in snapshot["subledger_items"]:
            item = conn.execute(
                "SELECT amount_cents FROM subledger_items WHERE book_id=? AND id=? "
                "AND kind='receivable' AND counterparty_id=? AND status IN ('open','partial')",
                (row["book_id"], source["item_id"], source["counterparty_id"]),
            ).fetchone()
            if (
                not item
                or int(item[0]) - ledger._remaining(conn, source["item_id"])
                != source["remaining_cents"]
            ):
                raise AccountingError("欠费来源余额已变化，请重新核对欠费明细", 409)
        if not snapshot.get("fee_items"):
            return
        from ..tax.fees import TaxFeeService

        fees = TaxFeeService(self.db)
        for fee in snapshot["fee_items"]:
            source_row = conn.execute(
                "SELECT r.amount_cents, r.driver_id, r.driver_name, r.batch_id FROM fee_receivable_items r "
                "JOIN tax_fee_batches b ON b.id=r.batch_id AND b.book_id=r.book_id "
                "WHERE r.book_id=? AND r.id=? AND b.status='reviewed' AND r.status<>'settled'",
                (row["book_id"], fee["receivable_id"]),
            ).fetchone()
            if (
                not source_row
                or source_row["driver_id"] != fee.get("driver_id")
                or source_row["batch_id"] != fee.get("batch_id")
                or source_row["driver_name"].strip() != row["counterparty"].strip()
                or int(source_row["amount_cents"]) != fee.get("original_cents")
                or fees._net_collected(conn, fee["receivable_id"]) != fee.get("paid_cents")
            ):
                raise AccountingError("驾驶员欠费来源或余额已变化，请重新核对", 409)
        from .fleet import last, evidence

        case = last(conn, row["book_id"], row["id"])
        if case["state"] != "received" or not case.get("signer"):
            raise AccountingError(
                "待补签或交接：请在欠费结算核对本人签字原件、完成复核并收回车队回执", 409
            )
        files = evidence(conn, row["id"])
        if (
            files.get(case["evidence"]) != case["proof"]
            or case["signer"] != row["counterparty"].strip()
            or (case.get("signed_id") and files.get(case["signed_id"]) != case["signature"])
            or (row["status"] == "draft" and row["version"] != case["doc_version"])
        ):
            raise AccountingError("签字依据或原单已变化，需重新核对", 409)
        if case["waiver"] or case["deposit"]:
            raise AccountingError(
                "调整清单须另走已核准的减免、抵扣或退款流程，不能按原金额制单", 409
            )
        if conn.execute(
            "SELECT 1 FROM accounting_document_lines l JOIN accounts a ON a.book_id=? AND a.code=l.account_code "
            "WHERE l.document_id=? AND l.direction='credit' AND (a.category='revenue' OR substr(a.code,1,4)='6001')",
            (row["book_id"], row["id"]),
        ).fetchone():
            raise AccountingError("规费已有应收依据，不可通过欠费单重复确认收入", 409)

    def submit(self, actor, book_id, document_id, payload):
        company_id = self._scope(actor, book_id, "edit")
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, book_id, "edit")
            row = self._require_document(conn, book, document_id, for_update=True)
            self._require_version(row, payload.expected_version)
            if row["status"] not in SUBMITTABLE_STATUSES:
                raise AccountingError("只有草稿或已驳回单据可以提交复核", 409)
            self._require_open_period(conn, book_id, row["period"])
            count = conn.execute(
                "SELECT COUNT(*) FROM accounting_document_lines WHERE document_id=?",
                (document_id,),
            ).fetchone()[0]
            if not count:
                raise AccountingError("单据没有明细行，不能提交复核", 409)
            self._check_receivable(conn, actor, row)
            at = now()
            previous = row["status"]
            conn.execute(
                "UPDATE accounting_documents SET status='submitted', "
                "submitted_by=?, submitted_at=?, reviewed_by=NULL, reviewed_at=NULL, "
                "review_note='', version=version+1, updated_by=?, updated_at=? "
                "WHERE id=? AND version=?",
                (
                    actor.user_id,
                    at,
                    actor.user_id,
                    at,
                    document_id,
                    payload.expected_version,
                ),
            )
            self._append_event(
                conn,
                row["firm_id"],
                company_id,
                document_id,
                "submitted",
                previous,
                "submitted",
                actor,
                "",
                at,
            )
            row = self._require_document(conn, book, document_id)
            result = self._detail(conn, row)
        self._emit_metric_safe(actor, "document_submitted", result)
        return result

    def _review(self, actor, book_id, document_id, payload, *, approve):
        company_id = self._scope(actor, book_id, "review")
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, book_id, "review")
            row = self._require_document(conn, book, document_id, for_update=True)
            self._require_version(row, payload.expected_version)
            if row["status"] != "submitted":
                raise AccountingError("只有待复核单据可以批准或驳回", 409)
            self._require_open_period(conn, book_id, row["period"])
            if actor.user_id in (row["created_by"], row["submitted_by"]):
                raise AccountingError("制单人或提交人不能复核自己的单据，请由独立复核人处理", 403)
            at = now()
            if approve:
                self._check_receivable(conn, actor, row)
            status = "approved" if approve else "rejected"
            note = payload.note
            conn.execute(
                "UPDATE accounting_documents SET status=?, reviewed_by=?, "
                "reviewed_at=?, review_note=?, version=version+1, updated_by=?, "
                "updated_at=? WHERE id=? AND version=?",
                (
                    status,
                    actor.user_id,
                    at,
                    note,
                    actor.user_id,
                    at,
                    document_id,
                    payload.expected_version,
                ),
            )
            self._append_event(
                conn,
                row["firm_id"],
                company_id,
                document_id,
                "approved" if approve else "rejected",
                "submitted",
                status,
                actor,
                note,
                at,
            )
            row = self._require_document(conn, book, document_id)
            result = self._detail(conn, row)
            from ..automation.draft_control import compare

            compare(conn, actor, book, row, result["lines"])
        self._emit_metric_safe(
            actor,
            "document_approved" if approve else "document_rejected",
            result,
            payload={"note": note},
        )
        return result

    def approve(self, actor, book_id, document_id, payload):
        return self._review(actor, book_id, document_id, payload, approve=True)

    def reject(self, actor, book_id, document_id, payload):
        return self._review(actor, book_id, document_id, payload, approve=False)

    def _document_state(self, actor, book_id, document_id):
        """Best-effort current state of a document for batch failure echoes."""
        try:
            self._scope(actor, book_id, "read")
        except AccountingError:
            return {}
        with self.db.transaction(actor=actor) as conn:
            row = conn.execute(
                "SELECT document_no, status, version FROM accounting_documents "
                "WHERE id=? AND book_id=?",
                (document_id, book_id),
            ).fetchone()
        if row is None:
            return {}
        return {
            "document_no": row["document_no"],
            "status": row["status"],
            "status_label": STATUS_LABELS.get(row["status"], row["status"]),
            "version": row["version"],
        }

    def batch_review(self, actor, book_id, payload, *, approve):
        """Approve or reject a batch of documents item by item.

        Every item runs through the same single-document review path in its own
        transaction: live permissions, document scope, current version, status,
        open period and separation of duties are re-validated per item. One
        failure never rolls back or skips the remaining items; the response
        echoes each item's outcome and the current stored state on failure.
        """
        self._scope(actor, book_id, "read")
        results = []
        succeeded = 0
        failed = 0
        seen = set()
        action = "approve" if approve else "reject"
        for item in payload.items:
            if item.document_id in seen:
                failed += 1
                state = self._document_state(actor, book_id, item.document_id)
                results.append(
                    {
                        "document_id": item.document_id,
                        "expected_version": item.expected_version,
                        "success": False,
                        "status_code": 409,
                        "error": "批量列表中存在重复单据，已跳过",
                        **state,
                    }
                )
                continue
            seen.add(item.document_id)
            single = SimpleNamespace(
                expected_version=item.expected_version,
                note=payload.note,
            )
            try:
                detail = self._review(actor, book_id, item.document_id, single, approve=approve)
            except AccountingError as exc:
                failed += 1
                state = self._document_state(actor, book_id, item.document_id)
                results.append(
                    {
                        "document_id": item.document_id,
                        "expected_version": item.expected_version,
                        "success": False,
                        "status_code": exc.status,
                        "error": exc.detail,
                        **state,
                    }
                )
                continue
            succeeded += 1
            results.append(
                {
                    "document_id": item.document_id,
                    "expected_version": item.expected_version,
                    "success": True,
                    "status_code": 200,
                    "error": "",
                    "document_no": detail["document_no"],
                    "status": detail["status"],
                    "status_label": detail["status_label"],
                    "version": detail["version"],
                }
            )
        return {
            "action": action,
            "book_id": book_id,
            "total": len(payload.items),
            "succeeded": succeeded,
            "failed": failed,
            "results": results,
        }

    def batch_approve(self, actor, book_id, payload):
        return self.batch_review(actor, book_id, payload, approve=True)

    def batch_reject(self, actor, book_id, payload):
        return self.batch_review(actor, book_id, payload, approve=False)

    def _voucher_document_state(self, actor, book_id, document_id, kind=None):
        """Best-effort document and voucher-link state for batch echoes."""
        try:
            self._scope(actor, book_id, "read")
        except AccountingError:
            return {}
        with self.db.transaction(actor=actor) as conn:
            row = conn.execute(
                "SELECT document_no, status, version FROM accounting_documents "
                "WHERE id=? AND book_id=?",
                (document_id, book_id),
            ).fetchone()
            if row is None:
                return {}
            state = {
                "document_no": row["document_no"],
                "status": row["status"],
                "status_label": STATUS_LABELS.get(row["status"], row["status"]),
                "version": row["version"],
            }
            stages = {}
            for link_kind in ("generation", "reversal"):
                link = self._voucher_link(conn, document_id, link_kind)
                if link is None:
                    continue
                view = self._voucher_link_view(conn, link)
                stages[link_kind] = {
                    "stage": view["status"],
                    "stage_label": view["status_label"],
                    "attempt": view["attempt"],
                    "review_request_id": view["review_request_id"],
                    "request_version": view["request_version"],
                    "voucher_no_label": (view["voucher"] or {}).get("voucher_no_label"),
                    "withdrawn": view["withdrawn"],
                    "withdrawal_reason": view["withdrawal_reason"],
                }
            if stages:
                state["voucher_stages"] = stages
            if kind and kind in stages:
                state["voucher_stage"] = stages[kind]["stage"]
                state["voucher_stage_label"] = stages[kind]["stage_label"]
            return state

    def _run_voucher_batch(
        self,
        actor,
        entries,
        *,
        default_book_id=None,
        default_kind=None,
        default_reason=None,
    ):
        """Run voucher preparation items through the single-document paths.

        Each item is validated independently in its own transaction via
        ``generate_voucher`` or ``request_reversal``: permissions, document
        scope, version, status and review separation are re-checked live. A
        failure never rolls back the other items and never reviews or posts a
        voucher; only the existing pending-request preparation is invoked.
        """
        results = []
        succeeded = 0
        failed = 0
        seen = set()
        for item in entries:
            book_id = default_book_id or getattr(item, "book_id", None)
            kind = default_kind or getattr(item, "kind", None)
            reason = default_reason or getattr(item, "reason", None) or "单据红冲"
            key = (book_id, item.document_id, kind)
            if key in seen:
                failed += 1
                state = self._voucher_document_state(actor, book_id, item.document_id, kind)
                results.append(
                    {
                        "book_id": book_id,
                        "document_id": item.document_id,
                        "expected_version": item.expected_version,
                        "kind": kind,
                        "success": False,
                        "status_code": 409,
                        "error": "批量列表中存在重复单据，已跳过",
                        **state,
                    }
                )
                continue
            seen.add(key)
            try:
                if kind == "generation":
                    detail = self.generate_voucher(
                        actor,
                        book_id,
                        item.document_id,
                        DocumentVoucherRequest(expected_version=item.expected_version),
                    )
                else:
                    detail = self.request_reversal(
                        actor,
                        book_id,
                        item.document_id,
                        DocumentReversalRequest(
                            expected_version=item.expected_version,
                            reason=reason,
                        ),
                    )
            except AccountingError as exc:
                failed += 1
                state = self._voucher_document_state(actor, book_id, item.document_id, kind)
                results.append(
                    {
                        "book_id": book_id,
                        "document_id": item.document_id,
                        "expected_version": item.expected_version,
                        "kind": kind,
                        "success": False,
                        "status_code": exc.status,
                        "error": exc.detail,
                        **state,
                    }
                )
                continue
            succeeded += 1
            voucher = (detail.get("vouchers") or {}).get(kind) or {}
            results.append(
                {
                    "book_id": book_id,
                    "document_id": item.document_id,
                    "expected_version": item.expected_version,
                    "kind": kind,
                    "success": True,
                    "status_code": 200,
                    "error": "",
                    "document_no": detail["document_no"],
                    "status": detail["status"],
                    "status_label": detail["status_label"],
                    "version": detail["version"],
                    "voucher_stage": voucher.get("status"),
                    "voucher_stage_label": voucher.get("status_label"),
                    "review_request_id": voucher.get("review_request_id"),
                    "request_version": voucher.get("request_version"),
                    "attempt": voucher.get("attempt"),
                    "voucher_no_label": (voucher.get("voucher") or {}).get("voucher_no_label"),
                }
            )
        return results, succeeded, failed

    def batch_voucher(self, actor, book_id, payload):
        """Prepare voucher generation requests for many approved documents."""
        self._scope(actor, book_id, "read")
        entries = [
            SimpleNamespace(
                document_id=item.document_id,
                expected_version=item.expected_version,
            )
            for item in payload.items
        ]
        results, succeeded, failed = self._run_voucher_batch(
            actor, entries, default_book_id=book_id, default_kind="generation"
        )
        return {
            "action": "voucher",
            "kind": "generation",
            "book_id": book_id,
            "total": len(payload.items),
            "succeeded": succeeded,
            "failed": failed,
            "results": results,
        }

    def batch_reversal(self, actor, book_id, payload):
        """Prepare reversal requests for many posted documents."""
        self._scope(actor, book_id, "read")
        entries = [
            SimpleNamespace(
                document_id=item.document_id,
                expected_version=item.expected_version,
            )
            for item in payload.items
        ]
        results, succeeded, failed = self._run_voucher_batch(
            actor,
            entries,
            default_book_id=book_id,
            default_kind="reversal",
            default_reason=payload.reason,
        )
        return {
            "action": "reversal",
            "kind": "reversal",
            "book_id": book_id,
            "reason": payload.reason,
            "total": len(payload.items),
            "succeeded": succeeded,
            "failed": failed,
            "results": results,
        }

    def retry_voucher_batch(self, actor, payload):
        """Retry failed voucher preparation items, possibly across books."""
        results, succeeded, failed = self._run_voucher_batch(actor, payload.items)
        return {
            "action": "retry",
            "total": len(payload.items),
            "succeeded": succeeded,
            "failed": failed,
            "results": results,
        }

    def add_exception(self, actor, book_id, document_id, payload):
        """Append an auditable exception reason to a document.

        Exception records are append-only (database triggers reject updates and
        deletes) and also leave a normal document event so the timeline shows
        who recorded what and when. Recording does not mutate the document's
        status or version.
        """
        company_id = self._scope(actor, book_id, "read")
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            permissions = book["permissions"]
            if not (permissions.get("edit") or permissions.get(REVIEW_PERMISSION)):
                raise AccountingError("当前账号无权登记单据异常原因", 403)
            row = self._require_document(conn, book, document_id)
            at = now()
            conn.execute(
                "INSERT INTO document_exception_records "
                "(id, firm_id, company_id, book_id, document_id, category, reason, "
                "registered_by, registered_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    f"dex_{uuid4().hex[:24]}",
                    row["firm_id"],
                    company_id,
                    row["book_id"],
                    document_id,
                    payload.category,
                    payload.reason,
                    actor.user_id,
                    at,
                ),
            )
            self._append_event(
                conn,
                row["firm_id"],
                company_id,
                document_id,
                "exception_recorded",
                row["status"],
                row["status"],
                actor,
                f"[{EXCEPTION_CATEGORIES[payload.category]}] {payload.reason}",
                at,
            )
            row = self._require_document(conn, book, document_id)
            result = self._detail(conn, row)
        self._emit_metric_safe(
            actor,
            "document_exception_recorded",
            result,
            payload={"category": payload.category},
        )
        return result

    def cancel(self, actor, book_id, document_id, payload):
        company_id = self._scope(actor, book_id, "read")
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            row = self._require_document(conn, book, document_id, for_update=True)
            self._require_version(row, payload.expected_version)
            if row["status"] not in CANCELLABLE_STATUSES:
                raise AccountingError("当前状态不能作废", 409)
            permissions = book["permissions"]
            if row["status"] == "submitted":
                if actor.user_id != row["created_by"] and not permissions.get(REVIEW_PERMISSION):
                    raise AccountingError("已提交单据只能由制单人或具备复核权限的人员作废", 403)
            elif not permissions.get("edit"):
                raise AccountingError("当前账号没有作废单据的编辑权限", 403)
            at = now()
            if row["document_type"] == "arrears_settlement":
                from .fleet import cancel

                cancel(conn, self.db, actor, book, row, payload.reason, at)
            previous = row["status"]
            conn.execute(
                "UPDATE accounting_documents SET status='cancelled', cancelled_by=?, "
                "cancelled_at=?, cancel_reason=?, version=version+1, updated_by=?, "
                "updated_at=? WHERE id=? AND version=?",
                (
                    actor.user_id,
                    at,
                    payload.reason,
                    actor.user_id,
                    at,
                    document_id,
                    payload.expected_version,
                ),
            )
            self._append_event(
                conn,
                row["firm_id"],
                company_id,
                document_id,
                "cancelled",
                previous,
                "cancelled",
                actor,
                payload.reason,
                at,
            )
            row = self._require_document(conn, book, document_id)
            result = self._detail(conn, row)
        self._emit_metric_safe(actor, "document_cancelled", result)
        return result

    # ---------------------------------------------------------------- vouchers
    def generate_voucher(self, actor, book_id, document_id, payload):
        company_id = self._scope(actor, book_id, "voucher_prepare")
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, book_id, "voucher_prepare")
            row = self._require_document(conn, book, document_id, for_update=True)
            self._require_version(row, payload.expected_version)
            existing = self._existing_voucher_detail(conn, row, "generation")
            if existing is not None:
                return existing
            if row["status"] != "approved":
                raise AccountingError("只有已批准单据可以生成凭证", 409)
            self._check_receivable(conn, actor, row)
            link = self._voucher_link(conn, row["id"], "generation")
            attempt = 1 if link is None else int(link["attempt"]) + 1
            policy = self.review_policy.policy_in_transaction(conn, book_id)
            voucher = self._build_document_voucher(conn, row, policy, attempt)
            prepared = ManualReviewService(self.db).prepare_in_transaction(conn, actor, voucher)
            self._store_voucher_request(
                conn,
                actor,
                book,
                row["id"],
                "generation",
                attempt,
                prepared["request"]["id"],
            )
            row = self._require_document(conn, book, document_id)
            result = self._detail(conn, row)
        self._emit_metric_safe(actor, "voucher_requested", result, payload={"kind": "generation"})
        return result

    def review_voucher(self, actor, book_id, document_id, payload):
        company_id = self._scope(actor, book_id, "voucher_review")
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, book_id, "voucher_review")
            row = self._require_document(conn, book, document_id, for_update=True)
            self._require_version(row, payload.expected_version)
            existing = self._posted_voucher_detail(conn, row, "generation")
            if existing is not None:
                return existing
            link = self._voucher_link(conn, row["id"], "generation")
            if link is None:
                raise AccountingError("单据尚未申请生成凭证", 409)
            if row["status"] != "approved":
                raise AccountingError("只有已批准单据可以复核生成凭证", 409)
            self._post_voucher_request(conn, actor, book_id, link, payload)
            row = self._require_document(conn, book, document_id)
            result = self._detail(conn, row)
        self._emit_metric_safe(actor, "voucher_posted", result, payload={"kind": "generation"})
        return result

    def request_reversal(self, actor, book_id, document_id, payload):
        company_id = self._scope(actor, book_id, "voucher_prepare")
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, book_id, "voucher_prepare")
            row = self._require_document(conn, book, document_id, for_update=True)
            self._require_version(row, payload.expected_version)
            existing = self._existing_voucher_detail(conn, row, "reversal")
            if existing is not None:
                return existing
            if row["status"] == "reversed":
                raise AccountingError("单据已经红冲，不能重复申请", 409)
            if row["status"] != "approved":
                raise AccountingError("只有已批准单据可以申请红冲", 409)
            generation = self._voucher_link(conn, row["id"], "generation")
            if generation is None:
                raise AccountingError("请先生成并记账凭证，再申请红冲", 409)
            original = self._posting_voucher(
                conn, generation, self._voucher_request(conn, generation)
            )
            if original is None:
                raise AccountingError("单据凭证尚未记账，不能申请红冲", 409)
            link = self._voucher_link(conn, row["id"], "reversal")
            attempt = 1 if link is None else int(link["attempt"]) + 1
            voucher = self._build_reversal_voucher(conn, row, original, payload.reason, attempt)
            prepared = ManualReviewService(self.db).prepare_in_transaction(conn, actor, voucher)
            self._store_voucher_request(
                conn,
                actor,
                book,
                row["id"],
                "reversal",
                attempt,
                prepared["request"]["id"],
            )
            row = self._require_document(conn, book, document_id)
            result = self._detail(conn, row)
        self._emit_metric_safe(
            actor, "voucher_reversal_requested", result, payload={"kind": "reversal"}
        )
        return result

    def review_reversal(self, actor, book_id, document_id, payload):
        company_id = self._scope(actor, book_id, "voucher_review")
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, book_id, "voucher_review")
            row = self._require_document(conn, book, document_id, for_update=True)
            self._require_version(row, payload.expected_version)
            existing = self._posted_voucher_detail(conn, row, "reversal")
            if existing is not None:
                return existing
            link = self._voucher_link(conn, row["id"], "reversal")
            if link is None:
                raise AccountingError("单据尚未申请红冲", 409)
            if row["status"] != "approved":
                raise AccountingError("只有已批准且未红冲的单据可以复核红冲", 409)
            self._post_voucher_request(conn, actor, book_id, link, payload)
            row = self._require_document(conn, book, document_id)
            result = self._detail(conn, row)
        self._emit_metric_safe(
            actor, "voucher_reversal_posted", result, payload={"kind": "reversal"}
        )
        return result

    def withdraw_voucher_request(self, actor, book_id, document_id, kind, payload):
        """Withdraw a pending voucher request without deleting its history.

        Delegates to the manual-review withdrawal flow so ownership, current
        pending version, idempotency and audit stay in one place. Workbench
        history (request, withdrawal record, attempt) is retained; the same
        document can request a fresh voucher attempt afterwards.
        """
        self._scope(actor, book_id, "edit")
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "edit")
            row = self._require_document(conn, book, document_id)
            link = self._voucher_link(conn, row["id"], kind)
            if link is None:
                message = "单据尚未申请生成凭证" if kind == "generation" else "单据尚未申请红冲"
                raise AccountingError(message, 409)
            request = self._voucher_request(conn, link)
            request_id = request["id"]
        ManualReviewService(self.db).withdraw(
            actor,
            request_id,
            ManualReviewWithdrawal(
                expected_version=payload.request_version,
                reason=payload.reason,
            ),
        )
        result = self.detail(actor, book_id, document_id)
        self._emit_metric_safe(
            actor,
            "voucher_withdrawn",
            result,
            payload={"kind": kind, "request_id": request_id},
        )
        return result

    def _voucher_report_view(self, conn, link):
        view = self._voucher_link_view(conn, link)
        return {
            "kind": view["kind"],
            "kind_label": view["kind_label"],
            "attempt": view["attempt"],
            "review_request_id": view["review_request_id"],
            "request_version": view["request_version"],
            "status": view["status"],
            "status_label": view["status_label"],
            "request_status": view["request_status"],
            "prepared_by": view["prepared_by"],
            "prepared_name": view["prepared_name"],
            "prepared_at": view["prepared_at"],
            "reviewed_by": view["reviewed_by"],
            "reviewed_name": view["reviewed_name"],
            "reviewed_at": view["reviewed_at"],
            "review_reason": view["review_reason"],
            "withdrawn": view["withdrawn"],
            "withdrawal_reason": view["withdrawal_reason"],
            "voucher": view["voucher"],
        }

    def _reconciliation_item(self, conn, row):
        base = self._serialize(row, row["line_count"])
        item = {
            key: base[key]
            for key in (
                "id",
                "book_id",
                "document_type",
                "document_type_label",
                "document_no",
                "period",
                "document_date",
                "summary",
                "counterparty",
                "total_amount_cents",
                "total_amount",
                "status",
                "status_label",
                "version",
            )
        }
        links = {}
        for kind in ("generation", "reversal"):
            link = self._voucher_link(conn, row["id"], kind)
            links[kind] = self._voucher_report_view(conn, link) if link is not None else None
        generation = links["generation"]
        reversal = links["reversal"]
        generation_status = generation["status"] if generation else "not_requested"
        reversal_status = reversal["status"] if reversal else "not_requested"
        stage = "reversed" if row["status"] == "reversed" else generation_status
        total_cents = int(row["total_amount_cents"])
        generation_voucher = (generation or {}).get("voucher") or {}
        reversal_voucher = (reversal or {}).get("voucher") or {}
        amount_matched = None
        if generation_status == "posted":
            amount_matched = (
                bool(generation_voucher) and int(generation_voucher["amount_cents"]) == total_cents
            )
        reversal_amount_matched = None
        if reversal_status == "posted":
            reversal_amount_matched = (
                bool(reversal_voucher) and int(reversal_voucher["amount_cents"]) == total_cents
            )
        anomalies = []
        if generation_status == "posted" and amount_matched is False:
            anomalies.append("生成凭证金额与单据金额不一致")
        if reversal_status == "posted" and reversal_amount_matched is False:
            anomalies.append("红冲凭证金额与单据金额不一致")
        if row["status"] == "reversed" and reversal_status != "posted":
            anomalies.append("单据已红冲但红冲凭证未记账")
        if row["status"] == "approved" and reversal_status == "posted":
            anomalies.append("红冲凭证已记账但单据仍为已批准")
        reversal_pending = row["status"] == "approved" and reversal_status in (
            "pending",
            "approved",
        )
        withdrawn_reversal = reversal_status == "withdrawn"
        needs_attention = (
            bool(anomalies)
            or stage in ("not_requested", "withdrawn", "pending", "approved")
            or reversal_pending
            or withdrawn_reversal
        )
        item.update(
            {
                "stage": stage,
                "stage_label": REPORT_STAGE_LABELS.get(stage, stage),
                "generation_status": generation_status,
                "generation_status_label": (
                    generation["status_label"]
                    if generation
                    else REPORT_STAGE_LABELS["not_requested"]
                ),
                "reversal_status": reversal_status,
                "reversal_status_label": (
                    reversal["status_label"] if reversal else REPORT_STAGE_LABELS["not_requested"]
                ),
                "generation": generation,
                "reversal": reversal,
                "amount_matched": amount_matched,
                "reversal_amount_matched": reversal_amount_matched,
                "reversal_pending": reversal_pending,
                "withdrawn_reversal": withdrawn_reversal,
                "needs_attention": needs_attention,
                "anomalies": anomalies,
            }
        )
        return item

    def voucher_reconciliation(
        self, actor, book_id, *, period=None, document_type=None, limit=200, offset=0
    ):
        """Report approved/reversed documents versus their voucher links.

        The report is computed from stored document lines/headers, voucher
        links and posted vouchers inside the same read transaction; it never
        mutates data or fabricates voucher numbers. Amounts are compared in
        integer cents and aggregated per stage.
        """
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            clauses = ["d.book_id=?", "d.status IN ('approved','reversed')"]
            params = [book_id]
            if period is not None:
                clauses.append("d.period=?")
                params.append(period)
            if document_type is not None:
                clauses.append("d.document_type=?")
                params.append(document_type)
            where = " AND ".join(clauses)
            rows = conn.execute(
                "SELECT d.*, (SELECT COUNT(*) FROM accounting_document_lines l "
                "WHERE l.document_id=d.id) AS line_count FROM accounting_documents d "
                f"WHERE {where} ORDER BY d.document_no ASC, d.id ASC",
                params,
            ).fetchall()
            by_stage = {stage: 0 for stage in REPORT_STAGE_LABELS}
            stage_amounts = {stage: 0 for stage in REPORT_STAGE_LABELS}
            summary = {
                "documents": 0,
                "amount_cents": 0,
                "needs_attention": 0,
                "amount_mismatch": 0,
                "reversal_pending": 0,
                "withdrawn_reversal": 0,
            }
            items = []
            for index, row in enumerate(rows):
                item = self._reconciliation_item(conn, row)
                cents = int(row["total_amount_cents"])
                summary["documents"] += 1
                summary["amount_cents"] += cents
                by_stage[item["stage"]] += 1
                stage_amounts[item["stage"]] += cents
                if item["needs_attention"]:
                    summary["needs_attention"] += 1
                if item["amount_matched"] is False or item["reversal_amount_matched"] is False:
                    summary["amount_mismatch"] += 1
                if item["reversal_pending"]:
                    summary["reversal_pending"] += 1
                if item["withdrawn_reversal"]:
                    summary["withdrawn_reversal"] += 1
                if offset <= index < offset + limit:
                    items.append(item)
            summary["amount"] = cents_to_money(summary["amount_cents"])
            summary["by_stage"] = by_stage
            summary["by_stage_amount_cents"] = stage_amounts
            summary["by_stage_amount"] = {
                stage: cents_to_money(value) for stage, value in stage_amounts.items()
            }
            summary["posted_amount_cents"] = stage_amounts["posted"]
            summary["posted_amount"] = cents_to_money(stage_amounts["posted"])
            summary["reversed_amount_cents"] = stage_amounts["reversed"]
            summary["reversed_amount"] = cents_to_money(stage_amounts["reversed"])
            summary["pending_amount_cents"] = stage_amounts["pending"] + stage_amounts["approved"]
            summary["pending_amount"] = cents_to_money(summary["pending_amount_cents"])
            summary["not_requested_amount_cents"] = stage_amounts["not_requested"]
            summary["not_requested_amount"] = cents_to_money(stage_amounts["not_requested"])
            summary["withdrawn_amount_cents"] = stage_amounts["withdrawn"]
            summary["withdrawn_amount"] = cents_to_money(stage_amounts["withdrawn"])
        return {
            "book_id": book_id,
            "book_name": book["name"],
            "company_id": book["company_id"],
            "company_name": book["company_name"],
            "period": period,
            "document_type": document_type,
            "generated_at": now(),
            "summary": summary,
            "items": items,
            "total": len(rows),
            "limit": limit,
            "offset": offset,
            "has_more": offset + len(items) < len(rows),
        }
