"""P2 B8/B9 异常池 v1 与自动化指标 v1。

覆盖：单据异常记录、凭证申请撤回、异常工单、智能发现、人工登记的汇聚与去重合并，
来源追溯（原单据/凭证/工单/事件），分派、认领、处理、解决、重新打开与全流程审计，
未处理异常不可静默关闭；直通率、异常率、人工分钟、待处理量、超时数的固定口径、
时间窗过滤、从单据事件独立重算以及埋点非阻塞。
"""

import sqlite3
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.accounting.directory import DirectoryService
from app.accounting.domain import AccountingError, Actor
from app.accounting.models import CompanyMemberGrant, FirmMemberGrant
from app.business.models import BusinessEventCreate, BusinessPayload
from app.business.service import BusinessService
from app.cases.models import CaseCreate
from app.cases.service import CaseService
from app.documents.models import (
    DocumentCreate,
    DocumentExceptionCreate,
    DocumentReject,
    DocumentSubmit,
    DocumentVoucherRequest,
    DocumentVoucherWithdrawal,
)
from app.exception_pool.metrics import METRIC_DEFINITIONS, AutomationMetricsService
from app.exception_pool.models import (
    PoolAssign,
    PoolClaim,
    PoolComment,
    PoolManualCreate,
    PoolMerge,
    PoolReopen,
    PoolResolve,
    PoolStart,
)
from app.exception_pool.service import ExceptionPoolService
from app.exception_pool.telemetry import METRIC_EVENT_TYPES, record_metric_event
from app.main import create_app
from test_p1_01_document_chain import _http_auth, _http_client
from test_p1_02_document_vouchers import (  # noqa: F401
    _approved_document,
    _balanced_lines,
    _generate_and_post,
    docs,
)


def _company_id(docs):
    with docs.db.transaction(actor=docs.manager) as conn:
        return conn.execute(
            "SELECT company_id FROM books WHERE id = ?", (docs.book["id"],)
        ).fetchone()[0]


def _join_company(docs, actor, role):
    DirectoryService(docs.db).grant_company_member(
        docs.manager,
        _company_id(docs),
        CompanyMemberGrant(
            email=f"{actor.user_id}@example.test", role=role, department_id=None
        ),
    )


def _create_submitted(docs, summary):
    created = docs.service.create(
        docs.creator,
        docs.book["id"],
        DocumentCreate(
            document_type="income_confirmation",
            document_date="2026-10-15",
            summary=summary,
            counterparty="合成客户",
            lines=_balanced_lines(),
        ),
    )
    return docs.service.submit(
        docs.creator,
        docs.book["id"],
        created["id"],
        DocumentSubmit(expected_version=created["version"]),
    )


class _StubIntelligence:
    def __init__(self, findings=()):
        self.findings = list(findings)
        self.calls = []

    def exceptions(self, actor, company_id=None, limit=50, offset=0):
        self.calls.append(
            {
                "actor": actor.user_id,
                "company_id": company_id,
                "limit": limit,
                "offset": offset,
            }
        )
        return {"findings": list(self.findings), "total": len(self.findings)}


class _FailingIntelligence:
    def exceptions(self, actor, company_id=None, limit=50, offset=0):
        raise AccountingError("合成智能发现权限不足", 403)


def test_sync_aggregates_all_exception_sources_with_traces_and_no_auto_close(docs):
    company_id = _company_id(docs)
    _join_company(docs, docs.editor, "finance")
    _join_company(docs, docs.creator, "employee")

    # 1) 单据异常记录来源（金额不一致属阻断级）
    exception_document = _approved_document(docs, summary="异常来源单据")
    exc_detail = docs.service.add_exception(
        docs.creator,
        docs.book["id"],
        exception_document["id"],
        DocumentExceptionCreate(category="amount_mismatch", reason="合成发票金额与单据不一致"),
    )
    record_id = exc_detail["exceptions"][0]["id"]

    # 2) 凭证申请撤回来源
    withdrawal_document = _approved_document(docs, summary="撤回来源单据")
    requested = docs.service.generate_voucher(
        docs.creator,
        docs.book["id"],
        withdrawal_document["id"],
        DocumentVoucherRequest(expected_version=withdrawal_document["version"]),
    )
    assert requested["vouchers"]["generation"]["status"] == "pending"
    docs.service.withdraw_voucher_request(
        docs.creator,
        docs.book["id"],
        withdrawal_document["id"],
        "generation",
        DocumentVoucherWithdrawal(request_version=1, reason="合成金额录错需重做"),
    )

    # 3) 业务事项 + 异常工单（超期、紧急）
    business = BusinessService(docs.db)
    event = business.create(
        docs.creator,
        BusinessEventCreate(
            company_id=company_id,
            template_id="reimbursement",
            template_version=1,
            payload=BusinessPayload(
                occurred_on="2026-10-03",
                description="垫付合成办公耗材",
                counterparty="合成耗材商店",
                amount="30.00",
                direction="expense",
                payment_status="unpaid",
                category="office",
            ),
        ),
    )
    case = CaseService(docs.db, business).create(
        docs.editor,
        CaseCreate(
            event_id=event["id"],
            kind="exception",
            title="合成异常工单：缺审批附件",
            reason="合成场景：报销缺少审批附件",
            priority="urgent",
            due_on="2020-01-01",
            idempotency_key="b8-case-key-0001",
        ),
    )

    # 4) 智能发现（无事件来源的发现应被跳过而不是伪造来源）
    stub = _StubIntelligence(
        [
            {
                "event_id": event["id"],
                "code": "K01",
                "severity": "blocking",
                "payload": {"message": "合成智能发现：审批缺失"},
                "resolved": False,
            },
            {
                "event_id": None,
                "code": "K02",
                "severity": "warning",
                "payload": {"message": "无事件来源应跳过"},
            },
        ]
    )
    pool = ExceptionPoolService(docs.db, intelligence=stub)

    first = pool.sync(docs.manager, company_id=company_id)
    assert first["items_created"] == 4
    assert first["sources_added"] == 4
    assert first["unchanged"] == 0
    assert first["merged"] == 0
    assert first["warnings"] == []
    assert first["book_id"] is None
    assert first["synced_at"]
    assert stub.calls and stub.calls[0]["company_id"] == company_id
    assert all(call["actor"] == docs.manager.user_id for call in stub.calls)

    listing = pool.list(docs.manager, company_id=company_id)
    assert listing["total"] == 4
    assert listing["counts"] == {
        "total": 4,
        "open": 4,
        "overdue": 0,
        "mine": 0,
        "by_status": {"open": 4},
    }
    assert listing["as_of"]
    by_source = {item["source_type"]: item for item in listing["items"]}
    assert set(by_source) == {"document", "document_voucher", "case", "intelligence"}
    assert all(item["status"] == "open" for item in listing["items"])
    assert all(item["version"] == 1 for item in listing["items"])

    # 单据异常来源可追溯到原单据异常记录与原单据
    document_item = pool.get(docs.manager, by_source["document"]["id"])
    assert document_item["title"].startswith("单据异常：")
    assert document_item["category"] == "amount_mismatch"
    assert document_item["severity"] == "blocking"
    assert document_item["priority"] == "high"
    assert document_item["book_id"] == docs.book["id"]
    assert len(document_item["sources"]) == 1
    assert document_item["sources"][0]["source_id"] == record_id
    trace = document_item["traces"][0]
    assert trace["trace_type"] == "document"
    assert trace["available"] is True
    assert trace["record_id"] == record_id
    assert trace["document"]["id"] == exception_document["id"]
    assert trace["document"]["document_no"] == exception_document["document_no"]
    assert "trace_type" in document_item["traces"][0]

    # 凭证申请撤回来源可追溯到撤回申请记录与原单据
    voucher_item = pool.get(docs.manager, by_source["document_voucher"]["id"])
    assert voucher_item["category"] == "approval_missing"
    assert voucher_item["severity"] == "blocking"
    assert voucher_item["priority"] == "high"
    trace = voucher_item["traces"][0]
    assert trace["trace_type"] == "document_voucher"
    assert trace["available"] is True
    assert trace["document"]["id"] == withdrawal_document["id"]
    assert trace["reason"] == "合成金额录错需重做"
    assert trace["kind"] == "generation"
    assert trace["attempt"] == 1

    # 异常工单来源可追溯到原工单
    case_item = pool.get(docs.manager, by_source["case"]["id"])
    assert case_item["category"] == "case_overdue"
    assert case_item["severity"] == "blocking"
    assert case_item["priority"] == "urgent"
    assert case_item["source_id"] == case["id"]
    trace = case_item["traces"][0]
    assert trace["trace_type"] == "case"
    assert trace["available"] is True
    assert trace["case_id"] == case["id"]
    assert trace["state"] == "open"
    assert trace["event_id"] == event["id"]

    # 智能发现来源可追溯到原事件
    intel_item = pool.get(docs.manager, by_source["intelligence"]["id"])
    assert intel_item["category"] == "intelligence"
    assert intel_item["severity"] == "blocking"
    assert intel_item["priority"] == "high"
    assert intel_item["source_id"] == f"{event['id']}:K01"
    trace = intel_item["traces"][0]
    assert trace["trace_type"] == "intelligence"
    assert trace["available"] is True
    assert trace["event_id"] == event["id"]
    assert trace["code"] == "K01"
    assert trace["event_description"] == "垫付合成办公耗材"

    # 同单据同分类的新异常记录合并到原异常项，保留两个来源与合并审计
    again = docs.service.add_exception(
        docs.creator,
        docs.book["id"],
        exception_document["id"],
        DocumentExceptionCreate(category="amount_mismatch", reason="合成再次登记同分类异常"),
    )
    assert len(again["exceptions"]) == 2
    second = pool.sync(docs.manager, company_id=company_id)
    assert second["items_created"] == 0
    assert second["merged"] == 1
    assert second["sources_added"] == 1
    assert second["unchanged"] == 4
    merged_detail = pool.get(docs.manager, by_source["document"]["id"])
    assert len(merged_detail["sources"]) == 2
    assert [entry["action"] for entry in merged_detail["events"]][-1] == "merged"
    assert merged_detail["status"] == "open"

    # 来源消失不会自动关闭异常项（未处理异常不可静默关闭）
    stub.findings = []
    third = pool.sync(docs.manager, company_id=company_id)
    assert third["items_created"] == 0
    assert third["merged"] == 0
    still = pool.list(docs.manager, company_id=company_id)
    assert still["total"] == 4
    assert all(item["status"] == "open" for item in still["items"])
    assert pool.get(docs.manager, by_source["intelligence"]["id"])["status"] == "open"


