"""V2-G0-2 写锁边界的 PG16/17 定向真库验证。

只在 V2 专用隔离 PG 上运行：同企业写事务互斥、同事务所异企业写事务独立、
全局写锁与企业写锁双向互斥（锁顺序一致），以及企业范围写越界由
company_write_table_guard 拒绝并整体回滚。
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from uuid import uuid4

import pytest

from app.accounting.database import Database
from test_business_postgres import (  # noqa: F401
    ADMIN_URL,
    APP_URL,
    business_case,
    business_postgres,
)

pytestmark = pytest.mark.skipif(
    not ADMIN_URL or not APP_URL,
    reason="需要专用 PostgreSQL 管理员及受限运行测试连接",
)


def _hold(kind, case, locked, release):
    db = Database(APP_URL)
    try:
        if kind == "company":
            with db.transaction(
                write=True,
                actor=case.owner,
                company_id=case.company,
                write_scope="company",
            ) as conn:
                conn.execute("SELECT 1").fetchone()
                locked.set()
                assert release.wait(20)
        else:
            with db.transaction(write=True, actor=case.owner) as conn:
                conn.execute("SELECT 1").fetchone()
                locked.set()
                assert release.wait(20)
    finally:
        db.close()


def _write(kind, case):
    db = Database(APP_URL)
    try:
        if kind == "company":
            with db.transaction(
                write=True,
                actor=case.owner,
                company_id=case.company,
                write_scope="company",
            ) as conn:
                return conn.execute("SELECT 1").fetchone()[0]
        with db.transaction(write=True, actor=case.owner) as conn:
            return conn.execute("SELECT 1").fetchone()[0]
    finally:
        db.close()


def test_pg_company_scope_serializes_same_company_and_isolates_other_company(
    business_case,
    business_postgres,  # noqa: F811
):
    case = business_case
    locked, release = Event(), Event()
    holder = ThreadPoolExecutor(max_workers=1)
    contender_pool = ThreadPoolExecutor(max_workers=1)
    held = holder.submit(_hold, "company", case, locked, release)
    assert locked.wait(15)

    # 同事务所另一企业：另一连接的企业写事务不被企业 A 的锁阻塞
    other = Database(APP_URL)
    try:
        started = time.monotonic()
        with other.transaction(
            write=True,
            actor=case.owner,
            company_id=case.other_company,
            write_scope="company",
        ) as conn:
            assert conn.execute("SELECT 1").fetchone()[0] == 1
        assert time.monotonic() - started < 2.0
    finally:
        other.close()

    # 同企业：另一连接的企业写事务等待企业 A 当前持锁事务提交
    contender = contender_pool.submit(_write, "company", case)
    time.sleep(0.8)
    assert not contender.done(), "同企业第二写事务应等待第一事务提交"
    release.set()
    held.result(timeout=20)
    started = time.monotonic()
    assert contender.result(timeout=20) == 1
    assert time.monotonic() - started < 5.0
    holder.shutdown(wait=True)
    contender_pool.shutdown(wait=True)


@pytest.mark.parametrize(
    ("held_kind", "waiting_kind"),
    [("company", "global"), ("global", "company")],
)
def test_pg_global_and_company_locks_are_ordered_both_ways(
    business_case,
    business_postgres,
    held_kind,
    waiting_kind,  # noqa: F811
):
    case = business_case
    locked, release = Event(), Event()
    holder = ThreadPoolExecutor(max_workers=1)
    waiter_pool = ThreadPoolExecutor(max_workers=1)
    held = holder.submit(_hold, held_kind, case, locked, release)
    assert locked.wait(15)
    waiter = waiter_pool.submit(_write, waiting_kind, case)
    time.sleep(0.8)
    assert not waiter.done(), f"{waiting_kind} 写事务应在 {held_kind} 写事务持锁期间等待"
    release.set()
    held.result(timeout=20)
    started = time.monotonic()
    assert waiter.result(timeout=20) == 1
    assert time.monotonic() - started < 5.0
    holder.shutdown(wait=True)
    waiter_pool.shutdown(wait=True)


def test_pg_company_scope_rejects_cross_company_row_and_rolls_back(
    business_case,
    business_postgres,  # noqa: F811
):
    case = business_case
    db, psycopg = business_postgres
    rejected_id = "t37-cross-" + uuid4().hex
    with pytest.raises(Exception) as rejected:
        with db.transaction(
            write=True,
            actor=case.owner,
            company_id=case.company,
            write_scope="company",
        ) as conn:
            conn.execute(
                "INSERT INTO departments(id,company_id,name) VALUES(?,?,?)",
                (rejected_id, case.other_company, "V2 越权部门"),
            )
    error = rejected.value
    assert getattr(
        error, "sqlstate", None
    ) == "42501" or "Write exceeds declared company scope" in str(error)
    with psycopg.connect(ADMIN_URL) as conn:
        assert (
            conn.execute(
                "SELECT count(*) FROM accounting.departments WHERE id=%s", (rejected_id,)
            ).fetchone()[0]
            == 0
        )
    # 拒绝后连接池可复用，企业范围内的合法写入正常提交
    accepted_id = "t37-ok-" + uuid4().hex
    with db.transaction(
        write=True,
        actor=case.owner,
        company_id=case.company,
        write_scope="company",
    ) as conn:
        conn.execute(
            "INSERT INTO departments(id,company_id,name) VALUES(?,?,?)",
            (accepted_id, case.company, "V2 合法部门"),
        )
    with psycopg.connect(ADMIN_URL) as conn:
        assert (
            conn.execute(
                "SELECT count(*) FROM accounting.departments WHERE id=%s", (accepted_id,)
            ).fetchone()[0]
            == 1
        )
