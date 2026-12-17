"""OPT08：助手与集团进度只读消费已验证外部税务事实。

覆盖：
* 助手本地税务状态问答只读取 tax_workbench.facts 统一投影，不调用模型；
* 本地确认申报表绝不被描述为已申报；仅在独立核验外部申报回执后可按已申报口径，
  撤销核验后立即回落；
* 集团概览快照与聚焦企业明细携带的 tax_filing 只反映经核验的外部事实，
  未核验时本地确认仅标记 local_confirmed_only，不得出现外部申报成功表述；
* 月结驾驶舱税务节点同源使用统一投影，不因本地确认而标记已申报或已完成；
* 上述读取不写入税务台账、不新建第二套申报台账。
"""

import json

from app.accounting.models import BookMemberGrant
from app.accounting.service import AccountingService
from app.business.service import BusinessService
from app.cases.service import CaseService
from app.monthly.workbench import MonthlyWorkbenchService
from test_ak02_assistant_context import run, runtime, thread, transmitted_pack
from test_business import business  # noqa: F401  (pytest fixture re-export)
from test_opt08_tax_external_facts import (  # noqa: F401  (pytest fixtures/helpers)
    VAT_TEMPLATE,
    case,
    tax,
    _confirm_return,
    _generate_return,
    _prepare_template,
    _prepare_workpaper,
    _register_receipt,
    _verify_receipt,
)
from test_tax_workpaper import invoices, profile, row

FILING_QUESTION = "本月增值税申报状态怎么样"
GROUP_QUESTION = "集团各公司本月经营和申报情况"
_TAX_TABLES = (
    "tax_return_runs",
    "tax_filing_receipts",
    "tax_external_verifications",
    "tax_filings",
    "tax_workpapers",
)


def _tax_counts(case):
    with case.db.transaction() as conn:
        return {
            table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in _TAX_TABLES
        }


def _read_only_run(case, c, conv, text):
    before = _tax_counts(case)
    turn = run(c, conv, text)
    assert _tax_counts(case) == before, "assistant reads must not write tax ledger rows"
    return turn


def _fact(pack, key):
    return next(row["value"] for row in pack["facts"] if row["key"] == key)


def _overview_book_entry(pack, case):
    overview = _fact(pack, "group_overview")
    company = next(
        item for item in overview["companies"] if item["company_id"] == case.company["id"]
    )
    return next(bk for bk in company["books"] if bk["book_id"] == case.book["id"])


def test_assistant_local_tax_lane_reads_verified_facts_without_model(case):
    c = runtime(case)
    conv = thread(c, book_ids=[c.book])
    period = case.book["period"]

    initial = _read_only_run(case, c, conv, FILING_QUESTION)
    assert initial["status"] == "succeeded"
    assert c.requests == [], "local tax status lane must not call the model"
    answer = initial["reply"]["answer"]
    assert f"{period} 税款申报状态" in answer
    assert "增值税：尚未完成本地确认" in answer
    assert "不能视为已申报" in answer
    assert "本地确认不等同于已申报" in answer

    _prepare_workpaper(case)
    _prepare_template(case, "vat")
    draft = _generate_return(case, "vat")
    ret = _confirm_return(case, draft)

    local_only = _read_only_run(case, c, conv, FILING_QUESTION)
    assert local_only["status"] == "succeeded" and c.requests == []
    answer = local_only["reply"]["answer"]
    assert "增值税：仅完成本地确认" in answer
    assert "本地确认不等同于已申报，不能当作申报成功" in answer
    assert "外部申报回执已通过独立核验" not in answer
    assert "可按已申报口径" not in answer

    receipt = _register_receipt(case, ret, "filing", "OPT08-ASSIST-FILE-1", "30.00")
    _verify_receipt(case, receipt)
    verified = _read_only_run(case, c, conv, FILING_QUESTION)
    assert verified["status"] == "succeeded" and c.requests == []
    answer = verified["reply"]["answer"]
    assert "增值税：外部申报回执已通过独立核验（申报表 v1），可按已申报口径" in answer
    assert "不代表已完成缴款" in answer
    assert "仅完成本地确认" not in answer

    _verify_receipt(case, receipt, decision="revoked", note="回执编号录入有误，撤销核验")
    revoked = _read_only_run(case, c, conv, FILING_QUESTION)
    assert revoked["status"] == "succeeded" and c.requests == []
    answer = revoked["reply"]["answer"]
    assert "增值税：外部申报回执核验已撤销，不能视为已申报" in answer
    assert "可按已申报口径" not in answer