def test_sync_intelligence_read_failure_is_warning_and_other_sources_continue(docs):
    company_id = _company_id(docs)
    _join_company(docs, docs.editor, "finance")
    _join_company(docs, docs.creator, "employee")
    document = _approved_document(docs, summary="智能失败仍汇聚单据异常")
    docs.service.add_exception(
        docs.creator,
        docs.book["id"],
        document["id"],
        DocumentExceptionCreate(category="source_missing", reason="合成缺少原始来源"),
    )
    pool = ExceptionPoolService(docs.db, intelligence=_FailingIntelligence())
    result = pool.sync(docs.manager, company_id=company_id)
    assert result["items_created"] == 1
    assert result["sources_added"] == 1
    assert result["warnings"] == [f"{company_id}: 智能发现读取被跳过：合成智能发现权限不足"]


def test_manual_pool_dispatch_claim_resolve_reopen_and_no_silent_close(docs):
    company_id = _company_id(docs)
    _join_company(docs, docs.editor, "finance")
    _join_company(docs, docs.creator, "employee")

    # 独立同企业员工：可查看/备注，但不可管理、不可冒领已分派他人的异常
    directory = DirectoryService(docs.db)
    peer_identity = SimpleNamespace(
        user_id="pool-peer",
        display_name="pool-peer",
        email="pool-peer@example.test",
    )
    directory.register_identity(peer_identity)
    directory.grant_firm_member(
        docs.manager, FirmMemberGrant(email=peer_identity.email, role="operator")
    )
    peer = Actor("pool-peer", docs.manager.firm_id)
    _join_company(docs, peer, "employee")

    pool = ExceptionPoolService(docs.db, intelligence=_StubIntelligence([]))

    # 人工登记幂等：相同幂等键返回同一异常项，不重复建项
    manual_payload = PoolManualCreate(
        company_id=company_id,
        title="人工异常：报销单缺票",
        category="source_missing",
        severity="warning",
        priority="normal",
        due_at="2020-01-01",
        source_ref="线下登记",
        detail="合成人工异常",
        idempotency_key="b8-manual-key-0001",
    )
    created = pool.create_manual(docs.editor, manual_payload)
    repeated = pool.create_manual(docs.editor, manual_payload)
    assert repeated["id"] == created["id"]
    item_id = created["id"]
    assert created["status"] == "open"
    assert created["version"] == 1
    assert created["is_overdue"] is True
    assert created["sources"][0]["source_type"] == "manual"
    assert created["sources"][0]["source_ref"] == "线下登记"
    assert created["traces"][0]["trace_type"] == "manual"
    assert created["traces"][0]["label"] == "人工登记"
    assert [entry["action"] for entry in created["events"]] == ["collected"]
    assert pool.list(docs.editor, company_id=company_id)["total"] == 1

    # 非管理人不能人工登记、分派；过期版本 409；被分派人只能认领分派给自己的异常
    with pytest.raises(AccountingError) as denied_create:
        pool.create_manual(docs.creator, manual_payload)
    assert denied_create.value.status == 403
    with pytest.raises(AccountingError) as denied_assign:
        pool.assign(
            docs.creator,
            item_id,
            PoolAssign(expected_version=1, assignee_id=docs.creator.user_id),
        )
    assert denied_assign.value.status == 403
    with pytest.raises(AccountingError) as denied_peer_assign:
        pool.assign(
            peer,
            item_id,
            PoolAssign(expected_version=1, assignee_id=docs.creator.user_id),
        )
    assert denied_peer_assign.value.status == 403

    assigned = pool.assign(
        docs.editor,
        item_id,
        PoolAssign(
            expected_version=1,
            assignee_id=docs.creator.user_id,
            priority="high",
            note="合成分派给制单人",
        ),
    )
    assert assigned["assignee_id"] == docs.creator.user_id
    assert assigned["assignee_name"] == docs.creator.user_id
    assert assigned["priority"] == "high"
    assert assigned["status"] == "open"
    assert assigned["version"] == 2
    assert assigned["permissions"]["can_claim"] is False
    with pytest.raises(AccountingError) as stale_assign:
        pool.assign(
            docs.editor,
            item_id,
            PoolAssign(expected_version=1, assignee_id=docs.editor.user_id),
        )
    assert stale_assign.value.status == 409

    # 已分派给他人时其他人不能认领
    with pytest.raises(AccountingError) as claimed_by_other:
        pool.claim(peer, item_id, PoolClaim(expected_version=2))
    assert claimed_by_other.value.status == 409

    claimed = pool.claim(
        docs.creator, item_id, PoolClaim(expected_version=2, note="合成认领")
    )
    assert claimed["status"] == "acknowledged"
    assert claimed["version"] == 3
    assert claimed["assignee_id"] == docs.creator.user_id

    # 非被分派人且非管理人不能开始处理、解决
    with pytest.raises(AccountingError) as denied_start:
        pool.start(peer, item_id, PoolStart(expected_version=3))
    assert denied_start.value.status == 403
    started = pool.start(
        docs.creator, item_id, PoolStart(expected_version=3, note="合成开始处理")
    )
    assert started["status"] == "in_progress"
    assert started["version"] == 4

    # 备注不改状态、不关闭异常，任意企业成员可补充说明
    commented = pool.comment(
        peer, item_id, PoolComment(expected_version=4, note="合成补充：业务称发票在路上")
    )
    assert commented["status"] == "in_progress"
    assert commented["version"] == 5
    with pytest.raises(AccountingError) as denied_resolve:
        pool.resolve(
            peer,
            item_id,
            PoolResolve(
                expected_version=5,
                resolution_code="fixed",
                resolution_note="非被分派人不得解决",
            ),
        )
    assert denied_resolve.value.status == 403
    with pytest.raises(AccountingError) as stale_progress:
        pool.claim(docs.creator, item_id, PoolClaim(expected_version=5))
    assert stale_progress.value.status == 409

    resolved = pool.resolve(
        docs.creator,
        item_id,
        PoolResolve(
            expected_version=5,
            resolution_code="fixed",
            resolution_note="合成已补齐发票并重新复核",
            note="合成处理完毕",
        ),
    )
    assert resolved["status"] == "resolved"
    assert resolved["version"] == 6
    assert resolved["resolved_by"] == docs.creator.user_id
    assert resolved["resolution_code"] == "fixed"
    assert resolved["is_overdue"] is False
    assert [entry["action"] for entry in resolved["events"]][-1] == "resolved"

    # 已解决不可重复解决/分派；只有管理人可重新打开，重新打开保留历史
    with pytest.raises(AccountingError) as duplicate_resolve:
        pool.resolve(
            docs.creator,
            item_id,
            PoolResolve(
                expected_version=6,
                resolution_code="fixed",
                resolution_note="重复解决应被拒绝",
            ),
        )
    assert duplicate_resolve.value.status == 409
    with pytest.raises(AccountingError) as resolved_assign:
        pool.assign(
            docs.editor,
            item_id,
            PoolAssign(expected_version=6, assignee_id=docs.creator.user_id),
        )
    assert resolved_assign.value.status == 409
    with pytest.raises(AccountingError) as non_manager_reopen:
        pool.reopen(docs.creator, item_id, PoolReopen(expected_version=6, note="非管理人重开"))
    assert non_manager_reopen.value.status == 403
    reopened = pool.reopen(
        docs.editor,
        item_id,
        PoolReopen(expected_version=6, note="业务反馈仍缺发票，重新打开"),
    )
    assert reopened["status"] == "open"
    assert reopened["version"] == 7
    assert reopened["resolved_at"] is None
    assert reopened["resolution_code"] is None
    assert reopened["resolution_note"] is None
    assert [entry["action"] for entry in reopened["events"]] == [
        "collected",
        "assigned",
        "claimed",
        "started",
        "commented",
        "resolved",
        "reopened",
    ]
    assert all(entry["actor_id"] for entry in reopened["events"])
    assert all(entry["created_at"] for entry in reopened["events"])

    # 同步不会关闭未处理异常；不存在静默关闭入口
    pool.sync(docs.editor, company_id=company_id)
    assert pool.get(docs.editor, item_id)["status"] == "open"
    assert not hasattr(pool, "close")
    session = pool.list(
        docs.creator, company_id=company_id, mine=True, status="open", overdue=True
    )
    assert [item["id"] for item in session["items"]] == [item_id]
    assert session["counts"]["mine"] == 1
    assert session["counts"]["overdue"] == 1
    assert pool.get(peer, item_id)["permissions"]["can_resolve"] is False


