"""Deterministic book financials, group overview snapshots and grounded number whitelist checks."""

import json
from uuid import uuid4

import pytest

from app.accounting.models import (
    ApprovalRequest,
    BookCreate,
    BookMemberGrant,
    CompanyCreate,
    DraftUpdate,
    ImportRequest,
    SourceRow,
)
from test_ak02_assistant_context import run, runtime, thread, transmitted_pack
from test_ak03_assistant_facts import configure, reply
from test_business import business  # noqa: F401


def _seed_book(case, book_id, period, rows):
    case.ledger.import_sources(
        case.manager,
        book_id,
        ImportRequest(
            source_name="银行对账单",
            rows=[
                SourceRow(
                    external_id=f"{book_id}:{idx:04d}",
                    date=f"{period}-{day:02d}",
                    description=desc,
                    counterparty=party,
                    amount=amount,
                    direction=direction,
                    evidence_ref=f"EV-{period}-{idx:03d}",
                )
                for idx, (day, desc, party, amount, direction) in enumerate(rows, start=1)
            ],
        ),
    )
    case.ledger.suggestions(case.manager, book_id)
    return case.ledger.get_book(case.manager, book_id)["drafts"]


def test_book_snapshot_and_grounded_analysis_publish_verified_reply(business):
    book = business.ledger.create_book(
        business.manager,
        BookCreate(name="宁波澄光2026年12月账套", period="2026-12", company_id=business.company["id"]),
    )
    drafts = _seed_book(
        business,
        book["id"],
        "2026-12",
        [
            (5, "客户销售回款", "华东制造集团", "670303.97", "income"),
            (10, "员工工资发放", "全员薪酬户", "242320.00", "expense"),
            (12, "供应商货款", "宏远精密材料", "82940.00", "expense"),
            (15, "办公房租", "园区物业公司", "37180.00", "expense"),
        ],
    )
    # 复核前两笔凭证，保留后两笔为待复核状态（按收支方向补齐银行存款平衡分录，再由独立复核人 accountant 复核）
    business.directory.grant_book_member(
        business.manager, book["id"], business.actors["accountant"].user_id, BookMemberGrant(role="reviewer")
    )
    accounts = business.ledger.get_book(business.manager, book["id"])["accounts"]
    bank_code = next(row["code"] for row in accounts if row["code"].startswith("1002"))
    income_code = next(
        row["code"] for row in accounts if row["code"].startswith(("5001", "6001")) or row["code"] != bank_code
    )
    expense_code = next(
        row["code"] for row in accounts if row["code"].startswith(("5602", "6602", "5401")) or row["code"] != bank_code
    )
    for draft in drafts[:2]:
        if draft["description"] == "客户销售回款":
            lines = [
                {"account_code": bank_code, "debit": draft["source_amount"], "credit": "0.00"},
                {"account_code": income_code, "debit": "0.00", "credit": draft["source_amount"]},
            ]
        else:
            lines = [
                {"account_code": expense_code, "debit": draft["source_amount"], "credit": "0.00"},
                {"account_code": bank_code, "debit": "0.00", "credit": draft["source_amount"]},
            ]
        updated = business.ledger.update_draft(
            business.manager,
            book["id"],
            draft["id"],
            DraftUpdate(
                expected_version=draft["version"],
                description=draft["description"],
                lines=lines,
            ),
        )
        business.ledger.approve(
            business.actors["accountant"],
            book["id"],
            updated["id"],
            ApprovalRequest(expected_version=updated["version"]),
        )

    c = runtime(business)
    answer = (
        "### 1. 2026年12月收支汇总\n"
        "- 收入合计：**670,303.97 元**（约 67.03 万元）\n"
        "- 支出合计：**362,440.00 元**（约 36.24 万元）\n"
        "- 净结余：**307,863.97 元**（净结余率约 45.93%）\n\n"
        "### 2. 主要大额支出\n"
        "1. 员工工资发放：242,320.00 元（占总支出 66.86%）\n"
        "2. 供应商货款：82,940.00 元（占总支出 22.88%）\n"
        "3. 办公房租：37,180.00 元（占总支出 10.26%）\n"
        "前 2 笔大额支出合计 325,260.00 元（占总支出 89.74%）。\n\n"
        "### 3. 凭证进度\n"
        "共 4 份凭证：已复核 2 份、待复核 2 份。以上数据基于已入库有效流水汇总，未结账期间不代表审计利润，仍须会计复核。"
    )
    configure(c, reply([], fact_status="verified", answer=answer, citation_ids=["book:" + book["id"]]))
    conv = thread(c, book_ids=[book["id"]])
    result = run(c, conv, "请分析当前账套2026年12月的收支情况和主要支出")
    assert result["status"] == "succeeded"
    assert result["execution"]["validation"]["code"] == "verified"
    assert "670,303.97 元" in result["reply"]["answer"]
    assert "307,863.97 元" in result["reply"]["answer"]
    assert "242,320.00 元" in result["reply"]["answer"]

    pack = transmitted_pack(c)
    book_fact = next(row["value"] for row in pack["facts"] if row["key"] == "book:" + book["id"])
    assert book_fact["income_total"] == "670303.97"
    assert book_fact["expense_total"] == "362440.00"
    assert book_fact["net_cashflow"] == "307863.97"
    assert book_fact["active_source_count"] == 4
    assert len(book_fact["pending_drafts"]) == 2
    assert len(book_fact["top_sources"]) == 4


