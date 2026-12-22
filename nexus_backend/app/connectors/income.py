"""Build one unposted checklist document from an explicitly selected receivable."""

import hashlib
import json
from uuid import uuid4

from pydantic import Field

from ..accounting.domain import AccountingError
from ..accounting.models import InputModel, cents_to_money
from ..accounting.service import now
from ..documents.models import DocumentCreate, DocumentLineInput
from ..documents.service import DocumentService
from .contract_changes import effective_version


class PrepareIncome(InputModel):
    book_id: str = Field(min_length=1, max_length=120)
    fingerprint: str = Field(pattern="^[0-9a-f]{64}$")


def _rows(conn, book, actor):
    # Never project contracts, vehicles or driver details from inaccessible books.
    records = conn.execute(
        "SELECT r.id,r.channel,r.external_key,r.record_json,r.first_row_id,i.book_id,"
        "l.entity_id,l.detail_json FROM connector_records r "
        "JOIN connector_imports i ON i.id=r.first_import_id AND i.company_id=r.company_id AND i.firm_id=r.firm_id "
        "LEFT JOIN ledger_periods src ON src.book_id=i.book_id AND src.company_id=i.company_id AND src.firm_id=i.firm_id "
        "LEFT JOIN ledger_periods dst ON dst.book_id=? AND dst.ledger_id=src.ledger_id "
        "AND dst.company_id=src.company_id AND dst.firm_id=src.firm_id "
        "LEFT JOIN connector_record_links l ON l.record_id=r.id AND l.book_id=i.book_id "
        "AND l.engine='receivable_register' AND l.entity_type='income_confirmation' "
        "WHERE r.company_id=? AND r.firm_id=? AND r.channel IN ('chuguan_receivable','chuguan_contract') "
        "AND (i.book_id=? OR (dst.ledger_id IS NOT NULL AND src.period<=dst.period)) "
        "ORDER BY r.external_key,r.id",
        (book["id"], book["company_id"], book["firm_id"], book["id"]),
    ).fetchall()
    from ..accounting.access import AccessControl

    access = AccessControl()
    contracts = {}
    authorized = {book["id"]: True}
    items = []
    totals = {}
    for r in records:
        raw = json.loads(r["record_json"])
        key = raw.get("contract_no")
        if r["channel"] == "chuguan_contract":
            src = r["book_id"]
            if src not in authorized:
                try:
                    access.book(conn, actor, src)
                    authorized[src] = True
                except AccountingError as error:
                    if error.status not in (403, 404):
                        raise
                    authorized[src] = False
            contracts.setdefault(key, []).append((r["id"] if authorized[src] else None, raw))
        else:
            totals[key] = totals.get(key, 0) + int(raw["amount_cents"])
            if r["book_id"] == book["id"]:
                items.append((r, raw))
    result = []
    for r, raw in items:
        key = raw.get("contract_no")
        date = raw["receivable_date"]
        contract_id, contract = effective_version(contracts.get(key, []), date)
        problem = ""
        if not contract_id or not key:
            problem = "请补齐本账套合同并核对应收来源"
        elif contract["customer_name"] != raw["customer_name"]:
            problem = "合同客户与应收客户不同，请回源核对"
        elif (
            date[:7] != book["period"]
            or not contract.get("start_date")
            or not contract.get("end_date")
            or not contract["start_date"] <= date <= contract["end_date"]
        ):
            problem = "应收日期与合同有效期或账期不符"
        elif contract.get("status") not in ("active", "有效", "生效", "执行中"):
            problem = "合同状态待核对，请先确认续签、换车或终止情况"
        elif totals[key] > contract["amount_cents"]:
            problem = "累计应收超过合同金额，请核查清单与减免"
        stamp = [
            book["firm_id"],
            book["company_id"],
            book["id"],
            book["period"],
            contract_id,
            contract,
            r["id"],
            r["first_row_id"],
            raw,
        ]
        fp = hashlib.sha256(json.dumps(stamp, sort_keys=True).encode()).hexdigest()
        if r["entity_id"] and json.loads(r["detail_json"]).get("fingerprint") != fp:
            problem = "来源已变化，请走原单更正"
        result.append(
            dict(
                id=r["id"],
                number=r["external_key"],
                included_tax=raw.get("included_tax_cents"),
                party=raw["customer_name"],
                contract=key,
                contract_change=contract.get("change_type", ""),
                vehicle=contract.get("vehicle", ""),
                driver=contract.get("driver", ""),
                date=date,
                amount=raw["amount_cents"],
                fingerprint=fp,
                problem=problem,
                document_id=r["entity_id"],
            )
        )
    return result


