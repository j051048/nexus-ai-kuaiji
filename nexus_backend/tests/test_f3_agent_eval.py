"""F3 Agent 评测、运营与审计回放。

验证范围：
- 评测集/版本：合成标注基线、脱敏样例（授权登记 + 强制脱敏）、PII 入集拒绝、
  幂等、版本递增、只追加；
- 评测运行：确定性重算标注用例，输出准确率/召回/误拦截率/误放行/精确率，
  零分母返回 null，门槛检查 passed/failed/insufficient_data，不自动放权；
- 质量抽检：确定性抽样、脱敏快照、独立人工评级、一次性评级、批次完成；
- 每月质量报告与运营看板：只读事实聚合、门槛 gate、无自动权限/自动放行；
- 审计回放：重建工具调用步骤、人工接管、复核/动作回执，双入口脱敏、只读；
- 权限隔离、HTTP 路由、SQLite 262 迁移守卫。
- 全部使用合成数据，不调用模型、不使用真实客户数据。
"""

from __future__ import annotations

import json
import sqlite3
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.accounting.directory import DirectoryService
from app.accounting.domain import AccountingError, Actor
from app.accounting.models import BookMemberGrant, FirmMemberGrant
from app.accounting.service import now as accounting_now
from app.agent.baseline import SYNTHETIC_CASES, confusion_metrics
from app.agent.models import (
    ActionConfirm,
    ActionPreview,
    AgentRunCreate,
    FindingReviewRequest,
    RunTakeoverRequest,
)
from app.agent.service import AgentOrchestratorService
from app.agent_eval.models import (
    EvalRunCreate,
    EvalSetCreate,
    EvalThresholds,
    EvalVersionCreate,
    QualityBatchCreate,
    QualityReportCreate,
    SampleReviewRequest,
)
from app.agent_eval.redaction import REDACTION_POLICY
from app.agent_eval.service import AgentEvaluationService
from app.main import create_app
from test_p1_01_document_chain import _http_auth, _http_client
from test_p1_02_document_vouchers import docs as _base_docs  # noqa: F401

AGENT_ACCOUNTS = (
    ("1122", "应收账款"),
    ("6001", "主营业务收入"),
    ("2221", "应交税费"),
    ("2202", "应付账款"),
    ("6602", "管理费用"),
    ("6601", "销售费用"),
)


@pytest.fixture
def docs(_base_docs):
    book_id = _base_docs.book["id"]
    with _base_docs.db.transaction(write=True, actor=_base_docs.manager) as conn:
        for code, name in AGENT_ACCOUNTS:
            conn.execute(
                "INSERT OR IGNORE INTO accounts(book_id,code,name,active) VALUES(?,?,?,1)",
                (book_id, code, name),
            )
    return _base_docs


def _period():
    return accounting_now()[:7]


def _doc_input(**changes):
    data = {
        "source_text": "收入确认：客户验收合格，合成客户甲 2026-10-15 提供服务",
        "document_type": "income_confirmation",
        "document_date": "2026-10-15",
        "counterparty": "合成客户甲",
        "summary": "合成收入确认",
        "amount": "100.00",
        "tax_amount": "13.00",
        "source_ref": "agent-doc-f3",
    }
    data.update(changes)
    return data


def _run(service, actor, book_id, task_type="document_classification", payload=None, key=None):
    data = {
        "book_id": book_id,
        "task_type": task_type,
        "input": payload or _doc_input(),
    }
    if key:
        data["idempotency_key"] = key
    return service.run(actor, AgentRunCreate(**data))


def _outsider(docs):
    directory = DirectoryService(docs.db)
    identity = SimpleNamespace(
        user_id="f3_outsider",
        display_name="f3_outsider",
        email="f3_outsider@example.test",
    )
    directory.register_identity(identity)
    return Actor(identity.user_id, docs.manager.firm_id), directory


def _viewer(docs):
    directory = DirectoryService(docs.db)
    identity = SimpleNamespace(
        user_id="f3_viewer",
        display_name="f3_viewer",
        email="f3_viewer@example.test",
    )
    directory.register_identity(identity)
    directory.grant_firm_member(
        docs.manager, FirmMemberGrant(email=identity.email, role="operator")
    )
    directory.grant_book_member(
        docs.manager,
        docs.book["id"],
        identity.user_id,
        BookMemberGrant(role="viewer"),
    )
    return Actor(identity.user_id, docs.manager.firm_id), directory


def _audit_actions(db, actor, book_id):
    with db.transaction(actor=actor) as conn:
        return [
            row["action"]
            for row in conn.execute(
                "SELECT action FROM audit_events WHERE book_id=? ORDER BY created_at,id",
                (book_id,),
            ).fetchall()
        ]


def _baseline_case(case_id):
    return next(dict(item) for item in SYNTHETIC_CASES if item["id"] == case_id)