def test_metrics_definitions_recompute_from_document_events_and_filters(docs):
    company_id = _company_id(docs)
    pool = ExceptionPoolService(docs.db, intelligence=_StubIntelligence([]))

    # A 直通：提交→复核批准→申请生成凭证→复核记账
    straight = _approved_document(docs, summary="直通单据")
    _generate_and_post(docs, straight)

    # B 已批准但未生成凭证
    _approved_document(docs, summary="未生成凭证单据")

    # C 已登记单据异常
    exception_doc = _approved_document(docs, summary="异常单据")
    docs.service.add_exception(
        docs.creator,
        docs.book["id"],
        exception_doc["id"],
        DocumentExceptionCreate(category="amount_mismatch", reason="合成金额不一致"),
    )

    # D 被驳回
    rejected = _create_submitted(docs, "被驳回单据")
    docs.service.reject(
        docs.reviewer,
        docs.book["id"],
        rejected["id"],
        DocumentReject(expected_version=rejected["version"], note="合成驳回"),
    )

    # E 提交后待复核
    _create_submitted(docs, "待复核单据")

    # F 凭证申请待复核（未生成凭证）
    pending_voucher = _approved_document(docs, summary="待复核凭证单据")
    docs.service.generate_voucher(
        docs.creator,
        docs.book["id"],
        pending_voucher["id"],
        DocumentVoucherRequest(expected_version=pending_voucher["version"]),
    )

    # G 凭证申请被撤回（计入异常单据，不再计入待复核凭证请求）
    withdrawn = _approved_document(docs, summary="撤回凭证单据")
    requested = docs.service.generate_voucher(
        docs.creator,
        docs.book["id"],
        withdrawn["id"],
        DocumentVoucherRequest(expected_version=withdrawn["version"]),
    )
    assert requested["vouchers"]["generation"]["status"] == "pending"
    docs.service.withdraw_voucher_request(
        docs.creator,
        docs.book["id"],
        withdrawn["id"],
        "generation",
        DocumentVoucherWithdrawal(request_version=1, reason="合成撤回重做"),
    )

    # 异常池：一条超期未解决 + 一条已解决
    pool.create_manual(
        docs.manager,
        PoolManualCreate(
            company_id=company_id,
            title="超期人工异常",
            category="other",
            severity="warning",
            priority="high",
            due_at="2020-01-01",
            idempotency_key="b9-overdue-0001",
        ),
    )
    resolved_item = pool.create_manual(
        docs.manager,
        PoolManualCreate(
            company_id=company_id,
            title="已解决人工异常",
            category="other",
            idempotency_key="b9-resolved-0001",
        ),
    )
    pool.resolve(
        docs.manager,
        resolved_item["id"],
        PoolResolve(
            expected_version=1,
            resolution_code="fixed",
            resolution_note="合成人工处理完成",
        ),
    )

    service = AutomationMetricsService(docs.db)
    report = service.compute(docs.manager, company_id=company_id)

    assert report["source"] == "document_events"
    assert report["window"]["timezone"] == "Asia/Shanghai"
    assert "半开区间" in report["window"]["basis"]
    assert report["as_of"]
    assert report["computed_at"]
    assert report["counts"] == {
        "submitted_documents": 7,
        "straight_through_documents": 1,
        "exception_documents": 2,
        "documents_in_scope": 7,
    }
    metrics = report["metrics"]
    straight_metric = metrics["straight_through_rate"]
    assert straight_metric["numerator"] == 1
    assert straight_metric["denominator"] == 7
    assert straight_metric["value"] == round(1 / 7, 4)
    assert straight_metric["display"] == "14.3%"
    assert straight_metric["unit"] == "ratio"
    assert straight_metric["source"] == "accounting_document_events"
    exception_metric = metrics["exception_rate"]
    assert exception_metric["numerator"] == 2
    assert exception_metric["denominator"] == 7
    assert exception_metric["value"] == round(2 / 7, 4)
    assert exception_metric["display"] == "28.6%"
    assert exception_metric["source"] == "document_exception_records"

    pending = metrics["pending_count"]
    assert pending["components"] == {
        "pool_open": 1,
        "documents_awaiting_review": 1,
        "voucher_requests_pending": 1,
        "voucher_requests_approved_unposted": 0,
    }
    assert pending["value"] == 3
    assert pending["display"] == "3"
    overdue = metrics["overdue_count"]
    assert overdue["value"] == 1
    assert overdue["components"] == {"pool_overdue": 1}
    assert metrics["manual_minutes"]["document_count"] == 5
    assert metrics["manual_minutes"]["unit"] == "minutes"

    by_type = report["by_document_type"]
    assert [group["key"] for group in by_type] == ["income_confirmation"]
    assert by_type[0]["submitted_count"] == 7
    assert by_type[0]["straight_through_count"] == 1
    assert by_type[0]["straight_through_rate"] == round(1 / 7, 4)
    assert by_type[0]["straight_through_display"] == "14.3%"
    assert by_type[0]["exception_document_count"] == 2
    assert by_type[0]["exception_rate"] == round(2 / 7, 4)
    assert by_type[0]["exception_display"] == "28.6%"
    by_period = report["by_period"]
    assert [group["key"] for group in by_period] == ["2026-10"]
    assert by_period[0]["submitted_count"] == 7

    # 口径固定：定义常量随响应返回且字段齐全
    assert report["definitions"] == METRIC_DEFINITIONS
    codes = {item["code"] for item in report["definitions"]}
    assert codes == {
        "straight_through_rate",
        "exception_rate",
        "manual_minutes",
        "pending_count",
        "overdue_count",
    }
    for item in report["definitions"]:
        for field in (
            "code",
            "name",
            "numerator",
            "denominator",
            "unit",
            "time_window",
            "source",
        ):
            assert item[field]

    # 埋点仅观测：记录齐全且总数与分项一致
    telemetry = report["telemetry"]
    assert telemetry["by_type"]["document_submitted"] == 7
    assert telemetry["by_type"]["document_approved"] == 5
    assert telemetry["by_type"]["document_rejected"] == 1
    assert telemetry["by_type"]["document_exception_recorded"] == 1
    assert telemetry["by_type"]["voucher_requested"] == 3
    assert telemetry["by_type"]["voucher_posted"] == 1
    assert telemetry["by_type"]["voucher_withdrawn"] == 1
    assert telemetry["by_type"]["pool_item_collected"] == 2
    assert telemetry["by_type"]["pool_item_resolved"] == 1
    assert telemetry["event_count"] == sum(telemetry["by_type"].values())

    # 从原始单据事件独立重算：提交去重、直通、异常与人工分钟
    with docs.db.transaction(actor=docs.manager) as conn:
        window_from = datetime.fromisoformat(report["window"]["from"])
        window_to = datetime.fromisoformat(report["window"]["to"])
        submitted_rows = conn.execute(
            "SELECT DISTINCT document_id FROM accounting_document_events "
            "WHERE action = 'submitted' AND created_at >= ? AND created_at < ?",
            (report["window"]["from"], report["window"]["to"]),
        ).fetchall()
        submitted_ids = {row["document_id"] for row in submitted_rows}
        assert len(submitted_ids) == report["counts"]["submitted_documents"]
        all_ids = {
            row["id"]
            for row in conn.execute(
                "SELECT id FROM accounting_documents WHERE book_id = ?",
                (docs.book["id"],),
            ).fetchall()
        }
        assert all_ids == submitted_ids
        rejected_ids = {
            row["document_id"]
            for row in conn.execute(
                "SELECT DISTINCT document_id FROM accounting_document_events WHERE action = 'rejected'"
            ).fetchall()
        }
        exception_ids = {
            row["document_id"]
            for row in conn.execute(
                "SELECT DISTINCT document_id FROM document_exception_records"
            ).fetchall()
        }
        withdrawn_ids = {
            row["document_id"]
            for row in conn.execute(
                "SELECT DISTINCT v.document_id FROM manual_review_withdrawals w "
                "JOIN accounting_document_vouchers v ON v.review_request_id = w.request_id "
                "AND v.book_id = w.book_id"
            ).fetchall()
        }
        posted_ids = {
            row["document_id"]
            for row in conn.execute(
                "SELECT DISTINCT document_id FROM accounting_document_vouchers "
                "WHERE kind = 'generation' AND voucher_id IS NOT NULL"
            ).fetchall()
        }
        expected_exception = submitted_ids & (exception_ids | withdrawn_ids)
        expected_straight = (submitted_ids - rejected_ids - exception_ids - withdrawn_ids) & posted_ids
        assert len(expected_exception) == report["counts"]["exception_documents"] == 2
        assert len(expected_straight) == report["counts"]["straight_through_documents"] == 1
        events = conn.execute(
            "SELECT document_id, action, created_at FROM accounting_document_events "
            "WHERE document_id IN (" + ",".join("?" * len(all_ids)) + ") "
            "ORDER BY document_id, sequence",
            tuple(sorted(all_ids)),
        ).fetchall()
        by_document = {}
        for event_row in events:
            by_document.setdefault(event_row["document_id"], []).append(event_row)
        manual_seconds = 0.0
        manual_documents = 0
        for doc_events in by_document.values():
            latest_submit = None
            for event_row in doc_events:
                at = datetime.fromisoformat(event_row["created_at"])
                if event_row["action"] == "submitted":
                    latest_submit = at
                elif event_row["action"] == "approved" and latest_submit is not None:
                    if window_from <= at < window_to:
                        manual_seconds += (at - latest_submit).total_seconds()
                        manual_documents += 1
        expected_minutes = round(manual_seconds / 60.0, 1)
        assert expected_minutes == metrics["manual_minutes"]["value"]
        assert manual_documents == metrics["manual_minutes"]["document_count"] == 5

    # 按账套/公司/单据类型/期间过滤
    by_book = service.compute(docs.manager, book_id=docs.book["id"])
    assert by_book["counts"] == report["counts"]
    assert by_book["book_id"] == docs.book["id"]
    by_type_filter = service.compute(
        docs.manager,
        company_id=company_id,
        document_type="income_confirmation",
        period="2026-10",
    )
    assert by_type_filter["counts"] == report["counts"]
    empty = service.compute(docs.manager, company_id=company_id, document_type="payment_ledger")
    assert empty["counts"]["documents_in_scope"] == 0
    assert empty["counts"]["submitted_documents"] == 0
    assert empty["metrics"]["straight_through_rate"]["value"] is None
    assert empty["metrics"]["straight_through_rate"]["display"] == "—"
    assert empty["metrics"]["straight_through_rate"]["denominator"] == 0
    assert empty["metrics"]["exception_rate"]["value"] is None
    assert empty["metrics"]["exception_rate"]["display"] == "—"
    assert empty["by_document_type"] == []
    assert empty["by_period"] == []

    # 无企业访问权限的账号不能读取指标（不绕过既有访问控制）
    directory = DirectoryService(docs.db)
    outsider = SimpleNamespace(
        user_id="pool-outsider",
        display_name="pool-outsider",
        email="pool-outsider@example.test",
    )
    directory.register_identity(outsider)
    directory.grant_firm_member(
        docs.manager, FirmMemberGrant(email=outsider.email, role="operator")
    )
    outsider_actor = Actor("pool-outsider", docs.manager.firm_id)
    with pytest.raises(AccountingError) as denied:
        service.compute(outsider_actor, company_id=company_id)
    assert denied.value.status == 404
    # 不可见任何企业时返回空口径（比率显示 "—"），不泄露其他企业数据
    empty_scope = service.compute(outsider_actor)
    assert empty_scope["counts"]["submitted_documents"] == 0
    assert empty_scope["counts"]["documents_in_scope"] == 0
    assert empty_scope["metrics"]["straight_through_rate"]["value"] is None
    assert empty_scope["metrics"]["straight_through_rate"]["display"] == "—"
    assert empty_scope["by_document_type"] == []


