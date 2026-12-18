"""Versioned month-end evidence. Review does not post, pay or close an external book."""

import base64
from datetime import date
import hashlib
import json
import re
from uuid import uuid4
from typing import Literal

from fastapi import Depends, Request
from pydantic import Field, StrictStr

from ..accounting.domain import AccountingError, Actor
from ..accounting.access import AccessControl
from ..accounting.database import PostgresConnection
from ..accounting.models import InputModel
from ..accounting.service import now
from ..tplus_recon import readback
from ..periodic.preparation import may_prepare_period, require_period_preparer
from ..import_wizard.parser import convert_money, parse_csv, parse_xlsx

HEADER = "模板 期间 凭证块 科目 方向 金额 辅助 分摊期 原始合计".split()
HEAD = "企业 期间 表名 项目 单位 金额".split()
EXTERNAL = {
    "资产合计": ("资产负债表", "balance_sheet", "assets"),
    "负债合计": ("资产负债表", "balance_sheet", "liabilities"),
    "权益合计": ("资产负债表", "balance_sheet", "equity"),
    "营业收入": ("利润表", "profit_statement", "revenue_cents"),
    "成本费用": ("利润表", "profit_statement", "expense_cents"),
    "利润": ("利润表", "profit_statement", "profit_cents"),
    "期初现金": ("现金流量表", "cash_flow", "opening_cash_cents"),
    "现金净变动": ("现金流量表", "cash_flow", "net_change_cents"),
    "期末现金": ("现金流量表", "cash_flow", "closing_cash_cents"),
}


def inspect_sheets(sheets, period, positions=None):
    errors, blocks, seen = [], {}, set()
    rows = []
    for tab, table in sheets.items():
        if table[0] != HEADER or len(table) < 2:
            errors.append(f"{tab}!A1 请使用已核定的九列表头并填写明细")
            continue
        for i, r in enumerate(table[1:]):
            n = positions[tab][i] if positions else i + 2

            def issue(c, msg):
                errors.append(f"{tab}!{c}{n} {msg}")

            if len(r) != 9 or tuple(r) in seen:
                issue("A", "列数错误或明细重复")
                continue
            seen.add(tuple(r))
            kind, month, group, code, side, amount, vehicle, part, total = r
            if kind not in ("A1", "B1", "C1", "D1"):
                issue("A", "未经批准的模板版本")
            if month != period:
                issue("B", "期间不符")
            if not group.strip():
                issue("C", "未指定凭证块")
            if not re.fullmatch(r"[0-9][0-9.]{2,31}", code):
                issue("D", "请核对科目编码")
            if side not in ("借", "贷"):
                issue("E", "方向须为借或贷")
                continue
            if not vehicle.strip():
                issue("G", "缺少单车或辅助核算依据")
            if not re.fullmatch(r"[1-9]\d{0,2}/[1-9]\d{0,2}", part):
                issue("H", "分摊期应为序号/总期数")
                continue
            seq, count = map(int, part.split("/"))
            if seq > count:
                issue("H", "分摊期次错误")
                continue
            try:
                value = convert_money(amount)
                basis = convert_money(total)
            except (ValueError, AccountingError):
                issue("F", "金额或原始合计无效，请检查公式与缓存")
                continue
            due = basis // count + (basis % count if seq == count else 0)
            if value != due or value <= 0:
                issue("F", f"金额与分摊依据不一致或为零，按末期补差应为 {due} 分")
            vehicle, sep, spec = vehicle.partition("|")
            if sep and (not vehicle.strip() or not spec.strip()):
                issue("G", "请填写原始依据和辅助档案编码")
            key = (kind, group, vehicle)
            block = blocks.setdefault(key, {"借": 0, "贷": 0, "cell": f"{tab}!F{n}"})
            block[side] += value
            rows.append(
                dict(
                    original_cents=basis,
                    part=part,
                    sheet=tab,
                    line=n,
                    account=code,
                    amount=value,
                    side=side,
                    vehicle=vehicle,
                    auxiliary_spec=spec,
                    group=group,
                    template=kind,
                )
            )
    policies = {}
    for (kind, group, vehicle), b in blocks.items():
        if kind == "B1" and policies.setdefault(vehicle, group) != group:
            errors.append(f"{b['cell']} 保单 {vehicle} 重复，请核对凭证块")
        if b["借"] != b["贷"]:
            errors.append(f"{b['cell']} {group} 借贷差 {b['借'] - b['贷']} 分")
    if not rows:
        errors.append("没有有效明细")
    return dict(
        status="blocked" if errors else "ready",
        errors=errors[:50],
        rows=rows,
        sheets=len(sheets),
        blocks_detail=[
            dict(template=k, group=g, vehicle=v, debit=t["借"], credit=t["贷"], cell=t["cell"])
            for (k, g, v), t in blocks.items()
        ],
        blocks=len({k[:2] for k in blocks}),
    )


def workbook(data, period):
    tabs = parse_xlsx(data, list_sheets=True)
    if not 1 <= len(tabs) <= 32:
        raise AccountingError("底稿应包含 1 至 32 张表", 422)
    sheets, positions = {}, {}
    for tab in tabs:
        table = parse_xlsx(data, sheet_name=tab)
        positions[tab] = table["row_positions"]
        sheets[tab] = [table["headers"], *table["rows"]]
    return inspect_sheets(sheets, period, positions)


