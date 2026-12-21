import pytest
from app.agent_runtime import cases
from app.agent_runtime.store import Runtime, Start, Command
from app.agent_runtime.worker import KernelWorker
from app.accounting.domain import AccountingError
from app.tax.relations import SourceRelationService
from test_business import business
from test_assistant_settlement_difference import settlement_case, _source
from test_d1d3_tplus import (
    docs,
    _approved_document,
    _generate_and_post,
    _receipt_csv,
    TplusService,
    ExportBatchCreate,
    ReceiptSubmit,
    cents_to_money,
)
from test_d5_tplus_recon import _monthly_task, _report_from_balance, _run, TplusReconService


def runtime(c):
    return Runtime(
        c.db, enabled=lambda: {c.book["id"]}, goals=lambda: {cases.DELIVERY, *cases.NAMES}
    )


def run(rt, c, goal, key="case", **params):
    actor = c.manager
    task = rt.start(
        actor,
        Start(
            book_id=c.book["id"],
            period="2026-10",
            goal=goal,
            idempotency_key=key,
            selection=cases.Selection(**params),
        ),
    )
    w = KernelWorker(rt)
    for _ in range(8):
        if not w.run_once():
            break
    return rt.get(actor, task["id"])


def test_settlement_link_required_and_ambiguous_resume(settlement_case, monkeypatch):
    c = settlement_case
    rt = runtime(c)
    b = c.book["id"]
    with c.db.transaction() as conn:
        _source(conn, b, "fee123", "手续费", 35000)
        conn.execute("UPDATE sources SET direction='expense' WHERE id='fee123'")
        _source(conn, b, "second", "另笔银行", 9965000, "bank")
        _source(conn, c.other_book["id"], "hidden", "跨司", 35000)
    with pytest.raises(AccountingError):
        run(rt, c, "settlement", "bad", source_id="hidden")
    view = run(rt, c, "settlement", source_id="settle-001", fee_id="fee123")
    assert view["state"] == "waiting_input" and set(view["packages"]) == {"bank-001", "second"}
    cmd = Command(expected_version=view["version"], idempotency_key="bank", package_id="bank-001")
    rt.command(c.manager, view["id"], "input", cmd)
    w = KernelWorker(rt)
    while w.run_once():
        pass
    partial = rt.get(c.manager, view["id"])
    assert partial["state"] == "partial" and "残差 350.00" in str(partial["finding"])
    monkeypatch.setenv("ACCOUNTING_KERNEL_HANDOFF", "1")
    service = SourceRelationService(c.db)
    service.verify(
        c.manager,
        b,
        settlement_source_id="settle-001",
        bank_source_id="bank-001",
        fee_source_id="fee123",
        reason="核实原始结算凭证和银行手续费",
    )
    assert rt.get(c.manager, view["id"])["state"] == "stale"
    with pytest.raises(AccountingError):
        rt.handoff(c.manager, view["id"], partial["version"])
    final = run(
        rt, c, "settlement", "verified", source_id="settle-001", bank_id="bank-001", fee_id="fee123"
    )
    assert final["finding"]["code"] == "explained_fee" and len(final["finding"]["references"]) == 4
    for _ in range(2):
        assert rt.handoff(c.manager, final["id"], final["version"])["path"].startswith(
            "/workspace/settlement?"
        )
    assert len(rt.replay(c.manager, final["id"])["attempts"]) == 0
    rt.goals = lambda: {cases.DELIVERY}
    with pytest.raises(AccountingError):
        rt.get(c.manager, final["id"])


def test_actual_receipt_and_independent_report(docs):
    c = docs
    _generate_and_post(c, _approved_document(c, summary="核验合成收入"))
    service = TplusService(c.db)
    export = service.create_batch(
        c.manager,
        ExportBatchCreate(
            book_id=c.book["id"],
            dataset="vouchers",
            idempotency_key="kernel-batch",
            note="只读核验",
        ),
    )
    b = export["batch"]
    rt = runtime(c)
    assert run(rt, c, "tplus_receipt")["state"] == "partial"
    rows = [
        dict(
            key=i["item_key"],
            ref="T+123",
            debit=cents_to_money(i["debit_cents"]),
            credit=cents_to_money(i["credit_cents"]),
            status="失败",
            note="拒绝",
        )
        for i in export["items"]
    ]
    csv = _receipt_csv(b["id"], b["current_version"], b["content_sha256"], rows)
    service.submit_receipt(c.manager, b["id"], ReceiptSubmit(receipt_ref="T+123", content=csv))
    view = run(rt, c, "tplus_receipt", "diff")
    assert view["finding"]["code"] == "rejected" and "第 1 行" in str(view["finding"])
    assert run(rt, c, "tplus_report", "missing")["state"] == "partial"
    recon = TplusReconService(c.db)
    task = _monthly_task(recon, c)
    report = _run(recon, c.editor, task, "kernel-recon", _report_from_balance(c))
    result = run(rt, c, "tplus_report", "report", source_id=report["id"])
    assert result["finding"]["code"] == "report_only" and not result["finding"]["signed"]