def test_metrics_window_is_fixed_half_open_and_validated(docs):
    company_id = _company_id(docs)
    _create_submitted(docs, "窗口测试单据")
    service = AutomationMetricsService(docs.db)

    with docs.db.transaction(actor=docs.manager) as conn:
        submitted_at = conn.execute(
            "SELECT created_at FROM accounting_document_events "
            "WHERE action = 'submitted' ORDER BY sequence LIMIT 1"
        ).fetchone()[0]

    # 窗口为半开区间 [from, to)：事件时间恰好等于 from 计入，等于 to 不计入
    inclusive = service.compute(
        docs.manager,
        company_id=company_id,
        date_from=submitted_at,
        date_to="2099-01-01T00:00:00+00:00",
    )
    assert inclusive["counts"]["submitted_documents"] == 1
    exclusive = service.compute(
        docs.manager,
        company_id=company_id,
        date_from="2000-01-01T00:00:00+00:00",
        date_to=submitted_at,
    )
    assert exclusive["counts"]["submitted_documents"] == 0
    assert exclusive["counts"]["documents_in_scope"] == 1

    # 窗口之外无提交：比率分母为 0 显示 "—"，不伪造 0%
    past = service.compute(
        docs.manager,
        company_id=company_id,
        date_from="2020-01-01T00:00:00+00:00",
        date_to="2020-02-01T00:00:00+00:00",
    )
    assert past["counts"]["submitted_documents"] == 0
    assert past["counts"]["straight_through_documents"] == 0
    assert past["counts"]["exception_documents"] == 0
    assert past["counts"]["documents_in_scope"] == 1
    assert past["metrics"]["straight_through_rate"]["denominator"] == 0
    assert past["metrics"]["straight_through_rate"]["value"] is None
    assert past["metrics"]["straight_through_rate"]["display"] == "—"
    assert past["metrics"]["exception_rate"]["value"] is None
    assert past["metrics"]["exception_rate"]["display"] == "—"
    assert past["metrics"]["manual_minutes"]["value"] == 0.0
    assert past["metrics"]["manual_minutes"]["document_count"] == 0
    assert [group["submitted_count"] for group in past["by_document_type"]] == [0]
    assert [group["submitted_count"] for group in past["by_period"]] == [0]

    with pytest.raises(AccountingError) as bad_from:
        service.compute(docs.manager, company_id=company_id, date_from="not-a-date")
    assert bad_from.value.status == 422
    with pytest.raises(AccountingError) as bad_to:
        service.compute(docs.manager, company_id=company_id, date_to="2026-13-45")
    assert bad_to.value.status == 422
    with pytest.raises(AccountingError) as reversed_window:
        service.compute(
            docs.manager,
            company_id=company_id,
            date_from="2026-12-10T00:00:00+00:00",
            date_to="2026-12-01T00:00:00+00:00",
        )
    assert reversed_window.value.status == 422


