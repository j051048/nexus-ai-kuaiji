from test_stage15_assistant_meter_postgres import (
    pytestmark,
    business_case,
    business_postgres,
    chat_pg,
    billed_chat,
    make_thread,
    enqueue,
)
from test_kernel_attempt_costs import setup_attempt, three, reserve
from app.operations.requests import PolicyRequest


def test_pg_kernel_attempts_use_restricted_role(billed_chat):
    c = billed_chat
    a, job = setup_attempt(c.worker.db, c.actor, c.book, c.worker.meter.shared)
    three(a, c.actor, job)
    total = c.ops.overview(c.source.owner, c.company)["usage"]
    assert total["exposure"] == "0.000066"
    assert (total["chat_requests"], total["investigation_requests"], total["investigations"]) == (
        0,
        3,
        1,
    )


def test_pg_kernel_and_legacy_use_same_last_quota(billed_chat):
    c = billed_chat
    c.ops.policy(
        c.source.owner,
        c.company,
        PolicyRequest(
            expected_version=1,
            quota_enabled=True,
            monthly_limit="0.20",
            ocr_reserve="0.10",
            proposal_reserve="0.10",
            chat_reserve="0.15",
        ),
    )
    a, job = setup_attempt(c.worker.db, c.actor, c.book, c.worker.meter.shared)
    ticket = reserve(a, c.actor, job)
    thread = make_thread(c)
    turn = enqueue(c, thread)
    c.worker.run_once()
    assert (
        c.service.turn(c.actor, thread["id"], turn["id"])["turn"]["error_code"] == "quota_exhausted"
    )
    assert c.provider.calls == 0
    a.finish(c.actor, ticket, unsent=True)
