"""OPT14: real PostgreSQL coverage for OPT funding and recovery contracts.

SQLite trigger tests are valuable, but a restore can only release its hold when
the PostgreSQL schema, RLS and database triggers enforce the same invariants as
the candidate application code. This module runs under AK05's isolated runner.
"""

from __future__ import annotations

import os
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.accounting.database import Database
from app.accounting.models import BookCreate
from app.accounting.service import AccountingService, Actor
from scripts import release_recovery_hold as release
from scripts import recovery_opt_contract as opt_contract


ADMIN_URL = os.getenv("ACCOUNTING_TEST_POSTGRES_URL")
APP_URL = os.getenv("ACCOUNTING_TEST_DATABASE_URL")
WORKER_URL = os.getenv("ACCOUNTING_TEST_WORKER_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not ADMIN_URL or not APP_URL or not WORKER_URL,
    reason="需要专用 PostgreSQL 管理员、受限运行及 worker 测试连接",
)
STAMP = "2026-11-01T10:00:00+00:00"


@pytest.fixture(scope="module")
def pg():
    import psycopg
    from scripts.migrate_accounting import migrate

    migrate(ADMIN_URL)
    return Database(APP_URL), psycopg


def _user(conn, prefix="opt14"):
    user_id = f"{prefix}-user-{uuid4().hex}"
    conn.execute("INSERT INTO accounting.users(id,name) VALUES(%s,'OPT14测试人员')", (user_id,))
    return user_id


def _seed_book(db, psycopg):
    suffix = uuid4().hex
    owner = Actor("opt14-owner-" + suffix, "opt14-firm-" + suffix)
    with psycopg.connect(ADMIN_URL) as conn:
        conn.execute(
            "INSERT INTO accounting.users(id,name) VALUES(%s,'OPT14管理员')",
            (owner.user_id,),
        )
        conn.execute(
            "INSERT INTO accounting.firms(id,name,created_by) VALUES(%s,'隔离OPT14测试',%s)",
            (owner.firm_id, owner.user_id),
        )
        conn.execute(
            "INSERT INTO accounting.memberships VALUES(%s,%s,'owner')",
            (owner.firm_id, owner.user_id),
        )
    book = AccountingService(db).create_book(
        owner, BookCreate(name="OPT14 资金与恢复测试企业", period="2026-11")
    )
    return SimpleNamespace(
        owner=owner,
        firm=owner.firm_id,
        book=book["id"],
        company=book["company_id"],
        period="2026-11",
        db=db,
        psycopg=psycopg,
    )


def _insert_source(
    conn,
    case,
    *,
    source_id=None,
    status="payable",
    settlement="unpaid",
    approved=10000,
    paid=0,
):
    source_id = source_id or "opt14-source-" + uuid4().hex
    conn.execute(
        "INSERT INTO accounting.payment_sources(id,firm_id,company_id,book_id,source_key,"
        "source_type,source_ref,approval_status,source_status,settlement_status,"
        "approved_amount_cents,paid_amount_cents,supplier_name,payee_account,"
        "oa_event_id,review_reason,version,created_by,created_at,updated_by,updated_at) "
        "VALUES(%s,%s,%s,%s,%s,'manual','private-source-ref','approved',%s,%s,%s,%s,"
        "'私有供应商','6222000011112222','oa-event','私有复核',1,%s,%s,%s,%s)",
        (
            source_id,
            case.firm,
            case.company,
            case.book,
            "manual:" + uuid4().hex,
            status,
            settlement,
            approved,
            paid,
            case.owner.user_id,
            STAMP,
            case.owner.user_id,
            STAMP,
        ),
    )
    return source_id


def _insert_order(
    conn,
    case,
    source_id,
    maker,
    *,
    amount=1000,
    status="draft",
    approver=None,
    period=None,
):
    order_id = "opt14-order-" + uuid4().hex
    conn.execute(
        "INSERT INTO accounting.payment_orders(id,firm_id,company_id,book_id,period,payee,"
        "payee_account,amount_cents,idempotency_key,status,maker_user_id,approver_user_id,"
        "created_at,updated_at,funding_source_id) "
        "VALUES(%s,%s,%s,%s,%s,'私有收款人','6222000011112222',%s,%s,%s,%s,%s,%s,%s,%s)",
        (
            order_id,
            case.firm,
            case.company,
            case.book,
            period or case.period,
            amount,
            "idem-" + uuid4().hex,
            status,
            maker,
            approver,
            STAMP,
            STAMP,
            source_id,
        ),
    )
    return order_id