def test_telemetry_failure_never_blocks_business_and_unknown_events_are_ignored(
    docs, monkeypatch
):
    company_id = _company_id(docs)
    documents_service = __import__(
        "app.documents.service", fromlist=["record_metric_event"]
    )
    pool_service = __import__(
        "app.exception_pool.service", fromlist=["record_metric_event"]
    )

    def broken_telemetry(*args, **kwargs):
        raise RuntimeError("合成埋点写入失败")

    # 埋点失败：单据提交仍成功并落真实单据事件，只是缺少观测记录
    monkeypatch.setattr(documents_service, "record_metric_event", broken_telemetry)
    created = docs.service.create(
        docs.creator,
        docs.book["id"],
        DocumentCreate(
            document_type="income_confirmation",
            document_date="2026-10-15",
            summary="埋点失败单据",
            counterparty="合成客户",
            lines=_balanced_lines(),
        ),
    )
    submitted = docs.service.submit(
        docs.creator,
        docs.book["id"],
        created["id"],
        DocumentSubmit(expected_version=created["version"]),
    )
    assert submitted["status"] == "submitted"
    with docs.db.transaction(actor=docs.manager) as conn:
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM automation_metric_events WHERE object_id = ?",
                (created["id"],),
            ).fetchone()[0]
            == 0
        )

    # 异常池埋点失败：人工登记仍成功
    monkeypatch.setattr(pool_service, "record_metric_event", broken_telemetry)
    pool = ExceptionPoolService(docs.db, intelligence=_StubIntelligence([]))
    item = pool.create_manual(
        docs.manager,
        PoolManualCreate(
            company_id=company_id,
            title="埋点失败不影响人工登记",
            category="other",
            detail="合成人工异常",
        ),
    )
    assert item["status"] == "open"
    assert not hasattr(pool, "close")

    # 指标从单据事件/异常池事实重算，不依赖埋点是否写入
    report = AutomationMetricsService(docs.db).compute(docs.manager, company_id=company_id)
    assert report["counts"]["submitted_documents"] == 1
    assert report["metrics"]["pending_count"]["value"] == 2
    assert report["metrics"]["pending_count"]["components"] == {
        "pool_open": 1,
        "documents_awaiting_review": 1,
        "voucher_requests_pending": 0,
        "voucher_requests_approved_unposted": 0,
    }
    assert "document_submitted" not in report["telemetry"]["by_type"]
    assert "pool_item_collected" not in report["telemetry"]["by_type"]
    assert report["telemetry"]["event_count"] == 0

    # 未知事件类型被忽略且不抛出异常
    assert "document_submitted" in METRIC_EVENT_TYPES
    assert "pool_item_resolved" in METRIC_EVENT_TYPES
    recorded = record_metric_event(
        docs.db,
        docs.manager,
        event_type="unknown_event_type",
        object_type="document",
        object_id="x",
        firm_id=docs.manager.firm_id,
        company_id=company_id,
    )
    assert recorded is False
    with docs.db.transaction(actor=docs.manager) as conn:
        assert conn.execute("SELECT COUNT(*) FROM automation_metric_events").fetchone()[0] == 0