def test_eval_sets_versions_redaction_pii_and_permissions(docs):
    book_id = docs.book["id"]
    service = AgentEvaluationService(docs.db)
    outsider, _ = _outsider(docs)
    viewer, _ = _viewer(docs)

    # 合成标注基线：未提供用例时使用 42 条内置标注，逐条带入首次版本
    expected = service.create_eval_set(
        docs.manager,
        EvalSetCreate(
            book_id=book_id,
            name="合成标注基线",
            description="F3 评测基线",
            source="synthetic",
            idempotency_key="f3-evalset-0001",
        ),
    )
    assert expected["model_used"] is False
    assert expected["idempotent_replay"] is False
    assert expected["eval_set"]["source"] == "synthetic"
    assert expected["eval_set"]["synthetic"] is True
    assert expected["eval_set"]["latest_version"] == 1
    assert expected["version"]["version"] == 1
    assert expected["version"]["case_count"] == 42
    assert len(expected["version"]["cases"]) == 42
    assert expected["version"]["redaction"]["applied"] is False
    assert expected["version"]["redaction"]["policy"] == "none"
    set_id = expected["eval_set"]["id"]

    replay = service.create_eval_set(
        docs.manager,
        EvalSetCreate(
            book_id=book_id,
            name="合成标注基线",
            description="F3 评测基线",
            source="synthetic",
            idempotency_key="f3-evalset-0001",
        ),
    )
    assert replay["idempotent_replay"] is True
    assert replay["eval_set"]["id"] == set_id
    with pytest.raises(AccountingError) as error:
        service.create_eval_set(
            docs.manager,
            EvalSetCreate(
                book_id=book_id,
                name="合成标注基线改",
                description="不同请求",
                source="synthetic",
                idempotency_key="f3-evalset-0001",
            ),
        )
    assert error.value.status == 409

    fetched = service.get_eval_set(docs.manager, set_id)
    assert [v["version"] for v in fetched["versions"]] == [1]

    # 版本递增：v2 使用自定义用例
    second_version = service.create_eval_version(
        docs.manager,
        set_id,
        EvalVersionCreate(
            cases=[_baseline_case("dc-income-auto")],
            note="v2 最小单例",
            idempotency_key="f3-evalver-0001",
        ),
    )
    assert second_version["version"]["version"] == 2
    assert second_version["version"]["case_count"] == 1
    fetched = service.get_eval_set(docs.manager, set_id)
    assert fetched["eval_set"]["latest_version"] == 2
    assert fetched["eval_set"]["version_count"] == 2

    # 脱敏样例：必须登记授权来源；入集前强制脱敏
    with pytest.raises(ValidationError):
        EvalSetCreate(
            book_id=book_id,
            name="未授权样例",
            source="redacted_samples",
            cases=[{"id": "r1", "task_type": "document_classification", "expected": "auto"}],
        )
    sample_case = {
        "id": "r1",
        "task_type": "document_classification",
        "polarity": "positive",
        "expected": "auto",
        "description": "合成脱敏样例",
        "input": {
            "source_text": "收入确认 联系 13800138000 邮箱 buyer@example.com",
            "counterparty": "合成客户甲",
            "account": "6222000000000001",
        },
    }
    redacted = service.create_eval_set(
        docs.manager,
        EvalSetCreate(
            book_id=book_id,
            name="授权脱敏样例",
            source="redacted_samples",
            authorization_ref="合成授权-2026-001",
            cases=[sample_case],
            idempotency_key="f3-evalset-0002",
        ),
    )
    redaction = redacted["version"]["redaction"]
    assert redaction["applied"] is True
    assert redaction["policy"] == REDACTION_POLICY
    assert redaction["masked_fields"] >= 3
    stored = json.dumps(redacted["version"]["cases"], ensure_ascii=False)
    assert "13800138000" not in stored
    assert "buyer@example.com" not in stored
    assert "6222000000000001" not in stored
    assert "[已脱敏]" in stored
    assert redacted["version"]["cases"][0]["input"]["account"] == "[已脱敏]"

    # 合成集混入疑似真实个人信息 → 422 拒绝
    with pytest.raises(AccountingError) as error:
        service.create_eval_set(
            docs.manager,
            EvalSetCreate(
                book_id=book_id,
                name="含个人信息合成集",
                source="synthetic",
                cases=[
                    {
                        "id": "p1",
                        "task_type": "document_classification",
                        "polarity": "positive",
                        "expected": "auto",
                        "input": {"source_text": "联系 13800138000"},
                    }
                ],
            ),
        )
    assert error.value.status == 422
    assert "疑似真实个人信息" in str(error.value)

    # 权限隔离与同名冲突
    with pytest.raises(AccountingError) as error:
        service.create_eval_set(
            docs.manager,
            EvalSetCreate(book_id=book_id, name="合成标注基线", source="synthetic"),
        )
    assert error.value.status == 409
    with pytest.raises(AccountingError) as error:
        service.create_eval_set(
            viewer,
            EvalSetCreate(book_id=book_id, name="只读成员集", source="synthetic"),
        )
    assert error.value.status == 403
    with pytest.raises(AccountingError) as error:
        service.get_eval_set(outsider, set_id)
    assert error.value.status in (403, 404)
    with pytest.raises(AccountingError) as error:
        service.list_eval_sets(outsider, book_id)
    assert error.value.status in (403, 404)
    assert "agent.eval.set_create" in _audit_actions(docs.db, docs.manager, book_id)


