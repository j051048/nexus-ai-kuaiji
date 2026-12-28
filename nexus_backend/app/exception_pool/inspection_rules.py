"""Deterministic, book-bound observations. No model, approval or external request."""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import timedelta
from hashlib import sha256
import json

from ..accounting.queries import inactive_source_sql
from ..writeoff.recheck import _key, proxy_hint
from ..writeoff.service import WriteoffService


def source_key(code, book_id, key):
    # Hash stable source identity, not a translated label, amount or a person.
    digest = sha256(f"{book_id}:{key}".encode()).hexdigest()
    return f"inspection:{code}:{digest}"


@dataclass
class Check:
    code: str
    label: str
    owner_role: str
    next_action: str
    checked: int = 0
    unexamined: str | None = None
    findings: dict = field(default_factory=dict)
    verified: set[str] = field(default_factory=set)

    def finding(self, book_id, key, evidence, linked=None):
        self.findings.setdefault(source_key(self.code, book_id, key), (evidence, linked))


def _bank(conn, db, book):
    result = Check("bank", "未匹配收款", "出纳", "打开银行核销，核对回单与流水，核实代付依据")
    bid = book["id"]
    # Rows with a connector alert already have an exact, auditable pool relation.
    for row in conn.execute(
        "SELECT m.id,m.status,m.exception_item_id,r.record_json FROM connector_bank_matches m "
        "JOIN connector_records r ON r.id=m.receipt_record_id AND r.firm_id=m.firm_id AND r.company_id=m.company_id "
        "WHERE m.book_id=? AND m.firm_id=? AND m.company_id=?",
        (bid, book["firm_id"], book["company_id"]),
    ):
        record = json.loads(row["record_json"])
        if record["direction"] != "credit":
            continue
        result.checked += 1
        if row["status"] == "manual":
            result.finding(bid, row["id"], "银行回单与流水未能唯一匹配", row["exception_item_id"])
    # The statement may arrive *before* its receipt. Once a match entry exists
    # (including a manual one), its receipt-side alert is authoritative.
    for row in conn.execute(
        "SELECT l.id, r.first_import_id, v.row_number, s.item_id FROM bank_statement_lines l "
        "JOIN connector_record_links k ON k.book_id=l.book_id AND k.entity_id=l.id AND k.engine='bank_statement' "
        "AND k.entity_type='bank_statement_line' AND k.channel='bank_statement' "
        "JOIN connector_records r ON r.id=k.record_id AND r.firm_id=k.firm_id AND r.company_id=k.company_id "
        "JOIN connector_import_rows v ON v.id=r.first_row_id AND v.import_id=r.first_import_id "
        "LEFT JOIN exception_pool_sources s ON s.firm_id=r.firm_id AND s.company_id=r.company_id "
        "AND s.source_type='manual' AND s.source_id=r.id "
        "WHERE l.book_id=? AND l.status='unmatched' AND l.amount_cents>0 AND l.matched_voucher_line_id IS NULL "
        "AND NOT EXISTS (SELECT 1 FROM connector_bank_matches m WHERE m.book_id=l.book_id "
        "AND (m.statement_line_id=l.id OR m.receipt_external_key=l.external_ref))",
        (bid,),
    ):
        result.checked += 1
        result.finding(
            bid,
            "statement:" + row["id"],
            f"收款流水 · 第 {row['row_number']} 行 · 批次 {row['first_import_id']} · 待补回单",
            row["item_id"],
        )
    _specific_bank(conn, WriteoffService(db), bid, result)
    if not result.checked:
        result.unexamined = "未发现需要核查的收款回单或流水，未检查未导入的银行资料"
    return result


