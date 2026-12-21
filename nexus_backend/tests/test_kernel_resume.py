import pytest

from app.accounting.domain import AccountingError
from app.agent_runtime.store import Runtime, Start, Command, EXPIRE_MS
from app.agent_runtime.worker import KernelWorker
from test_business import business
from test_monthly_delivery_package import ready_case, request as package_request, freeze
from test_p0_close_dependencies import close_case


def test_resume_rechecks_selected_version_and_wait_expiry(ready_case):
    c = ready_case
    actor = c.reviewer
    book = c.book["id"]
    first = freeze(c)
    latest = c.packages.create(actor, book, package_request(c, idempotency_key="second"))
    at = [10000]
    rt = Runtime(c.db, enabled=lambda: {book}, clock=lambda: at[0])
    worker = KernelWorker(rt)

    def begin(key):
        rid = rt.start(actor, Start(book_id=book, period="2026-10", idempotency_key=key))["id"]
        assert worker.run_once() == rid and not worker.run_once()
        view = rt.get(actor, rid)
        assert view["state"] == "waiting_input"
        assert view["packages"] == [latest["id"], first["id"]]
        return rid

    def select(rid, package_id):
        body = Command(expected_version=2, idempotency_key="input", package_id=package_id)
        return rt.command(actor, rid, "input", body)

    rid = begin("current")
    with pytest.raises(AccountingError):
        select(rid, "invisible")
    assert select(rid, latest["id"])["state"] == "queued"
    assert select(rid, latest["id"])["state"] == "queued"
    while worker.run_once():
        pass
    assert rt.get(actor, rid)["state"] == "completed"
    assert rt.get(actor, rid)["finding"]["references"][0]["seq"] == 2
    rid = begin("old")
    select(rid, first["id"])
    while worker.run_once():
        pass
    assert rt.get(actor, rid)["state"] == "stale"
    rid = begin("expire")
    at[0] += EXPIRE_MS
    assert worker.run_once() == rid and rt.get(actor, rid)["state"] == "stale"
    replacement = rt.start(
        actor, Start(book_id=book, period="2026-10", idempotency_key="new", parent_run_id=rid)
    )
    assert replacement["parent_run_id"] == rid and replacement["id"] != rid
    assert worker.run_once() == replacement["id"]
    assert rt.get(actor, replacement["id"])["state"] == "waiting_input"
    c.packages.create(actor, book, package_request(c, idempotency_key="third"))
    assert rt.get(actor, replacement["id"])["state"] == "stale"
    fresh = rt.start(
        actor,
        Start(
            book_id=book,
            period="2026-10",
            idempotency_key="third-check",
            parent_run_id=replacement["id"],
        ),
    )
    assert fresh["parent_run_id"] == replacement["id"]
    assert rt.replay(actor, replacement["id"])["state"] == "stale"
    assert worker.run_once() == fresh["id"]
    assert len(rt.get(actor, fresh["id"])["packages"]) == 3
