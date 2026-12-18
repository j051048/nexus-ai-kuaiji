"""Local file contract for the published book. No implied vendor compatibility."""

import csv
import io
import json
from collections import defaultdict
from ..accounting.domain import AccountingError
from ..accounting.purpose import require_formal_output_allowed
from ..accounting.service import safe_csv_text
from ..import_wizard.parser import convert_money, MAX_ROWS
from ..posting.service import PostingService

HEAD = ["企业", "账套", "期间", "报表版本", "表名", "项目", "口径", "方向", "金额（元）"]
SHEETS = ("科目余额表", "明细账", "辅助账", "资产负债表", "利润表", "现金流量表")
FIELDS = (
    ("opening_cents", "期初", ""),
    ("debit_cents", "本期", "借"),
    ("credit_cents", "本期", "贷"),
    ("closing_cents", "期末", ""),
)


def parse_return(data):
    """One normalized Excel sheet or six distinctly named tabs. No formulas."""
    from ..import_wizard.parser import parse_csv, parse_xlsx

    if not data.startswith(b"PK"):
        return parse_csv(data)
    tabs = parse_xlsx(data, list_sheets=True)
    if len(tabs) != 1 and sorted(tabs) != sorted(SHEETS):
        raise AccountingError("请上传单表模板，或按六张表名逐页填写，不能缺页或多页", 422)
    result = dict(headers=HEAD, rows=[], row_positions=[])
    for tab in tabs:
        part = parse_xlsx(data, sheet_name=tab)
        if part["headers"] != HEAD:
            raise AccountingError(f"{tab} 表头与六表核对模板不符", 422)
        for n, row in zip(part["row_positions"], part["rows"], strict=True):
            if len(row) != len(HEAD) or (len(tabs) > 1 and row[4] != tab):
                raise AccountingError(f"{tab} 第{n}行 表名或列数不符", 422)
            if len(result["rows"]) >= MAX_ROWS:
                raise AccountingError("六表总行数超过上限", 413)
            result["rows"].append(row)
            result["row_positions"].append(n)
    return result


