import pytest
from app.accounting.domain import AccountingError
from app.periodic.service import PeriodicService
from test_opt07_writeoff import case  # noqa:F401


def stock_rows():
    return [
        ["2026-10-01", "1", "I1", "主库", "轮胎", "件", "入库", "10", "1000.00", "", "", ""],
        ["2026-10-01", "2", "O1", "主库", "轮胎", "件", "领用", "5", "500.00", "车1", "工1", ""],
        ["2026-10-01", "3", "I2", "主库", "轮胎", "件", "入库", "10", "2000.00", "", "", ""],
        ["2026-10-02", "4", "O2", "主库", "轮胎", "件", "领用", "5", "833.33", "车2", "工2", ""],
        ["2026-10-31", "5", "E1", "主库", "轮胎", "件", "结存", "10", "1666.67", "", "", ""],
    ]


def test_stock_issues_and_sequence():
    from app.periodic.parts import calculate

    r = calculate(stock_rows()[::-1], "2026-10")
    assert not r["errors"] and r["total"] == 166667
    assert [x["cost"] for x in r["lines"] if x["kind"] == "领用"] == [50000, 83333]
    assert r["lines"][2]["balance"] == 250000
    assert r["summary"][0]["outgoing"] == 133333 and r["summary"][0]["closing_qty"] == 10


@pytest.mark.parametrize(
    "i,j,value,error",
    [
        (0, 8, "", "待价"),
        (1, 7, "11", "负库存"),
        (2, 1, "2", "顺序"),
        (1, 9, "", "车辆"),
        (3, 8, "750", "O2"),
        (4, 7, "11", "结存"),
        (0, 6, "暂估", "暂估"),
        (0, 6, "盘盈", "盘盈"),
        (1, 6, "调出", "在途"),
    ],
)
def test_stock_exceptions(i, j, value, error):
    from app.periodic.parts import calculate

    rows = stock_rows()
    rows[i][j] = value
    assert error in str(calculate(rows, "2026-10")["errors"])


def test_asset_gap():
    from app.periodic.register import differences

    view = differences(12000000, 2400000, 12000000, 2200000, [dict(id="D1", amount=200000)])
    assert (
        view["net"] == -200000
        and view["cost"] == 0
        and view["accum"] == 200000
        and view["pending"][0]["id"] == "D1"
    )


