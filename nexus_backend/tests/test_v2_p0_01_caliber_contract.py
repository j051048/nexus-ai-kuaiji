"""V2-P0-01 客户口径契约、规则版本与合成数据基线。

覆盖版本化口径清单、试算/差异预览/另一授权人确认/有效期启用、历史版本
不可覆盖、无生效规则或未知值不得默 0、外部 T+ 主账在缺指定来源/独立复核/
回执时不得对外完成、出管合同与应收清单重复及已付 OA 清单再次付款阻断、
固定合成基线的人工预期、五独立岗位与越权旁观隔离、本地偏好不改正式规则。
"""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.accounting.access import AccessControl
from app.accounting.directory import DirectoryService
from app.accounting.domain import AccountingError, Actor
from app.accounting.models import (
    BookCreate,
    BookMemberGrant,
    CompanyCreate,
    FirmCreate,
    FirmMemberGrant,
    cents_to_money,
)
from app.accounting.service import AccountingService
from app.connectors.models import ImportCreate
from app.connectors.service import ConnectorService
from app.fsc.caliber import (
    CaliberBindRequest,
    CaliberEvaluateRequest,
    CaliberRuleWrite,
    CaliberTrialRequest,
    FscCaliberService,
)
from app.main import create_app
from app.reports.models import ReportCommand
from app.reports.service import ReportService
from app.tplus.models import AuthoritySwitchRequest, ExportBatchCreate, ReceiptSubmit
from app.tplus.service import TplusService
from test_business import business
from test_c2c4_connectors_business import (
    CONTRACT_HEADER,
    OA_APPROVAL_HEADER,
    OA_PAID_HEADER,
    RECEIPT_HEADER,
    RECEIVABLE_HEADER,
    SETTLEMENT_HEADER,
    _company_id,
    _csv,
)
from test_d1d3_tplus import _approved_document, _generate_and_post, _receipt_csv
from test_monthly_delivery_package import freeze, ready_case, request as monthly_request
from test_p0_close_dependencies import close_case, command
from test_p1_01_document_chain import _http_auth, _http_client
from test_p1_02_document_vouchers import docs

FIXTURE = Path(__file__).parent / "fixtures" / "v2_p0_01_synthetic_baseline.json"


def _second_manager(db, manager):
    directory = DirectoryService(db)
    identity = SimpleNamespace(
        user_id="p0-second-manager",
        display_name="第二授权人",
        email="p0-second-manager@example.test",
    )
    directory.register_identity(identity)
    directory.grant_firm_member(manager, FirmMemberGrant(email=identity.email, role="admin"))
    return Actor(identity.user_id, manager.firm_id)


def _rule_payload(**changes):
    data = {
        "subject": "income_confirmation",
        "period_from": "2026-10",
        "period_to": "2026-10",
        "authority_source": "contract_and_receivable",
        "authority_ref": "出管合同/应收清单（本地合成）",
        "unique_business_key": ["company_id", "document_no"],
        "evidence_required": ["signed_contract"],
        "preparer_role": "记账会计",
        "reviewer_role": "项目复核人",
        "approval_boundary": "单笔超过 5000 元须第二授权人审批",
        "pending_allowed": ["review", "export"],
        "pending_forbidden": ["payment", "writeoff"],
    }
    data.update(changes)
    return CaliberRuleWrite(**data)


def _valid_sample(**changes):
    data = {
        "business_key": {"company_id": "C-SYN", "document_no": "DOC-SYN-001"},
        "authority_source": "contract_and_receivable",
        "evidence": ["signed_contract"],
        "preparer": "maker",
        "reviewer": "reviewer",
        "pending_action": "review",
        "amount_cents": 120000,
    }
    data.update(changes)
    return data


def _external_report_rule():
    return CaliberRuleWrite(
        subject="financial_report",
        period_from="2026-10",
        period_to="2026-10",
        authority_source="tplus_external",
        authority_ref="T+ 导出批次当前版本逐项一致回执",
        unique_business_key=["company_id", "period", "report_id"],
        evidence_required=["published_report", "tplus_receipt"],
        preparer_role="记账会计",
        reviewer_role="项目复核人",
        approval_boundary="对外发布/交付前须由非编制人独立复核并取得 T+ 回执",
        pending_allowed=["export"],
        pending_forbidden=["mark_published"],
    )


def _activate(service, manager, second, company_id, payload, subject=None, doc_no=None):
    draft = service.create_draft(manager, company_id, payload)
    subject = subject or payload.subject
    sample = _valid_sample(
        business_key={
            "company_id": company_id,
            "document_no": doc_no or "DOC-SYN-001",
            **(
                {"period": "2026-10", "report_id": "RPT-SYN-001"}
                if subject == "financial_report"
                else {}
            ),
        },
        authority_source=payload.authority_source,
        evidence=payload.evidence_required,
        pending_action=payload.pending_allowed[0],
    )
    service.trial(
        manager,
        draft["id"],
        CaliberTrialRequest(samples=[sample], note="合成试算样本"),
    )
    service.confirm(second, draft["id"])
    return service.activate(second, draft["id"])


