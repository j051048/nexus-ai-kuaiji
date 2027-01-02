"""Read-only, scoped accounting reference search. Never infer a link from equal amounts."""

from __future__ import annotations
import json
from typing import Literal

from fastapi import APIRouter, Depends, Request, Response
from pydantic import Field, StrictInt, StrictStr, model_validator

from ..accounting.access import AccessControl, FIRM_EDITORS
from ..accounting.domain import AccountingError
from ..accounting.invariants import MAX_CENTS, validate_period
from ..accounting.models import InputModel
from ..accounting.service import fingerprint
from ..invoices.service import InvoiceImportService
from .imports import FscImportService
from .sheet_vouchers import LABELS, verify_source
from .industry_period import SCHEDULES
from . import group_questions
from ..accounting.queries import inactive_source_sql

PAGE = 25
Kind = Literal["all", "bank", "voucher", "document", "contract", "payment", "sheet", "invoice"]


class Search(InputModel):
    period: StrictStr
    through: StrictStr | None = None
    q: StrictStr = Field(default="", max_length=80)
    kind: Kind = "all"
    recent: bool = Field(default=False, strict=True)
    question: StrictStr = Field(default="", max_length=120)
    company_id: StrictStr | None = Field(default=None, min_length=1, max_length=100)
    minimum: StrictInt | None = Field(default=None, ge=0, le=MAX_CENTS)
    maximum: StrictInt | None = Field(default=None, ge=0, le=MAX_CENTS)
    offset: StrictInt = Field(default=0, ge=0, le=5000, multiple_of=PAGE)
    inspect: StrictStr | None = Field(default=None, pattern="^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def bounded(self):
        def index(month):
            year, m = map(int, validate_period(month).split("-"))
            return year * 12 + m

        if not 0 <= index(self.through or self.period) - index(self.period) < 12:
            raise ValueError("请按先后顺序选择不超过 12 个月的会计期间")
        if self.question and (
            self.q or self.minimum is not None or self.maximum is not None or self.kind != "all"
        ):
            raise ValueError("中文问数不能同时指定关键词、金额或类型")
        if self.recent and (
            self.question
            or self.q
            or self.minimum is not None
            or self.maximum is not None
            or self.kind != "all"
        ):
            raise ValueError("最近办理请仅指定单位与月份")
        if (
            not self.recent
            and not self.question
            and not self.q
            and self.minimum is None
            and self.maximum is None
        ):
            raise ValueError("请输入查找内容或金额范围")
        if self.minimum is not None and self.maximum is not None and self.minimum > self.maximum:
            raise ValueError("最低金额不能超过最高金额")
        return self


def build_group_query_router(actor_dependency):
    router = APIRouter(prefix="/api/fsc", tags=["fsc"])

    @router.post("/group-query")
    def query(
        request: Request, response: Response, payload: Search, actor=Depends(actor_dependency)
    ):
        # Search terms do not belong in request URLs, access logs or client read cache.
        response.headers["Cache-Control"] = "private, no-store"
        return GroupQuery(request.app.state.service.db).run(actor, payload)

    return router


# Each branch selects the same small record. Only exact IDs may join on drill-down.
# The outer ordering covers ties across books, days and lines of the same batch.
def _branches(pg):
    def expand():
        if pg:
            return "CROSS JOIN LATERAL jsonb_array_elements(t.rows_json::jsonb) AS j(value)"
        return "CROSS JOIN json_each(t.rows_json) AS j"

    def cell(*keys):
        if pg:
            return "j.value #>> '{" + ",".join(keys) + "}'"
        return "json_extract(j.value,'$." + ".".join(keys) + "')"

    scope = "JOIN scoped b ON b.id=t.book_id AND t.firm_id=b.firm_id AND t.company_id=b.company_id"
    dated = scope + " AND t.period=b.period"
    group = (
        " || ' ' || ".join("coalesce(" + cell("raw", "group", str(i)) + ",'')" for i in range(3))
        if pg
        else " || ' ' || ".join(
            f"coalesce(json_extract(j.value,'$.raw.group[{i}]'),'')" for i in range(3)
        )
    )
    return {
        "bank": """SELECT t.book_id,'bank',t.id,0,t.external_id,t.date,t.description,t.counterparty,
                    t.amount_cents,t.direction FROM sources t JOIN scoped b ON b.id=t.book_id
                    WHERE t.source_kind='bank'""",
        "document": f"""SELECT t.book_id,'document',t.id,0,t.document_no,t.document_date,
                    t.summary,t.counterparty,t.total_amount_cents,t.status FROM accounting_documents t {dated}""",
        "contract": f"""SELECT t.book_id,'contract',t.id,0,t.contract_no,t.signed_on,t.contract_type,
                   t.counterparty,t.amount_cents,t.status FROM stamp_duty_contracts t {dated}""",
        "payment": f"""SELECT t.book_id,'payment',t.id,0,t.source_ref,t.payment_date,
                   trim(t.oa_event_id || ' ' || t.invoice_no),t.supplier_name,t.amount_cents,t.status
                   FROM payment_ledger_entries t {dated}""",
        "voucher": f"""SELECT t.book_id,'voucher',t.id,0,
                    t.voucher_type || '-' || CAST(t.voucher_no AS TEXT), t.voucher_date,
                    t.description,'',(SELECT SUM(l.debit_cents) FROM voucher_lines l WHERE l.voucher_id=t.id),t.status
                    FROM vouchers t {dated} WHERE t.status='posted'""",
        "sheet": f"""SELECT t.book_id,'sheet',t.id,CAST({cell("raw", "source_line")} AS INTEGER),
                    {cell("external_id")},{cell("date")},trim({group}),
                    trim(CASE WHEN t.source_object IN ('taxi_ledger','property_prepaid') THEN COALESCE({cell("raw", "industry", "contract")},'') ELSE '' END
                    || ' ' || CASE WHEN t.source_object='taxi_ledger' THEN COALESCE({cell("raw", "industry", "driver")},'') ELSE '' END),
                    CAST({cell("amount_cents")} AS BIGINT),t.source_object FROM fsc_import_envelopes t {dated} {expand()}
                    WHERE t.source_system='industry_original'
                    AND t.source_object IN ('taxi','property','media','management','taxi_ledger','media_schedule','media_followup','property_prepaid','utilities')
                    AND t.status IN ('draft','confirmed')""",
        "invoice": f"""SELECT t.book_id,'invoice',t.id,CAST({cell("line")} AS INTEGER),
                    {cell("number")},coalesce({cell("date")},''),coalesce({cell("item")},''),
                    trim(coalesce({cell("seller")},'') || ' ' || coalesce({cell("buyer")},'')),
                    CAST({cell("total_cents")} AS BIGINT),'imported' FROM invoice_import_batches t {scope} {expand()}""",
    }


class GroupQuery:
    def __init__(self, db):
        self.db = db
        self.access = AccessControl()

    def _books(self, conn, actor, args):
        if self.access.firm_role(conn, actor) not in FIRM_EDITORS:
            raise AccountingError("当前账号无共享中心查数权限", 403)
        ids = [
            r[0]
            for r in conn.execute(
                "SELECT id FROM books WHERE firm_id=? AND period BETWEEN ? AND ?",
                (actor.firm_id, args.period, args.through or args.period),
            )
        ]
        books = {}
        for start in range(0, len(ids), 100):
            readable = self.access.readable_books(
                conn, actor, ids[start : start + 100], allow_delegation=False, tag=False
            )
            for bid, book in readable.items():
                if book["permissions"]["review"] or book["permissions"]["edit"]:
                    books[bid] = book
            if len(books) > 120:
                raise AccountingError("账套范围超过 120 套，请缩短会计期间", 422)
        return books

    def _find(self, conn, actor, books, args, plan):
        branches = _branches(self.db.is_postgres)
        data = " UNION ALL ".join(v for k, v in branches.items() if args.kind in ("all", k))
        values = [actor.firm_id, *books]
        predicates = []
        if plan and plan.direction:
            # Count current bank rows, never add the corresponding invoice or voucher.
            predicates.extend(
                [
                    "state=?",
                    "EXISTS(SELECT 1 FROM sources s WHERE s.id=records.ref AND s.book_id=records.book_id AND NOT ("
                    + inactive_source_sql(self.db.dialect)
                    + "))",
                ]
            )
            values.append(plan.direction)
        if plan and plan.column == "party":
            predicates.append("lower(trim(party))=lower(?)")
            values.append(args.q)
        elif plan and plan.column == "sheet_key":
            predicates.append(
                "state IN ('media','media_schedule','media_followup')"
                if plan.marker == "项目"
                else "state IN ('taxi','taxi_ledger')"
            )
            predicates.append(
                "(lower(summary)=lower(?) OR lower(substr(summary,1,length(?)+1))=lower(? || ' '))"
            )
            values.extend([args.q] * 3)
        elif args.q:
            term = args.q.replace("!", "!!").replace("%", "!%").replace("_", "!_")
            values.extend(["%" + term + "%"] * 3)
            predicates.append(
                "("
                + " OR ".join(
                    f"lower({c}) LIKE lower(?) ESCAPE '!'"
                    for c in ("record_no", "summary", "party")
                )
                + ")"
            )
        if args.minimum is not None:
            predicates.append("abs(amount_cents)>=?")
            values.append(args.minimum)
        if args.maximum is not None:
            predicates.append("abs(amount_cents)<=?")
            values.append(args.maximum)
        if not predicates:
            predicates.append("1=1")
        select = "SELECT * FROM records"
        order = "day DESC"
        if args.recent:
            actions = []
            for kind, table, owner, stamp in (
                ("document", "accounting_documents", "created_by", "created_at"),
                ("invoice", "invoice_import_batches", "created_by", "created_at"),
                ("voucher", "vouchers", "posted_by", "posted_at"),
                ("sheet", "fsc_import_envelopes", "created_by", "created_at"),
                ("payment", "payment_ledger_entries", "updated_by", "updated_at"),
            ):
                actions.append(
                    f"SELECT t.book_id,'{kind}' AS kind,t.id AS ref,t.{stamp} AS handled_at FROM {table} t JOIN scoped b ON b.id=t.book_id WHERE t.{owner}=?"
                )
                values.append(actor.user_id)
            select = (
                "SELECT records.*,mine.handled_at FROM records JOIN ("
                + " UNION ALL ".join(actions)
                + ") mine USING(book_id,kind,ref)"
            )
            order = "handled_at DESC"
        sql = f"""WITH scoped AS (SELECT id,company_id,firm_id,period FROM books
                  WHERE firm_id=? AND id IN ({",".join("?" for _ in books)})),
             records(book_id,kind,ref,line,record_no,day,summary,party,amount_cents,state) AS ({data})
             {select} WHERE {" AND ".join(predicates)}
             ORDER BY {order},book_id,kind,ref,line LIMIT ? OFFSET ?"""
        bounds = [group_questions.LIMIT + 1, 0] if plan else [PAGE + 1, args.offset]
        return conn.execute(sql, tuple(values + bounds)).fetchall()

    def run(self, actor, args):
        args, plan = group_questions.parse(args)
        with self.db.transaction(actor=actor) as conn:
            allowed = self._books(conn, actor, args)
            scope = {bid: b["company_id"] for bid, b in allowed.items()}
            result = self._query(conn, actor, args, plan, allowed)
        with self.db.transaction(actor=actor) as conn:
            if scope != {bid: b["company_id"] for bid, b in self._books(conn, actor, args).items()}:
                raise AccountingError("权限范围已变化，请重新查询", 409)
        return result

    def _query(self, conn, actor, args, plan, allowed):
        units = {b["company_id"]: b["company_name"] for b in allowed.values()}
        if args.company_id and args.company_id not in units:
            raise AccountingError("单位不在当前可查范围，请重新选择", 403)
        books = {
            bid: b
            for bid, b in allowed.items()
            if not args.company_id or b["company_id"] == args.company_id
        }
        rows = self._find(conn, actor, books, args, plan) if books else []
        answer = None
        if plan:
            answer = group_questions.summary(plan, books, rows, args)
            rows = rows[args.offset :]
        items = []
        filters = args.model_dump(exclude={"inspect"}) | {
            "allowed": sorted(books),
            "answer": answer,
        }
        for record in rows[:PAGE]:
            book = books[record["book_id"]]
            item = dict(record)
            if item["amount_cents"] is not None:
                item["amount_cents"] = int(item["amount_cents"])
            identity = fingerprint([actor.firm_id, actor.user_id, filters, item])
            item.pop("ref")
            if item["kind"] == "sheet":
                recipe = item.pop("state")
                item.update(
                    source_label=LABELS[recipe],
                    contract_amount=recipe in SCHEDULES or recipe == "media_followup",
                )
            item.update(
                identity=identity,
                company_id=book["company_id"],
                company_name=book["company_name"],
                book_name=book["name"],
                period=book["period"],
            )
            if args.inspect == identity:
                return {"item": item, "detail": self._detail(conn, actor, book, record)}
            items.append(item)
        if args.inspect:
            raise AccountingError("授权或查询结果已变化，请重新查询", 409)
        return {
            "items": items,
            "has_more": len(rows) > PAGE,
            "scope": [
                dict(id=k, name=v) for k, v in sorted(units.items(), key=lambda x: (x[1], x[0]))
            ],
            "answer": answer,
            "books": len(books),
            "companies": len({b["company_id"] for b in books.values()}),
        }

    def _detail(self, conn, actor, book, row):
        bid = book["id"]
        kind, ref = row["kind"], row["ref"]
        detail = {}
        draft_id = None
        voucher_id = None
        document_id = None
        if kind == "sheet":
            recipe = row["state"]
            sheet = FscImportService(self.db)._registered(conn, actor, book, recipe, ref)
            if sheet["registration"]["id"] != ref:
                raise AccountingError("原表版本已变化，请刷新", 409)
            index = next(
                i for i, group in enumerate(sheet["groups"]) if row["line"] in group["lines"]
            )
            group = sheet["groups"][index]
            if recipe == "media_followup":
                detail["followup"] = True
            if recipe in SCHEDULES and not sheet.get("voucher_blocker"):
                line = next(d for d in sheet["details"] if d["line"] == row["line"])
                detail["current_cents"] = line["industry"]["values"].get("current")
            detail.update(
                line=row["line"],
                sheet=sheet["sheet"],
                group=index + 1,
                group_count=group["count"],
                group_cents=group["total_cents"],
            )
            draft_id = next(
                (d["draft_id"] for d in sheet["vouchers"] if d["group_index"] == index), None
            )
        elif kind == "invoice":
            detail["line"] = row["line"]
            # Require the recorded accrual event, not just an imported external number.
            event = conn.execute(
                "SELECT s.id AS source_id,d.id AS draft_id,a.details FROM sources s "
                "JOIN drafts d ON d.book_id=s.book_id AND d.source_id=s.id "
                "JOIN audit_events a ON a.book_id=d.book_id AND a.object_id=d.id "
                "WHERE s.book_id=? AND s.external_id=? AND s.source_kind='business' "
                "AND a.action='invoice.accrual' AND a.firm_id=? AND a.company_id=?",
                (
                    bid,
                    InvoiceImportService._accrual_external_id(ref, row["line"]),
                    actor.firm_id,
                    book["company_id"],
                ),
            ).fetchone()
            if event:
                audit = (
                    json.loads(event["details"])
                    if isinstance(event["details"], str)
                    else event["details"]
                )
                if (
                    audit.get("batch_id"),
                    audit.get("line"),
                    audit.get("source_id"),
                    audit.get("amount_cents"),
                ) == (ref, row["line"], event["source_id"], row["amount_cents"]):
                    draft_id = event["draft_id"]
        elif kind == "bank":
            linked = conn.execute(
                "SELECT d.id FROM sources s JOIN drafts d ON d.book_id=s.book_id AND d.source_id=s.id "
                "WHERE s.book_id=? AND s.id=? AND s.source_kind='bank'",
                (bid, ref),
            ).fetchone()
            draft_id = linked["id"] if linked else None
        elif kind == "payment":
            payment = conn.execute(
                "SELECT oa_event_id,invoice_no,document_id FROM payment_ledger_entries WHERE id=? AND book_id=?",
                (ref, bid),
            ).fetchone()
            detail.update(oa_no=payment["oa_event_id"], invoice_no=payment["invoice_no"])
            document_id = payment["document_id"]
        elif kind == "document":
            document_id = ref
        elif kind == "voucher":
            voucher_id = ref
        if document_id:
            doc = conn.execute(
                "SELECT d.document_no,l.voucher_id FROM accounting_documents d LEFT JOIN accounting_document_vouchers l "
                "ON l.document_id=d.id AND l.book_id=d.book_id AND l.kind='generation' WHERE d.book_id=? AND d.id=?",
                (bid, document_id),
            ).fetchone()
            if doc:
                detail.update(document_no=doc["document_no"])
                voucher_id = doc["voucher_id"]
        if draft_id:
            draft = conn.execute(
                "SELECT s.*,d.status AS draft_state FROM drafts d JOIN sources s ON s.id=d.source_id AND d.book_id=s.book_id WHERE d.book_id=? AND d.id=?",
                (bid, draft_id),
            ).fetchone()
            if kind == "sheet":
                source = verify_source(conn, draft, draft_id)
                if not source or source["id"] != ref:
                    raise AccountingError("原表凭证关联有变化，请重新核对", 409)
            detail.update(draft_state=draft["draft_state"])
            posted = conn.execute(
                "SELECT id FROM vouchers WHERE book_id=? AND source_kind='draft' AND source_id=? AND status='posted'",
                (bid, draft_id),
            ).fetchone()
            voucher_id = posted["id"] if posted else None
        if voucher_id:
            voucher = conn.execute(
                "SELECT id,voucher_type,voucher_no FROM vouchers WHERE book_id=? AND id=? AND status='posted'",
                (bid, voucher_id),
            ).fetchone()
            if voucher:
                detail.update(
                    voucher_id=voucher["id"],
                    voucher_no=f"{voucher['voucher_type']}-{voucher['voucher_no']}",
                )
        return detail