def read_external(data, company, period, report):
    table = parse_csv(data)
    errors, rows, values = [], [], {}
    if table["headers"] != HEAD:
        errors.append("请按三表摘要模板核对表头")
    for n, row in zip(table["row_positions"], table["rows"]):
        if len(row) != 6 or row[:2] != [company, period] or row[4] != "元":
            errors.append(f"第{n}行 企业、期间、单位或列数不符")
            continue
        tab, name = row[2:4]
        if name in values or name not in EXTERNAL or tab != EXTERNAL[name][0]:
            errors.append(f"第{n}行 表名、项目不符或重复")
            continue
        try:
            v = convert_money(row[5], signed=True)
        except (ValueError, AccountingError):
            errors.append(f"第{n}行 金额无效")
            continue
        values[name] = v
        _, section, key = EXTERNAL[name]
        expected = report[section].get(key) if report else None
        rows.append(dict(sheet=tab, line=n, account=name, amount=v, internal=expected))
        if report and expected != v:
            errors.append(f"第{n}行 {name} 与内部快照不一致")
    missing = EXTERNAL.keys() - values.keys()
    if missing:
        errors.append("缺少 " + "、".join(sorted(missing)))
    elif (
        values["资产合计"] != values["负债合计"] + values["权益合计"]
        or values["营业收入"] != values["成本费用"] + values["利润"]
        or values["期初现金"] + values["现金净变动"] != values["期末现金"]
    ):
        errors.append("请核对三表合计与符号")
    return dict(
        rows=rows,
        errors=errors[:50],
        status="blocked" if errors else "ready" if report else "pending_report",
    )


def channel(r):
    return r["source_ref"].partition(":")[0]


def allocate(entries, slips, split_basis=""):
    totals = {"weaver_oa_paid": 0, "chuguan_payment": 0}
    keys = set()
    for r in entries:
        if channel(r) not in totals or r["status"] != "imported":
            raise AccountingError("只允许未建单、无异常的两类已付行", 409)
        totals[channel(r)] += r["amount_cents"]
        keys.add((r["supplier_name"], r["payee_account"], r["payment_date"]))
    for r in slips:
        if r["direction"] != "out" or not r["counterparty_account"]:
            raise AccountingError("退款或缺少账号，请人工核对", 409)
        keys.add((r["counterparty_name"], r["counterparty_account"], r["trade_date"]))
    amount = sum(r["amount_cents"] for r in slips)
    if split_basis.strip():
        if len(slips) < 2 or len(split_basis.strip()) < 4:
            raise AccountingError("分次支付须提供多笔回单和付款依据", 409)
        keys = {(name, account, str(day)[:7]) for name, account, day in keys}
    if len(set(totals.values())) == 1 and amount > totals["weaver_oa_paid"]:
        raise AccountingError("合计不一致，手续费须凭回单单独核对", 409)
    if not amount or len(keys) != 1 or set(totals.values()) != {amount}:
        raise AccountingError("两份已付清单与银行回单的对象、日期或合计不一致", 409)
    return amount


Kind = Literal["workbook", "external", "paid", "adjustment"]


class Adjustment(InputModel):
    revision: int = Field(ge=0)
    target: StrictStr = Field(pattern=r"^20[0-9]{2}-(0[1-9]|1[0-2])$")
    due: date
    reason: StrictStr = Field(min_length=4, max_length=300)


def variances(conn, book):
    return [
        dict(
            id=r["id"],
            account=r["evidence_ref"],
            amount=r["actual_cents"],
            internal=r["expected_cents"],
            version=r["policy_version"],
            fingerprint=r["policy_fingerprint"],
        )
        for r in conn.execute(
            "SELECT * FROM fee_receivable_variances WHERE book_id=? AND period=? AND status='pending' ORDER BY id",
            (book["id"], book["period"]),
        ).fetchall()
    ]


def advisory(conn, book):
    from ..b04_close.service import advisory_policy

    return advisory_policy(conn, book["id"], book["period"])


class Upload(InputModel):
    kind: Literal["workbook", "external"]
    revision: int = Field(ge=0)
    data: StrictStr = Field(max_length=2_800_000, min_length=1)


class Generate(InputModel):
    revision: int = Field(ge=1)
    digest: StrictStr = Field(min_length=64, max_length=64)


class Withdraw(Generate):
    reason: StrictStr = Field(min_length=4, max_length=300)


class Link(InputModel):
    split_basis: StrictStr = Field(default="", max_length=300)
    revision: int = Field(ge=0)
    entries: dict[str, int] = Field(min_length=2, max_length=100)
    slips: list[StrictStr] = Field(min_length=1, max_length=100)


def latest(conn, b, kind, revision=None):
    sql = "SELECT * FROM month_end_evidence WHERE book_id=? AND kind=?"
    params = [b, kind]
    if revision is not None:
        sql += " AND revision=?"
        params.append(revision)
    r = conn.execute(sql + " ORDER BY revision DESC LIMIT 1", tuple(params)).fetchone()
    return dict(r) if r else None


def reviewer_active(conn, book, uid):
    if isinstance(conn, PostgresConnection):
        return bool(
            conn.execute(
                "SELECT 1 FROM rr_book_permissions WHERE user_id=? AND book_id=? AND can_review",
                (uid, book["id"]),
            ).fetchone()
        )
    try:
        AccessControl().book(conn, Actor(uid, book["firm_id"]), book["id"], "review")
        return True
    except AccountingError:
        return False


def report_for(conn, b):
    return conn.execute(
        "SELECT id,version,content_json,content_hash FROM report_runs WHERE book_id=? AND status='published' ORDER BY version DESC LIMIT 1",
        (b,),
    ).fetchone()


def paid_rows(conn, b):
    return [
        dict(r)
        for r in conn.execute(
            "SELECT id,version,source_ref,supplier_name,payment_date,amount_cents,payee_account,status,document_id,invoice_status FROM payment_ledger_entries WHERE book_id=? AND source_type='oa_paid_list' AND (source_ref LIKE ? OR source_ref LIKE ?) ORDER BY source_ref,id",
            (b, "weaver_oa_paid:%", "chuguan_payment:%"),
        ).fetchall()
    ]


