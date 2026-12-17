"""H1 payroll and social-insurance service (synthetic employee data only).

Flow: versioned policy (draft -> independent confirmation) and wage-item rules
-> synthetic employee master -> deterministic run in integer cents ->
independent review -> manual payment registration -> manual-voucher review
request (never auto-approved or auto-posted).

Boundaries enforced here, not only documented:
* nothing statutory is hard coded; every rate, bracket, basic deduction, base
  floor/ceiling comes from a per-book policy version whose parameters were
  registered by one person and confirmed by another with review permission;
* all math is delegated to ``app.payroll.engine`` with integer cents and basis
  points; no float and no model participates;
* employees are synthetic-only (database CHECK + service validation of masked
  identifiers); runs, lines, payments, voucher links and events are append-only
  and also guarded by database triggers;
* no bank connection, no payroll disbursement, no individual-income-tax filing
  and no direct e-tax connection exist here; payment registration is a manual
  fact; the voucher enters only the existing manual-voucher independent review
  path via ``ManualReviewService.prepare_in_transaction``.
"""

from __future__ import annotations

import calendar
import json
from uuid import uuid4

from ..accounting.access import AccessControl
from ..accounting.domain import AccountingError
from ..accounting.invariants import (
    cents_to_money,
    validate_date,
    validate_period,
)
from ..accounting.purpose import (
    PAYROLL_COMMAND_PREFIX,
    PURPOSE_REHEARSAL,
    book_has_payroll_lineage,
    book_purpose,
    purpose_label,
    rehearsal_allowed,
    require_rehearsal,
)
from ..accounting.service import fingerprint, now
from ..posting.manual_review import ManualReviewService
from ..posting.models import ManualVoucher
from ..posting.service import PostingService
from .catalog import (
    BOUNDARY,
    POLICY_STATUS_LABELS,
    RUN_STATUS_LABELS,
    VOUCHER_BOUNDARY,
    catalog,
)
from .engine import compute_payslip, validate_policy_params
from .models import (
    EmployeeCreate,
    ItemCreate,
    PaymentRegister,
    PolicyConfirm,
    PolicyCreate,
    RunGenerate,
    RunReview,
    VoucherLinkCreate,
)

LIMIT_CENTS = 1_000_000_000_000


