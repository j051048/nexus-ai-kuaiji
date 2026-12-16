"""Deterministic payroll engine (H1).

All amounts are integer cents and all percentages are integer basis points
(1 bp = 0.01%). Every rate, bracket, threshold, base floor and base ceiling
comes from the validated arguments; nothing statutory is hard-coded here and
no model participates in any amount. Rounding is half-up on non-negative
amounts via ``scale_bp``.
"""

from __future__ import annotations

from ..accounting.domain import AccountingError

LIMIT_CENTS = 1_000_000_000_000
MAX_QUANTITY = 1_000_000


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _int_value(value, label, low, high, *, allow_none=False):
    if value is None and allow_none:
        return None
    if not _is_int(value):
        raise AccountingError(f"{label}必须为整数", 422)
    if value < low or value > high:
        raise AccountingError(f"{label}超出允许范围", 422)
    return int(value)


def scale_bp(cents: int, rate_bp: int) -> int:
    """Half-up rounding of ``cents * rate_bp / 10000`` for non-negative ints."""

    if not _is_int(cents) or not _is_int(rate_bp) or cents < 0 or rate_bp < 0:
        raise AccountingError("工资计算只接受非负金额与基点", 422)
    return (cents * rate_bp + 5_000) // 10_000


def validate_iit_params(payload) -> dict:
    if not isinstance(payload, dict):
        raise AccountingError("个人所得税参数必须为对象", 422)
    basic = _int_value(
        payload.get("basic_deduction_cents"),
        "基本减除费用（分）",
        0,
        LIMIT_CENTS,
    )
    raw_brackets = payload.get("brackets")
    if not isinstance(raw_brackets, list) or not raw_brackets:
        raise AccountingError("个人所得税税率档不能为空", 422)
    if len(raw_brackets) > 100:
        raise AccountingError("个人所得税税率档不能超过 100 档", 422)
    brackets = []
    previous_upper = None
    for index, raw in enumerate(raw_brackets):
        if not isinstance(raw, dict):
            raise AccountingError("个人所得税税率档必须为对象", 422)
        seq = _int_value(raw.get("seq"), "税率档次序号", 1, 100)
        if seq != index + 1:
            raise AccountingError("个人所得税税率档次序号必须从 1 起连续递增", 422)
        lower = _int_value(raw.get("lower_cents"), "税率档下限（分）", 0, LIMIT_CENTS)
        upper = _int_value(
            raw.get("upper_cents"), "税率档上限（分）", 0, LIMIT_CENTS, allow_none=True
        )
        rate_bp = _int_value(raw.get("rate_bp"), "税率（基点）", 0, 100_000)
        quick = _int_value(
            raw.get("quick_deduction_cents"), "速算扣除数（分）", 0, LIMIT_CENTS
        )
        if index == 0:
            if lower != 0:
                raise AccountingError("个人所得税首档税率下限必须为 0", 422)
        else:
            if previous_upper is None:
                raise AccountingError("个人所得税税率档不得在末档之后继续设置", 422)
            if lower != previous_upper + 1:
                raise AccountingError("个人所得税税率档必须首尾相接且不重叠", 422)
        if upper is not None and upper < lower:
            raise AccountingError("个人所得税税率档上限不能小于下限", 422)
        brackets.append(
            {
                "seq": seq,
                "lower_cents": lower,
                "upper_cents": upper,
                "rate_bp": rate_bp,
                "quick_deduction_cents": quick,
            }
        )
        previous_upper = upper
    if previous_upper is not None and brackets[-1]["upper_cents"] is not None:
        # Explicitly open-ended or closed lists are both acceptable as long as
        # the engine refuses taxable amounts above the last covered limit.
        pass
    return {"basic_deduction_cents": basic, "brackets": brackets}