def _matched_receipt(case):
    service = TplusService(case.db)
    created = service.create_batch(
        case.reviewer,
        ExportBatchCreate(
            book_id=case.book["id"],
            dataset="vouchers",
            idempotency_key="p0-01-tplus-receipt",
            note="P0-01 外部 T+ 回执门禁合成批次",
        ),
    )
    batch = created["batch"]
    rows = [
        {
            "key": item["item_key"],
            "ref": f"T+-SYN-{index:03d}",
            "debit": cents_to_money(item["debit_cents"]),
            "credit": cents_to_money(item["credit_cents"]),
            "status": "成功",
        }
        for index, item in enumerate(sorted(created["items"], key=lambda row: row["item_key"]), 1)
    ]
    result = service.submit_receipt(
        case.reviewer,
        batch["id"],
        ReceiptSubmit(
            receipt_ref="TP-P001-001",
            content=_receipt_csv(
                batch["id"], batch["current_version"], batch["content_sha256"], rows
            ),
        ),
    )
    assert result["receipt"]["result_status"] == "matched"
    from app.fsc.external_gate import external_completion_gate

    with case.db.transaction(actor=case.reviewer) as conn:
        book = dict(conn.execute("SELECT * FROM books WHERE id=?", (case.book["id"],)).fetchone())
        assert external_completion_gate(conn, book, stage="report")["receipt"] is None
    posted = _receipt_csv(
        batch["id"], batch["current_version"], batch["content_sha256"],
        [dict(row, status="已记账") for row in rows],
    )
    return service.submit_receipt(
        case.reviewer, batch["id"], ReceiptSubmit(receipt_ref="TP-P001-POSTED", content=posted)
    )["receipt"]


def test_rule_version_lifecycle_preview_trial_separation_and_history(business):
    c = business
    service = FscCaliberService(c.db)
    company_id = c.company["id"]
    second = _second_manager(c.db, c.manager)
    payload = _rule_payload()

    draft = service.create_draft(c.manager, company_id, payload)
    assert draft["version"] == 1 and draft["status"] == "draft"
    assert draft["unique_business_key"] == ["company_id", "document_no"]
    assert draft["fingerprint"]

    preview = service.preview(c.manager, draft["id"])
    assert preview["writes"] is False and preview["baseline"] is None
    assert {change["field"] for change in preview["changes"]} >= {
        "authority_source",
        "authority_ref",
        "unique_business_key_json",
        "evidence_required_json",
        "approval_boundary",
    }

    samples = [
        _valid_sample(),
        {
            **_valid_sample(),
            "evidence": [],
        },
        {
            **_valid_sample(business_key={"company_id": "C-SYN", "document_no": "DOC-SYN-003"}),
            "evidence": [],
            "preparer": "same",
            "reviewer": "same",
            "pending_action": "payment",
            "amount_cents": None,
        },
        {
            **_valid_sample(business_key={"company_id": "C-SYN", "document_no": "DOC-SYN-004"}),
            "authority_source": "internal_guess",
            "pending_action": "unknown_action",
            "amount_cents": -1,
        },
        {
            "business_key": {"company_id": "C-SYN"},
            "authority_source": "contract_and_receivable",
            "evidence": ["signed_contract"],
            "preparer": "maker",
            "reviewer": "reviewer",
            "pending_action": "review",
            "amount_cents": 100,
        },
    ]
    trial = service.trial(
        c.manager,
        draft["id"],
        CaliberTrialRequest(samples=samples, note="五个合成反例样本"),
    )
    summary = trial["trial"]
    assert summary["sample_count"] == 5
    assert summary["passed_count"] == 1 and summary["blocked_count"] == 4
    assert summary["duplicate_count"] == 1
    issues = [{item["code"] for item in row["issues"]} for row in summary["results"]]
    assert "duplicate_business_key" in issues[1]
    assert {"preparer_reviewer_conflict", "pending_forbidden", "amount_unknown"} <= issues[2]
    assert {
        "authority_source_mismatch",
        "pending_not_permitted",
        "amount_invalid",
    } <= issues[3]
    assert "unique_key_missing" in issues[4]
    assert trial["rule"]["status"] == "trialed"

    with pytest.raises(AccountingError) as self_confirm:
        service.confirm(c.manager, draft["id"])
    assert self_confirm.value.status == 403
    assert "另一名授权人" in self_confirm.value.detail

    with pytest.raises(AccountingError) as denied:
        service.confirm(c.actors["employee"], draft["id"])
    assert denied.value.status in (403, 404)

    confirmed = service.confirm(second, draft["id"])
    assert confirmed["status"] == "confirmed"
    assert confirmed["confirmed_by"] == second.user_id
    with pytest.raises(AccountingError) as locked_trial:
        service.trial(c.manager, draft["id"], CaliberTrialRequest(samples=[_valid_sample()]))
    assert locked_trial.value.status == 409
    with pytest.raises(AccountingError) as self_activate:
        service.activate(c.manager, draft["id"])
    assert self_activate.value.status == 403
    activated = service.activate(second, draft["id"])
    assert activated["rule"]["status"] == "active"
    assert activated["rule"]["period_from"] == "2026-10"
    assert activated["retired_rule_ids"] == []

    v2 = service.create_draft(
        c.manager,
        company_id,
        _rule_payload(
            period_from="2026-10",
            period_to="2027-01",
            authority_ref="出管合同/应收清单/银行回单（本地合成 v2）",
            evidence_required=["signed_contract", "acceptance_sheet"],
        ),
    )
    assert v2["version"] == 2
    v2_preview = service.preview(c.manager, v2["id"])
    assert v2_preview["baseline"]["id"] == draft["id"]
    assert v2_preview["period_overlap"] is True
    changed_fields = {change["field"] for change in v2_preview["changes"]}
    assert {"authority_ref", "evidence_required_json", "period_to"} <= changed_fields
    assert "authority_source" not in changed_fields
    service.trial(
        c.manager,
        v2["id"],
        CaliberTrialRequest(
            samples=[
                _valid_sample(
                    evidence=["signed_contract", "acceptance_sheet"],
                    business_key={"company_id": "C-SYN", "document_no": "DOC-SYN-002"},
                )
            ]
        ),
    )
    service.confirm(second, v2["id"])
    activated_v2 = service.activate(second, v2["id"])
    assert activated_v2["retired_rule_ids"] == [draft["id"]]
    assert activated_v2["rule"]["status"] == "active"

    old = service.get(c.manager, draft["id"])
    assert old["rule"]["status"] == "inactive"
    assert old["rule"]["authority_ref"] == "出管合同/应收清单（本地合成）"
    assert {event["event"] for event in old["events"]} >= {
        "created",
        "trialed",
        "confirmed",
        "activated",
        "document_bound" if old["binding_count"] else "retired",
    }
    listing = service.list(c.manager, company_id, subject="income_confirmation")
    assert [item["version"] for item in listing["rules"]] == [2, 1]
    assert listing["rules"][0]["status"] == "active"
    assert listing["rules"][1]["status"] == "inactive"

    bad_external = _rule_payload(
        subject="revenue_external",
        authority_source="tplus_external",
        authority_ref="",
    )
    with pytest.raises(AccountingError) as missing_ref:
        service.create_draft(c.manager, company_id, bad_external)
    assert missing_ref.value.status == 422
    with pytest.raises(AccountingError):
        service.create_draft(
            c.manager,
            company_id,
            _rule_payload(preparer_role="同一岗位", reviewer_role="同一岗位"),
        )
    with pytest.raises(AccountingError):
        service.create_draft(
            c.manager,
            company_id,
            _rule_payload(
                unique_business_key=["contract_no", "formula"],
            ),
        )


