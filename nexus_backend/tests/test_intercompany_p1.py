"""P1 双向业务编号核对、管理抵销独立核准及总部费用分配。"""

from types import SimpleNamespace

import pytest

from app.accounting.domain import AccountingError
from app.ledgers.models import EntityCreate, EntityUpdate
from app.ledgers.service import LedgersService
from app.opening.models import AccountCreate
from app.opening.service import OpeningService
from app.posting.models import ManualLine, ManualVoucher
from app.reports.consolidation import ConsolidationService
from review_policy_fixtures import post_reviewed_manual
from test_b04_pilot import setup_b03
from test_business import business  # noqa: F401
import test_posting_service

P = "2026-10"


def line(left, **changes):
    return dict(
        {
            "company_id": "A" if left else "B",
            "counterparty_company_id": "B" if left else "A",
            "period": P,
            "code": "1122" if left else "2202",
            "debit_cents": 101 if left else 0,
            "credit_cents": 0 if left else 101,
            "line_id": "left" if left else "right",
            "voucher_no": 1,
            "book_id": str(left),
            "reference": "IC-003",
            "policy": "policy-1",
            "reversed": False,
        },
        **changes,
    )


@pytest.mark.parametrize(
    "others,expected",
    [
        ([line(False)], "exact"),
        ([], "one_sided"),
        ([line(False, reference="IC-004")], "one_sided"),
        ([line(False, credit_cents=100)], "difference"),
        ([line(False, period="2026-09")], "wrong_period"),
        ([line(False), line(False, line_id="third")], "multiple"),
        ([line(False), line(False, line_id="third", credit_cents=0, debit_cents=101)], "refund"),
        ([line(False, reversed=True)], "refund"),
        ([line(False, policy=None)], "policy"),
        ([line(False, counterparty_company_id="C")], "one_sided"),
    ],
)
def test_match_never_uses_equal_totals_as_proof(others, expected):
    from app.reports.intercompany import reconcile

    matches = reconcile([line(True), *others], P, {"A": "enterprise", "B": "enterprise"})
    assert matches[0]["status"] == expected
    assert bool(matches[0]["match_id"]) is (expected == "exact")
    if expected != "exact":
        assert not any(r["match_id"] for r in matches)


def test_allocation_rounds_by_remainder_and_checks_both_sides(business):
    service = ConsolidationService(business.db)
    a, b = business.company["id"], business.other["id"]
    weights = [(b, 2), (a, 1)]
    result = service.allocation_preview(business.manager, P, a, 101, weights)
    assert {r["company_id"]: r["amount_cents"] for r in result["items"]} == {a: 34, b: 67}
    assert result["tail_cents"] == 1
    assert result == service.allocation_preview(business.manager, P, a, 101, weights[::-1])
    for malformed in (
        [(a, 1), (a, 1)],
        [(b, 0)],
        [(b, 1.5)],
        [(b, True)],
        [(b, 1), ("unknown", 1)],
    ):
        with pytest.raises(AccountingError):
            service.allocation_preview(business.manager, P, a, 101, malformed)
    with pytest.raises(AccountingError):
        service.allocation_preview(business.actors["accountant"], P, a, 101, weights)


def post_pair(case):
    company_ids = [case.company["id"], case.other["id"]]
    service = ConsolidationService(case.db)
    for i, book in enumerate((case.book, case.other_book)):
        opening, posting = setup_b03(SimpleNamespace(**{**vars(case), "book": book}))
        actor = case.manager
        other = company_ids[1 - i]
        party = LedgersService(case.db).create_entity(
            actor, book["id"], EntityCreate(kind="counterparty", code="IC-BOTH", name="合成关联方")
        )
        service.save_party(actor, company_ids[i], party["id"], "合成关联方", other)
        if not i:
            acc = OpeningService(case.db).create_account(
                actor,
                AccountCreate(
                    ledger_id=opening["ledger_id"],
                    code="1122",
                    name="应收账款",
                    category="asset",
                    normal_balance="debit",
                    effective_from="2026-01",
                    effective_to="2026-12",
                    reason="核对测试",
                ),
            )
        else:
            acc = opening["payable"]
        post_reviewed_manual(
            posting,
            actor,
            ManualVoucher(
                command_key="ic-post-both-" + str(i),
                book_id=book["id"],
                voucher_date="2026-10-12",
                description="合成往来",
                lines=[
                    ManualLine(
                        account_id=acc["id"],
                        account_version=1,
                        source_ref="往来:IC-003",
                        auxiliary_values={"counterparty": party["id"]},
                        **{("credit" if i else "debit"): "101.03"},
                    ),
                    ManualLine(
                        account_id=opening["bank"]["id"],
                        account_version=1,
                        **{("debit" if i else "credit"): "101.03"},
                    ),
                ],
            ),
        )
    return service, company_ids, party["id"]


