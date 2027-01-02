"""Bounded monthly industry checks. The file amount is never the posting amount by default."""

from datetime import date
import re

from ..accounting.domain import AccountingError
from ..accounting.invariants import MAX_CENTS, import_money_cents
from ..documents.accrual_ledger import _month_end, _months_between, build_schedule

HOSPITAL_KINDS = {"hospital", "hospital_check", "hospital_stock"}
SCHEDULES = {"media_schedule", "property_prepaid"}
DIMENSIONS_EXTRA = {
    "media_followup": ("项目编号", "客户"),
    "media_schedule": ("项目编号", "客户"),
    "property_prepaid": ("小区", "收费项目", "收款方式"),
    "utilities": ("小区", "收费项目", "收款方式"),
    "taxi_ledger": ("车牌号",),
    "hospital_check": ("科室", "就诊类型", "结算类型"),
    "hospital_stock": ("科室", "类别"),
}
OPTIONAL_COLUMNS = {
    "taxi_ledger": {"配件"},
    "property_prepaid": {"期初已确认", "变更依据"},
    "media_schedule": {"期初已确认", "变更依据", "补开发票"},
}
AMOUNTS = {
    "media_followup": {"补开发票": "supplement", "本期回款": "received"},
    "media_schedule": {"本期成本": "cost", "本期开票": "invoiced", "本期回款": "received"},
    "property_prepaid": {"退款": "refund"},
    "utilities": {"退款": "refund", "已解缴": "remitted"},
    "taxi_ledger": {
        "实收": "received",
        "代付": "third_party",
        "押金": "deposit",
        "维修": "repair",
        "保险": "insurance",
        "折旧": "depreciation",
    },
    "hospital_check": {
        "自费到账": "self_paid",
        "医保申报": "claimed",
        "医保拨付": "settled",
        "医保拒付": "denied",
    },
    "hospital_stock": {"期初": "opening", "入库": "purchased", "期末": "closing"},
}
EXTRA_FIELDS = {
    "media_followup": ("单据号",),
    "media_schedule": ("单据号", "开始月份", "结束月份"),
    "property_prepaid": ("单据号", "合同号", "开始月份", "结束月份"),
    "taxi_ledger": ("单据号", "驾驶员编号", "合同号", "到期日"),
    "utilities": ("单据号",),
}
COLUMNS = {kind: (*EXTRA_FIELDS.get(kind, ()), *amounts) for kind, amounts in AMOUNTS.items()}


def _schedule(row, period, amount):
    start, end = row["开始月份"], row["结束月份"]
    for label in ("开始月份", "结束月份"):
        if not re.fullmatch(r"[1-9][0-9]{3}-(?:0[1-9]|1[0-2])", row[label]):
            raise ValueError(label + "须为有效的年-月")
    months = _months_between(start, end)
    if not 1 <= months <= 120 or not start <= period <= end:
        raise ValueError("开始月份至结束月份需包含本期且不超过120个月")
    if amount < months:
        raise ValueError("合同金额须满足每期至少一分")
    seq = _months_between(start, period)
    schedule = build_schedule(amount, months, start)
    current = schedule[seq - 1]["amount_cents"]
    monthly = schedule[0]["amount_cents"]
    prior = monthly * (seq - 1)
    return {
        "start": start,
        "end": end,
        "months": months,
        "seq": seq,
        "monthly": monthly,
        "last": schedule[-1]["amount_cents"],
    }, {"prior": prior, "current": current, "remaining": amount - current - prior}


def _extra_money(row, name):
    try:
        return import_money_cents(row[name], allow_grouping=True)
    except ValueError:
        raise ValueError(name + "须为非负金额且精确到分") from None


def _amend(row, period, timing, values):
    # The supplied opening amount is a cross-check, never evidence of posting.
    reason = row["变更依据"].strip()
    if not 3 <= len(reason) <= 100 or reason.startswith(("=", "+", "-", "@")):
        raise ValueError("变更依据请填写协议编号或说明（3至100字）")
    prior = _extra_money(row, "期初已确认")
    count = timing["months"] - timing["seq"] + 1
    balance = values["gross"] - prior - values.get("refund", 0)
    if balance < count or (timing["seq"] == 1 and prior):
        raise ValueError("请核对期初已确认金额和退款，已确认部分冲回须走凭证调整")
    plan = build_schedule(balance, count, period)
    current = plan[0]["amount_cents"]
    timing.update(change=reason, effective=period, monthly=current, last=plan[-1]["amount_cents"])
    return {"prior": prior, "current": current, "remaining": balance - current}