def test_document_binding_keeps_historical_version_and_unknown_is_not_zero(docs):
    c = docs
    service = FscCaliberService(c.db)
    second = _second_manager(c.db, c.manager)
    company_id = _company_id(c)
    v1 = _activate(service, c.manager, second, company_id, _rule_payload(), doc_no="DOC-V1")

    first_doc = _approved_document(c, summary="P0-01 历史口径绑定单据")
    binding1 = service.bind_document(
        c.creator,
        c.book["id"],
        first_doc["id"],
        CaliberBindRequest(subject="income_confirmation", period="2026-10"),
    )
    assert binding1["binding"]["rule_version"] == 1
    assert binding1["binding"]["rule_id"] == v1["rule"]["id"]
    replay = service.bind_document(
        c.manager,
        c.book["id"],
        first_doc["id"],
        CaliberBindRequest(subject="income_confirmation", period="2026-10"),
    )
    assert replay["idempotent_replay"] is True

    v2_draft = service.create_draft(
        c.manager,
        company_id,
        _rule_payload(
            authority_ref="出管合同/应收清单/验收单（本地合成 v2）",
            evidence_required=["signed_contract", "acceptance_sheet"],
        ),
    )
    service.trial(
        c.manager,
        v2_draft["id"],
        CaliberTrialRequest(
            samples=[
                _valid_sample(
                    evidence=["signed_contract", "acceptance_sheet"],
                    business_key={"company_id": company_id, "document_no": "DOC-V2"},
                )
            ]
        ),
    )
    service.confirm(second, v2_draft["id"])
    activated = service.activate(second, v2_draft["id"])
    assert activated["retired_rule_ids"] == [v1["rule"]["id"]]

    second_doc = _approved_document(c, summary="P0-01 新版本口径绑定单据")
    binding2 = service.bind_document(
        c.creator,
        c.book["id"],
        second_doc["id"],
        CaliberBindRequest(subject="income_confirmation", period="2026-10"),
    )
    assert binding2["binding"]["rule_version"] == 2
    old_binding = service.binding(c.manager, c.book["id"], first_doc["id"])
    assert old_binding["rule_version"] == 1
    assert old_binding["rule_id"] == v1["rule"]["id"]
    old_rule = service.get(c.manager, v1["rule"]["id"])
    assert old_rule["binding_count"] == 1
    assert "document_bound" in {event["event"] for event in old_rule["events"]}
    assert old_rule["rule"]["status"] == "inactive"
    with pytest.raises(AccountingError) as no_rule:
        service.bind_document(
            c.creator,
            c.book["id"],
            second_doc["id"],
            CaliberBindRequest(subject="unknown_subject", period="2026-10"),
        )
    assert no_rule.value.status == 409

    absent = service.evaluate(
        c.manager,
        company_id,
        CaliberEvaluateRequest(
            subject="income_confirmation",
            period="2027-02",
            facts={"amount_cents": 100},
        ),
    )
    assert absent["allowed"] is False and absent["blocked"] is True
    assert absent["code"] == "no_active_rule"
    assert absent["amount_cents"] is None and absent["rule_version"] is None
    assert "不得默认为 0" in absent["reason"]

    valid_facts = {
        "business_key": {"company_id": company_id, "document_no": second_doc["id"]},
        "authority_source": "contract_and_receivable",
        "evidence": ["signed_contract", "acceptance_sheet"],
        "preparer": "maker",
        "reviewer": "reviewer",
        "pending_action": "review",
        "amount_cents": 120000,
    }
    evaluated = service.evaluate_book(
        c.manager,
        c.book["id"],
        CaliberEvaluateRequest(subject="income_confirmation", period="2026-10", facts=valid_facts),
    )
    assert evaluated["allowed"] is True and evaluated["amount_cents"] == 120000
    assert evaluated["rule_version"] == 2
    assert evaluated["source"] == "fsc_caliber_rules"
    assert evaluated["updated_at"]

    unknown_amount = service.evaluate(
        c.manager,
        company_id,
        CaliberEvaluateRequest(
            subject="income_confirmation",
            period="2026-10",
            facts={**valid_facts, "amount_cents": None},
        ),
    )
    assert unknown_amount["allowed"] is False
    assert unknown_amount["amount_cents"] is None
    assert "amount_unknown" in {issue["code"] for issue in unknown_amount["issues"]}
    assert "不得按 0" in unknown_amount["reason"]