def exercise_pair(case):
    service, ids, key = post_pair(case)
    manager = case.manager
    reviewer = test_posting_service.admin(case)

    def check():
        return service.worksheet(manager, P, ids)

    assert not service.worksheet(manager, P, ids[:1])["reconciliation"]
    row = check()["reconciliation"][0]
    assert row["reference"] == "IC-003" and row["status"] == "exact"

    def create():
        return service.propose_match(manager, P, *ids, row["match_id"])

    from app.observability.group_snapshot import GroupSnapshot
    board = GroupSnapshot(case.db)
    early = board.read(manager, P, through="2026-10-11", detail=True)
    after = board.read(manager, P, through="2026-10-12", detail=True)
    def cash(page):
        return {r["company_id"]: r["posted"]["cash_cents"] for r in page["units"] if r["company_id"] in ids}
    assert cash(after)[ids[0]] == cash(early)[ids[0]] - 10103
    assert cash(after)[ids[1]] == cash(early)[ids[1]] + 10103
    assert after["pending"] == 0 and after["checked"] == 1
    assert after["official"] is None and after["official_companies"] == 0
    assert "units" not in board.read(manager, P)
    first = create()
    assert first["status"] == "pending" and first["amount_cents"] == 10103
    with pytest.raises(AccountingError) as duplicate:
        create()
    assert duplicate.value.status == 409
    with pytest.raises(AccountingError) as self_review:
        service.review_elimination(manager, first["id"], True)
    assert self_review.value.status == 403
    service.save_party(manager, ids[1], key, "合成关联方", ids[0], status="inactive")
    assert board.read(manager, P)["pending"] > 0
    with pytest.raises(AccountingError) as stale:
        service.review_elimination(reviewer, first["id"], True)
    assert stale.value.status == 409
    service.review_elimination(reviewer, first["id"], False)
    service.save_party(manager, ids[1], key, "合成关联方", ids[0])
    row = check()["reconciliation"][0]
    second = create()
    service.review_elimination(reviewer, second["id"], True)
    assert check()["elimination_totals"]["approved_cents"] == 10103
    service.save_party(manager, ids[1], key, "合成关联方", ids[0], status="inactive")
    assert check()["elimination_totals"]["approved_cents"] == 0
    with case.db.transaction(actor=manager) as conn:
        assert (
            conn.execute(
                "SELECT count(*) AS n FROM vouchers WHERE firm_id=?", (manager.firm_id,)
            ).fetchone()["n"]
            == 2
        )


def test_posted_pair_is_rechecked_before_approval_and_aggregation(business):
    exercise_pair(business)


def test_map_active_counterparty_by_exact_code_only(business):
    service = ConsolidationService(business.db)
    a, b = business.company["id"], business.other["id"]
    party = LedgersService(business.db).create_entity(
        business.manager,
        business.book["id"],
        EntityCreate(kind="counterparty", code="IC-A1", name="合成往来单位"),
    )
    with pytest.raises(AccountingError):
        service.map_counterparty(business.manager, a, b, "合成往来单位")
    with pytest.raises(AccountingError):
        service.map_counterparty(business.manager, b, a, "IC-A1")
    mapped = service.map_counterparty(business.manager, a, b, "IC-A1")
    assert mapped["party_key"] == party["id"] and mapped["counterparty_company_id"] == b
    with pytest.raises(AccountingError):
        service.map_counterparty(business.actors["accountant"], a, b, "IC-A1")
    with pytest.raises(AccountingError):
        service.create_elimination(
            business.manager, a, b, P, "internal_receivable", 100, "往来核对凭据：bad"
        )


