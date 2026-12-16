"""E4 deterministic, citation-only tax policy Q&A.

No model is called and no tax amount is computed.  The answer is assembled from
one or more approved policy-library entries that are effective for the stated
period and taxpayer type, and every answer carries the entry's authority and
effective range.  Missing period / taxpayer / tax kind / basis means an explicit
refusal rather than a guess; nothing here contacts an e-tax bureau.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone

from ..accounting.access import AccessControl
from ..accounting.domain import AccountingError
from .library import (
    KIND_WORDS,
    KINDS,
    TAXPAYER_LABELS,
    cite,
    period,
    rate_text,
)

DISCLAIMER = "以上仅为政策库条目引用，不构成纳税申报或适用性判断；系统不计算税额，请会计按实际业务复核。"
CALCULATION_PATTERN = re.compile(
    r"计算|帮我算|算一下|算算|怎么算|如何算|应纳税额|应纳多少|税额是多少|税额为|多少税|"
    r"要交多少|交多少|缴多少|应缴|抵扣后|销项减进项"
)
PERIOD_IN_TEXT = re.compile(r"(20\d{2})\s*[年./-]\s*(\d{1,2})(?![0-9A-Za-z])(?:\s*月)?")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _periods_in_question(text: str) -> list[str]:
    found: list[str] = []
    for match in PERIOD_IN_TEXT.finditer(text):
        month = int(match.group(2))
        if 1 <= month <= 12:
            value = f"{match.group(1)}-{month:02d}"
            if value not in found:
                found.append(value)
    return found


def _taxpayers_in_question(text: str) -> set[str]:
    found: set[str] = set()
    if "一般纳税人" in text:
        found.add("general")
    if "小规模" in text:
        found.add("small_scale")
    return found


def _kinds_in_question(text: str) -> list[str]:
    return [
        code
        for code, _label, words in (
            (code, KINDS[code], KIND_WORDS[code]) for code in KINDS
        )
        if any(word in text for word in words)
    ]


class TaxPolicyQaService:
    def __init__(self, db):
        self.db = db
        self.access = AccessControl()

    def _audit(self, conn, actor, book, object_id, details):
        conn.execute(
            "INSERT INTO audit_events(firm_id,book_id,user_id,action,object_id,details,created_at)"
            " VALUES(?,?,?,?,?,?,?)",
            (
                actor.firm_id,
                book["id"],
                actor.user_id,
                "tax.policy.qa",
                object_id,
                json.dumps(details, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
                _now(),
            ),
        )

    @staticmethod
    def _response(
        code,
        answer,
        citations=None,
        matched=None,
        period_value=None,
        taxpayer=None,
        taxpayer_source=None,
        kind=None,
    ):
        return {
            "code": code,
            "status": "grounded" if code == "policy_grounded" else "refused",
            "answer": answer,
            "citations": citations or [],
            "matched_entry": matched,
            "period": period_value,
            "taxpayer_type": taxpayer,
            "taxpayer_label": TAXPAYER_LABELS.get(taxpayer) if taxpayer else None,
            "taxpayer_source": taxpayer_source,
            "kind": kind,
            "kind_label": KINDS.get(kind) if kind else None,
            "deterministic": True,
            "model_used": False,
            "calculation_performed": False,
            "disclaimer": DISCLAIMER,
        }

    def answer(self, actor, payload: dict):
        question = str(payload.get("question") or "").strip()
        if not 4 <= len(question) <= 500:
            raise AccountingError("问题需为 4-500 字", 422)
        book_id = payload["book_id"]
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            company_id = book["company_id"]

        explicit_period = payload.get("period")
        if explicit_period is not None:
            explicit_period = period(explicit_period)
        explicit_taxpayer = payload.get("taxpayer_type")
        if explicit_taxpayer is not None and explicit_taxpayer not in ("small_scale", "general"):
            raise AccountingError("纳税人类型只能是 small_scale 或 general", 422)

        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            resolution = self._resolve(conn, book, question, explicit_period, explicit_taxpayer)
            details = {
                "question_sha256": hashlib.sha256(question.encode("utf-8")).hexdigest(),
                "question_excerpt": question[:200],
                "result_code": resolution["code"],
                "kind": resolution.get("kind"),
                "period": resolution.get("period"),
                "taxpayer_type": resolution.get("taxpayer_type"),
                "citation_ids": [item["entry_id"] for item in resolution["citations"]],
                "matched_entry_id": (
                    resolution["matched_entry"]["entry_id"]
                    if resolution.get("matched_entry")
                    else None
                ),
                "refused": resolution["code"] != "policy_grounded",
            }
            object_id = (
                resolution["matched_entry"]["entry_id"]
                if resolution.get("matched_entry")
                else "policy-qa-refused"
            )
            self._audit(conn, actor, book, object_id, details)
        return resolution

    def _resolve(self, conn, book, question, explicit_period, explicit_taxpayer):
        company_id = book["company_id"]

        # 1. Explicit refusal for calculation requests: this service cites policy only.
        if CALCULATION_PATTERN.search(question):
            return self._response(
                "policy_not_calculation",
                "本问答只引用政策库条目，不计算税额、不判断具体业务如何适用；"
                "税额计算请使用经确认的税务引擎与已复核的税务底稿，并由会计复核。",
            )

        # 2. Period: explicit argument or parsed from the question; never "today".
        parsed_periods = _periods_in_question(question)
        if explicit_period is not None:
            if parsed_periods and any(item != explicit_period for item in parsed_periods):
                return self._response(
                    "policy_conflict_period",
                    f"问题中的期间（{'、'.join(parsed_periods)}）与所选期间 {explicit_period} 不一致，"
                    "无法确定适用期间；请明确唯一期间后再问。",
                    period_value=explicit_period,
                )
            period_value = explicit_period
        else:
            if len(parsed_periods) > 1:
                return self._response(
                    "policy_ambiguous_period",
                    f"问题中出现多个期间（{'、'.join(parsed_periods)}），无法确定按哪一期政策回答；"
                    "请每次只问一个期间（YYYY-MM）。",
                )
            period_value = parsed_periods[0] if parsed_periods else None
        if period_value is None:
            return self._response(
                "policy_missing_period",
                "未说明所属期间，无法确定哪一版政策有效；请补充期间（YYYY-MM，例如 2026-09）。"
                "系统不会把过期政策当作现行政策。",
            )

        # 3. Taxpayer type: explicit, parsed, or the registered profile effective at the period.
        question_taxpayers = _taxpayers_in_question(question)
        taxpayer_source = None
        if explicit_taxpayer is not None:
            if question_taxpayers and question_taxpayers != {explicit_taxpayer}:
                return self._response(
                    "policy_conflict_taxpayer",
                    "问题中的纳税人类型与所选纳税人类型不一致，无法确定适用政策；请明确后再问。",
                    period_value=period_value,
                )
            taxpayer_type = explicit_taxpayer
            taxpayer_source = "request"
        elif len(question_taxpayers) == 1:
            taxpayer_type = next(iter(question_taxpayers))
            taxpayer_source = "question"
        elif len(question_taxpayers) > 1:
            return self._response(
                "policy_ambiguous_taxpayer",
                "问题中同时出现小规模纳税人与一般纳税人，无法确定适用政策；请在问题或筛选中明确一种。",
                period_value=period_value,
            )
        else:
            profile = conn.execute(
                "SELECT taxpayer_type FROM tax_profiles WHERE company_id=? AND effective_from<=? "
                "ORDER BY effective_from DESC LIMIT 1",
                (company_id, period_value),
            ).fetchone()
            if profile is None:
                return self._response(
                    "policy_missing_taxpayer",
                    f"{period_value} 尚未登记生效的纳税人档案；请说明纳税人类型（小规模纳税人/一般纳税人），"
                    "或先在税务底稿登记档案后再问。",
                    period_value=period_value,
                )
            taxpayer_type = profile["taxpayer_type"]
            taxpayer_source = "tax_profile"

        # 4. Tax kind from the question keywords.
        kinds = _kinds_in_question(question)
        if not kinds:
            return self._response(
                "policy_missing_kind",
                "未识别到税种；请指明增值税、附加税费、文化事业建设费、农产品加计扣除、"
                "企业所得税预缴或印花税中的一种。",
                period_value=period_value,
                taxpayer=taxpayer_type,
                taxpayer_source=taxpayer_source,
            )
        if len(kinds) > 1:
            labels = "、".join(KINDS[code] for code in kinds)
            return self._response(
                "policy_ambiguous_kind",
                f"问题涉及多个税种（{labels}）；一次只能查询一个税种的现行政策条目，请分别提问。",
                period_value=period_value,
                taxpayer=taxpayer_type,
                taxpayer_source=taxpayer_source,
                kind=kinds[0],
            )
        kind = kinds[0]
        label = KINDS[kind]

        # 5. Look up entries that cover the period and taxpayer.  Period-based lookup
        #    deliberately ignores the current lifecycle label so a historical question
        #    is answered from the historical version and a future version is never
        #    treated as current.
        rows = conn.execute(
            "SELECT * FROM tax_policy_entries WHERE company_id=? AND kind=? "
            "AND taxpayer_type IN ('all', ?) AND effective_from<=? "
            "AND (effective_to IS NULL OR effective_to>=?) ORDER BY code, version_no",
            (company_id, kind, taxpayer_type, period_value, period_value),
        ).fetchall()
        taxpayer_label = TAXPAYER_LABELS[taxpayer_type]
        if not rows:
            any_entry = conn.execute(
                "SELECT 1 FROM tax_policy_entries WHERE company_id=? AND kind=? LIMIT 1",
                (company_id, kind),
            ).fetchone()
            if not any_entry:
                return self._response(
                    "policy_missing_basis",
                    f"政策库中尚未登记{label}政策条目，无依据不能回答；请先录入经确认的政策条目"
                    "（含税率/比率、依据、文号与有效期）。",
                    period_value=period_value,
                    taxpayer=taxpayer_type,
                    taxpayer_source=taxpayer_source,
                    kind=kind,
                )
            return self._response(
                "policy_not_effective",
                f"政策库中没有适用于 {period_value} {taxpayer_label} 的{label}条目"
                "（已登记的条目不在该期间有效或适用其他纳税人类型）；"
                "系统不会把过期或不适用的政策当作现行政策，请核对或补充政策库。",
                period_value=period_value,
                taxpayer=taxpayer_type,
                taxpayer_source=taxpayer_source,
                kind=kind,
            )

        by_code: dict[str, list] = {}
        for row in rows:
            by_code.setdefault(row["code"], []).append(row)
        conflicts = {code: items for code, items in by_code.items() if len(items) > 1}
        if conflicts:
            citations = [cite(row) for row in rows]
            detail = "；".join(
                f"{code}：" + "、".join(f"v{item['version_no']}" for item in items)
                for code, items in conflicts.items()
            )
            return self._response(
                "policy_conflict",
                f"{period_value} {label}存在相互重叠的多个政策版本（{detail}）；"
                "请先由税务负责人核对政策库，系统不会猜一个税率。",
                citations=citations,
                period_value=period_value,
                taxpayer=taxpayer_type,
                taxpayer_source=taxpayer_source,
                kind=kind,
            )
        if len(by_code) > 1:
            citations = [cite(items[0]) for items in by_code.values()]
            detail = "；".join(
                f"{item['code']} {item['name']} {rate_text(int(item['rate_bp']))}%"
                f"（{item['authority']}，{item['effective_from']} 起）"
                for item in (items[0] for items in by_code.values())
            )
            return self._response(
                "policy_ambiguous_rate",
                f"{period_value} {label}存在多档税率/比率条目：{detail}。"
                "请按业务类型进一步明确后再问；系统不会合并成一个税率。",
                citations=citations,
                period_value=period_value,
                taxpayer=taxpayer_type,
                taxpayer_source=taxpayer_source,
                kind=kind,
            )

        row = next(iter(by_code.values()))[0]
        matched = cite(row)
        effective_to = row["effective_to"] or "未设定结束月份"
        answer_text = (
            f"{period_value} {label}（{taxpayer_label}）：税率/比率为 {rate_text(row['rate_bp'])}%。"
            f"政策条目：{row['code']} {row['name']}（{row['authority']}，"
            f"版本 v{int(row['version_no'])}，有效期 {row['effective_from']} 至 {effective_to}）。"
            f"计税依据：{row['basis']}。"
            + (f"来源引用：{row['source_ref']}。" if row["source_ref"] else "")
            + DISCLAIMER
        )
        return self._response(
            "policy_grounded",
            answer_text,
            citations=[matched],
            matched=matched,
            period_value=period_value,
            taxpayer=taxpayer_type,
            taxpayer_source=taxpayer_source,
            kind=kind,
        )