def register_case(c):
    from app.periodic.register import Register, Change, StockFile
    from app.periodic.parts import HEADER

    svc = PeriodicService(c.db)
    r = Register(svc)
    b = c.book["id"]

    def acc(code):
        return c.accounts[code]["id"]

    from app.opening.models import AccountCreate

    with c.db.transaction(actor=c.manager) as conn:
        ledger = conn.execute(
            "SELECT ledger_id FROM ledger_periods WHERE book_id=?", (b,)
        ).fetchone()[0]
    for code, name, direction in [
        ("1601", "固定资产", "debit"),
        ("1602", "累计折旧", "credit"),
        ("1403", "原材料", "debit"),
    ]:
        c.accounts[code] = c.opening.create_account(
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
        )
    card = dict(
        book_id=b,
        name="试点车辆",
        kind="fixed",
        cost="120000.00",
        residual="0.00",
        life_months=60,
        start_period="2026-10",
        reason="验收通过",
        expense_account_id=acc("6602"),
        expense_account_version=1,
        accum_account_id=acc("1602"),
        accum_account_version=1,
    )
    cmd = Change(
        action="new",
        number="CAR-01",
        plate="川A01",
        department="车队",
        evidence="购置审批 P1",
        acceptance="验收单 R1",
        card=card,
        cost_account=acc("1601"),
    )
    with pytest.raises(AccountingError):
        r.propose(c.viewer, b, cmd)
    with pytest.raises(AccountingError):
        r.propose(
            c.maker,
            b,
            cmd.model_copy(
                update={"card": cmd.card.model_copy(update={"accum_account_id": acc("1002")})}
            ),
        )
    pending = r.propose(c.maker, b, cmd)
    from app.periodic.register import register_check

    def preflight():
        with c.db.transaction(actor=c.reviewer) as conn:
            trial = c.posting.trial_balance_in_transaction(conn, c.reviewer, b)
            return register_check(conn, svc.accounting.access.book(conn, c.reviewer, b), trial)

    assert "待确认" in str(preflight()["pending"])
    with pytest.raises(AccountingError):
        r.decide(c.maker, b, pending["id"], True)
    with pytest.raises(AccountingError):
        r.propose(c.maker, b, cmd.model_copy(update={"number": "CAR-02"}))
    a = r.decide(c.reviewer, b, pending["id"], True)["asset_id"]
    assert "原值" in str(preflight()["pending"])
    with pytest.raises(AccountingError):
        svc.create_asset(c.reviewer, cmd.card)
    assert r.view(c.reviewer, b)["cards"][0]["monthly"] == 200000
    with pytest.raises(AccountingError):
        r.decide(c.reviewer, b, pending["id"], True)
    check = r.propose(
        c.maker, b, Change(action="loss", revision=2, number="CAR-01", evidence="盘点差异 D01")
    )
    with pytest.raises(AccountingError):
        svc.generate_asset(c.reviewer, a, b)
    r.decide(c.reviewer, b, check["id"], False)
    second = cmd.model_copy(update={"number": "CAR02", "acceptance": "验收单 R2", "plate": "川A02"})
    second_id = r.decide(c.reviewer, b, r.propose(c.maker, b, second)["id"], True)["asset_id"]
    for revision, action in [(2, "move"), (4, "count"), (6, "dispose")]:
        request = Change(
            action=action,
            number="CAR02",
            evidence="变动单" + str(revision),
            department="二队",
            plate="川A03",
            revision=revision,
        )
        r.decide(c.reviewer, b, r.propose(c.maker, b, request)["id"], True)
    with pytest.raises(AccountingError):
        svc.generate_asset(c.reviewer, second_id, b)
    assert "CAR02" in str(preflight()["pending"]) and "处置凭证" in str(preflight()["pending"])
    from review_policy_fixtures import post_reviewed_manual
    from app.posting.models import ManualVoucher, ManualLine

    def post(lines):
        return post_reviewed_manual(
            c.posting,
            c.reviewer,
            ManualVoucher(
                command_key="case-register-" + lines[0][0],
                book_id=b,
                voucher_date="2026-10-18",
                voucher_type="记",
                description="合成试算账实核对",
                reason="测试登记明细",
                lines=[
                    ManualLine(
                        account_id=acc(code),
                        account_version=1,
                        debit=deb,
                        credit=cr,
                        source_ref=ref,
                    )
                    for code, deb, cr, ref in lines
                ],
            ),
        )["voucher"]["id"]

    post([("1601", "120000.00", "0.00", "购置"), ("1002", "0.00", "120000.00", "购置")])
    linked = post(
        [("1002", "120000.00", "0.00", "处置"), ("1601", "0.00", "120000.00", "资产处置:CAR02")]
    )
    assert not any("处置凭证" in issue for issue in preflight()["pending"])
    assert any(
        item.get("retirement_voucher_id") == linked for item in r.view(c.reviewer, b)["cards"]
    )
    draft = svc.generate_asset(c.reviewer, a, b)
    assert draft["lines"][0]["debit_cents"] == 200000
    assert r.view(c.reviewer, b)["totals"][0]["pending"][0]["id"] == draft["draft"]["id"]
    with pytest.raises(AccountingError):
        r.propose(
            c.maker, b, Change(action="dispose", revision=4, number="CAR-01", evidence="处置 A1")
        )
    company = r.view(c.maker, b)["company"]
    stock = StockFile(
        account_id=acc("1403"),
        basis="仓库核定单 A1",
        csv="\n".join([",".join(HEADER)] + [",".join([company] + x) for x in stock_rows()]),
    )
    v = r.preview(c.maker, b, stock)
    assert v["gap"] == 166667
    with pytest.raises(AccountingError):
        r.preview(c.viewer, b, stock)
    with pytest.raises(AccountingError):
        r.preview(
            c.maker, b, stock.model_copy(update={"csv": stock.csv.replace(company, "其他单位")})
        )
    zero = stock_rows()[:1] + [
        ["2026-10-03", "2", "O3", "主库", "轮胎", "件", "领用", "10", "1000.00", "车1", "工1", ""],
        ["2026-10-31", "3", "E", "主库", "轮胎", "件", "结存", "0", "0.00", "", "", ""],
    ]
    req = stock.model_copy(
        update={"csv": "\n".join([",".join(HEADER)] + [",".join([company] + x) for x in zero])}
    )
    post(
        [
            ("1403", "1000.00", "0.00", "入库I1"),
            ("1002", "0.00", "1000.00", "入库I1"),
        ]
    )
    post(
        [
            ("6602", "1000.00", "0.00", "领用O3"),
            ("1403", "0.00", "1000.00", "领用O3"),
        ]
    )
    pre = r.preview(c.maker, b, req)
    p = r.submit(c.maker, b, req, pre["digest"])
    with pytest.raises(AccountingError):
        r.submit(c.maker, b, req, pre["digest"])
    r.decide(c.reviewer, b, p["id"], True)
    assert r.view(c.reviewer, b)["stock"]["step"] == "approve"
    replacement = stock.model_copy(update={"revision": 2})
    revision = r.submit(c.maker, b, replacement, r.preview(c.maker, b, replacement)["digest"])
    with pytest.raises(AccountingError):
        r.decide(c.reviewer, b, revision["id"], True)
    assert len(r.view(c.reviewer, b)["versions"]) == 3
    assert "库存" in str(preflight()["pending"])
    r.decide(c.reviewer, b, revision["id"], False)
    with pytest.raises(AccountingError):
        r.preview(c.maker, b, req.model_copy(update={"revision": 4, "account_id": "not-in-ledger"}))


