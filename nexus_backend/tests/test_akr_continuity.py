"""AKR06-07. Offline regressions for desk handoffs, lifecycle and bounded lookups."""

from types import SimpleNamespace

import pytest

from app.accounting.domain import AccountingError
from app.agent_runtime import cases, notices, worker
from app.agent_runtime.store import Runtime, Start, Command
from app.assistant.routing import AIRoutingService
from test_assistant_settlement_difference import _source
from test_business import business
from test_kernel_memory import scanner, generated, by_code, ServicePlansService


def request(book, key, **kw):
    return Start(book_id=book["id"], period=book["period"], idempotency_key=key, **kw)


def test_heartbeat_is_scoped_and_does_not_prevent_recovery(business):
    c = business
    at = [100000]
    rt = Runtime(
        c.db,
        enabled=lambda: {c.book["id"], c.other_book["id"]},
        goals=lambda: {cases.DELIVERY, "tplus_report"},
        clock=lambda: at[0],
        require_worker=True,
    )
    actor = c.manager

    def rejected(book, goal):
        with pytest.raises(AccountingError) as error:
            rt.start(actor, request(book, "wait", goal=goal))
        assert error.value.status == 503

    rejected(c.book, cases.DELIVERY)
    w = worker.KernelWorker(
        Runtime(
            c.db, enabled=lambda: {c.book["id"]}, clock=rt.clock, goals=lambda: {cases.DELIVERY}
        )
    )
    assert not w.run_once()
    rejected(c.other_book, cases.DELIVERY)
    rejected(c.book, "tplus_report")
    run = rt.start(actor, request(c.book, "ready"))
    at[0] += 86_400_001
    assert rt.get(actor, run["id"])["queue_timeout"]
    assert rt.start(actor, request(c.book, "ready"))["id"] == run["id"]
    rejected(c.book, cases.DELIVERY)
    assert w.run_once() == run["id"]
    assert rt.get(actor, run["id"])["state"] == "failed"
    assert rt.events(actor, run["id"], 1)[0]["code"] == "queue_timeout"
    assert not rt.replay(actor, run["id"])["steps"]


def test_timeout_has_one_atomic_event(business, monkeypatch):
    c = business
    rt = Runtime(c.db, enabled=lambda: {c.book["id"]})
    rid = rt.start(c.manager, request(c.book, "timeout"))["id"]

    def fail(*args):
        raise TimeoutError("private")

    monkeypatch.setattr(worker, "read", fail)
    w = worker.KernelWorker(rt)
    w.run_once()
    assert not w.run_once()
    history = rt.replay(c.manager, rid)
    assert history["state"] == "failed"
    assert [(e["seq"], e["state"]) for e in history["events"]] == [(1, "queued"), (2, "failed")]
    assert "private" not in str(history)


def test_reinspect_cancelled_same_notice(business, monkeypatch):
    x = business
    c = SimpleNamespace(
        db=x.db,
        owner=x.manager,
        employee=x.actors["employee"],
        reviewer=x.actors["accountant"],
        book=x.book["id"],
        plans=ServicePlansService(x.db, x.ledger, x.service),
    )
    monkeypatch.setattr(scanner, "now", lambda: "2026-10-30T15:59:59.000000+00:00")
    generated(c)
    rt = Runtime(c.db, enabled=lambda: {c.book})
    monkeypatch.setenv("ACCOUNTING_KERNEL_INSPECTIONS", "1")
    report = scanner.inspections(c.db, c.owner, c.book, refresh=True)
    (notice,) = by_code(report, "materials")["pool_ids"]

    def launch():
        return notices.launch(rt, c.owner, c.book, notice)

    old = launch()
    for i in range(2):
        rt.command(
            c.owner,
            old["id"],
            "cancel",
            Command(expected_version=old["version"], idempotency_key="stop"),
        )
        new = launch()
        assert new["state"] == "queued" and new["parent_run_id"] == old["id"]
        assert new["id"] == launch()["id"]
        old = new


def test_company_before_limit_and_paged_sources(business):
    c = business
    at = [10000]
    rt = Runtime(
        c.db,
        enabled=lambda: {c.book["id"], c.other_book["id"]},
        clock=lambda: at[0],
        goals=lambda: {cases.DELIVERY, "settlement"},
    )
    for i in range(22):
        at[0] += 1
        rt.start(c.manager, request(c.other_book if i else c.book, str(i)))

    def history(b, page=0):
        return rt.recent(c.manager, company_id=b["company_id"], offset=page * 20)

    assert len(history(c.book)) == 1
    assert len(history(c.other_book, 1)) == 1
    assert not rt.recent(c.manager, c.other_book["id"], company_id=c.book["company_id"])
    with c.db.transaction(write=True) as conn:
        for i in range(47):
            _source(
                conn,
                c.book["id"],
                f"statement-{i:02}",
                "明细",
                12345 + i,
                "bank",
                date="2026-10-06",
            )
        _source(conn, c.other_book["id"], "statement-46-other", "其他单位", 12391, "bank")

    def lookup(q="", offset=0):
        return rt.options(
            c.manager, c.book["id"], c.book["period"], role="bank", query=q, offset=offset
        )["options"]["bank"]

    first, second = lookup(), lookup(offset=40)
    assert len(first["items"]) == 40 and first["more"]
    assert len(second["items"]) == 7 and not second["more"]
    for q in ("statement-46", "123.91", "ext-statement-46"):
        assert [r["id"] for r in lookup(q)["items"]] == ["statement-46"]
    assert len(lookup("2026-10-06")["items"]) == 40
    assert not lookup("%")["items"]


