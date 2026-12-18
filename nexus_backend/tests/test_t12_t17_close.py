"""T12–T17. Original business counterexamples must remain reproducible without live services."""

from uuid import uuid4

import pytest

from app.accounting.access import AccessControl
from app.accounting.domain import AccountingError
from app.accounting.duty_roles import DutyRoleService
from app.b04_close.models import ClosePreflight
from app.connectors.income import Income
from app.connectors.models import ImportCreate
from app.connectors.service import ConnectorService
from app.documents.month_end import MonthEnd, month_check
from app.documents.service import DocumentService
from app.opening.models import AccountCreate
from app.periodic.models import DraftCommand
from app.periodic.parts import HEADER
from app.periodic.register import Change, Register, StockFile, register_check
from app.periodic.service import PeriodicService
from c01_bank_fixture import reviewed_export_draft
from month4_samples import sample
from test_business import business  # noqa: F401
from test_c2c4_connectors_business import CONTRACT_HEADER, RECEIVABLE_HEADER
from test_finance_continuation import next_period
from test_opt07_writeoff import case  # noqa: F401
from test_p0_close_dependencies import close_case  # noqa: F401
from test_t07_register import stock_rows


def test_approved_unposted_blocks_close(close_case):
    c = close_case
    d = reviewed_export_draft(c)
    r = c.close.preflight(
        c.manager,
        ClosePreflight(
            book_id=c.book["id"],
            period="2026-10",
            report_id=c.report["report"]["id"],
            idempotency_key="audit-close-draft",
            reason="未过账场景合成复验",
        ),
    )
    assert r["close"]["status"] == "preflight_failed"
    assert d["id"] in str(r["checks"])


def test_signed_unposted_workbook(case):
    c = case
    b = c.book["id"]
    svc = MonthEnd(DocumentService(c.db))
    svc.submit(c.maker, b, sample(code="6602"))
    signed = svc.sign(c.reviewer, b, "workbook", 1)
    with c.db.transaction(actor=c.reviewer) as conn:
        assert month_check(conn, AccessControl().book(conn, c.reviewer, b))["status"] == "blocked"
    svc.generate(c.maker, b, 2, signed["digest"])
    with c.db.transaction(actor=c.reviewer) as conn:
        assert month_check(conn, AccessControl().book(conn, c.reviewer, b))["status"] == "blocked"


CONTRACT = CONTRACT_HEADER + "\nHT-1,张三,车辆合同,2026-10-01,2026-10-01,2026-12-31,2400.00,有效"


def load(c, actor, b, channel, content):
    svc = ConnectorService(c.db)
    cmd = ImportCreate(
        company_id=c.book["company_id"],
        book_id=b,
        channel=channel,
        filename="清单.csv",
        idempotency_key=uuid4().hex,
        content=content,
    )
    prev = svc.preview_import(actor, cmd)
    result = svc.create_import(actor, cmd, preview=prev["fingerprint"])
    assert result["accepted_rows"] == 1


def test_contract_three_periods(case):
    c = case
    b = c.book["id"]
    load(c, c.manager, b, "chuguan_contract", CONTRACT)
    income = Income(c.db)
    for month, bid in [
        ("10", b),
        ("11", next_period(c, "2026-11")),
        ("12", next_period(c, "2026-12")),
    ]:
        load(
            c,
            c.manager,
            bid,
            "chuguan_receivable",
            RECEIVABLE_HEADER
            + f"\nYS-{month},HT-1,张三,2026-{month}-15,2026-{month}-28,800.00,未收",
        )
        item = income.pending(c.manager, bid)[0]
        assert not item["problem"], item["problem"]
        income.prepare(c.manager, bid, item["id"], item["fingerprint"])
    load(
        c,
        c.manager,
        bid,
        "chuguan_receivable",
        RECEIVABLE_HEADER + "\nYS-extra,HT-1,张三,2026-12-16,2026-12-28,0.01,未收",
    )
    assert all("超过" in i["problem"] for i in income.pending(c.manager, bid))


def duty(c, role="accounting_operator"):
    DutyRoleService(c.db).grant(
        c.manager, c.book["id"], c.maker.user_id, role=role, reason="合成核算岗授权"
    )


def test_operator_can_import_contract(case):
    duty(case)
    load(case, case.maker, case.book["id"], "chuguan_contract", CONTRACT)


def account(c, code, name, direction="debit"):
    with c.db.transaction(actor=c.manager) as conn:
        ledger = conn.execute(
            "SELECT ledger_id FROM ledger_periods WHERE book_id=?", (c.book["id"],)
        ).fetchone()[0]
    return c.opening.create_account(
        c.manager,
        AccountCreate(
            ledger_id=ledger,
            code=code,
            name=name,
            category="asset",
            normal_balance=direction,
            effective_from="2026-01",
            reason="合成资产与配件科目",
        ),
    )["id"]