def slips_for(conn, b):
    return [
        dict(r)
        for r in conn.execute(
            "SELECT id,receipt_no,trade_date,direction,counterparty_name,counterparty_account,amount_cents FROM writeoff_receipts WHERE book_id=? AND direction='out' ORDER BY trade_date,id",
            (b,),
        ).fetchall()
    ]


def stale_paid(conn, book):
    # A replacement is a new submission + signature for the entire original group.
    seen = set()
    stale = []
    active = {}
    for r in conn.execute(
        "SELECT revision,actor_id,result_json FROM month_end_evidence WHERE book_id=? AND kind='paid' AND step='sign' ORDER BY revision DESC",
        (book["id"],),
    ).fetchall():
        ids = set(json.loads(r["result_json"])["entries"])
        if not ids & seen:
            uid = r["actor_id"]
            if uid not in active:
                active[uid] = reviewer_active(conn, book, uid)
            if not active[uid]:
                stale.append(r["revision"])
        seen.update(ids)
    return stale


def linked(conn, book):
    ids, used = {}, set()
    for event in conn.execute(
        "SELECT actor_id,result_json FROM month_end_evidence WHERE book_id=? AND kind='paid' AND step='sign' ORDER BY revision",
        (book["id"],),
    ).fetchall():
        group = json.loads(event["result_json"])
        used.update(group["slips"])
        for key, v in group["entries"].items():
            ids[key] = (v, event["actor_id"])
    return ids, used


def verify_paid(conn, book, row):
    if row["source_type"] != "oa_paid_list" or channel(row) not in (
        "weaver_oa_paid",
        "chuguan_payment",
    ):
        return
    if channel(row) != "weaver_oa_paid":
        raise AccountingError("出管行只用于回单核对，请从对应 OA 行建单", 409)
    ids, _ = linked(conn, book)
    if row["id"] not in ids:
        raise AccountingError("请先核对两份已付清单与回单并独立签认", 409)
    version, uid = ids[row["id"]]
    if version != row["version"] or not reviewer_active(conn, book, uid):
        raise AccountingError("已付清单版本或签认权限已变化", 409)


def account_versions(conn, b, rows):
    active = {}
    for item in conn.execute(
        "SELECT a.id,v.version AS current_version,v.code FROM ledger_accounts a "
        "JOIN ledger_periods lp ON lp.ledger_id=a.ledger_id JOIN books b ON b.id=lp.book_id "
        "JOIN ledger_account_versions v ON v.account_id=a.id AND v.version=("
        "SELECT MAX(av.version) FROM ledger_account_versions av WHERE av.account_id=a.id AND av.effective_from<=b.period) "
        "WHERE lp.book_id=? AND a.status='active' AND v.status='active' AND v.is_leaf=1 "
        "AND (v.effective_to IS NULL OR v.effective_to>=b.period)",
        (b,),
    ).fetchall():
        active.setdefault(item["code"], []).append([item["id"], item["current_version"]])
    return {r["account"]: active.get(r["account"], []) for r in rows}


def _transport_reference(conn, book, cell, source, aux):
    """Verify explicit external codes without deriving a project from a plate or a name."""
    day = source.get("日期", "")
    if set(source) != {"车辆", "驾驶员", "合同", "日期"} or not (
        "project" in aux or "counterparty" in aux
    ):
        raise AccountingError(
            f"{cell} 运输对照须填车辆、驾驶员、合同、日期及科目要求的项目或往来编码", 422
        )
    try:
        parsed = date.fromisoformat(day)
    except ValueError:
        raise AccountingError(f"{cell} 运输日期应为年-月-日", 422)
    if parsed.isoformat() != day or day[:7] != book["period"]:
        raise AccountingError(f"{cell} 运输日期不在本期", 422)
    # In contrast to a search by historical name, the workbook requires both
    # external IDs, a shared contract and exactly one valid assignment.
    rows = conn.execute(
        "SELECT a.id AS assignment_id,v.id AS vehicle_id,v.version AS vehicle_version,"
        "d.id AS driver_id,d.version AS driver_version,p.id AS project_link,c.id AS customer_link,"
        "p.target_id AS project,c.target_id AS counterparty FROM transport_assignments a "
        "JOIN transport_subjects v ON v.id=a.vehicle_id AND v.company_id=a.company_id AND v.firm_id=a.firm_id "
        "JOIN transport_subjects d ON d.id=a.driver_id AND d.company_id=a.company_id AND d.firm_id=a.firm_id "
        "JOIN transport_relations p ON p.subject_id=v.id AND p.company_id=a.company_id AND p.firm_id=a.firm_id "
        "AND p.target_kind='project' AND p.status='active' AND p.contract_external_id=a.contract_external_id "
        "JOIN transport_relations c ON c.subject_id=d.id AND c.company_id=a.company_id AND c.firm_id=a.firm_id "
        "AND c.target_kind='counterparty' AND c.status='active' AND c.contract_external_id=a.contract_external_id "
        "JOIN company_master_entities e ON e.id=p.target_id AND e.company_id=a.company_id AND e.firm_id=a.firm_id AND e.active=1 AND e.kind='project' "
        "JOIN company_master_entities f ON f.id=c.target_id AND f.company_id=a.company_id AND f.firm_id=a.firm_id AND f.active=1 AND f.kind='counterparty' "
        "WHERE a.firm_id=? AND a.company_id=? AND a.contract_external_id=? "
        "AND v.kind='vehicle' AND d.kind='driver' AND v.active=TRUE AND d.active=TRUE AND v.external_id=? AND d.external_id=? "
        "AND a.valid_from<=? AND (a.valid_to IS NULL OR a.valid_to>=?) "
        "AND p.valid_from<=? AND (p.valid_to IS NULL OR p.valid_to>=?) "
        "AND c.valid_from<=? AND (c.valid_to IS NULL OR c.valid_to>=?) LIMIT 2",
        (
            book["firm_id"],
            book["company_id"],
            source["合同"],
            source["车辆"],
            source["驾驶员"],
            *(day,) * 6,
        ),
    ).fetchall()
    if len(rows) != 1 or any(rows[0][k] != aux[k] for k in ("project", "counterparty") if k in aux):
        raise AccountingError(
            f"{cell} 运输关系未核定或与档案不符，请到辅助核算档案核对车辆、驾驶员、合同和有效期",
            409,
        )
    return dict(rows[0])


