"""Fourth wave. Real source rows, independent receipts, no external calls."""

import json
import pytest
from app.accounting.domain import AccountingError
from app.accounting.service import AccountingService
from app.exception_pool.inspections import inspections
from app.fsc.group_query import GroupQuery, Search
from app.learning.service import LearningService
from app.ledgers.models import PeriodCreate
from app.ledgers.service import LedgersService
from test_accounting import row, import_rows
from test_business import business  # noqa: F401
from test_stage8_learning import bank_sample


def practice(db, owner, bid):
    learning = LearningService(db)
    ledger = AccountingService(db)
    first = bank_sample(ledger, learning, bid, owner)
    one = learning.practice(owner, bid)
    assert len(one["items"]) == 1 and one["items"][0]["candidate"] is None
    other = bank_sample(ledger, learning, bid, owner, external="another", amount="123.00")
    repeated = learning.practice(owner, bid)
    (entry,) = repeated["items"]
    assert entry["count"] == entry["corrections"] == 2
    assert entry["summary"] == "会计核实为其他管理费用"
    assert "6602.99" in entry["accounts"] and entry["period"] == "2026-10"
    assert entry["candidate"]["rule"]["status"] == "draft"
    assert set(entry["candidate"]["sample_ids"]) == {first["id"], other["id"]}
    assert "123.00" not in json.dumps(repeated, ensure_ascii=False)
    assert len(learning.overview(owner, bid)["rules"]) == 1
    next_bid = LedgersService(db).create_period(
        owner,
        bid,
        PeriodCreate(
            period="2026-11", name="次月", source_book_id=bid, idempotency_key="r31-new-month"
        ),
    )["book_id"]
    (history,) = learning.practice(owner, next_bid)["items"]
    assert history["candidate"] is None and history["period"] == "2026-10" and history["count"] == 2
    bank_sample(ledger, learning, bid, owner, external="different", amount="47.00", corrected=False)
    (conflict,) = learning.practice(owner, bid)["items"]
    assert conflict["conflict"] and conflict["candidate"] is None
    assert learning.overview(owner, bid)["rules"][0]["status"] == "draft"


def test_reviewed_history(business):
    practice(business.db, business.manager, business.book["id"])
    learn = LearningService(business.db)
    assert not learn.practice(business.manager, business.other_book["id"])["items"]
    with pytest.raises(AccountingError):
        learn.practice(business.actors["employee"], business.book["id"])


def payments(db, owner, bid):
    ledger = AccountingService(db)
    values = ["10.00", "10.01", "20.00", "10.00", "90.00"]
    import_rows(
        ledger,
        bid,
        [
            row(external_id="qb" + str(i), counterparty="单位甲", amount=amount)
            for i, amount in enumerate(values)
        ],
        owner,
    )

    def checks():
        return {r["code"]: r for r in inspections(db, owner, bid, refresh=True)["checks"]}

    before = checks()
    for k in ("doublepay", "highcost"):
        result = before[k]
        assert result["count"] == 1 and len(result["pool_ids"]) == 1
        assert "单位甲" not in json.dumps(result, ensure_ascii=False)
        assert result["observations"][0]["id"] == result["pool_ids"][0]
        assert checks()[k]["pool_ids"] == result["pool_ids"]
    with db.transaction(actor=owner) as conn:
        assert not conn.execute("SELECT id FROM vouchers WHERE book_id=?", (bid,)).fetchone()


def test_payment_check(business):
    payments(business.db, business.manager, business.book["id"])