def test_disabled_master_and_changed_versions_invalidate_pending_proposal(business):
    service, ids, key = post_pair(business)
    actor = business.manager
    sheet = service.worksheet(actor, P, ids)
    assert not service.worksheet(actor, P, ids[:1])["party_links"]
    assert {r["party_code"] for r in sheet["party_links"]} == {"IC-BOTH"}
    row = sheet["reconciliation"][0]
    proposal = service.propose_match(actor, P, *ids, row["match_id"])
    LedgersService(business.db).update_entity(
        actor,
        business.other_book["id"],
        key,
        EntityUpdate(
            expected_version=1, name="合成往来单位", active=False, reason="往来单位档案停用"
        ),
    )
    refreshed = service.worksheet(actor, P, ids)
    assert refreshed["stale_eliminations"][0]["id"] == proposal["id"]
    assert not any(item["match_id"] for item in refreshed["reconciliation"])
    assert len(refreshed["party_links"]) == 1


def test_missing_or_conflicting_business_refs_never_unlock_proposals():
    from app.reports.intercompany import reference

    assert reference("往来：IC-01") == "IC-01"
    assert not reference("12345", "流水号-ABC")
    assert not reference("往来:IC-103", "往来:IC-104")


def test_mixed_standards_do_not_create_a_proposal():
    from app.reports.intercompany import reconcile

    row = reconcile([line(True), line(False)], P, {"A": "small_enterprise", "B": "enterprise"})[0]
    assert row["status"] == "policy" and not row["match_id"]


def test_side_by_side_evidence_does_not_change_stored_match_id():
    from app.reports.intercompany import reconcile
    standards={"A":"enterprise","B":"enterprise"}
    original=reconcile([line(True),line(False)],P,standards)[0]
    rows=[line(True,evidence={"voucher_id":"voucher1","book_id":"True","fingerprint":"a"*64}),line(False)]
    updated=reconcile(rows,P,standards)[0]
    assert updated["entries"][0]["voucher_id"]=="voucher1"
    assert updated["match_id"]==original["match_id"]


def test_r28b_adjacent_evidence_is_separate_and_cannot_clear_two_months():
    from app.reports.intercompany import reconcile, months

    assert months("2027-01") == ["2026-12", "2027-01", "2027-02"]
    pair = {"A":"enterprise", "B":"enterprise"}
    adjacent = line(False, period="2026-09", credit_cents=100, line_id="old", voucher_no="记-0018",
                    evidence={"book_id":"prev","voucher_id":"v18","fingerprint":"hash","private":"hidden"})
    row = reconcile([line(True), adjacent], P, pair)[0]
    assert row["status"] == "wrong_period" and row["match_id"] is None
    assert row["right_cents"] is None and row["difference_cents"] is None
    assert row["adjacent_entries"] == [dict(company_id="B", period="2026-09", voucher_no="记-0018",
        amount_cents=100, book_id="prev",voucher_id="v18",fingerprint="hash")]
    collision = reconcile([line(True), line(False), adjacent], P, pair)[0]
    assert collision["status"] == "multiple" and collision["match_id"] is None
    assert collision["left_cents"] == collision["right_cents"] == 101
    assert len(collision["entries"]) == 2


def test_r28b_net_zero_is_not_a_reconciliation():
    from app.reports.intercompany import reconcile, qualify_pairs
    from app.reports.consolidation import pair_up, classify_lines

    rows = [line(True), line(False,reference="else")]
    checks = reconcile(rows, P, {"A":"enterprise", "B":"enterprise"})
    pairs = pair_up(classify_lines(rows)[0])
    qualify_pairs(pairs, checks)
    assert pairs[0]["status"] == "pending_detail" and pairs[0]["difference_cents"] == 0
    assert pairs[0]["matched_cents"] == 0


