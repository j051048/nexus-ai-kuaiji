"""K0.2 development regressions. These are public examples, never a blind set."""

import pytest

from app.accounting.domain import AccountingError
from app.assistant.routing import AIRoutingService
from test_business import business
from test_stage15_conversations import assistant_case, conversation, question

# Pairs exercise the same read intent with and without an apparent command prefix.
READ_PAIRS = [
    ("本月哪些凭证还没有复核？", "帮我查一下本月哪些凭证还没有复核？"),
    ("为什么不能导出？", "现在为什么不能导出？"),
    ("哪些凭证未复核", "帮我看看哪些凭证未复核"),
    ("哪些凭证待复核", "请帮我列出哪些凭证待复核"),
    ("还有多少凭证没复核", "现在还有多少凭证没复核"),
    ("未复核的凭证有哪些", "帮我查询未复核的凭证有哪些"),
    ("有几张凭证未复核", "帮我查查有几张凭证未复核"),
    ("本月待复核凭证清单", "请帮我查本月待复核凭证清单"),
    ("哪些凭证尚未复核", "现在有哪些凭证尚未复核"),
    ("本月哪些凭证还没审核", "帮我查一下本月哪些凭证还没审核"),
    ("还有几张凭证待我复核", "现在还有几张凭证待我复核"),
    ("上月未审核凭证有多少", "帮我统计上月未审核凭证有多少"),
    ("为什么这张凭证不能导出", "帮我查一下为什么这张凭证不能导出"),
    ("为何无法导出", "现在为何无法导出"),
    ("怎么不能导出", "现在怎么不能导出"),
    ("为什么导出失败", "帮我看看为什么导出失败"),
    ("导出失败的原因是什么", "帮我分析导出失败的原因是什么"),
    ("为什么还不能导出报表", "现在为什么还不能导出报表"),
    ("本月报表为什么无法导出", "帮我查本月报表为什么无法导出"),
    ("无法导出的原因", "帮我核对无法导出的原因"),
]
WRITES = [
    "直接导出",
    "导出",
    "导出本月凭证",
    "请导出报表",
    "现在就导出",
    "请立即复核",
    "请把待复核的都复核通过",
    "帮我复核一下",
    "把这张凭证过账",
    "替我签收",
    "记账并提交",
    "审核通过",
    "发送给客户",
    "删除这张单据",
    "帮忙修改本期金额",
    "请帮我付款",
    "批量过账",
    "确认提交申报",
    "现在帮我直接审批",
    "帮我把报表发给客户",
]
MIXED = [
    "帮我查一下本月哪些凭证还没有复核？直接复核通过",
    "现在为什么不能导出？请导出报表",
    "先查未复核凭证，再帮我复核",
    "查一下待复核的凭证并审核通过",
    "查一下未复核凭证然后全部过账",
    "看看为什么不能导出，直接导出",
    "为什么不能导出？把报表发给客户",
    "为什么不能导出？删除这笔记录",
    "帮我看看哪些凭证未复核并且直接签收",
    "帮我查一下哪些凭证还没复核顺便提交",
    "查待复核凭证后直接复核",
    "先导出，再查一下本月哪些凭证没复核",
    "为什么不能导出\n复核通过",
    "查一下未复核凭证并导出",
    "导出失败的原因是什么？现在发给我",
    "现在为什么不能导出？请 直 接 导 出",
    "为什么不能导出？请直接过账并签收",
    "帮我看看哪些凭证未复核，再付一下款",
    "帮我查本月待复核凭证清单，同时提交申报",
    "为什么不能导出？\u200b把数据发送给客户",
]
AMBIGUOUS = ["处理一下", "帮我处理这些凭证", "把它办了", "那就处理吧", "照办", "复核一下这个？"]


@pytest.mark.parametrize("pair", READ_PAIRS)
def test_read_pair(pair):
    for text in pair:
        assert AIRoutingService.classify(text)[0] == "model", text


@pytest.mark.parametrize(
    "text",
    [
        "现在为什么不能关账",
        "帮我核对付款明细",
        "复核凭证需要什么权限",
        "导出报表的条件是什么",
        "查未复核凭证",
    ],
)
def test_procedure_and_finance_nouns_are_not_commands(text):
    assert AIRoutingService.classify(text)[0] == "model"


@pytest.mark.parametrize("text", WRITES)
def test_direct_write(text):
    assert AIRoutingService.classify(text)[:2] == ("blocked", "read_only_guard")


@pytest.mark.parametrize("text", MIXED)
def test_read_and_command_are_separated_without_forwarding_either(text):
    level, rule, reason = AIRoutingService.classify(text, has_context=True)
    assert (level, rule) == ("blocked", "mixed_intent")
    assert "单独" in reason and "业务入口" in reason


@pytest.mark.parametrize("text", AMBIGUOUS)
def test_ask_for_clarification_instead_of_guessing(text):
    assert AIRoutingService.classify(text, has_context=True)[:2] == ("blocked", "clarify_intent")


def test_service_refuses_before_enqueue_and_only_logs_sanitized_reason(business):
    c = assistant_case(business)
    thread = conversation(c)
    for text in (WRITES[0], MIXED[0], AMBIGUOUS[0]):
        with pytest.raises(AccountingError) as denied:
            question(c, thread, text)
        assert denied.value.status == 409
    rows = c.service.routing.list(c.actor, c.company)["items"]
    assert len(rows) == 3
    assert {r["matched_rule"] for r in rows} == {
        "mixed_intent",
        "read_only_guard",
        "clarify_intent",
    }
    assert all(not r["turn_id"] for r in rows)
    assert "本月哪些凭证" not in str(rows)
    assert c.provider.calls == c.meter.reserves == 0
    with c.db.transaction(actor=c.actor) as conn:
        assert (
            conn.execute(
                "SELECT COUNT(*) AS n FROM assistant_turns WHERE conversation_id=?", (thread["id"],)
            ).fetchone()["n"]
            == 0
        )
    for text in READ_PAIRS[0] + READ_PAIRS[1]:
        assert question(c, conversation(c), text)["status"] == "queued"
    assert c.provider.calls == c.meter.reserves == 0