@pytest.mark.parametrize(
    "bad_answer",
    [
        "本月收入合计 888,888.00 元，支出合计 362,440.00 元。",
        "本月收入约 95 万元，整体现金流良好。",
        "员工工资发放 242,320.00 元，占总支出 88.88%。",
        "本月实现净利润 307,863.97 元，经营效益优秀。",
        "所有 4 份凭证已审核并导出完成，可以直接申报纳税。",
        "当前账套全部凭证已过账，无需复核。",
    ],
)
def test_grounded_financial_validator_blocks_hallucination_and_overclaim(business, bad_answer):
    book = business.ledger.create_book(
        business.manager,
        BookCreate(name="测试防幻觉账套", period="2026-12", company_id=business.company["id"]),
    )
    _seed_book(
        business,
        book["id"],
        "2026-12",
        [
            (5, "客户回款", "客户A", "670303.97", "income"),
            (10, "员工工资发放", "薪酬户", "242320.00", "expense"),
            (12, "供应商货款", "供应商B", "120120.00", "expense"),
        ],
    )
    c = runtime(business)
    configure(c, reply([], fact_status="verified", answer=bad_answer))
    conv = thread(c, book_ids=[book["id"]])
    result = run(c, conv, "分析当前账套收支明细")
    assert result["status"] == "succeeded"
    assert result["execution"]["validation"]["code"] == "invalid"
    assert "人工核对" in result["reply"]["answer"]
    assert "888,888" not in result["reply"]["answer"]
    assert "88.88%" not in result["reply"]["answer"]