def test_five_role_depreciation(case):
    c = case
    duty(c)
    b = c.book["id"]
    svc = PeriodicService(c.db)
    r = Register(svc)
    card = dict(
        book_id=b,
        name="营运车辆",
        kind="fixed",
        cost="120000.00",
        residual="0.00",
        life_months=60,
        start_period="2026-10",
        reason="验收通过",
        expense_account_id=c.accounts["6602"]["id"],
        expense_account_version=1,
        accum_account_id=account(c, "1602", "累计折旧", "credit"),
        accum_account_version=1,
    )
    req = Change(
        action="new",
        number="CAR-01",
        plate="川A01",
        department="车队",
        evidence="购置审批 P1",
        acceptance="验收单 R1",
        card=card,
        cost_account=account(c, "1601", "固定资产"),
    )
    p = r.propose(c.maker, b, req)
    asset = r.decide(c.reviewer, b, p["id"], True)["asset_id"]
    assert not svc.workspace(c.reviewer, b)["can_generate"]
    with pytest.raises(AccountingError) as role:
        svc.generate_asset(c.reviewer, asset, b)
    assert role.value.status == 403
    assert svc.workspace(c.maker, b)["can_generate"]
    d = svc.generate_asset(c.maker, asset, b)["draft"]
    cmd = DraftCommand(expected_version=d["version"], reason="核对折旧清单")
    with pytest.raises(AccountingError):
        svc.approve(c.maker, d["id"], cmd)
    assert svc.approve(c.reviewer, d["id"], cmd)["draft"]["status"] == "approved"


def stock(c, aid, rows, rev=0, approve=True):
    r = Register(PeriodicService(c.db))
    b = c.book["id"]
    company = r.view(c.maker, b)["company"]
    req = StockFile(
        account_id=aid,
        basis="仓管核对单",
        csv="\n".join([",".join(HEADER)] + [",".join([company] + row) for row in rows]),
        revision=rev,
    )
    chk = r.preview(c.maker, b, req)
    item = r.submit(c.maker, b, req, chk["digest"])
    if approve and any(chk["turnover_differences"].values()):
        with pytest.raises(AccountingError, match="收入"):
            r.decide(c.reviewer, b, item["id"], True)
    else:
        r.decide(c.reviewer, b, item["id"], approve)


def test_inventory_requires_stock_account(case):
    with pytest.raises(AccountingError):
        stock(case, case.accounts["1122"]["id"], stock_rows(), approve=False)


def test_stock_cannot_hide_another_account_or_turnover(case):
    c = case
    stock(c, account(c, "1403", "原材料"), stock_rows(), approve=False)
    stock(
        c,
        account(c, "1405", "库存商品"),
        [
            ["2026-10-01", "1", "I1", "分库", "润滑油", "瓶", "入库", "4", "300.00", "", "", ""],
            [
                "2026-10-03",
                "1",
                "O1",
                "分库",
                "润滑油",
                "瓶",
                "领用",
                "4",
                "300.00",
                "车001",
                "工001",
                "",
            ],
            ["2026-10-31", "1", "E1", "分库", "润滑油", "瓶", "结存", "0", "0.00", "", "", ""],
        ],
        rev=2,
    )
    with c.db.transaction(actor=c.reviewer) as conn:
        trial = c.posting.trial_balance_in_transaction(conn, c.reviewer, c.book["id"])
        result = register_check(conn, AccessControl().book(conn, c.reviewer, c.book["id"]), trial)
        assert result["pending"]
        assert "1403" in str(result) and "166667" in str(result)
        assert "1405" in str(result) and "30000" in str(result)