def test_http_exception_pool_and_metrics_routes(tmp_path):
    app = create_app(
        tmp_path / "b8-b9-pool.db",
        seed=True,
        attachment_root=tmp_path / "originals",
    )
    document_payload = {
        "document_type": "income_confirmation",
        "document_date": "2026-10-15",
        "summary": "HTTP 异常池来源单据",
        "counterparty": "合成客户",
        "lines": [
            {"summary": "应收账款", "account_code": "1122", "amount": "100.00"},
            {"summary": "主营收入", "account_code": "6001", "amount": "100.00"},
        ],
    }
    with _http_client(app) as client:
        accountant = _http_auth(client, "accountant")
        finance = _http_auth(client, "finance")
        employee = _http_auth(client, "employee")
        books = client.get("/api/workbench", headers=accountant).json()["books"]
        book_id = books[0]["id"]
        company_id = books[0]["company_id"]
        document = client.post(
            f"/api/books/{book_id}/documents", headers=accountant, json=document_payload
        )
        assert document.status_code == 201, document.text
        document = document.json()
        submitted = client.post(
            f"/api/books/{book_id}/documents/{document['id']}/submit",
            headers=accountant,
            json={"expected_version": document["version"]},
        )
        assert submitted.status_code == 200, submitted.text
        assert submitted.json()["status"] == "submitted"
        exception = client.post(
            f"/api/books/{book_id}/documents/{document['id']}/exceptions",
            headers=accountant,
            json={"category": "amount_mismatch", "reason": "合成 HTTP 异常"},
        )
        assert exception.status_code == 201, exception.text
        assert exception.json()["exceptions"][0]["category"] == "amount_mismatch"

        synced = client.post(
            f"/api/exception-pool/sync?company_id={company_id}", headers=accountant
        )
        assert synced.status_code == 200, synced.text
        assert synced.json()["items_created"] >= 1
        assert synced.json()["warnings"] == []
        repeated = client.post(
            f"/api/exception-pool/sync?company_id={company_id}", headers=accountant
        )
        assert repeated.status_code == 200
        assert repeated.json()["items_created"] == 0

        listing = client.get(
            f"/api/exception-pool?company_id={company_id}&status=open", headers=accountant
        )
        assert listing.status_code == 200, listing.text
        listing = listing.json()
        assert listing["total"] >= 1
        item = next(
            entry for entry in listing["items"] if entry["source_type"] == "document"
        )
        detail = client.get(
            f"/api/exception-pool/items/{item['id']}", headers=accountant
        )
        assert detail.status_code == 200, detail.text
        detail = detail.json()
        assert detail["traces"][0]["trace_type"] == "document"
        assert detail["traces"][0]["document"]["id"] == document["id"]
        assert detail["permissions"]["can_manage"] is True

        assignees = client.get(
            f"/api/exception-pool/assignees?company_id={company_id}", headers=accountant
        )
        assert assignees.status_code == 200
        candidate_ids = {entry["user_id"] for entry in assignees.json()["assignees"]}
        assert "local-business-finance" in candidate_ids

        # 企业员工无管理权限：人工登记被拒
        denied = client.post(
            "/api/exception-pool/items",
            headers=employee,
            json={
                "company_id": company_id,
                "title": "员工越权登记",
                "category": "other",
                "detail": "不应创建",
            },
        )
        assert denied.status_code in (403, 404)

        created = client.post(
            "/api/exception-pool/items",
            headers=accountant,
            json={
                "company_id": company_id,
                "title": "HTTP 人工异常",
                "category": "other",
                "detail": "合成 HTTP 人工登记",
                "idempotency_key": "http-manual-key-0001",
            },
        )
        assert created.status_code == 201, created.text
        created = created.json()
        item_id = created["id"]
        assigned = client.post(
            f"/api/exception-pool/items/{item_id}/assign",
            headers=accountant,
            json={"expected_version": 1, "assignee_id": "local-business-finance"},
        )
        assert assigned.status_code == 200, assigned.text
        assert assigned.json()["assignee_id"] == "local-business-finance"
        version = assigned.json()["version"]

        claimed = client.post(
            f"/api/exception-pool/items/{item_id}/claim",
            headers=finance,
            json={"expected_version": version, "note": "合成 HTTP 认领"},
        )
        assert claimed.status_code == 200, claimed.text
        assert claimed.json()["status"] == "acknowledged"
        version = claimed.json()["version"]

        started = client.post(
            f"/api/exception-pool/items/{item_id}/start",
            headers=finance,
            json={"expected_version": version},
        )
        assert started.status_code == 200, started.text
        assert started.json()["status"] == "in_progress"
        version = started.json()["version"]

        commented = client.post(
            f"/api/exception-pool/items/{item_id}/comments",
            headers=finance,
            json={"expected_version": version, "note": "合成 HTTP 备注"},
        )
        assert commented.status_code == 200, commented.text
        version = commented.json()["version"]

        resolved = client.post(
            f"/api/exception-pool/items/{item_id}/resolve",
            headers=finance,
            json={
                "expected_version": version,
                "resolution_code": "fixed",
                "resolution_note": "合成 HTTP 处理完成",
            },
        )
        assert resolved.status_code == 200, resolved.text
        assert resolved.json()["status"] == "resolved"
        version = resolved.json()["version"]

        reopened = client.post(
            f"/api/exception-pool/items/{item_id}/reopen",
            headers=accountant,
            json={"expected_version": version, "note": "合成 HTTP 重新打开"},
        )
        assert reopened.status_code == 200, reopened.text
        assert reopened.json()["status"] == "open"
        assert [entry["action"] for entry in reopened.json()["events"]] == [
            "collected",
            "assigned",
            "claimed",
            "started",
            "commented",
            "resolved",
            "reopened",
        ]

        metrics = client.get(
            f"/api/automation-metrics?company_id={company_id}", headers=accountant
        )
        assert metrics.status_code == 200, metrics.text
        metrics = metrics.json()
        for key in (
            "window",
            "metrics",
            "counts",
            "by_document_type",
            "by_period",
            "definitions",
            "telemetry",
        ):
            assert key in metrics
        assert metrics["window"]["timezone"] == "Asia/Shanghai"
        assert set(metrics["metrics"]) >= {
            "straight_through_rate",
            "exception_rate",
            "manual_minutes",
            "pending_count",
            "overdue_count",
        }
        assert metrics["counts"]["submitted_documents"] >= 1
        assert metrics["telemetry"]["event_count"] >= 1

        bad_window = client.get(
            f"/api/automation-metrics?company_id={company_id}&from=not-a-date",
            headers=accountant,
        )
        assert bad_window.status_code == 422


