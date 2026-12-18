import pytest
from app.accounting.domain import AccountingError
from app.periodic.authority import ClosingAuthorityService
from app.periodic.models import ClosingGenerate
from app.periodic.service import PeriodicService
from app.reports.service import ReportService
from test_b04_pilot import setup_b03
from test_business import business  # noqa: F401
from test_fsc13_closing_authority import _confirm, _evidence
from test_tax01_pilot import TP_CONFIG
from test_tax02_closing import _account, _line, _post, _approve_and_post


def source(c):
    opening, posting = setup_b03(c)
    revenue = _account(c, "500101", "营运收入", "income", "credit")
    profit = _account(c, "3103", "本年利润", "equity", "credit")
    # The ordinary voucher has 结转 in its description.
    _post(
        c,
        posting,
        [_line(revenue, credit="100.00"), _line(opening["bank"], debit="100.00")],
        "t08-close-source",
    )
    return ClosingGenerate(
        book_id=c.book["id"],
        period=c.book["period"],
        profit_account_id=profit["id"],
        profit_account_version=1,
        idempotency_key="t08-closing",
        reason="本月损益结转",
    )


def test_no_implicit_authority(business):
    s = PeriodicService(business.db)
    req = source(business)
    with pytest.raises(AccountingError, match="核定"):
        s.generate_closing(business.manager, req)


def test_changed_policy_even_same_mode(business):
    c = business
    _confirm(c, "internal")
    s = PeriodicService(c.db)
    req = source(c)
    old = s.workspace(c.manager, c.book["id"])
    assert old["can_generate_closing"]
    _confirm(c, "internal", expected_version=1)
    with pytest.raises(AccountingError, match="变化"):
        s.generate_closing(
            c.manager, req.model_copy(update={"expected_basis": old["closing_basis"]})
        )
    with pytest.raises(AccountingError, match="刷新"):
        s.generate_closing(c.manager, req)
    fresh = s.workspace(c.manager, c.book["id"])
    req = req.model_copy(update={"expected_basis": fresh["closing_basis"]})
    draft = s.generate_closing(c.manager, req)
    assert s.workspace(c.manager, c.book["id"])["closing_stage"] == "待独立复核"
    _approve_and_post(c, draft)
    view = s.workspace(c.manager, c.book["id"])
    assert view["closing_stage"] == "已记账" and not view["can_generate_closing"]
    report = ReportService(c.db).create(c.manager, c.book["id"], c.book["period"])
    assert report["content"]["profit_statement"]["profit_cents"] == 10000
    assert report["content"]["checks"]["closing_posted"]


def receipt_checks(c):
    _confirm(c, "tplus_voucher", TP_CONFIG)
    a = ClosingAuthorityService(c.db)
    b = c.book["id"]
    view = a.summary(c.manager, b)
    assert view["can_bind"] and view["closing_stage"] == "待登记回执"
    req = _evidence(c).model_copy(
        update={"period": c.book["period"], "expected_basis": view["closing_basis"]}
    )
    with pytest.raises(AccountingError, match="期间"):
        a.bind(c.manager, req.model_copy(update={"period": "2027-01"}))
    a.bind(c.manager, req)
    view = a.summary(c.manager, b)
    assert view["closing_stage"] == "待核实过账"
    _confirm(c, "tplus_voucher", TP_CONFIG, expected_version=1)
    with pytest.raises(AccountingError, match="变化"):
        a.bind(c.manager, req)
    view = a.summary(c.manager, b)
    assert view["closing_stage"] == "待登记回执"
    with pytest.raises(AccountingError):
        a.bind(c.manager, req.model_copy(update={"expected_basis": view["closing_basis"]}))
    assert len(view["evidence"]) == 1


def test_receipt_is_not_posting(business):
    receipt_checks(business)


def test_pending_activation_blocks_even_internal_profile(business):
    from app.opening.foundation import Foundation
    from app.opening.service import OpeningService
    from test_t123_foundation import options

    c = business
    _confirm(c, "internal")
    req = source(c)
    Foundation(OpeningService(c.db)).save(c.manager, c.book["id"], options())
    s = PeriodicService(c.db)
    view = s.workspace(c.manager, c.book["id"])
    assert not view["can_generate_closing"]
    with pytest.raises(AccountingError, match="核准"):
        s.generate_closing(c.manager, req)


def test_tax_source_recheck(business):
    from test_tax_workpaper import profile, invoices, row
    from app.tax.workpaper import TaxWorkpaperService
    from app.b04_close.period_end import tax_evidence
    from review_policy_fixtures import independent_reviewer

    c = business
    t = TaxWorkpaperService(c.db)
    b = c.book["id"]
    t.set_profile(c.manager, b, profile())
    invoices(c, [row("output", 100000, 3000)])
    paper = t.generate(c.manager, b, c.book["period"])

    def read():
        with c.db.transaction(actor=c.manager) as conn:
            return tax_evidence(conn, t.access.book(conn, c.manager, b, "review"), c.db)

    assert read()["pending"] and read()["variance_cents"] == 3000
    t.review(independent_reviewer(c.db, c.manager, b), b, paper["id"], "已核对差异及客户资料", 1)
    assert not read()["pending"]
    invoices(c, [row("output", 200000, 6000)], tag="2")
    assert read()["pending"]