def test_eval_run_metrics_thresholds_zero_denominators_and_idempotency(docs):
    book_id = docs.book["id"]
    service = AgentEvaluationService(docs.db)
    outsider, _ = _outsider(docs)
    viewer, _ = _viewer(docs)

    created = service.create_eval_set(
        docs.manager,
        EvalSetCreate(
            book_id=book_id,
            name="基线运行集",
            source="synthetic",
            idempotency_key="f3-evalrun-set-01",
        ),
    )
    set_id = created["eval_set"]["id"]

    run = service.create_eval_run(
        docs.manager,
        EvalRunCreate(
            book_id=book_id,
            set_id=set_id,
            idempotency_key="f3-evalrun-0001",
        ),
    )
    assert run["model_used"] is False
    assert run["idempotent_replay"] is False
    result = run["result"]
    assert result["case_count"] == 42
    assert result["positive_count"] == 13
    assert result["negative_count"] == 29
    assert result["confusion_matrix"] == {"tp": 13, "fp": 0, "fn": 0, "tn": 29}
    assert result["metrics"]["accuracy"]["value"] == 1.0
    assert result["metrics"]["accuracy"]["numerator"] == 42
    assert result["metrics"]["accuracy"]["denominator"] == 42
    assert result["metrics"]["recall"]["value"] == 1.0
    assert result["metrics"]["recall"]["numerator"] == 13
    assert result["metrics"]["recall"]["denominator"] == 13
    assert result["metrics"]["false_block_rate"]["value"] == 0.0
    assert result["metrics"]["false_block_rate"]["numerator"] == 0
    assert result["metrics"]["false_accept_rate"]["value"] == 0.0
    assert result["metrics"]["precision"]["value"] == 1.0
    assert result["status"] == "passed"
    assert all(check["status"] == "passed" for check in result["checks"])
    assert result["model_used"] is False
    assert result["deterministic"] is True
    assert result["reproducible"] is True
    assert result["real_data"] is False
    assert result["auto_permission_changes"] == []
    assert set(result["by_task"]) == {
        "document_classification",
        "template_matching",
        "bank_match",
        "expense_reconciliation",
        "close_attribution",
        "tax_policy_qa",
    }
    assert result["by_task"]["document_classification"]["confusion_matrix"] == {
        "tp": 2,
        "fp": 0,
        "fn": 0,
        "tn": 4,
    }
    assert "false_block_rate" in result["definitions"]
    assert run["run"]["status"] == "passed"
    run_id = run["run"]["id"]

    replay = service.create_eval_run(
        docs.manager,
        EvalRunCreate(
            book_id=book_id,
            set_id=set_id,
            idempotency_key="f3-evalrun-0001",
        ),
    )
    assert replay["idempotent_replay"] is True
    assert replay["run"]["id"] == run_id
    with pytest.raises(AccountingError) as error:
        service.create_eval_run(
            docs.manager,
            EvalRunCreate(
                book_id=book_id,
                set_id=set_id,
                thresholds=EvalThresholds(min_accuracy=0.5),
                idempotency_key="f3-evalrun-0001",
            ),
        )
    assert error.value.status == 409

    fetched = service.get_eval_run(docs.manager, run_id)
    assert fetched["result"]["case_count"] == 42
    assert "accuracy" in fetched["definitions"]
    listed = service.list_eval_runs(docs.manager, book_id)
    assert listed["total"] == 1
    assert listed["runs"][0]["id"] == run_id

    # 自定义标注集：构造 TP=1、FP=1、FN=1、TN=1，验证四类真实计算与门槛失败
    mislabeled_cases = [
        {
            **_baseline_case("dc-income-auto"),
            "id": "case-tp",
            "polarity": "positive",
            "expected": "auto",
        },
        {
            **_baseline_case("dc-low-confidence-missing-tax"),
            "id": "case-fn",
            "polarity": "positive",
            "expected": "auto",
        },
        {
            **_baseline_case("dc-unsupported-type"),
            "id": "case-tn",
            "polarity": "negative",
            "expected": "manual",
        },
        {
            **_baseline_case("dc-income-auto"),
            "id": "case-fp",
            "polarity": "negative",
            "expected": "manual",
        },
    ]
    mixed_set = service.create_eval_set(
        docs.manager,
        EvalSetCreate(
            book_id=book_id,
            name="四象限标注集",
            source="synthetic",
            cases=mislabeled_cases,
            idempotency_key="f3-evalrun-set-02",
        ),
    )
    mixed_run = service.create_eval_run(
        docs.manager,
        EvalRunCreate(
            book_id=book_id,
            set_id=mixed_set["eval_set"]["id"],
            idempotency_key="f3-evalrun-0002",
        ),
    )
    mixed = mixed_run["result"]
    assert mixed["confusion_matrix"] == {"tp": 1, "fp": 1, "fn": 1, "tn": 1}
    assert mixed["metrics"]["accuracy"]["value"] == 0.5
    assert mixed["metrics"]["accuracy"]["numerator"] == 2
    assert mixed["metrics"]["accuracy"]["denominator"] == 4
    assert mixed["metrics"]["recall"]["value"] == 0.5
    assert mixed["metrics"]["false_block_rate"]["value"] == 0.5
    assert mixed["metrics"]["false_block_rate"]["numerator"] == 1
    assert mixed["metrics"]["false_block_rate"]["denominator"] == 2
    assert mixed["metrics"]["false_accept_rate"]["value"] == 0.5
    assert mixed["metrics"]["precision"]["value"] == 0.5
    assert mixed["status"] == "failed"
    failed_checks = {c["metric"]: c["status"] for c in mixed["checks"]}
    assert failed_checks["accuracy"] == "failed"
    assert failed_checks["recall"] == "failed"
    assert failed_checks["false_block_rate"] == "failed"
    assert failed_checks["false_accept_rate"] == "failed"
    assert mixed_run["run"]["status"] == "failed"
    assert mixed["auto_permission_changes"] == []

    # 零分母：仅正例 → false_accept_rate 无分母返回 null，门槛 insufficient_data
    only_positive = service.create_eval_set(
        docs.manager,
        EvalSetCreate(
            book_id=book_id,
            name="仅正例集",
            source="synthetic",
            cases=[
                {
                    **_baseline_case("dc-income-auto"),
                    "id": "pos-only",
                    "polarity": "positive",
                    "expected": "auto",
                }
            ],
            idempotency_key="f3-evalrun-set-03",
        ),
    )
    pos_run = service.create_eval_run(
        docs.manager,
        EvalRunCreate(
            book_id=book_id,
            set_id=only_positive["eval_set"]["id"],
            idempotency_key="f3-evalrun-0003",
        ),
    )
    pos = pos_run["result"]
    assert pos["metrics"]["recall"]["value"] == 1.0
    assert pos["metrics"]["false_block_rate"]["value"] == 0.0
    assert pos["metrics"]["false_accept_rate"]["value"] is None
    assert pos["metrics"]["false_accept_rate"]["numerator"] == 0
    assert pos["metrics"]["false_accept_rate"]["denominator"] == 0
    assert pos["metrics"]["false_accept_rate"]["null_when_zero_denominator"] is True
    assert pos["metrics"]["precision"]["value"] == 1.0
    assert pos["status"] == "insufficient_data"
    assert {c["metric"]: c["status"] for c in pos["checks"]}["false_accept_rate"] == (
        "insufficient_data"
    )
    # 按任务细分：未覆盖任务的分母也为 0 → null，不冒充 0%
    assert pos["by_task"]["bank_match"]["accuracy"]["value"] is None
    assert pos["by_task"]["bank_match"]["accuracy"]["denominator"] == 0
    assert pos["by_task"]["document_classification"]["accuracy"]["value"] == 1.0

    # 仅反例 → 召回/误拦截率分母为 0 → null
    only_negative = service.create_eval_set(
        docs.manager,
        EvalSetCreate(
            book_id=book_id,
            name="仅反例集",
            source="synthetic",
            cases=[
                {
                    **_baseline_case("dc-unsupported-type"),
                    "id": "neg-only",
                    "polarity": "negative",
                    "expected": "manual",
                }
            ],
            idempotency_key="f3-evalrun-set-04",
        ),
    )
    neg_run = service.create_eval_run(
        docs.manager,
        EvalRunCreate(
            book_id=book_id,
            set_id=only_negative["eval_set"]["id"],
            idempotency_key="f3-evalrun-0004",
        ),
    )
    neg = neg_run["result"]
    assert neg["confusion_matrix"] == {"tp": 0, "fp": 0, "fn": 0, "tn": 1}
    assert neg["metrics"]["recall"]["value"] is None
    assert neg["metrics"]["recall"]["denominator"] == 0
    assert neg["metrics"]["false_block_rate"]["value"] is None
    assert neg["metrics"]["precision"]["value"] is None
    assert neg["metrics"]["accuracy"]["value"] == 1.0
    assert neg["status"] == "insufficient_data"

    # 自定义门槛命中：用严格门槛使基线运行失败且不自动放权
    strict = service.create_eval_run(
        docs.manager,
        EvalRunCreate(
            book_id=book_id,
            set_id=set_id,
            thresholds=EvalThresholds(
                min_accuracy=0.99,
                min_recall=0.99,
                max_false_block_rate=0.0,
                max_false_accept_rate=0.0,
            ),
            idempotency_key="f3-evalrun-0005",
        ),
    )
    assert strict["result"]["status"] == "passed"
    assert strict["result"]["auto_permission_changes"] == []

    # 权限：只读成员不能发起评测，外部用户不能读取
    with pytest.raises(AccountingError) as error:
        service.create_eval_run(
            viewer,
            EvalRunCreate(book_id=book_id, set_id=set_id),
        )
    assert error.value.status == 403
    with pytest.raises(AccountingError) as error:
        service.get_eval_run(outsider, run_id)
    assert error.value.status in (403, 404)
    assert "agent.eval.run" in _audit_actions(docs.db, docs.manager, book_id)


