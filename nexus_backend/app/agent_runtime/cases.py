"""Scoped settlement and T+ projections. No booking, upload or write capabilities."""

import os
import re
import time
from typing import Literal
from pydantic import Field

from ..accounting.access import AccessControl
from ..accounting.domain import AccountingError
from ..accounting.service import fingerprint
from ..assistant.analysis import _source_row
from ..tax.relations import SourceRelationService
from ..tplus.service import TplusService
from ..tplus_recon.service import TplusReconService
from ..tplus_recon.freshness import evaluate_run_freshness
from .contracts import Contract, Evidence, Effect, Observation, ToolSpec
from .registry import register
from .scope import authorize

DELIVERY = "delivery_blocker"
Goal = Literal["delivery_blocker", "settlement", "tplus_receipt", "tplus_report"]
NAMES = {
    "settlement": "settlement.diff",
    "tplus_receipt": "tplus.receipt",
    "tplus_report": "tplus.report",
}
LIMIT = 40


class Selection(Contract):
    source_id: str | None = Field(default=None, min_length=1, max_length=128)
    bank_id: str | None = Field(default=None, min_length=1, max_length=128)
    fee_id: str | None = Field(default=None, min_length=1, max_length=128)


def scenarios():
    requested = set(os.getenv("ACCOUNTING_KERNEL_SCENARIOS", "").split(","))
    return {DELIVERY} | (requested & NAMES.keys())


def receipt_restriction(conn, book):
    return TplusService._export_restriction_reason(conn, book)


def check_access(db, conn, actor, scope, goal):
    authorize(conn, actor, scope, goal)
    if goal == "tplus_receipt":
        book = AccessControl().book(conn, actor, scope.book_id)
        reason = receipt_restriction(conn, book)
        if reason:
            raise AccountingError(reason, 403)


def money(cents):
    return ("-" if cents < 0 else "") + f"{abs(cents) // 100}.{abs(cents) % 100:02d}"


def candidates(conn, s, role, *, query="", offset=0, exact=None):
    needle = query.strip()
    # Parameterised literal lookup. Dates and IDs are substring matches, amounts are exact cents.
    like = "%" + needle.replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%"
    suffix = ""
    args = []
    if role in {"business", "bank"}:
        if needle:
            suffix = " AND (id LIKE ? ESCAPE '!' OR external_id LIKE ? ESCAPE '!' OR date LIKE ? ESCAPE '!'"
            args = [like] * 3
            if re.fullmatch(r"[0-9]{1,14}(?:[.][0-9]{1,2})?", needle):
                whole, _, fraction = needle.partition(".")
                suffix += " OR amount_cents=?"
                args.append(int(whole) * 100 + int(fraction.ljust(2, "0")))
            suffix += ")"
        rows = conn.execute(
            "SELECT id,date,amount_cents,direction FROM sources WHERE book_id=? AND source_kind=? AND substr(date,1,7)=?"
            + suffix
            + " ORDER BY date DESC,id LIMIT ? OFFSET ?",
            (s.book_id, role, s.period, *args, LIMIT + 1, offset),
        ).fetchall()
        return {
            r[
                "id"
            ]: f"{r['date']} · {'收入' if r['direction'] == 'income' else '支出'} {money(r['amount_cents'])} 元 · {r['id'][-8:]}"
            for r in rows
        }
    scope = (s.firm_id, s.company_id, s.book_id, s.period)
    if role == "tplus_receipt":
        if exact:
            suffix, args = " AND id=?", [exact]
        elif needle:
            suffix, args = " AND id LIKE ? ESCAPE '!'", [like]
        rows = conn.execute(
            "SELECT id,dataset,current_version FROM tplus_export_batches WHERE firm_id=? AND company_id=? AND book_id=? AND period=?"
            + suffix
            + " ORDER BY id LIMIT ? OFFSET ?",
            (*scope, *args, LIMIT + 1, offset),
        ).fetchall()
        return {
            r[
                "id"
            ]: f"{'凭证' if r['dataset'] == 'vouchers' else '余额表'} · {r['id'][-8:]} · 第 {r['current_version']} 版"
            for r in rows
        }
    if exact:
        suffix, args = " AND r.id=?", [exact]
    elif needle:
        suffix, args = (
            " AND (r.id LIKE ? ESCAPE '!' OR r.scope_key LIKE ? ESCAPE '!')",
            [like, like],
        )
    rows = conn.execute(
        "SELECT r.id,r.scope_key,r.version_no FROM tplus_recon_runs r WHERE r.firm_id=? AND r.company_id=? AND r.book_id=? AND r.period=? AND r.source_type='tplus_report' AND NOT EXISTS(SELECT 1 FROM tplus_recon_runs newer WHERE newer.task_id=r.task_id AND newer.version_no>r.version_no)"
        + suffix
        + " ORDER BY r.scope_key DESC,r.id LIMIT ? OFFSET ?",
        (*scope, *args, LIMIT + 1, offset),
    ).fetchall()
    return {r["id"]: f"{r['scope_key']} · {r['id'][-8:]} · 第 {r['version_no']} 版" for r in rows}