def _grant(conn, case, user_id, role):
    conn.execute(
        "INSERT INTO accounting.book_funding_authorizations(id,firm_id,company_id,book_id,"
        "user_id,auth_role,state,reason,granted_by,granted_at) "
        "VALUES(%s,%s,%s,%s,%s,%s,'active','显式授权测试',%s,%s)",
        (
            "opt14-auth-" + uuid4().hex,
            case.firm,
            case.company,
            case.book,
            user_id,
            role,
            case.owner.user_id,
            STAMP,
        ),
    )


def _setup_explicit(conn, case, maker, approver):
    conn.execute(
        "INSERT INTO accounting.book_funding_policies(book_id,firm_id,company_id,mode,reason,updated_by,updated_at) "
        "VALUES(%s,%s,%s,'explicit','启用显式资金授权',%s,%s)",
        (case.book, case.firm, case.company, case.owner.user_id, STAMP),
    )
    _grant(conn, case, maker, "payment_maker")
    _grant(conn, case, approver, "payment_approver")


def test_opt_schema_matches_recovery_inventory_contract(pg):
    db, psycopg = pg
    with psycopg.connect(ADMIN_URL) as conn:
        for table, declared in opt_contract.TABLE_FIELDS.items():
            actual = {
                row[0]
                for row in conn.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema='accounting' AND table_name=%s",
                    (table,),
                ).fetchall()
            }
            assert actual, f"PostgreSQL 缺少 OPT 表 {table}"
            missing = set(declared.split()) - actual
            assert missing == set(), f"PostgreSQL {table} 缺少恢复清单字段：{sorted(missing)}"
            required = set(release.REQUIRED_COLUMNS[table])
            assert required <= actual
            hashed = set(opt_contract.HASHED_FIELDS.get(table, ()))
            assert hashed <= actual
        for table in ("payment_orders", "payment_ledger_entries"):
            nullable = conn.execute(
                "SELECT is_nullable FROM information_schema.columns "
                "WHERE table_schema='accounting' AND table_name=%s AND column_name='funding_source_id'",
                (table,),
            ).fetchone()
            assert nullable == ("YES",)


