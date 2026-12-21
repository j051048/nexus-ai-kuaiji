"""T74 five-role handoff regressions, shared with the restricted PG suites."""

from uuid import uuid4

import pytest
from app.accounting.domain import AccountingError, Actor
from app.accounting.duty_roles import DutyRoleService
from app.accounting.models import BookMemberGrant, FirmMemberGrant, ImportRequest
from app.accounting.review import ReviewService
from app.business.service import BusinessService
from app.cases.models import CaseAssign, CaseCreate, CaseCommand, CaseRespond, CaseReviewResponse
from app.cases.service import CaseService
from app.workspace.service import WorkspaceService
from app.writeoff.intake import Intake, Upload
from test_opt07_writeoff import CD_RECEIPT_HEADER, _import_statement, _user, case  # noqa: F401


def prepare(c):
    book = c.book["id"]
    tax = _user(c.directory, "tax-" + uuid4().hex)
    c.directory.grant_firm_member(c.manager, FirmMemberGrant(email=tax.email, role="operator"))
    c.directory.grant_book_member(c.manager, book, tax.user_id, BookMemberGrant(role="editor"))
    c.tax = Actor(tax.user_id, c.manager.firm_id)
    for who, role in [
        (c.tax, "tax_operator"),
        (c.maker, "accounting_operator"),
        (c.viewer, "funds_operator"),
    ]:
        DutyRoleService(c.db).grant(c.manager, book, who.user_id, role=role, reason="模拟五岗交接")
    business = BusinessService(c.db)
    c.cases = CaseService(c.db, business)
    c.desk = WorkspaceService(
        c.db, c.accounting, business, ReviewService(c.db, c.accounting), c.cases
    )
    return book


def handover(c):
    book = prepare(c)
    flow = Intake(c.writeoff)
    upload = Upload(
        book_id=book,
        bank="chengdu_bank",
        kind="bank_receipt",
        filename="T74-BANK-02.csv",
        content=CD_RECEIPT_HEADER
        + "\nT74-BANK-02,2026-10-05,收款,模拟驾驶员,622200001112,合成回单公司,622200009999,387.15,规费,十月规费,HT-06",
        account="622200009999",
        date_from="2026-10-05",
        date_to="2026-10-05",
    )
    fp = flow.preview(c.viewer, upload)["fingerprint"]
    return flow, book, flow.submit(c.viewer, upload, fp)["id"], fp


def check_inbox(c):
    flow, bid, tid, fp = handover(c)

    def queue(actor, desk=None):
        return c.desk.list(actor, book_id=bid, period="2026-10", perspective=desk)["tasks"]

    for desk in ["accountant", None]:
        assert [x["ref"] for x in queue(c.maker, desk) if x["kind"] == "bank_intake"] == [tid]
    for who in (c.tax, c.viewer):
        assert all(x["ref"] != tid for x in queue(who))
    flow.register(c.maker, bid, tid, fp)
    assert all(x["ref"] != tid for x in queue(c.maker, "accountant"))
    assert flow.tasks(c.maker, bid)["items"][0]["registered"]


def check_tax(c):
    flow, bid, tid, fp = handover(c)
    with pytest.raises(AccountingError) as denied:
        flow.register(c.tax, bid, tid, fp)
    assert denied.value.status == 403
    assert not flow.tasks(c.tax, bid)["items"][0]["can_register"]
    assert flow.tasks(c.maker, bid)["items"][0]["can_register"]
    for actor, receipt, statement in (
        (c.tax, False, False),
        (c.maker, True, False),
        (c.reviewer, False, True),
    ):
        caps = c.writeoff.overview(actor, bid)["permissions"]
        assert (caps["register_bank"], caps["import_statement"]) == (receipt, statement)

    def import_line(actor):
        return _import_statement(
            c,
            "chengdu_bank",
            [
                "T86-001,2026-10-05,合成回单公司,622200009999,模拟驾驶员,622200001112,贷,387.15,1387.15,规费,十月规费,HT-06,"
            ],
            key="t86-statement-role-0001",
            actor=actor,
        )

    for actor in (c.tax, c.maker):
        with pytest.raises(AccountingError) as denied:
            import_line(actor)
        assert denied.value.status == 403
        assert "复核权限" in str(denied.value)
    result = import_line(c.reviewer)
    assert result["file"]["kind"] == "bank_statement"
    assert import_line(c.reviewer)["file"]["id"] == result["file"]["id"]