def ref(s, kind, identity, fields, basis):
    return Evidence(
        scope=s,
        object_type=kind,
        object_id=identity,
        fields=tuple(sorted(fields)),
        version=fingerprint(basis),
    )


def amount_facts(settlement, bank, fee=None, linked=False, *, currency="CNY"):
    if (
        currency != "CNY"
        or type(settlement) is not int
        or type(bank) is not int
        or (fee is not None and (type(fee) is not int or fee < 0))
        or settlement * bank < 0
    ):
        return {"issue": "direction_or_currency"}
    difference = settlement - bank
    verified = fee is not None and linked and difference > 0 and settlement > 0
    return dict(
        settlement_cents=settlement,
        bank_cents=bank,
        fee_cents=fee,
        linked=verified,
        difference_cents=difference,
        residual_cents=difference - (fee if verified else 0),
        currency=currency,
    )


def settlement(db, conn, actor, s, choice, key):
    ids = [choice.source_id, key] + ([choice.fee_id] if choice.fee_id else [])
    if len(ids) != len(set(ids)) or not choice.source_id:
        raise AccountingError("请选择不同的结算、银行和手续费来源", 422)
    values = []
    refs = []
    for index, source_id in enumerate(ids):
        kind = ("settlement", "bank", "fee")[index]
        source = _source_row(conn, s.book_id, s.period, source_id, kind)
        direction = conn.execute(
            "SELECT direction FROM sources WHERE id=? AND book_id=?", (source_id, s.book_id)
        ).fetchone()[0]
        if source["kind"] != ("bank" if index == 1 else "business"):
            raise AccountingError("来源类型不符", 422)
        refs.append(
            ref(
                s,
                kind,
                source_id,
                ["date", "direction", "amount_cents"],
                [source["source_version"], source["date"], direction, source["amount_cents"]],
            )
        )
        if str(source["date"])[:7] != s.period:
            return {"issue": "period"}, refs
        if not str(source["evidence_ref"] or "").strip():
            return {"gap": "original"}, refs
        if direction not in {"income", "expense"} or (index == 2 and direction != "expense"):
            return {"issue": "direction_or_currency"}, refs
        values.append(source["amount_cents"] * (-1 if index < 2 and direction == "expense" else 1))
    linked = False
    if choice.fee_id:
        service = SourceRelationService(db)
        relation = service.find(
            conn,
            s.book_id,
            settlement_source_id=ids[0],
            bank_source_id=key,
            fee_source_id=choice.fee_id,
        )
        if (
            not relation
            and conn.execute(
                "SELECT 1 FROM fee_source_relations WHERE book_id=? AND fee_source_id=?",
                (s.book_id, choice.fee_id),
            ).fetchone()
        ):
            return {"issue": "other_fee"}, refs
        if relation:
            if relation["period"] != s.period or service.staleness(conn, relation):
                return {"changed": True}, refs
            linked = True
            refs.append(
                ref(
                    s,
                    "fee_relation",
                    relation["id"],
                    ["settlement_version", "bank_version", "fee_version"],
                    dict(relation),
                )
            )
    return amount_facts(*values, linked=linked), refs