def test_external_t_primary_report_publish_requires_rule_review_and_receipt(close_case):
    c = close_case
    company_id = _company_id(c)
    reports = ReportService(c.db)
    report = c.report["report"]
    c.close.review(c.reviewer, c.run["close"]["id"], command())
    c.close.lock(c.reviewer, c.run["close"]["id"], command())
    switched = TplusService(c.db).switch_authority(
        c.manager,
        AuthoritySwitchRequest(
            company_id=company_id,
            authority="external",
            expected_version=0,
            reason="P0-01 合成切换外部 T+ 主账",
            confirmed=True,
        ),
    )
    assert switched["authority"] == "external"

    publish_cmd = ReportCommand(
        expected_version=report["version"],
        reason="P0-01 外部主账报表发布门禁",
    )
    with pytest.raises(AccountingError) as missing_rule:
        reports.publish(c.reviewer, report["id"], publish_cmd)
    assert missing_rule.value.status == 409
    assert "外部 T+ 主账" in missing_rule.value.detail
    assert "生效口径规则" in missing_rule.value.detail
    assert "回执" in missing_rule.value.detail

    second = _second_manager(c.db, c.manager)
    service = FscCaliberService(c.db)
    activated = _activate(
        service,
        c.manager,
        second,
        company_id,
        _external_report_rule(),
        doc_no="RPT-SYN-001",
    )
    assert activated["rule"]["status"] == "active"
    with pytest.raises(AccountingError) as missing_receipt:
        reports.publish(c.reviewer, report["id"], publish_cmd)
    assert missing_receipt.value.status == 409
    assert "T+ 回执" in missing_receipt.value.detail
    assert "生效口径规则" not in missing_receipt.value.detail

    receipt = _matched_receipt(c)
    assert receipt["result_status"] == "matched"
    published = reports.publish(c.reviewer, report["id"], publish_cmd)
    assert published["report"]["status"] == "published"

    with c.db.transaction(actor=c.manager) as conn:
        row = conn.execute("SELECT status FROM report_runs WHERE id=?", (report["id"],)).fetchone()
    assert row["status"] == "published"


def test_external_t_primary_monthly_delivery_gate(ready_case):
    c = ready_case
    company_id = _company_id(c)
    TplusService(c.db).switch_authority(
        c.manager,
        AuthoritySwitchRequest(
            company_id=company_id,
            authority="external",
            expected_version=0,
            reason="P0-01 月结交付外部 T+ 门禁",
            confirmed=True,
        ),
    )
    readiness = c.packages.readiness(c.manager, c.book["id"])
    codes = {item["code"] for item in readiness["blockers"]}
    assert {"caliber_rule_missing", "tplus_receipt_missing"} <= codes
    assert readiness["ready"] is False
    with pytest.raises(AccountingError) as blocked:
        freeze(c)
    assert blocked.value.status == 409
    assert "外部 T+ 主账" in blocked.value.detail

    second = _second_manager(c.db, c.manager)
    service = FscCaliberService(c.db)
    _activate(
        service,
        c.manager,
        second,
        company_id,
        _external_report_rule(),
        doc_no="RPT-MONTHLY-001",
    )
    still_blocked = c.packages.readiness(c.manager, c.book["id"])
    assert {"tplus_receipt_missing"} <= {item["code"] for item in still_blocked["blockers"]}
    assert still_blocked["ready"] is False

    _matched_receipt(c)
    final_readiness = c.packages.readiness(c.manager, c.book["id"])
    assert not {
        "caliber_rule_missing",
        "authority_source_missing",
        "independent_review_missing",
        "tplus_receipt_missing",
    } & {item["code"] for item in final_readiness["blockers"]}
    assert "tplus_readback_missing" in {x["code"] for x in final_readiness["blockers"]}
    from test_t18_delivery_integrity import six
    six(c)
    package = freeze(c)
    assert package["status"] == "frozen"


