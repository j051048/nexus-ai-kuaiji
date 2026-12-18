# Stock source replay
import calendar
import datetime
import re
from ..accounting.domain import AccountingError
from ..accounting.invariants import money_to_cents

HEADER = "企业 日期 顺序 单据行号 仓库 物料 单位 类型 数量 金额 车辆 工单 原单或批准单".split()


def portion(value, count, available):
    return (2 * value * count + available) // (2 * available)


def calculate(rows, period):
    timeline = {}
    errors = []
    lines = []
    ids = set()
    units = {}
    last = calendar.monthrange(int(period[:4]), int(period[5:]))[1]
    for index, row in enumerate(rows, 2):
        if len(row) != 12:
            errors.append(f"第{index}行列数有误")
            continue
        day, seq, doc, store, part, unit, kind, qty, price, car, order, ref = row
        try:
            when = datetime.date.fromisoformat(day)
            if (
                day != when.isoformat()
                or day[:7] != period
                or not re.fullmatch(r"[1-9]\d{0,8}", seq)
            ):
                raise ValueError
            if not re.fullmatch(r"0|[1-9]\d{0,8}", qty) or (qty == "0" and kind != "结存"):
                raise ValueError
            if (
                not all((doc, store, part, unit))
                or units.setdefault(part, unit) != unit
                or doc in ids
            ):
                raise ValueError
            ids.add(doc)
            key = day, int(seq)
            if key in timeline:
                errors.append(f"{doc} 同日顺序重复")
                continue
            if not price:
                errors.append(f"{doc} 待价，请补齐原系统价格后重导")
                continue
            value = money_to_cents(price)
            if value < 0:
                raise ValueError
            timeline[key] = (doc, store, part, unit, kind, int(qty), value, car, order, ref)
        except (ValueError, AccountingError):
            errors.append(f"第{index}行 {doc} 日期、顺序、单号、数量、单位或金额无效")
    pools = {}
    transit = {}
    issues = {}
    estimates = {}
    closed = set()
    for (day, seq), (doc, store, part, unit, kind, n, value, car, order, ref) in sorted(
        timeline.items()
    ):
        key = (store, part)
        qty, total = pools.get(key, (0, 0))

        def fail(message):
            errors.append(f"{doc} {message}")

        if key in closed:
            fail("结存后仍有业务")
            continue
        cost = value
        if kind == "结存":
            closed.add(key)
            if (qty, total) != (n, value) or int(day[-2:]) != last:
                fail(f"期末结存不符，复算 {qty}{unit} / {total} 分")
        elif kind in ("期初", "入库", "调入", "退料", "盘盈", "暂估"):
            if kind == "期初" and (key in pools or day[-2:] != "01"):
                fail("期初必须是首日首行")
            if kind in ("暂估", "盘盈") and not ref:
                fail(kind + "缺批准单")
            if kind == "暂估":
                estimates[doc] = (key, n, value)
            if kind == "调入":
                move = transit.pop(ref, None)
                if not move or move[0] == store or move[1:3] != (part, n):
                    fail("调出原单、仓库或数量不符")
                    continue
                cost = move[3]
            if kind == "退料":
                issue = issues.get(ref)
                if not issue or issue[0] != key or issue[1] < n or issue[3:] != (car, order):
                    fail("退料缺领用原单或超量")
                    continue
                cost = portion(issue[2], n, issue[1])
                issues[ref] = (key, issue[1] - n, issue[2] - cost, car, order)
            if cost <= 0 and kind in ("期初", "入库", "暂估"):
                fail("待价，不得以零价代替")
            qty += n
            total += cost
        elif kind in ("领用", "调出", "盘亏", "暂估冲回"):
            if qty < n:
                fail("负库存")
                continue
            cost = portion(total, n, qty)
            if kind == "领用":
                if not car or not order:
                    fail("缺车辆或维修工单")
                issues[doc] = (key, n, cost, car, order)
            elif kind == "调出":
                transit[doc] = (store, part, n, cost)
            elif kind == "盘亏" and not ref:
                fail("盘亏缺批准单")
            elif kind == "暂估冲回":
                if estimates.pop(ref, None) != (key, n, value):
                    fail("暂估冲回与原单不符")
                cost = value
            qty -= n
            total -= cost
        else:
            fail("不支持的收发类型")
            continue
        if value != cost or total < 0 or (not qty and total):
            fail(f"成本不符，应为 {cost} 分，请回原系统核查")
        pools[key] = (qty, total)
        lines.append(
            dict(
                day=day,
                seq=seq,
                doc=doc,
                store=store,
                part=part,
                unit=unit,
                kind=kind,
                n=n,
                value=value,
                cost=cost,
                quantity=qty,
                balance=total,
                vehicle=car,
                order=order,
                ref=ref,
            )
        )
    errors.extend(f"{doc} 调拨在途" for doc in transit)
    errors.extend(f"{doc} 暂估未冲回，请提供最终价格及冲回明细" for doc in estimates)
    errors.extend(f"{s} {p} 缺期末结存" for s, p in pools.keys() - closed)
    if not pools:
        errors.append("没有有效记录")
    summary = {}
    for line in lines:
        if line["kind"] == "结存":
            continue
        key = line["store"], line["part"]
        report = summary.setdefault(
            key,
            dict(
                store=key[0],
                part=key[1],
                unit=line["unit"],
                opening=0,
                incoming=0,
                outgoing=0,
                opening_qty=0,
                incoming_qty=0,
                outgoing_qty=0,
            ),
        )
        field = (
            "opening"
            if line["kind"] == "期初"
            else "incoming"
            if line["kind"] in ("入库", "退料", "调入", "盘盈", "暂估")
            else "outgoing"
        )
        report[field] += line["cost"]
        report[field + "_qty"] += line["n"]
        report.update(closing=line["balance"], closing_qty=line["quantity"])
    return dict(
        errors=errors[:60],
        summary=list(summary.values()),
        lines=lines,
        total=sum(t for q, t in pools.values()),
    )