def receipt(db, conn, actor, s, choice, key):
    row = conn.execute(
        "SELECT * FROM tplus_export_batches WHERE id=? AND firm_id=? AND company_id=? AND book_id=? AND period=?",
        (key, s.firm_id, s.company_id, s.book_id, s.period),
    ).fetchone()
    if not row:
        raise AccountingError("交接批次不可见", 404)
    v = row["current_version"]
    refs = [
        ref(
            s,
            "export",
            key,
            ["current_version", "status"],
            [v, row["status"], row["content_sha256"]],
        )
    ]
    book = AccessControl().book(conn, actor, s.book_id)
    service = TplusService(db)
    content_available, reason = service._batch_content_access(conn, book)
    if content_available and row["idempotency_key"].startswith("handoff:"):
        try:
            service._require_batch_write(conn, actor, book, row)
        except AccountingError:
            if not book["permissions"]["review"]:
                raise
            content_available = False
    if not content_available and not book["permissions"]["review"]:
        raise AccountingError(reason or "无权查看交接批次正文", 403)
    if row["dataset"] == "vouchers":
        if not TplusService.current_voucher_export_matches(conn, book, row):
            return {"changed": True}, refs
    args = (key, v, s.firm_id, s.company_id)
    r = conn.execute(
        "SELECT id,result_status,receipt_sha256,item_count,diff_count,matched_count FROM tplus_export_receipts WHERE batch_id=? AND batch_version=? AND firm_id=? AND company_id=? ORDER BY received_at DESC,id DESC LIMIT 1",
        args,
    ).fetchone()
    facts = dict(batch=key, version=v)
    if not r:
        return {**facts, "gap": "receipt"}, refs
    if not content_available:
        # The independent reviewer sees metadata, never item keys, amounts or line numbers.
        count, diff = r["item_count"], r["diff_count"]
        fields = ["item_count", "matched_count", "diff_count", "result_status"]
        refs.append(ref(s, "receipt", r["id"], fields, [r[f] for f in fields]))
        if (
            count <= 0
            or not 0 <= diff <= count
            or count - diff != r["matched_count"]
            or (r["result_status"] == "matched") != (diff == 0)
            or row["status"] != ("receipt_diff" if diff else "receipt_matched")
        ):
            return {**facts, "issue": "inconsistent"}, refs
        return {**facts, "count": count, "diff_count": diff, "receipt_id": r["id"]}, refs
    lines = conn.execute(
        "SELECT i.id,i.item_key,i.result,e.row_no,i.reported_debit_cents,i.reported_credit_cents,i.reported_closing_cents FROM tplus_export_receipt_items i LEFT JOIN tplus_export_items e ON e.batch_id=i.batch_id AND e.batch_version=i.batch_version AND e.item_key=i.item_key AND e.company_id=i.company_id AND e.firm_id=i.firm_id WHERE i.batch_id=? AND i.batch_version=? AND i.firm_id=? AND i.company_id=? AND i.receipt_id=? AND i.result<>'matched' ORDER BY e.row_no,i.id LIMIT 41",
        (*args, r["id"]),
    ).fetchall()
    counts = conn.execute(
        "SELECT COUNT(*),SUM(CASE WHEN result='matched' THEN 1 ELSE 0 END) FROM tplus_export_receipt_items WHERE receipt_id=? AND batch_id=? AND batch_version=? AND firm_id=? AND company_id=?",
        (r["id"], *args),
    ).fetchone()
    expected = conn.execute(
        "SELECT COUNT(*) FROM tplus_export_items WHERE batch_id=? AND batch_version=? AND firm_id=? AND company_id=?",
        args,
    ).fetchone()[0]
    refs.append(ref(s, "receipt", r["id"], ["item_count", "diff_count", "result_status"], dict(r)))
    if (
        not expected
        or counts[0] != r["item_count"]
        or counts[1] != r["matched_count"]
        or counts[0] < expected
        or len(lines) > LIMIT
    ):
        return {**facts, "gap": "coverage"}, refs
    if (
        len(lines) != r["diff_count"]
        or (r["result_status"] == "matched") != (not lines)
        or row["status"] != ("receipt_diff" if lines else "receipt_matched")
        or (not lines and expected != counts[0])
    ):
        return {**facts, "issue": "inconsistent"}, refs
    labels = {"amount_diff": "金额不符", "missing": "缺行", "extra": "多余行", "rejected": "被拒绝"}
    details = []
    for line in lines:
        refs.append(ref(s, "receipt_item", line["id"], ["row_no", "result"], dict(line)))
        position = f"导出第 {line['row_no']} 行" if line["row_no"] else "回执行 " + line["id"]
        details.append(f"{position} · {labels[line['result']]}")
    return {
        **facts,
        "lines": details,
        "count": counts[0],
        "receipt_id": r["id"],
        "rejected": any(line["result"] == "rejected" for line in lines),
    }, refs


