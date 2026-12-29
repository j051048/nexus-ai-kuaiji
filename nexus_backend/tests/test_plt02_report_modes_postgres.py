"""PLT02-B: formal/trial report modes and the database publish guard on PostgreSQL."""

import psycopg
import pytest

from app.accounting.domain import AccountingError
from app.opening.models import PolicyCreate
from app.reports.models import ReportCommand
from app.reports.service import ReportService
from policy_fixtures import approve_policy_independently
from test_n03_notification_postgres import p0_case, p0_pg  # noqa: F401
from test_p02_formal_read_postgres import formal_case  # noqa: F401
import os

pytestmark = pytest.mark.skipif(
    os.getenv("ACCOUNTING_AK05_ISOLATED_TARGET") != "1",
    reason="需要显式 AK05 四角色隔离 PostgreSQL 运行器",
)


def test_formal_report_persists_policy_binding_and_blocks_trial_publish(formal_case):
    c = formal_case
    reports = ReportService(c.db)
    formal = reports.create(c.manager, c.book["id"], "2026-10")
    assert formal["report"]["mode"] == "formal", formal
    assert formal["report"]["standard_kind"] == "small_enterprise"
    assert formal["report"]["policy_version"] == c.policy["version"]
    assert formal["report"]["formal_book_system"] == "local"
    assert formal["report"]["formal_book_system_name"] == ""
    assert formal["report"]["policy_approver"]
    assert formal["report"]["policy_approver"] != c.manager.user_id
    assert len(formal["report"]["mapping_fingerprint"]) == 64
    assert formal["report"]["trial_reasons"] == []

    synthetic = c.opening.create_policy(
        c.manager,
        PolicyCreate(
            ledger_id=c.ledger,
            standard_kind="small_enterprise",
            taxpayer_kind="small_scale",
            formal_book_system="local",
            effective_from="2026-01",
            reason="PLT02-B 合成演练政策",
            is_synthetic=True,
        ),
    )
    approve_policy_independently(c.opening, c.db, c.manager, synthetic["id"])
    trial = reports.create(c.manager, c.book["id"], "2026-10")
    assert trial["report"]["mode"] == "trial"
    assert "合成演练" in "；".join(trial["report"]["trial_reasons"])
    with pytest.raises(AccountingError, match="试算报表不能进入复核") as caught:
        reports.review(
            c.manager,
            trial["report"]["id"],
            ReportCommand(expected_version=trial["report"]["version"], reason="不得复核试算"),
        )
    assert caught.value.status == 409

    # Protect both an existing trial and a formal report downgraded on publish.
    for report in (formal["report"], trial["report"]):
        with pytest.raises(psycopg.errors.CheckViolation, match="试算报表不能发布") as refusal:
            with c.db.transaction(write=True, actor=c.manager) as conn:
                conn.execute(
                    "UPDATE report_runs SET mode='trial', status='published' WHERE id=?",
                    (report["id"],),
                )
        assert refusal.value.sqlstate == "23514"
        with c.db.transaction(actor=c.manager) as conn:
            row = conn.execute(
                "SELECT mode,status,version,content_hash,published_by,published_at FROM report_runs WHERE id=?",
                (report["id"],),
            ).fetchone()
            assert row["mode"] == report["mode"] and row["status"] == report["status"] == "draft"
            assert row["version"] == report["version"] and row["content_hash"] == report["content_hash"]
            assert row["published_by"] is None and row["published_at"] is None
