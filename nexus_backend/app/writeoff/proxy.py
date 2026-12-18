"""Cashier confirmation binds a third-party receipt to one receivable and approved proof."""

from uuid import uuid4

from pydantic import Field, StrictStr, StrictInt

from ..accounting.domain import AccountingError
from ..accounting.models import InputModel
from ..accounting.service import now
from ..documents.fleet import evidence


class Check(InputModel):
    receipt_id: StrictStr
    item_id: StrictStr
    document_id: StrictStr
    attachment_id: StrictStr
    version: StrictInt = Field(gt=0)
    reason: StrictStr = Field(min_length=4, max_length=300)


def grant(conn, book, user):
    row = conn.execute(
        "SELECT granted_at FROM book_duty_roles WHERE book_id=? AND user_id=? AND role='funds_operator' AND state='active'",
        (book, user),
    ).fetchone()
    return row["granted_at"] if row else None


def proof(conn, r, item, doc_id, version, attachment_id):
    doc = conn.execute(
        "SELECT d.*,e.name AS debtor FROM accounting_documents d JOIN company_master_entities e ON e.id=? AND e.company_id=d.company_id AND e.kind='counterparty' WHERE d.book_id=? AND d.id=? AND d.status='approved' AND d.document_type='income_confirmation' AND d.reversal_of_id IS NULL",
        (item["counterparty_id"], r["book_id"], doc_id),
    ).fetchone()
    if (
        not doc
        or doc["version"] != version
        or not doc["reviewed_by"]
        or doc["reviewed_by"] == doc["created_by"]
        or doc["counterparty"] != doc["debtor"]
        or doc["debtor"] == r["counterparty_name"]
        or doc["total_amount_cents"] != item["amount_cents"]
        or r["direction"] != "in"
        or not r["contract_no"]
        or not r["counterparty_name"]
        or not r["receipt_no"]
        or not any(
            f" {r['contract_no']} {r['counterparty_name']}代付 {r['receipt_no']} "
            in f" {text or ''} "
            for text in (doc["summary"], doc["review_note"])
        )
    ):
        raise AccountingError(
            "代付需同一账套、同一客户及全额应收的已审核收入确认单。摘要或审核意见请按顺序用空格分隔合同号、付款人名称加代付、回单号。",
            409,
        )
    digest = evidence(conn, doc_id).get(attachment_id)
    if not digest:
        raise AccountingError("代付证明缺失或已撤回，请车队补证后重新核实", 409)
    return digest


def current(conn, r):
    return conn.execute(
        "SELECT * FROM writeoff_proxy_checks WHERE book_id=? AND receipt_id=? ORDER BY created_at DESC,id DESC LIMIT 1",
        (r["book_id"], r["id"]),
    ).fetchone()


def require_proxy(conn, r, items, amount, actor_id):
    check = current(conn, r) if "receipt_no" in dict(r) else None
    if (
        not check
        or len(items) != 1
        or check["item_id"] != items[0]["id"]
        or check["amount_cents"] != amount
        or check["confirmed_by"] == actor_id
        or grant(conn, r["book_id"], check["confirmed_by"]) != check["granted_at"]
        or proof(conn, r, items[0], check["document_id"], check["version"], check["attachment_id"])
        != check["sha256"]
    ):
        raise AccountingError("银行交易对象与往来单位不符，请先核实代付依据，不能直接核销", 409)

    return {
        k: check[k]
        for k in (
            "id",
            "receipt_id",
            "item_id",
            "confirmed_by",
            "created_at",
            "attachment_id",
            "document_id",
            "version",
            "sha256",
        )
    }