def report(db, conn, actor, s, choice, key):
    run = conn.execute(
        "SELECT * FROM tplus_recon_runs WHERE id=? AND firm_id=? AND company_id=? AND book_id=? AND period=? AND source_type='tplus_report'",
        (key, s.firm_id, s.company_id, s.book_id, s.period),
    ).fetchone()
    if not run:
        raise AccountingError("对账报告不可见", 404)
    refs = [
        ref(
            s,
            "recon",
            key,
            ["scope_key", "version_no", "status", "diff_count"],
            [run["report_sha256"], run["version_no"], run["status"], run["ledger_sha256"]],
        )
    ]
    if conn.execute(
        "SELECT 1 FROM tplus_recon_runs WHERE task_id=? AND version_no>?",
        (run["task_id"], run["version_no"]),
    ).fetchone():
        return {"changed": True}, refs
    task = conn.execute(
        "SELECT * FROM tplus_recon_tasks WHERE id=? AND book_id=? AND firm_id=? AND company_id=?",
        (run["task_id"], s.book_id, s.firm_id, s.company_id),
    ).fetchone()
    book = AccessControl().book(conn, actor, s.book_id, "review")
    if not task or not evaluate_run_freshness(conn, run, task, book)["fresh"]:
        return {"changed": True}, refs
    facts = dict(batch=key, version=run["version_no"], scope_key=run["scope_key"])
    if run["diff_count"] > LIMIT or run["account_count"] <= 0:
        return {**facts, "gap": "coverage"}, refs
    rows = conn.execute(
        "SELECT * FROM tplus_recon_differences WHERE run_id=? AND firm_id=? AND company_id=? ORDER BY line_no LIMIT 41",
        (key, s.firm_id, s.company_id),
    ).fetchall()
    if (
        len(rows) != run["diff_count"]
        or (run["status"] == "balanced") != (not rows)
        or any(r["book_id"] != s.book_id for r in rows)
    ):
        return {**facts, "issue": "inconsistent"}, refs
    service = TplusReconService(db)
    details = []
    for row in rows:
        d = service._difference_view(row)
        refs.append(
            ref(s, "recon_line", d["id"], ["line_no", "account_code", "diff_cents"], dict(row))
        )
        details.append(
            f"第 {d['line_no']} 行 · 科目 {d['account_code']} · {d['field_label']} · 差额 {money(d['diff_cents'])} 元"
        )
    return dict(
        **facts,
        lines=details,
        count=run["account_count"],
    ), refs