def workbook_archives(conn, book, result, *, bind=False):
    """G records the source reference. Bind explicitly named dimensions only.
    Revalidate the same IDs and versions at signature, approval and posting."""
    from ..subledger.auxiliary import _entity_valid

    labels = {"项目": "project", "往来": "counterparty", "部门": "department", "人员": "employee"}
    names = {v: k for k, v in labels.items()}
    requirements = {}
    resolved = {}
    for r in result["rows"]:
        cell = f"{r['sheet']}!G{r['line']}"
        ref = tuple(result["accounts"][r["account"]][0])
        if ref not in requirements:
            spec = conn.execute(
                "SELECT auxiliary_requirements FROM ledger_account_versions WHERE account_id=? AND version=?",
                ref,
            ).fetchone()
            if not spec:
                raise AccountingError(f"{cell} 科目版本已失效", 409)
            requirements[ref] = set(json.loads(spec[0]))
        required = requirements[ref]
        supplied = {}
        transport = {}
        for field in filter(None, r.get("auxiliary_spec", "").split("|")):
            label, sep, value = field.partition("=")
            key = labels.get(label.strip())
            value = value.strip()
            label = label.strip()
            if (
                label in {"车辆", "驾驶员", "合同", "日期"}
                and sep
                and value
                and label not in transport
            ):
                transport[label] = value
                continue
            if not sep or not value or not key or key in supplied:
                raise AccountingError(f"{cell} 辅助档案格式错误，例如 车001|项目=XM01", 422)
            supplied[key] = value
        if set(supplied) != required:
            expected = "、".join(names.get(k, k) for k in sorted(required)) or "不填辅助"
            raise AccountingError(f"{cell} 请按科目要求填写{expected}。车号不代替辅助档案", 422)
        aux = {}
        versions = {}
        for key, value in supplied.items():
            if (key, value) not in resolved:
                if key in ("project", "counterparty"):
                    entity = conn.execute(
                        "SELECT id,version FROM company_master_entities WHERE firm_id=? AND company_id=? "
                        "AND kind=? AND code=? AND active=1",
                        (book["firm_id"], book["company_id"], key, value),
                    ).fetchone()
                    if not entity:
                        raise AccountingError(f"{cell} {names[key]}编码不存在或档案已停用", 422)
                    resolved[key, value] = (entity["id"], entity["version"])
                else:
                    if not _entity_valid(conn, book, key, value):
                        raise AccountingError(f"{cell} {names[key]}档案不属于本企业或已停用", 422)
                    resolved[key, value] = (value, None)
            aux[key], versions[key] = resolved[key, value]
        if transport:
            refkey = ("transport", tuple(sorted(transport.items())), tuple(sorted(aux.items())))
            if refkey not in resolved:
                resolved[refkey] = _transport_reference(conn, book, cell, transport, aux)
            versions["transport"] = resolved[refkey]
        if bind:
            r.update(aux=aux, archive_versions=versions)
        elif r.get("aux", {}) != aux or r.get("archive_versions", {}) != versions:
            raise AccountingError(f"{cell} 辅助档案版本已变化，请退回重新核对", 409)


def report_matches(result, report):
    if result.get("report_hash") != (report["content_hash"] if report else None):
        return False
    return result.get("scope") != "ledger_v1" or (
        report
        and report["id"] == result["report_id"]
        and report["version"] == result["report_version"]
    )


def current(conn, book, row):
    if not row:
        return None
    result = json.loads(row["result_json"])
    view = {k: row[k] for k in ("revision", "kind", "step", "digest", "created_at", "actor_id")}
    view.update(result)
    if row["step"] == "sign":
        view["status"] = "signed" if reviewer_active(conn, book, row["actor_id"]) else "stale"
    if row["kind"] == "workbook" and not result["errors"]:
        if result.get("accounts") != account_versions(conn, book["id"], result["rows"]):
            view["status"] = "stale"
        else:
            try:
                workbook_archives(conn, book, result)
            except AccountingError as exc:
                view.update(status="stale", errors=[str(exc.detail)])
    if row["kind"] == "adjustment":
        if not advisory(conn, book) or result["rows"] != variances(conn, book):
            view["status"] = "stale"
        elif view["status"] == "signed" and result["due"] < date.today().isoformat():
            view["status"] = "overdue"
    if row["kind"] == "external" and not result["errors"]:
        report = report_for(conn, book["id"])
        if not report_matches(result, report):
            view["status"] = "stale"
    return view


def required_month(conn, book):
    from ..fsc.caliber import FscCaliberService

    rule = FscCaliberService.active_for_period(
        conn, book["company_id"], "month_end", book["period"]
    )
    if not rule:
        return None
    return dict(
        version=rule["version"],
        fingerprint=rule["fingerprint"],
        required=FscCaliberService._view(rule)["evidence_required"],
    )