def _encode(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _period(value, label: str = "期间") -> str:
    try:
        return validate_period(value)
    except ValueError as exc:
        raise AccountingError(f"{label}必须为2000至2099年内的有效YYYY-MM月份", 422) from exc


def _date(value, label: str = "日期") -> str:
    try:
        return validate_date(str(value).strip())
    except ValueError as exc:
        raise AccountingError(f"{label}必须为有效的 YYYY-MM-DD", 422) from exc


def _previous_month(value: str) -> str:
    year, month = int(value[:4]), int(value[5:7])
    if month == 1:
        return f"{year - 1:04d}-12"
    return f"{year:04d}-{month - 1:02d}"


def _month_end(period_value: str) -> str:
    year, month = int(period_value[:4]), int(period_value[5:7])
    return f"{period_value}-{calendar.monthrange(year, month)[1]:02d}"


def _required_text(data, key, label, low, high):
    value = data.get(key)
    if not isinstance(value, str):
        raise AccountingError(f"{label}必须为文本", 422)
    value = value.strip()
    if not low <= len(value) <= high:
        raise AccountingError(f"{label}长度需为 {low}-{high} 字", 422)
    return value


def _optional_text(data, key, label, max_length):
    value = data.get(key, "")
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise AccountingError(f"{label}必须为文本", 422)
    value = value.strip()
    if len(value) > max_length:
        raise AccountingError(f"{label}不能超过 {max_length} 字", 422)
    return value


def _policy_sha256(iit: dict, social: dict) -> str:
    return fingerprint({"iit": iit, "social_insurance": social})


def _run_fingerprint(row: dict, snapshot: dict) -> str:
    return fingerprint(
        {
            "book_id": row["book_id"],
            "period": row["period"],
            "version_no": int(row["version_no"]),
            "policy_version_id": row["policy_version_id"],
            "policy_version_no": int(row["policy_version_no"]),
            "policy_sha256": row["policy_sha256"],
            "employee_count": int(row["employee_count"]),
            "gross_cents": int(row["gross_cents"]),
            "deduction_cents": int(row["deduction_cents"]),
            "employee_si_cents": int(row["employee_si_cents"]),
            "taxable_cents": int(row["taxable_cents"]),
            "iit_cents": int(row["iit_cents"]),
            "net_pay_cents": int(row["net_pay_cents"]),
            "employer_si_cents": int(row["employer_si_cents"]),
            "employer_cost_cents": int(row["employer_cost_cents"]),
            "lines_sha256": row["lines_sha256"],
            "snapshot": snapshot,
            "reason": row["reason"],
        }
    )


def _verify_run_row(row) -> dict:
    try:
        snapshot = json.loads(row["snapshot_json"])
    except ValueError as exc:
        raise AccountingError("工资批次内容损坏，不能复核", 409) from exc
    results = snapshot.get("results") if isinstance(snapshot, dict) else None
    if not isinstance(results, list):
        raise AccountingError("工资批次内容损坏，不能复核", 409)
    if fingerprint(results) != row["lines_sha256"]:
        raise AccountingError("工资批次明细指纹不一致，不能复核", 409)
    if _run_fingerprint(dict(row), snapshot) != row["fingerprint"]:
        raise AccountingError("工资批次内容指纹不一致，不能复核", 409)
    if sum(int(item.get("net_pay_cents", 0)) for item in results) != int(row["net_pay_cents"]):
        raise AccountingError("工资批次实发合计与明细不一致，不能复核", 409)
    return snapshot


class PayrollService:
    def __init__(self, db):
        self.db = db
        self.access = AccessControl()
        self.reviews = ManualReviewService(db)
        self.posting = PostingService(db)

    # ---- common ---------------------------------------------------------
    def _scope_view(self, book) -> dict:
        purpose = book_purpose(book)
        return {
            "book_id": book["id"],
            "firm_id": book["firm_id"],
            "company_id": book["company_id"],
            "period": book["period"],
            "period_status": book["period_status"],
            "permissions": book["permissions"],
            "purpose": purpose,
            "purpose_label": purpose_label(book),
            "is_rehearsal": purpose == PURPOSE_REHEARSAL,
            "rehearsal_allowed": rehearsal_allowed(),
        }

    def _audit(self, conn, actor, book, action, object_id, details):
        conn.execute(
            "INSERT INTO audit_events(firm_id,book_id,user_id,action,object_id,details,created_at)"
            " VALUES(?,?,?,?,?,?,?)",
            (
                actor.firm_id,
                book["id"],
                actor.user_id,
                action,
                object_id,
                _encode(details),
                now(),
            ),
        )

    def _event(self, conn, actor, book, object_kind, object_id, action, details):
        conn.execute(
            "INSERT INTO payroll_events(id,firm_id,company_id,book_id,object_kind,object_id,"
            "action,actor_id,details_json,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                uuid4().hex,
                book["firm_id"],
                book["company_id"],
                book["id"],
                object_kind,
                object_id,
                action,
                actor.user_id,
                _encode(details),
                now(),
            ),
        )

    def _load_policy(self, conn, policy_id):
        row = conn.execute(
            "SELECT * FROM payroll_policy_versions WHERE id=?", (policy_id,)
        ).fetchone()
        if not row:
            raise AccountingError("工资政策版本不存在或无权访问", 404)
        return row

    def _load_item(self, conn, item_id):
        row = conn.execute("SELECT * FROM payroll_items WHERE id=?", (item_id,)).fetchone()
        if not row:
            raise AccountingError("工资项目规则不存在或无权访问", 404)
        return row

    def _load_employee(self, conn, employee_id):
        row = conn.execute("SELECT * FROM payroll_employees WHERE id=?", (employee_id,)).fetchone()
        if not row:
            raise AccountingError("员工不存在或无权访问", 404)
        return row

    def _load_run(self, conn, run_id):
        row = conn.execute("SELECT * FROM payroll_runs WHERE id=?", (run_id,)).fetchone()
        if not row:
            raise AccountingError("工资批次不存在或无权访问", 404)
        return row

    def _policy_at(self, conn, book, period_value):
        rows = conn.execute(
            "SELECT * FROM payroll_policy_versions WHERE book_id=? ORDER BY version_no",
            (book["id"],),
        ).fetchall()
        for row in rows:
            if (
                row["status"] in ("active", "superseded")
                and row["effective_from"] <= period_value
                and (row["effective_to"] is None or row["effective_to"] >= period_value)
            ):
                return row
        return None

    def _rules_at(self, conn, book_id, period_value):
        rows = conn.execute(
            "SELECT * FROM payroll_items WHERE book_id=? ORDER BY code, version_no",
            (book_id,),
        ).fetchall()
        selected = {}
        for row in rows:
            if row["effective_from"] <= period_value and (
                row["effective_to"] is None or row["effective_to"] >= period_value
            ):
                selected[row["code"]] = row
        return [dict(row) for row in selected.values()]

    # ---- presentation ---------------------------------------------------
    def _present_policy(self, row, period_value: str | None = None) -> dict:
        iit = json.loads(row["iit_json"])
        social = json.loads(row["social_insurance_json"])
        return {
            "id": row["id"],
            "book_id": row["book_id"],
            "version_no": int(row["version_no"]),
            "title": row["title"],
            "effective_from": row["effective_from"],
            "effective_to": row["effective_to"],
            "status": row["status"],
            "status_label": POLICY_STATUS_LABELS[row["status"]],
            "effective_as_of": bool(
                period_value
                and row["status"] in ("active", "superseded")
                and row["effective_from"] <= period_value
                and (row["effective_to"] is None or row["effective_to"] >= period_value)
            ),
            "iit": iit,
            "social_insurance": social,
            "authority": row["authority"],
            "source_ref": row["source_ref"],
            "basis": row["basis"],
            "note": row["note"],
            "policy_sha256": row["policy_sha256"],
            "reason": row["reason"],
            "confirmed_by": row["confirmed_by"],
            "confirmed_at": row["confirmed_at"],
            "created_by": row["created_by"],
            "created_at": row["created_at"],
        }

    def _present_item(self, row, period_value: str | None = None) -> dict:
        return {
            "id": row["id"],
            "book_id": row["book_id"],
            "code": row["code"],
            "name": row["name"],
            "category": row["category"],
            "calc_kind": row["calc_kind"],
            "description": row["description"],
            "version_no": int(row["version_no"]),
            "effective_from": row["effective_from"],
            "effective_to": row["effective_to"],
            "status": row["status"],
            "status_label": POLICY_STATUS_LABELS[row["status"]],
            "effective_as_of": bool(
                period_value
                and row["effective_from"] <= period_value
                and (row["effective_to"] is None or row["effective_to"] >= period_value)
            ),
            "fixed_cents": row["fixed_cents"],
            "unit_price_cents": row["unit_price_cents"],
            "rate_bp": row["rate_bp"],
            "reason": row["reason"],
            "created_by": row["created_by"],
            "created_at": row["created_at"],
            "ended_by": row["ended_by"],
            "ended_at": row["ended_at"],
        }

    def _present_employee(self, row) -> dict:
        return {
            "id": row["id"],
            "book_id": row["book_id"],
            "code": row["code"],
            "name": row["name"],
            "department": row["department"],
            "position": row["position"],
            "hired_on": row["hired_on"],
            "id_number_masked": row["id_number_masked"],
            "bank_account_masked": row["bank_account_masked"],
            "note": row["note"],
            "data_basis": row["data_basis"],
            "created_by": row["created_by"],
            "created_at": row["created_at"],
        }

    def _present_line(self, row) -> dict:
        return {
            "id": row["id"],
            "line_no": int(row["line_no"]),
            "employee_id": row["employee_id"],
            "employee_code": row["employee_code"],
            "employee_name": row["employee_name"],
            "department": row["department"],
            "base_salary_cents": int(row["base_salary_cents"]),
            "earnings": json.loads(row["earnings_json"]),
            "deductions": json.loads(row["deductions_json"]),
            "gross_cents": int(row["gross_cents"]),
            "deduction_cents": int(row["deduction_cents"]),
            "si_base_cents": int(row["si_base_cents"]),
            "si_lines": json.loads(row["si_lines_json"]),
            "employee_si_cents": int(row["employee_si_cents"]),
            "employer_si_cents": int(row["employer_si_cents"]),
            "taxable_cents": int(row["taxable_cents"]),
            "bracket_seq": row["bracket_seq"],
            "iit_rate_bp": row["iit_rate_bp"],
            "iit_quick_deduction_cents": row["iit_quick_deduction_cents"],
            "iit_cents": int(row["iit_cents"]),
            "net_pay_cents": int(row["net_pay_cents"]),
            "employer_cost_cents": int(row["employer_cost_cents"]),
            "fingerprint": row["fingerprint"],
        }

    def _present_run(self, row, *, lines=None, snapshot=None) -> dict:
        view = {
            "id": row["id"],
            "book_id": row["book_id"],
            "period": row["period"],
            "version_no": int(row["version_no"]),
            "status": row["status"],
            "status_label": RUN_STATUS_LABELS[row["status"]],
            "policy_version_id": row["policy_version_id"],
            "policy_version_no": int(row["policy_version_no"]),
            "policy_sha256": row["policy_sha256"],
            "employee_count": int(row["employee_count"]),
            "gross_cents": int(row["gross_cents"]),
            "deduction_cents": int(row["deduction_cents"]),
            "employee_si_cents": int(row["employee_si_cents"]),
            "taxable_cents": int(row["taxable_cents"]),
            "iit_cents": int(row["iit_cents"]),
            "net_pay_cents": int(row["net_pay_cents"]),
            "employer_si_cents": int(row["employer_si_cents"]),
            "employer_cost_cents": int(row["employer_cost_cents"]),
            "lines_sha256": row["lines_sha256"],
            "fingerprint": row["fingerprint"],
            "reason": row["reason"],
            "created_by": row["created_by"],
            "created_at": row["created_at"],
            "reviewed_by": row["reviewed_by"],
            "reviewed_at": row["reviewed_at"],
            "review_note": row["review_note"],
        }
        if lines is not None:
            view["lines"] = [self._present_line(line) for line in lines]
        if snapshot is not None:
            view["snapshot"] = snapshot
        return view

    def _present_payment(self, row) -> dict:
        return {
            "id": row["id"],
            "book_id": row["book_id"],
            "run_id": row["run_id"],
            "run_version_no": int(row["run_version_no"]),
            "run_fingerprint": row["run_fingerprint"],
            "period": row["period"],
            "amount_cents": int(row["amount_cents"]),
            "paid_on": row["paid_on"],
            "external_ref": row["external_ref"],
            "note": row["note"],
            "confirmed": bool(row["confirmed"]),
            "created_by": row["created_by"],
            "created_at": row["created_at"],
        }

    def _present_link(self, row) -> dict:
        return {
            "id": row["id"],
            "book_id": row["book_id"],
            "period": row["period"],
            "run_id": row["run_id"],
            "run_version_no": int(row["run_version_no"]),
            "run_fingerprint": row["run_fingerprint"],
            "voucher_kind": row["voucher_kind"],
            "command_key": row["command_key"],
            "request_id": row["request_id"],
            "total_cents": int(row["total_cents"]),
            "created_by": row["created_by"],
            "created_at": row["created_at"],
        }

    def _run_view(self, conn, actor, book, row, *, include_lines: bool = True) -> dict:
        if not include_lines:
            return {**self._present_run(row), "scope": self._scope_view(book)}
        lines = conn.execute(
            "SELECT * FROM payroll_run_lines WHERE run_id=? ORDER BY line_no", (row["id"],)
        ).fetchall()
        snapshot = json.loads(row["snapshot_json"])
        return {
            **self._present_run(row, lines=lines, snapshot=snapshot),
            "scope": self._scope_view(book),
        }

    # ---- catalog / overview ---------------------------------------------
    def catalog(self, actor, book_id):
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            return {**catalog(), "scope": self._scope_view(book)}

    def overview(self, actor, book_id, period_value=None):
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            period = _period(period_value, "期间") if period_value else book["period"]
            policies = conn.execute(
                "SELECT * FROM payroll_policy_versions WHERE book_id=? ORDER BY version_no",
                (book["id"],),
            ).fetchall()
            active = next((row for row in policies if row["status"] == "active"), None)
            draft = next((row for row in policies if row["status"] == "draft"), None)
            items = conn.execute(
                "SELECT * FROM payroll_items WHERE book_id=? ORDER BY code, version_no",
                (book["id"],),
            ).fetchall()
            employees = conn.execute(
                "SELECT * FROM payroll_employees WHERE book_id=? ORDER BY code", (book["id"],)
            ).fetchall()
            runs = conn.execute(
                "SELECT * FROM payroll_runs WHERE book_id=? AND period=? ORDER BY version_no DESC",
                (book["id"], period),
            ).fetchall()
            latest_run = runs[0] if runs else None
            latest_reviewed = next((row for row in runs if row["status"] == "reviewed"), None)
            payments = conn.execute(
                "SELECT * FROM payroll_payments WHERE book_id=? AND period=?"
                " ORDER BY created_at, rowid",
                (book["id"], period),
            ).fetchall()
            links = conn.execute(
                "SELECT * FROM payroll_voucher_links WHERE book_id=? AND period=?"
                " ORDER BY created_at, rowid",
                (book["id"], period),
            ).fetchall()
            return {
                "scope": self._scope_view(book),
                "catalog": catalog(),
                "period": period,
                "active_policy": self._present_policy(active, period) if active else None,
                "draft_policy": self._present_policy(draft, period) if draft else None,
                "policy_count": len(policies),
                "item_count": len(items),
                "employee_count": len(employees),
                "employees_synthetic": all(row["data_basis"] == "synthetic" for row in employees),
                "active_policy_for_period": self._present_policy(
                    self._policy_at(conn, book, period), period
                )
                if self._policy_at(conn, book, period)
                else None,
                "rules_for_period_count": len(self._rules_at(conn, book["id"], period)),
                "runs": [self._present_run(row) for row in runs],
                "latest_run": self._present_run(latest_run) if latest_run else None,
                "latest_reviewed_run": self._present_run(latest_reviewed)
                if latest_reviewed
                else None,
                "payments": [self._present_payment(row) for row in payments],
                "voucher_links": [self._present_link(row) for row in links],
                "boundary": BOUNDARY,
                "purpose": self._scope_view(book)["purpose"],
                "purpose_label": self._scope_view(book)["purpose_label"],
                "is_rehearsal": self._scope_view(book)["is_rehearsal"],
                "inventory": self._inventory_view(conn, book),
            }

    # ---- read-only synthetic inventory ----------------------------------
    def inventory(self, actor, book_id):
        """只读盘点：历史已入账的合成工资记录、待处理申请与其他合成标记。

        不改写、不删除、不重置任何历史记录；纠错只能通过现有手工凭证调整/冲销路径。
        """
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            return {
                "scope": self._scope_view(book),
                "inventory": self._inventory_view(conn, book),
                "boundary": BOUNDARY,
            }

    def _inventory_view(self, conn, book) -> dict:
        purpose = book_purpose(book)
        counts = {}
        for key, table in (
            ("policies", "payroll_policy_versions"),
            ("items", "payroll_items"),
            ("employees", "payroll_employees"),
            ("runs", "payroll_runs"),
            ("payments", "payroll_payments"),
            ("voucher_links", "payroll_voucher_links"),
        ):
            counts[key] = int(
                conn.execute(
                    f"SELECT COUNT(*) AS n FROM {table} WHERE book_id=?", (book["id"],)
                ).fetchone()["n"]
            )
        patterns = (PAYROLL_COMMAND_PREFIX + "%",)
        invoices = conn.execute(
            "SELECT v.id, v.voucher_no, v.voucher_date, v.description, v.status, v.source_kind,"
            " v.review_request_id, v.posted_at, r.command_key, l.voucher_kind, l.run_id,"
            " l.period, COALESCE((SELECT SUM(x.debit_cents) FROM voucher_lines x"
            " WHERE x.voucher_id=v.id),0) AS debit_cents,"
            " COALESCE((SELECT SUM(x.credit_cents) FROM voucher_lines x"
            " WHERE x.voucher_id=v.id),0) AS credit_cents"
            " FROM vouchers v JOIN manual_review_requests r ON r.id=v.review_request_id"
            " LEFT JOIN payroll_voucher_links l ON l.request_id=r.id"
            " WHERE v.book_id=? AND r.command_key LIKE ?"
            " ORDER BY v.voucher_date, v.voucher_no",
            (book["id"], patterns[0]),
        ).fetchall()
        posted = {row["review_request_id"] for row in invoices}
        requests = conn.execute(
            "SELECT id, version, status, command_key, prepared_by, reviewed_by, reviewed_at,"
            " created_at FROM manual_review_requests WHERE book_id=? AND command_key LIKE ?"
            " ORDER BY created_at, id",
            (book["id"], patterns[0]),
        ).fetchall()
        markers = []
        for row in conn.execute(
            "SELECT p.version, p.status, p.effective_from, p.effective_to, p.reason"
            " FROM accounting_policies p JOIN ledger_periods lp ON lp.ledger_id=p.ledger_id"
            " WHERE lp.book_id=? AND p.is_synthetic=1 ORDER BY p.version",
            (book["id"],),
        ).fetchall():
            markers.append(
                {
                    "kind": "synthetic_accounting_policy",
                    "label": "合成演练核算政策（仅试算）",
                    "version": int(row["version"]),
                    "status": row["status"],
                    "detail": f"{row['effective_from']} 至 {row['effective_to'] or '长期'}：{row['reason']}",
                }
            )
        for row in conn.execute(
            "SELECT a.id, a.template_key, a.status, a.pack_version"
            " FROM industry_template_applications a"
            " JOIN industry_template_packs p ON p.id=a.pack_id"
            " WHERE a.book_id=? AND p.data_classification='synthetic' ORDER BY a.created_at",
            (book["id"],),
        ).fetchall():
            markers.append(
                {
                    "kind": "synthetic_industry_template",
                    "label": "合成行业模板应用",
                    "version": int(row["pack_version"]),
                    "status": row["status"],
                    "detail": f"模板 {row['template_key']}，应用 {row['id']}",
                }
            )
        return {
            "book_id": book["id"],
            "purpose": purpose,
            "purpose_label": purpose_label(book),
            "is_rehearsal": purpose == PURPOSE_REHEARSAL,
            "rehearsal_allowed": rehearsal_allowed(),
            "production_environment": not rehearsal_allowed(),
            "read_only": True,
            "has_payroll_lineage": book_has_payroll_lineage(conn, book["id"]),
            "counts": counts,
            "requests": [
                {
                    "id": row["id"],
                    "version": int(row["version"]),
                    "status": row["status"],
                    "command_key": row["command_key"],
                    "prepared_by": row["prepared_by"],
                    "reviewed_by": row["reviewed_by"],
                    "reviewed_at": row["reviewed_at"],
                    "created_at": row["created_at"],
                    "posted": row["id"] in posted,
                }
                for row in requests
            ],
            "vouchers": [
                {
                    "id": row["id"],
                    "voucher_no": row["voucher_no"],
                    "voucher_date": row["voucher_date"],
                    "description": row["description"],
                    "status": row["status"],
                    "source_kind": row["source_kind"],
                    "review_request_id": row["review_request_id"],
                    "posted_at": row["posted_at"],
                    "command_key": row["command_key"],
                    "voucher_kind": row["voucher_kind"],
                    "run_id": row["run_id"],
                    "period": row["period"],
                    "debit_cents": int(row["debit_cents"]),
                    "credit_cents": int(row["credit_cents"]),
                }
                for row in invoices
            ],
            "other_synthetic_markers": markers,
            "correction_path": (
                "历史已入账的合成工资记录不自动修改、不删除、不重置，仅提供只读盘点。"
                "如需纠错，请由有权人员通过现有手工凭证调整/红字冲销并经独立复核办理；"
                "演练请在新建的明确隔离演练账套内重新进行。"
            ),
            "boundary": (
                "演练账套输出仅用于演练与内部核对；正式账套与用途未知账套不接收合成工资数据流入。"
            ),
        }

    # ---- policies -------------------------------------------------------
    def list_policies(self, actor, book_id):
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            rows = conn.execute(
                "SELECT * FROM payroll_policy_versions WHERE book_id=? ORDER BY version_no",
                (book["id"],),
            ).fetchall()
            return {
                "policies": [self._present_policy(row, book["period"]) for row in rows],
                "scope": self._scope_view(book),
                "boundary": BOUNDARY,
                "requires_independent_confirmation": True,
                "statutory_rates_hardcoded": False,
            }

    def create_policy(self, actor, payload: PolicyCreate):
        data = payload.model_dump()
        if not data.get("confirmed"):
            raise AccountingError("登记工资政策版本前必须显式确认参数与依据（confirmed=true）", 422)
        title = _required_text(data, "title", "政策版本标题", 2, 200)
        effective_from = _period(data["effective_from"], "生效月份")
        authority = _required_text(data, "authority", "政策依据授权机关", 3, 300)
        source_ref = _optional_text(data, "source_ref", "来源引用", 300)
        basis = _required_text(data, "basis", "政策依据", 3, 300)
        note = _optional_text(data, "note", "备注", 500)
        reason = _required_text(data, "reason", "登记说明", 3, 500)
        params = validate_policy_params(
            {"iit": data["iit"], "social_insurance": data["social_insurance"]}
        )
        policy_sha = _policy_sha256(params["iit"], params["social_insurance"])
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, data["book_id"], "manage")
        with self.db.transaction(
            write=True, actor=actor, company_id=book["company_id"], write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, data["book_id"], "manage")
            require_rehearsal(book, action="登记工资政策")
            rows = conn.execute(
                "SELECT * FROM payroll_policy_versions WHERE book_id=? ORDER BY version_no",
                (book["id"],),
            ).fetchall()
            version_no = int(rows[-1]["version_no"]) + 1 if rows else 1
            if rows and effective_from <= rows[-1]["effective_from"]:
                raise AccountingError("新政策版本的生效月份必须晚于同一账套已有政策版本", 409)
            existing = next((row for row in rows if row["status"] == "draft"), None)
            if existing is not None:
                raise AccountingError(
                    "同一账套已有待独立确认的工资政策版本，请先完成确认后再登记新版本", 409
                )
            policy_id = uuid4().hex
            created_at = now()
            conn.execute(
                "INSERT INTO payroll_policy_versions(id,firm_id,company_id,book_id,version_no,"
                "title,effective_from,effective_to,status,iit_json,social_insurance_json,"
                "authority,source_ref,basis,note,policy_sha256,reason,confirmed_by,confirmed_at,"
                "created_by,created_at) VALUES(?,?,?,?,?,?,?,NULL,'draft',?,?,?,?,?,?,?,?,NULL,"
                "NULL,?,?)",
                (
                    policy_id,
                    book["firm_id"],
                    book["company_id"],
                    book["id"],
                    version_no,
                    title,
                    effective_from,
                    _encode(params["iit"]),
                    _encode(params["social_insurance"]),
                    authority,
                    source_ref,
                    basis,
                    note,
                    policy_sha,
                    reason,
                    actor.user_id,
                    created_at,
                ),
            )
            self._audit(
                conn,
                actor,
                book,
                "payroll.policy.create",
                policy_id,
                {
                    "version_no": version_no,
                    "effective_from": effective_from,
                    "policy_sha256": policy_sha,
                    "source_ref": source_ref,
                },
            )
            self._event(
                conn,
                actor,
                book,
                "policy",
                policy_id,
                "policy.create",
                {"version_no": version_no, "effective_from": effective_from},
            )
            row = self._load_policy(conn, policy_id)
            result = {
                "policy": self._present_policy(row, book["period"]),
                "scope": self._scope_view(book),
                "requires_confirmation": True,
                "note": "政策版本已登记为待独立确认草稿；需由创建人以外的复核人确认后才生效，"
                "未确认版本不会被工资批次使用。",
            }
        return result

    def confirm_policy(self, actor, policy_id, payload: PolicyConfirm):
        data = payload.model_dump()
        if not data.get("confirmed"):
            raise AccountingError("确认工资政策版本必须显式确认（confirmed=true）", 422)
        reason = _required_text(data, "reason", "确认说明", 2, 500)
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, data["book_id"], "review")
        with self.db.transaction(
            write=True, actor=actor, company_id=book["company_id"], write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, data["book_id"], "review")
            require_rehearsal(book, action="确认工资政策")
            row = self._load_policy(conn, policy_id)
            if row["book_id"] != book["id"]:
                raise AccountingError("工资政策版本不存在或无权访问", 404)
            if row["created_by"] == actor.user_id:
                raise AccountingError("工资政策版本必须由创建人以外的复核人独立确认", 403)
            if row["status"] != "draft":
                raise AccountingError("只有待确认的政策版本才能确认", 409)
            if int(row["version_no"]) != int(data["expected_version"]):
                raise AccountingError("工资政策版本已变化，请刷新后重试", 409)
            active = conn.execute(
                "SELECT * FROM payroll_policy_versions WHERE book_id=? AND status='active'",
                (book["id"],),
            ).fetchone()
            if active is not None:
                if row["effective_from"] <= active["effective_from"]:
                    raise AccountingError("新政策版本的生效月份必须晚于当前生效版本", 409)
                end = _previous_month(row["effective_from"])
                if end < active["effective_from"]:
                    raise AccountingError("新政策版本生效月份过近，无法为上一版保留有效区间", 409)
                cursor = conn.execute(
                    "UPDATE payroll_policy_versions SET status='superseded', effective_to=?"
                    " WHERE id=? AND status='active'",
                    (end, active["id"]),
                )
                if cursor.rowcount != 1:
                    raise AccountingError("工资政策版本状态已变化，请刷新后重试", 409)
                self._audit(
                    conn,
                    actor,
                    book,
                    "payroll.policy.supersede",
                    active["id"],
                    {
                        "version_no": int(active["version_no"]),
                        "effective_to": end,
                        "superseded_by_version_no": int(row["version_no"]),
                    },
                )
                self._event(
                    conn,
                    actor,
                    book,
                    "policy",
                    active["id"],
                    "policy.supersede",
                    {"version_no": int(active["version_no"]), "effective_to": end},
                )
            confirmed_at = now()
            cursor = conn.execute(
                "UPDATE payroll_policy_versions SET status='active', confirmed_by=?,"
                " confirmed_at=? WHERE id=? AND status='draft' AND version_no=?",
                (actor.user_id, confirmed_at, policy_id, int(row["version_no"])),
            )
            if cursor.rowcount != 1:
                raise AccountingError("工资政策版本状态已变化，请刷新后重试", 409)
            self._audit(
                conn,
                actor,
                book,
                "payroll.policy.confirm",
                policy_id,
                {
                    "version_no": int(row["version_no"]),
                    "reason": reason,
                    "policy_sha256": row["policy_sha256"],
                },
            )
            self._event(
                conn,
                actor,
                book,
                "policy",
                policy_id,
                "policy.confirm",
                {"version_no": int(row["version_no"]), "reason": reason},
            )
            updated = self._load_policy(conn, policy_id)
            result = {
                "policy": self._present_policy(updated, book["period"]),
                "scope": self._scope_view(book),
                "note": "政策版本已由独立复核人确认生效；历史版本保留可查，不被覆盖。",
            }
        return result

    # ---- items ----------------------------------------------------------
    def list_items(self, actor, book_id):
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            rows = conn.execute(
                "SELECT * FROM payroll_items WHERE book_id=? ORDER BY code, version_no",
                (book["id"],),
            ).fetchall()
            return {
                "items": [self._present_item(row, book["period"]) for row in rows],
                "scope": self._scope_view(book),
                "boundary": BOUNDARY,
            }

    def create_item(self, actor, payload: ItemCreate):
        data = payload.model_dump()
        code = _required_text(data, "code", "工资项目编码", 2, 40)
        name = _required_text(data, "name", "工资项目名称", 2, 100)
        description = _optional_text(data, "description", "工资项目说明", 300)
        effective_from = _period(data["effective_from"], "生效月份")
        reason = _required_text(data, "reason", "登记说明", 3, 500)
        calc_kind = data["calc_kind"]
        fixed = data.get("fixed_cents")
        unit_price = data.get("unit_price_cents")
        rate_bp = data.get("rate_bp")
        if calc_kind == "fixed":
            if fixed is None or unit_price is not None or rate_bp is not None:
                raise AccountingError(
                    "固定金额工资项目只需填写 fixed_cents，不得填写其他金额字段", 422
                )
        elif calc_kind == "per_unit":
            if unit_price is None or fixed is not None or rate_bp is not None:
                raise AccountingError(
                    "按单位计薪项目只需填写 unit_price_cents，不得填写其他金额字段", 422
                )
        elif calc_kind == "percent":
            if rate_bp is None or fixed is not None or unit_price is not None:
                raise AccountingError("百分比工资项目只需填写 rate_bp，不得填写其他金额字段", 422)
        else:  # pragma: no cover - guarded by the model literal
            raise AccountingError("工资项目计算方式无效", 422)
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, data["book_id"], "manage")
        with self.db.transaction(
            write=True, actor=actor, company_id=book["company_id"], write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, data["book_id"], "manage")
            require_rehearsal(book, action="登记工资项目")
            rows = conn.execute(
                "SELECT * FROM payroll_items WHERE book_id=? AND code=? ORDER BY version_no",
                (book["id"], code),
            ).fetchall()
            version_no = int(rows[-1]["version_no"]) + 1 if rows else 1
            if rows and effective_from <= rows[-1]["effective_from"]:
                raise AccountingError("新工资项目规则的生效月份必须晚于同一编码的已有版本", 409)
            active = next((row for row in rows if row["status"] == "active"), None)
            if active is not None:
                end = _previous_month(effective_from)
                if end < active["effective_from"]:
                    raise AccountingError(
                        "新工资项目规则的生效月份过近，无法为上一活性版本保留有效区间", 409
                    )
                cursor = conn.execute(
                    "UPDATE payroll_items SET status='superseded', effective_to=?, ended_by=?,"
                    " ended_at=? WHERE id=? AND status='active'",
                    (end, actor.user_id, now(), active["id"]),
                )
                if cursor.rowcount != 1:
                    raise AccountingError("工资项目规则状态已变化，请刷新后重试", 409)
                self._audit(
                    conn,
                    actor,
                    book,
                    "payroll.item.supersede",
                    active["id"],
                    {
                        "code": code,
                        "version_no": int(active["version_no"]),
                        "effective_to": end,
                    },
                )
                self._event(
                    conn,
                    actor,
                    book,
                    "item",
                    active["id"],
                    "item.supersede",
                    {"code": code, "version_no": int(active["version_no"]), "effective_to": end},
                )
            item_id = uuid4().hex
            conn.execute(
                "INSERT INTO payroll_items(id,firm_id,company_id,book_id,code,name,category,"
                "calc_kind,description,version_no,effective_from,effective_to,status,fixed_cents,"
                "unit_price_cents,rate_bp,reason,created_by,created_at,ended_by,ended_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,NULL,'active',?,?,?,?,?,?,NULL,NULL)",
                (
                    item_id,
                    book["firm_id"],
                    book["company_id"],
                    book["id"],
                    code,
                    name,
                    data["category"],
                    calc_kind,
                    description,
                    version_no,
                    effective_from,
                    fixed,
                    unit_price,
                    rate_bp,
                    reason,
                    actor.user_id,
                    now(),
                ),
            )
            self._audit(
                conn,
                actor,
                book,
                "payroll.item.create",
                item_id,
                {
                    "code": code,
                    "version_no": version_no,
                    "calc_kind": calc_kind,
                    "effective_from": effective_from,
                },
            )
            self._event(
                conn,
                actor,
                book,
                "item",
                item_id,
                "item.create",
                {"code": code, "version_no": version_no, "effective_from": effective_from},
            )
            row = self._load_item(conn, item_id)
            result = {
                "item": self._present_item(row, book["period"]),
                "scope": self._scope_view(book),
                "note": "工资项目规则已登记生效；同一编码的历史版本保留可查。",
            }
        return result

    # ---- employees ------------------------------------------------------
    def list_employees(self, actor, book_id):
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            rows = conn.execute(
                "SELECT * FROM payroll_employees WHERE book_id=? ORDER BY code", (book["id"],)
            ).fetchall()
            return {
                "employees": [self._present_employee(row) for row in rows],
                "scope": self._scope_view(book),
                "synthetic_only": True,
                "boundary": BOUNDARY,
            }

    def create_employee(self, actor, payload: EmployeeCreate):
        data = payload.model_dump()
        code = _required_text(data, "code", "员工编号", 2, 60)
        name = _required_text(data, "name", "员工姓名", 2, 100)
        department = _optional_text(data, "department", "部门", 100)
        position = _optional_text(data, "position", "岗位", 100)
        hired_on = _date(data["hired_on"], "入职日期")
        id_masked = _optional_text(data, "id_number_masked", "证件号（脱敏）", 40)
        bank_masked = _optional_text(data, "bank_account_masked", "收款账号（脱敏）", 40)
        note = _optional_text(data, "note", "备注", 300)
        if id_masked and "*" not in id_masked:
            raise AccountingError("证件号必须为脱敏形式（包含 *），不得录入真实证件号", 422)
        if bank_masked and "*" not in bank_masked:
            raise AccountingError("收款账号必须为脱敏形式（包含 *），不得录入真实账号", 422)
        if data.get("data_basis") != "synthetic":
            raise AccountingError("员工档案只接受合成数据（data_basis=synthetic）", 422)
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, data["book_id"], "manage")
        with self.db.transaction(
            write=True, actor=actor, company_id=book["company_id"], write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, data["book_id"], "manage")
            require_rehearsal(book, action="登记合成员工")
            existing = conn.execute(
                "SELECT 1 FROM payroll_employees WHERE book_id=? AND code=?",
                (book["id"], code),
            ).fetchone()
            if existing:
                raise AccountingError("员工编号已存在，不能重复登记或覆盖", 409)
            employee_id = uuid4().hex
            conn.execute(
                "INSERT INTO payroll_employees(id,firm_id,company_id,book_id,code,name,"
                "department,position,hired_on,id_number_masked,bank_account_masked,note,"
                "data_basis,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    employee_id,
                    book["firm_id"],
                    book["company_id"],
                    book["id"],
                    code,
                    name,
                    department,
                    position,
                    hired_on,
                    id_masked,
                    bank_masked,
                    note,
                    "synthetic",
                    actor.user_id,
                    now(),
                ),
            )
            self._audit(
                conn,
                actor,
                book,
                "payroll.employee.create",
                employee_id,
                {"code": code, "data_basis": "synthetic"},
            )
            self._event(
                conn,
                actor,
                book,
                "employee",
                employee_id,
                "employee.create",
                {"code": code},
            )
            row = self._load_employee(conn, employee_id)
            result = {
                "employee": self._present_employee(row),
                "scope": self._scope_view(book),
                "note": "合成员工档案已登记；档案不可修改或删除，仅可追加新编号。",
            }
        return result

    # ---- runs -----------------------------------------------------------
    def generate_run(self, actor, payload: RunGenerate):
        data = payload.model_dump()
        reason = _required_text(data, "reason", "生成说明", 3, 500)
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, data["book_id"], "edit")
        with self.db.transaction(
            write=True, actor=actor, company_id=book["company_id"], write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, data["book_id"], "edit")
            require_rehearsal(book, action="生成工资批次")
            if book["period_status"] != "open":
                raise AccountingError("该账套当前期间已关闭，不能生成工资批次", 409)
            period = book["period"]
            locked = conn.execute(
                "SELECT 1 FROM internal_period_locks WHERE book_id=? AND period=?",
                (book["id"], period),
            ).fetchone()
            if locked:
                raise AccountingError("该期间已被内部关账锁定，不能生成工资批次", 409)
            policy_row = self._policy_at(conn, book, period)
            if policy_row is None:
                raise AccountingError(
                    "当前期间没有已确认的工资政策版本，请先登记政策版本并由独立复核人确认", 409
                )
            try:
                policy_params = {
                    "iit": json.loads(policy_row["iit_json"]),
                    "social_insurance": json.loads(policy_row["social_insurance_json"]),
                }
                policy_params = validate_policy_params(policy_params)
            except ValueError as exc:
                raise AccountingError("已确认的政策版本参数损坏，不能计算工资批次", 409) from exc
            rules = self._rules_at(conn, book["id"], period)
            lines_input = data["lines"]
            seen = set()
            resolved = []
            for line in lines_input:
                employee_id = line["employee_id"]
                if employee_id in seen:
                    raise AccountingError("同一员工在一个工资批次中只能出现一次", 422)
                seen.add(employee_id)
                employee_row = self._load_employee(conn, employee_id)
                if employee_row["book_id"] != book["id"]:
                    raise AccountingError("员工不存在或无权访问", 404)
                resolved.append((employee_row, line))
            results = []
            for index, (employee_row, line) in enumerate(resolved, start=1):
                try:
                    result = compute_payslip(
                        dict(employee_row),
                        rules,
                        policy_params,
                        base_salary_cents=line["base_salary_cents"],
                        si_base_cents=line.get("si_base_cents"),
                        special_deduction_cents=line.get("special_deduction_cents", 0),
                        quantities=line.get("quantities", {}),
                    )
                except AccountingError as exc:
                    raise AccountingError(
                        f"{employee_row['name']}：{exc.detail}", exc.status
                    ) from exc
                result["line_no"] = index
                results.append(result)
            employee_count = len(results)
            gross_cents = sum(item["gross_cents"] for item in results)
            deduction_cents = sum(item["deduction_cents"] for item in results)
            employee_si_cents = sum(item["employee_si_cents"] for item in results)
            taxable_cents = sum(item["taxable_cents"] for item in results)
            iit_cents = sum(item["iit_cents"] for item in results)
            net_pay_cents = sum(item["net_pay_cents"] for item in results)
            employer_si_cents = sum(item["employer_si_cents"] for item in results)
            employer_cost_cents = sum(item["employer_cost_cents"] for item in results)
            for label, total in (
                ("应发工资合计", gross_cents),
                ("扣减合计", deduction_cents),
                ("个人社保合计", employee_si_cents),
                ("应纳税所得额合计", taxable_cents),
                ("个人所得税合计", iit_cents),
                ("实发工资合计", net_pay_cents),
                ("单位社保合计", employer_si_cents),
                ("单位成本合计", employer_cost_cents),
            ):
                if total < 0 or total > LIMIT_CENTS:
                    raise AccountingError(f"{label}超出允许范围", 422)
            rows = conn.execute(
                "SELECT version_no FROM payroll_runs WHERE book_id=? AND period=?"
                " ORDER BY version_no DESC",
                (book["id"], period),
            ).fetchall()
            version_no = int(rows[0]["version_no"]) + 1 if rows else 1
            snapshot = {
                "book": {"book_id": book["id"], "period": period},
                "policy": self._present_policy(policy_row, period),
                "rules": [
                    {
                        "code": rule["code"],
                        "name": rule["name"],
                        "category": rule["category"],
                        "calc_kind": rule["calc_kind"],
                        "version_no": int(rule["version_no"]),
                        "effective_from": rule["effective_from"],
                        "effective_to": rule["effective_to"],
                        "fixed_cents": rule["fixed_cents"],
                        "unit_price_cents": rule["unit_price_cents"],
                        "rate_bp": rule["rate_bp"],
                    }
                    for rule in rules
                ],
                "inputs": [
                    {
                        "employee_id": employee_row["id"],
                        "employee_code": employee_row["code"],
                        "base_salary_cents": line["base_salary_cents"],
                        "si_base_cents": line.get("si_base_cents"),
                        "special_deduction_cents": line.get("special_deduction_cents", 0),
                        "quantities": line.get("quantities", {}),
                    }
                    for employee_row, line in resolved
                ],
                "results": results,
            }
            lines_sha256 = fingerprint(results)
            run_record = {
                "book_id": book["id"],
                "period": period,
                "version_no": version_no,
                "policy_version_id": policy_row["id"],
                "policy_version_no": int(policy_row["version_no"]),
                "policy_sha256": policy_row["policy_sha256"],
                "employee_count": employee_count,
                "gross_cents": gross_cents,
                "deduction_cents": deduction_cents,
                "employee_si_cents": employee_si_cents,
                "taxable_cents": taxable_cents,
                "iit_cents": iit_cents,
                "net_pay_cents": net_pay_cents,
                "employer_si_cents": employer_si_cents,
                "employer_cost_cents": employer_cost_cents,
                "lines_sha256": lines_sha256,
                "snapshot": snapshot,
                "reason": reason,
            }
            run_fingerprint = _run_fingerprint(run_record, snapshot)
            run_id = uuid4().hex
            created_at = now()
            conn.execute(
                "INSERT INTO payroll_runs(id,firm_id,company_id,book_id,period,version_no,"
                "status,policy_version_id,policy_version_no,policy_sha256,employee_count,"
                "gross_cents,deduction_cents,employee_si_cents,taxable_cents,iit_cents,"
                "net_pay_cents,employer_si_cents,employer_cost_cents,lines_sha256,snapshot_json,"
                "fingerprint,reason,created_by,created_at,reviewed_by,reviewed_at,review_note) "
                "VALUES(?,?,?,?,?,?,'draft',?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL,NULL,'')",
                (
                    run_id,
                    book["firm_id"],
                    book["company_id"],
                    book["id"],
                    period,
                    version_no,
                    policy_row["id"],
                    int(policy_row["version_no"]),
                    policy_row["policy_sha256"],
                    employee_count,
                    gross_cents,
                    deduction_cents,
                    employee_si_cents,
                    taxable_cents,
                    iit_cents,
                    net_pay_cents,
                    employer_si_cents,
                    employer_cost_cents,
                    lines_sha256,
                    _encode(snapshot),
                    run_fingerprint,
                    reason,
                    actor.user_id,
                    created_at,
                ),
            )
            for result in results:
                line_id = uuid4().hex
                line_fingerprint = fingerprint(
                    {
                        "run_id": run_id,
                        "line_no": result["line_no"],
                        "employee_id": result["employee_id"],
                        "base_salary_cents": result["base_salary_cents"],
                        "earnings": result["earnings"],
                        "deductions": result["deductions"],
                        "gross_cents": result["gross_cents"],
                        "deduction_cents": result["deduction_cents"],
                        "si_base_cents": result["si_base_cents"],
                        "si_lines": result["si_lines"],
                        "employee_si_cents": result["employee_si_cents"],
                        "employer_si_cents": result["employer_si_cents"],
                        "taxable_cents": result["taxable_cents"],
                        "bracket_seq": result["bracket_seq"],
                        "iit_rate_bp": result["iit_rate_bp"],
                        "iit_quick_deduction_cents": result["iit_quick_deduction_cents"],
                        "iit_cents": result["iit_cents"],
                        "net_pay_cents": result["net_pay_cents"],
                        "employer_cost_cents": result["employer_cost_cents"],
                    }
                )
                conn.execute(
                    "INSERT INTO payroll_run_lines(id,firm_id,company_id,book_id,run_id,line_no,"
                    "employee_id,employee_code,employee_name,department,base_salary_cents,"
                    "earnings_json,deductions_json,gross_cents,deduction_cents,si_base_cents,"
                    "si_lines_json,employee_si_cents,employer_si_cents,taxable_cents,bracket_seq,"
                    "iit_rate_bp,iit_quick_deduction_cents,iit_cents,net_pay_cents,"
                    "employer_cost_cents,fingerprint,created_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        line_id,
                        book["firm_id"],
                        book["company_id"],
                        book["id"],
                        run_id,
                        result["line_no"],
                        result["employee_id"],
                        result["employee_code"],
                        result["employee_name"],
                        result["department"],
                        result["base_salary_cents"],
                        _encode(result["earnings"]),
                        _encode(result["deductions"]),
                        result["gross_cents"],
                        result["deduction_cents"],
                        result["si_base_cents"],
                        _encode(result["si_lines"]),
                        result["employee_si_cents"],
                        result["employer_si_cents"],
                        result["taxable_cents"],
                        result["bracket_seq"],
                        result["iit_rate_bp"],
                        result["iit_quick_deduction_cents"],
                        result["iit_cents"],
                        result["net_pay_cents"],
                        result["employer_cost_cents"],
                        line_fingerprint,
                        created_at,
                    ),
                )
            self._audit(
                conn,
                actor,
                book,
                "payroll.run.generate",
                run_id,
                {
                    "period": period,
                    "version_no": version_no,
                    "policy_version_no": int(policy_row["version_no"]),
                    "employee_count": employee_count,
                    "gross_cents": gross_cents,
                    "net_pay_cents": net_pay_cents,
                    "iit_cents": iit_cents,
                },
            )
            self._event(
                conn,
                actor,
                book,
                "run",
                run_id,
                "run.generate",
                {
                    "period": period,
                    "version_no": version_no,
                    "employee_count": employee_count,
                    "net_pay_cents": net_pay_cents,
                },
            )
            row = self._load_run(conn, run_id)
            result = {
                "run": self._run_view(conn, actor, book, row),
                "scope": self._scope_view(book),
                "posted": False,
                "note": "工资批次已按政策版本与工资项目规则确定性计算并冻结为待复核草稿；"
                "同一期间可追加新版本，旧版本保留可查。",
            }
        return result

    def list_runs(self, actor, book_id, period_value=None):
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            period = _period(period_value, "期间") if period_value else book["period"]
            rows = conn.execute(
                "SELECT * FROM payroll_runs WHERE book_id=? AND period=? ORDER BY version_no DESC",
                (book["id"], period),
            ).fetchall()
            return {
                "runs": [self._present_run(row) for row in rows],
                "scope": self._scope_view(book),
                "period": period,
                "note": "工资批次只读可查；已生成批次不可修改，复核后仅可登记发放或生成凭证申请。",
            }

    def get_run(self, actor, run_id, book_id):
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            row = self._load_run(conn, run_id)
            if row["book_id"] != book["id"]:
                raise AccountingError("工资批次不存在或无权访问", 404)
            return {
                "run": self._run_view(conn, actor, book, row),
                "scope": self._scope_view(book),
                "boundary": BOUNDARY,
            }

    def review_run(self, actor, run_id, payload: RunReview):
        data = payload.model_dump()
        if not data.get("confirmed"):
            raise AccountingError("复核工资批次必须显式确认（confirmed=true）", 422)
        reason = _required_text(data, "reason", "复核说明", 2, 500)
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, data["book_id"], "review")
        with self.db.transaction(
            write=True, actor=actor, company_id=book["company_id"], write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, data["book_id"], "review")
            require_rehearsal(book, action="复核工资批次")
            row = self._load_run(conn, run_id)
            if row["book_id"] != book["id"]:
                raise AccountingError("工资批次不存在或无权访问", 404)
            if row["status"] != "draft":
                raise AccountingError("只有待复核的工资批次才能复核", 409)
            if row["created_by"] == actor.user_id:
                raise AccountingError("工资批次必须由制单人以外的复核人复核", 403)
            if int(row["version_no"]) != int(data["expected_version"]):
                raise AccountingError("工资批次版本已变化，请刷新后重试", 409)
            _verify_run_row(row)
            reviewed_at = now()
            cursor = conn.execute(
                "UPDATE payroll_runs SET status='reviewed', reviewed_by=?, reviewed_at=?,"
                " review_note=? WHERE id=? AND status='draft' AND version_no=?",
                (actor.user_id, reviewed_at, reason, run_id, int(row["version_no"])),
            )
            if cursor.rowcount != 1:
                raise AccountingError("工资批次状态已变化，请刷新后重试", 409)
            self._audit(
                conn,
                actor,
                book,
                "payroll.run.review",
                run_id,
                {
                    "period": row["period"],
                    "version_no": int(row["version_no"]),
                    "net_pay_cents": int(row["net_pay_cents"]),
                    "reason": reason,
                },
            )
            self._event(
                conn,
                actor,
                book,
                "run",
                run_id,
                "run.review",
                {"version_no": int(row["version_no"]), "reason": reason},
            )
            updated = self._load_run(conn, run_id)
            result = {
                "run": self._run_view(conn, actor, book, updated),
                "scope": self._scope_view(book),
                "posted": False,
                "note": "工资批次已由独立复核人复核确认；本接口不登记发放、不生成凭证、不过账。",
            }
        return result

    # ---- payments -------------------------------------------------------
    def register_payment(self, actor, payload: PaymentRegister):
        data = payload.model_dump()
        if not data.get("confirmed"):
            raise AccountingError("登记工资发放必须显式确认（confirmed=true）", 422)
        external_ref = _required_text(data, "external_ref", "发放流水号", 3, 100)
        note = _optional_text(data, "note", "备注", 300)
        paid_on = _date(data["paid_on"], "发放日期")
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, data["book_id"], "edit")
        with self.db.transaction(
            write=True, actor=actor, company_id=book["company_id"], write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, data["book_id"], "edit")
            require_rehearsal(book, action="登记工资发放")
            run = self._load_run(conn, data["run_id"])
            if run["book_id"] != book["id"]:
                raise AccountingError("工资批次不存在或无权访问", 404)
            if run["status"] != "reviewed":
                raise AccountingError("只有已复核的工资批次才能登记发放", 409)
            if (
                int(run["version_no"]) != int(data["run_version"])
                or run["fingerprint"] != data["run_fingerprint"]
            ):
                raise AccountingError("工资批次版本已变化，请刷新后重试", 409)
            latest = conn.execute(
                "SELECT COALESCE(MAX(version_no),0) AS latest FROM payroll_runs"
                " WHERE book_id=? AND period=? AND status='reviewed'",
                (book["id"], run["period"]),
            ).fetchone()["latest"]
            if int(run["version_no"]) != int(latest):
                raise AccountingError("只能为最近一次已复核的工资批次登记发放", 409)
            period = run["period"]
            if period != book["period"]:
                raise AccountingError("工资发放登记只能在工资批次所属期间进行", 409)
            if book["period_status"] != "open":
                raise AccountingError("该账套当前期间已关闭，不能登记工资发放", 409)
            locked = conn.execute(
                "SELECT 1 FROM internal_period_locks WHERE book_id=? AND period=?",
                (book["id"], period),
            ).fetchone()
            if locked:
                raise AccountingError("该期间已被内部关账锁定，不能登记工资发放", 409)
            if paid_on[:7] != period:
                raise AccountingError("发放日期必须落在工资批次所属期间内", 422)
            if int(data["amount_cents"]) != int(run["net_pay_cents"]):
                raise AccountingError("发放金额必须与工资批次实发合计逐分一致", 409)
            existing = conn.execute(
                "SELECT 1 FROM payroll_payments WHERE book_id=? AND run_id=?",
                (book["id"], run["id"]),
            ).fetchone()
            if existing:
                raise AccountingError("该工资批次已登记发放，不能重复登记或覆盖", 409)
            duplicate_ref = conn.execute(
                "SELECT 1 FROM payroll_payments WHERE book_id=? AND external_ref=?",
                (book["id"], external_ref),
            ).fetchone()
            if duplicate_ref:
                raise AccountingError("发放流水号已登记，不能重复使用", 409)
            payment_id = uuid4().hex
            created_at = now()
            conn.execute(
                "INSERT INTO payroll_payments(id,firm_id,company_id,book_id,run_id,"
                "run_version_no,run_fingerprint,period,amount_cents,paid_on,external_ref,note,"
                "confirmed,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,1,?,?)",
                (
                    payment_id,
                    book["firm_id"],
                    book["company_id"],
                    book["id"],
                    run["id"],
                    int(run["version_no"]),
                    run["fingerprint"],
                    period,
                    int(data["amount_cents"]),
                    paid_on,
                    external_ref,
                    note,
                    actor.user_id,
                    created_at,
                ),
            )
            self._audit(
                conn,
                actor,
                book,
                "payroll.payment.register",
                payment_id,
                {
                    "run_id": run["id"],
                    "run_version_no": int(run["version_no"]),
                    "amount_cents": int(data["amount_cents"]),
                    "external_ref": external_ref,
                },
            )
            self._event(
                conn,
                actor,
                book,
                "payment",
                payment_id,
                "payment.register",
                {
                    "run_id": run["id"],
                    "amount_cents": int(data["amount_cents"]),
                    "external_ref": external_ref,
                },
            )
            row = conn.execute(
                "SELECT * FROM payroll_payments WHERE id=?", (payment_id,)
            ).fetchone()
            result = {
                "payment": self._present_payment(row),
                "scope": self._scope_view(book),
                "note": "发放事实已人工登记；本系统不发起银行付款、不代发工资，登记记录只追加不可修改。",
            }
        return result

    def list_payments(self, actor, book_id, period_value=None):
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            period = _period(period_value, "期间") if period_value else book["period"]
            rows = conn.execute(
                "SELECT * FROM payroll_payments WHERE book_id=? AND period=?"
                " ORDER BY created_at, rowid",
                (book["id"], period),
            ).fetchall()
            return {
                "payments": [self._present_payment(row) for row in rows],
                "scope": self._scope_view(book),
                "period": period,
            }

    # ---- voucher links --------------------------------------------------
    def _account(self, by_code, code, label):
        if not code:
            raise AccountingError(f"缺少生成工资凭证所需的科目映射：{label}", 422)
        if code not in by_code:
            raise AccountingError(f"科目编码不存在于当前账套：{code}（{label}）", 422)
        return by_code[code]

    def _voucher_line(self, meta, *, debit=0, credit=0, source_ref):
        return {
            "account_id": meta["id"],
            "account_version": int(meta["version"]),
            "debit": cents_to_money(debit) if debit else "0.00",
            "credit": cents_to_money(credit) if credit else "0.00",
            "source_ref": source_ref,
        }

    def create_voucher_link(self, actor, run_id, payload: VoucherLinkCreate):
        data = payload.model_dump()
        accounts_input = data["accounts"]
        kind = data["voucher_kind"]
        description = _optional_text(data, "description", "凭证摘要", 500)
        reason = _optional_text(data, "reason", "申请理由", 1000)
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, data["book_id"], "edit")
        with self.db.transaction(
            write=True, actor=actor, company_id=book["company_id"], write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, data["book_id"], "edit")
            require_rehearsal(book, action="生成工资凭证申请")
            run = self._load_run(conn, run_id)
            if run["book_id"] != book["id"]:
                raise AccountingError("工资批次不存在或无权访问", 404)
            if run["status"] != "reviewed":
                raise AccountingError("只有已复核的工资批次才能生成工资凭证申请", 409)
            if (
                int(run["version_no"]) != int(data["run_version"])
                or run["fingerprint"] != data["run_fingerprint"]
            ):
                raise AccountingError("工资批次版本已变化，请刷新后重试", 409)
            period = run["period"]
            if period != book["period"]:
                raise AccountingError("工资凭证只能在工资批次所属期间生成", 409)
            latest = conn.execute(
                "SELECT COALESCE(MAX(version_no),0) AS latest FROM payroll_runs"
                " WHERE book_id=? AND period=? AND status='reviewed'",
                (book["id"], period),
            ).fetchone()["latest"]
            if int(run["version_no"]) != int(latest):
                raise AccountingError("只能为最近一次已复核的工资批次生成工资凭证申请", 409)
            if book["period_status"] != "open":
                raise AccountingError("该账套当前期间已关闭，不能生成工资凭证申请", 409)
            locked = conn.execute(
                "SELECT 1 FROM internal_period_locks WHERE book_id=? AND period=?",
                (book["id"], period),
            ).fetchone()
            if locked:
                raise AccountingError("该期间已被内部关账锁定，不能生成工资凭证申请", 409)
            existing = conn.execute(
                "SELECT * FROM payroll_voucher_links WHERE book_id=? AND run_id=?"
                " AND voucher_kind=?",
                (book["id"], run["id"], kind),
            ).fetchone()
            if existing:
                request_row = conn.execute(
                    "SELECT * FROM manual_review_requests WHERE id=?",
                    (existing["request_id"],),
                ).fetchone()
                request = self.reviews._view(conn, actor, request_row)
                return {
                    "link": self._present_link(existing),
                    "request": request,
                    "run": self._run_view(conn, actor, book, run),
                    "posted": False,
                    "replayed": True,
                    "note": "该工资批次此前已生成过同类型手工凭证申请；按幂等键重放，没有新建第二张凭证。",
                }
            gross = int(run["gross_cents"])
            employer_si = int(run["employer_si_cents"])
            employee_si = int(run["employee_si_cents"])
            iit = int(run["iit_cents"])
            net = int(run["net_pay_cents"])
            if kind == "accrual":
                if gross + employer_si <= 0:
                    raise AccountingError(
                        "本期应发工资与单位社保合计为 0，不需要生成工资计提凭证", 409
                    )
            else:
                if gross <= 0:
                    raise AccountingError("本期应发工资为 0，不需要生成工资发放凭证", 409)
                payment = conn.execute(
                    "SELECT * FROM payroll_payments WHERE book_id=? AND run_id=?",
                    (book["id"], run["id"]),
                ).fetchone()
                if payment is None:
                    raise AccountingError("请先登记工资发放事实后再生成工资发放凭证申请", 409)
            voucher_date = (
                _date(data["voucher_date"], "凭证日期")
                if data.get("voucher_date")
                else _month_end(period)
            )
            if voucher_date[:7] != period:
                raise AccountingError("工资凭证日期必须落在工资批次所属期间内", 422)
            ledger_id = self.posting._book(conn, actor, book["id"], write=False)[1]
            accounts = self.posting._accounts(conn, ledger_id, period)
            by_code = {
                meta["code"]: {"id": account_id, "version": int(meta["version"])}
                for account_id, meta in accounts.items()
            }
            source_ref = f"payroll:{run['id'][:12]}:{period}"
            lines = []
            if kind == "accrual":
                expense_meta = self._account(
                    by_code, accounts_input.get("expense"), "工资费用科目（expense）"
                )
                salary_meta = self._account(
                    by_code,
                    accounts_input.get("payable_salary"),
                    "应付职工薪酬—工资（payable_salary）",
                )
                lines.append(
                    self._voucher_line(
                        expense_meta, debit=gross + employer_si, source_ref=source_ref
                    )
                )
                if gross > 0:
                    lines.append(
                        self._voucher_line(salary_meta, credit=gross, source_ref=source_ref)
                    )
                if employer_si > 0:
                    social_meta = self._account(
                        by_code,
                        accounts_input.get("payable_social"),
                        "应付职工薪酬—单位社保（payable_social）",
                    )
                    lines.append(
                        self._voucher_line(social_meta, credit=employer_si, source_ref=source_ref)
                    )
                total_cents = gross + employer_si
                default_description = f"工资计提（{period}）"
                default_reason = "工资批次计提到费用"
            else:
                salary_meta = self._account(
                    by_code,
                    accounts_input.get("payable_salary"),
                    "应付职工薪酬—工资（payable_salary）",
                )
                lines.append(self._voucher_line(salary_meta, debit=gross, source_ref=source_ref))
                if iit > 0:
                    iit_meta = self._account(
                        by_code,
                        accounts_input.get("payable_iit"),
                        "应交个人所得税（payable_iit）",
                    )
                    lines.append(self._voucher_line(iit_meta, credit=iit, source_ref=source_ref))
                if employee_si > 0:
                    social_meta = self._account(
                        by_code,
                        accounts_input.get("receivable_social"),
                        "其他应付款—个人社保（receivable_social）",
                    )
                    lines.append(
                        self._voucher_line(social_meta, credit=employee_si, source_ref=source_ref)
                    )
                deduction_cents = int(run["deduction_cents"])
                if deduction_cents > 0:
                    deductions_meta = self._account(
                        by_code,
                        accounts_input.get("other_deductions"),
                        "其他应付款—代扣扣减项（other_deductions）",
                    )
                    lines.append(
                        self._voucher_line(
                            deductions_meta, credit=deduction_cents, source_ref=source_ref
                        )
                    )
                if net > 0:
                    bank_meta = self._account(
                        by_code, accounts_input.get("bank"), "银行存款（bank）"
                    )
                    lines.append(self._voucher_line(bank_meta, credit=net, source_ref=source_ref))
                total_cents = gross
                default_description = f"工资发放（{period}）"
                default_reason = "工资发放冲减应付职工薪酬"
            if len(lines) < 2:
                raise AccountingError("工资凭证借贷行不足，无法生成凭证申请", 409)
            body = {
                "command_key": f"payroll:{kind}:{run['id']}:v{int(run['version_no'])}",
                "book_id": book["id"],
                "voucher_date": voucher_date,
                "voucher_type": "记",
                "description": description or default_description,
                "lines": lines,
                "reason": reason or default_reason,
            }
            prepared = self.reviews.prepare_in_transaction(conn, actor, ManualVoucher(**body))
            request = prepared["request"]
            link_id = uuid4().hex
            created_at = now()
            conn.execute(
                "INSERT INTO payroll_voucher_links(id,firm_id,company_id,book_id,period,run_id,"
                "run_version_no,run_fingerprint,voucher_kind,command_key,request_id,total_cents,"
                "created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    link_id,
                    book["firm_id"],
                    book["company_id"],
                    book["id"],
                    period,
                    run["id"],
                    int(run["version_no"]),
                    run["fingerprint"],
                    kind,
                    body["command_key"],
                    request["id"],
                    total_cents,
                    actor.user_id,
                    created_at,
                ),
            )
            self._audit(
                conn,
                actor,
                book,
                "payroll.voucher.link",
                link_id,
                {
                    "run_id": run["id"],
                    "run_version_no": int(run["version_no"]),
                    "voucher_kind": kind,
                    "request_id": request["id"],
                    "command_key": body["command_key"],
                    "total_cents": total_cents,
                },
            )
            self._event(
                conn,
                actor,
                book,
                "voucher_link",
                link_id,
                "voucher_link.create",
                {
                    "run_id": run["id"],
                    "voucher_kind": kind,
                    "request_id": request["id"],
                    "total_cents": total_cents,
                },
            )
            link = conn.execute(
                "SELECT * FROM payroll_voucher_links WHERE id=?", (link_id,)
            ).fetchone()
            result = {
                "link": self._present_link(link),
                "request": request,
                "run": self._run_view(conn, actor, book, run),
                "posted": False,
                "replayed": False,
                "note": "已生成待独立复核的手工凭证申请；本接口不审批、不过账，"
                "复核人批准并由有权人员过账前，凭证不会进入账簿。",
            }
        return result

    def list_voucher_links(self, actor, book_id, period_value=None):
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            period = _period(period_value, "期间") if period_value else book["period"]
            rows = conn.execute(
                "SELECT * FROM payroll_voucher_links WHERE book_id=? AND period=?"
                " ORDER BY created_at, rowid",
                (book["id"], period),
            ).fetchall()
            return {
                "links": [self._present_link(row) for row in rows],
                "scope": self._scope_view(book),
                "period": period,
                "voucher_boundary": VOUCHER_BOUNDARY,
            }

    def list_events(self, actor, book_id):
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            rows = conn.execute(
                "SELECT * FROM payroll_events WHERE book_id=? ORDER BY created_at, rowid",
                (book["id"],),
            ).fetchall()
            return {
                "events": [
                    {
                        "id": row["id"],
                        "object_kind": row["object_kind"],
                        "object_id": row["object_id"],
                        "action": row["action"],
                        "actor_id": row["actor_id"],
                        "details": json.loads(row["details_json"]),
                        "created_at": row["created_at"],
                    }
                    for row in rows
                ],
                "scope": self._scope_view(book),
            }
