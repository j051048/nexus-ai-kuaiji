"""V2-FIX05 定向回归：调查接管、迟到 worker、来源/权限复验与幂等回执。

复用 opt07 合成银行回单夹具与 opt11 调查入口，全部使用合成虚构数据。
"""

from __future__ import annotations

import json
import uuid

import pytest

from app.accounting.domain import AccountingError
from app.accounting.models import BookMemberGrant
from app.agent import investigation as business_investigation
from app.agent.models import ActionConfirm, ActionPreview, AgentRunCreate, RunTakeoverRequest
from app.agent.service import AgentOrchestratorService
from test_opt07_writeoff import case  # noqa: F401
from test_opt11_investigation import _bank_receipt, _inv, _run


@pytest.fixture(autouse=True)
def _clear_investigation_cache():
    business_investigation.cache_clear()
    yield
    business_investigation.cache_clear()


def _preview(service, case, finding, key=None):
    return service.preview_action(
        case.maker,
        finding["id"],
        ActionPreview(note="FIX05 合成人工预览"),
    )


def _confirm(service, case, preview, key=None):
    return service.confirm_action(
        case.maker,
        preview["id"],
        ActionConfirm(
            fingerprint=preview["fingerprint"],
            confirmed=True,
            idempotency_key=key or f"fix05-confirm-{uuid.uuid4().hex[:12]}",
            note="FIX05 合成人工核对后确认",
        ),
    )


def test_fix05_takeover_blocks_preview_confirm_and_repeated_takeover(case):
    receipt_id = _bank_receipt(case)
    service = AgentOrchestratorService(case.db)
    key = "fix05-bank-run-0001"
    created = _run(
        service,
        case.maker,
        case.book["id"],
        "bank_match",
        {"investigation": _inv("bank_unmatched", receipt_id)},
        key=key,
    )
    assert created["run"]["status"] == "completed"
    assert created["permissions"] == {"can_takeover": True, "can_confirm": True}
    finding = created["findings"][0]
    assert finding["status"] == "suggested"
    preview = _preview(service, case, finding)
    assert preview["status"] == "prepared"

    # 幂等重放返回原运行并重新计算权限
    replay = _run(
        service,
        case.maker,
        case.book["id"],
        "bank_match",
        {"investigation": _inv("bank_unmatched", receipt_id)},
        key=key,
    )
    assert replay["idempotent_replay"] is True
    assert replay["run"]["id"] == created["run"]["id"]
    assert replay["permissions"]["can_takeover"] is True

    taken = service.takeover_run(
        case.reviewer,
        created["run"]["id"],
        RunTakeoverRequest(reason="人工发现回单疑点，立即接管"),
    )
    assert taken["run"]["status"] == "taken_over"
    assert taken["run"]["taken_over_by"] == case.reviewer.user_id
    assert taken["run"]["taken_over_by_name"] == "wo-reviewer"
    assert taken["run"]["takeover_reason"] == "人工发现回单疑点，立即接管"
    assert taken["permissions"]["can_takeover"] is False
    assert taken["takeover_verification"]["current_source_version"]
    assert taken["takeover_verification"]["expected_version"] is None
    assert taken["takeover_verification"]["source_matches_expected"] is None

    with pytest.raises(AccountingError) as repeated:
        service.takeover_run(
            case.reviewer,
            created["run"]["id"],
            RunTakeoverRequest(reason="重复接管"),
        )
    assert repeated.value.status == 409
    assert "重复接管" in repeated.value.detail

    # 接管后：旧预览不能确认，重新预览也不能生成新动作
    with pytest.raises(AccountingError) as confirm_error:
        _confirm(service, case, preview, key="fix05-confirm-stale-0001")
    assert confirm_error.value.status == 409
    assert "接管" in confirm_error.value.detail
    with pytest.raises(AccountingError) as preview_error:
        _preview(service, case, finding)
    assert preview_error.value.status == 409
    assert "接管" in preview_error.value.detail

    with case.db.transaction(actor=case.manager) as conn:
        assert conn.execute("SELECT COUNT(*) FROM writeoff_orders").fetchone()[0] == 0
        action = conn.execute(
            "SELECT status, error FROM agent_actions WHERE id=?", (preview["id"],)
        ).fetchone()
        assert action["status"] == "expired"
        assert "接管" in action["error"]
        events = conn.execute(
            "SELECT event_type, payload_json FROM agent_events WHERE run_id=? ORDER BY created_at",
            (created["run"]["id"],),
        ).fetchall()
    taken_events = [row for row in events if row["event_type"] == "run_taken_over"]
    assert len(taken_events) == 1
    payload = json.loads(taken_events[0]["payload_json"])
    assert payload["takeover_verification"]["source_matches_expected"] is None
    expired_events = [row for row in events if row["event_type"] == "action_expired"]
    assert any(
        json.loads(row["payload_json"]).get("reason") == "run_taken_over" for row in expired_events
    )
    # 运行详情带权限与接管信息
    detail = service.get_run(case.reviewer, created["run"]["id"])
    assert detail["run"]["status"] == "taken_over"
    assert detail["permissions"]["can_takeover"] is False