def test_group_overview_snapshot_aggregates_authorized_and_isolates_unauthorized(business):
    third = business.directory.create_company(business.manager, CompanyCreate(name="第三缺报企业"))
    business.ledger.create_book(
        business.manager, BookCreate(name="第三企业旧期账套", period="2026-10", company_id=third["id"])
    )
    book1 = business.ledger.create_book(
        business.manager, BookCreate(name="第一企业12月账套", period="2026-12", company_id=business.company["id"])
    )
    book2 = business.ledger.create_book(
        business.manager, BookCreate(name="第二企业12月账套", period="2026-12", company_id=business.other["id"])
    )
    _seed_book(
        business,
        book1["id"],
        "2026-12",
        [
            (5, "销售回款", "客户甲", "500000.00", "income"),
            (10, "成本支出", "供应甲", "350000.00", "expense"),
        ],
    )
    _seed_book(
        business,
        book2["id"],
        "2026-12",
        [
            (6, "销售回款", "客户乙", "300000.00", "income"),
            (11, "成本支出", "供应乙", "220000.00", "expense"),
        ],
    )

    # 1. 拥有全部 3 家权限的负责人查询集团 2026-12 对比
    c_mgr = runtime(business, business.manager)
    group_answer = (
        "按当前账号授权范围，共 3 家活跃企业，其中 2 家已建 2026-12 账套，1 家（第三缺报企业）暂无 2026-12 账套（最新为 2026-10）：\n"
        "| 公司名称 | 收入合计（元） | 支出合计（元） | 净结余（元） |\n"
        "|---|---|---|---|\n"
        "| 第一客户企业 | 500,000.00 | 350,000.00 | 150,000.00 |\n"
        "| 第二客户企业 | 300,000.00 | 220,000.00 | 80,000.00 |\n\n"
        "2026-12 合计：收入 800,000.00 元，支出 570,000.00 元，净结余 230,000.00 元。"
        "第一客户企业净结余最高，比第二客户企业高出 70,000.00 元。"
        "以上数据不代表审计利润，请以会计复核为准。"
    )
    configure(c_mgr, reply([], fact_status="verified", answer=group_answer))
    conv_mgr = thread(c_mgr, book_ids=[book1["id"]])
    res_mgr = run(c_mgr, conv_mgr, "对比各家子公司2026年12月的收支和净结余情况，哪家净结余最高？")
    assert res_mgr["status"] == "succeeded"
    assert res_mgr["execution"]["validation"]["code"] == "verified"
    assert "800,000.00 元" in res_mgr["reply"]["answer"]
    assert "70,000.00 元" in res_mgr["reply"]["answer"]

    pack_mgr = transmitted_pack(c_mgr)
    overview = next(row["value"] for row in pack_mgr["facts"] if row["key"] == "group_overview")
    assert overview["target_period"] == "2026-12"
    assert overview["authorized_company_count"] == 3
    by_id = {row["company_id"]: row for row in overview["companies"]}
    assert by_id[third["id"]]["missing_target_period"] is True
    assert by_id[third["id"]]["books"] == []
    assert overview["period_totals"][0]["income_total"] == "800000.00"
    assert overview["period_totals"][0]["net_cashflow"] == "230000.00"

    # 2. 只有第一家公司权限的会计提出同样集团问题时，绝不泄露第二家或第三家企业信息
    business.directory.grant_book_member(
        business.manager, book1["id"], business.actors["accountant"].user_id, BookMemberGrant(role="reviewer")
    )
    c_acc = runtime(business, business.actors["accountant"])
    configure(c_acc, reply([], fact_status="verified", answer="按当前授权仅可查看第一客户企业，收入 500,000.00 元，支出 350,000.00 元，净结余 150,000.00 元。"))
    conv_acc = thread(c_acc, book_ids=[book1["id"]])
    res_acc = run(c_acc, conv_acc, "对比各家子公司2026年12月的收支情况")
    assert res_acc["status"] == "succeeded"
    pack_acc = json.dumps(transmitted_pack(c_acc), ensure_ascii=False)
    assert business.other["id"] not in pack_acc
    assert business.other["name"] not in pack_acc
    assert third["id"] not in pack_acc
    assert "300000.00" not in pack_acc


def test_single_company_question_never_loads_other_company_and_supports_negative_net(business):
    book1 = business.ledger.create_book(
        business.manager, BookCreate(name="支出偏高账套", period="2026-12", company_id=business.company["id"])
    )
    _seed_book(
        business,
        book1["id"],
        "2026-12",
        [
            (4, "零星回款", "客户丙", "10000.00", "income"),
            (8, "大额采购", "供应丙", "12500.50", "expense"),
        ],
    )
    c = runtime(business, business.manager)
    answer = "2026年12月收入 10,000.00 元，支出 12,500.50 元，净结余 -2,500.50 元（净流出 2,500.50 元）。"
    configure(c, reply([], fact_status="verified", answer=answer))
    conv = thread(c, book_ids=[book1["id"]])
    result = run(c, conv, "分析当前账套2026年12月的收支情况")
    assert result["status"] == "succeeded"
    assert result["execution"]["validation"]["code"] == "verified"
    assert "-2,500.50 元" in result["reply"]["answer"]

    pack = transmitted_pack(c)
    assert all(row["key"] != "group_overview" for row in pack["facts"])
    assert business.other["id"] not in json.dumps(pack)
    book_fact = next(row["value"] for row in pack["facts"] if row["key"] == "book:" + book1["id"])
    assert book_fact["net_cashflow"] == "-2500.50"