def validate_social_params(payload) -> dict:
    if not isinstance(payload, dict):
        raise AccountingError("社保参数必须为对象", 422)
    floor = _int_value(
        payload.get("base_floor_cents"), "社保缴费基数下限（分）", 0, LIMIT_CENTS, allow_none=True
    )
    ceiling = _int_value(
        payload.get("base_ceiling_cents"), "社保缴费基数上限（分）", 0, LIMIT_CENTS, allow_none=True
    )
    if floor is not None and ceiling is not None and floor > ceiling:
        raise AccountingError("社保缴费基数下限不能高于上限", 422)
    raw_items = payload.get("items")
    if not isinstance(raw_items, list) or not raw_items:
        raise AccountingError("社保缴纳项目不能为空", 422)
    if len(raw_items) > 60:
        raise AccountingError("社保缴纳项目不能超过 60 项", 422)
    items = []
    codes = set()
    for raw in raw_items:
        if not isinstance(raw, dict):
            raise AccountingError("社保缴纳项目必须为对象", 422)
        code = raw.get("code")
        name = raw.get("name")
        if not isinstance(code, str) or not 2 <= len(code.strip()) <= 40:
            raise AccountingError("社保项目编码长度需为 2-40 字", 422)
        if not isinstance(name, str) or not 2 <= len(name.strip()) <= 100:
            raise AccountingError("社保项目名称长度需为 2-100 字", 422)
        code = code.strip()
        name = name.strip()
        if code in codes:
            raise AccountingError(f"社保项目编码重复：{code}", 422)
        side = raw.get("side")
        if side not in ("employee", "employer"):
            raise AccountingError("社保项目缴纳方只能为 employee 或 employer", 422)
        rate_bp = _int_value(raw.get("rate_bp"), "社保费率（基点）", 0, 100_000)
        codes.add(code)
        items.append({"code": code, "name": name, "side": side, "rate_bp": rate_bp})
    return {"base_floor_cents": floor, "base_ceiling_cents": ceiling, "items": items}


def validate_policy_params(payload) -> dict:
    if not isinstance(payload, dict):
        raise AccountingError("政策参数必须为对象", 422)
    if "iit" not in payload or "social_insurance" not in payload:
        raise AccountingError("政策参数必须同时包含 iit 与 social_insurance", 422)
    return {
        "iit": validate_iit_params(payload["iit"]),
        "social_insurance": validate_social_params(payload["social_insurance"]),
    }


def _line_amount(rule: dict, base_salary_cents: int, quantities: dict) -> int:
    kind = rule["calc_kind"]
    if kind == "fixed":
        amount = int(rule["fixed_cents"])
    elif kind == "per_unit":
        quantity = quantities.get(rule["code"])
        if quantity is None:
            raise AccountingError(
                f"缺少按单位计薪工资项目的数量：{rule['name']}（{rule['code']}）", 422
            )
        amount = int(rule["unit_price_cents"]) * int(quantity)
    elif kind == "percent":
        amount = scale_bp(base_salary_cents, int(rule["rate_bp"]))
    else:  # pragma: no cover - guarded by the database and the service
        raise AccountingError("工资项目计算方式无效", 422)
    if amount < 0 or amount > LIMIT_CENTS:
        raise AccountingError(f"工资项目金额超出允许范围：{rule['name']}", 422)
    return amount