def test_assistant_group_overview_and_focused_company_use_verified_facts(case):
    c = runtime(case)
    conv = thread(c, book_ids=[c.book])
    _prepare_workpaper(case)
    _prepare_template(case, "vat")
    draft = _generate_return(case, "vat")
    ret = _confirm_return(case, draft)

    local_turn = _read_only_run(case, c, conv, GROUP_QUESTION)
    assert local_turn["status"] == "succeeded"
    pack = transmitted_pack(c)
    filing = _overview_book_entry(pack, case)["tax_filing"]
    assert filing["period"] == case.book["period"]
    assert filing["vat_local_confirmed"] is True
    assert filing["vat_external_verified"] is False
    assert filing["external_filing_verified"] is False
    assert filing["externally_filed"] is False
    assert filing["local_confirmed_only_kinds"] == ["vat"]
    assert filing["external_verified_kinds"] == []
    assert filing["states"]["vat"] == "local_confirmed_only"
    assert filing["states"]["surtax"] == "not_confirmed"
    assert "本地确认不等同于已申报" in filing["note"]
    assert "外部申报回执已通过独立核验" not in json.dumps(pack, ensure_ascii=False)

    # 聚焦企业明细：对第二家企业同样只消费统一投影（仅核验过的外部回执计为已申报）
    case.directory.grant_book_member(
        case.manager,
        case.other_book["id"],
        case.actor_accountant.user_id,
        BookMemberGrant(role="reviewer"),
    )
    other_id = case.other_book["id"]
    case.tax.set_profile(case.manager, other_id, profile())
    invoices(case, [row("output", 100_000, 3_000)], book=case.other_book, tag="2")
    other_paper = case.tax.generate(case.actor_accountant, other_id, "2026-10", "第二企业底稿")
    case.tax.review(case.manager, other_id, other_paper["id"], "第二企业底稿已核对", 1)
    wb = case.workbench
    other_template = wb.create_template(
        case.manager, {"book_id": other_id, **{**VAT_TEMPLATE, "template_key": "vat-opt08-focus"}}
    )["template"]
    wb.create_basis(
        case.manager,
        {
            "book_id": other_id,
            "tax_kind": "vat",
            "name": "第二企业增值税月报口径",
            "filing_cycle": "monthly",
            "template_id": other_template["id"],
            "applicable_from": "2026-01",
            "reason": "OPT08 聚焦企业申报口径",
            "policy_entry_ids": [],
        },
    )
    other_draft = wb.generate_return(
        case.actor_accountant,
        {"book_id": other_id, "tax_kind": "vat", "reason": "生成第二企业申报表草稿"},
    )["return"]
    other_ret = wb.confirm_return(
        case.manager,
        other_draft["id"],
        {
            "book_id": other_id,
            "expected_version": other_draft["version_no"],
            "confirmed": True,
            "note": "已核对第二企业申报表",
        },
    )["return"]
    other_receipt = wb.register_receipt(
        case.actor_accountant,
        {
            "book_id": other_id,
            "return_id": other_ret["id"],
            "receipt_type": "filing",
            "external_ref": "OPT08-FOCUS-FILE-1",
            "occurred_at": "2026-11-05",
            "amount": "30.00",
            "note": "第二企业外部回执合成测试",
            "confirmed": True,
        },
    )["receipt"]
    wb.verify_receipt(
        case.manager,
        {
            "book_id": other_id,
            "receipt_id": other_receipt["id"],
            "decision": "verified",
            "confirmed": True,
            "note": "核验无误",
        },
    )
    focused_conv = thread(c, book_ids=[c.book])
    focused_turn = _read_only_run(case, c, focused_conv, f"请汇总{case.other['name']}本月经营情况")
    assert focused_turn["status"] == "succeeded"
    focused_pack = transmitted_pack(c)
    focused = _fact(focused_pack, "focused_company")
    assert focused["company_id"] == case.other["id"]
    focus_book = next(bk for bk in focused["books"] if bk["id"] == other_id)
    focus_filing = focus_book["tax_filing"]
    assert focus_filing["vat_local_confirmed"] is True
    assert focus_filing["vat_external_verified"] is True
    assert focus_filing["external_filing_verified"] is False  # 附加税费未本地确认/核验
    assert focus_filing["externally_filed"] is True
    assert focus_filing["states"]["vat"] == "external_verified"
    assert focus_filing["states"]["surtax"] == "not_confirmed"
    assert "本地确认不等同于已申报" in focus_filing["note"]

    receipt = _register_receipt(case, ret, "filing", "OPT08-ASSIST-FILE-2", "30.00")
    _verify_receipt(case, receipt)
    vat_turn = _read_only_run(case, c, conv, GROUP_QUESTION)
    assert vat_turn["status"] == "succeeded"
    vat_filing = _overview_book_entry(transmitted_pack(c), case)["tax_filing"]
    assert vat_filing["vat_external_verified"] is True
    assert vat_filing["external_filing_verified"] is False  # 附加税费尚未核验
    assert vat_filing["externally_filed"] is True
    assert vat_filing["external_verified_kinds"] == ["vat"]
    assert vat_filing["local_confirmed_only_kinds"] == []
    assert vat_filing["states"]["vat"] == "external_verified"
    assert vat_filing["states"]["surtax"] == "not_confirmed"
    assert "本地确认不等同于已申报" in vat_filing["note"]

    _prepare_template(case, "surtax")
    surtax_draft = _generate_return(case, "surtax")
    assert surtax_draft["total_cents"] == 360
    surtax_ret = _confirm_return(case, surtax_draft)
    surtax_receipt = _register_receipt(case, surtax_ret, "filing", "OPT08-ASSIST-FILE-3", "3.60")
    _verify_receipt(case, surtax_receipt)
    both_turn = _read_only_run(case, c, conv, GROUP_QUESTION)
    assert both_turn["status"] == "succeeded"
    both_filing = _overview_book_entry(transmitted_pack(c), case)["tax_filing"]
    assert both_filing["vat_external_verified"] is True
    assert both_filing["surtax_external_verified"] is True
    assert both_filing["external_filing_verified"] is True
    assert both_filing["external_verified_kinds"] == ["vat", "surtax"]
    assert both_filing["states"] == {"vat": "external_verified", "surtax": "external_verified"}