def test_external_t_primary_blocks_wrong_authority_source(close_case):
    """反例：外部 T+ 主账下生效口径未指定外部来源，不得对外发布或交付。"""

    from app.delivery.monthly_package import MonthlyPackageService

    c = close_case
    company_id = _company_id(c)
    reports = ReportService(c.db)
    report = c.report["report"]
    c.close.review(c.reviewer, c.run["close"]["id"], command())
    c.close.lock(c.reviewer, c.run["close"]["id"], command())
    TplusService(c.db).switch_authority(
        c.manager,
        AuthoritySwitchRequest(
            company_id=company_id,
            authority="external",
            expected_version=0,
            reason="P0-01 外部 T+ 主账缺指定来源反例",
            confirmed=True,
        ),
    )
    second = _second_manager(c.db, c.manager)
    service = FscCaliberService(c.db)
    wrong_source = _external_report_rule().model_copy(
        update={
            "authority_source": "contract_and_receivable",
            "authority_ref": "出管合同与应收清单（合成误配来源）",
        }
    )
    wrong = _activate(
        service,
        c.manager,
        second,
        company_id,
        wrong_source,
        doc_no="RPT-WRONG-SOURCE",
    )
    assert wrong["rule"]["status"] == "active"
    _matched_receipt(c)
    publish_cmd = ReportCommand(
        expected_version=report["version"],
        reason="P0-01 外部主账来源反例",
    )
    with pytest.raises(AccountingError) as bad_source:
        reports.publish(c.reviewer, report["id"], publish_cmd)
    assert bad_source.value.status == 409
    assert "生效口径未指定外部 T+ 权威来源" in bad_source.value.detail
    readiness = MonthlyPackageService(c.db).readiness(c.manager, c.book["id"])
    codes = {item["code"] for item in readiness["blockers"]}
    assert "authority_source_missing" in codes
    assert "tplus_receipt_missing" not in codes

    service.deactivate(second, wrong["rule"]["id"])
    good = _activate(
        service,
        c.manager,
        second,
        company_id,
        _external_report_rule(),
        doc_no="RPT-GOOD-SOURCE",
    )
    assert good["rule"]["status"] == "active"
    published = reports.publish(c.reviewer, report["id"], publish_cmd)
    assert published["report"]["status"] == "published"


def test_external_t_primary_blocks_missing_or_self_independent_review(close_case):
    """反例：外部 T+ 主账下缺独立复核人或编制人自复核，不得对外发布。"""

    from app.delivery.monthly_package import MonthlyPackageService
    from app.fsc.external_gate import external_completion_gate

    c = close_case
    company_id = _company_id(c)
    reports = ReportService(c.db)
    report = c.report["report"]
    # 在锁期前模拟缺少独立复核人（锁期后报表证据受不可变触发器保护，不能再改写）。
    with c.db.transaction(actor=c.manager) as conn:
        conn.execute("UPDATE report_runs SET reviewed_by=NULL WHERE id=?", (report["id"],))
    from app.b04_close.models import CloseCommand, ClosePreflight

    # 改写报表证据会推进月结依赖版本，需基于新版本重新预检后再复核锁期。
    rerun = c.close.preflight(
        c.manager,
        ClosePreflight(
            book_id=c.book["id"],
            period=c.book["period"],
            report_id=report["id"],
            idempotency_key="p0-01-missing-review-preflight",
            reason="缺少独立复核的合成反例预检",
        ),
    )
    assert rerun["close"]["status"] == "preflight_passed", rerun["checks"]
    reviewed = c.close.review(
        c.reviewer,
        rerun["close"]["id"],
        CloseCommand(
            expected_version=int(rerun["close"]["version"]),
            reason="缺少独立复核的合成反例复核",
        ),
    )
    c.close.lock(
        c.reviewer,
        rerun["close"]["id"],
        CloseCommand(
            expected_version=int(reviewed["close"]["version"]),
            reason="缺少独立复核的合成反例锁期",
        ),
    )
    TplusService(c.db).switch_authority(
        c.manager,
        AuthoritySwitchRequest(
            company_id=company_id,
            authority="external",
            expected_version=0,
            reason="P0-01 外部 T+ 主账缺独立复核反例",
            confirmed=True,
        ),
    )
    second = _second_manager(c.db, c.manager)
    service = FscCaliberService(c.db)
    good = _activate(
        service,
        c.manager,
        second,
        company_id,
        _external_report_rule(),
        doc_no="RPT-NO-REVIEW",
    )
    assert good["rule"]["status"] == "active"
    _matched_receipt(c)
    readiness = MonthlyPackageService(c.db).readiness(c.manager, c.book["id"])
    assert readiness["ready"] is False
    assert "published_report_missing" in {item["code"] for item in readiness["blockers"]}
    publish_cmd = ReportCommand(
        expected_version=report["version"],
        reason="P0-01 外部主账缺独立复核反例",
    )
    with pytest.raises(AccountingError) as no_review:
        reports.publish(c.reviewer, report["id"], publish_cmd)
    assert no_review.value.status == 409
    assert "缺少独立复核人" in no_review.value.detail
    with c.db.transaction(actor=c.manager) as conn:
        book_row = dict(conn.execute("SELECT * FROM books WHERE id=?", (c.book["id"],)).fetchone())
        self_review_gate = external_completion_gate(
            conn,
            book_row,
            report={"created_by": "same-user", "reviewed_by": "same-user"},
            stage="report_publish",
        )
    assert "independent_review_missing" in {item["code"] for item in self_review_gate["blockers"]}