def _specific_bank(conn, service, bid, result):
    issues = {}
    line_issues = {}
    for row in conn.execute(
        "SELECT detail_json,pool_item_id FROM writeoff_exceptions WHERE book_id=? "
        "AND kind IN ('proxy_review','ambiguous_receipt','ambiguous_statement','incomplete_statement') "
        "ORDER BY created_at,id",
        (bid,),
    ):
        detail = json.loads(row["detail_json"])
        for rid in [detail.get("receipt_id"), *detail.get("receipt_ids", [])]:
            if rid:
                issues[rid] = row["pool_item_id"]
        for lid in [
            detail.get("line_id"),
            *(c.get("line_id") for c in detail.get("candidates", [])),
        ]:
            if lid:
                line_issues[lid] = row["pool_item_id"]
    # Check uniqueness in both directions. No suggestion can clear a control,
    # change a receipt or confirm funds. Reuse the deterministic intake rules.
    receipts = conn.execute(
        "SELECT * FROM writeoff_receipts WHERE book_id=? AND direction='in'",
        (bid,),
    ).fetchall()
    lines = conn.execute(
        "SELECT m.* FROM writeoff_statement_meta m JOIN bank_statement_lines l ON l.id=m.line_id "
        "AND l.book_id=m.book_id AND l.line_date=m.trade_date AND l.amount_cents=m.signed_cents "
        "WHERE m.book_id=? AND m.direction='in' AND l.status='unmatched' AND l.matched_voucher_line_id IS NULL "
        "AND NOT EXISTS (SELECT 1 FROM writeoff_receipts t WHERE t.book_id=m.book_id "
        "AND t.matched_line_id=m.line_id AND t.state='matched')",
        (bid,),
    ).fetchall()
    result.checked += len(receipts) + len(lines)
    pending = [r for r in receipts if r["state"] in {"unmatched", "ambiguous"}]
    by_key = defaultdict(list)
    for r in pending:
        by_key[_key(r)].append(r)
    for_line = defaultdict(list)
    for_receipt = defaultdict(list)
    for line in lines:
        for r in by_key[_key(line)]:
            if service._pair_problem(r, {"amount_cents": line["signed_cents"]}, line):
                continue
            if not (line["counterparty_name"] and line["counterparty_account"]):
                continue
            for_line[line["line_id"]].append(r["id"])
            for_receipt[r["id"]].append(line)
    unique_lines = set()
    for row in pending:
        rid = row["id"]
        opts = for_receipt[rid]
        if (
            row["state"] != "ambiguous"
            and len(opts) == 1
            and len(for_line[opts[0]["line_id"]]) == 1
            and not proxy_hint(row)
            and not proxy_hint(opts[0])
        ):
            unique_lines.add(opts[0]["line_id"])
            continue
        result.finding(
            bid,
            rid,
            f"银行回单 · 第 {row['source_row']} 条数据未唯一匹配 · 批次 {row['source_file_id']}",
            issues.get(rid),
        )
    for row in lines:
        lid = row["line_id"]
        if lid in unique_lines or for_line[lid] and lid not in line_issues:
            continue
        result.finding(
            bid,
            "statement:" + lid,
            f"收款流水 · 第 {row['source_row']} 条数据待核对回单 · 批次 {row['source_file_id']}",
            line_issues.get(lid),
        )


def _invoice(conn, book):
    result = Check("invoice", "重复发票", "税务会计", "按导入批次和行号核对原票，重复行不得制单")
    # The import service already computes duplicates across and within batches.
    # A legacy notice has no batch suffix. Honor its original batch only,
    # without transferring a human decision to a later import.
    legacy = {}
    for finding in conn.execute(
        "SELECT dedup_key,source_ref FROM exception_pool_items WHERE book_id=? AND dedup_key LIKE ?",
        (book["id"], "inspection:invoice:%"),
    ):
        key = finding["dedup_key"]
        if key.count(":") == 2 and "批次 " in finding["source_ref"]:
            legacy[key] = finding["source_ref"].split("批次 ", 1)[1].split("，", 1)[0]
    # Only load JSON for batches containing duplicates, not the invoice corpus.
    for row in conn.execute(
        "SELECT id,row_count,notes_json FROM invoice_import_batches WHERE book_id=? ORDER BY created_at,id",
        (book["id"],),
    ):
        notes = json.loads(row["notes_json"])
        if "duplicates" not in notes:
            result.unexamined = "旧版发票批次缺少重复标记，需人工核对"
            continue
        result.checked += row["row_count"]
        if not notes["duplicates"]:
            continue
        batch = conn.execute(
            "SELECT rows_json FROM invoice_import_batches WHERE id=? AND book_id=?",
            (row["id"], book["id"]),
        ).fetchone()
        for line in json.loads(batch["rows_json"]):
            if line.get("duplicate"):
                digest = sha256(f"{book['id']}:{line['key']}".encode()).hexdigest()
                key = f"inspection:invoice:{digest}"
                if legacy.get(key) != row["id"]:
                    key += ":" + row["id"]
                result.findings.setdefault(
                    key,
                    (
                        f"发票清单 · 第 {line['line']} 行 · 批次 {row['id']}，发票代码与号码重复",
                        None,
                    ),
                )
    if not result.checked and not result.unexamined:
        result.unexamined = "未导入发票清单"
    return result


