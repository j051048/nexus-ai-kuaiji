import time
from types import SimpleNamespace
import pytest
from app.accounting.database import Database


def test_parallel_deadline_limits_pool_wait_without_changing_pool():
    from app.accounting.time_budget import database_deadline
    from psycopg_pool import PoolTimeout

    seen = []

    def getconn(*, timeout=None):
        seen.append(timeout)
        raise PoolTimeout()

    db = Database.__new__(Database)
    db._closed, db.is_postgres = False, True
    pool = SimpleNamespace(getconn=getconn, timeout=30)
    db._postgres_pool = lambda: pool
    with database_deadline(time.monotonic() + 0.1):
        with pytest.raises(Exception):
            db.connect()
    assert 0 < seen[0] <= 0.1
    assert pool.timeout == 30
    with pytest.raises(Exception):
        db.connect()
    assert seen[1] is None


def test_expired_deadline_never_borrows_connection():
    from app.accounting.time_budget import database_deadline

    db = Database.__new__(Database)
    db._closed, db.is_postgres = False, True

    def forbidden():
        pytest.fail("expired task must not enter pool")

    db._postgres_pool = forbidden
    with database_deadline(time.monotonic() - 1):
        with pytest.raises(TimeoutError):
            db.connect()


def test_controlled_monotonic_clock_large_base_nesting_and_exception_restore(monkeypatch):
    """FIX06: 大时钟基值、刚好到期、已过期、嵌套更短预算及异常退出后恢复。"""
    from app.accounting import time_budget

    # 模拟 Windows 长时间运行后的大单调时钟基值（float(base + 0.1) - base > 0.1）
    large_base = 300000.0
    now_box = [large_base]
    monkeypatch.setattr(time_budget.time, "monotonic", lambda: now_box[0])

    with time_budget.database_deadline(large_base + 0.1):
        rem = time_budget.remaining()
        assert 0 < rem <= 0.1
        # 嵌套更短预算生效，退出后恢复外层预算
        with time_budget.database_deadline(large_base + 0.05):
            assert 0 < time_budget.remaining() <= 0.05
            # 异常退出也必须恢复外层上下文
            try:
                with time_budget.database_deadline(large_base + 0.01):
                    assert 0 < time_budget.remaining() <= 0.01
                    raise RuntimeError("boom")
            except RuntimeError:
                pass
            assert 0 < time_budget.remaining() <= 0.05
        # 刚好到期抛出 TimeoutError
        now_box[0] = large_base + 0.1
        with pytest.raises(TimeoutError):
            time_budget.remaining()
    # 退出最外层后无残留截止时间
    assert time_budget.remaining() is None