def month_check(conn, book):
    b = book["id"]
    record = current(conn, book, latest(conn, b, "workbook"))
    rows = paid_rows(conn, b)
    policy = required_month(conn, book)
    if not record and not rows and not policy:
        return None
    pending = []
    if policy:
        for item in policy["required"]:
            if item == "workbook":
                if not record:
                    pending.append("应交月末底稿未上传，请核算岗补交")
            elif item == "paid":
                if not rows:
                    pending.append("应交 OA 与出管已付清单未导入，请出纳补交")
            elif item not in ("paid:none", "paid:na", "workbook:none", "workbook:na"):
                pending.append("月末口径未识别，请主管核定：" + item)
        for key, present in (("paid", bool(rows)), ("workbook", bool(record))):
            options = set(policy["required"]) & {key, key + ":none", key + ":na"}
            if len(options) != 1 or (present and key not in options):
                pending.append("月末适用性缺失或与资料冲突，请主管核定：" + key)
    if record and record["status"] != "signed":
        pending.extend(record["errors"][:3] or ["底稿待独立签认或签认已失效"])
    if record and record["status"] == "signed":
        # A signature approves only the input. Every group requires a distinct
        # posted journal, from this very version of the workbook.
        posted = {
            r["run_key"]
            for r in conn.execute(
                "SELECT r.run_key FROM periodic_runs r "
                "JOIN periodic_drafts d ON d.id=r.draft_id AND d.run_id=r.id AND d.book_id=r.book_id "
                "JOIN vouchers v ON v.id=r.voucher_id AND v.book_id=r.book_id AND v.period=r.period "
                "AND v.id=d.posted_voucher_id AND v.periodic_review_id=d.id AND v.status='posted' "
                "WHERE r.book_id=? AND r.period=? AND r.status='posted' AND d.status='posted' "
                "AND r.input_fingerprint=? AND substr(r.run_key,1,9)='workbook:'",
                (b, book["period"], record["digest"]),
            )
        }
        for group in sorted({r["template"] + ":" + r["group"] for r in record["rows"]}):
            if "workbook:" + hashlib.sha256(group.encode()).hexdigest() not in posted:
                pending.append(f"底稿 {group} 已签认，尚未按本版完成制单、复核和记账")
    ids, _ = linked(conn, book)
    valid = {}
    for r in rows:
        v, uid = ids.get(r["id"], (0, None))
        if uid and uid not in valid:
            valid[uid] = reviewer_active(conn, book, uid)
        if (
            not valid.get(uid)
            or v + int(bool(r["document_id"])) != r["version"]
            or (channel(r) == "weaver_oa_paid" and not r["document_id"])
        ):
            pending.append(r["source_ref"] + " 待核对或建单")
    return dict(
        code="month_evidence",
        status="blocked" if pending else "pass",
        detail=dict(
            revision=record["revision"] if record else 0,
            digest=record["digest"] if record else "",
            policy=policy,
            paid_revision=(latest(conn, b, "paid") or {}).get("revision", 0),
            payments=hashlib.sha256(
                json.dumps([(r["id"], r["version"], r["status"]) for r in rows]).encode()
            ).hexdigest(),
            pending=pending[:10],
            total=len(pending),
        ),
    )


def workbook_items(conn, b):
    return [
        dict(r)
        for r in conn.execute(
            "SELECT d.id,d.status,d.version,d.description FROM periodic_runs r JOIN periodic_drafts d ON d.id=r.draft_id WHERE r.book_id=? AND substr(r.run_key,1,9)='workbook:' ORDER BY d.id",
            (b,),
        ).fetchall()
    ]


def signed_workbook(conn, book, digest):
    data = current(conn, book, latest(conn, book["id"], "workbook"))
    if not data or data["status"] != "signed" or data["digest"] != digest:
        raise AccountingError("需核对当前签认版本", 409)
    guard_asset_overlap(conn, book, data)
    return data


def guard_asset_overlap(conn, book, data, extra=None):
    accounts = {
        r["accum_account_id"]
        for r in conn.execute(
            "SELECT a.accum_account_id FROM periodic_assets a JOIN ledger_periods p ON a.book_id=p.book_id JOIN ledger_periods target ON target.ledger_id=p.ledger_id WHERE target.book_id=? AND a.start_period<=? AND a.status='active'",
            (book["id"], book["period"]),
        ).fetchall()
    }
    accounts.add(extra)
    for line in data["rows"]:
        if line["side"] == "贷" and any(
            a[0] in accounts for a in data["accounts"][line["account"]]
        ):
            raise AccountingError("与卡片自动折旧或摊销重叠，请剔除后再制单", 409)


