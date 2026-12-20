"""Mirror an explicitly linked 出管 receivable exactly once at independent posting."""

import json
from uuid import uuid4

from ..accounting.domain import AccountingError
from ..accounting.models import cents_to_money
from ..accounting.service import now
from .models import OpenItemCreate
from .service import SubledgerService


def _counterparty(conn, document, auxiliary):
    # Prefer the checked auxiliary ID. A name alone is never an item key.
    name = document["counterparty"]
    params = [document["firm_id"], document["company_id"], name]
    query = (
        "SELECT id FROM company_master_entities WHERE firm_id=? AND company_id=? "
        "AND kind='counterparty' AND active=1 AND name=?"
    )
    if "counterparty" in auxiliary:
        query += " AND id=?"
        params.append(auxiliary["counterparty"])
    choices = conn.execute(query + " LIMIT 2", tuple(params)).fetchall()
    if len(choices) != 1:
        raise AccountingError("出管应收没有唯一对应的往来单位，请核对往来档案和凭证辅助项", 409)
    return choices[0]["id"]


def register_posted_receivable(db, conn, actor, document, voucher_id):
    """Called within the posting transaction after verify_income revalidates the source."""
    if document["document_type"] != "income_confirmation":
        return
    book_id = document["book_id"]
    scope = (document["firm_id"], document["company_id"], book_id)
    records = conn.execute(
        "SELECT r.id,r.external_key,r.record_json FROM connector_record_links l "
        "JOIN connector_records r ON r.id=l.record_id AND r.channel=l.channel "
        "AND r.company_id=l.company_id AND r.firm_id=l.firm_id "
        "JOIN connector_imports i ON i.id=r.first_import_id AND i.book_id=l.book_id "
        "AND i.company_id=l.company_id AND i.firm_id=l.firm_id "
        "WHERE l.firm_id=? AND l.company_id=? AND l.book_id=? AND l.entity_id=? "
        "AND l.channel='chuguan_receivable' AND l.engine='receivable_register' "
        "AND l.entity_type='income_confirmation' AND l.status='linked'",
        (*scope, document["id"]),
    ).fetchall()
    if not records:
        return
    if len(records) != 1:
        raise AccountingError("出管应收存在多个来源，请先核对收入单", 409)
    record = records[0]
    raw = json.loads(record["record_json"])
    source = record["external_key"]
    # The import lookup may have found an existing item. Never claim a prior
    # opening, a carry or a manual row merely because its amount/party match.
    if conn.execute(
        "SELECT 1 FROM subledger_items WHERE firm_id=? AND company_id=? AND book_id=? "
        "AND (id=? OR source_id IN (?,?,?)) "
        "UNION ALL SELECT 1 FROM connector_record_links WHERE firm_id=? AND company_id=? "
        "AND book_id=? AND record_id=? AND engine='subledger' AND status='linked' LIMIT 1",
        (*scope, source, source, record["id"], voucher_id, *scope, record["id"]),
    ).fetchone():
        raise AccountingError("该出管应收已有往来或期初记录，请先核对来源，不能重复记账", 409)
    debits = conn.execute(
        "SELECT l.account_id,l.account_version,l.aux_json,l.line_no,l.debit_cents "
        "FROM vouchers v JOIN voucher_lines l ON l.voucher_id=v.id "
        "WHERE v.firm_id=? AND v.company_id=? AND v.book_id=? AND v.id=? AND v.status='posted' "
        "AND v.voucher_date=? AND v.review_mode='independent' AND v.review_maker_id<>v.review_reviewer_id "
        "AND v.reversal_of IS NULL AND l.debit_cents>0",
        (*scope, voucher_id, raw["receivable_date"]),
    ).fetchall()
    if len(debits) != 1 or debits[0]["debit_cents"] != raw["amount_cents"]:
        raise AccountingError("出管应收须独立复核，且应收借方须唯一并与原单金额一致", 409)
    line = debits[0]
    if conn.execute(
        "SELECT 1 FROM voucher_lines l JOIN subledger_control_accounts a "
        "ON a.control_account_id=l.account_id AND a.firm_id=? AND a.company_id=? "
        "WHERE l.voucher_id=? AND a.active IS TRUE AND a.effective_from<=? "
        "AND (a.effective_to IS NULL OR a.effective_to>=?) "
        "AND (l.line_no<>? OR a.kind<>'receivable') LIMIT 1",
        (
            document["firm_id"],
            document["company_id"],
            voucher_id,
            document["period"],
            document["period"],
            line["line_no"],
        ),
    ).fetchone():
        raise AccountingError("该收入凭证还涉及其他往来明细，请核对控制科目并拆分处理", 409)
    aux = json.loads(line["aux_json"])
    party = _counterparty(conn, document, aux)
    sub = SubledgerService(db)
    item = sub._create_item(
        conn,
        actor,
        OpenItemCreate(
            book_id=book_id,
            kind="receivable",
            control_account_id=line["account_id"],
            control_account_version=line["account_version"],
            counterparty_id=party,
            aux=aux,
            original_date=raw["receivable_date"],
            due_date=raw.get("due_date") or None,
            amount=cents_to_money(raw["amount_cents"]),
            source_kind="voucher",
            source_id=voucher_id,
            source_version=document["version"],
            reason="已独立复核的出管应收收入单",
        ),
    )
    conn.execute(
        "INSERT INTO connector_record_links(id,firm_id,company_id,book_id,record_id,channel,engine,"
        "entity_type,entity_id,status,detail_json,created_by,created_at) "
        "VALUES(?,?,?,?,?,'chuguan_receivable','subledger','subledger_item',?,'linked',?,?,?)",
        (
            uuid4().hex,
            *scope,
            record["id"],
            item["id"],
            json.dumps(
                {
                    "document_id": document["id"],
                    "document_version": document["version"],
                    "voucher_id": voucher_id,
                    "line_no": line["line_no"],
                }
            ),
            actor.user_id,
            now(),
        ),
    )


def check_reversal(conn, book_id, original_id):
    if conn.execute(
        "SELECT 1 FROM c01_income_receivables x JOIN subledger_allocations a ON a.item_id=x.item_id "
        "WHERE x.book_id=? AND x.voucher_id=? AND NOT EXISTS (SELECT 1 FROM subledger_allocation_reversals r "
        "WHERE r.allocation_id=a.id)",
        (book_id, original_id),
    ).fetchone():
        raise AccountingError("出管应收已核销，请先撤销对应收款核销记录再红冲", 409)