def spec(goal, handler, fields, deps):
    return ToolSpec(
        NAMES[goal],
        "review" if goal == "tplus_report" else "read",
        Effect.READ,
        handler,
        Selection,
        Observation,
        scenario=goal,
        fields=tuple(fields.split())
        + ("issue", "gap", "changed", "candidates", "labels", "selected"),
        dependencies=tuple(deps.split()),
        max_rows=LIMIT,
    )


TOOLS = register(
    [
        spec(
            "settlement",
            settlement,
            "settlement_cents bank_cents fee_cents linked difference_cents residual_cents currency",
            "sources source_evidence fee_source_relations",
        ),
        spec(
            "tplus_receipt",
            receipt,
            "batch version lines receipt_id count rejected diff_count",
            "tplus_export_batches tplus_export_receipts tplus_export_receipt_items tplus_export_items",
        ),
        spec(
            "tplus_report",
            report,
            "batch version scope_key lines count",
            "tplus_recon_runs tplus_recon_differences",
        ),
    ],
    Effect.READ,
    set(NAMES.values()),
    input_type=Selection,
)


def observe(db, conn, actor, s, row, selected=None):
    begin = time.monotonic()
    goal = row["goal"]
    tool = TOOLS[NAMES[goal]]
    check_access(db, conn, actor, s, goal)
    selection = Selection.model_validate_json(row["selectors"])
    options = candidates(conn, s, "bank" if goal == "settlement" else goal)
    key = selected or (selection.bank_id if goal == "settlement" else selection.source_id)
    refs = []
    if not key and len(options) > LIMIT:
        facts = {"gap": "coverage"}
    elif not key and len(options) > 1:
        facts = {"candidates": list(options), "labels": list(options.values())}
    elif not key and not options:
        facts = {"gap": "bank" if goal == "settlement" else goal}
    else:
        facts, refs = tool.handler(db, conn, actor, s, selection, key or next(iter(options)))
    if selected:
        facts["selected"] = selected
    if not facts.keys() <= set(tool.fields):
        raise AccountingError("场景字段超出范围", 409)
    if not key:
        refs.append(ref(s, "candidate_list", s.book_id, ["candidates"], [goal, options]))
    status = (
        "stale"
        if facts.get("changed")
        else "conflict"
        if "issue" in facts
        else "unknown"
        if "gap" in facts or "candidates" in facts
        else "ok"
    )
    check_access(db, conn, actor, s, goal)
    if time.monotonic() - begin > tool.timeout_seconds:
        raise TimeoutError
    return Observation(
        tool=tool.name,
        version=tool.version,
        status=status,
        facts=facts,
        evidence_refs=tuple(refs),
        dependencies=tool.dependencies,
        coverage="complete" if status == "ok" else "limited",
        missing=("source_choice",)
        if "candidates" in facts
        else (("source",) if status != "ok" else ()),
        next_candidates=(),
    )


def validate_selection(conn, s, goal, selection):
    if goal == "settlement":
        if not selection.source_id:
            raise AccountingError("请选择一笔结算单", 422)
        for key, role in [
            (selection.source_id, "business"),
            (selection.bank_id, "bank"),
            (selection.fee_id, "business"),
        ]:
            if (
                key
                and not conn.execute(
                    "SELECT 1 FROM sources WHERE id=? AND book_id=? AND source_kind=?",
                    (key, s.book_id, role),
                ).fetchone()
            ):
                raise AccountingError("来源不可见或类型不匹配", 404)
    elif selection.bank_id or selection.fee_id or (goal == DELIVERY and selection.source_id):
        raise AccountingError("调查参数超出目标范围", 422)
    elif selection.source_id and selection.source_id not in candidates(
        conn, s, goal, exact=selection.source_id
    ):
        raise AccountingError("批次或报告不可见", 404)