def test_book_analytics_mom_counterparties_accounts_unmatched_and_quick_links(business):
    prev_book = business.ledger.create_book(
        business.manager,
        BookCreate(name="宁波澄光2026年11月账套", period="2026-11", company_id=business.company["id"]),
    )
    _seed_book(
        business,
        prev_book["id"],
        "2026-11",
        [
            (5, "上月客户回款", "华东制造集团", "500000.00", "income"),
            (10, "上月工资", "全员薪酬户", "200000.00", "expense"),
        ],
    )
    from app.ledgers.models import PeriodCreate

    following = business.ledger.ledgers.create_period(
        business.manager, prev_book["id"],
        PeriodCreate(name="宁波澄光2026年12月账套", period="2026-12",
                     source_book_id=prev_book["id"], idempotency_key="financial-analysis-month"),
    )
    cur_book = business.ledger.get_book(business.manager, following["book_id"])["book"]
    drafts = _seed_book(
        business,
        cur_book["id"],
        "2026-12",
        [
            (5, "客户销售回款", "华东制造集团", "600000.00", "income"),
            (10, "员工工资发放", "全员薪酬户", "240000.00", "expense"),
            (15, "办公房租", "园区物业公司", "30000.00", "expense"),
        ],
    )
    business.directory.grant_book_member(
        business.manager, cur_book["id"], business.actors["accountant"].user_id, BookMemberGrant(role="reviewer")
    )
    accounts = business.ledger.get_book(business.manager, cur_book["id"])["accounts"]
    bank_code = next(row["code"] for row in accounts if row["code"].startswith("1002"))
    income_code = next(
        row["code"] for row in accounts if row["code"].startswith(("5001", "6001")) or row["code"] != bank_code
    )
    expense_code = next(
        row["code"] for row in accounts if row["code"].startswith(("5602", "6602", "5401")) or row["code"] != bank_code
    )
    # 仅复核前 2 笔，留第 3 笔办公房租为待复核
    for draft in drafts[:2]:
        lines = (
            [
                {"account_code": bank_code, "debit": draft["source_amount"], "credit": "0.00"},
                {"account_code": income_code, "debit": "0.00", "credit": draft["source_amount"]},
            ]
            if draft["description"] == "客户销售回款"
            else [
                {"account_code": expense_code, "debit": draft["source_amount"], "credit": "0.00"},
                {"account_code": bank_code, "debit": "0.00", "credit": draft["source_amount"]},
            ]
        )
        updated = business.ledger.update_draft(
            business.manager,
            cur_book["id"],
            draft["id"],
            DraftUpdate(expected_version=draft["version"], description=draft["description"], lines=lines),
        )
        business.ledger.approve(
            business.actors["accountant"],
            cur_book["id"],
            updated["id"],
            ApprovalRequest(expected_version=updated["version"]),
        )

    c = runtime(business, business.manager)
    answer = (
        "### 1. 环比上期变化\n"
        "- 本期 2026-12 收入 600,000.00 元，较上期 2026-11（500,000.00 元）增加 100,000.00 元（+20.00%）。\n"
        "- 本期支出 270,000.00 元，较上期 200,000.00 元增加 70,000.00 元（+35.00%），净结余 330,000.00 元（较上期 300,000.00 元增加 30,000.00 元，+10.00%）。\n\n"
        "### 2. 对方单位与已复核科目（仅含已复核/已导出凭证）\n"
        f"- 主要付款对方：全员薪酬户 240,000.00 元（1 笔）、园区物业公司 30,000.00 元（1 笔）。\n"
        f"- 已复核科目 {expense_code} 借方发生额 240,000.00 元，{income_code} 贷方发生额 600,000.00 元。\n\n"
        "### 3. 银企未匹配挂账与待复核\n"
        "- 当前未匹配银行流水共 3 笔，总额 870,000.00 元；待复核凭证 1 份（办公房租 30,000.00 元），请会计核对原件。"
    )
    configure(c, reply([], fact_status="verified", answer=answer, citation_ids=["book:" + cur_book["id"]]))
    conv = thread(c, book_ids=[cur_book["id"]])
    result = run(c, conv, "分析本月较上月环比、对方单位、已复核科目与未匹配银行流水")
    assert result["status"] == "succeeded"
    assert result["execution"]["validation"]["code"] == "verified"
    assert "上期环比" in result["scope_tags"]
    assert "对方单位" in result["scope_tags"]
    assert "已复核科目" in result["scope_tags"]
    assert "银企未匹配" in result["scope_tags"]

    pack = transmitted_pack(c)
    bk_fact = next(row["value"] for row in pack["facts"] if row["key"] == "book:" + cur_book["id"])
    assert bk_fact["previous_period"]["period"] == "2026-11"
    assert bk_fact["previous_period"]["income_change"] == "100000.00"
    assert bk_fact["previous_period"]["income_change_pct"] == "+20.00%"
    assert bk_fact["account_summary"]["scope"] == "approved_and_exported_only"
    assert len(bk_fact["account_summary"]["accounts"]) >= 2
    assert bk_fact["unmatched_bank_summary"]["unmatched_count"] == 3
    assert bk_fact["unmatched_bank_summary"]["unmatched_total"] == "870000.00"

    msgs = c.service.messages(c.actor, conv["id"])["messages"]
    assistant_msg = next(m for m in msgs if m["role"] == "assistant")
    assert assistant_msg["quick_links"]
    review_link = next(item for item in assistant_msg["quick_links"] if item["kind"] == "pending_draft")
    assert review_link["book_id"] == cur_book["id"]
    assert review_link["draft_id"] == drafts[2]["id"]
    assert review_link["company_id"] == business.company["id"]


