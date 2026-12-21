"""AKR01: a source inquiry must work without granting anyone a second business role."""

import pytest

from app.accounting.directory import DirectoryService
from app.accounting.domain import AccountingError
from app.agent_runtime import cases
from app.agent_runtime.store import Runtime, Start
from app.agent_runtime.worker import KernelWorker
from test_b7_duty_roles import _duties, _user
from test_business import business
from test_kernel_scenarios import (
    docs,
    _generate_and_post,
    _approved_document,
    _receipt_csv,
    cents_to_money,
    TplusService,
    ExportBatchCreate,
    ReceiptSubmit,
)
from test_opt15_pilot_dual_period import TEAM_ROLES


def five(c):
    team = {
        key: _user(c, firm_role=firm, book_role=book, name=name)
        for key, firm, name, book in TEAM_ROLES
    }
    for key, role in zip(
        "ABCD",
        ("archive_manager", "accounting_operator", "tax_operator", "funds_operator"),
        strict=True,
    ):
        _duties(c).grant(
            c.manager, c.book["id"], team[key].user_id, role=role, reason="核查独立岗位查询边界"
        )
    return team


def runtime(c):
    return Runtime(
        c.db, enabled=lambda: {c.book["id"]}, goals=lambda: {cases.DELIVERY, *cases.NAMES}
    )


def test_capability_options_and_start_share_five_position_grants(business):
    c = business
    users = five(c)
    rt = runtime(c)
    b = c.book["id"]
    expected = {
        "A": {"tplus_receipt"},
        "B": {"settlement"},
        "C": set(),
        "D": {"settlement"},
        "E": rt.goals(),
        "none": set(),
    }
    users["none"] = _user(c, firm_role="operator", book_role="editor")
    for key, actor in users.items():
        shown = rt.capabilities(actor, c.book["company_id"])
        assert (set(shown[0]["goals"]) if shown else set()) == expected[key], key
        if shown:
            options = rt.options(actor, b, c.book["period"])["options"]
            assert ("bank" in options) == ("settlement" in expected[key])
            assert ("tplus_receipt" in options) == ("tplus_receipt" in expected[key])
        for goal in rt.goals() - expected[key]:
            with pytest.raises(AccountingError) as exc:
                rt.start(
                    actor,
                    Start(
                        book_id=b, period=c.book["period"], goal=goal, idempotency_key=key + goal
                    ),
                )
            assert exc.value.status == 403


def test_receipt_summary_for_review_and_redaction_after_duty_loss(docs):
    c = docs
    c.directory = DirectoryService(c.db)
    _generate_and_post(c, _approved_document(c, summary="核查合成回执"))
    service = TplusService(c.db)
    export = service.create_batch(
        c.manager,
        ExportBatchCreate(
            book_id=c.book["id"], dataset="vouchers", idempotency_key="akr-1", note="核查合成回执"
        ),
    )
    b = export["batch"]
    rows = [
        dict(
            key=i["item_key"],
            ref="T+TEST",
            debit=cents_to_money(i["debit_cents"]),
            credit=cents_to_money(i["credit_cents"]),
            status="失败",
            note="敏感说明",
        )
        for i in export["items"]
    ]
    csv = _receipt_csv(b["id"], b["current_version"], b["content_sha256"], rows)
    service.submit_receipt(c.manager, b["id"], ReceiptSubmit(receipt_ref="T+TEST", content=csv))
    archive = _user(c, firm_role="reviewer", book_role="viewer")
    duty = _duties(c).grant(
        c.manager, c.book["id"], archive.user_id, role="archive_manager", reason="核查档案回执"
    )
    supervisor = _user(c, firm_role="reviewer", book_role="reviewer")
    rt = runtime(c)
    cmd = Start(
        book_id=c.book["id"],
        period=c.book["period"],
        goal="tplus_receipt",
        idempotency_key="receipt",
    )
    ar = rt.start(archive, cmd)
    er = rt.start(supervisor, cmd)
    w = KernelWorker(rt)
    while w.run_once():
        pass
    av = rt.get(archive, ar["id"])
    ev = rt.get(supervisor, er["id"])
    assert av["finding"]["code"] == "rejected" and "第 1 行" in str(av)
    assert ev["finding"]["code"] == "receipt_summary" and "差异" in str(ev["finding"])
    for obj in (ev, rt.replay(supervisor, er["id"])):
        assert all(s not in str(obj) for s in ("receipt_item", "敏感说明", "第 1 行", "T+TEST"))
    with pytest.raises(AccountingError):
        rt.replay(supervisor, ar["id"])
    _duties(c).revoke(c.manager, c.book["id"], duty["id"], reason="测试职责撤销")
    assert rt.recent(archive) == []
    with pytest.raises(AccountingError):
        rt.get(archive, ar["id"])


def test_reviewer_sees_only_their_own_company(business):
    c = business
    reviewer = _user(c, firm_role="reviewer", book_role="viewer")
    _duties(c).grant(
        c.manager,
        c.book["id"],
        reviewer.user_id,
        role="review_supervisor",
        reason="核查专职复核授权",
    )
    rt = runtime(c)
    assert rt.capabilities(reviewer, c.other_book["company_id"]) == []
    active = rt.capabilities(reviewer, c.book["company_id"])[0]
    assert "delivery_blocker" in active["goals"]
    assert "tplus_receipt" in active["goals"]
    assert "tplus_report" in active["goals"]
    assert active["book_id"] == c.book["id"]