def compute_payslip(
    employee: dict,
    rules: list[dict],
    policy: dict,
    *,
    base_salary_cents: int,
    si_base_cents: int | None,
    special_deduction_cents: int,
    quantities: dict[str, int],
) -> dict:
    """Compute one synthetic employee payslip in integer cents."""

    base_salary_cents = _int_value(base_salary_cents, "基本工资（分）", 0, LIMIT_CENTS)
    special_deduction_cents = _int_value(
        special_deduction_cents, "专项附加扣除（分）", 0, LIMIT_CENTS
    )
    if si_base_cents is not None:
        si_base_cents = _int_value(si_base_cents, "社保缴费基数（分）", 0, LIMIT_CENTS)
    if not isinstance(quantities, dict):
        raise AccountingError("工资项目数量必须为对象", 422)
    clean_quantities: dict[str, int] = {}
    for code, quantity in quantities.items():
        if not isinstance(code, str) or not code.strip():
            raise AccountingError("工资项目数量编码必须为文本", 422)
        clean_quantities[code.strip()] = _int_value(
            quantity, f"工资项目数量（{code}）", 0, MAX_QUANTITY
        )
    known_codes = {rule["code"] for rule in rules}
    for code in clean_quantities:
        if code not in known_codes:
            raise AccountingError(f"数量包含未定义的工资项目：{code}", 422)
    per_unit_rules = {rule["code"] for rule in rules if rule["calc_kind"] == "per_unit"}
    for code in clean_quantities:
        if code not in per_unit_rules:
            raise AccountingError(f"仅按单位计薪的工资项目可以填写数量：{code}", 422)

    earnings = []
    deductions = []
    for rule in sorted(rules, key=lambda item: (item["code"],)):
        target = earnings if rule["category"] == "earning" else deductions
        target.append(
            {
                "code": rule["code"],
                "name": rule["name"],
                "calc_kind": rule["calc_kind"],
                "amount_cents": _line_amount(rule, base_salary_cents, clean_quantities),
            }
        )
    gross_cents = base_salary_cents + sum(line["amount_cents"] for line in earnings)
    deduction_cents = sum(line["amount_cents"] for line in deductions)
    if gross_cents > LIMIT_CENTS:
        raise AccountingError("应发工资超出允许范围", 422)

    social = policy["social_insurance"]
    raw_si_base = gross_cents if si_base_cents is None else si_base_cents
    si_base = raw_si_base
    if social["base_floor_cents"] is not None and si_base < social["base_floor_cents"]:
        si_base = int(social["base_floor_cents"])
    if social["base_ceiling_cents"] is not None and si_base > social["base_ceiling_cents"]:
        si_base = int(social["base_ceiling_cents"])
    si_lines = []
    employee_si_cents = 0
    employer_si_cents = 0
    for item in social["items"]:
        amount = scale_bp(si_base, int(item["rate_bp"]))
        if item["side"] == "employee":
            employee_si_cents += amount
        else:
            employer_si_cents += amount
        si_lines.append(
            {
                "code": item["code"],
                "name": item["name"],
                "side": item["side"],
                "rate_bp": int(item["rate_bp"]),
                "base_cents": si_base,
                "amount_cents": amount,
            }
        )
    if employee_si_cents + employer_si_cents > LIMIT_CENTS:
        raise AccountingError("社保金额超出允许范围", 422)

    iit = policy["iit"]
    taxable_cents = max(
        0,
        gross_cents
        - deduction_cents
        - employee_si_cents
        - int(iit["basic_deduction_cents"])
        - special_deduction_cents,
    )
    bracket = None
    for candidate in iit["brackets"]:
        upper = candidate["upper_cents"]
        if taxable_cents >= int(candidate["lower_cents"]) and (
            upper is None or taxable_cents <= int(upper)
        ):
            bracket = candidate
            break
    if bracket is None:
        raise AccountingError(
            "缺少覆盖该应纳税所得额的个人所得税税率档，请先登记覆盖该金额的政策版本", 409
        )
    iit_before = scale_bp(taxable_cents, int(bracket["rate_bp"]))
    iit_cents = max(0, iit_before - int(bracket["quick_deduction_cents"]))
    net_pay_cents = gross_cents - deduction_cents - employee_si_cents - iit_cents
    if net_pay_cents < 0:
        raise AccountingError("实发工资为负，请检查工资项目、社保与个税政策参数", 422)
    employer_cost_cents = gross_cents + employer_si_cents
    return {
        "employee_id": employee["id"],
        "employee_code": employee["code"],
        "employee_name": employee["name"],
        "department": employee.get("department", ""),
        "base_salary_cents": base_salary_cents,
        "earnings": earnings,
        "deductions": deductions,
        "gross_cents": gross_cents,
        "deduction_cents": deduction_cents,
        "si_base_cents": si_base,
        "si_lines": si_lines,
        "employee_si_cents": employee_si_cents,
        "employer_si_cents": employer_si_cents,
        "special_deduction_cents": special_deduction_cents,
        "taxable_cents": taxable_cents,
        "bracket_seq": int(bracket["seq"]),
        "iit_rate_bp": int(bracket["rate_bp"]),
        "iit_quick_deduction_cents": int(bracket["quick_deduction_cents"]),
        "iit_cents": iit_cents,
        "net_pay_cents": net_pay_cents,
        "employer_cost_cents": employer_cost_cents,
    }