def test_explicit_cross_source_merge_keeps_sources_traces_events_and_audit(docs):
    """不同来源的重复异常由管理人显式合并：目标保留全部来源/追溯，被合并项保留
    自身历史且不删证据、不改原业务状态，合并链不可篡改、未处理异常不自动关闭。"""
    company_id = _company_id(docs)
    _join_company(docs, docs.editor, "finance")
    _join_company(docs, docs.creator, "employee")

    # 两种不同来源（单据异常记录 + 人工登记）默认各自成项，不按来源前缀猜测同一性
    document = _approved_document(docs, summary="跨来源合并单据")
    docs.service.add_exception(
        docs.creator,
        docs.book["id"],
        document["id"],
        DocumentExceptionCreate(category="amount_mismatch", reason="合成跨来源异常"),
    )
    pool = ExceptionPoolService(docs.db, intelligence=_StubIntelligence([]))
    synced = pool.sync(docs.editor, company_id=company_id)
    assert synced["warnings"] == []
    document_item = next(
        entry
        for entry in pool.list(docs.editor, company_id=company_id)["items"]
        if entry["source_type"] == "document"
    )
    manual_item = pool.create_manual(
        docs.editor,
        PoolManualCreate(
            company_id=company_id,
            title="人工异常：同一事项重复登记",
            category="amount_mismatch",
            source_ref="线下登记",
            detail="与单据异常为同一事项",
            idempotency_key="b8-merge-manual-0001",
        ),
    )
    assert manual_item["source_type"] == "manual"
    assert manual_item["id"] != document_item["id"]
    assert pool.list(docs.editor, company_id=company_id)["total"] == 2

    # 非管理人不能合并；自身合并 422；目标/被合并项版本过期 409
    with pytest.raises(AccountingError) as denied:
        pool.merge(
            docs.creator,
            document_item["id"],
            PoolMerge(
                expected_version=document_item["version"],
                duplicate_item_id=manual_item["id"],
                duplicate_version=manual_item["version"],
                note="合成越权合并",
            ),
        )
    assert denied.value.status == 403
    with pytest.raises(AccountingError) as self_merge:
        pool.merge(
            docs.editor,
            document_item["id"],
            PoolMerge(
                expected_version=document_item["version"],
                duplicate_item_id=document_item["id"],
                duplicate_version=document_item["version"],
                note="合成自合并",
            ),
        )
    assert self_merge.value.status == 422
    with pytest.raises(AccountingError) as stale_target:
        pool.merge(
            docs.editor,
            document_item["id"],
            PoolMerge(
                expected_version=document_item["version"] + 5,
                duplicate_item_id=manual_item["id"],
                duplicate_version=manual_item["version"],
                note="合成过期版本",
            ),
        )
    assert stale_target.value.status == 409
    with pytest.raises(AccountingError) as stale_duplicate:
        pool.merge(
            docs.editor,
            document_item["id"],
            PoolMerge(
                expected_version=document_item["version"],
                duplicate_item_id=manual_item["id"],
                duplicate_version=manual_item["version"] + 5,
                note="合成过期版本",
            ),
        )
    assert stale_duplicate.value.status == 409

    merged = pool.merge(
        docs.editor,
        document_item["id"],
        PoolMerge(
            expected_version=document_item["version"],
            duplicate_item_id=manual_item["id"],
            duplicate_version=manual_item["version"],
            note="与单据异常为同一事项",
        ),
    )
    # 目标状态不变（未处理异常不因合并被自动关闭），版本与审计递增
    assert merged["id"] == document_item["id"]
    assert merged["status"] == "open"
    assert merged["version"] == document_item["version"] + 1
    assert merged["permissions"]["can_merge"] is True
    assert [entry["action"] for entry in merged["events"]] == ["collected", "merged"]
    merge_event = merged["events"][-1]
    assert merge_event["payload"]["merge_kind"] == "duplicate_item"
    assert merge_event["payload"]["merged_item_id"] == manual_item["id"]
    assert merge_event["payload"]["merged_source_type"] == "manual"
    # 目标同时保留自身来源与合并进来的来源，各自追溯可选
    assert len(merged["sources"]) == 2
    assert {entry["source_type"] for entry in merged["sources"]} == {"document", "manual"}
    own_source = next(entry for entry in merged["sources"] if entry["source_type"] == "document")
    merged_source = next(entry for entry in merged["sources"] if entry["source_type"] == "manual")
    assert own_source["merged_from_item_id"] is None
    assert own_source["item_id"] == document_item["id"]
    assert merged_source["item_id"] == manual_item["id"]
    assert merged_source["merged_from_item_id"] == manual_item["id"]
    assert len(merged["traces"]) == 2
    doc_trace = next(entry for entry in merged["traces"] if entry["trace_type"] == "document")
    manual_trace = next(entry for entry in merged["traces"] if entry["trace_type"] == "manual")
    assert doc_trace["document"]["id"] == document["id"]
    assert manual_trace["merged_from_item_id"] == manual_item["id"]
    assert manual_trace["source_ref"] == "线下登记"
    assert len(merged["merged_items"]) == 1
    snapshot = merged["merged_items"][0]
    assert snapshot["id"] == manual_item["id"]
    assert snapshot["status"] == "resolved"
    assert snapshot["resolution_code"] == "duplicate"
    assert snapshot["merged_into"] == document_item["id"]
    assert [entry["source_type"] for entry in snapshot["sources"]] == ["manual"]
    assert snapshot["traces"][0]["trace_type"] == "manual"
    assert [entry["action"] for entry in snapshot["events"]] == ["collected", "merged"]

    # 被合并项保留自身来源/事件/追溯并指向目标；不可单独重开、不可再次合并或作目标
    duplicate_detail = pool.get(docs.editor, manual_item["id"])
    assert duplicate_detail["status"] == "resolved"
    assert duplicate_detail["resolution_code"] == "duplicate"
    assert duplicate_detail["resolution_note"] == "与单据异常为同一事项"
    assert duplicate_detail["merged_into"] == document_item["id"]
    assert duplicate_detail["merged_at"]
    assert duplicate_detail["merged_by"] == docs.editor.user_id
    assert duplicate_detail["merged_target"]["id"] == document_item["id"]
    assert [entry["source_type"] for entry in duplicate_detail["sources"]] == ["manual"]
    assert duplicate_detail["traces"][0]["trace_type"] == "manual"
    assert [entry["action"] for entry in duplicate_detail["events"]] == ["collected", "merged"]
    assert duplicate_detail["events"][-1]["payload"]["merge_kind"] == "merged_into"
    assert duplicate_detail["events"][-1]["payload"]["merged_into"] == document_item["id"]
    assert duplicate_detail["permissions"]["can_merge"] is False
    assert duplicate_detail["permissions"]["can_reopen"] is False
    with pytest.raises(AccountingError) as reopen_denied:
        pool.reopen(
            docs.editor,
            manual_item["id"],
            PoolReopen(expected_version=duplicate_detail["version"], note="合成单独重开"),
        )
    assert reopen_denied.value.status == 409
    with pytest.raises(AccountingError) as merge_again:
        pool.merge(
            docs.editor,
            document_item["id"],
            PoolMerge(
                expected_version=merged["version"],
                duplicate_item_id=manual_item["id"],
                duplicate_version=duplicate_detail["version"],
                note="合成重复合并",
            ),
        )
    assert merge_again.value.status == 409
    with pytest.raises(AccountingError) as merged_as_target:
        pool.merge(
            docs.editor,
            manual_item["id"],
            PoolMerge(
                expected_version=duplicate_detail["version"],
                duplicate_item_id=document_item["id"],
                duplicate_version=merged["version"],
                note="合成以已合并项为目标",
            ),
        )
    assert merged_as_target.value.status == 409

    # 证据不删除、不搬迁：来源仍挂在各自原项，事件只增，原单据与异常记录未变
    with docs.db.transaction(actor=docs.manager) as conn:
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM exception_pool_items WHERE id IN (?, ?)",
                (document_item["id"], manual_item["id"]),
            ).fetchone()[0]
            == 2
        )
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM exception_pool_sources WHERE item_id = ?",
                (manual_item["id"],),
            ).fetchone()[0]
            == 1
        )
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM exception_pool_sources WHERE item_id = ?",
                (document_item["id"],),
            ).fetchone()[0]
            == 1
        )
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM exception_pool_events WHERE item_id = ?",
                (manual_item["id"],),
            ).fetchone()[0]
            == 2
        )
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM exception_pool_events WHERE item_id = ?",
                (document_item["id"],),
            ).fetchone()[0]
            == 2
        )
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM document_exception_records WHERE document_id = ?",
                (document["id"],),
            ).fetchone()[0]
            == 1
        )
        assert (
            conn.execute(
                "SELECT status FROM accounting_documents WHERE id = ?",
                (document["id"],),
            ).fetchone()[0]
            == "approved"
        )
    # 合并链不可篡改：清空/改写 merged_into 被数据库守卫拒绝
    with pytest.raises(sqlite3.IntegrityError):
        with docs.db.transaction(
            write=True, actor=docs.manager, company_id=company_id, write_scope="company"
        ) as conn:
            conn.execute(
                "UPDATE exception_pool_items SET merged_into = NULL WHERE id = ?",
                (manual_item["id"],),
            )
    with pytest.raises(sqlite3.IntegrityError):
        with docs.db.transaction(
            write=True, actor=docs.manager, company_id=company_id, write_scope="company"
        ) as conn:
            conn.execute(
                "UPDATE exception_pool_items SET status = 'open', resolved_at = NULL "
                "WHERE id = ?",
                (manual_item["id"],),
            )
    # 列表计数：1 个待处理目标 + 1 个已解决（合并）项；待处理量只计未解决
    listing = pool.list(docs.editor, company_id=company_id)
    assert listing["total"] == 2
    assert listing["counts"]["open"] == 1
    assert listing["counts"]["by_status"]["resolved"] == 1
    metrics = AutomationMetricsService(docs.db).compute(docs.editor, company_id=company_id)
    assert metrics["metrics"]["pending_count"]["components"]["pool_open"] == 1