def test_effective_contract_changes(case):
    c = case
    b = c.book["id"]
    load(c, c.manager, b, "chuguan_contract", CONTRACT)
    income = Income(c.db)
    november = next_period(c, "2026-11")
    december = next_period(c, "2026-12")

    def receivable(bid, date):
        load(
            c,
            c.manager,
            bid,
            "chuguan_receivable",
            RECEIVABLE_HEADER + f"\nYS-{date},HT-1,张三,{date},{date},10.00,未收",
        )

    receivable(b, "2026-10-18")
    prev = income.pending(c.manager, b)[0]
    income.prepare(c.manager, b, prev["id"], prev["fingerprint"])

    def change(bid, action, date, plate="", driver=""):
        status = "终止" if action == "终止" else "有效"
        data = (
            CONTRACT_HEADER
            + ",变更类型,变更生效日期,车牌号,驾驶员"
            + f"\nHT-1,张三,车辆合同,{date},2026-10-01,2027-01-31,3600.00,{status},{action},{date},{plate},{driver}"
        )
        load(c, c.manager, bid, "chuguan_contract", data)

    change(november, "续签", "2026-11-01")
    change(november, "换车", "2026-11-12", "川A00001")
    change(november, "换司机", "2026-11-18", "川A00001", "李司机")
    change(december, "终止", "2026-12-01")
    for day in ("2026-11-08", "2026-11-15", "2026-11-22"):
        receivable(november, day)
    receivable(december, "2026-12-01")
    rows = sorted(income.pending(c.manager, november), key=lambda x: x["date"])
    assert [r["contract_change"] for r in rows] == ["续签", "换车", "换司机"]
    assert rows[1]["vehicle"] == "川A00001" and rows[2]["driver"] == "李司机"
    assert not any(r["problem"] for r in rows)
    assert income.pending(c.manager, b)[0]["fingerprint"] == prev["fingerprint"]
    last = income.pending(c.manager, december)[0]
    assert "终止" in last["problem"]
    with pytest.raises(AccountingError):
        income.prepare(c.manager, december, last["id"], last["fingerprint"])


def test_oa_approval_in_intake(case):
    from test_c2c4_connectors_business import OA_APPROVAL_HEADER, OA_PAID_HEADER
    from app.writeoff.intake import Intake

    c = case
    duty(c, "funds_operator")
    b = c.book["id"]
    assert not Register(PeriodicService(c.db)).view(c.maker, b)["can_edit"]
    with pytest.raises(AccountingError) as gate:
        MonthEnd(DocumentService(c.db)).submit(c.maker, b, sample(code="6602"))
    assert gate.value.status == 403
    load(
        c,
        c.maker,
        b,
        "weaver_oa_approval",
        OA_APPROVAL_HEADER + "\nSP-001,张合成,财务部,100.00,2026-10-01,2026-10-02,已通过,付款审批",
    )
    page = Intake(c.writeoff).history(c.maker, b)
    assert page["sources"]["oa"]["accepted"] == 1
    assert page["items"][0]["rows"][0]["date"] == "2026-10-02"
    load(
        c,
        c.maker,
        b,
        "weaver_oa_paid",
        OA_PAID_HEADER
        + "\nFK-102,SP-001,合成供应商,SUP-1,,200.00,2026-10-15,none,,,YS-01,200.00,6602,1002,",
    )
    page = Intake(c.writeoff).history(c.maker, b)
    assert page["sources"]["oa"]["exceptions"] == 1
    paid = next(x for x in page["items"] if x["channel"] == "weaver_oa_paid")
    assert paid["exception_rows"] == 1
    assert "审批金额" in paid["rows"][0]["message"]


def test_role_split_for_workbook_and_stock(case):
    c = case
    b = c.book["id"]
    duty(c)
    svc = MonthEnd(DocumentService(c.db))
    r = Register(PeriodicService(c.db))
    assert r.view(c.maker, b)["can_edit"]
    assert not r.view(c.reviewer, b)["can_edit"]
    with pytest.raises(AccountingError) as stock_write:
        r.submit(
            c.reviewer,
            b,
            StockFile(
                account_id=account(c, "1403", "原材料"), basis="仓管核定单01", csv="应在解析前拒绝"
            ),
            "unused",
        )
    assert stock_write.value.status == 403
    with pytest.raises(AccountingError) as upload:
        svc.submit(c.reviewer, b, sample(code="6602"))
    assert upload.value.status == 403
    svc.submit(c.maker, b, sample(code="6602"))
    signed = svc.sign(c.reviewer, b, "workbook", 1)
    with pytest.raises(AccountingError) as generation:
        svc.generate(c.reviewer, b, 2, signed["digest"])
    assert generation.value.status == 403
    svc.generate(c.maker, b, 2, signed["digest"])