class MonthEnd:
    def __init__(self, docs):
        self.docs = docs
        self.db = docs.db

    def state(self, actor, b):
        with self.db.transaction(actor=actor) as conn:
            book = self.docs.access.book(conn, actor, b)
            if not (book["permissions"]["edit"] or book["permissions"]["review"]):
                raise AccountingError("需要制单或复核权限", 403)
            states = {
                k: current(conn, book, latest(conn, b, k))
                for k in ("workbook", "external", "paid", "adjustment")
            }
            ids, used = linked(conn, book)
            entries = [r for r in paid_rows(conn, b) if r["id"] not in ids]
            return dict(
                **states,
                drafts=workbook_items(conn, b),
                book_id=b,
                company=book["company_name"],
                period=book["period"],
                resubmit_paid=stale_paid(conn, book),
                policy=required_month(conn, book),
                entries=entries,
                advisory=advisory(conn, book),
                variances=variances(conn, book),
                slips=[r for r in slips_for(conn, b) if r["id"] not in used],
                can_export=book["permissions"]["export"],
                can_edit=book["permissions"]["edit"],
                can_prepare_workbook=may_prepare_period(conn, actor, book),
                manager=self.docs.access.firm_role(conn, actor) in ("admin", "owner"),
                can_review=book["permissions"]["review"],
                history=[
                    dict(r)
                    for r in conn.execute(
                        "SELECT kind,revision,step,created_at,digest FROM month_end_evidence WHERE book_id=? ORDER BY created_at DESC LIMIT 100",
                        (b,),
                    ).fetchall()
                ],
            )

    def history(self, actor, b, kind, rev):
        with self.db.transaction(actor=actor) as conn:
            book = self.docs.access.book(conn, actor, b)
            if not (book["permissions"]["edit"] or book["permissions"]["review"]):
                raise AccountingError("无权查看", 403)
            return current(conn, book, latest(conn, b, kind, rev))

    def readback_trace(self, actor, b, report_id, account_id):
        from ..posting.service import PostingService

        with self.db.transaction(actor=actor) as conn:
            book = self.docs.access.book(conn, actor, b)
            if not (book["permissions"]["edit"] or book["permissions"]["review"]):
                raise AccountingError("无权查看", 403)
            report = report_for(conn, b)
            if not report or report["id"] != report_id:
                raise AccountingError("已发布版本已变，请重新核对", 409)
            content = json.loads(report["content_json"])
            if not any(
                r["account_id"] == account_id
                for section in ("balance_sheet", "profit_statement")
                for r in content[section]["items"]
            ):
                raise AccountingError("本期报表无此科目", 404)
            ledger = PostingService(self.db).account_ledger_in_transaction(
                conn, actor, b, account_id
            )
            linked = {}
            for row in conn.execute(
                "SELECT DISTINCT l.voucher_id,d.id,d.document_no FROM accounting_document_vouchers l JOIN accounting_documents d ON d.id=l.document_id AND d.book_id=l.book_id AND d.company_id=l.company_id AND d.firm_id=l.firm_id JOIN voucher_lines v ON v.voucher_id=l.voucher_id WHERE l.book_id=? AND l.company_id=? AND l.firm_id=? AND v.account_id=? ORDER BY d.document_no",
                (b, book["company_id"], book["firm_id"], account_id),
            ).fetchall():
                linked.setdefault(row["voucher_id"], []).append(
                    dict(id=row["id"], number=row["document_no"])
                )
            for entry in ledger["entries"]:
                entry["documents"] = linked.get(entry["voucher_id"], [])
            return ledger

    def readback_template(self, actor, b):
        with self.db.transaction(actor=actor) as conn:
            book = self.docs.access.book(conn, actor, b, "export")
            return readback.template(
                *readback.snapshot(self.db, conn, actor, book, report_for(conn, b))
            )

    def submit(self, actor, b, p):
        try:
            data = base64.b64decode(p.data, validate=True)
        except ValueError as e:
            raise AccountingError("文件编码错误", 422) from e
        with self.db.transaction(actor=actor) as conn:
            book = self.docs.access.book(conn, actor, b, "edit")
            report = report_for(conn, b) if p.kind == "external" else None
        try:
            if p.kind == "workbook":
                result = workbook(data, book["period"])
            elif (table := readback.parse_return(data))["headers"] == readback.HEAD:
                with self.db.transaction(actor=actor) as conn:
                    book = self.docs.access.book(conn, actor, b, "edit")
                    report = report_for(conn, b)
                    basis = readback.snapshot(self.db, conn, actor, book, report)
                result = readback.compare(table, *basis, report)
            else:
                result = read_external(
                    data,
                    book["company_name"],
                    book["period"],
                    json.loads(report["content_json"]) if report else None,
                )
                result["report_hash"] = report["content_hash"] if report else None
        except AccountingError as e:
            result = dict(errors=[str(e.detail)], rows=[], status="blocked")
        return self._append(actor, b, p.kind, p.revision, result, p.data)

    def sign(self, actor, b, kind, rev):
        return self._append(actor, b, kind, rev, None, "")

    def propose(self, actor, b, p):
        return self._append(
            actor,
            b,
            "adjustment",
            p.revision,
            dict(
                owner=actor.user_id, target=p.target, due=p.due.isoformat(), reason=p.reason.strip()
            ),
            "",
        )

    def reopen(self, actor, b, revision, previous):
        return self._append(actor, b, "paid", revision, dict(replaces=previous), "")

    def generate(self, actor, b, revision, digest):
        from ..periodic.service import PeriodicService

        company = self.docs._scope(actor, b, "edit")
        with self.db.transaction(
            actor=actor, write=True, company_id=company, write_scope="company"
        ) as conn:
            book = self.docs.access.book(conn, actor, b, "edit")
            require_period_preparer(conn, actor, book)
            self.docs._require_open_period(conn, b, book["period"])
            if conn.execute(
                "SELECT 1 FROM internal_period_locks WHERE book_id=? AND period=?",
                (b, book["period"]),
            ).fetchone():
                raise AccountingError("已锁期", 409)
            data = signed_workbook(conn, book, digest)
            if (
                data["revision"] != revision
                or latest(conn, b, "workbook", revision - 1)["actor_id"] != actor.user_id
            ):
                raise AccountingError("请由当前底稿上传人制单", 403)
            grouped = {}
            for r in data["rows"]:
                account, version = data["accounts"][r["account"]][0]
                group = r["template"] + ":" + r["group"]
                grouped.setdefault(group, []).append(
                    dict(
                        account_id=account,
                        account_version=version,
                        debit_cents=r["amount"] if r["side"] == "借" else 0,
                        credit_cents=r["amount"] if r["side"] == "贷" else 0,
                        aux=r.get("aux", {}),
                        source_ref=f"workbook:{revision}:{r['sheet']}:{r['line']}:{r['vehicle']}",
                    )
                )
            svc = PeriodicService(self.db)
            for group, lines in grouped.items():
                key = "workbook:" + hashlib.sha256(group.encode()).hexdigest()
                prior = svc._run(conn, b, key)
                if prior:
                    if prior["input_fingerprint"] != digest:
                        raise AccountingError("凭证块已被使用", 409)
                    continue
                svc._insert_draft(
                    conn,
                    actor,
                    book,
                    kind="accrual",
                    run_key=key,
                    asset_id=None,
                    description="月末底稿 " + group,
                    lines=lines,
                    fingerprint=digest,
                )
            return dict(items=workbook_items(conn, b))

    def link(self, actor, b, p):
        if len(set(p.slips)) != len(p.slips):
            raise AccountingError("回单重复", 409)
        return self._append(
            actor,
            b,
            "paid",
            p.revision,
            dict(entries=p.entries, slips=p.slips, split_basis=p.split_basis.strip()),
            "",
        )

    def withdraw(self, actor, b, revision, digest, reason):
        if len(reason.strip()) < 4:
            raise AccountingError("请填写具体退回原因", 422)
        return self._append(
            actor,
            b,
            "workbook",
            revision,
            dict(
                withdrawn=digest,
                rows=[],
                status="blocked",
                errors=["已退回，请重新上传。" + reason.strip()],
            ),
            "",
        )

    def _append(self, actor, b, kind, rev, result, encoded):
        signing = result is None
        cap = "review" if signing else "edit"
        company = self.docs._scope(actor, b, cap)
        with self.db.transaction(
            actor=actor, write=True, company_id=company, write_scope="company"
        ) as conn:
            book = self.docs.access.book(conn, actor, b, cap)
            if kind == "workbook" and not signing and not (result and "withdrawn" in result):
                require_period_preparer(conn, actor, book)
            if kind != "external":
                self.docs._require_open_period(conn, b, book["period"])
                if conn.execute(
                    "SELECT 1 FROM internal_period_locks WHERE book_id=? AND period=?",
                    (b, book["period"]),
                ).fetchone():
                    raise AccountingError("已锁期", 409)
            last = latest(conn, b, kind)
            if (last["revision"] if last else 0) != rev:
                raise AccountingError("版本已变化，请刷新核对", 409)
            if kind == "workbook" and result and "withdrawn" in result:
                self.docs.access.book(conn, actor, b, "review")
                if not last or last["step"] != "sign" or last["digest"] != result["withdrawn"]:
                    raise AccountingError("请刷新并核对底稿版本", 409)
                runs = conn.execute(
                    "SELECT id,created_by,status,input_fingerprint FROM periodic_runs "
                    "WHERE book_id=? AND substr(run_key,1,9)='workbook:'",
                    (b,),
                ).fetchall()
                if not runs or any(
                    x["status"] not in ("generated", "approved")
                    or x["input_fingerprint"] != last["digest"]
                    for x in runs
                ):
                    raise AccountingError("仅可退回当前底稿未记账的全部草稿", 409)
                if any(x["created_by"] == actor.user_id for x in runs):
                    raise AccountingError("请由其他有复核权的会计退回", 403)
                for run in runs:
                    changed = conn.execute(
                        "UPDATE periodic_runs SET status='void',run_key=? WHERE id=? AND book_id=? AND status IN ('generated','approved')",
                        ("withdrawn:" + run["id"], run["id"], b),
                    )
                    if changed.rowcount != 1:
                        raise AccountingError("底稿已变化，请刷新", 409)
                result["withdrawn_runs"] = [r["id"] for r in runs]
            elif kind == "workbook" and workbook_items(conn, b):
                raise AccountingError("底稿已经制单，不能覆盖原版本", 409)
            if signing:
                if (
                    not last
                    or current(conn, book, last)["status"] != "ready"
                    or last["step"] != "upload"
                ):
                    raise AccountingError("缺少依据、有异常或已经签认", 409)
                if last["actor_id"] == actor.user_id:
                    raise AccountingError("请由另一名会计复核", 403)
                result = json.loads(last["result_json"])
            if kind == "adjustment":
                if signing:
                    self.docs.access.require_manager(conn, actor)
                else:
                    affected = variances(conn, book)
                    if not affected or not advisory(conn, book):
                        raise AccountingError("仅允许已核定政策中的提示类差异安排后续调整", 409)
                    if (
                        result["due"] < date.today().isoformat()
                        or result["target"] <= book["period"]
                        or len(result["reason"]) < 4
                    ):
                        raise AccountingError("请核对到期日、拟调整期间及依据", 422)
                    result.update(period=book["period"], rows=affected, status="ready", errors=[])
            if kind == "paid" and "replaces" in result:
                previous = result["replaces"]
                if (
                    not signing
                    and last
                    and last["step"] == "upload"
                    and json.loads(last["result_json"]).get("replaces") == previous
                ):
                    raise AccountingError("已重新提交，请等待独立签认", 409)
                if previous not in stale_paid(conn, book):
                    raise AccountingError("原签认仍有效或已被替代", 409)
                original = latest(conn, b, kind, previous)
                group = json.loads(original["result_json"])
                entries = []
                for row in paid_rows(conn, b):
                    if row["id"] not in group["entries"]:
                        continue
                    if row["document_id"] and row["status"] == "document_created":
                        row.update(status="imported", version=row["version"] - 1)
                    if row["version"] != group["entries"][row["id"]]:
                        raise AccountingError("原清单版本变化，请主管核查", 409)
                    entries.append(row)
                slips = [r for r in slips_for(conn, b) if r["id"] in group["slips"]]
                if (
                    len(entries) != len(group["entries"])
                    or len(slips) != len(group["slips"])
                    or allocate(entries, slips, group.get("split_basis", "")) != group["amount"]
                ):
                    raise AccountingError("原清单或回单已变化", 409)
                if signing:
                    if actor.user_id == group.get(
                        "originator", latest(conn, b, kind, previous - 1)["actor_id"]
                    ):
                        raise AccountingError("原经办人不能复核", 403)
                else:
                    result = {
                        **group,
                        "replaces": previous,
                        "originator": group.get(
                            "originator", latest(conn, b, kind, previous - 1)["actor_id"]
                        ),
                    }
            elif kind == "paid":
                ids, used = linked(conn, book)
                entries = [
                    r
                    for r in paid_rows(conn, b)
                    if result["entries"].get(r["id"]) == r["version"] and r["id"] not in ids
                ]
                slips = [
                    r
                    for r in slips_for(conn, b)
                    if r["id"] in result["slips"] and r["id"] not in used
                ]
                if len(entries) != len(result["entries"]) or len(slips) != len(result["slips"]):
                    raise AccountingError("回单重复或已付来源变化", 409)
                result.update(
                    status="ready",
                    errors=[],
                    amount=allocate(entries, slips, result.get("split_basis", "")),
                    rows=[dict(account=r["source_ref"], amount=r["amount_cents"]) for r in entries]
                    + [dict(account=r["receipt_no"], amount=r["amount_cents"]) for r in slips],
                )
            if kind == "workbook" and not signing and result["rows"]:
                refs = account_versions(conn, b, result["rows"])
                result["accounts"] = refs
                for line in result["rows"]:
                    if len(refs[line["account"]]) != 1:
                        result["status"] = "blocked"
                        result["errors"].append(
                            f"{line['sheet']}!D{line['line']} 科目未启用、非末级或不唯一"
                        )
                        if len(result["errors"]) >= 50:
                            break
            if kind == "workbook" and not result["errors"]:
                try:
                    workbook_archives(conn, book, result, bind=not signing)
                    guard_asset_overlap(conn, book, result)
                except AccountingError as exc:
                    if signing:
                        raise
                    result.update(status="blocked", errors=[str(exc.detail)])
            if kind == "external" and not result["errors"]:
                report = report_for(conn, b)
                if not report_matches(result, report):
                    raise AccountingError("内部报表已变化，请重新上传核对", 409)
            body = json.dumps(result, ensure_ascii=False, sort_keys=True)
            digest = (
                last["digest"]
                if signing
                else hashlib.sha256((b + kind + encoded + body).encode()).hexdigest()
            )
            conn.execute(
                "INSERT INTO month_end_evidence(id,firm_id,company_id,book_id,period,kind,revision,step,actor_id,created_at,digest,source_b64,result_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    uuid4().hex,
                    book["firm_id"],
                    company,
                    b,
                    book["period"],
                    kind,
                    rev + 1,
                    "sign" if signing else "upload",
                    actor.user_id,
                    now(),
                    digest,
                    encoded,
                    body,
                ),
            )
            return current(conn, book, latest(conn, b, kind))


