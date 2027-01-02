"""Bounded Chinese read requests. No model, free SQL, or actions."""

from __future__ import annotations
from dataclasses import dataclass
import re

from ..accounting.domain import AccountingError
from ..accounting.invariants import MAX_CENTS, import_money_cents, validate_period
from ..documents.accrual_ledger import _index_to_period, _month_index

LIMIT = 20000
HELP = "只支持查数，请明确期间和单个对象。例如“本月给甲公司付了多少钱”“上月银行收入合计多少”“本月车牌川A12345有哪些原表”。"


@dataclass(frozen=True)
class Plan:
    basis: str
    direction: str = ""
    column: str = ""
    marker: str = ""
    five: bool = False


def parse(args):
    if not args.question:
        return args, None
    text = args.question.strip().rstrip("？?。").strip()
    if re.search(
        r"审批|核销|制单|导出|提交|审核|删|改账|过账|记账(?!凭证)|发送|转账|批准|执行|指令|[;；。！？\n]",
        text,
    ):
        raise AccountingError(HELP, 422)
    start, end = args.period, args.through or args.period
    prefix = re.match(
        r"^(?:(?:请)?(?:查询|查一下|查查|查)\s*)?(本月|上月|这个月|上个月|今年|本年|近(?:[1-9]|1[012])个月|20[0-9]{2}[年-](?:1[012]|0?[1-9])(?![0-9])月?)?",
        text,
    )
    t = prefix[1]
    rest = text[prefix.end() :].strip()
    if t:
        start = end
        if t in ("上月", "上个月"):
            start = end = _index_to_period(_month_index(end) - 1)
        elif t in ("今年", "本年"):
            start = end[:4] + "-01"
        elif t.startswith("近"):
            start = _index_to_period(_month_index(end) - int(t[1:-2]) + 1)
        elif t.startswith("20"):
            start = end = t[:4] + "-" + t[5:].removesuffix("月").zfill(2)
    try:
        validate_period(start)
        validate_period(end)
    except ValueError:
        raise AccountingError(HELP, 422) from None
    scope = re.match(
        r"^((?:五|5)家(?:公司|企业|单位)|各单位|各公司|全部授权单位)(?:一共|合计)?", rest
    )
    five = False
    if scope:
        five = scope[1][0] in "五5"
        if args.company_id:
            raise AccountingError("问题涉及多家单位，请先将查数单位改为全部授权单位", 422)
        rest = rest[scope.end() :].strip()

    def result(kind, basis, term="", direction="", column="", marker="", amount=None):
        return args.model_copy(
            update=dict(
                period=start, through=end, kind=kind, q=term, minimum=amount, maximum=amount
            )
        ), Plan(basis, direction, column, marker, five)

    def name(value):
        val = value.strip()
        quoted = val.startswith("「") and val.endswith("」")
        if quoted:
            val = val[1:-1].strip()
        if (
            not val
            or len(val) > 80
            or re.search(r"[!?%*|‘’<>、，,「」]", val)
            or not quoted
            and re.search("并且|或者|以及|和|及|与|全部|所有|本月|上月", val)
        ):
            raise AccountingError(HELP, 422)
        return val

    if m := re.fullmatch(r"(?:给|向)(.+?)(?:付款|支付|付)(?:了)?(?:合计)?多少(?:钱|元)?", rest):
        return result("bank", "银行支出流水，按收款方全称匹配", name(m[1]), "expense", "party")
    if m := re.fullmatch(r"收到(.+?)(?:的)?(?:回款|付款|款项)(?:合计)?多少(?:钱|元)?", rest):
        return result("bank", "银行收入流水，按付款方全称匹配", name(m[1]), "income", "party")
    if m := re.fullmatch(r"银行(支出|收入)(?:合计|总额)?(?:是|有)?多少(?:钱|元)?", rest):
        return result(
            "bank", "银行" + m[1] + "流水合计", direction="expense" if m[1] == "支出" else "income"
        )
    if re.fullmatch(r"(?:有)?(?:已记账凭证(?:有)?(?:多少|几)张|(?:多少|几)张已记账凭证)", rest):
        return result("voucher", "已记账凭证张数")
    if m := re.fullmatch(
        r"(?:金额(?:等于|为)?)?([0-9]{1,12}(?:[.][0-9]{1,2})?)元(?:的|有)哪些?(?:业务|记录|单据)|金额为([0-9]{1,12}(?:[.][0-9]{1,2})?)元的(?:业务|记录)",
        rest,
    ):
        try:
            cents = import_money_cents(m[1] or m[2])
        except ValueError:
            raise AccountingError("请核对金额范围与小数位", 422) from None
        return result("all", "按金额绝对值逐条列示，各来源不相加", amount=cents)
    if m := re.fullmatch(
        r"(项目|车牌|车辆|合同号|合同|供应商)(.+?)(?:有|的)哪些(原表|记录|凭证|业务|付款|发票|合同)",
        rest,
    ):
        term = name(m[2])
        kind = {
            "原表": "sheet",
            "凭证": "voucher",
            "付款": "payment",
            "发票": "invoice",
            "合同": "contract",
        }.get(m[3], "all")
        if kind == "sheet" and m[1] in ("车牌", "车辆", "项目"):
            return result(
                kind,
                "按原表" + m[1] + "编号匹配，原额不作本期收入合计",
                term,
                column="sheet_key",
                marker=m[1],
            )
        return result(kind, "按编号、往来方或摘要查找相关记录，不认定勾稽关系", term)
    raise AccountingError(HELP, 422)


def summary(plan, books, rows, args):
    groups = {}
    authorized = {b["company_id"]: b["company_name"] for b in books.values()}
    if plan.five and len(authorized) != 5:
        raise AccountingError(
            "所选期间可查单位不足或超过五家，不能按五家合计，请核对授权和期间", 422
        )
    if len(rows) > LIMIT:
        raise AccountingError("命中超过两万条，请指定单位或缩短期间再查询", 422)
    for row in rows:
        book = books[row["book_id"]]
        key = book["company_id"]
        item = groups.setdefault(
            key, dict(company_id=key, name=book["company_name"], count=0, total_cents=None)
        )
        item["count"] += 1
        if plan.direction:
            cents = row["amount_cents"]
            if not isinstance(cents, int) or not 0 <= cents <= MAX_CENTS:
                raise AccountingError("部分流水金额异常，不能合计", 409)
            item["total_cents"] = (item["total_cents"] or 0) + cents
    total = sum(x["total_cents"] for x in groups.values()) if groups and plan.direction else None
    if total is not None and total > MAX_CENTS:
        raise AccountingError("金额超出显示范围，请缩小查询范围", 422)
    return dict(
        basis=plan.basis,
        no_hits=sorted(authorized[k] for k in authorized.keys() - groups.keys()),
        period=args.period,
        through=args.through,
        count=len(rows),
        total_cents=total,
        units=sorted(groups.values(), key=lambda x: (x["name"], x["company_id"])),
    )