def verify_income(conn, row, party, date, total, *, actor, ready=False):
    link = conn.execute(
        "SELECT record_id FROM connector_record_links WHERE book_id=? AND entity_id=? "
        "AND engine='receivable_register' AND entity_type='income_confirmation'",
        (row["book_id"], row["id"]),
    ).fetchone()
    if not link:
        return
    if ready:
        lines = conn.execute(
            "SELECT account_code, direction,amount_cents FROM accounting_document_lines WHERE document_id=?",
            (row["id"],),
        ).fetchall()
        if (
            any(not l["account_code"].strip() for l in lines)
            or sum(l["amount_cents"] for l in lines if l["direction"] == "credit") != total
        ):
            raise AccountingError("请先补齐收入单的科目和借贷明细，核对税额后再提交", 409)
    book = dict(
        id=row["book_id"],
        company_id=row["company_id"],
        firm_id=row["firm_id"],
        period=row["period"],
    )
    item = next(
        (
            x
            for x in _rows(conn, book, actor)
            if x["id"] == link["record_id"] and x["document_id"] == row["id"]
        ),
        None,
    )
    if (
        not item
        or item["problem"]
        or (party, date, total) != (item["party"], item["date"], item["amount"])
    ):
        raise AccountingError("收入单与应收来源不一致，须回源核对后再办理", 409)


def can_check_income(conn, access, actor, book):
    """Use the same live rule for the handoff hint and the protected action."""
    from ..writeoff.intake import _may_register

    return _may_register(conn, actor, book) and (
        not access.duty_roles(conn, actor, book["id"]) or access.can_prepare(conn, actor, book)
    )


class Income:
    def __init__(self, db):
        self.db = db
        self.docs = DocumentService(db)

    def _book(self, conn, actor, book_id):
        book = self.docs.access.book(conn, actor, book_id, "edit")
        if not can_check_income(conn, self.docs.access, actor, book):
            raise AccountingError("请交给获授权的核算岗核对收入", 403)
        return book

    def pending(self, actor, book_id):
        with self.db.transaction(actor=actor) as conn:
            return _rows(conn, self._book(conn, actor, book_id), actor)

    def prepare(self, actor, book_id, record_id, fingerprint):
        company = self.docs._scope(actor, book_id, "edit")
        with self.db.transaction(
            write=True, actor=actor, company_id=company, write_scope="company"
        ) as conn:
            book = self._book(conn, actor, book_id)
            self.docs._require_open_period(conn, book_id, book["period"])
            item = next((r for r in _rows(conn, book, actor) if r["id"] == record_id), None)
            if not item:
                raise AccountingError("应收资料不可用", 404)
            if item["problem"] or item["fingerprint"] != fingerprint:
                raise AccountingError(item["problem"] or "来源版本变化，请刷新核对", 409)
            if item["document_id"]:
                return self.docs._detail(
                    conn, self.docs._require_document(conn, book, item["document_id"])
                )
            # No guessed account mapping or tax treatment. A human completes the entries.
            note = f"应收 {item['number']} · 合同 {item['contract']}"[:200]
            payload = DocumentCreate(
                document_type="income_confirmation",
                document_date=item["date"],
                counterparty=item["party"],
                summary=note,
                lines=[
                    DocumentLineInput(
                        summary=note, direction="debit", amount=cents_to_money(item["amount"])
                    )
                ],
            )
            document = self.docs._insert_draft(conn, actor, book, payload)
            _link(conn, actor, book, item, document)
            return document