def test_r29a_rechecks_scope_before_returning_numbers(business, monkeypatch):
    from app.observability.group_snapshot import GroupSnapshot

    board = GroupSnapshot(business.db)
    original = board._values
    def withdraw(*args):
        result = original(*args)
        monkeypatch.setattr(board.access, "firm_role", lambda *a: None)
        return result
    monkeypatch.setattr(board, "_values", withdraw)
    with pytest.raises(AccountingError) as denied:
        board.read(business.manager, P, detail=True)
    assert denied.value.status == 403


def exercise_allocation(case, reviewer, tmp_path):
    from app.business.storage import AttachmentStore
    from app.fsc.imports import FscImportService
    from app.reports.consolidation import ConsolidationService

    svc = ConsolidationService(case.db)
    initiator = case.manager
    a, b = case.company["id"], case.other["id"]
    originals = FscImportService(case.db, storage=AttachmentStore(tmp_path))
    raw = "日期,单号,部门,关联方,金额\n2026-10-01,GL001,财务部,总部,1.01\n合计,,,,1.01"
    args = initiator, case.book["id"], "management", "费用.csv", "text/csv", raw.encode()
    eid = originals.original_sheet(*args, originals.original_sheet(*args)["fingerprint"])[
        "registration"
    ]["id"]
    before = svc.eliminations(initiator, P, [a, b])
    inputs = (initiator, P, a, eid, [(a, 1), (b, 2)])
    with pytest.raises(AccountingError):
        svc.send_allocation(*inputs, 101)
    originals.confirm(reviewer, eid, 1)
    with pytest.raises(AccountingError):
        svc.send_allocation(*inputs, 102)
    result = svc.send_allocation(*inputs, 101)
    assert result["state"] == "pending" and result["items"][1 if a < b else 0]["amount_cents"] == 67
    assert svc.send_allocation(*inputs, 101)["fingerprint"] == result["fingerprint"]
    with pytest.raises(AccountingError):
        svc.send_allocation(*inputs[:-1], [(b, 1)], 101)
    respond = (P, a, eid, b, result["fingerprint"], True, "双方一致")
    with pytest.raises(AccountingError):
        svc.answer_allocation(initiator, *respond)
    with pytest.raises(AccountingError):
        svc.answer_allocation(reviewer, P, a, eid, b, "0" * 64, True, "已核对")
    done = svc.answer_allocation(reviewer, *respond)
    assert done["state"] == "agreed" and done["unconfirmed_cents"] == 0
    assert svc.answer_allocation(reviewer, *respond)["state"] == "agreed"
    with pytest.raises(AccountingError):
        svc.answer_allocation(reviewer, *respond[:-2], False, "不同意")
    assert svc.allocation_sheets(initiator, P, a)[0]["state"] == "agreed"
    assert svc.eliminations(initiator, P, [a, b]) == before
    assert before["period"] == P and before["items"] == []
    more = raw.replace("GL001", "GL002")
    second = (*args[:-1], more.encode())
    other = originals.original_sheet(
        *second, originals.original_sheet(*second, append=True)["fingerprint"], append=True
    )["registration"]["id"]
    originals.confirm(reviewer, other, 1)
    sent = svc.send_allocation(initiator, P, a, other, [(b, 1)], 101)
    rejected = svc.answer_allocation(
        reviewer, P, a, other, b, sent["fingerprint"], False, "权重不符"
    )
    assert rejected["state"] == "disputed" and rejected["unconfirmed_cents"] == 101
    newer = svc.send_allocation(initiator, P, a, other, inputs[-1], 101, sent["fingerprint"])
    assert newer["history"][0]["items"][0]["note"] == "权重不符"
    with pytest.raises(AccountingError):
        svc.answer_allocation(reviewer, P, a, other, b, sent["fingerprint"], True, "原方案")
    with pytest.raises(AccountingError):
        svc.answer_allocation(initiator, *respond)
    assert svc.eliminations(initiator, P, [a, b]) == before


def test_r47_independent_allocation(business, tmp_path):
    exercise_allocation(business, test_posting_service.admin(business), tmp_path)
    with pytest.raises(AccountingError):
        ConsolidationService(business.db).allocation_sheets(
            business.actors["accountant"], P, business.company["id"]
        )