def test_followup_group_ranking_and_named_company_focus_with_isolation(business):
    book1 = business.ledger.create_book(
        business.manager, BookCreate(name="第一企业12月", period="2026-12", company_id=business.company["id"])
    )
    book2 = business.ledger.create_book(
        business.manager, BookCreate(name="第二企业12月", period="2026-12", company_id=business.other["id"])
    )
    _seed_book(
        business,
        book1["id"],
        "2026-12",
        [(5, "回款", "客户A", "200000.00", "income"), (8, "房租", "物业A", "150000.00", "expense")],
    )
    drafts2 = _seed_book(
        business,
        book2["id"],
        "2026-12",
        [(6, "大额回款", "客户B", "800000.00", "income"), (9, "关键设备采购", "设备供应商B", "420000.00", "expense")],
    )

    # 负责人先问集团对比，再追问“排名第一的那家公司最大支出是什么”，不传旧回答但精准聚焦第二客户企业
    c_mgr = runtime(business, business.manager)
    configure(
        c_mgr,
        reply(
            [],
            fact_status="verified",
            answer="2026-12 净结余排名第一为第二客户企业（380,000.00 元），第二为第一客户企业（50,000.00 元）。",
        ),
    )
    conv = thread(c_mgr, book_ids=[book1["id"]])
    first = run(c_mgr, conv, "对比各家子公司2026年12月的收支和净结余排名")
    assert first["status"] == "succeeded"

    configure(
        c_mgr,
        reply(
            [],
            fact_status="verified",
            answer="排名第一的第二客户企业最大支出为关键设备采购 420,000.00 元，当前共有 2 份待复核凭证，请会计复核。",
        ),
    )
    second = run(c_mgr, conv, "排名第一的那家公司最大支出是什么？还有待复核凭证吗？")
    assert second["status"] == "succeeded"
    assert second["execution"]["validation"]["code"] == "verified"

    pack = transmitted_pack(c_mgr)
    assert pack["history"] and all(row["answer"] == "" for row in pack["history"])
    focused = next(row["value"] for row in pack["facts"] if row["key"] == "focused_company")
    assert focused["company_id"] == business.other["id"]
    assert focused["books"][0]["expense_total"] == "420000.00"
    assert any(item["draft_id"] == drafts2[0]["id"] for item in focused["books"][0]["pending_drafts"])

    msgs = c_mgr.service.messages(c_mgr.actor, conv["id"])["messages"]
    last_assistant = [m for m in msgs if m["role"] == "assistant"][-1]
    assert any(
        link["kind"] == "pending_draft" and link["company_id"] == business.other["id"]
        for link in last_assistant["quick_links"]
    )

    # 无权访问第二客户企业的会计，即便直接点名也绝不会泄露第二客户企业任何数据
    business.directory.grant_book_member(
        business.manager, book1["id"], business.actors["accountant"].user_id, BookMemberGrant(role="reviewer")
    )
    c_acc = runtime(business, business.actors["accountant"])
    configure(c_acc, reply([], fact_status="missing_facts"))
    conv_acc = thread(c_acc, book_ids=[book1["id"]])
    run(c_acc, conv_acc, "请帮我查一下第二客户企业2026年12月的支出明细")
    acc_pack_obj = transmitted_pack(c_acc)
    acc_pack = json.dumps(acc_pack_obj, ensure_ascii=False)
    assert business.other["id"] not in acc_pack
    assert "420000.00" not in acc_pack
    assert all(row["key"] != "focused_company" for row in acc_pack_obj["facts"])