def test_transfer_return_and_price_replay():
    from app.periodic.parts import calculate

    rows = stock_rows()[:2] + [
        ["2026-10-02", "1", "R1", "主库", "轮胎", "件", "退料", "2", "200", "车1", "工1", "O1"],
        ["2026-10-02", "2", "T1", "主库", "轮胎", "件", "调出", "2", "200", "", "", ""],
        ["2026-10-03", "3", "T2", "分库", "轮胎", "件", "调入", "2", "200", "", "", "T1"],
        ["2026-10-31", "4", "E", "分库", "轮胎", "件", "结存", "2", "200", "", "", ""],
        ["2026-10-31", "5", "E2", "主库", "轮胎", "件", "结存", "5", "500", "", "", ""],
    ]
    assert not calculate(rows, "2026-10")["errors"]
    rows[2][7] = "6"
    assert "退料" in str(calculate(rows, "2026-10")["errors"])


def test_estimate_reversal_and_late_price():
    from app.periodic.parts import calculate

    rows = stock_rows()
    estimate = [
        "2026-10-01",
        "1",
        "E1a",
        "主库",
        "轮胎",
        "件",
        "暂估",
        "10",
        "800",
        "",
        "",
        "审批1",
    ]
    reversal = [
        "2026-10-01",
        "2",
        "E1b",
        "主库",
        "轮胎",
        "件",
        "暂估冲回",
        "10",
        "800",
        "",
        "",
        "E1a",
    ]
    for i, r in enumerate(rows, 3):
        r[1] = str(i)
    assert not calculate([estimate, reversal] + rows, "2026-10")["errors"]
    reversal[8] = "799"
    assert "暂估冲回" in str(calculate([estimate, reversal] + rows, "2026-10")["errors"])


def test_register(case):
    register_case(case)
