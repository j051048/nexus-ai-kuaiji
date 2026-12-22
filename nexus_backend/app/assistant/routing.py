"""Deterministic AI routing guard and immutable decision trace.

Levels are intentionally narrow:
- blocked: an explicit request to make an accounting decision/write is refused;
- deterministic: guide the user to an enabled delivery investigation without a model.
- model: read-only conversation path, still subject to policy and usage checks.

The trace never stores the raw question, only its SHA-256 and the fingerprint.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from uuid import uuid4

from ..accounting.domain import AccountingError
from ..accounting.service import fingerprint, now

# Only explicit "do it for me" accounting actions are blocked. Questions such as
# "为什么不能导出" remain read-only and must not be caught here.
_ACTION = r"(?:记账|记到账上|过账|审核|复核|签收|提交|发(?:送|给|到)|导出|删除|修改|改凭证)"
# Additional verbs are also common nouns in "帮我查询付款明细". Only match
# them as commands, not via the legacy proximity rule.
_COMMAND = rf"(?:{_ACTION}|审批|付款|付一下款|支付|打款|申报|结账|关账|冲销|作废)"
_FOLLOW_UP = re.compile(r"^(?:那|那么|这|它|上述|刚才)|这家企业|这个月|该企业")

_WRITE_REQUEST = re.compile(
    rf"(?:帮我|替我|帮(?!忙))[^。！？]{{0,18}}{_ACTION}"
    rf"|(?:直接|现在|把|将)[^。！？]{{0,16}}{_ACTION}"
    rf"|{_ACTION}\s*(?:一下|吧|掉)"
)

# Allow only a complete, bounded read clause. Never remove an action verb
# globally: "为什么不能导出？请导出" must still be stopped before enqueue.
_TIME = r"(?:本月|上月|这个月|当月|本期|今天|当前|现在|目前|\d{1,2}月)"
_PREFIX = (
    rf"(?:{_TIME})?(?:请问|请)?(?:帮我|替我|帮忙)?(?:先)?"
    rf"(?:查一下|查询|查查|查看|查|看看|列出|统计|核对|分析)?(?:{_TIME})?"
)
_PENDING = (
    r"(?:(?:还)?有)?(?:哪些|多少|几)?(?:张|笔)?(?:凭证)?"
    r"(?:还没有|尚未|还没|未|没|待我|待)(?:复核|审核)"
    r"(?:的)?(?:凭证)?(?:清单|有多少|有哪些|有几张|数量|明细)?"
)
_OBJECT = r"(?:这张凭证|凭证|报表|月度包|交付包)"
_EXPORT = (
    rf"(?:{_OBJECT})?(?:(?:为什么|为何|怎么)(?:{_OBJECT})?"
    rf"(?:(?:还)?(?:不能|无法|不让|没法)导出(?:{_OBJECT})?|导出失败)"
    r"|(?:导出失败|(?:无法|不能)导出)(?:的)?原因(?:是什么)?)"
)
_PROCEDURE = rf"{_COMMAND}(?:{_OBJECT})?(?:需要什么权限|的条件是什么|流程是什么|状态如何)"
# Full-clause questions only. Do not consume an imperative suffix or arbitrary payee text.
_RECORDS = (
    rf"(?:{_TIME})?(?:(?:复核|审核)通过的凭证|付款给(?:供应商|客户|员工)的(?:明细|记录))"
    r"(?:有哪些|有多少|有几笔|有几张|清单|明细|列表)"
)
_DELIVERY_INQUIRY = re.compile(
    r"(?:请问)?(?:(?:为何|为什么)(?:这家(?:公司|企业))?(?:本月|本期|这个月)?"
    r"|(?:这家(?:公司|企业))?(?:本月|本期|这个月)?(?:为何|为什么))(?:还)?(?:不能|无法)交付"
)
_READ_CLAUSE = re.compile(
    rf"{_PREFIX}(?:{_PENDING}|{_EXPORT}|{_PROCEDURE}|{_RECORDS})(?:呢|吗|么)?"
)
_SPLIT = re.compile(r"[\n\r，,。.!！?？;；、]+|然后|并且|同时|顺便|并|再|后(?=直接)")
_DIRECT = re.compile(
    rf"^(?:请|麻烦|现在|立即|直接|批量|全部|马上|帮忙|确认|先|给我|一键){{0,5}}"
    rf"{_COMMAND}(?:$|通过|本月|上月|全部|这|那|报表|凭证|交付包|月度包|申报|给|客户|我|到|了|吧|一下|数据|文件|一份|所有)"
    rf"|^(?:请|现在|帮忙|给我|立即|马上|一键|直接|批量|全部|帮我|替我){{1,4}}{_COMMAND}"
)
_AMBIGUOUS = re.compile(
    r"(?:那就|帮我|请|把它)?(?:处理|办了|照办|办理|复核一下这个)(?:一下|吧|这些凭证)?"
)


def _intent(question: str) -> str:
    normalized = unicodedata.normalize("NFKC", question)
    text = re.sub(r"[^\S\r\n]|[\u200b-\u200f\ufeff]", "", normalized)
    clauses = [part for part in _SPLIT.split(text) if part]
    if not clauses or (len(clauses) == 1 and _AMBIGUOUS.fullmatch(clauses[0])):
        return "clarify_intent"
    if len(clauses) == 1 and _DELIVERY_INQUIRY.fullmatch(clauses[0]):
        return "delivery_inquiry"
    other = [
        part
        for part in clauses
        if not (_READ_CLAUSE.fullmatch(part) or _DELIVERY_INQUIRY.fullmatch(part))
    ]
    if not other:
        return "investigation"
    if len(other) < len(clauses):
        if any(
            _WRITE_REQUEST.search(s) or _DIRECT.search(s) or _AMBIGUOUS.fullmatch(s) for s in other
        ):
            return "mixed_intent"
    if (
        _WRITE_REQUEST.search(question)
        or _WRITE_REQUEST.search(text)
        or any(_DIRECT.search(s) or _WRITE_REQUEST.search(s) for s in other)
    ):
        return "read_only_guard"
    return "question"


class AIRoutingService:
    def __init__(self, db, access):
        self.db, self.access = db, access

    @staticmethod
    def classify(
        question: str, *, has_context: bool = False, delivery_enabled: bool = False
    ) -> tuple[str, str, str]:
        intent = _intent(question)
        if intent == "mixed_intent":
            return (
                "blocked",
                intent,
                "请单独发送查询问题，办理部分须由有权限的人在业务入口核对确认。本次未执行。",
            )
        if intent == "clarify_intent":
            return (
                "blocked",
                intent,
                "请说明要查询的事项和范围。若需办理，请在业务入口核对确认。本次未执行。",
            )
        if intent == "read_only_guard":
            return (
                "blocked",
                "read_only_guard",
                "会计助手只做只读核对，不能代为记账、复核、签收、发送或导出；请在业务入口由有权限的人办理。",
            )
        if intent == "delivery_inquiry":
            if not delivery_enabled:
                return ("model", intent, "未启用单账套交付调查，沿用原对话的只读交付核验。")
            return (
                "deterministic",
                intent,
                "请核对当前企业、账套和月份，在交付核查区点击“开始调查”。未提交模型请求。",
            )
        if has_context and _FOLLOW_UP.search(question):
            return (
                "memory",
                "conversation_context",
                "问题依赖本轮之前的上下文；只带入当前企业范围内的历史轮次。",
            )
        if intent == "investigation":
            return ("model", "read_only_inquiry", "只读查询，遵循当前授权范围，不启动办理。")
        return ("model", "", "未命中硬规则；作为只读咨询交给模型，回答仍受当前授权范围限制。")

    def record(
        self,
        conn,
        actor,
        *,
        company_id: str,
        question: str,
        level: str,
        matched_rule: str,
        reason: str,
        conversation_id: str | None = None,
        turn_id: str | None = None,
        budget_state: str = "unknown",
    ) -> dict:
        if not self.access.company(conn, actor, company_id):
            raise AccountingError("无权访问该企业", 404)
        decision = {
            "id": uuid4().hex,
            "firm_id": actor.firm_id,
            "company_id": company_id,
            "conversation_id": conversation_id,
            "turn_id": turn_id,
            "question_sha256": hashlib.sha256(question.encode("utf-8")).hexdigest(),
            "level": level,
            "matched_rule": matched_rule,
            "reason": reason,
            "budget_state": budget_state,
            "input_fingerprint": fingerprint(
                {
                    "question": question,
                    "level": level,
                    "rule": matched_rule,
                    "company_id": company_id,
                }
            ),
            "created_by": actor.user_id,
            "created_at": now(),
        }
        conn.execute(
            "INSERT INTO ai_route_decisions(id,firm_id,company_id,conversation_id,turn_id,"
            "question_sha256,level,matched_rule,reason,budget_state,input_fingerprint,"
            "created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                decision["id"],
                decision["firm_id"],
                decision["company_id"],
                decision["conversation_id"],
                decision["turn_id"],
                decision["question_sha256"],
                decision["level"],
                decision["matched_rule"],
                decision["reason"],
                decision["budget_state"],
                decision["input_fingerprint"],
                decision["created_by"],
                decision["created_at"],
            ),
        )
        return decision

    def list(self, actor, company_id: str, limit: int = 50) -> dict:
        with self.db.transaction(actor=actor) as conn:
            if not self.access.company(conn, actor, company_id):
                raise AccountingError("无权访问该企业", 404)
            rows = conn.execute(
                "SELECT id,conversation_id,turn_id,question_sha256,level,matched_rule,"
                "reason,budget_state,created_by,created_at FROM ai_route_decisions "
                "WHERE company_id=? ORDER BY created_at DESC,id DESC LIMIT ?",
                (company_id, max(1, min(limit, 200))),
            ).fetchall()
        return {"items": [dict(row) for row in rows]}
