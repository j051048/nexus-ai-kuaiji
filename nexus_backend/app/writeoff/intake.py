"""Bank intake: immutable handoff, existing writeoff service remains the sole registrar."""

import csv
import hashlib
import io
from collections import Counter, defaultdict
from typing import Literal
from uuid import uuid4

from pydantic import Field, StrictStr

from ..accounting.domain import AccountingError
from ..accounting.models import InputModel
from ..accounting.service import now
from .bank_formats import BANK_FORMATS, parse_bank_file
from .models import WriteoffImportCreate
from .service import _fp

RULE = "bank-csv-v1"


class Upload(InputModel):
    date_from: StrictStr | None = Field(default=None, max_length=10, exclude_if=lambda v: v is None)
    date_to: StrictStr | None = Field(default=None, max_length=10, exclude_if=lambda v: v is None)
    book_id: StrictStr = Field(min_length=1, max_length=100)
    kind: Literal["bank_statement", "bank_receipt"]
    bank: Literal["chengdu_bank", "icbc"]
    filename: StrictStr = Field(min_length=1, max_length=200)
    content: StrictStr = Field(min_length=1, max_length=2_000_000)
    account: StrictStr = Field(min_length=1, max_length=100)
    bank_account_id: StrictStr | None = Field(default=None, max_length=100)


class Handoff(InputModel):
    upload: Upload
    fingerprint: StrictStr = Field(pattern="^[0-9a-f]{64}$")


class Registration(InputModel):
    book_id: StrictStr
    fingerprint: StrictStr = Field(pattern="^[0-9a-f]{64}$")


def _scope(conn, actor, service, book_id):
    book = service.access.book(conn, actor, book_id, "edit")
    service._require_open_period(conn, book)
    return book