def test_stock_previous_period_quantity(case):
    from app.accounting.models import BookMemberGrant
    from app.opening.models import (
        OpeningPackageCreate,
        OpeningImport,
        OpeningLineInput,
        OpeningCommand,
    )
    from app.posting.models import OpeningBind, ManualVoucher, ManualLine
    from review_policy_fixtures import post_reviewed_manual

    c = case
    origin = c.book["id"]
    aid = account(c, "1403", "原材料")
    with c.db.transaction(actor=c.manager) as conn:
        ledger = conn.execute(
            "SELECT ledger_id FROM ledger_periods WHERE book_id=?", (origin,)
        ).fetchone()[0]
    ctl = Register(PeriodicService(c.db))
    company = ctl.view(c.maker, origin)["company"]
    post_reviewed_manual(
        c.posting,
        c.reviewer,
        ManualVoucher(
            command_key="register-original-1403",
            book_id=origin,
            voucher_date="2026-10-01",
            voucher_type="记",
            description="仓库入库",
            reason="合成期末盘点",
            lines=[
                ManualLine(
                    account_id=aid,
                    account_version=1,
                    debit="1000.00",
                    credit="0.00",
                    source_ref="入库 I1",
                ),
                ManualLine(
                    account_id=c.accounts["2202"]["id"],
                    account_version=1,
                    debit="0.00",
                    credit="1000.00",
                    source_ref="应付 I1",
                ),
            ],
        ),
    )
    stock(
        c,
        aid,
        stock_rows()[:1]
        + [["2026-10-31", "3", "E", "主库", "轮胎", "件", "结存", "10", "1000.00", "", "", ""]],
    )
    current = next_period(c, "2026-11")
    package = c.opening.create_package(
        c.manager,
        OpeningPackageCreate(
            ledger_id=ledger,
            target_period="2026-11",
            policy_id=c.opening.list_policies(c.manager, ledger)[-1]["id"],
        ),
    )
    lines = []
    for code, acc in {**c.accounts, "1403": {"id": aid}}.items():
        debit = "1000.00" if code == "1403" else "0.00"
        credit = "1000.00" if code == "2202" else "0.00"
        lines.append(
            OpeningLineInput(
                account_id=acc["id"],
                account_version=1,
                year_opening="0.00",
                opening="-1000.00" if code == "2202" else debit,
                ytd_debit=debit,
                ytd_credit=credit,
            )
        )
    version = c.opening.import_version(
        c.manager,
        package["package"]["id"],
        OpeningImport(idempotency_key=uuid4().hex, reason="合成仓库十一月衔接", lines=lines),
    )["version"]["id"]
    c.opening.validate_version(c.manager, version)
    command = OpeningCommand(expected_version=1, reason="复核衔接")
    c.opening.submit_version(c.manager, version, command)
    c.opening.approve_version(c.reviewer, version, command)
    c.opening.freeze_version(c.reviewer, version, command)
    c.posting.bind_opening(
        c.manager, OpeningBind(book_id=current, package_version_id=version, reason="已核对仓库期初")
    )
    c.directory.grant_book_member(
        c.manager, current, c.reviewer.user_id, BookMemberGrant(role="reviewer")
    )

    def sheet(qty=10, store="主库", part="轮胎", unit="件"):
        data = (
            ",".join(HEADER)
            + f"\n{company},2026-11-01,1,Y1,{store},{part},{unit},期初,{qty},1000.00,,,\n{company},2026-11-30,2,Y2,{store},{part},{unit},结存,{qty},1000.00,,,"
        )
        return StockFile(account_id=aid, basis="核定十一月收发存", csv=data)

    for changed in [sheet(9), sheet(store="分库"), sheet(part="配件"), sheet(unit="套")]:
        checked = ctl.preview(c.manager, current, changed)
        assert not any(checked["turnover_differences"].values())
        assert "上月" in str(checked["errors"])
        with pytest.raises(AccountingError):
            ctl.submit(c.manager, current, changed, checked["digest"])
    good = sheet()
    checked = ctl.preview(c.manager, current, good)
    assert not checked["errors"] and checked["continuity"]["status"] == "matched"
    item = ctl.submit(c.manager, current, good, checked["digest"])
    ctl.decide(c.reviewer, current, item["id"], True)
    december = next_period(c, "2027-01")
    with c.db.transaction(actor=c.manager) as conn:
        from app.periodic.stock_evidence import previous_stock

        missing = previous_stock(
            conn, AccessControl().book(conn, c.manager, december), ledger, c.manager
        )
        assert missing["status"] == "missing" and missing["prior_period"] == "2026-12"


def test_stock_never_synthesizes_previous_account_or_approval():
    from app.periodic.stock_evidence import continuity

    line = dict(store="主库", part="轮胎", unit="件", quantity=4, balance=1234)
    evidence = dict(lines=[dict(**line, kind="期初")])
    before = dict(lines=[dict(**line, kind="结存")])
    prior = dict(status="available", prior_period="2026-12", accounts={})
    assert continuity({**prior, "status": "initial"}, "1403", evidence)[0]["status"] == "initial"
    for step in ("submit", "reject", "approve"):
        prior["accounts"]["1403"] = dict(step=step, digest="prior-version", result=before)
        assert continuity(prior, "1405", evidence)[0]["status"] == "missing"
        stamp, issues = continuity(prior, "1403", evidence)
        if step != "approve":
            assert stamp["status"] == "missing" and issues
        else:
            assert (
                stamp["status"] == "matched" and not issues and stamp["digest"] == "prior-version"
            )
            evidence["lines"][0]["balance"] += 1
            stamp, issues = continuity(prior, "1403", evidence)
            assert stamp["status"] == "mismatch" and "1235" in issues[0]
