"""Explicit per-line overrides for cash flow. Entries and reviewed versions are immutable."""

from collections import defaultdict
from hashlib import sha256
import json
from typing import Literal
from uuid import uuid4

from pydantic import Field, StrictInt, StrictStr

from ..accounting.domain import AccountingError
from ..accounting.models import InputModel
from ..accounting.service import now
from ..opening.foundation import require_open


class Part(InputModel):
    line: StrictInt = Field(gt=0)
    category: Literal["operating", "investing", "financing"]
    cents: StrictInt = Field(gt=0, le=9_007_199_254_740_991)


class Verify(InputModel):
    voucher_id: StrictStr = Field(min_length=1, max_length=100)
    expected_revision: StrictInt = Field(ge=0)
    reason: StrictStr = Field(min_length=3, max_length=500)


class Allocation(Verify):
    parts: list[Part] = Field(min_length=1, max_length=600)


def current_decisions(conn, b):
    return {
        r["voucher_id"]: dict(r)
        for r in conn.execute(
            "SELECT a.* FROM cash_flow_allocations a JOIN "
            "(SELECT voucher_id,MAX(revision) AS rev FROM cash_flow_allocations WHERE book_id=? GROUP BY voucher_id) v "
            "ON v.voucher_id=a.voucher_id AND a.revision=v.rev WHERE a.book_id=?",
            (b, b),
        ).fetchall()
    }


def source_hash(cash, other):
    rows = [
        [
            l["voucher_id"],
            l["line_no"],
            l["account_id"],
            l["code_snapshot"],
            l["debit_cents"],
            l["credit_cents"],
            kind,
        ]
        for kind, lines in enumerate([cash, other])
        for l in lines
    ]
    return sha256(json.dumps(rows, ensure_ascii=False).encode()).hexdigest()


def validate(parts, other):
    totals = defaultdict(int)
    seen = set()
    expected = {line["line_no"]: line["debit_cents"] + line["credit_cents"] for line in other}
    for part in parts:
        item = Part.model_validate(part)
        key = (item.line, item.category)
        if key in seen:
            raise AccountingError("同一分录的同一现金流量项目请合并填写", 422)
        seen.add(key)
        totals[item.line] += item.cents
    if dict(totals) != expected:
        raise AccountingError("每一分录的分配合计必须与原金额逐分一致，不得漏行或多行", 409)


def classify(account):
    code = account.get("code", "")
    category = account.get("category")
    if code.startswith(("1122", "2202", "2203", "2204")) or category in {"income", "expense"}:
        return "operating"
    if category in {"asset", "cost"}:
        return "investing"
    if category in {"liability", "equity"}:
        return "financing"
    return "unclassified"


class CashFlow:
    def __init__(self, reports):
        self.reports = reports
        self.db = reports.db

    def _overview(self, conn, actor, b):
        book, ledger = self.reports._book(conn, actor, b)
        access = self.reports.accounting.access
        can_prepare = access.can_prepare(conn, actor, book)
        can_review = book["permissions"]["review"]
        if not can_prepare and not can_review:
            raise AccountingError("仅本账套核算或复核人员可以办理现金流量分配", 403)
        accounts = self.reports.posting._accounts(conn, ledger, book["period"])
        ids = {k for k, v in accounts.items() if v["code"].startswith(("1001", "1002"))}
        current = current_decisions(conn, b)
        rows = []
        groups = {}
        for key, lines in self.reports._cash_source(conn, book).items():
            cash = [r for r in lines if r["account_id"] in ids]
            other = [r for r in lines if r["account_id"] not in ids]
            if not cash or not other:
                continue
            old = current.get(key, {})
            previous = json.loads(old.get("parts_json", "[]"))
            groups[key] = (cash, other, old)
            net = sum(r["debit_cents"] - r["credit_cents"] for r in cash)
            clear = len(cash) == 1 and all(
                (r["credit_cents"] - r["debit_cents"]) * net > 0 for r in other
            )
            details = [
                dict(
                    line=r["line_no"],
                    code=r["code_snapshot"],
                    name=r["name_snapshot"],
                    amount_cents=r["credit_cents"] - r["debit_cents"],
                    category=classify(accounts.get(r["account_id"], {}))
                    if clear
                    else "unclassified",
                )
                for r in other
            ]
            automatic = (
                "unclassified"
                if any(l["category"] == "unclassified" for l in details)
                else "automatic"
            )
            stage = old.get("stage", automatic)
            if old and old["source_hash"] != source_hash(cash, other):
                stage = "unclassified"
            rows.append(
                dict(
                    voucher_id=key,
                    number=f"{cash[0]['voucher_type']}-{cash[0]['voucher_no']:04d}",
                    date=cash[0]["voucher_date"],
                    description=cash[0]["description"],
                    amount_cents=net,
                    revision=old.get("revision", 0),
                    stage=stage,
                    reason=old.get("reason"),
                    can_review=stage == "pending"
                    and can_review
                    and old["actor_id"] != actor.user_id,
                    parts=previous,
                    lines=details,
                )
            )
        try:
            require_open(conn, book)
            locked = False
        except AccountingError:
            locked = True
        return dict(rows=rows, book_id=b, can_prepare=can_prepare, locked=locked), groups, book

    def overview(self, actor, b):
        with self.db.transaction(actor=actor) as conn:
            return self._overview(conn, actor, b)[0]

    def save(self, actor, b, command):
        return self._write(actor, b, command, "pending")

    def verify(self, actor, b, command):
        return self._write(actor, b, command, "reviewed")

    def _write(self, actor, b, command, stage):
        if len(command.reason.strip()) < 3:
            raise AccountingError("请填写分配或复核依据", 422)
        with self.db.transaction(actor=actor) as conn:
            company = self.reports._book(conn, actor, b)[0]["company_id"]
        with self.db.transaction(
            write=True, actor=actor, company_id=company, write_scope="company"
        ) as conn:
            state, groups, book = self._overview(conn, actor, b)
            require_open(conn, book)
            if book["company_id"] != company or command.voucher_id not in groups:
                raise AccountingError("未找到本账套的现金流量分录", 404)
            cash, other, old = groups[command.voucher_id]
            if old.get("revision", 0) != command.expected_revision:
                raise AccountingError("分配版本已变化，请刷新后重新核对", 409)
            source = source_hash(cash, other)
            if stage == "pending":
                self.reports.accounting.access.preparation_book(conn, actor, b)
                parts = json.dumps([p.model_dump() for p in command.parts], sort_keys=True)
            else:
                self.reports.accounting.access.book(conn, actor, b, "review")
                if old.get("stage") != "pending" or old.get("source_hash") != source:
                    raise AccountingError("分配来源或状态已变化，请重新提交", 409)
                if old["actor_id"] == actor.user_id:
                    raise AccountingError("不能审核本人提交的分配", 403)
                parts = old["parts_json"]
            validate(json.loads(parts), other)
            conn.execute(
                "INSERT INTO cash_flow_allocations(id,firm_id,company_id,book_id,voucher_id,revision,stage,actor_id,source_hash,parts_json,reason,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    str(uuid4()),
                    actor.firm_id,
                    company,
                    b,
                    command.voucher_id,
                    command.expected_revision + 1,
                    stage,
                    actor.user_id,
                    source,
                    parts,
                    command.reason.strip(),
                    now(),
                ),
            )
            return self._overview(conn, actor, b)[0]
