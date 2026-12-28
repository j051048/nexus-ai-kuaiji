"""Periodic industry checks must follow original records, never replace human review."""

from types import SimpleNamespace

import pytest
from app.accounting.domain import AccountingError
from app.accounting.directory import DirectoryService
from app.accounting.service import AccountingService
from app.business.service import BusinessService
from app.business.storage import AttachmentStore
from app.exception_pool.inspections import inspect_one, inspections
from app.exception_pool.models import PoolResolve
from app.exception_pool.service import ExceptionPoolService
from app.fsc.imports import FscImportService
from app.fsc.sheet_vouchers import SheetVouchers, SheetSelection
from test_industry_period import FLEET, CARE, MEDIA, PREPAID
from test_stage12_workspace import workspace, business  # noqa: F401
from test_sheet_voucher_flow import team


def freeze(monkeypatch):
    monkeypatch.setattr("app.exception_pool.inspections.now", lambda: "2026-10-31T04:00:00+00:00")


def check(report, code="industry"):
    assert code in {c["code"] for c in report["checks"]}
    return next(c for c in report["checks"] if c["code"] == code)


def register(service, who, bid, recipe, text):
    args = who, bid, recipe, "合成.csv", "text/csv", text.encode()
    preview = service.original_sheet(*args)
    return service.original_sheet(*args, preview["fingerprint"])["registration"]


def exercise(db, worker, owner, bid, tmp_path):
    people = team(db, owner, bid)
    d, e, b, a = [people[k] for k in "DEBA"]
    service = FscImportService(db, storage=AttachmentStore(tmp_path))
    pool = ExceptionPoolService(db)
    ledger = AccountingService(db)
    ledger.sheet_storage = service.storage
    desk = workspace(SimpleNamespace(db=db, ledger=ledger, service=BusinessService(db)))
    inspect_one(worker, book_id=bid)  # consume any earlier watch from initial setup
    args = d, bid, "hospital_check", "汇总.csv", "text/csv", CARE.encode()
    assert service.original_sheet(*args)["industry"]["exceptions"] == 1
    assert not inspect_one(worker, book_id=bid), "预览不得登记"
    negative = MEDIA.replace("100.00,10.00", "100.00,40.00")
    saved = register(service, d, bid, "media_schedule", negative)
    assert inspect_one(worker, book_id=bid), "原表登记没有唤醒巡检"
    assert not inspect_one(worker, book_id=bid)
    report = inspections(db, b, bid)
    assert report["background_state"] == "scheduled" and report["next_background_at"]
    (issue,) = check(report)["pool_ids"]
    (pending,) = check(report, "sheetconfirm")["pool_ids"]
    ref = pool.get(b, issue)["source_ref"]
    assert "毛利为负" in ref and "第 2 行" in ref and "甲单位" not in ref and "PRJ001" not in ref
    reference = pool.get(b, issue)["traces"][0]["sheet"]
    assert reference == {
        "recipe": "media_schedule",
        "id": saved["id"],
        "fingerprint": saved["fingerprint"],
    }
    assert pool.get(e, pending)["status"] == "open"
    assert "industry" not in [c["code"] for c in inspections(db, a, bid)["checks"]]
    with pytest.raises(AccountingError):
        pool.get(a, issue)

    def tasks(actor, role, projection):
        return {
            task["ref"]
            for task in desk.list(
                actor, perspective=role, book_id=bid, period="2026-10", use_projection=projection
            )["tasks"]
            if task["kind"] == "inspection"
        }

    for projection in (True, False):
        assert issue in tasks(b, "accountant", projection)
        assert pending in tasks(e, "reviewer", projection)
        assert pending not in tasks(b, "accountant", projection)
    assert register(service, d, bid, "media_schedule", negative)["replayed"]
    assert not inspect_one(worker, book_id=bid)
    service.confirm(e, saved["id"], 1)
    assert inspect_one(worker, book_id=bid), "独立确认未唤醒复查"
    updated = inspections(db, b, bid)
    assert pool.get(e, pending)["status"] == "resolved"
    assert check(updated)["pool_ids"] == [issue]
    (missing,) = check(updated, "sheetprepare")["pool_ids"]
    assert missing in tasks(b, "accountant", True)
    assert len(pool.get(b, issue)["events"]) == 1
    flow = SheetVouchers(service, ledger)
    make = b, bid, saved["id"], SheetSelection(debit="1122", credit="6001")
    plan = flow.prepare(*make)
    assert not inspect_one(worker, book_id=bid)
    flow.prepare(*make, plan["fingerprint"])
    assert inspect_one(worker, book_id=bid), "制单后未自动更新进度"
    assert pool.get(b, missing)["status"] == "resolved"
    assert pool.get(b, issue)["status"] == "open"
    assert missing not in tasks(b, "accountant", True)
    with db.transaction(actor=b) as conn:
        assert [
            row["status"]
            for row in conn.execute("SELECT status FROM drafts WHERE book_id=?", (bid,))
        ] == ["draft", "draft"]
    pool.resolve(
        owner,
        issue,
        PoolResolve(
            expected_version=1, resolution_code="fixed", resolution_note="已人工核对成本及收入依据"
        ),
    )
    rerun = check(inspections(db, owner, bid, refresh=True))
    assert rerun["count"] == 0 and rerun["resolved"] == 1
    assert not rerun.get("observations")
    assert pool.get(b, issue)["traces"][0]["sheet"] == reference
    DirectoryService(db).revoke_book_member(owner, bid, b.user_id)
    with pytest.raises(AccountingError):
        pool.get(b, issue)
    with pytest.raises(AccountingError):
        service.registered_sheet(b, bid, "media_schedule")