def test_opt_funding_rls_isolates_firms_and_blocks_worker_role(pg):
    db, psycopg = pg
    case = _seed_book(db, psycopg)
    other = _seed_book(db, psycopg)
    source_id = "opt14-rls-" + uuid4().hex
    with psycopg.connect(ADMIN_URL) as conn:
        _insert_source(conn, case, source_id=source_id)
    with db.transaction(write=True, actor=case.owner) as conn:
        visible = conn.execute(
            "SELECT id FROM payment_sources WHERE id=?", (source_id,)
        ).fetchone()
    assert visible is not None
    with db.transaction(actor=other.owner) as conn:
        assert conn.execute(
            "SELECT id FROM payment_sources WHERE id=?", (source_id,)
        ).fetchall() == []
    with psycopg.connect(WORKER_URL) as worker:
        for table in ("payment_sources", "book_funding_policies", "book_funding_authorizations"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                worker.execute(f"SELECT * FROM accounting.{table} LIMIT 1").fetchall()
            worker.rollback()


def test_opt_explicit_funding_and_delete_triggers_on_postgres(pg):
    db, psycopg = pg
    case = _seed_book(db, psycopg)
    with psycopg.connect(ADMIN_URL) as conn:
        maker = _user(conn)
        approver = _user(conn)
        unauthorized = _user(conn)
        source_id = _insert_source(conn, case)
        for reviewer in (approver, unauthorized):
            conn.execute(
                "INSERT INTO accounting.memberships VALUES(%s,%s,'reviewer')", (case.firm, reviewer)
            )
            conn.execute(
                "INSERT INTO accounting.book_access(book_id,firm_id,user_id,role) VALUES(%s,%s,%s,'reviewer')",
                (case.book, case.firm, reviewer),
            )
        _setup_explicit(conn, case, maker, approver)
        conn.commit()

        with pytest.raises(psycopg.errors.RaiseException, match="never deleted"):
            conn.execute(
                "DELETE FROM accounting.book_funding_policies WHERE book_id=%s", (case.book,)
            )
        conn.rollback()

        with pytest.raises(psycopg.errors.RaiseException, match="never deleted"):
            conn.execute(
                "DELETE FROM accounting.book_funding_authorizations WHERE book_id=%s",
                (case.book,),
            )
        conn.rollback()

        with pytest.raises(psycopg.errors.RaiseException, match="different people"):
            _grant(conn, case, maker, "payment_approver")
        conn.rollback()

        with pytest.raises(psycopg.errors.RaiseException, match="requires a funding source"):
            conn.execute(
                "INSERT INTO accounting.payment_orders(id,firm_id,company_id,book_id,period,payee,"
                "payee_account,amount_cents,idempotency_key,maker_user_id,created_at,updated_at) "
                "VALUES(%s,%s,%s,%s,%s,'收款人','账号',1000,%s,%s,%s,%s)",
                (
                    "opt14-orphan-" + uuid4().hex,
                    case.firm,
                    case.company,
                    case.book,
                    case.period,
                    "idem-" + uuid4().hex,
                    maker,
                    STAMP,
                    STAMP,
                ),
            )
        conn.rollback()

        with pytest.raises(
            psycopg.errors.RaiseException, match="lacks explicit funding authorization"
        ):
            _insert_order(conn, case, source_id, unauthorized)
        conn.rollback()

        order_id = _insert_order(conn, case, source_id, maker, amount=6000)
        conn.commit()
        with pytest.raises(
            psycopg.errors.RaiseException, match="exceeds available funding source balance"
        ):
            _insert_order(conn, case, source_id, maker, amount=5000)
        conn.rollback()

        def identify(user_id):
            conn.execute(
                "SELECT set_config('app.user_id',%s,true),set_config('app.firm_id',%s,true)",
                (user_id, case.firm),
            )

        identify(approver)
        with pytest.raises(psycopg.errors.InsufficientPrivilege, match="invalid payment transition"):
            conn.execute(
                "UPDATE accounting.payment_orders SET status='approved',approver_user_id=%s WHERE id=%s",
                (approver, order_id),
            )
        conn.rollback()
        identify(maker)
        conn.execute(
            "UPDATE accounting.payment_orders SET status='pending_approval' WHERE id=%s", (order_id,)
        )
        conn.commit()
        identify(unauthorized)
        with pytest.raises(
            psycopg.errors.InsufficientPrivilege, match="payment approval role required"
        ):
            conn.execute(
                "UPDATE accounting.payment_orders SET status='approved',approver_user_id=%s WHERE id=%s",
                (unauthorized, order_id),
            )
        conn.rollback()

        identify(approver)
        conn.execute(
            "UPDATE accounting.payment_orders SET status='approved',approver_user_id=%s WHERE id=%s",
            (approver, order_id),
        )
        conn.commit()

        other_source = _insert_source(conn, case)
        conn.commit()
        with pytest.raises(psycopg.errors.RaiseException, match="cannot be changed"):
            conn.execute(
                "UPDATE accounting.payment_orders SET funding_source_id=%s WHERE id=%s",
                (other_source, order_id),
            )
        conn.rollback()


def test_opt_paid_source_immutability_and_manual_review_on_postgres(pg):
    db, psycopg = pg
    case = _seed_book(db, psycopg)
    with psycopg.connect(ADMIN_URL) as conn:
        source_id = _insert_source(
            conn, case, status="already_paid", settlement="paid", approved=10000, paid=10000
        )
        conn.commit()
        with pytest.raises(psycopg.errors.RaiseException, match="cannot be reopened"):
            conn.execute(
                "UPDATE accounting.payment_sources SET source_status='payable' WHERE id=%s",
                (source_id,),
            )
        conn.rollback()
        conn.execute(
            "UPDATE accounting.payment_sources SET source_status='manual_review' WHERE id=%s",
            (source_id,),
        )
        conn.commit()
        with pytest.raises(psycopg.errors.RaiseException, match="not payable"):
            _insert_order(conn, case, source_id, case.owner.user_id)
        conn.rollback()


def test_opt_tables_registered_after_migration(pg):
    db, psycopg = pg
    with psycopg.connect(ADMIN_URL) as conn:
        for table in opt_contract.TABLE_FIELDS:
            exists = conn.execute(
                "SELECT to_regclass(%s)", ("accounting." + table,)
            ).fetchone()[0]
            assert exists is not None, table
        assert "funding_source_id" in release.REQUIRED_COLUMNS["payment_orders"]
        assert "funding_source_id" in release.REQUIRED_COLUMNS["payment_ledger_entries"]