def mount_month_end(router, actor_dependency):
    path = "/api/books/{book_id}/month-evidence"

    def service(request: Request):
        return MonthEnd(request.app.state.payment_ledger.documents)

    @router.get(path)
    def state(book_id: str, actor=Depends(actor_dependency), svc=Depends(service)):
        return svc.state(actor, book_id)

    @router.get(path + "/readback-trace/{report_id}/{account_id}")
    def readback_trace(
        book_id: str,
        report_id: str,
        account_id: str,
        actor=Depends(actor_dependency),
        svc=Depends(service),
    ):
        return svc.readback_trace(actor, book_id, report_id, account_id)

    @router.get(path + "/readback-template")
    def readback_template(book_id: str, actor=Depends(actor_dependency), svc=Depends(service)):
        return svc.readback_template(actor, book_id)

    @router.post(path + "/workbook/withdraw")
    def withdraw(book_id: str, p: Withdraw, actor=Depends(actor_dependency), svc=Depends(service)):
        return svc.withdraw(actor, book_id, p.revision, p.digest, p.reason)

    @router.post(path + "/workbook/drafts")
    def generate(book_id: str, p: Generate, actor=Depends(actor_dependency), svc=Depends(service)):
        return svc.generate(actor, book_id, p.revision, p.digest)

    @router.get(path + "/{kind}/{revision}")
    def history(
        book_id: str,
        kind: Kind,
        revision: int,
        actor=Depends(actor_dependency),
        svc=Depends(service),
    ):
        return svc.history(actor, book_id, kind, revision)

    @router.post(path)
    def upload(book_id: str, p: Upload, actor=Depends(actor_dependency), svc=Depends(service)):
        return svc.submit(actor, book_id, p)

    @router.post(path + "/adjustment")
    def propose(book_id: str, p: Adjustment, actor=Depends(actor_dependency), svc=Depends(service)):
        return svc.propose(actor, book_id, p)

    @router.post(path + "/paid/{revision}/reopen/{previous}")
    def reopen(
        book_id: str,
        revision: int,
        previous: int,
        actor=Depends(actor_dependency),
        svc=Depends(service),
    ):
        return svc.reopen(actor, book_id, revision, previous)

    @router.post(path + "/paid")
    def link(book_id: str, p: Link, actor=Depends(actor_dependency), svc=Depends(service)):
        return svc.link(actor, book_id, p)

    @router.post(path + "/{kind}/{revision}/sign")
    def sign(
        book_id: str,
        kind: Kind,
        revision: int,
        actor=Depends(actor_dependency),
        svc=Depends(service),
    ):
        return svc.sign(actor, book_id, kind, revision)