def test_chuguan_contract_receivable_overlap_and_oa_paid_duplicate_are_blocked(docs):
    c = docs
    company_id = _company_id(c)
    service = ConnectorService(c.db)
    assert c.manager.firm_id

    def import_rows(channel, filename, header, rows, book_id=None, key=None):
        return service.create_import(
            c.manager,
            ImportCreate(
                company_id=company_id,
                channel=channel,
                book_id=book_id,
                sync_mode="incremental",
                filename=filename,
                content=_csv(header, rows),
                idempotency_key=key or f"p0-01-{filename}",
                auto_run=True,
            ),
        )

    contract = import_rows(
        "chuguan_contract",
        "contract.csv",
        CONTRACT_HEADER,
        ["HT-P001,合成客户,合成合同,2026-10-01,2026-10-01,2027-09-30,1000.00,有效"],
    )
    assert contract["state"] == "completed"
    first = import_rows(
        "chuguan_receivable",
        "receivable-1.csv",
        RECEIVABLE_HEADER,
        ["YS-P001,HT-P001,合成客户,2026-10-05,2027-01-05,600.00,未收"],
    )
    first_detail = service.get_import(c.manager, first["id"])
    assert first_detail["rows"][0]["state"] == "accepted"
    assert first_detail["rows"][0]["code"] != "exception"

    second = import_rows(
        "chuguan_receivable",
        "receivable-2.csv",
        RECEIVABLE_HEADER,
        ["YS-P002,HT-P001,合成客户,2026-10-06,2027-01-06,600.00,未收"],
    )
    second_detail = service.get_import(c.manager, second["id"])
    assert second_detail["rows"][0]["state"] == "accepted"
    assert second_detail["rows"][0]["code"] == "exception"
    assert "重复计入" in second_detail["rows"][0]["message"]
    assert "阻断" in second_detail["rows"][0]["message"]
    with c.db.transaction(actor=c.manager) as conn:
        links = conn.execute(
            "SELECT COUNT(*) FROM connector_record_links WHERE firm_id=? AND company_id=? "
            "AND record_id=(SELECT id FROM connector_records WHERE external_key='YS-P002' "
            "AND company_id=?)",
            (c.manager.firm_id, company_id, company_id),
        ).fetchone()[0]
    assert links == 0
    with c.db.transaction(actor=c.manager) as conn:
        pool = conn.execute(
            "SELECT title, source_ref FROM exception_pool_items "
            "WHERE firm_id=? AND company_id=? AND source_ref='YS-P002'",
            (c.manager.firm_id, company_id),
        ).fetchall()
    assert len(pool) == 1
    assert "重复计入" in pool[0]["title"]

    approval = import_rows(
        "weaver_oa_approval",
        "oa-approval.csv",
        OA_APPROVAL_HEADER,
        ["SP-P001,合成经办,综合部,100.00,2026-10-01,2026-10-02,已通过,合成审批"],
    )
    assert approval["state"] == "completed"
    paid_row = (
        "FK-P001,SP-P001,合成供应商,SUP-P1,62220001,100.00,2026-10-15,none,INV-P001,"
        ",YS-01,100.00,6602,1002,https://example.test/oa/fk-p001"
    )
    paid = import_rows(
        "weaver_oa_paid",
        "oa-paid-1.csv",
        OA_PAID_HEADER,
        [paid_row],
        book_id=c.book["id"],
    )
    paid_detail = service.get_import(c.manager, paid["id"])
    assert paid_detail["rows"][0]["state"] == "accepted"
    assert paid_detail["rows"][0]["code"] != "exception"

    duplicate_paid_row = (
        "FK-P002,SP-P001,合成供应商,SUP-P1,62220001,100.00,2026-10-15,none,INV-P001,"
        ",YS-01,100.00,6602,1002,https://example.test/oa/fk-p002"
    )
    duplicate = import_rows(
        "weaver_oa_paid",
        "oa-paid-2.csv",
        OA_PAID_HEADER,
        [duplicate_paid_row],
        book_id=c.book["id"],
    )
    duplicate_detail = service.get_import(c.manager, duplicate["id"])
    assert duplicate_detail["rows"][0]["state"] == "accepted"
    assert duplicate_detail["rows"][0]["code"] == "exception"
    assert "不得再次触发付款" in duplicate_detail["rows"][0]["message"]
    assert "阻断付款台账落账" in duplicate_detail["rows"][0]["message"]
    with c.db.transaction(actor=c.manager) as conn:
        entries = conn.execute(
            "SELECT source_ref, amount_cents FROM payment_ledger_entries "
            "WHERE firm_id=? AND company_id=? AND book_id=? AND source_type='oa_paid_list'",
            (c.manager.firm_id, company_id, c.book["id"]),
        ).fetchall()
    assert [row["source_ref"] for row in entries] == ["weaver_oa_paid:FK-P001"]
    assert sum(int(row["amount_cents"]) for row in entries) == 10000