def test_last_unfinished_balance_cannot_pass(business):
    from app.b04_close.period_end import income_balances

    rows = [
        dict(code=str(i), name="收入", category="income", closing_cents=0, is_leaf=True)
        for i in range(100)
    ]
    rows[-1]["closing_cents"] = -1
    assert income_balances({"rows": rows}) == [
        {"code": "99", "name": "收入", "difference_cents": -1}
    ]


def test_december_scope_and_foreign_basis(business):
    from app.accounting.models import BookCreate
    from app.accounting.service import AccountingService

    c = business
    svc = AccountingService(c.db)
    dec = svc.create_book(
        c.manager, BookCreate(name="跨年核对", company_id=c.company["id"], period="2026-12")
    )
    a = ClosingAuthorityService(c.db)
    _confirm(c, "hybrid", {**TP_CONFIG, "authority_mode": "hybrid"})
    view = a.summary(c.manager, dec["id"])
    req = _evidence(c).model_copy(update={"book_id": dec["id"], "period": "2026-12"})
    with pytest.raises(AccountingError, match="变化"):
        a.bind(c.manager, req)
    receipt = a.bind(c.manager, req.model_copy(update={"expected_basis": view["closing_basis"]}))
    assert receipt["period"] == "2026-12"
    assert not a.evidence(c.manager, c.book["id"])


def test_unapproved_drafts_keep_sources(business):
    from app.accounting.models import ImportRequest, SourceRow
    from app.b04_close.period_end import review_queue

    c = business
    b = c.book["id"]
    c.ledger.import_sources(
        c.manager,
        b,
        ImportRequest(
            source_name="测试账单",
            rows=[
                SourceRow(
                    external_id="记-0038",
                    date="2026-10-05",
                    description="办公用品采购",
                    counterparty="办公供应商",
                    amount="0.30",
                    direction="expense",
                    evidence_ref="发票原件0038",
                )
            ],
        ),
    )
    c.ledger.suggestions(c.manager, b)
    with c.db.transaction(actor=c.manager) as conn:
        result = review_queue(conn, b)
    assert result["total"] == 1 and result["items"][0]["reference"] == "记-0038"


def test_same_profile_old_receipt_does_not_cover_new_setup(business):
    c = business
    from app.opening.foundation import Foundation
    from app.opening.service import OpeningService
    from test_t123_foundation import options

    a = ClosingAuthorityService(c.db)
    b = c.book["id"]
    _confirm(c, "tplus_voucher", TP_CONFIG)
    a.bind(c.manager, _evidence(c))
    Foundation(OpeningService(c.db)).save(
        c.manager, b, options(source="external", external_id="T08-other")
    )
    view = a.summary(c.manager, b)
    assert not view["can_bind"]
    assert view["closing_stage"] != "待核实过账"
    with pytest.raises(AccountingError, match="核准"):
        a.bind(c.manager, _evidence(c, source_id="CLOSE-NEW"))


def test_opposite_project_balances_are_not_zero(business):
    from app.b04_close.period_end import period_end
    from app.periodic.authority import closing_plan
    from app.ledgers.models import EntityCreate
    from app.ledgers.service import LedgersService

    c = business
    _confirm(c, "internal")
    _, posting = setup_b03(c)
    projects = LedgersService(c.db)
    b = c.book["id"]
    ids = [
        projects.create_entity(
            c.manager, b, EntityCreate(kind="project", code=code, name="营运" + code)
        )["id"]
        for code in ["P1", "P2"]
    ]
    expense = _account(c, "6602.10", "项目费用", "expense", "debit", ("project",))
    _post(
        c,
        posting,
        [
            _line(expense, debit="0.01", aux={"project": ids[0]}),
            _line(expense, credit="0.01", aux={"project": ids[1]}),
        ],
        "t08-opposite-aux",
    )
    with c.db.transaction(actor=c.manager) as conn:
        book = PeriodicService(c.db).accounting.access.book(conn, c.manager, b, "read")
        trial = posting.trial_balance_in_transaction(conn, c.manager, b)
        end = period_end(conn, book, trial, c.db, closing_plan(conn, book))
        assert end["pending"]
        assert sorted((x["code"], x["difference_cents"]) for x in end["balances"]) == [
            ("6602.10", -1),
            ("6602.10", 1),
        ]
        assert {x["aux"]["project"] for x in end["balances"]} == set(ids)
        assert {x["aux_label"] for x in end["balances"]} == {"P1 营运P1", "P2 营运P2"}


def test_local_active_setup_consistent_with_tax_panel(business):
    from test_t123_foundation import check_activation

    _, ctx = check_activation(business)
    c = business
    b = c.book["id"]
    summary = ClosingAuthorityService(c.db).summary(c.manager, b)
    assert summary["closing_mode"] == "internal"
    assert "确认客户" not in summary["next_action"]
    from app.posting.service import PostingService

    _post(
        c,
        PostingService(c.db),
        [_line(ctx["expense"], debit="1.00"), _line(ctx["bank"], credit="1.00")],
        "t08-local-post",
    )
    assert PeriodicService(c.db).workspace(c.manager, b)["can_generate_closing"]
    assert summary["closing_stage"] == "无待结转损益余额"
