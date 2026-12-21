"""No model text, fee inference or receipt-to-posting promotion."""

from .cases import NAMES, TOOLS, money, amount_facts


def assess_case(scope, goal, items, *, stop=None):
    item = items[-1] if items else None
    facts = item.facts if item else {}
    title = {"settlement": "结算组", "tplus_receipt": "T+ 交接回执", "tplus_report": "T+ 双轨报告"}[
        goal
    ]
    checked = []
    refs = []

    def result(code, headline, next_action, missing=None):
        state = {
            "ask": "waiting_input",
            "partial": "partial",
            "needs_review": "needs_review",
            "stale": "stale",
        }.get(code, "completed")
        return state, dict(
            code=code,
            headline=headline,
            owner="结算会计" if goal == "settlement" else "总账复核岗",
            next=next_action,
            checked=checked,
            checked_steps=[len(items)] * len(checked),
            missing=[missing] if missing else [],
            signed=False,
            references=refs,
            reason=code,
        )

    def conflict(msg):
        return result("needs_review", title + "需人工核对", "请核对来源的期间、方向和版本。", msg)

    if not item or stop == "partial":
        return result("partial", "本次调查未完成", "核对范围后重试。", "可用证据")
    if (
        item.tool != NAMES[goal]
        or item.version != TOOLS[item.tool].version
        or not item.evidence_refs
        or any(r.scope != scope or not r.version for r in item.evidence_refs)
    ):
        return conflict("授权证据不完整")
    refs.extend(
        dict(
            seq=len(items),
            tool=r.object_type,
            object_id=r.object_id,
            version=r.version,
            fields=list(r.fields),
        )
        for r in item.evidence_refs
    )
    identities = [(r.object_type, r.object_id) for r in item.evidence_refs]
    if len(set(identities)) != len(identities):
        return conflict("重复来源")
    if item.status == "stale":
        return result("stale", "来源已变化", "请重新调查。", "当前版本")
    if item.status == "conflict" or "issue" in facts:
        return conflict(
            {"period": "来源跨期", "direction_or_currency": "金额方向或币种不符"}.get(
                facts.get("issue"), "范围或明细不一致"
            )
        )
    if facts.get("candidates"):
        return result("ask", "有多个候选来源", "请选择一条同账套来源。", "待选择来源")
    if facts.get("batch") and facts.get("version"):
        checked.append(
            f"{facts.get('scope_key', scope.period)} · {facts['batch']} · 第 {facts['version']} 版"
        )
    if item.coverage != "complete" or item.status != "ok" or facts.get("gap"):
        msg = {
            "receipt": "当前版本尚无回执",
            "coverage": "明细不全或超出读取上限",
            "original": "缺少原件",
            "bank": "本期银行来源",
            "tplus_receipt": "本期交接批次",
            "tplus_report": "本期双轨对账报告",
        }.get(facts.get("gap"), "完整证据")
        return result("partial", title + "尚未核实", "请在原业务页补充资料后重新核查。", msg)
    kinds = {r.object_type for r in item.evidence_refs}
    if goal == "settlement":
        a, b, fee = facts["settlement_cents"], facts["bank_cents"], facts["fee_cents"]
        if (
            not {"settlement", "bank"} <= kinds
            or fee is not None
            and "fee" not in kinds
            or facts["linked"]
            and "fee_relation" not in kinds
        ):
            return conflict("缺少来源关联")
        calculated = amount_facts(a, b, fee, facts["linked"], currency=facts["currency"])
        if any(facts.get(k) != v for k, v in calculated.items()):
            return conflict("金额无法复算")
        delta = facts["difference_cents"]
        rest = facts["residual_cents"]
        checked.extend([f"本组结算 {money(a)} 元，银行 {money(b)} 元", f"差额 {money(delta)} 元"])
        if fee is not None:
            checked.append(
                f"手续费凭据 {money(fee)} 元" + ("，关联已核实" if facts["linked"] else "，未抵扣")
            )
        checked.append(f"未解释残差 {money(rest)} 元")
        if delta == 0 and not fee:
            return result(
                "balanced",
                "本组退款金额相符" if a < 0 else "本组金额相符",
                "仅限本组，请在原页面核对来源。",
            )
        if facts["linked"] and rest == 0:
            return result("explained_fee", "本组差额可由手续费解释", "对照三份原件及其核验关系。")
        return result(
            "partial",
            "本组差额仍需核对",
            "核查分次到账、退款或手续费关系。",
            "足以解释差额的已核验依据",
        )
    if facts.get("count", 0) <= 0 or not facts.get("version"):
        return conflict("缺少有效版本或行数")
    if goal == "tplus_receipt" and "diff_count" in facts:
        if (
            ("export", facts.get("batch")) not in identities
            or ("receipt", facts.get("receipt_id")) not in identities
            or not kinds <= {"export", "receipt", "candidate_list"}
            or "lines" in facts
            or not 0 <= facts["diff_count"] <= facts["count"]
        ):
            return conflict("缺少本版回执摘要")
        checked.append(f"回执共 {facts['count']} 行，差异 {facts['diff_count']} 行")
        return result(
            "receipt_summary",
            "本版回执有差异" if facts["diff_count"] else "本版回执无差异",
            "仅查看回执摘要，请交由授权出档人员核对明细。回执不能证明已入账。",
        )
    lines = facts["lines"]
    checked.extend(lines)
    if goal == "tplus_receipt":
        if (
            not {"export", "receipt"} <= kinds
            or ("export", facts["batch"]) not in identities
            or ("receipt", facts["receipt_id"]) not in identities
            or sum(k == "receipt_item" for k, _ in identities) != len(lines)
        ):
            return conflict("缺少本版回执")
        checked.append(f"当前回执 {facts['receipt_id']} · {facts['count']} 行")
        if facts.get("rejected"):
            return result(
                "rejected", "本版回执包含被拒绝的行", "在原页面核对被拒绝的行，不自动重发。"
            )
        return result(
            "difference" if lines else "receipt_only",
            "本版回执存在差异" if lines else "本版回执逐行一致",
            "前往交接页核对。回执不能证明已入账。",
        )
    if ("recon", facts["batch"]) not in identities or sum(
        k == "recon_line" for k, _ in identities
    ) != len(lines):
        return conflict("缺少报告")
    checked.append(f"本版报告覆盖 {facts['count']} 个科目")
    return result(
        "difference" if lines else "report_only",
        "双轨报告有差异" if lines else "本版双轨报告差异为零",
        "在双轨对账页核对本版报告，凭证表预检另行办理。",
    )