def _link(conn, actor, book, item, document):
    company, book_id = book["company_id"], book["id"]
    record_id, fingerprint = item["id"], item["fingerprint"]
    conn.execute(
        "INSERT INTO connector_record_links(id,firm_id,company_id,channel,book_id,record_id,engine,"
        "entity_type,entity_id,status,detail_json,created_by,created_at) "
        "VALUES(?,?,?,'chuguan_receivable',?,?,'receivable_register','income_confirmation',?,'linked',?,?,?)",
        (
            uuid4().hex,
            actor.firm_id,
            company,
            book_id,
            record_id,
            document["id"],
            json.dumps({"fingerprint": fingerprint}),
            actor.user_id,
            now(),
        ),
    )


def _classification(book, item):
    from ..automation.models import DocumentClassificationRequest

    tax = item["included_tax"]
    if (
        item["problem"]
        or item["document_id"]
        or tax is None
        or len(item["party"]) > 120
        or not 0 <= tax < item["amount"]
    ):
        return None
    return DocumentClassificationRequest(
        book_id=book["id"],
        source_ref=f"chuguan:{item['id']}:{item['fingerprint']}",
        document_type="income_confirmation",
        document_date=item["date"],
        counterparty=item["party"],
        summary=f"应收 {item['number']} · 合同 {item['contract']}"[:160],
        source_text="出管应收收入确认，价税合计 "
        + cents_to_money(item["amount"])
        + "，税额 "
        + cents_to_money(tax),
        amount=cents_to_money(item["amount"] - tax),
        tax_amount=cents_to_money(tax),
    ).model_dump(exclude={"idempotency_key"})


def prepare_registered(db, conn, actor, book, import_id):
    """Queue only reviewed mappings for clean rows of this one committed batch."""
    from ..automation.service import AutomationService
    from ..automation import draft_control

    service = AutomationService(db)
    settings = service._settings_row(conn, book["id"])
    if (
        not settings
        or not settings["l3_enabled"]
        or "income_confirmation" not in json.loads(settings["l3_whitelist_json"])
    ):
        return
    path = draft_control.latest(conn, book["id"], "income_confirmation")
    if not path or path["state"] != "enabled":
        return
    try:
        Income(db)._book(conn, actor, book["id"])
    except AccountingError as exc:
        if exc.status == 403:
            return
        raise
    accepted = {
        r["id"]
        for r in conn.execute(
            "SELECT r.id FROM connector_records r JOIN connector_import_rows i ON i.id=r.first_row_id "
            "AND i.import_id=r.first_import_id WHERE r.first_import_id=? AND r.firm_id=? AND r.company_id=? "
            "AND r.channel='chuguan_receivable' AND i.state='accepted' AND i.code<>'exception'",
            (import_id, actor.firm_id, book["company_id"]),
        ).fetchall()
    }
    for item in _rows(conn, book, actor):
        if item["id"] not in accepted:
            continue
        data = _classification(book, item)
        if data:
            service._record_task(
                conn,
                actor,
                book,
                "document_classification",
                data,
                "chuguan-" + item["fingerprint"],
                lambda c, b, settings, d=data: service._evaluate_document(c, b, settings, d),
            )


def link_registered(db, conn, actor, book, row, detail):
    """Recheck the original source before committing the draft and its link atomically."""
    Income(db)._book(conn, actor, book["id"])
    for item in _rows(conn, book, actor):
        if row["source_ref"] != f"chuguan:{item['id']}:{item['fingerprint']}":
            continue
        data = _classification(book, item)
        run = conn.execute(
            "SELECT request_json FROM automation_runs WHERE id=? AND book_id=?",
            (row["run_id"], book["id"]),
        ).fetchone()
        if (
            not data
            or not run
            or json.loads(run["request_json"]) != {"task_type": "document_classification", **data}
        ):
            break
        _link(conn, actor, book, item, detail)
        return
    raise AccountingError("应收来源已变更或已制单，请核对原单", 409)
