"""Manager-only monthly status, exact handoffs and incomplete metering."""

from types import SimpleNamespace

import pytest

from app.accounting.admin_operations import operations
from app.accounting.admin_service import AdminService
from app.accounting.domain import AccountingError
from app.handoff.service import HandoffService
from test_opt07_writeoff import case  # noqa: F401
from test_business import business  # noqa: F401
from test_intelligence_workflow import ai_case  # noqa: F401
from test_model_cost_workflow import before_send, claimed_context, cost_case, policy  # noqa: F401
from test_next04_handoff_adapters import failed_batch, unknown_notification


def test_scope_and_unknown_sources(business):
    c = business
    service = AdminService(c.db)
    cid = c.company["id"]
    unknown_notification(c)
    failed_batch(c)
    for who in ("company_admin", "finance", "accountant", "employee"):
        with pytest.raises(AccountingError) as denied:
            operations(service, c.actors[who], "2026-10", cid)
        assert denied.value.status == 403
    for period, company, status in [
        ("2026-13", cid, 422),
        ("2026-1", cid, 422),
        ("2026-10", "missing", 404),
        ("2026-10", "", 404),
    ]:
        with pytest.raises(AccountingError) as denied:
            operations(service, c.manager, period, company)
        assert denied.value.status == status
    data = operations(service, c.manager, "2026-10", cid)
    assert data["period"] == "2026-10"
    assert [x["company_id"] for x in data["usage"]] == [cid]
    assert all(x["book_id"] == c.book["id"] for x in data["tasks"])
    assert {"bank", "accrual", "voucher", "tplus"} <= {x["kind"] for x in data["tasks"]}
    assert "timeout" not in str(data) and "payload" not in str(data)
    items = [x for x in data["tasks"] if x.get("source")]
    assert len(items) == 2
    for item in items:
        src = item["source"]
        HandoffService(c.db).source(
            c.manager, src["kind"], src["id"], src["version"], src["fingerprint"]
        )
    row = next(x for x in items if x["status"] == "unknown")
    assert row["attention"] and "不重发" in row["reason"]
    assert row["last_at"].startswith("2026-11-03")  # October task handled in November
    assert not operations(service, c.manager, "2026-11")["tasks"]
    assert "notif-n04" not in str(operations(service, c.manager, "2026-10", c.other["id"]))
    with c.db.transaction(actor=c.manager) as conn:
        assert (
            conn.execute(
                "SELECT state FROM delivery_notifications WHERE id='notif-n04'"
            ).fetchone()[0]
            == "unknown"
        )

    service.change_status(
        c.manager,
        cid,
        SimpleNamespace(status="suspended", expected_version=1, reason="合成停用测试"),
    )
    assert cid not in str(operations(service, c.manager, "2026-10"))
    with pytest.raises(AccountingError) as suspended:
        operations(service, c.manager, "2026-10", cid)
    assert suspended.value.status == 404


def test_missing_usage_is_never_reported_as_free(cost_case):
    c = cost_case
    policy(c)
    ctx, event = claimed_context(c)
    before_send(c, ctx)
    ctx.finish(result=SimpleNamespace(usage=None), attempted=True)
    service = AdminService(c.db)
    cid = c.company["id"]
    view = operations(service, c.manager, "2026-10", cid)
    assert event["id"] not in str(view)
    row = view["usage"][0]
    assert row["runs"] == row["unknown_cost"] == row["unknown_tokens"] == 1
    assert row["confirmed"] is None and row["estimated"] is None and row["tokens"] is None
    assert row["exposure"] == "0.100000"
    next_month = operations(service, c.manager, "2026-11", cid)["usage"][0]
    assert next_month["runs"] == 0 and next_month["exposure"] == "0.100000"
    assert next_month["carried"] == "0.100000"


def test_bank_and_current_workbook(case):
    from app.documents.month_end import MonthEnd
    from app.documents.service import DocumentService
    from month4_samples import sample
    from test_opt07_writeoff import _import_receipt

    c = case
    service = AdminService(c.db)
    b = c.book["id"]
    month = MonthEnd(DocumentService(c.db))
    month.submit(c.maker, b, sample(code="6602"))
    for idx in [1, 2]:
        _import_receipt(
            c,
            "chengdu_bank",
            [
                f"CD-037,2026-10-17,收款,合成客户甲,622200001111,合成回单公司,622200009999,50.00,规费,重复回单{idx},HT-2026-01"
            ],
            key=f"t37-import-{idx}",
            filename=f"test-{idx}.csv",
        )
    rows = operations(service, c.manager, "2026-10")["tasks"]
    assert any(r["kind"] == "bank" and r["attention"] for r in rows)
    assert "622200001111" not in str(rows)
    assert [r["status"] for r in rows if r["kind"] == "accrual"] == ["ready"]
    signed = month.sign(c.reviewer, b, "workbook", 1)
    month.generate(c.maker, b, 2, signed["digest"])
    rows = operations(service, c.manager, "2026-10")["tasks"]
    assert [r["status"] for r in rows if r["kind"] == "accrual"] == ["signed"]
    assert any(r["kind"] == "periodic" and r["status"] == "generated" for r in rows)


def test_tplus_incomplete_receipt_cannot_be_resent(business):
    from app.tplus.models import ExportBatchCreate, ReceiptSubmit
    from app.tplus.service import TplusService
    from test_b04_pilot import setup_b03
    from test_d1d3_tplus import _receipt_csv, cents_to_money
    from test_tax02_closing import _line, _post

    c = business
    opening, posting = setup_b03(c)
    for i in (1, 2):
        _post(
            c,
            posting,
            [_line(opening["expense"], debit=f"{i}.00"), _line(opening["bank"], credit=f"{i}.00")],
            f"t37-line-{i}",
        )
    svc = TplusService(c.db)
    data = svc.create_batch(
        c.manager,
        ExportBatchCreate(book_id=c.book["id"], dataset="vouchers", idempotency_key="t37-file"),
    )
    batch = data["batch"]
    i = data["items"][0]
    line = dict(
        key=i["item_key"],
        ref="记-1",
        debit=cents_to_money(i["debit_cents"]),
        credit=cents_to_money(i["credit_cents"]),
    )
    svc.submit_receipt(
        c.manager,
        batch["id"],
        ReceiptSubmit(
            receipt_ref="部分回执",
            content=_receipt_csv(batch["id"], 1, batch["content_sha256"], [line]),
        ),
    )
    rows = operations(AdminService(c.db), c.manager, "2026-10", c.company["id"])["tasks"]
    assert any(r["kind"] == "posted_voucher" and r["total"] == 2 for r in rows)
    row = next(r for r in rows if r["kind"] == "tplus")
    assert row["status"] == "unknown" and row["attention"] and "不重发" in row["reason"]
