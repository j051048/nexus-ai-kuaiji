"""Real service boundaries for the shared centre, with isolated synthetic books."""

from datetime import date
import subprocess
from types import SimpleNamespace

import pytest

from scripts import next_harness as harness
from app.accounting.models import BookCreate, CompanyCreate
from app.agent_runtime.worker import KernelWorker
from app.agent_runtime.store import Runtime
from app.exception_pool.sheet_checks import _observation
from app.operations.efficiency import EfficiencyService
from test_business import business  # noqa: F401
from test_kernel_runtime import start


def test_acl_native_output_is_binary_even_under_utf8(monkeypatch, tmp_path):
    def native(command, **options):
        assert command[0] == "icacls" and "/inheritance:r" in command
        assert options["capture_output"] and not options.get("text")
        return subprocess.CompletedProcess(command, 1, b"", "拒绝访问".encode("gbk"))

    monkeypatch.setattr(harness, "os", SimpleNamespace(name="nt", environ={"USERNAME": "audit"}))
    monkeypatch.setattr(harness, "subprocess", SimpleNamespace(run=native))
    with pytest.raises(harness.HarnessError, match="cannot protect"):
        harness._secure(tmp_path)


def test_single_local_read_rechecks_at_publication_without_extra_checkout(business, monkeypatch):
    c = business
    runtime = Runtime(c.db, enabled=lambda: {c.book["id"]})
    runtime.start(c.manager, start(c))
    worker = KernelWorker(runtime)
    job = worker.claim()
    actual = runtime.row
    checks = []

    def checked(conn, *args, **kwargs):
        checks.append(conn)
        return actual(conn, *args, **kwargs)

    monkeypatch.setattr(runtime, "row", checked)
    assert worker.execute(job)
    assert len(checks) == 2  # authorized read, then a fresh publication check


def test_group_workload_not_limited_to_first_page(business):
    c = business
    service = EfficiencyService(c.db)
    for index in range(3, 22):
        org = c.directory.create_company(c.manager, CompanyCreate(name=f"合成单位{index}"))
        c.ledger.create_book(
            c.manager, BookCreate(name="核算", company_id=org["id"], period="2026-10")
        )
        if index in (5, 6, 21):
            page = service.workload(c.manager, "2026-10")
            assert page["pagination"]["has_more"] == (index > 5)
            summary = service.workload_summary(c.manager, "2026-10")
            assert len(summary["items"]) == summary["pagination"]["total"] == index
            assert not summary["pagination"]["has_more"]
            assert summary["role_measurement"]["total"]["sample_books"] == 0
            assert summary["totals"]["books"] == index


def test_collection_day_not_month_end():
    rows = [
        {
            "raw": {
                "industry": {"due_date": "2026-12-25", "days": 6, "values": {"due": 100}},
                "source_line": 2,
            }
        }
    ]

    def check(day):
        return _observation("taxi_ledger", rows, {}, True, day, "2026-12")

    assert check(date(2026, 12, 20)) == ""
    assert "逾期 6 天" in check(date(2026, 12, 31))
    stale = check(date(2027, 1, 5))
    assert "补送" in stale and "逾期" not in stale


def test_preparation_uses_frozen_decision_and_current_revision(business, tmp_path):
    from app.accounting.domain import AccountingError
    from test_fsc_r01_r02 import fixture, issue, update

    f = fixture(business, tmp_path)
    draft = issue(f)
    before = f.flow.evidence(f.E, f.bid, draft)
    assert before["basis"]["status"] == "pending"
    assert before["basis"]["scope"] == f.bid
    version = update(f, f.B, draft, credit="6001")["version"]
    result = f.ledger.decision_history(f.E, f.bid, draft, version)
    assert result["origin"]["lines"] == before["group"]["lines"]
    assert result["basis"] == before["basis"]
    assert [r["channel"] for r in result["revisions"]] == ["sheet", "manual"]
    assert result["revisions"][-1]["reason"] == "修正单据对应科目"
    assert result["revisions"][0]["difference"] == ["科目"]
    for user, bid, rev in (
        (f.A, f.bid, version),
        (f.E, business.other_book["id"], version),
        (f.E, f.bid, 1),
    ):
        with pytest.raises(AccountingError):
            f.ledger.decision_history(user, bid, draft, rev)


def test_compare_uses_decimal_amounts_and_independent_auxiliary_archives():
    from app.accounting.decision_history import differences

    example = dict(
        account_code="1001", debit="12.00", credit="0.00", auxiliary_values={"vehicle": "A"}
    )
    assert differences([example], [dict(example, debit="12")]) == []
    assert differences(
        [example], [dict(example, debit="12.01", auxiliary_values={"vehicle": "B"})]
    ) == ["金额", "辅助核算"]
    assert differences([example], []) == ["分录行数"]


def test_group_scope_excludes_rehearsal_and_stops_after_role_change(business, monkeypatch):
    from app.accounting.domain import AccountingError

    c = business
    for i in range(3):
        c.ledger.create_book(c.manager, BookCreate(name=f"正式{i}", period="2026-10"))
    for i in range(2):
        c.ledger.create_book(
            c.manager,
            BookCreate(name=f"分部{i}", period="2026-10", company_id=c.book["company_id"]),
        )
    c.ledger.create_book(c.manager, BookCreate(name="测试", purpose="rehearsal", period="2026-10"))
    service = EfficiencyService(c.db)
    data = service.workload_summary(c.manager, "2026-10")
    assert data["totals"]["companies"] == 5
    assert data["totals"]["books"] == 7
    roles = iter(["owner", "accountant"])
    monkeypatch.setattr(service.access, "firm_role", lambda *_: next(roles))
    with pytest.raises(AccountingError, match="范围已变化"):
        service.workload_summary(c.manager, "2026-10")


def test_outdated_inspection_keeps_month_end_fact_separate(business, tmp_path, monkeypatch):
    from app.business.storage import AttachmentStore
    from app.exception_pool.inspections import inspections
    from app.fsc.imports import FscImportService
    from test_soe_auto_inspection import register, check, FLEET

    c = business
    bid = c.book["id"]
    service = FscImportService(c.db, storage=AttachmentStore(tmp_path))
    register(service, c.manager, bid, "taxi_ledger", FLEET)
    ids = []
    for day in ("2026-11-02", "2027-02-20"):
        monkeypatch.setattr("app.exception_pool.inspections.now", lambda: day + "T04:00:00+00:00")
        report = check(inspections(c.db, c.manager, bid, refresh=True))
        (item,) = report["observations"]
        ids.append(item["id"])
        note = item["text"]
        assert "原表月末最久逾期 91 天" in note
        assert "当前余额未知" in note and "请补送" in note
        assert "川A12345" not in note
    assert ids[0] == ids[1]