def _check(conn, book, p):
    from ..accounting.intake_range import intake_range

    window = intake_range(book["period"], p)
    statement = p.kind == "bank_statement"
    mapping = None
    if statement and not p.bank_account_id:
        raise AccountingError("登记流水前请先选择本期银行账户", 422)
    if p.bank_account_id:
        account = conn.execute(
            "SELECT * FROM bank_accounts WHERE id=? AND book_id=? AND company_id=? AND active=?",
            (p.bank_account_id, p.book_id, book["company_id"], True),
        ).fetchone()
        if not account:
            raise AccountingError("银行账户不属于当前账套或已停用", 422)
        mapping = dict(account)
        if conn.execute(
            "SELECT 1 FROM writeoff_statement_meta m JOIN bank_statement_lines l ON l.id=m.line_id "
            "WHERE m.book_id=? AND ((l.bank_account_id=? AND (m.bank<>? OR m.our_account<>?)) "
            "OR (m.bank=? AND m.our_account=? AND l.bank_account_id<>?))",
            (p.book_id, p.bank_account_id, p.bank, p.account, p.bank, p.account, p.bank_account_id),
        ).fetchone():
            raise AccountingError("本方账号与已登记的银行账户不一致，请核对原件", 409)
    problems = []
    data = parse_bank_file(p.bank, p.kind, p.filename, p.content.encode(), issues=problems)
    headers = [h.strip() for h in next(csv.reader(io.StringIO(p.content.lstrip("\ufeff"))))]
    fmt = BANK_FORMATS[p.bank]["formats"][p.kind]
    meta = "writeoff_statement_meta"
    receipts = "writeoff_receipts"
    existing = {}
    candidates = defaultdict(list)
    eligible = set()
    if not statement:
        eligible = {
            line["id"]
            for line in conn.execute(
                "SELECT l.id FROM bank_statement_lines l WHERE l.book_id=? AND l.status='unmatched' "
                "AND l.matched_voucher_line_id IS NULL AND NOT EXISTS "
                "(SELECT 1 FROM writeoff_receipts r WHERE r.book_id=l.book_id AND r.matched_line_id=l.id)",
                (p.book_id,),
            ).fetchall()
        }
    for table in (meta, receipts):
        for r in conn.execute(
            "SELECT * FROM " + table + " WHERE book_id=? AND bank=? AND our_account=?",
            (p.book_id, p.bank, p.account),
        ).fetchall():
            if statement == (table == meta):
                existing[r["external_key"]] = r
            elif table == meta and r["line_id"] not in eligible:
                continue
            elif table == receipts and r["state"] != "unmatched":
                continue
            else:
                candidates[
                    (
                        r["trade_date"],
                        r["direction"],
                        r["amount_cents"],
                        r["counterparty_name"],
                        r["counterparty_account"],
                    )
                ].append(r)
    checked = list(problems)
    income = expense = 0
    seen = {}
    for row in data:
        key = row["external_key"]
        amount = row["amount_cents"]
        prev = existing.get(key) or seen.get(key)
        status, reason = "ready", "待人工核对"
        links = []
        if row["our_name"] != book["company_name"]:
            status, reason = "error", "本方户名与企业不一致"
        elif row["our_account"] != p.account:
            status, reason = "error", "本方账号不一致"
        elif row["trade_date"][:7] != book["period"]:
            status, reason = "error", "交易日期不在办理期间"
        elif window and not window[0] <= row["trade_date"] <= window[1]:
            status, reason = "error", "交易日期超出采集区间"
        elif prev is not None:
            if any(
                prev[k] != v
                for k, v in row.items()
                if k in prev.keys() and k not in ("_line", "external_ref")
            ):
                status, reason = "error", "同一业务编号内容有变化，请回原单更正"
            else:
                status, reason = (
                    "duplicate",
                    "已登记同一业务编号" if key in existing else f"与第 {prev['_line']} 行重复",
                )
        else:
            seen[key] = row
            if row["direction"] == "in":
                income += amount
            else:
                expense += amount
            for other in candidates[
                (
                    row["trade_date"],
                    row["direction"],
                    amount,
                    row["counterparty_name"],
                    row["counterparty_account"],
                )
            ]:
                slip, line = (other, row) if statement else (row, other)
                if line["receipt_ref"] and line["receipt_ref"] != slip["receipt_no"]:
                    continue
                if (
                    slip["contract_no"]
                    and line["contract_no"]
                    and slip["contract_no"] != line["contract_no"]
                ):
                    continue
                links.append(other["id" if statement else "line_id"])
            if len(links) == 1:
                status, reason = "suggested", "有一笔对应资料，待核销台确认"
            elif len(links) > 1 or not row["counterparty_name"]:
                status, reason = "review", "多笔候选或缺少对方户名，请人工核对"
        checked.append(
            dict(
                line=row["_line"],
                number=row.get("receipt_no") or row.get("serial_no"),
                status=status,
                reason=reason,
                amount=amount,
                party=row["counterparty_name"],
                date=row["trade_date"],
                direction=row["direction"],
                matches=sorted(links),
            )
        )
    # A unique candidate in one direction can still be shared by several rows.
    counts = Counter(match for r in checked for match in r.get("matches", []))
    for r in checked:
        if r["status"] == "suggested" and any(counts[match] > 1 for match in r["matches"]):
            r.update(status="review", reason="多行指向同一笔资料，请逐笔核对原件")
    checked.sort(key=lambda r: r["line"])
    sha = hashlib.sha256(p.content.encode()).hexdigest()
    fp = _fp(
        [
            RULE,
            book["firm_id"],
            book["company_id"],
            book["period"],
            p.book_id,
            p.bank,
            p.kind,
            p.account,
            mapping,
            sha,
            checked,
            *([window] if window else []),
        ]
    )
    # Presentation hints must not invalidate existing handoffs.
    for check in checked:
        check["column"] = next(
            (
                label
                for label in ("交易日期", "本方户名", "本方账号", "金额", "对方户名")
                if label in check.get("reason", "")
            ),
            None,
        )
    return dict(
        book_id=p.book_id,
        period=book["period"],
        fingerprint=fp,
        sha256=sha,
        rule=RULE,
        rows=checked,
        headers=headers,
        unknown=[h for h in headers if h not in fmt["headers"]],
        income=income,
        expense=expense,
    )


def validate_registration(conn, book, p, fp):
    result = _check(conn, book, p)
    if fp != result["fingerprint"] or any(r["status"] == "error" for r in result["rows"]):
        raise AccountingError("资料、账户或匹配依据已变化，请重新核对", 409)
    if all(r["status"] == "duplicate" for r in result["rows"]):
        raise AccountingError("全部资料已存在，请查看原登记记录", 409)
    return result