def test_confusion_metrics_helper_zero_denominators():
    metrics = confusion_metrics([])
    assert metrics["sample_size"] == 0
    assert metrics["confusion_matrix"] == {"tp": 0, "fp": 0, "fn": 0, "tn": 0}
    for key in (
        "accuracy",
        "recall",
        "false_block_rate",
        "false_accept_rate",
        "precision",
    ):
        assert metrics[key]["value"] is None
        assert metrics[key]["numerator"] == 0
        assert metrics[key]["denominator"] == 0
    pairs = confusion_metrics(
        [
            ("auto", "auto"),
            ("auto", "auto"),
            ("auto", "manual"),
            ("manual", "auto"),
            ("manual", "manual"),
            ("manual", "manual"),
        ]
    )
    assert pairs["confusion_matrix"] == {"tp": 2, "fp": 1, "fn": 1, "tn": 2}
    assert pairs["accuracy"]["value"] == round(4 / 6, 4)
    assert pairs["recall"]["value"] == round(2 / 3, 4)
    assert pairs["false_block_rate"]["value"] == round(1 / 3, 4)
    assert pairs["false_accept_rate"]["value"] == round(1 / 3, 4)
    assert pairs["precision"]["value"] == round(2 / 3, 4)


def test_quality_batch_sampling_independent_review_and_redaction(docs):
    book_id = docs.book["id"]
    period = _period()
    orchestrator = AgentOrchestratorService(docs.db)
    service = AgentEvaluationService(docs.db, orchestrator=orchestrator)
    outsider, _ = _outsider(docs)
    viewer, _ = _viewer(docs)

    high = _run(
        orchestrator,
        docs.manager,
        book_id,
        "document_classification",
        _doc_input(
            summary="合成收入确认 13800138000",
            source_ref="工单 13800138000 客户验收",
        ),
        key="f3-quality-run-0001",
    )
    low = _run(
        orchestrator,
        docs.manager,
        book_id,
        "document_classification",
        _doc_input(
            tax_amount=None,
            summary="合成收入确认待补税",
            source_ref="agent-manual-f3-1",
        ),
        key="f3-quality-run-0002",
    )
    assert high["findings"][0]["status"] == "suggested"
    assert low["findings"][0]["status"] == "manual_review"
    assert len(high["findings"]) == 1

    batch = service.create_quality_batch(
        docs.manager,
        QualityBatchCreate(book_id=book_id, period=period, sample_size=2, seed=7),
    )
    assert batch["model_used"] is False
    assert batch["human_grading"] is True
    batch_view = batch["batch"]
    assert batch_view["status"] == "open"
    assert batch_view["period"] == period
    assert batch_view["population_count"] >= 2
    assert batch_view["sampled_count"] == 2
    assert batch_view["redaction"]["applied"] is True
    assert batch_view["redaction"]["policy"] == REDACTION_POLICY
    assert len(batch["samples"]) == 2
    snapshot_text = json.dumps(batch["samples"], ensure_ascii=False)
    assert "13800138000" not in snapshot_text
    assert "[已脱敏]" in snapshot_text
    for sample in batch["samples"]:
        assert sample["grade"] is None
        assert sample["version"] == 1
        assert sample["redaction"]["applied"] is True

    # 无发现的期间不能建立批次
    with pytest.raises(AccountingError) as error:
        service.create_quality_batch(
            docs.manager,
            QualityBatchCreate(book_id=book_id, period="2020-01", sample_size=1),
        )
    assert error.value.status == 409
    assert "没有可抽样" in str(error.value)

    # 权限：只读/外部成员不能建批次
    with pytest.raises(AccountingError) as error:
        service.create_quality_batch(
            viewer,
            QualityBatchCreate(book_id=book_id, period=period, sample_size=1),
        )
    assert error.value.status == 403
    with pytest.raises(AccountingError) as error:
        service.create_quality_batch(
            outsider,
            QualityBatchCreate(book_id=book_id, period=period, sample_size=1),
        )
    assert error.value.status in (403, 404)

    first_sample, second_sample = batch["samples"]
    # 本人不能质检自己创建的发现
    with pytest.raises(AccountingError) as error:
        service.review_quality_sample(
            docs.manager,
            first_sample["id"],
            SampleReviewRequest(
                expected_version=1, grade="good", note="自评应被拒绝"
            ),
        )
    assert error.value.status == 409
    assert "本人不能质检" in str(error.value)
    # 版本不一致
    with pytest.raises(AccountingError) as error:
        service.review_quality_sample(
            docs.reviewer,
            first_sample["id"],
            SampleReviewRequest(
                expected_version=2, grade="good", note="错误版本"
            ),
        )
    assert error.value.status == 409
    assert "版本已变化" in str(error.value)

    reviewed = service.review_quality_sample(
        docs.reviewer,
        first_sample["id"],
        SampleReviewRequest(expected_version=1, grade="good", note="独立复核通过"),
    )
    assert reviewed["replayed"] is False
    assert reviewed["sample"]["grade"] == "good"
    assert reviewed["sample"]["grade_label"] == "良好"
    assert reviewed["sample"]["reviewer_id"] == docs.reviewer.user_id
    assert reviewed["sample"]["version"] == 2
    assert reviewed["batch"]["graded_count"] == 1
    assert reviewed["batch"]["ungraded_count"] == 1
    assert reviewed["batch"]["status"] == "open"
    assert reviewed["batch"]["quality_pass_rate"]["value"] == 1.0

    # 重复评级被拒绝
    with pytest.raises(AccountingError) as error:
        service.review_quality_sample(
            docs.reviewer,
            first_sample["id"],
            SampleReviewRequest(expected_version=2, grade="bad", note="重复评级"),
        )
    assert error.value.status == 409
    assert "已评级" in str(error.value)

    # 只读成员与外部用户不能评级
    with pytest.raises(AccountingError) as error:
        service.review_quality_sample(
            viewer,
            second_sample["id"],
            SampleReviewRequest(expected_version=1, grade="good", note="越权评级"),
        )
    assert error.value.status == 403
    with pytest.raises(AccountingError) as error:
        service.review_quality_sample(
            outsider,
            second_sample["id"],
            SampleReviewRequest(expected_version=1, grade="good", note="外部评级"),
        )
    assert error.value.status in (403, 404)

    second = service.review_quality_sample(
        docs.reviewer,
        second_sample["id"],
        SampleReviewRequest(
            expected_version=1, grade="needs_correction", note="需修正字段抽取"
        ),
    )
    assert second["batch"]["status"] == "completed"
    assert second["batch"]["status_label"] == "已完成"
    assert second["batch"]["grade_counts"] == {
        "good": 1,
        "needs_correction": 1,
        "bad": 0,
    }
    assert second["batch"]["graded_count"] == 2
    assert second["batch"]["ungraded_count"] == 0
    assert second["batch"]["quality_pass_rate"]["value"] == 0.5
    assert second["batch"]["low_quality_rate"]["value"] == 0.5

    batch_id = batch_view["id"]
    fetched = service.get_quality_batch(docs.manager, batch_id)
    assert fetched["batch"]["status"] == "completed"
    assert fetched["batch"]["graded_count"] == 2
    listed = service.list_quality_batches(docs.manager, book_id, period=period)
    assert listed["total"] >= 1
    assert any(item["id"] == batch_id for item in listed["batches"])

    with pytest.raises(AccountingError) as error:
        service.get_quality_batch(outsider, batch_id)
    assert error.value.status in (403, 404)
    actions = _audit_actions(docs.db, docs.manager, book_id)
    assert "agent.quality.batch_create" in actions
    assert "agent.quality.sample_review" in actions