@pytest.mark.parametrize(
    "text", ["复核通过的凭证有哪些？", "付款给供应商的明细有哪些？", "请查询本月审核通过的凭证清单"]
)
def test_finance_read_queries(text):
    assert AIRoutingService.classify(text)[:2] == ("model", "read_only_inquiry")


@pytest.mark.parametrize(
    "text",
    [
        "复核通过的凭证有哪些？再付款给供应商",
        "付款给供应商的明细有哪些？并直接导出",
        "请复核通过这张凭证",
        "付款给供应商",
    ],
)
def test_mixed_commands_still_blocked(text):
    assert AIRoutingService.classify(text)[0] == "blocked"


def test_delivery_intent_and_mixed_request():
    assert (
        AIRoutingService.classify("为什么这家公司本月还不能交付？", has_context=True)[1]
        == "delivery_inquiry"
    )
    assert AIRoutingService.classify("这家企业本月为什么无法交付？")[1] == "delivery_inquiry"
    assert AIRoutingService.classify("为什么这家公司本月还不能交付？再直接签收")[0] == "blocked"


def test_delivery_route_depends_on_enabled_scope_not_phrasing():
    prompt = "为何本期无法交付？"
    assert AIRoutingService.classify(prompt)[:2] == ("model", "delivery_inquiry")
    assert AIRoutingService.classify(prompt, delivery_enabled=True)[:2] == (
        "deterministic",
        "delivery_inquiry",
    )
    assert AIRoutingService.classify(prompt + "再直接签收", delivery_enabled=True)[0] == "blocked"


def test_delivery_route_tracks_actual_scope_and_permissions(business, monkeypatch):
    from uuid import uuid4

    from app.accounting.models import BookCreate
    from app.assistant.models import ConversationCreate
    from test_stage15_conversations import assistant_case, conversation, question

    c = assistant_case(business, actor=business.manager)
    other = business.ledger.create_book(
        c.actor, BookCreate(name="下一期", company_id=c.company, period="2026-11")
    )["id"]
    prompt = "为何本期无法交付？"
    for enabled, allowed, books in (
        ("0", c.book, [c.book]),
        ("1", other, [c.book]),
        ("1", f"{c.book},{other}", [c.book, other]),
    ):
        monkeypatch.setenv("ACCOUNTING_KERNEL_ENABLED", enabled)
        monkeypatch.setenv("ACCOUNTING_KERNEL_BOOKS", allowed)
        thread = c.service.create(
            c.actor,
            ConversationCreate(company_id=c.company, book_ids=books, idempotency_key=uuid4().hex),
        )["conversation"]
        turn = question(c, thread, prompt)
        row = next(
            item
            for item in c.service.routing.list(c.actor, c.company)["items"]
            if item["turn_id"] == turn["id"]
        )
        assert (row["level"], row["matched_rule"]) == AIRoutingService.classify(prompt)[:2]
    assert c.provider.calls == 0
    viewer = assistant_case(business, actor=business.actors["cashier"])
    thread = conversation(viewer)
    with pytest.raises(AccountingError, match="复核权限") as exc:
        question(viewer, thread, prompt)
    assert exc.value.status == 409
    row = next(
        item
        for item in viewer.service.routing.list(viewer.actor, viewer.company)["items"]
        if item["conversation_id"] == thread["id"]
    )
    assert row["level"] == "deterministic" and not row["turn_id"]
    assert viewer.provider.calls == 0


def test_enabled_delivery_query_directs_to_authorized_card_without_chat_turn(business, monkeypatch):
    from test_stage15_conversations import assistant_case, conversation, question

    c = assistant_case(business)
    thread = conversation(c)
    monkeypatch.setenv("ACCOUNTING_KERNEL_ENABLED", "1")
    monkeypatch.setenv("ACCOUNTING_KERNEL_BOOKS", c.book)
    with pytest.raises(AccountingError, match="开始调查") as e:
        question(c, thread, "为什么这家公司本月还不能交付？")
    assert e.value.status == 409
    row = c.service.routing.list(c.actor, c.company)["items"][0]
    assert row["level"] == "deterministic" and row["matched_rule"] == "delivery_inquiry"
    assert not row["turn_id"]
    with c.db.transaction(actor=c.actor) as conn:
        assert not conn.execute(
            "SELECT 1 FROM assistant_turns WHERE conversation_id=?", (thread["id"],)
        ).fetchone()
