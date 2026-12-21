"""Delivery conclusions are derived solely from the authorized observation chain."""

from .readers import TOOLS

RESULTS = {
    "signed": ("本期交付包已签收", "交付岗", "核对当前版本的签收记录。"),
    "unsigned": (
        "当前交付包尚未签收",
        "客户对接岗",
        "请客户核对并签收本版交付包。通知或打开均不代表签收。",
    ),
    "blocked": ("月结检查有阻断项", "结账岗", "在月结预检中处理阻断项，再重新检查。"),
    "pending_review": ("尚有凭证草稿待复核", "复核岗", "到复核队列核对当前草稿，再重新检查月结。"),
    "unchecked": ("月结检查尚未核实", "结账岗", "请补充有效的本期月结检查记录。"),
    "ask": ("同月存在多份交付包", "交付岗", "选择需要核查的批次，旧版不能证明本期已完成。"),
    "needs_review": ("需要人工核对", "复核岗", "核对账期、版本及原始记录，确认后重新调查。"),
    "partial": ("证据不完整", "交付岗", "请补齐本期来源后重新调查。"),
    "stale": ("调查依据已变化", "交付岗", "重新调查当前版本。"),
}
BEFORE_PACKAGE = {
    "preflight_passed": (
        "正式月结预检通过，待复核",
        "财务主管",
        "请另一位有权限的会计独立复核本期预检。",
    ),
    "reviewed": (
        "正式月结已复核，待锁期",
        "财务主管",
        "请核对复核记录和本期期末余额，再确认锁期。",
    ),
    "locked": ("已锁期，待发布报表", "财务主管", "请核对本期正式报表，再确认发布。"),
    "published": (
        "报表已发布，待建立交付包",
        "档案管理岗",
        "请核对本期已发布报表和接收人，再准备交付包。",
    ),
}
STOPS = {
    "unchecked": "partial",
    "partial": "partial",
    "needs_review": "needs_review",
    "stale": "stale",
    "ask": "waiting_input",
}


def assess(scope, items, *, stop=None):
    checked, refs = [], []

    bindings = []

    def record(tool, fact):
        checked.append(fact)
        bindings.append(next(r["seq"] for r in refs if r["tool"] == tool))

    def finish(code, missing="", reason=None, *, close_state=None):
        headline, owner, action = BEFORE_PACKAGE[close_state] if close_state else RESULTS[code]
        return STOPS.get(code, "completed"), {
            "code": code,
            "headline": headline,
            "owner": owner,
            "next": action,
            "checked": checked,
            "missing": [missing] if missing else [],
            "signed": code == "signed",
            "references": refs,
            "checked_steps": bindings,
            "reason": reason or code,
            **({"close_state": close_state} if close_state else {}),
        }

    def conflict():
        return finish("needs_review", "来源或范围不一致", "conflict")

    def incomplete():
        return finish("partial", "缺少完整、可核实的来源")

    if not items:
        return incomplete()
    offset = (
        1
        if len(items) > 1
        and "delivery_batch" in items[0].missing
        and items[1].tool == "delivery.status"
        else 0
    )
    rows = {}
    for seq, item in enumerate(items[offset:], offset + 1):
        spec = TOOLS.get(item.tool)
        if not spec or item.tool in rows or len(item.evidence_refs) != 1:
            return conflict()
        ref = item.evidence_refs[0]
        if (
            ref.scope != scope
            or ref.object_type != item.tool
            or ref.object_id != f"{scope.book_id}/{scope.period}"
            or item.version != spec.version
            or not set(item.facts) <= set(spec.fields)
            or ref.fields != tuple(sorted(item.facts))
            or not ref.version
        ):
            return conflict()
        if item.status == "stale":
            return finish("stale", "来源版本变化")
        refs.append(dict(seq=seq, tool=item.tool, version=ref.version, fields=list(ref.fields)))
        rows[item.tool] = item
        if item.status == "conflict":
            return conflict()
    if stop == "needs_review":
        if (
            rows.get("delivery.status")
            and rows["delivery.status"].status == "ok"
            and rows["delivery.status"].facts.get("packages") == []
        ):
            record("delivery.status", "本期无交付包")
        return finish(stop, "规划未能继续或已请求人工介入", "handoff")
    if stop == "partial":
        return finish(stop, "调查达到时间或步数限制", "limit")
    delivery = rows.get("delivery.status")
    if not delivery:
        return incomplete()
    if "delivery_batch" in delivery.missing and delivery.facts.get("packages"):
        return finish("ask", "待选择批次")
    if delivery.coverage != "complete" or delivery.status != "ok" or delivery.missing:
        return incomplete()
    facts = delivery.facts
    packages = facts.get("packages")
    if not isinstance(packages, list):
        return incomplete()
    if packages:
        if (
            facts.get("selected") != packages[0]
            or len(set(packages)) != len(packages)
            or len(rows) != 1
        ):
            return conflict()
        version = facts.get("version")
        if type(version) is not int or version < 1 or type(facts.get("signed")) is not bool:
            return incomplete()
        signed = facts["signed"]
        record("delivery.status", f"第 {version} 版交付包" + ("已签收" if signed else "未签收"))
        return finish("signed" if signed else "unsigned")
    if any(facts.get(k) is not None for k in ("version", "signed", "selected")):
        return conflict()
    record("delivery.status", "本期无交付包")
    close = rows.get("close.blockers")
    if not close:
        return incomplete()
    if close.status == "unknown" and "close_check" in close.missing:
        if close.facts.get("state") == "no_run":
            record("close.blockers", "未找到月结检查记录")
        return finish("unchecked", "本期有效的月结检查")
    if any(i.coverage != "complete" or i.missing or i.status != "ok" for i in rows.values()):
        return incomplete()
    status = close.facts.get("state")
    codes = close.facts.get("blockers")
    if (
        not isinstance(codes, list)
        or type(close.facts.get("version")) is not int
        or close.facts["version"] < 1
    ):
        return incomplete()
    if status != "preflight_failed" and status not in BEFORE_PACKAGE:
        return finish("unchecked", "检查状态未知")
    if bool(codes) != (status == "preflight_failed"):
        return conflict()
    if not codes:
        record("close.blockers", BEFORE_PACKAGE[status][0])
        return finish("no_package", close_state=status)
    record("close.blockers", f"月结检查有 {len(codes)} 项阻断")
    if {"unposted_manual", "unposted_periodic"} & set(codes):
        vouchers = rows.get("voucher.status")
        if not vouchers or any(
            type(vouchers.facts.get(k)) is not int or vouchers.facts[k] < 0
            for k in ("draft_rows", "posted_vouchers")
        ):
            return incomplete()
        record("voucher.status", f"本期已记账凭证 {vouchers.facts['posted_vouchers']} 张")
    if "unapproved_drafts" in codes:
        review = rows.get("review.pending")
        if not review:
            return incomplete()
        pending = review.facts.get("pending")
        backlog = review.facts.get("posting_backlog")
        if type(pending) is not int or type(backlog) is not int:
            return incomplete()
        if pending <= 0 or pending > backlog:
            return conflict()
        record("review.pending", f"当前版本待复核草稿 {pending} 张")
        return finish("pending_review")
    return finish("blocked")