def test_fixed_synthetic_baseline_manual_expectations_two_companies(business):
    c = business
    dataset = json.loads(FIXTURE.read_text(encoding="utf-8"))
    expected = dataset["manual_expected"]
    assert dataset["data_classification"] == "synthetic_fictional_not_real_customer"
    assert {item["company_key"] for item in dataset["companies"]} == {"SYN-A", "SYN-B"}
    assert len(dataset["roles"]) == 5 and dataset["outsider"] == "O"
    # 人工独立预期不依赖被测模块计算：两个公司共用同名对象/同单号/同审批号/同发票号。
    company_a, company_b = dataset["companies"]
    assert company_a["counterparty"] == company_b["counterparty"]
    assert company_a["contract_no"] == company_b["contract_no"] == "HT-2026-001"
    assert company_a["receivable_no_1"] == company_b["receivable_no_1"] == "YS-2026-011"
    assert company_a["bank_account"] != company_b["bank_account"]
    assert (
        int(company_a["opening_receivable"]["amount"].replace(".", ""))
        + int(company_b["opening_receivable"]["amount"].replace(".", ""))
        == expected["prior_debt_2026_11_total_cents"]
    )
    assert dataset["periods"] == ["2026-11", "2026-12", "2027-01"]
    assert len(dataset["channel_rows"]) * len(dataset["companies"]) == expected["rows_total"]
    assert len(dataset["channel_rows"]) == expected["rows_per_company"]

    books = {}
    for company in dataset["companies"]:
        target = c.company if company["company_key"] == "SYN-A" else c.other
        book = c.ledger.create_book(
            c.manager,
            BookCreate(
                name=f"{company['company_key']} 合成基线账套",
                period="2026-12",
                company_id=target["id"],
            ),
        )
        books[company["company_key"]] = (target["id"], book["id"])

    service = ConnectorService(c.db)
    for company in dataset["companies"]:
        company_id, book_id = books[company["company_key"]]
        for index, row in enumerate(dataset["channel_rows"], 1):
            channel = row["channel"]
            header = ",".join(dataset["headers"][channel])
            line = ",".join(str(row["cells"][name]) for name in dataset["headers"][channel])
            imported = service.create_import(
                c.manager,
                ImportCreate(
                    company_id=company_id,
                    channel=channel,
                    book_id=book_id if channel == "weaver_oa_paid" else None,
                    sync_mode="incremental",
                    filename=f"{company['company_key']}-{index:02d}-{channel}.csv",
                    content=_csv(header, [line]),
                    idempotency_key=f"p0-01-{company['company_key']}-{index:02d}-{channel}",
                    auto_run=True,
                ),
            )
            assert imported["state"] == "completed", (company["company_key"], channel, imported)
            detail = service.get_import(c.manager, imported["id"])
            assert len(detail["rows"]) == 1
            assert detail["rows"][0]["state"] == "accepted", (channel, detail["rows"][0])
            assert detail["rows"][0]["code"] != "exception", (channel, detail["rows"][0])

    with c.db.transaction(actor=c.manager) as conn:
        rows = conn.execute(
            "SELECT company_id, channel, external_key, record_json FROM connector_records "
            "WHERE firm_id=? ORDER BY company_id, channel, external_key",
            (c.manager.firm_id,),
        ).fetchall()
        voucher_count = conn.execute(
            "SELECT COUNT(*) FROM vouchers WHERE book_id IN (?,?)",
            (books["SYN-A"][1], books["SYN-B"][1]),
        ).fetchone()[0]
        journal_line_count = conn.execute(
            "SELECT COUNT(*) FROM voucher_lines WHERE voucher_id IN "
            "(SELECT id FROM vouchers WHERE book_id IN (?,?))",
            (books["SYN-A"][1], books["SYN-B"][1]),
        ).fetchone()[0]
        payment_entries = conn.execute(
            "SELECT company_id, amount_cents FROM payment_ledger_entries "
            "WHERE firm_id=? AND source_type='oa_paid_list' AND status='imported'",
            (c.manager.firm_id,),
        ).fetchall()
    assert len(rows) == expected["rows_total"], {
        cid: [row["channel"] for row in rows if row["company_id"] == cid]
        for cid in {row["company_id"] for row in rows}
    }
    by_company = {}
    totals = {}
    for row in rows:
        by_company[row["company_id"]] = by_company.get(row["company_id"], 0) + 1
        record = json.loads(row["record_json"])
        totals[row["channel"]] = totals.get(row["channel"], 0) + int(record.get("amount_cents", 0))
    assert len(by_company) == 2
    assert sorted(by_company.values()) == [expected["rows_per_company"]] * 2
    assert totals["chuguan_contract"] == expected["contract_total_cents"]
    assert totals["chuguan_receivable"] == expected["receivable_total_cents"]
    assert totals["chuguan_receipt"] == expected["receipt_total_cents"]
    assert totals["chuguan_settlement"] == expected["settlement_total_cents"]
    assert totals["weaver_oa_paid"] == expected["oa_paid_total_cents"]
    assert voucher_count == expected["voucher_count"]
    assert journal_line_count == expected["journal_line_count"]
    assert (
        len(payment_entries) == 2
        and sum(int(item["amount_cents"]) for item in payment_entries)
        == expected["oa_paid_total_cents"]
    )
    assert len({row["company_id"] for row in rows}) == 2
    keys_by_company = {}
    for row in rows:
        keys_by_company.setdefault(row["company_id"], set()).add(
            (row["channel"], row["external_key"])
        )
    assert keys_by_company[books["SYN-A"][0]] == keys_by_company[books["SYN-B"][0]]
    assert expected["differences"] == 0 and expected["cross_company_merge_suppression"] == 0


def test_five_independent_roles_and_outsider_isolation(business):
    c = business
    directory = DirectoryService(c.db)
    access = AccessControl()
    roles = {
        "A": ("reviewer", "viewer"),
        "B": ("operator", "editor"),
        "C": ("operator", "editor"),
        "D": ("operator", "viewer"),
        "E": ("reviewer", "reviewer"),
    }
    actors = {}
    for code, (firm_role, book_role) in roles.items():
        identity = SimpleNamespace(
            user_id=f"syn-{code.lower()}",
            display_name=f"合成岗位{code}",
            email=f"syn-{code.lower()}@example.test",
        )
        directory.register_identity(identity)
        directory.grant_firm_member(
            c.manager, FirmMemberGrant(email=identity.email, role=firm_role)
        )
        directory.grant_book_member(
            c.manager, c.book["id"], identity.user_id, BookMemberGrant(role=book_role)
        )
        actors[code] = Actor(identity.user_id, c.manager.firm_id)
    assert len({actor.user_id for actor in actors.values()}) == 5

    outsider_identity = SimpleNamespace(
        user_id="syn-outsider",
        display_name="合成越权旁观",
        email="syn-outsider@example.test",
    )
    directory.register_identity(outsider_identity)
    outsider_firm = directory.create_firm(
        outsider_identity.user_id, FirmCreate(name="合成旁观事务所（虚构）")
    )
    outsider = Actor(outsider_identity.user_id, outsider_firm["id"])

    with c.db.transaction(actor=c.manager) as conn:
        assert access.book(conn, actors["B"], c.book["id"], "edit")
        assert access.book(conn, actors["E"], c.book["id"], "review")
        assert access.book(conn, actors["A"], c.book["id"], "read")
        with pytest.raises(AccountingError):
            access.book(conn, actors["A"], c.book["id"], "edit")
        with pytest.raises(AccountingError):
            access.book(conn, actors["D"], c.book["id"], "edit")
        with pytest.raises(AccountingError):
            access.book(conn, outsider, c.book["id"], "read")
        with pytest.raises(AccountingError):
            access.company(conn, outsider, c.company["id"])