def test_http_merge_duplicate_exception_items_across_sources(tmp_path):
    app = create_app(
        tmp_path / "b8-b9-merge.db",
        seed=True,
        attachment_root=tmp_path / "originals",
    )
    document_payload = {
        "document_type": "income_confirmation",
        "document_date": "2026-10-15",
        "summary": "HTTP 跨来源合并单据",
        "counterparty": "合成客户",
        "lines": [
            {"summary": "应收账款", "account_code": "1122", "amount": "100.00"},
            {"summary": "主营收入", "account_code": "6001", "amount": "100.00"},
        ],
    }
    with _http_client(app) as client:
        accountant = _http_auth(client, "accountant")
        employee = _http_auth(client, "employee")
        books = client.get("/api/workbench", headers=accountant).json()["books"]
        book_id = books[0]["id"]
        company_id = books[0]["company_id"]
        document = client.post(
            f"/api/books/{book_id}/documents", headers=accountant, json=document_payload
        )
        assert document.status_code == 201, document.text
        document = document.json()
        submitted = client.post(
            f"/api/books/{book_id}/documents/{document['id']}/submit",
            headers=accountant,
            json={"expected_version": document["version"]},
        )
        assert submitted.status_code == 200, submitted.text
        exception = client.post(
            f"/api/books/{book_id}/documents/{document['id']}/exceptions",
            headers=accountant,
            json={"category": "amount_mismatch", "reason": "合成 HTTP 跨来源异常"},
        )
        assert exception.status_code == 201, exception.text

        synced = client.post(
            f"/api/exception-pool/sync?company_id={company_id}", headers=accountant
        )
        assert synced.status_code == 200, synced.text
        assert synced.json()["warnings"] == []
        listing = client.get(
            "/api/exception-pool?company_id=" + company_id, headers=accountant
        )
        assert listing.status_code == 200, listing.text
        document_item = next(
            entry for entry in listing.json()["items"] if entry["source_type"] == "document"
        )
        manual_response = client.post(
            "/api/exception-pool/items",
            headers=accountant,
            json={
                "company_id": company_id,
                "title": "HTTP 人工重复异常",
                "category": "amount_mismatch",
                "source_ref": "线下登记",
                "detail": "合成 HTTP 跨来源重复登记",
                "idempotency_key": "http-merge-manual-0001",
            },
        )
        assert manual_response.status_code == 201, manual_response.text
        manual = manual_response.json()
        assert manual["source_type"] == "manual"
        assert manual["id"] != document_item["id"]
        detail = client.get(
            f"/api/exception-pool/items/{document_item['id']}", headers=accountant
        )
        assert detail.status_code == 200, detail.text
        assert detail.json()["permissions"]["can_merge"] is True
        merge_body = {
            "expected_version": detail.json()["version"],
            "duplicate_item_id": manual["id"],
            "duplicate_version": manual["version"],
            "note": "与单据异常为同一事项",
        }
        denied = client.post(
            f"/api/exception-pool/items/{document_item['id']}/merge",
            headers=employee,
            json=merge_body,
        )
        assert denied.status_code in (403, 404)
        merged = client.post(
            f"/api/exception-pool/items/{document_item['id']}/merge",
            headers=accountant,
            json=merge_body,
        )
        assert merged.status_code == 200, merged.text
        merged = merged.json()
        assert merged["id"] == document_item["id"]
        assert merged["status"] == "open"
        assert merged["version"] == document_item["version"] + 1
        assert [entry["source_type"] for entry in merged["sources"]].count("manual") == 1
        assert {entry["source_type"] for entry in merged["sources"]} == {"document", "manual"}
        assert [entry["trace_type"] for entry in merged["traces"]].count("manual") == 1
        assert {entry["trace_type"] for entry in merged["traces"]} == {"document", "manual"}
        assert len(merged["merged_items"]) == 1
        assert merged["merged_items"][0]["id"] == manual["id"]
        assert [entry["action"] for entry in merged["events"]] == ["collected", "merged"]
        assert merged["events"][-1]["payload"]["merged_item_id"] == manual["id"]

        duplicate = client.get(
            f"/api/exception-pool/items/{manual['id']}", headers=accountant
        )
        assert duplicate.status_code == 200, duplicate.text
        duplicate = duplicate.json()
        assert duplicate["status"] == "resolved"
        assert duplicate["resolution_code"] == "duplicate"
        assert duplicate["resolution_note"] == "与单据异常为同一事项"
        assert duplicate["merged_into"] == document_item["id"]
        assert duplicate["merged_target"]["id"] == document_item["id"]
        assert [entry["source_type"] for entry in duplicate["sources"]] == ["manual"]
        assert duplicate["traces"][0]["trace_type"] == "manual"
        assert [entry["action"] for entry in duplicate["events"]] == ["collected", "merged"]
        assert duplicate["events"][-1]["payload"]["merged_into"] == document_item["id"]
        assert duplicate["permissions"]["can_merge"] is False

        again = client.post(
            f"/api/exception-pool/items/{document_item['id']}/merge",
            headers=accountant,
            json={
                "expected_version": merged["version"],
                "duplicate_item_id": manual["id"],
                "duplicate_version": duplicate["version"],
                "note": "合成重复合并",
            },
        )
        assert again.status_code == 409
        after = client.get(
            "/api/exception-pool?company_id=" + company_id, headers=accountant
        )
        assert after.status_code == 200
        after = after.json()
        assert after["total"] == 2
        assert after["counts"]["open"] == 1
        assert after["counts"]["by_status"]["resolved"] == 1
        metrics = client.get(
            f"/api/automation-metrics?company_id={company_id}", headers=accountant
        )
        assert metrics.status_code == 200, metrics.text
        assert (
            metrics.json()["metrics"]["pending_count"]["components"]["pool_open"]
            == after["counts"]["open"]
        )