def period_line(kind, row, amount, period):
    if amount < 0:
        raise ValueError("金额不得为负，退费或冲销须单列")
    values = {"gross": amount}
    info = {"values": values}
    for name, key in AMOUNTS[kind].items():
        try:
            values[key] = import_money_cents(row[name], allow_grouping=True)
        except ValueError:
            raise ValueError(name + "须为非负金额且精确到分") from None
    for label, key in (("合同号", "contract"), ("驾驶员编号", "driver")):
        if label in EXTRA_FIELDS.get(kind, ()):
            value = row[label]
            if not value or value.startswith(("-", "+")) or len(value) > 80:
                raise ValueError(label + "缺失或格式不符")
            info[key] = value
    if kind in SCHEDULES:
        timing, portion = _schedule(row, period, amount)
        if values.get("refund", 0) > amount:
            raise ValueError("退款超过合同原额")
        amended = bool(row.get("变更依据"))
        if amended:
            if not row.get("期初已确认"):
                raise ValueError("合同变更须提供期初已确认金额")
            portion = _amend(row, period, timing, values)
        elif row.get("期初已确认") and not values.get("refund"):
            raise ValueError("填写期初已确认时须同时填写变更依据")
        if values.get("refund", 0) and not amended:
            info["issue"] = "存在退款，须按合同重新核定剩余履约额"
        else:
            info.update(timing)
            values.update(portion)
            if kind == "media_schedule":
                if "补开发票" in row:
                    values["supplement"] = _extra_money(row, "补开发票")
                    values["invoiced"] += values["supplement"]
                values["profit"] = values["current"] - values["cost"]
    elif kind == "media_followup":
        if not amount or not (values["received"] or values["supplement"]):
            raise ValueError("请核对项目合同额及结项补票、回款")
        info["followup"] = True
        values["invoiced"] = values["supplement"]
    elif kind == "utilities":
        values["unremitted"] = amount - values["refund"] - values["remitted"]
        if values["unremitted"]:
            info["issue"] = "解缴超过实收净额" if values["unremitted"] < 0 else "仍有待解缴款项"
    elif kind == "taxi_ledger":
        try:
            due_date = date.fromisoformat(row["到期日"])
        except ValueError:
            raise ValueError("到期日无效") from None
        age = (date.fromisoformat(_month_end(period)) - due_date).days
        info.update(due_date=due_date.isoformat(), days=max(0, age))
        values["cost"] = values["repair"] + values["insurance"] + values["depreciation"]
        if "配件" in row:
            values["parts"] = _extra_money(row, "配件")
            values["cost"] += values["parts"]
            values["operating_profit"] = amount - values["cost"]
        delta = amount - values["received"]
        values.update(due=max(0, delta), overpaid=max(0, -delta))
        for key, flag in (
            ("not_due", age <= 0),
            ("within30", 0 < age <= 30),
            ("within60", 30 < age <= 60),
            ("within90", 60 < age <= 90),
            ("over90", age > 90),
        ):
            values[key] = values["due"] if flag else 0
        reasons = []
        if values["third_party"]:
            reasons.append("代付须核实")
        if delta < 0:
            reasons.append("实收超过应收")
        if delta > 0 and age > 0:
            reasons.append(f"逾期 {age} 天")
        if reasons:
            info["issue"] = "、".join(reasons)
    elif kind == "hospital_check":
        values["pending"] = values["claimed"] - values["settled"] - values["denied"]
        if values["pending"] < 0:
            raise ValueError("医保拨付及拒付之和超过申报额")
        values["gap"] = amount - values["self_paid"] - values["claimed"]
        if values["denied"] or values["gap"] or values["pending"]:
            info["issue"] = "核对拒付、未结医保及日结差额"
    elif kind == "hospital_stock":
        values["gap"] = values["opening"] + values["purchased"] - amount - values["closing"]
        if values["gap"]:
            info["issue"] = "收发存不平，请回原系统核实"
    return info


def period_summary(kind, details, groups):
    if kind not in COLUMNS:
        return {}
    lines = {d["line"]: d["industry"] for d in details}
    refund = any(i.get("issue") for i in lines.values()) and kind == "property_prepaid"

    def sums(records):
        output = {}
        for item in records:
            for name, value in item["values"].items():
                if refund and name in ("current", "prior", "remaining"):
                    continue
                output[name] = output.get(name, 0) + value
                if abs(output[name]) > MAX_CENTS:
                    raise AccountingError("行业核算汇总金额超出范围")
        return output

    return {
        "industry": {
            "totals": sums(lines.values()),
            "exceptions": sum("issue" in x for x in lines.values()),
            "groups": [{"values": sums(lines[n] for n in group["lines"])} for group in groups],
        }
    }


def posting_basis(sheet):
    """Project immutable original lines into their monthly portion for both maker and reviewer."""
    if sheet["recipe"] not in SCHEDULES:
        return sheet
    if sheet.get("voucher_blocker"):
        raise AccountingError("本表暂不可按期制单", 409)
    details = []
    for row in sheet["details"]:
        info = row["industry"]
        values = info["values"]
        if (
            values["prior"] + values["current"] + values["remaining"] + values.get("refund", 0)
            != row["amount_cents"]
        ):
            raise AccountingError("排期与原额不符", 409)
        details.append(
            {**row, "amount_cents": values["current"], "contract_cents": row["amount_cents"]}
        )
    cents = {row["line"]: row["amount_cents"] for row in details}
    groups = [
        {**group, "total_cents": sum(cents[n] for n in group["lines"])} for group in sheet["groups"]
    ]
    if sum(cents.values()) != sheet["industry"]["totals"]["current"]:
        raise AccountingError("本期确认额与分组不符", 409)
    return {**sheet, "total_cents": sum(cents.values()), "details": details, "groups": groups}


def account_side(kind, account):
    name, code, category = account["name"], account["code"], account["category"]
    if code.startswith(("1001", "1002")):
        return None
    if category == "income" and name.startswith(("主营业务收入", "其他业务收入")):
        return "credit"
    if category == "liability" and name.startswith(("合同负债", "预收账款")):
        return "debit"
    if (
        kind == "media_schedule"
        and category == "asset"
        and name.startswith("应收账款")
        and code.startswith("1122")
    ):
        return "debit"
    return None


def check_accounts(kind, debit, credit):
    if kind in SCHEDULES and (
        account_side(kind, debit) != "debit" or account_side(kind, credit) != "credit"
    ):
        raise AccountingError(
            "借方请选择预收账款或合同负债（传媒可用应收账款），贷方请选择业务收入", 409
        )