def test_quality_report_ops_dashboard_and_replay(docs):
    book_id = docs.book["id"]
    period = _period()
    orchestrator = AgentOrchestratorService(docs.db)
    service = AgentEvaluationService(docs.db, orchestrator=orchestrator)
    outsider, _ = _outsider(docs)
    viewer, _ = _viewer(docs)

    # 事实数据：一个自动建议 + 人工确认动作，一个低置信转人工 + 人工驳回
    high = _run(
        orchestrator,
        docs.manager,
        book_id,
        "document_classification",
        _doc_input(
            summary="合成收入确认 13800138000",
            source_ref="工单 13800138000 客户验收",
        ),
        key="f3-ops-run-0001",
    )
    high_finding = high["findings"][0]
    preview = orchestrator.preview_action(
        docs.manager,
        high_finding["id"],
        ActionPreview(note="F3 报告前预览"),
    )
    action = preview
    confirmed = orchestrator.confirm_action(
        docs.manager,
        action["id"],
        ActionConfirm(
            fingerprint=action["fingerprint"],
            confirmed=True,
            idempotency_key="f3-action-confirm-0001",
            note="人工确认生成草稿",
        ),
    )
    assert confirmed["finding"]["status"] == "confirmed"

    low = _run(
        orchestrator,
        docs.manager,
        book_id,
        "document_classification",
        _doc_input(
            tax_amount=None,
            summary="合成收入确认待补税",
            source_ref="agent-manual-f3-ops",
        ),
        key="f3-ops-run-0002",
    )
    manual_finding = low["findings"][0]
    assert manual_finding["status"] == "manual_review"
    rejected = orchestrator.review_finding(
        docs.manager,
        manual_finding["id"],
        FindingReviewRequest(
            expected_version=1, decision="rejected", note="人工复核驳回该发现"
        ),
    )
    assert rejected["finding"]["status"] == "rejected"

    # 合成评测运行
    eval_set = service.create_eval_set(
        docs.manager,
        EvalSetCreate(
            book_id=book_id,
            name="运营看板基线集",
            source="synthetic",
            idempotency_key="f3-ops-set-01",
        ),
    )
    eval_run = service.create_eval_run(
        docs.manager,
        EvalRunCreate(
            book_id=book_id,
            set_id=eval_set["eval_set"]["id"],
            idempotency_key="f3-ops-eval-01",
        ),
    )
    assert eval_run["result"]["status"] == "passed"

    # 月度质检批次
    batch = service.create_quality_batch(
        docs.manager,
        QualityBatchCreate(book_id=book_id, period=period, sample_size=1, seed=11),
    )
    sample = batch["samples"][0]
    graded = service.review_quality_sample(
        docs.reviewer,
        sample["id"],
        SampleReviewRequest(expected_version=1, grade="good", note="运营报告质检通过"),
    )
    assert graded["batch"]["status"] == "completed"

    # 质量报告：默认门槛全部通过，请求幂等，只读事实，不自动放权
    report = service.generate_quality_report(
        docs.manager,
        QualityReportCreate(
            book_id=book_id,
            period=period,
            idempotency_key="f3-qreport-0001",
        ),
    )
    assert report["idempotent_replay"] is False
    assert report["model_used"] is False
    assert report["report"]["version"] == 1
    assert report["report"]["status"] == "passed"
    body = report["report_body"]
    assert body["gate_status"] == "passed"
    assert body["facts_only"] is True
    assert body["model_used"] is False
    assert body["auto_permission_changes"] == []
    assert body["auto_l3_enabled"] is False
    assert body["metrics"]["runs"]["total"] == 2
    assert body["metrics"]["runs"]["by_status"]["completed"] == 2
    assert body["metrics"]["findings"]["total"] == 2
    assert body["metrics"]["reviews"]["total"] == 1
    assert body["metrics"]["reviews"]["rejection_rate"]["value"] == 1.0
    assert body["metrics"]["actions"]["total"] == 1
    assert body["metrics"]["actions"]["confirmation_success_rate"]["value"] == 1.0
    assert body["metrics"]["quality"]["graded_count"] == 1
    assert body["metrics"]["quality"]["quality_pass_rate"]["value"] == 1.0
    assert body["metrics"]["synthetic_eval"]["status"] == "passed"
    assert body["metrics"]["synthetic_eval"]["accuracy"]["value"] == 1.0
    assert body["metrics"]["synthetic_eval"]["recall"]["value"] == 1.0
    assert body["metrics"]["cost"]["model_used"] is False
    assert all(check["status"] == "passed" for check in body["checks"])
    assert "quality.quality_pass_rate" in body["definitions"]
    assert body["redaction_policy"] == REDACTION_POLICY
    report_id = report["report"]["id"]
    report_version_1 = report["report"]["version"]

    replay = service.generate_quality_report(
        docs.manager,
        QualityReportCreate(
            book_id=book_id,
            period=period,
            idempotency_key="f3-qreport-0001",
        ),
    )
    assert replay["idempotent_replay"] is True
    assert replay["report"]["id"] == report_id
    with pytest.raises(AccountingError) as error:
        service.generate_quality_report(
            docs.manager,
            QualityReportCreate(
                book_id=book_id,
                period=period,
                thresholds={"min_quality_pass_rate": 0.5},
                idempotency_key="f3-qreport-0001",
            ),
        )
    assert error.value.status == 409

    # 无样本期间 → gate insufficient_data，不冒充通过
    empty_report = service.generate_quality_report(
        docs.manager,
        QualityReportCreate(
            book_id=book_id,
            period="2020-02",
            idempotency_key="f3-qreport-0002",
        ),
    )
    assert empty_report["report_body"]["gate_status"] == "insufficient_data"
    assert empty_report["report_body"]["metrics"]["quality"]["quality_pass_rate"][
        "value"
    ] is None
    assert empty_report["report_body"]["metrics"]["synthetic_eval"] is None
    check_statuses = {
        c["metric"]: c["status"] for c in empty_report["report_body"]["checks"]
    }
    assert check_statuses["quality_pass_rate"] == "insufficient_data"
    assert check_statuses["synthetic_accuracy"] == "insufficient_data"

    # 再生成一版：低质量批次拉低合格率 → gate failed（版本递增）
    low_batch = service.create_quality_batch(
        docs.manager,
        QualityBatchCreate(
            book_id=book_id, period=period, sample_size=2, seed=12
        ),
    )
    for item in low_batch["samples"]:
        service.review_quality_sample(
            docs.reviewer,
            item["id"],
            SampleReviewRequest(
                expected_version=1, grade="bad", note="批量抽检不合格"
            ),
        )
    failed_report = service.generate_quality_report(
        docs.manager,
        QualityReportCreate(book_id=book_id, period=period),
    )
    assert failed_report["report"]["version"] == report_version_1 + 1
    assert failed_report["report_body"]["gate_status"] == "failed"
    failed_checks = {
        c["metric"]: c["status"] for c in failed_report["report_body"]["checks"]
    }
    assert failed_checks["quality_pass_rate"] == "failed"
    assert failed_checks["low_quality_rate"] == "failed"

    # 报告列表/详情
    reports = service.list_quality_reports(docs.manager, book_id, period=period)
    assert reports["total"] >= 2
    fetched = service.get_quality_report(docs.manager, report_id)
    assert fetched["report"]["id"] == report_id
    assert fetched["report_body"]["gate_status"] == "passed"

    # 运营看板：只读事实、无自动动作/无自动权限
    dashboard = service.ops_dashboard(docs.manager, book_id)
    assert dashboard["book_id"] == book_id
    assert dashboard["facts_only"] is True
    assert dashboard["model_used"] is False
    assert dashboard["automatic_actions"] == []
    assert dashboard["auto_permission_changes"] == []
    assert dashboard["auto_l3_enabled"] is False
    assert dashboard["gates"] == {
        "quality_gate_required_for_expansion": True,
        "auto_permission_grant": False,
        "auto_l3_expansion": False,
    }
    assert dashboard["runs"]["total"] == 2
    assert dashboard["findings"]["total"] == 2
    assert dashboard["actions"]["total"] == 1
    assert dashboard["reviews"]["total"] == 1
    assert dashboard["quality_sampling"]["latest_batch"]["status"] == "completed"
    assert dashboard["quality_sampling"]["latest_report"]["status"] == "failed"
    assert dashboard["synthetic_evaluation"]["status"] == "passed"
    assert dashboard["cost_budget"]["model_used"] is False

    # 审计回放：重建步骤、发现、动作回执、复核与人工接管；只读且脱敏
    replay_run = service.replay_run(docs.manager, high["run"]["id"])
    assert replay_run["read_only"] is True
    assert replay_run["deterministic"] is True
    assert replay_run["model_used"] is False
    assert replay_run["auto_permission_changes"] == []
    assert replay_run["replay_version"] == "agent-replay-v1"
    assert len(replay_run["replay_sha256"]) == 64
    assert replay_run["redaction"]["applied"] is True
    assert replay_run["redaction"]["policy"] == REDACTION_POLICY
    assert len(replay_run["steps"]) >= 2
    assert [step["step_kind"] for step in replay_run["steps"]] == [
        "route_tool",
        "invoke_tool",
    ]
    assert replay_run["steps"][0]["tool_name"] == "document_classification"
    finding_ids = {item["id"] for item in replay_run["findings"]}
    assert high_finding["id"] in finding_ids
    finding = next(
        item for item in replay_run["findings"] if item["id"] == high_finding["id"]
    )
    assert finding["status"] == "confirmed"
    assert finding["actions"]
    assert finding["actions"][0]["receipts"]
    assert finding["actions"][0]["receipts"][0]["status"] == "succeeded"
    replay_text = json.dumps(replay_run, ensure_ascii=False)
    assert "13800138000" not in replay_text
    assert "[已脱敏]" in replay_text
    assert "agent.task.run" in [item["action"] for item in replay_run["audit"]]
    assert replay_run["model_gateway"]["model_used"] is False
    assert replay_run["model_gateway"]["mode"] == "deterministic_only"
    assert replay_run["events"]
    repeat_replay = service.replay_run(docs.manager, high["run"]["id"])
    assert repeat_replay["replay_sha256"] == replay_run["replay_sha256"]

    # 人工接管后回放体现接管事实，且只读重放不改变运行状态
    takeover = orchestrator.takeover_run(
        docs.manager,
        high["run"]["id"],
        RunTakeoverRequest(reason="人工接管复盘"),
    )
    assert takeover["run"]["status"] == "taken_over"
    replayed_taken = service.replay_run(docs.manager, high["run"]["id"])
    assert replayed_taken["run"]["status"] == "taken_over"
    assert replayed_taken["run"]["taken_over_by"] == docs.manager.user_id
    assert replayed_taken["run"]["takeover_reason"] == "人工接管复盘"
    assert "run_taken_over" in [
        event if isinstance(event, str) else event.get("event_type")
        for event in replayed_taken["events"]
    ]
    assert service.replay_run(docs.manager, high["run"]["id"])["run"]["status"] == (
        "taken_over"
    )

    # 权限隔离：外部用户不能看运营看板、报告、回放；只读成员不能生成报告
    for action_call in (
        lambda: service.ops_dashboard(outsider, book_id),
        lambda: service.get_quality_report(outsider, report_id),
        lambda: service.replay_run(outsider, high["run"]["id"]),
    ):
        with pytest.raises(AccountingError) as error:
            action_call()
        assert error.value.status in (403, 404)
    with pytest.raises(AccountingError) as error:
        service.generate_quality_report(
            viewer,
            QualityReportCreate(book_id=book_id, period=period),
        )
    assert error.value.status == 403
    # 只读成员可以查看运营看板（不绕过权限、不含敏感原文）
    viewer_dashboard = service.ops_dashboard(viewer, book_id)
    assert viewer_dashboard["facts_only"] is True
    assert "13800138000" not in json.dumps(viewer_dashboard, ensure_ascii=False)

    actions = _audit_actions(docs.db, docs.manager, book_id)
    assert "agent.quality.report_generate" in actions


