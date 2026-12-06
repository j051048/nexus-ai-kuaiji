"""P0-02B: red/void/unknown invoices stay outside the blue-invoice path and
specific tax rates need an effective, approved, applicable basis.

The scanned-image path uses the explicit FakeProvider fixture; nothing here
talks to a real supplier, bank, tax bureau or customer channel.
"""
from pathlib import Path
from uuid import uuid4

import pytest

from app.accounting.domain import AccountingError
from app.assistant.models import ConversationCreate, TurnCreate
from app.tax.policy_items import TaxPolicyItemService, TaxPolicyItemWrite
from app.tax.workpaper import TaxWorkpaperService
from test_intelligence_workflow import ai_case, create_event, extract, handoff, propose, draft
from test_model_cost_workflow import cost_case  # noqa: F401 - chat_case depends on it
from test_stage15_assistant_meter import chat_case


XML_FIXTURE = Path(__file__).parent / "fixtures/stage16_SYNTHETIC_einvoice_0_3.xml"


def xml_bytes():
    return XML_FIXTURE.read_bytes()


def statuses(detail):
    return [
        issue
        for issue in detail["findings"]
        if issue["code"].endswith("_invoice_status") or issue["code"] == "case_pending"
    ]


def scanned_status(ai_case, status):
    event = create_event(ai_case)
    ai_case.provider.document = {
        **ai_case.provider.document,
        "invoice_status": status,
    }
    run = extract(ai_case, event)
    assert run["status"] == "succeeded"
    return event, run


def test_normal_scanned_invoice_is_the_clean_control(ai_case):
    event, _ = scanned_status(ai_case, "normal")
    detail = ai_case.intelligence.reconcile(ai_case.actors["finance"], event["id"])
    assert not [issue for issue in detail["findings"] if issue["code"].endswith("_invoice_status")]


@pytest.mark.parametrize("status", ["red", "void", "unknown"])
def test_scanned_red_void_or_unknown_invoice_blocks_until_a_human_resolves_it(ai_case, status):
    event, run = scanned_status(ai_case, status)
    detail = ai_case.intelligence.reconcile(ai_case.actors["finance"], event["id"])
    issue = next(
        item for item in detail["findings"] if item["code"].endswith("_invoice_status")
    )
    assert issue["severity"] == "blocking" and issue["resolved"] is False
    assert issue["payload"]["invoice_status"] == status
    assert "原票" in issue["payload"]["message"]

    # The positive model answer (gross 0.30) cannot turn the document into a
    # normal blue invoice: handoff may create a draft, but a proposal is
    # parked on case_pending until the accountant resolves the status issue.
    receipt = handoff(ai_case, event)
    initial = draft(ai_case, receipt["draft_id"])
    with pytest.raises(AccountingError) as blocked:
        propose(ai_case, initial["id"], key=f"blocked-{status}-key")
    assert blocked.value.status == 409
    assert "状态未识别" in blocked.value.detail and "不可判定" in blocked.value.detail

    resolved = ai_case.intelligence.resolve(
        ai_case.actors["accountant"],
        issue["id"],
        "红字/作废状态已按冲销调整流程人工确认，并核对原票",
    )
    assert resolved["resolved"] is True
    accepted = propose(ai_case, draft(ai_case, receipt["draft_id"])["id"], key=f"accepted-{status}-key")
    assert accepted["status"] == "succeeded"


def test_xml_normal_invoice_declares_normal_status_and_red_or_unknown_is_rejected():
    from app.intelligence.checks import extraction_checks
    from app.intelligence.structured import parse_invoice_xml, StructuredError

    output = parse_invoice_xml(xml_bytes())
    document = output.result.data.documents[0]
    assert document.invoice_status == "normal"
    assert (
        extraction_checks(
            [document.model_dump()], [1], {1: output.pages[0].native_text}
        )
        == []
    )
    for label in ("N", "X"):
        red = xml_bytes().replace(
            b"<InIssuType><LabelCode>Y</LabelCode>",
            ("<InIssuType><LabelCode>" + label + "</LabelCode>").encode(),
        )
        with pytest.raises(StructuredError) as denied:
            parse_invoice_xml(red)
        assert denied.value.code == "structured_red_invoice"


def ask_tax_rate(case, question, actor=None, before_run=None):
    actor = actor or case.manager
    conversation = case.chat_service.create(
        actor,
        ConversationCreate(
            company_id=case.company["id"],
            title="税率依据",
            idempotency_key=uuid4().hex,
        ),
    )["conversation"]
    turn = case.chat_service.enqueue(
        actor,
        conversation["id"],
        TurnCreate(
            question=question,
            expected_scope_version=1,
            idempotency_key=uuid4().hex,
        ),
    )["turn"]
    if before_run is not None:
        before_run()
    case.chat_worker.run_once()
    return case.chat_service.turn(actor, conversation["id"], turn["id"])["turn"]


