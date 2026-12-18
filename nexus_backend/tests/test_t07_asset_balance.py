"""Trace a genuine 2,000 yuan unreviewed run against reviewed openings."""

from uuid import uuid4
import pytest
from app.accounting.domain import AccountingError
from app.accounting.models import BookMemberGrant
from app.accounting.database import Database
from app.accounting.invariants import signed_cents_to_money
from app.opening.models import (
    AccountCreate,
    OpeningPackageCreate,
    OpeningImport,
    OpeningLineInput,
    OpeningCommand,
)
from app.periodic.register import Register, Change
from app.periodic.models import DraftCommand, DraftPost
from app.periodic.service import PeriodicService
from app.posting.models import OpeningBind
from test_finance_continuation import next_period
from test_opt07_writeoff import make_book


def pending_depreciation(db):
    c = make_book(db, period="2026-01", carry=True)
    ledger = c.ledger_id
    svc = PeriodicService(db)
    reg = Register(svc)
    for code, name, direction in [("1601", "营运车辆", "debit"), ("1602", "累计折旧", "credit")]:
        c.accounts[code] = c.opening.create_account(
            c.manager,
            AccountCreate(
                ledger_id=ledger,
                code=code,
                name=name,
                category="asset",
                normal_balance=direction,
                effective_from="2026-01",
                reason="合成运营车核算科目",
            ),
        )
    card = dict(
        book_id=c.book["id"],
        kind="fixed",
        name="试点营运车",
        cost="120000.00",
        residual="0.00",
        life_months=60,
        start_period="2026-01",
        expense_account_id=c.accounts["6602"]["id"],
        expense_account_version=1,
        accum_account_id=c.accounts["1602"]["id"],
        accum_account_version=1,
        reason="试点运营车验收",
    )
    pending = reg.propose(
        c.maker,
        c.book["id"],
        Change(
            action="new",
            number="CAR1",
            department="一队",
            plate="川A01",
            evidence="审批P1",
            acceptance="验收R1",
            cost_account=c.accounts["1601"]["id"],
            card=card,
        ),
    )
    asset = reg.decide(c.reviewer, c.book["id"], pending["id"], True)["asset_id"]
    policy = c.opening.list_policies(c.manager, ledger)[-1]["id"]
    prior = 0
    for period in ["2026-11", "2026-12"]:
        b = next_period(c, period)
        package = c.opening.create_package(
            c.manager,
            OpeningPackageCreate(ledger_id=ledger, target_period=period, policy_id=policy),
        )
        lines = []
        for code, account in c.accounts.items():
            amount = {
                "1601": 12000000,
                "2202": -12000000,
                "1602": -prior,
                "6602": prior,
                "1122": 720000,
                "2241": -720000,
            }.get(code, 0)
            lines.append(
                OpeningLineInput(
                    account_id=account["id"],
                    account_version=1,
                    opening=signed_cents_to_money(amount),
                    year_opening="0.00",
                    ytd_debit=signed_cents_to_money(max(0, amount)),
                    ytd_credit=signed_cents_to_money(max(0, -amount)),
                )
            )
        version = c.opening.import_version(
            c.manager,
            package["package"]["id"],
            OpeningImport(
                idempotency_key=uuid4().hex, reason="合成购置与已记账累计折旧", lines=lines
            ),
        )["version"]["id"]
        c.opening.validate_version(c.manager, version)
        command = OpeningCommand(expected_version=1, reason="核对冻结期初")
        c.opening.submit_version(c.manager, version, command)
        c.opening.approve_version(c.reviewer, version, command)
        c.opening.freeze_version(c.reviewer, version, command)
        c.posting.bind_opening(
            c.manager, OpeningBind(book_id=b, package_version_id=version, reason="核对跨期期初")
        )
        generated = svc.generate_asset(c.manager, asset, b)
        draft = generated["draft"]
        amount = sum(x["debit_cents"] for x in generated["lines"])
        if prior:
            assert amount == 200000
            view = reg.view(c.manager, b)["totals"][0]
            assert (view["original"], view["depreciation"], view["gl_cost"], view["gl_accum"]) == (
                12000000,
                2400000,
                12000000,
                2200000,
            )
            assert view["net"] == -200000 and view["pending"] == [
                dict(id=draft["id"], status="draft", amount=200000)
            ]
            assert svc.generate_asset(c.manager, asset, b)["draft"]["id"] == draft["id"]
        else:
            assert amount == 2200000
        # Ledger administration does not grant access to a newly opened book.
        with pytest.raises(AccountingError) as denied:
            svc.approve(
                c.reviewer,
                draft["id"],
                DraftCommand(expected_version=draft["version"], reason="无本期账套授权"),
            )
        assert denied.value.status == 404
        c.directory.grant_book_member(
            c.manager, b, c.reviewer.user_id, BookMemberGrant(role="reviewer")
        )
        approved = svc.approve(
            c.reviewer,
            draft["id"],
            DraftCommand(expected_version=draft["version"], reason="独立核对折旧清单"),
        )
        svc.post(
            c.manager,
            draft["id"],
            DraftPost(
                expected_version=approved["draft"]["version"],
                command_key=uuid4().hex,
                voucher_date=period + "-28",
                reason="审核后记账",
            ),
        )
        reconciled = reg.view(c.manager, b)["totals"][0]
        assert reconciled["accum"] == reconciled["net"] == 0 and not reconciled["pending"]
        prior += amount


def test_pending_depreciation(tmp_path):
    pending_depreciation(Database(tmp_path / "t07.db"))