def test_fix05_takeover_verification_records_source_mismatch(case):
    receipt_id = _bank_receipt(case)
    service = AgentOrchestratorService(case.db)
    stale = _run(
        service,
        case.maker,
        case.book["id"],
        "bank_match",
        {"investigation": _inv("bank_unmatched", receipt_id, expected_version="0" * 16)},
    )
    assert stale["run"]["status"] == "degraded"
    taken = service.takeover_run(
        case.reviewer,
        stale["run"]["id"],
        RunTakeoverRequest(reason="期望版本不一致，人工接手核对"),
    )
    verification = taken["takeover_verification"]
    assert verification["expected_version"] == "0" * 16
    assert verification["source_matches_expected"] is False
    assert verification["source_changed_since_expected"] is True
    assert verification["current_source_version"]
    with case.db.transaction(actor=case.manager) as conn:
        row = conn.execute(
            "SELECT payload_json FROM agent_events WHERE run_id=? AND event_type='run_taken_over'",
            (stale["run"]["id"],),
        ).fetchone()
        audit = conn.execute(
            "SELECT details FROM audit_events WHERE action='agent.run.takeover' AND object_id=?",
            (stale["run"]["id"],),
        ).fetchone()
    assert (
        json.loads(row["payload_json"])["takeover_verification"]["source_matches_expected"] is False
    )
    assert audit is not None
    assert json.loads(audit["details"])["takeover_verification"]["expected_version"] == "0" * 16


def test_fix05_takeover_permission_revoked_and_confirm_revoked(case):
    receipt_id = _bank_receipt(case)
    service = AgentOrchestratorService(case.db)
    result = _run(
        service,
        case.maker,
        case.book["id"],
        "bank_match",
        {"investigation": _inv("bank_unmatched", receipt_id)},
    )
    finding = result["findings"][0]
    preview = _preview(service, case, finding)
    case.directory.grant_book_member(
        case.manager, case.book["id"], case.maker.user_id, BookMemberGrant(role="viewer")
    )
    with pytest.raises(AccountingError) as takeover_error:
        service.takeover_run(
            case.maker,
            result["run"]["id"],
            RunTakeoverRequest(reason="已撤权后尝试接管"),
        )
    assert takeover_error.value.status in (403, 404)
    with pytest.raises(AccountingError) as confirm_error:
        _confirm(service, case, preview, key="fix05-confirm-revoked-0001")
    assert confirm_error.value.status in (403, 404)
    with case.db.transaction(actor=case.manager) as conn:
        assert conn.execute("SELECT COUNT(*) FROM writeoff_orders").fetchone()[0] == 0
        action = conn.execute(
            "SELECT status FROM agent_actions WHERE id=?", (preview["id"],)
        ).fetchone()
        assert action["status"] == "prepared"
    # 恢复权限后接管，再确认仍被拒；不产生重复写
    case.directory.grant_book_member(
        case.manager, case.book["id"], case.maker.user_id, BookMemberGrant(role="editor")
    )
    service.takeover_run(
        case.reviewer,
        result["run"]["id"],
        RunTakeoverRequest(reason="恢复后人工接管"),
    )
    with pytest.raises(AccountingError) as after_takeover:
        _confirm(service, case, preview, key="fix05-confirm-after-takeover-0001")
    assert after_takeover.value.status == 409
    with case.db.transaction(actor=case.manager) as conn:
        assert conn.execute("SELECT COUNT(*) FROM writeoff_orders").fetchone()[0] == 0


def test_fix05_late_worker_after_real_takeover_is_discarded(case):
    receipt_id = _bank_receipt(case)
    service = AgentOrchestratorService(case.db)
    holder = {}

    def hook(stage, ctx):
        if stage == "load_target" and stage not in holder:
            holder[stage] = ctx.get("run_id")
            with case.db.transaction(system=True) as conn:
                conn.execute("UPDATE agent_runs SET status='running' WHERE id=?", (ctx["run_id"],))
            holder["taken"] = service.takeover_run(
                case.reviewer,
                ctx["run_id"],
                RunTakeoverRequest(reason="运行中人工接管，迟到结果不落库"),
            )

    service._investigation_hook = hook
    try:
        late = _run(
            service,
            case.maker,
            case.book["id"],
            "bank_match",
            {"investigation": _inv("bank_unmatched", receipt_id)},
            key="fix05-late-real-takeover",
        )
    finally:
        service._investigation_hook = None
    assert late["late_worker_discarded"] is True
    assert late["run"]["status"] == "taken_over"
    assert late["findings"] == []
    assert late["permissions"]["can_takeover"] is False
    assert holder["taken"]["run"]["status"] == "taken_over"
    assert holder["taken"]["takeover_verification"]["current_source_version"]
    with case.db.transaction(actor=case.manager) as conn:
        assert conn.execute("SELECT COUNT(*) FROM agent_actions").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM writeoff_orders").fetchone()[0] == 0
        run_row = conn.execute(
            "SELECT status, summary_json FROM agent_runs WHERE id=?",
            (late["run"]["id"],),
        ).fetchone()
    assert run_row["status"] == "taken_over"
    assert run_row["summary_json"] in (None, "", "{}")


def test_fix05_bank_preview_confirm_after_fix_still_single_write(case):
    receipt_id = _bank_receipt(case)
    service = AgentOrchestratorService(case.db)
    result = _run(
        service,
        case.maker,
        case.book["id"],
        "bank_match",
        {"investigation": _inv("bank_unmatched", receipt_id)},
    )
    finding = result["findings"][0]
    preview = _preview(service, case, finding)
    confirmed = _confirm(service, case, preview, key="fix05-confirm-ok-0001")
    assert confirmed["action"]["status"] == "confirmed"
    assert confirmed["result"]["order"]["id"]
    replay = service.confirm_action(
        case.maker,
        preview["id"],
        ActionConfirm(
            fingerprint=preview["fingerprint"],
            confirmed=True,
            idempotency_key="fix05-confirm-ok-0001",
        ),
    )
    assert replay["replayed"] is True
    assert replay["result"]["order"]["id"] == confirmed["result"]["order"]["id"]
    with case.db.transaction(actor=case.manager) as conn:
        assert conn.execute("SELECT COUNT(*) FROM writeoff_orders").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM agent_actions").fetchone()[0] == 1