def snapshot(db, conn, actor, book, report):
    if not report:
        raise AccountingError("请先发布本期报表，再核对账表", 409)
    require_formal_output_allowed(conn, book, action="账表核对")
    b = book["id"]
    scope = [
        safe_csv_text(book["company_name"]),
        b,
        book["period"],
        f"v{report['version']}-{report['content_hash']}",
    ]
    amounts = {}

    def add(sheet, name, metric, direction, amount):
        key = (SHEETS[sheet], safe_csv_text(name), metric, direction)
        if key in amounts:
            raise AccountingError("内部核对项目重复，请核实档案编码", 409)
        amounts[key] = int(amount)

    trial = PostingService(db).trial_balance_in_transaction(conn, actor, b)
    aux = defaultdict(lambda: [0] * 5)
    ytd = defaultdict(lambda: [0, 0])

    def aux_key(code, raw):
        labels = json.loads(raw)
        return (
            code
            + " "
            + json.dumps(labels, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
            if labels
            else None
        )

    for r in conn.execute(
        "SELECT v.code,l.aux_json,l.opening_cents,l.ytd_debit_cents,l.ytd_credit_cents FROM opening_lines l JOIN opening_bindings b ON b.package_version_id=l.package_version_id JOIN ledger_account_versions v ON v.account_id=l.account_id AND v.version=l.account_version WHERE b.book_id=? AND b.status='active'",
        (b,),
    ).fetchall():
        key = aux_key(r["code"], r["aux_json"])
        for i, field in enumerate(("ytd_debit_cents", "ytd_credit_cents")):
            ytd[r["code"]][i] += r[field]
            if key:
                aux[key][i + 3] += r[field]
        if key:
            aux[key][0] += r["opening_cents"]
    for r in conn.execute(
        "SELECT v.voucher_type,v.voucher_no,l.line_no,l.code_snapshot,l.aux_json,l.debit_cents,l.credit_cents FROM voucher_lines l JOIN vouchers v ON v.id=l.voucher_id WHERE v.book_id=? AND v.status='posted' ORDER BY v.voucher_type,v.voucher_no,l.line_no",
        (b,),
    ).fetchall():
        code = r["code_snapshot"]
        name = f"{r['voucher_type']}-{r['voucher_no']} 第{r['line_no']}行 {code}"
        key = aux_key(code, r["aux_json"])
        for i, side in enumerate(("debit_cents", "credit_cents")):
            amount = r[side]
            if amount:
                add(1, name, "本期", "借" if i == 0 else "贷", amount)
            ytd[code][i] += amount
            if key:
                aux[key][i + 1] += amount
                aux[key][i + 3] += amount
    rows = trial["rows"]
    for r in [*rows, dict(trial["totals"], code="合计")]:
        for field, label, side in FIELDS:
            add(0, r["code"], label, side or "借正贷负", r[field])
    for i, side in enumerate(("借", "贷")):
        for code, values in sorted(ytd.items()):
            add(0, code, "累计发生", side, values[i])
        add(0, "合计", "累计发生", side, sum(a[i] for a in ytd.values()))
        add(1, "合计", "本期", side, trial["totals"][FIELDS[i + 1][0]])
        add(2, "合计", "本期", side, sum(a[i + 1] for a in aux.values()))
    for name, (opening, debit, credit, yd, yc) in sorted(aux.items()):
        for (_, label, side), amount in zip(
            FIELDS, (opening, debit, credit, opening + debit - credit)
        ):
            add(2, name, label, side or "借正贷负", amount)
        add(2, name, "累计发生", "借", yd)
        add(2, name, "累计发生", "贷", yc)
    content = json.loads(report["content_json"])
    for sheet, section, fields in (
        (
            3,
            "balance_sheet",
            dict(
                assets="资产合计",
                liabilities="负债合计",
                equity="权益合计",
                unclosed_profit="未结转损益",
            ),
        ),
        (
            4,
            "profit_statement",
            dict(revenue_cents="收入合计", expense_cents="费用合计", profit_cents="净利润"),
        ),
        (
            5,
            "cash_flow",
            dict(
                opening_cash_cents="期初现金",
                operating_cents="经营活动",
                investing_cents="投资活动",
                financing_cents="筹资活动",
                unclassified_cents="未分配",
                net_change_cents="净变动",
                closing_cash_cents="期末现金",
            ),
        ),
    ):
        data = content[section]
        for r in data.get("items", []):
            add(
                sheet,
                r["code"] + " " + r["name"],
                "期末" if sheet == 3 else "本期",
                "列报",
                r["amount_cents"],
            )
        for field, label in fields.items():
            add(
                sheet,
                label,
                "期初"
                if field.startswith("opening")
                else "期末"
                if sheet == 3 or field.startswith("closing")
                else "本期",
                "列报",
                data[field],
            )
    if len(amounts) > MAX_ROWS:
        raise AccountingError("超出单份核对文件行数上限，请人工核对，未截断", 409)
    return scope, amounts


def template(scope, amounts):
    out = io.StringIO(newline="")
    writer = csv.writer(out)
    writer.writerow(HEAD)
    writer.writerows([*scope, *key, ""] for key in amounts)
    return dict(csv="\ufeff" + out.getvalue(), count=len(amounts), version=scope[3])


def compare(table, scope, amounts, report):
    rows, errors, seen = [], [], set()
    accounts = {}
    content = json.loads(report["content_json"])
    for i, section in ((3, "balance_sheet"), (4, "profit_statement")):
        for r in content[section]["items"]:
            accounts[(SHEETS[i], safe_csv_text(r["code"] + " " + r["name"]))] = r["account_id"]
            accounts[(SHEETS[0], safe_csv_text(r["code"]))] = r["account_id"]

    def record(key, n, issue, value=None):
        sheet, name, metric, side = key
        if issue:
            errors.append(
                f"第{n}行 {sheet} {name} {metric}{side} {issue}"
                if n
                else f"{sheet} {name} {metric}{side} {issue}"
            )
        rows.append(
            dict(
                sheet=sheet,
                line=n,
                account=name,
                account_id=accounts.get((sheet, name)) if key in amounts else None,
                metric=metric,
                direction=side,
                internal=amounts.get(key),
                amount=value,
                issue=issue,
            )
        )

    for n, r in zip(table["row_positions"], table["rows"]):
        if len(r) != 9 or r[:4] != scope:
            errors.append(f"第{n}行 企业、账套、期间、报表版本或列数不符")
            continue
        key = tuple(r[4:8])
        if key not in amounts:
            record(
                key,
                n,
                "方向不符"
                if (*key[:3], {"借": "贷", "贷": "借"}.get(key[3])) in amounts
                else "多行",
            )
        elif key in seen:
            record(key, n, "重复")
        else:
            seen.add(key)
            try:
                value = convert_money(r[8], signed=True)
                record(key, n, "" if value == amounts[key] else "差额", value)
            except (ValueError, AccountingError):
                record(key, n, "金额无效" if r[8].strip() else "空值")
    for key in amounts:
        if key not in seen:
            record(key, None, "缺行")
    return dict(
        scope="ledger_v1",
        status="blocked" if errors else "ready",
        errors=errors,
        rows=rows,
        report_hash=report["content_hash"],
        report_id=report["id"],
        report_version=report["version"],
    )