def profile(case, period="2026-08"):
    return TaxWorkpaperService(case.db).set_profile(
        case.manager,
        case.book["id"],
        {
            "taxpayer_type": "general",
            "filing_cycle": "monthly",
            "vat_rate_bp": 600,
            "surtax_rate_bp": 0,
            "effective_from": period,
            "reason": "合成税率测试档案，仅用于 P0-02B 验证",
        },
    )


def add_item(case, **changes):
    values = {
        "kind": "vat_output",
        "code": "VAT-6",
        "name": "合成 6% 销项",
        "basis_kind": "output_standard",
        "rate_bp": 600,
        "effective_from": "2026-08",
        "authority": "合成政策条目，仅测试",
        "approved_by": case.manager.user_id,
    }
    values.update(changes)
    return TaxPolicyItemService(case.db).add(
        case.manager, case.book["id"], [TaxPolicyItemWrite(**values)]
    )


def turn_code(case, turn):
    with case.db.transaction() as conn:
        return conn.execute(
            "SELECT error_code FROM assistant_turns WHERE id=?", (turn["id"],)
        ).fetchone()[0]


def assert_no_model_call(case, turn, code):
    assert case.chat_provider.calls == 0
    assert turn["status"] == "succeeded", (turn["error_code"], turn["error_detail"])
    assert turn["reply"] is not None
    assert turn_code(case, turn) == code


def test_rate_question_without_period_asks_for_the_period(chat_case):
    case = chat_case
    turn = ask_tax_rate(case, "增值税税率是多少？")
    assert_no_model_call(case, turn, "tax_rate_missing_period")
    assert "YYYY-MM" in turn["reply"]["answer"] and "期间" in turn["reply"]["answer"]


def test_rate_question_without_an_effective_taxpayer_profile_is_refused(chat_case):
    case = chat_case
    turn = ask_tax_rate(case, "2026年7月增值税税率是多少？")
    assert_no_model_call(case, turn, "tax_rate_missing_taxpayer")
    assert "纳税人档案" in turn["reply"]["answer"]


def test_rate_question_with_a_profile_but_no_policy_basis_is_refused(chat_case):
    case = chat_case
    profile(case)
    turn = ask_tax_rate(case, "2026年9月增值税税率是多少？")
    assert_no_model_call(case, turn, "tax_rate_missing_basis")
    assert "政策依据" in turn["reply"]["answer"]


def test_conflicting_versions_of_the_same_rate_are_not_guessed(chat_case):
    case = chat_case
    profile(case)
    add_item(case, code="VAT-6", rate_bp=600, effective_from="2026-07")
    add_item(case, code="VAT-6", rate_bp=1300, effective_from="2026-08")
    turn = ask_tax_rate(case, "2026年9月增值税税率是多少？")
    assert_no_model_call(case, turn, "tax_rate_conflict")
    assert "冲突" in turn["reply"]["answer"]


def test_multiple_rates_require_business_type_confirmation(chat_case):
    case = chat_case
    profile(case)
    add_item(case, code="VAT-6", rate_bp=600)
    add_item(case, code="VAT-13", rate_bp=1300, name="合成 13% 销项")
    turn = ask_tax_rate(case, "2026年9月增值税税率是多少？")
    assert_no_model_call(case, turn, "tax_rate_ambiguous")
    assert "多档" in turn["reply"]["answer"]


def test_grounded_rate_uses_the_effective_approved_item(chat_case):
    case = chat_case
    profile(case)
    add_item(case, code="VAT-6", rate_bp=600, authority="合成财税公告 2026 年第 1 号")
    turn = ask_tax_rate(case, "2026年9月增值税税率是多少？")
    assert_no_model_call(case, turn, "tax_rate_grounded")
    answer = turn["reply"]["answer"]
    assert "6%" in answer and "合成财税公告 2026 年第 1 号" in answer
    assert "2026-09" in answer
    assert "复核" in answer


def test_grounded_rate_does_not_need_the_model_to_be_available(chat_case):
    case = chat_case
    profile(case)
    add_item(case)

    def lose_model():
        case.chat_provider.available = False

    turn = ask_tax_rate(case, "2026年9月增值税税率是多少？", before_run=lose_model)
    assert case.chat_provider.calls == 0
    assert turn["status"] == "succeeded", (turn["error_code"], turn["error_detail"])
    assert turn_code(case, turn) == "tax_rate_grounded"