def test_local_preference_cannot_change_formal_rules_or_server_path(business):
    # 服务端正式规则只认版本化表与授权接口，客户端本地键不是规则来源。
    c = business
    service = FscCaliberService(c.db)
    second = _second_manager(c.db, c.manager)
    company_id = c.company["id"]
    rule = _activate(service, c.manager, second, company_id, _rule_payload(), doc_no="DOC-LOCAL")
    assert rule["rule"]["status"] == "active"
    assert rule["rule"]["authority_source"] == "contract_and_receivable"
    # 无生效期间时本地偏好无法把未知来源变成已完成/默 0。
    result = service.evaluate(
        c.manager,
        company_id,
        CaliberEvaluateRequest(
            subject="income_confirmation",
            period="2026-11",
            facts={
                "business_key": {"company_id": company_id, "document_no": "DOC-LOCAL"},
                "authority_source": "local_preference",
                "evidence": ["signed_contract"],
                "preparer": "maker",
                "reviewer": "reviewer",
                "pending_action": "review",
                "amount_cents": None,
            },
        ),
    )
    assert result["allowed"] is False and result["blocked"] is True
    assert result["amount_cents"] is None
    assert result["code"] == "no_active_rule"
    # 本地规则对象与正式服务端规则不是同一版本/存储。
    with c.db.transaction(actor=c.manager) as conn:
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        }
    assert "fsc_caliber_rules" in tables
    assert not any(
        name.startswith("fsc_") and ("preference" in name or "triage" in name) for name in tables
    )


def test_http_rule_trial_and_self_approval_rejected(tmp_path):
    app = create_app(tmp_path / "p0-01-http.db", seed=True)
    with _http_client(app) as client:
        headers = _http_auth(client, "accountant")
        books = client.get("/api/workbench", headers=headers).json()["books"]
        book = books[0]
        company_id = book["company_id"]
        payload = _rule_payload(
            period_from=book["period"],
            period_to=book["period"],
        ).model_dump()
        created = client.post(
            f"/api/fsc/caliber/rules?company_id={company_id}",
            json=payload,
            headers=headers,
        )
        assert created.status_code == 201, created.text
        rule_id = created.json()["id"]
        trial = client.post(
            f"/api/fsc/caliber/rules/{rule_id}/trial",
            json={
                "samples": [
                    _valid_sample(
                        business_key={"company_id": company_id, "document_no": "DOC-HTTP"},
                    )
                ],
                "note": "HTTP 试算",
            },
            headers=headers,
        )
        assert trial.status_code == 200, trial.text
        assert trial.json()["rule"]["status"] == "trialed"
        self_confirm = client.post(
            f"/api/fsc/caliber/rules/{rule_id}/confirm",
            json={"note": "试算者自批"},
            headers=headers,
        )
        assert self_confirm.status_code == 403, self_confirm.text
        assert "另一名授权人" in self_confirm.text
        detail = client.get(f"/api/fsc/caliber/rules/{rule_id}", headers=headers)
        assert detail.status_code == 200
        assert detail.json()["rule"]["status"] == "trialed"
        assert detail.json()["rule"]["confirmed_by"] is None


def test_caliber_writes_use_company_scope_and_keep_authorization(docs):
    """V2-P0-01 写锁回归：六个口径写事务均为企业级写锁并保持管理授权校验。"""

    c = docs
    service = FscCaliberService(c.db)
    second = _second_manager(c.db, c.manager)
    company_id = _company_id(c)
    payload = _rule_payload()
    denied = None
    try:
        service.create_draft(c.creator, company_id, payload)
    except AccountingError as exc:
        denied = exc
    assert denied is not None and denied.status == 403

    document = _approved_document(c, summary="P0-01 企业级写锁绑定单据")
    calls: list[dict] = []
    original = c.db.transaction

    def wrapper(*args, **kwargs):
        if kwargs.get("write"):
            calls.append(dict(kwargs))
        return original(*args, **kwargs)

    c.db.transaction = wrapper
    try:
        draft = service.create_draft(c.manager, company_id, payload)
        service.trial(
            c.manager,
            draft["id"],
            CaliberTrialRequest(samples=[_valid_sample()], note="写锁回归试算"),
        )
        service.confirm(second, draft["id"])
        activated = service.activate(second, draft["id"])
        assert activated["rule"]["status"] == "active"
        binding = service.bind_document(
            c.creator,
            c.book["id"],
            document["id"],
            CaliberBindRequest(subject="income_confirmation", period="2026-10"),
        )
        assert binding["binding"]["rule_version"] == 1
        deactivated = service.deactivate(second, draft["id"])
        assert deactivated["status"] == "inactive"
    finally:
        c.db.transaction = original

    assert len(calls) == 6
    assert [call.get("write_scope") for call in calls] == ["company"] * 6
    assert [call.get("company_id") for call in calls] == [company_id] * 6
    assert all(call.get("actor") is not None for call in calls)