def _may_register(conn, actor, book):
    # Keep the registrar's original book grant. A narrow cashier duty allows handoff only.
    return book["permissions"]["review"] or (
        book["permissions"]["edit"]
        and conn.execute(
            "SELECT 1 FROM effective_book_access WHERE firm_id=? AND user_id=? AND book_id=? AND role IN ('editor','reviewer')",
            (actor.firm_id, actor.user_id, book["id"]),
        ).fetchone()
        is not None
    )


class Intake:
    def __init__(self, service):
        self.service = service
        self.db = service.db

    def preview(self, actor, p):
        with self.db.transaction(actor=actor) as conn:
            return _check(conn, _scope(conn, actor, self.service, p.book_id), p)

    def submit(self, actor, p, fp):
        company = self.service._read_book(actor, p.book_id)["company_id"]
        with self.db.transaction(
            write=True, actor=actor, company_id=company, write_scope="company"
        ) as conn:
            book = _scope(conn, actor, self.service, p.book_id)
            result = validate_registration(conn, book, p, fp)
            sha = result["sha256"]
            prior = conn.execute(
                "SELECT id,fingerprint FROM writeoff_intakes WHERE book_id=? AND kind=? AND sha256=?",
                (p.book_id, p.kind, sha),
            ).fetchone()
            if prior:
                if fp != prior["fingerprint"]:
                    raise AccountingError("已有交接记录，请到我的任务重新核对", 409)
                return dict(prior)
            task = uuid4().hex
            conn.execute(
                "INSERT INTO writeoff_intakes(id,firm_id,company_id,book_id,period,kind,bank,filename,content,bank_account_id,account,fingerprint,sha256,created_by,created_at,date_from,date_to) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    task,
                    actor.firm_id,
                    company,
                    p.book_id,
                    book["period"],
                    p.kind,
                    p.bank,
                    p.filename,
                    p.content,
                    p.bank_account_id,
                    p.account,
                    fp,
                    sha,
                    actor.user_id,
                    now(),
                    p.date_from,
                    p.date_to,
                ),
            )
            return dict(id=task, fingerprint=fp)

    def history(self, actor, book_id):
        from app.connectors.service import ConnectorService
        import json

        with self.db.transaction(actor=actor) as conn:
            book = self.service.access.book(conn, actor, book_id, "edit")
            args = (book_id, book["company_id"], book["firm_id"])
            batches = {}

            def collect(records):
                for record in records:
                    row = dict(record)
                    row["rows"] = []
                    batches[row["id"]] = row

            if ConnectorService(self.db)._can_manage(conn, actor, book["company_id"]):
                collect(
                    conn.execute(
                        "SELECT id,channel,filename,template_version,state,accepted_rows,rejected_rows,duplicate_rows,total_rows,"
                        "created_by,(SELECT name FROM users WHERE id=connector_imports.created_by) AS created_by_name,created_at,finished_at,date_from,date_to FROM connector_imports WHERE book_id=? AND company_id=? AND firm_id=? "
                        "AND (channel IN ('chuguan_contract','chuguan_receivable','chuguan_receipt','chuguan_payment','chuguan_settlement') OR channel='weaver_oa_paid') ORDER BY created_at DESC LIMIT 50",
                        args,
                    ).fetchall()
                )
                if batches:
                    keys = tuple(batches)
                    marks = ",".join("?" for _ in keys)
                    for raw in conn.execute(
                        "SELECT a.import_id,a.row_number,a.external_key,a.state,a.message,a.record_json,r.id AS record_id,d.id AS document_id "
                        "FROM connector_import_rows a LEFT JOIN connector_records r ON r.first_row_id=a.id "
                        "AND r.first_import_id=a.import_id AND r.company_id=a.company_id AND r.firm_id=a.firm_id "
                        "LEFT JOIN connector_record_links l ON l.record_id=r.id AND l.book_id=? "
                        "AND l.engine='receivable_register' AND l.entity_type='income_confirmation' "
                        "LEFT JOIN accounting_documents d ON d.id=l.entity_id AND d.book_id=l.book_id AND d.company_id=a.company_id AND d.firm_id=a.firm_id "
                        f"WHERE a.import_id IN ({marks}) AND a.company_id=? AND a.firm_id=? ORDER BY a.import_id,a.row_number LIMIT 2000",
                        (book_id, *keys, *args[1:]),
                    ).fetchall():
                        row = dict(raw)
                        value = row.pop("record_json")
                        data = json.loads(value) if isinstance(value, str) else value
                        row["date"] = next(
                            (
                                data[k]
                                for k in (
                                    "signed_date",
                                    "receivable_date",
                                    "receipt_date",
                                    "payment_date",
                                    "settlement_date",
                                )
                                if data.get(k)
                            ),
                            None,
                        )
                        batches[row.pop("import_id")]["rows"].append(row)
            collect(
                conn.execute(
                    "SELECT f.id,f.kind AS channel,f.filename,NULL AS template_version,"
                    "CASE WHEN f.rejected_rows>0 THEN 'partial' ELSE 'completed' END AS state,"
                    "f.imported_rows AS accepted_rows,f.rejected_rows,f.duplicate_rows,f.total_rows,f.created_by,(SELECT name FROM users WHERE id=f.created_by) AS created_by_name,f.created_at,f.created_at AS finished_at,i.date_from,i.date_to "
                    "FROM writeoff_bank_files f LEFT JOIN writeoff_intakes i ON i.book_id=f.book_id AND i.sha256=f.sha256 AND i.kind=f.kind "
                    "WHERE f.book_id=? AND f.company_id=? AND f.firm_id=? ORDER BY f.created_at DESC LIMIT 50",
                    args,
                ).fetchall()
            )
            for table in ("writeoff_receipts", "writeoff_statement_meta"):
                for raw in conn.execute(
                    f"SELECT source_file_id,source_row,trade_date FROM {table} WHERE book_id=? AND company_id=? AND firm_id=? "
                    "ORDER BY trade_date DESC,source_row LIMIT 2000",
                    args,
                ).fetchall():
                    if raw["source_file_id"] in batches:
                        batches[raw["source_file_id"]]["rows"].append(
                            dict(
                                row_number=raw["source_row"],
                                date=raw["trade_date"],
                                state="accepted",
                            )
                        )
            return dict(
                book_id=book_id,
                period=book["period"],
                items=sorted(batches.values(), key=lambda b: str(b["created_at"]), reverse=True),
            )

    def tasks(self, actor, book_id):
        with self.db.transaction(actor=actor) as conn:
            book = self.service.access.book(conn, actor, book_id, "edit")
            rows = conn.execute(
                "SELECT i.id,i.bank,i.kind,i.filename,i.created_by,i.created_at,f.id AS registered "
                "FROM writeoff_intakes i LEFT JOIN writeoff_bank_files f ON f.book_id=i.book_id AND f.kind=i.kind AND f.sha256=i.sha256 "
                "WHERE i.book_id=? ORDER BY i.created_at DESC",
                (book_id,),
            ).fetchall()
            accounts = conn.execute(
                "SELECT id,name FROM bank_accounts WHERE book_id=? AND active=? ORDER BY name",
                (book_id, True),
            ).fetchall()
            can_register = _may_register(conn, actor, book)
            return dict(
                book_id=book_id,
                company=book["company_name"],
                period=book["period"],
                accounts=[dict(a) for a in accounts],
                items=[
                    dict(
                        id=r["id"],
                        bank=r["bank"],
                        kind=r["kind"],
                        filename=r["filename"],
                        time=r["created_at"],
                        own=r["created_by"] == actor.user_id,
                        registered=bool(r["registered"]),
                        can_register=can_register
                        and not r["registered"]
                        and r["created_by"] != actor.user_id
                        and (r["kind"] == "bank_receipt" or book["permissions"]["review"]),
                    )
                    for r in rows
                ],
            )

    def load(self, actor, book_id, task):
        with self.db.transaction(actor=actor) as conn:
            _scope(conn, actor, self.service, book_id)
            r = conn.execute(
                "SELECT * FROM writeoff_intakes WHERE id=? AND book_id=?", (task, book_id)
            ).fetchone()
            if not r:
                raise AccountingError("交接资料不存在或无权查看", 404)
            return Upload(**{key: r[key] for key in Upload.model_fields}), r["created_by"]

    def register(self, actor, book_id, task, fp):
        p, author = self.load(actor, book_id, task)
        if actor.user_id == author:
            raise AccountingError("请由另一位经办人核对登记", 403)
        payload = WriteoffImportCreate(
            **p.model_dump(exclude={"account", "date_from", "date_to"}),
            idempotency_key="intake-" + task,
            reason="已人工核对交接资料 " + task,
        )
        return self.service.import_file(actor, payload, intake=(p, fp))