def test_close_cockpit_tax_node_uses_verified_external_facts(case):
    def cockpit():
        business_service = BusinessService(case.db)
        service = MonthlyWorkbenchService(
            case.db,
            AccountingService(case.db),
            business_service,
            CaseService(case.db, business_service),
        )
        return service.cockpit(case.manager, case.book["period"])

    def tax_node(result):
        item = next(it for it in result["items"] if it["book_id"] == case.book["id"])
        return next(node for node in item["nodes"] if node["key"] == "tax")

    initial = tax_node(cockpit())
    assert initial["status"] == "not_started"
    assert initial["counts"]["vat"] == "not_filed"

    _prepare_workpaper(case)
    _prepare_template(case, "vat")
    draft = _generate_return(case, "vat")
    ret = _confirm_return(case, draft)
    local = tax_node(cockpit())
    assert local["status"] == "in_progress"
    assert local["status"] != "complete"
    assert local["counts"]["vat"] == "not_filed"
    assert local["counts"]["vat_external_verified"] is False
    assert local["counts"]["vat_paid_state"] == "unpaid"
    assert local["counts"]["surtax"] == "not_filed"

    receipt = _register_receipt(case, ret, "filing", "OPT08-ASSIST-COCKPIT-1", "30.00")
    _verify_receipt(case, receipt)
    filed = tax_node(cockpit())
    assert filed["status"] == "in_progress"
    assert filed["counts"]["vat"] == "filed"
    assert filed["counts"]["vat_external_verified"] is True
    assert filed["counts"]["surtax"] == "not_filed"
    assert filed["counts"]["vat_paid_state"] == "unpaid"