def _materials(conn, book):
    result = Check(
        "materials", "必需资料未验收", "核算会计", "在月度资料清单核对缺件、退回及待验收项目"
    )
    if not book["permissions"]["edit"]:
        result.unexamined = "当前岗位无权核对月度资料"
        return result
    for row in conn.execute(
        "SELECT r.id, (SELECT a.state FROM material_request_actions a "
        "WHERE a.request_id=r.id AND a.book_id=r.book_id ORDER BY a.version DESC LIMIT 1) AS state "
        "FROM material_requests r WHERE r.book_id=? AND r.period=? AND r.required=1 ORDER BY r.id",
        (book["id"], book["period"]),
    ):
        result.checked += 1
        if row["state"] != "accepted":
            # Never persist a customer-provided title in the general-purpose pool,
            # audit log or merged item. The authorized detail resolves the request.
            result.findings["inspection:materials:" + row["id"]] = (
                "本期月度资料清单 · 必需资料尚未验收",
                None,
            )
    if not result.checked:
        result.unexamined = "本期未登记必需资料"
    return result


def _close(conn, db, book, day):
    result = Check("close", "月末关账条件", "财务主管", "请在关账前完成待复核事项并重新预检")
    if book["period_status"] != "open":
        result.unexamined = "期间已关闭，不重做关账检查"
        return result
    if (day + timedelta(days=1)).strftime("%Y-%m") <= book["period"]:
        result.unexamined = "月末最后一天起检查关账条件"
        return result
    # Same live predicates as ClosingRadarService, without running a preflight
    # or creating a close snapshot under an administrator identity.
    result.unexamined = "仅查凭证复核、税费核定、银行覆盖。其他关账条件以完整月结预检为准"
    queries = [
        (
            "drafts",
            "仍有凭证待复核",
            "SELECT d.id FROM drafts d JOIN sources s ON s.id=d.source_id AND s.book_id=d.book_id "
            f"WHERE d.book_id=? AND d.status='draft' AND NOT ({inactive_source_sql(db.dialect)})",
            (book["id"],),
        ),
        (
            "basis",
            "税费核定待复核",
            "SELECT id FROM tax_basis_reviews WHERE book_id=? AND period=? AND status='draft'",
            (book["id"], book["period"]),
        ),
        (
            "coverage",
            "银行流水覆盖未确认",
            "SELECT a.id FROM bank_accounts a WHERE a.book_id=? AND a.active=TRUE AND NOT EXISTS ("
            "SELECT 1 FROM bank_statement_coverages c WHERE c.account_id=a.id AND c.period=?)",
            (book["id"], book["period"]),
        ),
    ]
    for key, label, query, params in queries:
        result.checked += 1
        count = conn.execute(
            f"SELECT COUNT(*) AS n FROM ({query}) rows_to_review", params
        ).fetchone()["n"]
        if count:
            result.finding(book["id"], key, f"{book['period']} · {label} · 首次发现 {count} 项")
    return result