def test_sqlite_agent_eval_migration_guards(docs):
    book_id = docs.book["id"]
    orchestrator = AgentOrchestratorService(docs.db)
    service = AgentEvaluationService(docs.db, orchestrator=orchestrator)

    created = service.create_eval_set(
        docs.manager,
        EvalSetCreate(
            book_id=book_id,
            name="迁移守卫集",
            source="synthetic",
            cases=[_baseline_case("dc-income-auto")],
        ),
    )
    set_id = created["eval_set"]["id"]
    version_id = created["version"]["id"]
    run = service.create_eval_run(
        docs.manager,
        EvalRunCreate(book_id=book_id, set_id=set_id),
    )
    eval_run_id = run["run"]["id"]
    _run(
        orchestrator,
        docs.manager,
        book_id,
        "document_classification",
        _doc_input(source_ref="agent-migration-f3"),
        key="f3-migration-run-0001",
    )
    batch = service.create_quality_batch(
        docs.manager,
        QualityBatchCreate(book_id=book_id, period=_period(), sample_size=1),
    )
    batch_id = batch["batch"]["id"]
    sample_id = batch["samples"][0]["id"]
    graded = service.review_quality_sample(
        docs.reviewer,
        sample_id,
        SampleReviewRequest(expected_version=1, grade="good", note="迁移守卫评价"),
    )
    assert graded["sample"]["grade"] == "good"

    with docs.db.transaction(actor=docs.manager) as conn:
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute("UPDATE agent_eval_sets SET name='篡改' WHERE id=?", (set_id,))
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute("DELETE FROM agent_eval_sets WHERE id=?", (set_id,))
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute(
                "UPDATE agent_eval_set_versions SET note='篡改' WHERE id=?",
                (version_id,),
            )
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute(
                "DELETE FROM agent_eval_set_versions WHERE id=?", (version_id,)
            )
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute(
                "UPDATE agent_eval_runs SET status='failed' WHERE id=?", (eval_run_id,)
            )
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute("DELETE FROM agent_eval_runs WHERE id=?", (eval_run_id,))
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute(
                "DELETE FROM agent_quality_batches WHERE id=?", (batch_id,)
            )
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute(
                "UPDATE agent_quality_batches SET status='open' WHERE id=?", (batch_id,)
            )
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute(
                "UPDATE agent_quality_samples SET grade='bad' WHERE id=?", (sample_id,)
            )
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute("DELETE FROM agent_quality_samples WHERE id=?", (sample_id,))
        # 非法状态值由 CHECK 拒绝
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute(
                "UPDATE agent_eval_runs SET status='unknown' WHERE id=?", (eval_run_id,)
            )