@pytest.mark.parametrize("scenario", ["other_ledger", "missing_month", "empty", "zero_base", "revoked"])
def test_r28a_monthly_comparison_requires_same_continuous_ledger(business, scenario):
    _check_monthly_comparison(business, scenario)


def _check_monthly_comparison(business, scenario, worker_db=None):
    from app.ledgers.models import PeriodCreate

    old_period = "2026-11" if scenario == "missing_month" else "2026-12"

    def create(period):
        return business.ledger.create_book(
            business.manager, BookCreate(name="对照账" + period, period=period, company_id=business.company["id"])
        )["id"]

    prev = create(old_period)
    if scenario != "empty":
        direction = "expense" if scenario == "zero_base" else "income"
        _seed_book(business, prev, old_period, [(1, "上期款项", "甲单位", "18.00", direction)])
    cur = create("2027-01") if scenario == "other_ledger" else business.ledger.ledgers.create_period(
        business.manager, prev, PeriodCreate(
            name="新年核对", source_book_id=prev, period="2027-01", idempotency_key="r28a-next-period"
        ),
    )["book_id"]
    _seed_book(business, cur, "2027-01", [(2, "当期收款", "甲单位", "20.00", "income")])
    actor = business.manager
    if scenario == "revoked":
        actor = business.actors["accountant"]
        business.directory.grant_book_member(business.manager, cur, actor.user_id, BookMemberGrant(role="reviewer"))
        business.directory.grant_book_member(business.manager, prev, actor.user_id, BookMemberGrant(role="reviewer"))
        business.directory.revoke_book_member(business.manager, prev, actor.user_id)
    c = runtime(business, actor)
    configure(c, reply([], fact_status="verified", answer="请核对收支口径"))
    if worker_db is not None:
        from app.accounting.service import AccountingService
        from app.assistant.service import AssistantService
        from app.assistant.worker import AssistantWorker
        from app.business.service import BusinessService

        worker_service = AssistantService(
            worker_db, AccountingService(worker_db), BusinessService(worker_db), provider=c.provider
        )
        c.worker = AssistantWorker(worker_service, c.provider, c.meter)
    run(c, thread(c, book_ids=[cur]), "分析本月收支和上期环比")
    pack = transmitted_pack(c)
    fact = next(r["value"] for r in pack["facts"] if r["key"] == "book:" + cur)
    if scenario == "zero_base":
        assert fact["previous_period"]["period"] == "2026-12"
        assert fact["previous_period"]["income_change"] == "20.00"
        assert fact["previous_period"]["income_change_pct"] is None
    else:
        assert fact["previous_period"] is None
        assert "不可比" in fact["comparison_note"]
        assert prev not in json.dumps(pack)