def ask(db, owner, bid, second):
    ledger = AccountingService(db)
    for book, n in ((bid, 26), (second, 1)):
        import_rows(
            ledger,
            book,
            [
                row(external_id="v" + str(i), counterparty="甲供货商", amount="3.01")
                for i in range(n)
            ]
            + [row(external_id="different", counterparty="甲供货商乙", amount="3.01")],
            owner,
        )
    g = GroupQuery(db)
    query = Search(period="2026-10", question="本月给甲供货商付了多少钱？")
    res = g.run(owner, query)
    assert res["has_more"] and len(res["items"]) == 25
    a = res["answer"]
    assert a["count"] == 27 and a["total_cents"] == 8127
    assert sorted(i["count"] for i in a["units"]) == [1, 26]
    assert g.run(owner, query.model_copy(update={"offset": 25}))["answer"] == a
    assert (
        g.run(owner, Search(period="2026-10", question="上月给甲供货商付了多少钱"))["answer"][
            "total_cents"
        ]
        is None
    )
    assert (
        g.run(owner, Search(period="2026-10", question="今年银行支出合计多少"))["answer"][
            "total_cents"
        ]
        == 8729
    )
    assert (
        g.run(owner, Search(period="2026-10", question="2026年10月金额为3.01元的记录"))["answer"][
            "count"
        ]
        == 29
    )
    assert (
        g.run(owner, Search(period="2026-10", question="本月已记账凭证有多少张"))["answer"]["count"]
        == 0
    )
    match = res["items"][0]
    assert g.run(owner, query.model_copy(update={"inspect": match["identity"]}))["item"] == match
    args = Search(period="2026-10", kind="bank", q="甲供货商", company_id=match["company_id"])
    assert {i["company_id"] for i in g.run(owner, args)["items"]} == {match["company_id"]}
    single = g.run(owner, query.model_copy(update={"company_id": match["company_id"]}))
    assert single["answer"]["count"] == next(
        t["count"] for t in a["units"] if t["company_id"] == match["company_id"]
    )
    with pytest.raises(AccountingError):
        g.run(owner, args.model_copy(update={"company_id": "unknown"}))

    # Explicitly requested coverage must not silently shrink to two companies.
    from app.accounting.directory import DirectoryService
    from app.accounting.models import BookCreate, CompanyCreate

    five = Search(period="2026-10", question="本月五家公司一共给甲供货商付了多少钱？")
    with pytest.raises(AccountingError):
        g.run(owner, five)
    directory = DirectoryService(db)
    for index in range(3):
        name = "补充单位" + str(index)
        unit = directory.create_company(owner, CompanyCreate(name=name))
        new_id = ledger.create_book(
            owner, BookCreate(name=name, company_id=unit["id"], period="2026-10")
        )["id"]
        if index < 2:
            import_rows(
                ledger,
                new_id,
                [row(external_id="补充分项", counterparty="甲供货商", amount="1.00")],
                owner,
            )
    five_result = g.run(owner, five)["answer"]
    assert five_result["count"] == 29 and five_result["total_cents"] == 8327
    assert five_result["no_hits"] == ["补充单位2"]
    assert (
        g.run(owner, Search(period="2026-10", question="各单位银行支出合计多少"))["answer"][
            "total_cents"
        ]
        == 8929
    )
    with pytest.raises(AccountingError):
        g.run(owner, five.model_copy(update={"company_id": match["company_id"]}))


def test_question_totals(business):
    ask(business.db, business.manager, business.book["id"], business.other_book["id"])


@pytest.mark.parametrize(
    "text",
    [
        "给甲付款并导出",
        "本月给甲付了多少钱并记账",
        "2026年13月给甲付了多少钱",
        "本月和上月给甲付了多少钱",
        "本月利润是多少",
        "本月给甲和乙付了多少钱",
    ],
)
def test_no_guess_or_writes(business, text):
    with pytest.raises(AccountingError):
        GroupQuery(business.db).run(business.manager, Search(period="2026-10", question=text))


def test_watch_detects_missing_and_age_band(business, tmp_path, monkeypatch):
    from app.business.storage import AttachmentStore
    from app.fsc.imports import FscImportService
    from test_industry_period import FLEET, PREPAID

    db, actor, bid = business.db, business.manager, business.book["id"]
    service = FscImportService(db, storage=AttachmentStore(tmp_path))
    for kind, text in [("property_prepaid", PREPAID), ("taxi_ledger", FLEET)]:
        upload = actor, bid, kind, "试验.csv", "text/csv", text.encode()
        service.original_sheet(*upload, service.original_sheet(*upload)["fingerprint"])
    monkeypatch.setattr("app.exception_pool.inspections.now", lambda: "2026-10-31T03:00:00+00:00")
    checks = {r["code"]: r for r in inspections(db, actor, bid, refresh=True)["checks"]}
    assert checks["carrygap"]["count"] == 1
    assert "90天" in str(checks["industry"]["observations"])
    newer = LedgersService(db).create_period(
        actor,
        bid,
        PeriodCreate(
            period="2026-11", name="次月", source_book_id=bid, idempotency_key="r31-schedule"
        ),
    )["book_id"]
    monkeypatch.setattr("app.exception_pool.inspections.now", lambda: "2026-11-30T03:00:00+00:00")
    check = next(
        c for c in inspections(db, actor, newer, refresh=True)["checks"] if c["code"] == "carrygap"
    )
    assert check["pool_ids"] and "本月缺表" in str(check["observations"])
    assert "C001" not in str(check)

    # Period gaps share the restricted desk, but are not requests for missing documents.
    from app.exception_pool.inspection_rules import Check
    from app.exception_pool.inspections import _project, AccessControl

    monkeypatch.setattr(AccessControl, "duty_roles", lambda *_: {"archive_manager"})
    monkeypatch.setattr(
        "app.exception_pool.inspections._watch", lambda *_: {"last_background_at": "checked"}
    )
    with db.transaction(actor=actor) as conn:
        book = dict(conn.execute("SELECT * FROM books WHERE id=?", (newer,)).fetchone())
        book["permissions"] = {"edit": False, "export": True}
        report = _project(None, conn, actor, book, Check("materials", "", "", ""), None, False)
        assert report["summary_only"] and report["count"] is None
