"""Verify the read uses a local setting and leaves pooled defaults intact."""

import pytest

from test_business_postgres import ADMIN_URL, APP_URL, business_case, business_postgres  # noqa: F401
from test_stage12_workspace_postgres import workspace


@pytest.mark.skipif(not ADMIN_URL or not APP_URL, reason="需要独立 PostgreSQL 测试库")
def test_desk_jit_is_transaction_local(business_case, monkeypatch):
    c = business_case
    service = workspace(c)
    read = service.list_in_connection
    observed = []

    def setting(conn):
        return conn.execute("SELECT current_setting('jit') AS mode").fetchone()["mode"]

    def capture(conn, *args, **kw):
        observed.append(setting(conn))
        return read(conn, *args, **kw)

    monkeypatch.setattr(service, "list_in_connection", capture)
    with c.db.transaction(actor=c.reviewer) as conn:
        baseline = setting(conn)
    service.list(c.reviewer, kind="review")
    assert observed == ["off"]
    with c.db.transaction(actor=c.reviewer) as conn:
        assert setting(conn) == baseline