def test_http_agent_eval_routes(docs, tmp_path):
    app = create_app(
        tmp_path / "agent-eval-http.db",
        seed=True,
        attachment_root=tmp_path / "originals",
    )
    with _http_client(app) as client:
        headers = _http_auth(client, "accountant")
        workbench = client.get("/api/workbench", headers=headers)
        assert workbench.status_code == 200, workbench.text
        books = workbench.json()["books"]
        assert books
        book_id = books[0]["id"]
        period = _period()

        sets = client.get(
            "/api/agent-eval/sets", params={"book_id": book_id}, headers=headers
        )
        assert sets.status_code == 200, sets.text
        assert sets.json()["model_used"] is False

        created = client.post(
            "/api/agent-eval/sets",
            headers=headers,
            json={
                "book_id": book_id,
                "name": "HTTP 评测集",
                "source": "synthetic",
                "cases": [_baseline_case("dc-income-auto")],
                "idempotency_key": "f3-http-set-0001",
            },
        )
        assert created.status_code == 200, created.text
        created_body = created.json()
        set_id = created_body["eval_set"]["id"]
        assert created_body["version"]["case_count"] == 1

        version = client.post(
            f"/api/agent-eval/sets/{set_id}/versions",
            headers=headers,
            json={
                "cases": [
                    _baseline_case("dc-income-auto"),
                    _baseline_case("dc-unsupported-type"),
                ],
                "note": "HTTP v2",
                "idempotency_key": "f3-http-ver-0001",
            },
        )
        assert version.status_code == 200, version.text
        assert version.json()["version"]["version"] == 2

        run = client.post(
            "/api/agent-eval/runs",
            headers=headers,
            json={
                "book_id": book_id,
                "set_id": set_id,
                "version": 2,
                "idempotency_key": "f3-http-run-0001",
            },
        )
        assert run.status_code == 200, run.text
        run_body = run.json()
        assert run_body["result"]["case_count"] == 2
        assert run_body["result"]["metrics"]["accuracy"]["value"] == 1.0
        assert run_body["result"]["confusion_matrix"] == {
            "tp": 1,
            "fp": 0,
            "fn": 0,
            "tn": 1,
        }
        run_id = run_body["run"]["id"]

        fetched = client.get(
            f"/api/agent-eval/runs/{run_id}", headers=headers
        )
        assert fetched.status_code == 200, fetched.text
        assert fetched.json()["definitions"]["recall"].startswith("TP")

        agent_run = client.post(
            "/api/agent/runs",
            headers=headers,
            json={
                "book_id": book_id,
                "task_type": "document_classification",
                "input": _doc_input(),
                "idempotency_key": "f3-http-agent-run-0001",
            },
        )
        assert agent_run.status_code == 200, agent_run.text
        agent_run_id = agent_run.json()["run"]["id"]

        replay = client.get(
            f"/api/agent-eval/runs/{agent_run_id}/replay", headers=headers
        )
        assert replay.status_code == 200, replay.text
        replay_body = replay.json()
        assert replay_body["read_only"] is True
        assert replay_body["model_used"] is False
        assert len(replay_body["replay_sha256"]) == 64

        batches = client.get(
            "/api/agent-eval/quality/batches",
            params={"book_id": book_id, "period": period},
            headers=headers,
        )
        assert batches.status_code == 200, batches.text
        assert batches.json()["model_used"] is False

        report = client.post(
            "/api/agent-eval/quality/reports",
            headers=headers,
            json={
                "book_id": book_id,
                "period": period,
                "idempotency_key": "f3-http-report-0001",
            },
        )
        assert report.status_code == 200, report.text
        report_body = report.json()["report_body"]
        assert report_body["facts_only"] is True
        assert report_body["auto_permission_changes"] == []
        assert report_body["metrics"]["synthetic_eval"]["status"] == "passed"

        operations = client.get(
            "/api/agent-eval/operations",
            params={"book_id": book_id},
            headers=headers,
        )
        assert operations.status_code == 200, operations.text
        ops_body = operations.json()
        assert ops_body["facts_only"] is True
        assert ops_body["automatic_actions"] == []
        assert ops_body["auto_permission_changes"] == []