def test_dispatch_to_actual_role_and_recheck(business, tmp_path, monkeypatch):
    freeze(monkeypatch)
    exercise(business.db, business.db, business.manager, business.book["id"], tmp_path)


def test_one_notice_per_risky_file_no_health_data(business, tmp_path, monkeypatch):
    freeze(monkeypatch)
    db, actor, bid = business.db, business.manager, business.book["id"]
    service = FscImportService(db, storage=AttachmentStore(tmp_path))
    pool = ExceptionPoolService(db)
    for recipe, data in (
        ("taxi_ledger", FLEET),
        ("property_prepaid", PREPAID.replace("100.00,0", "100.00,5")),
        (
            "utilities",
            "日期,单号,小区,收费项目,收款方式,金额,退款,已解缴\n2026-10-01,W1,东,水费,现金,100,10,90.01\n合计,,,,,100,,",
        ),
        (
            "management",
            "日期,单号,部门,关联方,方向,金额\n2026-10-01,M1,总部,内部单位,收入,100\n合计,,,,,100",
        ),
    ):
        register(service, actor, bid, recipe, data)
    assert inspect_one(db, book_id=bid)
    result = check(inspections(db, actor, bid))
    assert result["checked"] == result["count"] == 4
    assert sorted(obs["id"] for obs in result["observations"]) == result["pool_ids"]
    for obs in result["observations"]:
        assert obs["text"] == pool.get(actor, obs["id"])["source_ref"]
    assert check(inspections(db, actor, bid, refresh=True))["pool_ids"] == result["pool_ids"]
    refs = " ".join(pool.get(actor, key)["source_ref"] for key in result["pool_ids"])
    for value in ("逾期", "代付", "退款", "解缴", "方向"):
        assert value in refs
    for value in ("川A12345", "D01", "西区", "内部单位"):
        assert value not in refs


def test_clean_information_only_sheet_and_locked_period(business, tmp_path, monkeypatch):
    freeze(monkeypatch)
    db, actor, bid = business.db, business.manager, business.book["id"]
    service = FscImportService(db, storage=AttachmentStore(tmp_path))
    register(service, actor, bid, "taxi_ledger", FLEET.replace("100,55,5,", "100,100,0,"))
    assert inspect_one(db, book_id=bid)
    current = inspections(db, actor, bid)
    assert check(current)["count"] == 0 and check(current)["checked"] == 1
    from app.closing.service import ClosingService
    from test_stage10_closing import close_ready

    close_ready(ClosingService(db), actor, bid)
    report = inspections(db, actor, bid, refresh=True)
    assert all(
        c["code"] not in {"industry", "sheetconfirm", "sheetprepare"} for c in report["checks"]
    )