class Checks:
    def __init__(self, service):
        self.service = service

    def list(self, actor, bid):
        with self.service.db.transaction(actor=actor) as conn:
            book = self.service.access.book(conn, actor, bid, "read")
            cashier = bool(grant(conn, bid, actor.user_id) and book["permissions"]["edit"])
            rows = conn.execute(
                "SELECT c.receipt_id,c.document_id,c.version,c.item_id,c.created_at,c.reason,c.confirmed_by,d.document_no,"
                "CASE WHEN d.status='approved' AND d.version=c.version AND EXISTS(SELECT 1 FROM book_duty_roles g WHERE "
                "g.book_id=c.book_id AND g.role='funds_operator' AND g.user_id=c.confirmed_by AND g.granted_at=c.granted_at AND g.state='active') "
                "AND NOT EXISTS(SELECT 1 FROM document_attachment_withdrawals w WHERE w.attachment_id=c.attachment_id) THEN 1 ELSE 0 END AS active "
                "FROM writeoff_proxy_checks c JOIN accounting_documents d ON c.document_id=d.id AND d.book_id=c.book_id "
                "WHERE c.book_id=? ORDER BY c.created_at DESC,c.id DESC",
                (bid,),
            ).fetchall()
            docs = []
            if cashier:
                docs = [
                    dict(x)
                    for x in conn.execute(
                        "SELECT d.id AS document_id,d.version,d.document_no,d.summary,d.counterparty,d.total_amount_cents,a.id AS attachment_id,a.filename FROM accounting_documents d JOIN accounting_document_attachments a ON a.document_id=d.id AND a.book_id=d.book_id "
                        "WHERE d.book_id=? AND d.status='approved' AND d.document_type='income_confirmation' AND d.reversal_of_id IS NULL "
                        "AND NOT EXISTS(SELECT 1 FROM document_attachment_withdrawals w WHERE w.attachment_id=a.id) ORDER BY d.document_no,a.id",
                        (bid,),
                    ).fetchall()
                ]
            return dict(
                book_id=bid,
                can_confirm=cashier,
                proofs=docs,
                confirmed=[{**dict(x), "active": bool(x["active"])} for x in rows]
                if book["permissions"]["edit"] or book["permissions"]["review"]
                else [],
            )

    def confirm(self, actor, bid, p):
        company = self.service._read_book(actor, bid)["company_id"]
        with self.service.db.transaction(
            actor=actor, write=True, company_id=company, write_scope="company"
        ) as conn:
            book = self.service.access.book(conn, actor, bid, "edit")
            self.service._require_open_period(conn, book)
            at = grant(conn, bid, actor.user_id)
            if not at:
                raise AccountingError("仅本账套出纳可以核实代付", 403)
            r = self.service._receipt(conn, bid, p.receipt_id)
            item = conn.execute(
                "SELECT * FROM subledger_items WHERE id=? AND book_id=? AND kind='receivable' AND status IN ('open','partial')",
                (p.item_id, bid),
            ).fetchone()
            if (
                not item
                or r["state"] not in ("unmatched", "ambiguous")
                or len(p.reason.strip()) < 4
                or r["amount_cents"]
                > item["amount_cents"] - self.service.subledger._remaining(conn, item["id"])
            ):
                raise AccountingError("请核对回单、应收余额和代付核实说明", 409)
            sha = proof(conn, r, item, p.document_id, p.version, p.attachment_id)
            if conn.execute(
                "SELECT 1 FROM writeoff_proxy_checks WHERE book_id=? AND sha256=? AND receipt_id<>?",
                (bid, sha, r["id"]),
            ).fetchone():
                raise AccountingError("代付证明已用于其他回单", 409)
            old = current(conn, r)
            if old:
                if old["item_id"] != p.item_id:
                    raise AccountingError("回单已绑定其他应收事项", 409)
                if (
                    grant(conn, bid, old["confirmed_by"]) == old["granted_at"]
                    and evidence(conn, old["document_id"]).get(old["attachment_id"])
                    == old["sha256"]
                ):
                    if old["confirmed_by"] == actor.user_id and all(
                        old[k] == v for k, v in p.model_dump().items()
                    ):
                        return dict(replay=True)
                    raise AccountingError("回单已有核实记录，请刷新", 409)
            conn.execute(
                "INSERT INTO writeoff_proxy_checks(id,firm_id,company_id,book_id,receipt_id,item_id,document_id,version,attachment_id,sha256,amount_cents,confirmed_by,granted_at,reason,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    uuid4().hex,
                    book["firm_id"],
                    company,
                    bid,
                    r["id"],
                    item["id"],
                    p.document_id,
                    p.version,
                    p.attachment_id,
                    sha,
                    r["amount_cents"],
                    actor.user_id,
                    at,
                    p.reason,
                    now(),
                ),
            )
            return dict(replay=False)