def _tplus(conn, book):
    result = Check("tplus", "T+ 回执差异", "档案员", "在 T+ 交接核对回执和原批次，不自动重发")
    # Do not count corrected receipts or superseded batch versions again.
    rows = conn.execute(
        "SELECT b.id,b.status,i.id AS item_id,i.exception_item_id FROM tplus_export_batches b "
        "LEFT JOIN tplus_export_receipt_items i ON i.batch_id=b.id AND i.batch_version=b.current_version "
        "AND i.firm_id=b.firm_id AND i.company_id=b.company_id AND i.result<>'matched' "
        "AND i.receipt_id=(SELECT r.id FROM tplus_export_receipts r WHERE r.batch_id=b.id "
        "AND r.batch_version=b.current_version ORDER BY r.received_at DESC,r.id DESC LIMIT 1) "
        "WHERE b.book_id=? AND b.period=? ORDER BY b.id,i.id",
        (book["id"], book["period"]),
    )
    batches = set()
    for row in rows:
        if row["status"] == "exported":
            result.unexamined = "部分批次尚无 T+ 回执，不能确认交接结果"
            continue
        batches.add(row["id"])
        if row["status"] == "receipt_diff":
            if row["item_id"] and row["exception_item_id"]:
                result.finding(
                    book["id"], row["item_id"], "T+ 交接回执不符", row["exception_item_id"]
                )
            else:
                result.unexamined = "回执差异缺少可追溯明细，请人工核对"
    result.checked = len(batches)
    if not result.checked and not result.unexamined:
        result.unexamined = "本期尚无 T+ 交接记录"
    return result


def matching_invoice_rows(conn, book_id, source_id, source_ref):
    # Keep identifiers out of list projections. Resolve only on authorized
    # detail access. Display values come from the invoice batch API.
    matches = []
    key = ":".join(source_id.split(":")[:3])
    target = (
        source_id.split(":")[3]
        if source_id.count(":") == 3
        else source_ref.partition("批次 ")[2].partition("，")[0]
    )
    for batch in conn.execute(
        "SELECT id,rows_json FROM invoice_import_batches WHERE book_id=? ORDER BY created_at,id",
        (book_id,),
    ):
        for row in json.loads(batch["rows_json"]):
            if not row.get("key"):
                continue
            digest = sha256(f"{book_id}:{row['key']}".encode()).hexdigest()
            if f"inspection:invoice:{digest}" == key and (
                not row.get("duplicate") or batch["id"] == target
            ):
                matches.append(
                    {
                        "batch_id": batch["id"],
                        "line": row["line"],
                        "duplicate": bool(row.get("duplicate")),
                    }
                )
    return sorted(matches, key=lambda r: r["duplicate"])


def _followups(conn, book):
    # Never page through the latest successful runs to discover failures.
    # Each job already binds source, source version and rule version.
    roles = {
        "invoice": ("税务会计", "发票清单"),
        "bank_import": ("出纳", "流水"),
        "bank_intake": ("核算会计", "回单登记"),
        "auto_draft": ("核算会计", "自动草稿"),
    }
    groups = {}
    for row in conn.execute(
        "SELECT id,kind,source_id,source_version,rule_version FROM automation_followups "
        "WHERE firm_id=? AND company_id=? AND book_id=? AND period=? AND state='attention' ORDER BY created_at,id",
        (book["firm_id"], book["company_id"], book["id"], book["period"]),
    ):
        kind = row["kind"]
        owner, name = roles[kind]
        item = groups.setdefault(
            kind,
            Check(
                "followup_" + kind,
                name + "后台核对中断",
                owner,
                "核对原批次、经办权限和版本，确认处理结果后登记说明；系统不会自动重试",
            ),
        )
        item.checked += 1
        item.finding(
            book["id"],
            row["id"],
            f"{name} · {row['source_id']} · 来源版本 {row['source_version']} · 规则 {row['rule_version']}",
        )
    return list(groups.values())


def collect(conn, db, book, day):
    from .sheet_checks import sheet_checks

    return [
        _bank(conn, db, book),
        _invoice(conn, book),
        _materials(conn, book),
        _close(conn, db, book, day),
        _tplus(conn, book),
        *_followups(conn, book),
        *sheet_checks(conn, book, day),
    ]
