"""A2: 演示种子补齐正式账套（政策/科目/冻结期初并绑定）的正确性与幂等性。"""

from app.accounting.database import Database
from app.accounting.formal_seed import (
    FORMAL_CHART,
    REASON,
    REVIEWER_ID,
    bootstrap_formal_demo,
)
from app.accounting.seed import LOCAL_ACTOR, bootstrap
from app.accounting.service import AccountingService
from app.business.demo import bootstrap_business_demo


def _seeded(tmp_path):
    accounting = AccountingService(Database(tmp_path / "formal-seed.db"))
    bootstrap(accounting, seed_examples=True)
    bootstrap_business_demo(accounting.db, True)
    return accounting


def test_formal_seed_binds_frozen_opening_for_every_demo_book(tmp_path):
    accounting = _seeded(tmp_path)
    results = bootstrap_formal_demo(accounting.db)
    with accounting.db.transaction() as conn:
        books = conn.execute(
            "SELECT id, period FROM books WHERE firm_id=? ORDER BY id", (LOCAL_ACTOR.firm_id,)
        ).fetchall()
    assert {row["id"] for row in books} == {row["book_id"] for row in results}
    assert len(results) == 3

    with accounting.db.transaction() as conn:
        for row in results:
            binding = conn.execute(
                "SELECT * FROM opening_bindings WHERE book_id=? AND status='active'",
                (row["book_id"],),
            ).fetchone()
            assert binding, "每个演示账套都必须有 active 期初绑定"
            assert binding["package_version_id"] == row["package_version_id"]
            assert binding["period"] == row["period"]
            assert binding["bound_by"] == LOCAL_ACTOR.user_id

            version = conn.execute(
                "SELECT * FROM opening_package_versions WHERE id=?",
                (binding["package_version_id"],),
            ).fetchone()
            assert version["status"] == "frozen"
            assert version["submitted_by"] == LOCAL_ACTOR.user_id
            assert version["approved_by"] == REVIEWER_ID
            assert version["approved_by"] != version["submitted_by"]

            policy = conn.execute(
                "SELECT * FROM accounting_policies WHERE id=?", (row["policy_id"],)
            ).fetchone()
            assert policy["status"] == "active"
            assert policy["is_synthetic"] == 1
            assert policy["created_by"] == LOCAL_ACTOR.user_id
            assert policy["approved_by"] == REVIEWER_ID
            assert policy["created_by"] != policy["approved_by"]
            assert policy["effective_from"] == f"{row['period'][:4]}-01"

            codes = {
                item["code"]
                for item in conn.execute(
                    "SELECT v.code FROM ledger_accounts a JOIN ledger_account_versions v "
                    "ON v.account_id=a.id AND v.version=a.current_version WHERE a.ledger_id=?",
                    (row["ledger_id"],),
                ).fetchall()
            }
            assert {code for code, *_ in FORMAL_CHART} <= codes

            lines = conn.execute(
                "SELECT * FROM opening_lines WHERE package_version_id=?",
                (binding["package_version_id"],),
            ).fetchall()
            assert len(lines) == len(FORMAL_CHART)
            assert all(int(line["opening_cents"]) == 0 for line in lines)

            manager = conn.execute(
                "SELECT 1 FROM ledger_managers WHERE ledger_id=? AND user_id=?",
                (row["ledger_id"], REVIEWER_ID),
            ).fetchone()
            assert manager, "独立复核人需为长期账套管理人才能复核期初"

            audit = conn.execute(
                "SELECT 1 FROM audit_events WHERE action='posting.opening.bind' AND book_id=?",
                (row["book_id"],),
            ).fetchone()
            assert audit, "期初绑定必须留下审计记录"


def test_formal_seed_is_idempotent(tmp_path):
    accounting = _seeded(tmp_path)
    first = bootstrap_formal_demo(accounting.db)

    def counts():
        with accounting.db.transaction() as conn:
            return {
                table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                for table in (
                    "accounting_policies",
                    "ledger_accounts",
                    "ledger_account_versions",
                    "opening_packages",
                    "opening_package_versions",
                    "opening_lines",
                    "opening_bindings",
                )
            }

    before = counts()
    second = bootstrap_formal_demo(accounting.db)
    after = counts()
    assert first == second
    assert before == after, f"重复运行不应新增记录：{before} -> {after}"


def test_formal_seed_skips_postgres_mode(tmp_path):
    accounting = _seeded(tmp_path)

    class FakePostgres:
        is_postgres = True

        def __getattr__(self, name):
            raise AssertionError("非 SQLite 环境不得执行本地合成正式种子")

    assert bootstrap_formal_demo(FakePostgres()) == []


def test_formal_seed_reason_is_stable():
    assert "合成" in REASON and "期初" in REASON