def check_return(c):
    bid = prepare(c)
    c.accounting.import_sources(
        c.maker,
        bid,
        ImportRequest(
            source_name="模拟收支",
            rows=[
                dict(
                    external_id="T74-1-12-012",
                    date="2026-10-04",
                    description="代付待核",
                    counterparty="模拟驾驶员",
                    amount="168.24",
                    direction="expense",
                    evidence_ref="",
                )
            ],
        ),
    )
    c.accounting.suggestions(c.maker, bid)
    draft = c.accounting.get_book(c.maker, bid)["drafts"][0]
    t = c.cases.create(
        c.reviewer,
        CaseCreate(
            book_id=bid,
            draft_id=draft["id"],
            title="核实代付",
            reason="内部审核意见不可见",
            idempotency_key=uuid4().hex,
        ),
    )
    names = {x["user_id"] for x in c.cases.assignees(c.reviewer, t["id"])["assignees"]}
    assert c.maker.user_id in names and c.tax.user_id not in names
    c.cases.command(
        c.reviewer,
        t["id"],
        "assign",
        CaseAssign(
            expected_version=t["version"],
            reason="请补充代付依据",
            assignee_id=c.maker.user_id,
            idempotency_key=uuid4().hex,
        ),
    )
    info = c.cases.get(c.maker, t["id"])
    assert "内部审核意见不可见" not in str(info)
    assert info.get("draft_target") == {"book_id": bid, "draft_id": draft["id"]}
    assert info["permissions"]["upload"] and not info["permissions"]["manage"]
    assert c.cases.list(c.maker, mine=True)["total"] == 1
    assert info["period"] == "2026-10"
    assert c.cases.list(c.maker, mine=True, period="2026-10")["total"] == 1
    assert c.cases.list(c.maker, mine=True, period="2026-11")["total"] == 0
    with pytest.raises(AccountingError) as mismatch:
        c.cases.get(c.maker, t["id"], period="2026-11")
    assert mismatch.value.status == 404
    rows = c.desk.list(c.maker, book_id=bid, period="2026-10", perspective="accountant")["tasks"]
    assert [r["ref"] for r in rows if r["kind"] == "case"] == [t["id"]]
    assert "内部审核意见不可见" not in str(rows)

    def actionable(actor):
        for projection in (True, False):
            tasks = c.desk.list(
                actor, kind="case", book_id=bid, period="2026-10", use_projection=projection
            )["tasks"]
            assert [r["ref"] for r in tasks] == [t["id"]]

    def act(who, operation, cls, **extra):
        current = c.cases.get(who, t["id"])
        return c.cases.command(
            who,
            t["id"],
            operation,
            cls(
                expected_version=current["version"],
                reason="代付资料核对",
                idempotency_key=uuid4().hex,
                **extra,
            ),
        )

    for action in ("return", "accept"):
        actionable(c.maker)
        act(c.maker, "respond", CaseRespond)
        actionable(c.reviewer)
        assert not c.desk.list(c.maker, kind="case", book_id=bid)["tasks"]
        act(c.reviewer, "review-response", CaseReviewResponse, decision=action)
    actionable(c.reviewer)
    act(c.reviewer, "close", CaseCommand)
    for actor in (c.maker, c.reviewer):
        assert not c.desk.list(actor, kind="case", book_id=bid)["tasks"]
    assert c.accounting.get_book(c.maker, bid)["drafts"][0]["status"] == "draft"
    c.directory.grant_book_member(c.manager, bid, c.maker.user_id, BookMemberGrant(role="viewer"))
    with pytest.raises(AccountingError):
        c.cases.get(c.maker, t["id"])


@pytest.mark.parametrize("scenario", [check_inbox, check_tax, check_return])
def test_five_handoffs(case, scenario):
    scenario(case)
