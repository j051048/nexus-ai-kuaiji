import pytest
from app.accounting.domain import AccountingError
from app.agent_runtime.store import Runtime, Start
from app.agent_runtime.worker import KernelWorker
from app.agent_runtime import readers, store, worker
from app.delivery.monthly_models import MonthlyPackageAcknowledge
from test_business import business
from test_monthly_delivery_package import ready_case, freeze
from test_p0_close_dependencies import close_case


def test_authorized_replay_without_sources_or_mutations(ready_case, monkeypatch):
    c = ready_case
    package = freeze(c)
    # The fixture's administrator retains firm-level review rights after a book grant is removed.
    actor, book = c.actors["accountant"], c.book["id"]
    rt = Runtime(c.db, enabled=lambda: {book})
    w = KernelWorker(rt)

    def investigate(key):
        rid = rt.start(actor, Start(book_id=book, period="2026-10", idempotency_key=key))["id"]
        while w.run_once():
            pass
        return rt.get(actor, rid)

    old = investigate("old")
    assert old["finding"]["code"] == "unsigned" and not old["finding"]["signed"]
    c.packages.acknowledge(
        c.actors["finance"],
        book,
        package["id"],
        MonthlyPackageAcknowledge(
            manifest_sha256=package["manifest_sha256"], reason="客户确认收到本版"
        ),
    )
    assert rt.get(actor, old["id"])["state"] == "stale" and not rt.get(actor, old["id"])["finding"]
    signed = investigate("new")
    assert signed["finding"]["signed"] and signed["state"] == "completed"
    rid = signed["id"]

    def forbidden(*args, **kwargs):
        pytest.fail("replay performed a read tool, dispatch or write")

    transaction = c.db.transaction

    def readonly(*args, **kwargs):
        assert not kwargs.get("write")
        return transaction(*args, **kwargs)

    with monkeypatch.context() as m:
        m.setattr(c.db, "transaction", readonly)
        m.setattr(store, "verify", forbidden)
        m.setattr(readers, "read", forbidden)
        m.setattr(worker, "read", forbidden)
        m.setattr(KernelWorker, "execute", forbidden)
        replay = rt.replay(actor, rid)
        assert rt.replay(actor, rid) == replay and replay["attempts"] == []
        assert replay["references"] == signed["finding"]["references"]
        assert replay["steps"][0]["tool"] == "delivery.status" and replay["reason"] == "signed"
        assert rt.replay(actor, old["id"])["reason"] == "unsigned"
        with pytest.raises(AccountingError):
            rt.replay(c.manager, rid)
    # Corrupted cached text cannot overrule the authorized observation chain.
    with c.db.transaction(write=True, actor=actor) as conn:
        conn.execute("UPDATE kernel_runs SET result_json=? WHERE id=?", ('{"signed":false}', rid))
    assert rt.get(actor, rid)["state"] == "stale" and not rt.get(actor, rid)["finding"]
    c.directory.revoke_book_member(c.manager, book, actor.user_id)
    for access in (rt.get, rt.replay):
        with pytest.raises(AccountingError):
            access(actor, rid)
    assert rt.recent(actor) == []
