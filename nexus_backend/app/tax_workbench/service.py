"""E1 tax workbench: versioned return templates, filing basis, return drafts,
manual/imported filing & payment receipts, and deterministic variance recompute.

Boundaries (enforced here, not only documented):
* The system never connects to an e-tax bureau, never files, never pays and
  never fabricates receipts.  Receipts are only accepted from explicit manual
  entry or a human-supplied CSV import (``confirmed=true``).
* Line amounts are a deterministic signed mapping of the reviewed workpaper's
  frozen totals (``tax_workpapers``); no model decides rates or amounts.
* Templates / basis versions / returns are frozen by version and effective
  month; new versions may not overlap and are never edited in place.
* Confirming a return is a local independent review action; it never marks the
  return as filed (``filing_status`` stays ``not_filed``).
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from uuid import uuid4

from ..accounting.access import AccessControl
from ..accounting.domain import AccountingError
from ..accounting.invariants import (
    cents_to_money,
    money_to_cents,
    signed_cents_to_money,
    validate_date,
    validate_period,
)
from ..accounting.service import fingerprint, now
from ..tax.workpaper import SOURCE_SCHEMA, TaxWorkpaperService
from .catalog import (
    BOUNDARY,
    CATALOG_TEMPLATES,
    LINE_SOURCES,
    RECEIPT_CSV_COLUMNS,
    RECEIPT_TYPES,
    VARIANCE_CODES,
    catalog,
)

TAX_KIND_LABELS = {"vat": "增值税", "surtax": "附加税费"}
LIMIT_CENTS = 1_000_000_000_000
TEMPLATE_KEY_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{1,59}\Z")
LINE_CODE_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,19}\Z")
MAX_IMPORT_ROWS = 500
MAX_CSV_BYTES = 500_000
MAX_POLICY_REFS = 100
VARIANCE_CODE_SET = {item["code"] for item in VARIANCE_CODES}


def _encode(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _period(value, label: str = "期间") -> str:
    try:
        return validate_period(value)
    except ValueError as exc:
        raise AccountingError(f"{label}必须为2000至2099年内的有效YYYY-MM月份", 422) from exc


def _date(value) -> str:
    try:
        return validate_date(str(value).strip())
    except ValueError as exc:
        raise AccountingError("日期必须为有效的 YYYY-MM-DD", 422) from exc


def _previous_month(value: str) -> str:
    year, month = int(value[:4]), int(value[5:7])
    if month == 1:
        return f"{year - 1:04d}-12"
    return f"{year:04d}-{month - 1:02d}"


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


def _money(value, label="金额"):
    if not isinstance(value, str):
        raise AccountingError(f"{label}必须是非负十进制字符串，最多两位小数", 422)
    text = value.strip()
    try:
        cents = money_to_cents(text)
    except ValueError as exc:
        raise AccountingError(f"{label}必须是非负十进制字符串，最多两位小数", 422) from exc
    if cents > LIMIT_CENTS:
        raise AccountingError(f"{label}超出允许范围", 422)
    return cents


def _normalize_lines(raw_lines):
    if not isinstance(raw_lines, list) or not 1 <= len(raw_lines) <= 20:
        raise AccountingError("模板行需为 1-20 行", 422)
    lines = []
    seen: set[str] = set()
    for item in raw_lines:
        if not isinstance(item, dict):
            raise AccountingError("模板行格式不合法", 422)
        code = item.get("code")
        label = item.get("label")
        source = item.get("source")
        sign = item.get("sign", 1)
        if not isinstance(code, str) or not LINE_CODE_PATTERN.fullmatch(code.strip()):
            raise AccountingError("模板行编码需为 1-20 位字母、数字、下划线、点或短横线", 422)
        code = code.strip()
        if code in seen:
            raise AccountingError("模板行编码不能重复", 422)
        seen.add(code)
        if not isinstance(label, str) or not 1 <= len(label.strip()) <= 60:
            raise AccountingError("模板行名称需为 1-60 字", 422)
        if source not in LINE_SOURCES:
            raise AccountingError("模板行来源不合法，只能是底稿的确定性汇总字段", 422)
        if type(sign) is not int or sign not in (1, -1):
            raise AccountingError("模板行符号只能是 1 或 -1", 422)
        lines.append({"code": code, "label": label.strip(), "source": source, "sign": sign})
    return lines


def _validated_template(data) -> dict:
    if not isinstance(data, dict):
        raise AccountingError("请求内容不合法", 422)
    template_key = _required_text(data, "template_key", "模板编码", 2, 60)
    if not TEMPLATE_KEY_PATTERN.fullmatch(template_key):
        raise AccountingError("模板编码需为 2-60 位小写字母、数字、下划线或短横线", 422)
    tax_kind = data.get("tax_kind")
    if tax_kind not in TAX_KIND_LABELS:
        raise AccountingError("模板税种只能是 vat 或 surtax", 422)
    name = _required_text(data, "name", "模板名称", 2, 100)
    effective_from = _period(data.get("effective_from"), "生效月份")
    lines = _normalize_lines(data.get("lines"))
    total_line_code = _required_text(data, "total_line_code", "合计行编码", 1, 20).strip()
    if total_line_code not in {line["code"] for line in lines}:
        raise AccountingError("合计行编码必须存在于模板行中", 422)
    citation = _required_text(data, "citation", "模板依据", 3, 500)
    reason = _required_text(data, "reason", "建立说明", 3, 500)
    return {
        "template_key": template_key,
        "tax_kind": tax_kind,
        "name": name,
        "effective_from": effective_from,
        "total_line_code": total_line_code,
        "lines": lines,
        "citation": citation,
        "reason": reason,
    }


def _template_fingerprint(record: dict) -> str:
    return fingerprint(
        {
            "template_key": record["template_key"],
            "tax_kind": record["tax_kind"],
            "version_no": record["version_no"],
            "name": record["name"],
            "effective_from": record["effective_from"],
            "total_line_code": record["total_line_code"],
            "lines": record["lines"],
            "citation": record["citation"],
        }
    )


def _basis_fingerprint(record: dict) -> str:
    return fingerprint(
        {
            "book_id": record["book_id"],
            "tax_kind": record["tax_kind"],
            "version_no": record["version_no"],
            "name": record["name"],
            "filing_cycle": record["filing_cycle"],
            "template_id": record["template_id"],
            "template_key": record["template_key"],
            "template_version_no": record["template_version_no"],
            "template_fingerprint": record["template_fingerprint"],
            "policy_refs": record["policy_refs"],
            "applicable_from": record["applicable_from"],
            "reason": record["reason"],
        }
    )


def _return_fingerprint(record: dict) -> str:
    return fingerprint(
        {
            "book_id": record["book_id"],
            "period": record["period"],
            "tax_kind": record["tax_kind"],
            "version_no": record["version_no"],
            "profile_id": record["profile_id"],
            "workpaper_id": record["workpaper_id"],
            "workpaper_version": record["workpaper_version"],
            "workpaper_source_digest": record["workpaper_source_digest"],
            "basis_version_id": record["basis_version_id"],
            "basis_version_no": record["basis_version_no"],
            "basis_fingerprint": record["basis_fingerprint"],
            "template_id": record["template_id"],
            "template_key": record["template_key"],
            "template_version_no": record["template_version_no"],
            "template_fingerprint": record["template_fingerprint"],
            "policy_refs": record["policy_refs"],
            "lines": record["lines"],
            "line_count": record["line_count"],
            "total_line_code": record["total_line_code"],
            "total_cents": record["total_cents"],
        }
    )


def _variance_fingerprint(record: dict) -> str:
    return fingerprint(
        {
            "book_id": record["book_id"],
            "period": record["period"],
            "tax_kind": record["tax_kind"],
            "version_no": record["version_no"],
            "return_id": record["return_id"],
            "return_version_no": record["return_version_no"],
            "return_fingerprint": record["return_fingerprint"],
            "current_workpaper_id": record["current_workpaper_id"],
            "current_workpaper_version": record["current_workpaper_version"],
            "current_workpaper_source_digest": record["current_workpaper_source_digest"],
            "current_basis_id": record["current_basis_id"],
            "current_basis_version_no": record["current_basis_version_no"],
            "current_template_id": record["current_template_id"],
            "lines": record["lines"],
            "differences": record["differences"],
            "receipts_sha256": record["receipts_sha256"],
        }
    )


def _diff(code, message, return_value=None, current_value=None):
    if code not in VARIANCE_CODE_SET:
        raise AccountingError("差异类型不在已登记清单中", 500)
    return {
        "code": code,
        "severity": "blocking",
        "message": message,
        "return_value": return_value,
        "current_value": current_value,
    }


def _parse_json(value, fallback):
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return fallback
    return parsed


class TaxWorkbenchService:
    def __init__(self, db, workpapers=None):
        self.db = db
        self.access = AccessControl()
        self.workpapers = workpapers or TaxWorkpaperService(db)

    # ---- common ---------------------------------------------------------
    def _scope(self, actor, book_id, capability):
        with self.db.transaction(actor=actor) as conn:
            return self.access.book(conn, actor, book_id, capability)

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

    def _guard_period(self, conn, book, period):
        if period != book["period"]:
            raise AccountingError("申报表期间必须与当前账套月份一致，跨期处理请交人工核验", 409)
        if book["period_status"] != "open":
            raise AccountingError("该账套当前期间已关闭，不能在关闭期间办理申报表", 409)
        locked = conn.execute(
            "SELECT 1 FROM internal_period_locks WHERE book_id=? AND period=?",
            (book["id"], period),
        ).fetchone()
        if locked:
            raise AccountingError("该期间已被内部关账锁定，不能办理申报表", 409)

    # ---- catalog / overview ---------------------------------------------
    def catalog(self, actor, book_id):
        self._scope(actor, book_id, "read")
        return {**catalog(), "suggested_templates": CATALOG_TEMPLATES}

    def overview(self, actor, book_id, period_value=None):
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            period = _period(period_value) if period_value else book["period"]
            company_id = book["company_id"]
            template_count = conn.execute(
                "SELECT COUNT(*) AS n FROM tax_return_templates WHERE firm_id=? AND company_id=?",
                (actor.firm_id, company_id),
            ).fetchone()["n"]
            active_rows = conn.execute(
                "SELECT * FROM tax_basis_versions WHERE book_id=? AND firm_id=? AND company_id=? "
                "AND status='active' ORDER BY tax_kind, version_no DESC",
                (book["id"], actor.firm_id, company_id),
            ).fetchall()
            latest_returns = []
            for kind in ("vat", "surtax"):
                row = conn.execute(
                    "SELECT * FROM tax_return_runs WHERE book_id=? AND period=? AND tax_kind=? "
                    "ORDER BY version_no DESC LIMIT 1",
                    (book["id"], period, kind),
                ).fetchone()
                if row:
                    latest_returns.append(self._present_return(row))
            receipt_count = conn.execute(
                "SELECT COUNT(*) AS n FROM tax_filing_receipts WHERE book_id=? AND period=?",
                (book["id"], period),
            ).fetchone()["n"]
            variance_count = conn.execute(
                "SELECT COUNT(*) AS n FROM tax_variance_runs WHERE book_id=? AND period=?",
                (book["id"], period),
            ).fetchone()["n"]
        return {
            "book_id": book["id"],
            "company_id": company_id,
            "period": period,
            "template_count": int(template_count),
            "active_bases": [self._present_basis(row) for row in active_rows],
            "latest_returns": latest_returns,
            "receipt_count": int(receipt_count),
            "variance_count": int(variance_count),
            "boundary": dict(BOUNDARY),
        }

    # ---- templates ------------------------------------------------------
    def create_template(self, actor, payload):
        data = _validated_template(payload)
        book = self._scope(actor, payload["book_id"], "manage")
        with self.db.transaction(
            write=True, actor=actor, company_id=book["company_id"], write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, payload["book_id"], "manage")
            history = conn.execute(
                "SELECT * FROM tax_return_templates WHERE company_id=? AND template_key=? "
                "ORDER BY version_no DESC",
                (book["company_id"], data["template_key"]),
            ).fetchall()
            version_no = 1
            if history:
                last = history[0]
                version_no = int(last["version_no"]) + 1
                if data["effective_from"] <= last["effective_from"]:
                    raise AccountingError("新模板版本的生效月份必须晚于上一版本生效月份", 422)
                closing = _previous_month(data["effective_from"])
                if last["effective_to"] is None or closing > last["effective_to"]:
                    changed = conn.execute(
                        "UPDATE tax_return_templates SET effective_to=? WHERE id=? AND company_id=?",
                        (closing, last["id"], book["company_id"]),
                    ).rowcount
                    if changed != 1:
                        raise AccountingError("模板版本状态已变化，请刷新后重试", 409)
            template_id = str(uuid4())
            record = {**data, "version_no": version_no}
            digest = _template_fingerprint(record)
            conn.execute(
                "INSERT INTO tax_return_templates(id,firm_id,company_id,template_key,tax_kind,"
                "version_no,name,effective_from,effective_to,total_line_code,lines_json,citation,"
                "reason,fingerprint,created_by,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    template_id,
                    actor.firm_id,
                    book["company_id"],
                    data["template_key"],
                    data["tax_kind"],
                    version_no,
                    data["name"],
                    data["effective_from"],
                    None,
                    data["total_line_code"],
                    _encode(data["lines"]),
                    data["citation"],
                    data["reason"],
                    digest,
                    actor.user_id,
                    now(),
                ),
            )
            self._audit(
                conn,
                actor,
                book,
                "tax.template.create",
                template_id,
                {
                    "template_key": data["template_key"],
                    "tax_kind": data["tax_kind"],
                    "version_no": version_no,
                    "effective_from": data["effective_from"],
                    "line_count": len(data["lines"]),
                },
            )
        return {"template": self.get_template(actor, payload["book_id"], template_id)["template"]}

    def list_templates(
        self,
        actor,
        book_id,
        tax_kind=None,
        template_key=None,
        period_value=None,
        effective_only=False,
    ):
        if tax_kind is not None and tax_kind not in TAX_KIND_LABELS:
            raise AccountingError("模板税种只能是 vat 或 surtax", 422)
        as_of = _period(period_value, "查询月份") if period_value else None
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            sql = "SELECT * FROM tax_return_templates WHERE firm_id=? AND company_id=?"
            params = [actor.firm_id, book["company_id"]]
            if tax_kind:
                sql += " AND tax_kind=?"
                params.append(tax_kind)
            if template_key:
                sql += " AND template_key=?"
                params.append(str(template_key).strip())
            if as_of:
                sql += " AND effective_from<=? AND (effective_to IS NULL OR effective_to>=?)"
                params.extend([as_of, as_of])
            rows = conn.execute(
                sql + " ORDER BY tax_kind, template_key, version_no DESC LIMIT 200", params
            ).fetchall()
            items = [self._present_template(row) for row in rows]
        return {"items": items, "as_of": as_of, "boundary": dict(BOUNDARY)}

    def get_template(self, actor, book_id, template_id):
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            row = conn.execute(
                "SELECT * FROM tax_return_templates WHERE id=? AND firm_id=? AND company_id=?",
                (template_id, actor.firm_id, book["company_id"]),
            ).fetchone()
        if not row:
            raise AccountingError("申报表模板不存在或无权访问", 404)
        return {"template": self._present_template(row), "boundary": dict(BOUNDARY)}

    def _present_template(self, row):
        try:
            lines = json.loads(row["lines_json"])
        except (TypeError, ValueError):
            lines = []
        return {
            "id": row["id"],
            "firm_id": row["firm_id"],
            "company_id": row["company_id"],
            "template_key": row["template_key"],
            "tax_kind": row["tax_kind"],
            "tax_kind_label": TAX_KIND_LABELS.get(row["tax_kind"], row["tax_kind"]),
            "version_no": int(row["version_no"]),
            "name": row["name"],
            "effective_from": row["effective_from"],
            "effective_to": row["effective_to"],
            "total_line_code": row["total_line_code"],
            "lines": lines if isinstance(lines, list) else [],
            "citation": row["citation"],
            "reason": row["reason"],
            "fingerprint": row["fingerprint"],
            "created_by": row["created_by"],
            "created_at": row["created_at"],
        }

    # ---- filing basis ---------------------------------------------------
    def create_basis(self, actor, payload):
        if not isinstance(payload, dict):
            raise AccountingError("请求内容不合法", 422)
        book_id = payload.get("book_id")
        if not isinstance(book_id, str) or not book_id.strip():
            raise AccountingError("账套不能为空", 422)
        tax_kind = payload.get("tax_kind")
        if tax_kind not in TAX_KIND_LABELS:
            raise AccountingError("申报口径税种只能是 vat 或 surtax", 422)
        name = _required_text(payload, "name", "口径名称", 2, 100)
        filing_cycle = payload.get("filing_cycle")
        if filing_cycle not in ("monthly", "quarterly"):
            raise AccountingError("申报周期只能是 monthly 或 quarterly", 422)
        template_id = payload.get("template_id")
        if not isinstance(template_id, str) or not template_id.strip():
            raise AccountingError("必须选择申报表模板", 422)
        template_id = template_id.strip()
        applicable_from = _period(payload.get("applicable_from"), "适用起始月份")
        reason = _required_text(payload, "reason", "核定说明", 3, 500)
        raw_refs = payload.get("policy_entry_ids", [])
        if raw_refs is None:
            raw_refs = []
        if not isinstance(raw_refs, list):
            raise AccountingError("政策条目引用需为条目编号列表", 422)
        policy_entry_ids = []
        for item in raw_refs:
            if not isinstance(item, str) or not item.strip():
                raise AccountingError("政策条目引用需为条目编号列表", 422)
            policy_entry_ids.append(item.strip())
        if len(set(policy_entry_ids)) != len(policy_entry_ids):
            raise AccountingError("政策条目引用不能重复", 422)
        if len(policy_entry_ids) > MAX_POLICY_REFS:
            raise AccountingError(f"政策条目引用最多 {MAX_POLICY_REFS} 条", 422)
        book = self._scope(actor, book_id, "manage")
        with self.db.transaction(
            write=True, actor=actor, company_id=book["company_id"], write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, book_id, "manage")
            company_id = book["company_id"]
            template = conn.execute(
                "SELECT * FROM tax_return_templates WHERE id=? AND firm_id=? AND company_id=?",
                (template_id, actor.firm_id, company_id),
            ).fetchone()
            if not template:
                raise AccountingError("申报表模板不存在或无权访问", 404)
            if template["tax_kind"] != tax_kind:
                raise AccountingError("申报口径的税种必须与所选模板的税种一致", 422)
            if not (
                template["effective_from"] <= applicable_from
                and (
                    template["effective_to"] is None or template["effective_to"] >= applicable_from
                )
            ):
                raise AccountingError(
                    "模板在适用起始月份未生效，请选择适用月份覆盖该模板的版本", 422
                )
            refs = []
            for entry_id in policy_entry_ids:
                entry = conn.execute(
                    "SELECT * FROM tax_policy_entries WHERE id=? AND company_id=?",
                    (entry_id, company_id),
                ).fetchone()
                if not entry:
                    raise AccountingError("政策条目不存在或无权访问", 404)
                if not (
                    entry["effective_from"] <= applicable_from
                    and (entry["effective_to"] is None or entry["effective_to"] >= applicable_from)
                ):
                    raise AccountingError(
                        f"政策条目 {entry['code']} 在适用起始月份不生效，不能引用；请勿把过期政策当作现行",
                        422,
                    )
                refs.append(
                    {
                        "entry_id": entry["id"],
                        "kind": entry["kind"],
                        "code": entry["code"],
                        "name": entry["name"],
                        "version_no": int(entry["version_no"]),
                        "rate_bp": int(entry["rate_bp"]),
                        "authority": entry["authority"],
                        "effective_from": entry["effective_from"],
                        "fingerprint": entry["fingerprint"],
                    }
                )
            refs.sort(key=lambda item: (item["kind"], item["code"], item["version_no"]))
            history = conn.execute(
                "SELECT * FROM tax_basis_versions WHERE company_id=? AND tax_kind=? "
                "ORDER BY version_no DESC",
                (company_id, tax_kind),
            ).fetchall()
            version_no = 1
            if history:
                version_no = int(history[0]["version_no"]) + 1
                max_from = max(row["applicable_from"] for row in history)
                if applicable_from <= max_from:
                    raise AccountingError("新口径版本的适用起始月份必须晚于上一版本起始月份", 422)
                active = conn.execute(
                    "SELECT 1 FROM tax_basis_versions WHERE company_id=? AND tax_kind=? "
                    "AND status='active'",
                    (company_id, tax_kind),
                ).fetchone()
                if active:
                    raise AccountingError(
                        "该税种已有生效中的申报口径版本，请先关闭上一版本后再建立新版本", 409
                    )
            basis_id = str(uuid4())
            record = {
                "book_id": book["id"],
                "tax_kind": tax_kind,
                "version_no": version_no,
                "name": name,
                "filing_cycle": filing_cycle,
                "template_id": template["id"],
                "template_key": template["template_key"],
                "template_version_no": int(template["version_no"]),
                "template_fingerprint": template["fingerprint"],
                "policy_refs": refs,
                "applicable_from": applicable_from,
                "reason": reason,
            }
            digest = _basis_fingerprint(record)
            conn.execute(
                "INSERT INTO tax_basis_versions(id,firm_id,company_id,book_id,tax_kind,version_no,"
                "name,filing_cycle,template_id,template_key,template_version_no,template_fingerprint,"
                "policy_refs_json,applicable_from,applicable_to,status,reason,fingerprint,created_by,"
                "created_at,closed_by,closed_at,close_reason) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    basis_id,
                    actor.firm_id,
                    company_id,
                    book["id"],
                    tax_kind,
                    version_no,
                    name,
                    filing_cycle,
                    template["id"],
                    template["template_key"],
                    int(template["version_no"]),
                    template["fingerprint"],
                    _encode(refs),
                    applicable_from,
                    None,
                    "active",
                    reason,
                    digest,
                    actor.user_id,
                    now(),
                    None,
                    None,
                    "",
                ),
            )
            self._audit(
                conn,
                actor,
                book,
                "tax.basis.create",
                basis_id,
                {
                    "tax_kind": tax_kind,
                    "version_no": version_no,
                    "applicable_from": applicable_from,
                    "template_id": template["id"],
                    "template_version_no": int(template["version_no"]),
                    "policy_entry_ids": [item["entry_id"] for item in refs],
                },
            )
        return {"basis": self.get_basis(actor, book_id, basis_id)["basis"]}

    def close_basis(self, actor, basis_id, payload):
        if not isinstance(payload, dict):
            raise AccountingError("请求内容不合法", 422)
        book_id = payload.get("book_id")
        if not isinstance(book_id, str) or not book_id.strip():
            raise AccountingError("账套不能为空", 422)
        effective_to = _period(payload.get("effective_to"), "结束月份")
        reason = _required_text(payload, "reason", "关闭说明", 2, 500)
        book = self._scope(actor, book_id, "manage")
        with self.db.transaction(
            write=True, actor=actor, company_id=book["company_id"], write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, book_id, "manage")
            row = conn.execute(
                "SELECT * FROM tax_basis_versions WHERE id=? AND book_id=? AND firm_id=? AND company_id=?",
                (basis_id, book["id"], actor.firm_id, book["company_id"]),
            ).fetchone()
            if not row:
                raise AccountingError("申报口径版本不存在或无权访问", 404)
            if row["status"] != "active":
                raise AccountingError("只能关闭当前生效中的申报口径版本", 409)
            if effective_to < row["applicable_from"]:
                raise AccountingError("结束月份不能早于生效月份", 422)
            if row["applicable_to"] is not None and effective_to > row["applicable_to"]:
                raise AccountingError("结束月份不能晚于已登记的结束月份", 422)
            later = conn.execute(
                "SELECT 1 FROM tax_return_runs WHERE basis_version_id=? AND period>? LIMIT 1",
                (basis_id, effective_to),
            ).fetchone()
            if later:
                raise AccountingError(
                    "已存在该口径在结束月份之后期间的申报表，结束月份不能早于该期间", 422
                )
            changed = conn.execute(
                "UPDATE tax_basis_versions SET status='closed',applicable_to=?,closed_by=?,"
                "closed_at=?,close_reason=? WHERE id=? AND company_id=? AND status='active'",
                (effective_to, actor.user_id, now(), reason, basis_id, book["company_id"]),
            ).rowcount
            if changed != 1:
                raise AccountingError("申报口径状态已变化，请刷新后重试", 409)
            self._audit(
                conn,
                actor,
                book,
                "tax.basis.close",
                basis_id,
                {
                    "tax_kind": row["tax_kind"],
                    "version_no": int(row["version_no"]),
                    "effective_to": effective_to,
                },
            )
        return {"basis": self.get_basis(actor, book_id, basis_id)["basis"]}

    def list_bases(self, actor, book_id, tax_kind=None, status=None, period_value=None):
        if tax_kind is not None and tax_kind not in TAX_KIND_LABELS:
            raise AccountingError("申报口径税种只能是 vat 或 surtax", 422)
        if status is not None and status not in ("active", "closed"):
            raise AccountingError("申报口径状态只能是 active 或 closed", 422)
        as_of = _period(period_value, "查询月份") if period_value else None
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            sql = "SELECT * FROM tax_basis_versions WHERE book_id=? AND firm_id=? AND company_id=?"
            params = [book["id"], actor.firm_id, book["company_id"]]
            if tax_kind:
                sql += " AND tax_kind=?"
                params.append(tax_kind)
            if status:
                sql += " AND status=?"
                params.append(status)
            if as_of:
                sql += " AND applicable_from<=? AND (applicable_to IS NULL OR applicable_to>=?)"
                params.extend([as_of, as_of])
            rows = conn.execute(
                sql + " ORDER BY tax_kind, version_no DESC LIMIT 200", params
            ).fetchall()
            items = [self._present_basis(row) for row in rows]
        return {"items": items, "as_of": as_of}

    def get_basis(self, actor, book_id, basis_id):
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            row = conn.execute(
                "SELECT * FROM tax_basis_versions WHERE id=? AND book_id=? AND firm_id=? AND company_id=?",
                (basis_id, book["id"], actor.firm_id, book["company_id"]),
            ).fetchone()
        if not row:
            raise AccountingError("申报口径版本不存在或无权访问", 404)
        return {"basis": self._present_basis(row)}

    def _present_basis(self, row):
        refs = _parse_json(row["policy_refs_json"], [])
        return {
            "id": row["id"],
            "firm_id": row["firm_id"],
            "company_id": row["company_id"],
            "book_id": row["book_id"],
            "tax_kind": row["tax_kind"],
            "tax_kind_label": TAX_KIND_LABELS.get(row["tax_kind"], row["tax_kind"]),
            "version_no": int(row["version_no"]),
            "name": row["name"],
            "filing_cycle": row["filing_cycle"],
            "template_id": row["template_id"],
            "template_key": row["template_key"],
            "template_version_no": int(row["template_version_no"]),
            "template_fingerprint": row["template_fingerprint"],
            "policy_refs": refs if isinstance(refs, list) else [],
            "applicable_from": row["applicable_from"],
            "applicable_to": row["applicable_to"],
            "applicable_to_recorded": row["applicable_to"] is not None,
            "status": row["status"],
            "reason": row["reason"],
            "fingerprint": row["fingerprint"],
            "created_by": row["created_by"],
            "created_at": row["created_at"],
            "closed_by": row["closed_by"],
            "closed_at": row["closed_at"],
            "close_reason": row["close_reason"],
        }

    # ---- return drafts --------------------------------------------------
    def generate_return(self, actor, payload):
        if not isinstance(payload, dict):
            raise AccountingError("请求内容不合法", 422)
        book_id = payload.get("book_id")
        if not isinstance(book_id, str) or not book_id.strip():
            raise AccountingError("账套不能为空", 422)
        tax_kind = payload.get("tax_kind")
        if tax_kind not in TAX_KIND_LABELS:
            raise AccountingError("申报表税种只能是 vat 或 surtax", 422)
        reason = _optional_text(payload, "reason", "生成说明", 500)
        book = self._scope(actor, book_id, "edit")
        period_value = (
            _period(payload.get("period"), "申报期间") if payload.get("period") else book["period"]
        )
        with self.db.transaction(
            write=True, actor=actor, company_id=book["company_id"], write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, book_id, "edit")
            company_id = book["company_id"]
            self._guard_period(conn, book, period_value)
            wp = conn.execute(
                "SELECT * FROM tax_workpapers WHERE book_id=? AND period=? ORDER BY version DESC LIMIT 1",
                (book["id"], period_value),
            ).fetchone()
            if not wp:
                raise AccountingError("尚无税务底稿，无法生成申报表；请先生成并复核增值税底稿", 409)
            if wp["status"] != "reviewed":
                raise AccountingError("最新税务底稿尚未完成独立复核，不能生成申报表", 409)
            totals = self._verify_workpaper(wp)
            self.workpapers.assert_current(conn, book, wp)
            basis = conn.execute(
                "SELECT * FROM tax_basis_versions WHERE company_id=? AND tax_kind=? "
                "AND status='active' ORDER BY version_no DESC LIMIT 1",
                (company_id, tax_kind),
            ).fetchone()
            if not basis:
                raise AccountingError(
                    f"未找到{TAX_KIND_LABELS[tax_kind]}生效中的申报口径版本，请先建立申报口径", 409
                )
            if basis["book_id"] != book["id"]:
                raise AccountingError("当前生效的申报口径属于其他账套，请在正确账套下处理", 409)
            if not (
                basis["applicable_from"] <= period_value
                and (basis["applicable_to"] is None or basis["applicable_to"] >= period_value)
            ):
                raise AccountingError("当前生效的申报口径版本不覆盖该申报期间，请先核定口径", 409)
            template = conn.execute(
                "SELECT * FROM tax_return_templates WHERE id=? AND company_id=?",
                (basis["template_id"], company_id),
            ).fetchone()
            if not template:
                raise AccountingError("申报口径绑定的模板不存在，请重新核定申报口径", 409)
            if not (
                template["effective_from"] <= period_value
                and (template["effective_to"] is None or template["effective_to"] >= period_value)
            ):
                raise AccountingError(
                    "申报口径绑定的模板版本在该期间不适用，请先建立新的申报口径版本", 409
                )
            template_lines = _parse_json(template["lines_json"], None)
            if not isinstance(template_lines, list) or not template_lines:
                raise AccountingError("申报表模板行数据损坏，请重新建立模板版本", 409)
            lines = []
            for raw in template_lines:
                source = raw.get("source")
                sign = raw.get("sign")
                if source not in LINE_SOURCES or sign not in (1, -1):
                    raise AccountingError("申报表模板行数据损坏，请重新建立模板版本", 409)
                cents = int(sign) * int(totals[source])
                if abs(cents) > LIMIT_CENTS:
                    raise AccountingError("申报表行金额超出允许范围，请人工核验", 422)
                lines.append(
                    {
                        "code": raw["code"],
                        "label": raw["label"],
                        "source": source,
                        "source_label": LINE_SOURCES[source],
                        "sign": int(sign),
                        "amount_cents": cents,
                        "amount": signed_cents_to_money(cents),
                    }
                )
            total_line = next(
                (line for line in lines if line["code"] == template["total_line_code"]), None
            )
            if total_line is None:
                raise AccountingError("模板合计行缺失，请重新建立模板版本", 409)
            total_cents = total_line["amount_cents"]
            if abs(total_cents) > LIMIT_CENTS:
                raise AccountingError("申报表合计金额超出允许范围，请人工核验", 422)
            version_no = (
                conn.execute(
                    "SELECT MAX(version_no) AS v FROM tax_return_runs WHERE book_id=? AND period=? AND tax_kind=?",
                    (book["id"], period_value, tax_kind),
                ).fetchone()["v"]
                or 0
            ) + 1
            refs = _parse_json(basis["policy_refs_json"], [])
            return_id = str(uuid4())
            record = {
                "book_id": book["id"],
                "period": period_value,
                "tax_kind": tax_kind,
                "version_no": version_no,
                "profile_id": wp["profile_id"],
                "workpaper_id": wp["id"],
                "workpaper_version": int(wp["version"]),
                "workpaper_source_digest": wp["source_digest"],
                "basis_version_id": basis["id"],
                "basis_version_no": int(basis["version_no"]),
                "basis_fingerprint": basis["fingerprint"],
                "template_id": template["id"],
                "template_key": template["template_key"],
                "template_version_no": int(template["version_no"]),
                "template_fingerprint": template["fingerprint"],
                "policy_refs": refs if isinstance(refs, list) else [],
                "lines": lines,
                "line_count": len(lines),
                "total_line_code": template["total_line_code"],
                "total_cents": total_cents,
            }
            digest = _return_fingerprint(record)
            conn.execute(
                "INSERT INTO tax_return_runs(id,firm_id,company_id,book_id,period,tax_kind,"
                "version_no,status,profile_id,workpaper_id,workpaper_version,"
                "workpaper_source_digest,basis_version_id,basis_version_no,basis_fingerprint,"
                "template_id,template_key,template_version_no,template_fingerprint,"
                "policy_refs_json,lines_json,line_count,total_line_code,total_cents,fingerprint,"
                "created_by,created_at,confirmed_by,confirmed_at,confirm_note) "
                "VALUES(?,?,?,?,?,?,?,'draft',?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    return_id,
                    actor.firm_id,
                    company_id,
                    book["id"],
                    period_value,
                    tax_kind,
                    version_no,
                    wp["profile_id"],
                    wp["id"],
                    int(wp["version"]),
                    wp["source_digest"],
                    basis["id"],
                    int(basis["version_no"]),
                    basis["fingerprint"],
                    template["id"],
                    template["template_key"],
                    int(template["version_no"]),
                    template["fingerprint"],
                    _encode(record["policy_refs"]),
                    _encode(lines),
                    len(lines),
                    template["total_line_code"],
                    total_cents,
                    digest,
                    actor.user_id,
                    now(),
                    None,
                    None,
                    "",
                ),
            )
            self._audit(
                conn,
                actor,
                book,
                "tax.return.generate",
                return_id,
                {
                    "period": period_value,
                    "tax_kind": tax_kind,
                    "version_no": version_no,
                    "workpaper_id": wp["id"],
                    "workpaper_version": int(wp["version"]),
                    "basis_version_no": int(basis["version_no"]),
                    "template_version_no": int(template["version_no"]),
                    "total_cents": total_cents,
                    "reason": reason,
                },
            )
        return {
            "return": self.get_return(actor, book_id, return_id)["return"],
            "boundary": dict(BOUNDARY),
        }

    def confirm_return(self, actor, return_id, payload):
        if not isinstance(payload, dict):
            raise AccountingError("请求内容不合法", 422)
        book_id = payload.get("book_id")
        if not isinstance(book_id, str) or not book_id.strip():
            raise AccountingError("账套不能为空", 422)
        expected_version = payload.get("expected_version")
        if type(expected_version) is not int or expected_version < 1:
            raise AccountingError("必须提供正整数申报表版本", 422)
        if payload.get("confirmed") is not True:
            raise AccountingError(
                "必须显式 confirmed=true 确认申报表已由独立复核人核对；系统不代申报、不自动确认",
                422,
            )
        note = _optional_text(payload, "note", "确认说明", 500)
        book = self._scope(actor, book_id, "review")
        with self.db.transaction(
            write=True, actor=actor, company_id=book["company_id"], write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, book_id, "review")
            row = conn.execute(
                "SELECT * FROM tax_return_runs WHERE id=? AND book_id=? AND firm_id=? AND company_id=?",
                (return_id, book["id"], actor.firm_id, book["company_id"]),
            ).fetchone()
            if not row:
                raise AccountingError("申报表不存在或无权访问", 404)
            self._guard_period(conn, book, row["period"])
            if row["status"] != "draft":
                raise AccountingError("申报表已确认或状态已变化，请刷新后重试", 409)
            if int(row["version_no"]) != expected_version:
                raise AccountingError("申报表已被更新，请刷新后重试", 409)
            if row["created_by"] == actor.user_id:
                raise AccountingError("制单人不能确认自己生成的申报表", 403)
            self._verify_return(row)
            self._assert_return_basis_current(conn, book, row)
            changed = conn.execute(
                "UPDATE tax_return_runs SET status='confirmed',confirmed_by=?,confirmed_at=?,"
                "confirm_note=? WHERE id=? AND book_id=? AND version_no=? AND status='draft'",
                (actor.user_id, now(), note, return_id, book["id"], expected_version),
            ).rowcount
            if changed != 1:
                raise AccountingError("申报表状态已变化，请刷新后重试", 409)
            self._audit(
                conn,
                actor,
                book,
                "tax.return.confirm",
                return_id,
                {
                    "period": row["period"],
                    "tax_kind": row["tax_kind"],
                    "version_no": int(row["version_no"]),
                    "note": note,
                    "filing_status": "not_filed",
                },
            )
        return {
            "return": self.get_return(actor, book_id, return_id)["return"],
            "boundary": dict(BOUNDARY),
        }

    def list_returns(self, actor, book_id, period_value=None, tax_kind=None, status=None):
        if tax_kind is not None and tax_kind not in TAX_KIND_LABELS:
            raise AccountingError("申报表税种只能是 vat 或 surtax", 422)
        if status is not None and status not in ("draft", "confirmed"):
            raise AccountingError("申报表状态只能是 draft 或 confirmed", 422)
        as_of = _period(period_value, "查询期间") if period_value else None
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            sql = "SELECT * FROM tax_return_runs WHERE book_id=? AND firm_id=? AND company_id=?"
            params = [book["id"], actor.firm_id, book["company_id"]]
            if as_of:
                sql += " AND period=?"
                params.append(as_of)
            if tax_kind:
                sql += " AND tax_kind=?"
                params.append(tax_kind)
            if status:
                sql += " AND status=?"
                params.append(status)
            rows = conn.execute(
                sql + " ORDER BY period DESC, tax_kind, version_no DESC LIMIT 200", params
            ).fetchall()
            items = [self._present_return(row) for row in rows]
        return {"items": items, "as_of": as_of}

    def get_return(self, actor, book_id, return_id):
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            row = conn.execute(
                "SELECT * FROM tax_return_runs WHERE id=? AND book_id=? AND firm_id=? AND company_id=?",
                (return_id, book["id"], actor.firm_id, book["company_id"]),
            ).fetchone()
        if not row:
            raise AccountingError("申报表不存在或无权访问", 404)
        self._verify_return(row)
        return {"return": self._present_return(row), "boundary": dict(BOUNDARY)}

    def _verify_return(self, row):
        lines = _parse_json(row["lines_json"], None)
        refs = _parse_json(row["policy_refs_json"], None)
        if (
            not isinstance(lines, list)
            or not isinstance(refs, list)
            or len(lines) != int(row["line_count"])
        ):
            raise AccountingError("申报表内容损坏，请重新生成", 409)
        record = {
            "book_id": row["book_id"],
            "period": row["period"],
            "tax_kind": row["tax_kind"],
            "version_no": int(row["version_no"]),
            "profile_id": row["profile_id"],
            "workpaper_id": row["workpaper_id"],
            "workpaper_version": int(row["workpaper_version"]),
            "workpaper_source_digest": row["workpaper_source_digest"],
            "basis_version_id": row["basis_version_id"],
            "basis_version_no": int(row["basis_version_no"]),
            "basis_fingerprint": row["basis_fingerprint"],
            "template_id": row["template_id"],
            "template_key": row["template_key"],
            "template_version_no": int(row["template_version_no"]),
            "template_fingerprint": row["template_fingerprint"],
            "policy_refs": refs,
            "lines": lines,
            "line_count": int(row["line_count"]),
            "total_line_code": row["total_line_code"],
            "total_cents": int(row["total_cents"]),
        }
        if _return_fingerprint(record) != row["fingerprint"]:
            raise AccountingError("申报表内容与指纹不一致，请重新生成", 409)
        total_line = next(
            (
                line
                for line in lines
                if isinstance(line, dict) and line.get("code") == row["total_line_code"]
            ),
            None,
        )
        if not isinstance(total_line, dict) or total_line.get("amount_cents") != int(
            row["total_cents"]
        ):
            raise AccountingError("申报表合计行与合计数不一致，请重新生成", 409)
        return lines, refs

    def _assert_return_basis_current(self, conn, book, row):
        wp = conn.execute(
            "SELECT * FROM tax_workpapers WHERE id=? AND book_id=?",
            (row["workpaper_id"], book["id"]),
        ).fetchone()
        if (
            not wp
            or wp["status"] != "reviewed"
            or int(wp["version"]) != int(row["workpaper_version"])
            or wp["source_digest"] != row["workpaper_source_digest"]
            or wp["profile_id"] != row["profile_id"]
        ):
            raise AccountingError("申报表绑定的底稿已变化，请重新生成申报表", 409)
        latest = conn.execute(
            "SELECT MAX(version) AS v FROM tax_workpapers WHERE book_id=? AND period=?",
            (book["id"], row["period"]),
        ).fetchone()
        if latest is None or int(latest["v"] or 0) != int(row["workpaper_version"]):
            raise AccountingError("已有更新的税务底稿版本，请重新生成申报表", 409)
        self._verify_workpaper(wp)
        self.workpapers.assert_current(conn, book, wp)
        basis = conn.execute(
            "SELECT * FROM tax_basis_versions WHERE id=? AND company_id=?",
            (row["basis_version_id"], book["company_id"]),
        ).fetchone()
        if (
            not basis
            or int(basis["version_no"]) != int(row["basis_version_no"])
            or basis["fingerprint"] != row["basis_fingerprint"]
            or not (
                basis["applicable_from"] <= row["period"]
                and (basis["applicable_to"] is None or basis["applicable_to"] >= row["period"])
            )
        ):
            raise AccountingError("申报口径版本已变化或不再适用，请重新生成申报表", 409)
        template = conn.execute(
            "SELECT * FROM tax_return_templates WHERE id=? AND company_id=?",
            (row["template_id"], book["company_id"]),
        ).fetchone()
        if (
            not template
            or int(template["version_no"]) != int(row["template_version_no"])
            or template["fingerprint"] != row["template_fingerprint"]
            or not (
                template["effective_from"] <= row["period"]
                and (template["effective_to"] is None or template["effective_to"] >= row["period"])
            )
        ):
            raise AccountingError("申报表模板版本已变化或不再适用，请重新生成申报表", 409)

    def _present_return(self, row):
        lines = _parse_json(row["lines_json"], [])
        refs = _parse_json(row["policy_refs_json"], [])
        return {
            "id": row["id"],
            "firm_id": row["firm_id"],
            "company_id": row["company_id"],
            "book_id": row["book_id"],
            "period": row["period"],
            "tax_kind": row["tax_kind"],
            "tax_kind_label": TAX_KIND_LABELS.get(row["tax_kind"], row["tax_kind"]),
            "version_no": int(row["version_no"]),
            "status": row["status"],
            "profile_id": row["profile_id"],
            "workpaper_id": row["workpaper_id"],
            "workpaper_version": int(row["workpaper_version"]),
            "workpaper_source_digest": row["workpaper_source_digest"],
            "basis_version_id": row["basis_version_id"],
            "basis_version_no": int(row["basis_version_no"]),
            "basis_fingerprint": row["basis_fingerprint"],
            "template_id": row["template_id"],
            "template_key": row["template_key"],
            "template_version_no": int(row["template_version_no"]),
            "template_fingerprint": row["template_fingerprint"],
            "policy_refs": refs if isinstance(refs, list) else [],
            "lines": lines if isinstance(lines, list) else [],
            "line_count": int(row["line_count"]),
            "total_line_code": row["total_line_code"],
            "total_cents": int(row["total_cents"]),
            "total": signed_cents_to_money(row["total_cents"]),
            "fingerprint": row["fingerprint"],
            "created_by": row["created_by"],
            "created_at": row["created_at"],
            "confirmed_by": row["confirmed_by"],
            "confirmed_at": row["confirmed_at"],
            "confirm_note": row["confirm_note"],
            "confirmed": row["status"] == "confirmed",
            "filing_status": "not_filed",
        }

    # ---- receipts -------------------------------------------------------
    def register_receipt(self, actor, payload):
        if not isinstance(payload, dict):
            raise AccountingError("请求内容不合法", 422)
        book_id = payload.get("book_id")
        if not isinstance(book_id, str) or not book_id.strip():
            raise AccountingError("账套不能为空", 422)
        return_id = payload.get("return_id")
        if not isinstance(return_id, str) or not return_id.strip():
            raise AccountingError("必须关联申报表", 422)
        receipt_type = payload.get("receipt_type")
        if receipt_type not in RECEIPT_TYPES:
            raise AccountingError("回执类型只能是 filing 或 payment", 422)
        external_ref = _required_text(payload, "external_ref", "回执编号", 3, 100)
        occurred_at = _date(payload.get("occurred_at"))
        amount_cents = _money(payload.get("amount"), "回执金额")
        note = _optional_text(payload, "note", "备注", 300)
        if payload.get("confirmed") is not True:
            raise AccountingError(
                "登记外部回执必须显式 confirmed=true 确认由人工取得并录入；系统不代申报、不自动生成回执",
                422,
            )
        book = self._scope(actor, book_id, "edit")
        with self.db.transaction(
            write=True, actor=actor, company_id=book["company_id"], write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, book_id, "edit")
            ret = conn.execute(
                "SELECT * FROM tax_return_runs WHERE id=? AND book_id=? AND firm_id=? AND company_id=?",
                (return_id, book["id"], actor.firm_id, book["company_id"]),
            ).fetchone()
            if not ret:
                raise AccountingError("申报表不存在或无权访问", 404)
            if ret["status"] != "confirmed":
                raise AccountingError("只能为已确认的申报表登记申报或缴款回执", 409)
            self._verify_return(ret)
            duplicate = conn.execute(
                "SELECT 1 FROM tax_filing_receipts WHERE return_id=? AND receipt_type=? AND external_ref=?",
                (return_id, receipt_type, external_ref),
            ).fetchone()
            if duplicate:
                raise AccountingError("同一申报表已登记相同类型与编号的回执，请勿重复登记", 409)
            receipt_id = str(uuid4())
            conn.execute(
                "INSERT INTO tax_filing_receipts(id,firm_id,company_id,book_id,return_id,period,"
                "tax_kind,return_version_no,return_fingerprint,receipt_type,external_ref,"
                "occurred_at,amount_cents,note,source,import_batch_id,created_by,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    receipt_id,
                    actor.firm_id,
                    book["company_id"],
                    book["id"],
                    return_id,
                    ret["period"],
                    ret["tax_kind"],
                    int(ret["version_no"]),
                    ret["fingerprint"],
                    receipt_type,
                    external_ref,
                    occurred_at,
                    amount_cents,
                    note,
                    "manual",
                    None,
                    actor.user_id,
                    now(),
                ),
            )
            self._audit(
                conn,
                actor,
                book,
                "tax.receipt.register",
                receipt_id,
                {
                    "return_id": return_id,
                    "receipt_type": receipt_type,
                    "external_ref": external_ref,
                    "occurred_at": occurred_at,
                    "amount_cents": amount_cents,
                    "source": "manual",
                },
            )
            row = conn.execute(
                "SELECT * FROM tax_filing_receipts WHERE id=?", (receipt_id,)
            ).fetchone()
        return {"receipt": self._present_receipt(row)}

    def import_receipts(self, actor, payload):
        if not isinstance(payload, dict):
            raise AccountingError("请求内容不合法", 422)
        book_id = payload.get("book_id")
        if not isinstance(book_id, str) or not book_id.strip():
            raise AccountingError("账套不能为空", 422)
        filename = _required_text(payload, "filename", "文件名", 1, 200)
        content = payload.get("content")
        if not isinstance(content, str) or not content:
            raise AccountingError("导入内容不能为空", 422)
        if len(content.encode("utf-8")) > MAX_CSV_BYTES:
            raise AccountingError("导入文件不能超过 500KB", 422)
        idempotency_key = _required_text(payload, "idempotency_key", "幂等键", 8, 120)
        if payload.get("confirmed") is not True:
            raise AccountingError(
                "导入外部回执必须显式 confirmed=true 确认由人工取得并录入；系统不代申报、不自动生成回执",
                422,
            )
        file_sha256 = hashlib.sha256(content.encode("utf-8")).hexdigest()
        book = self._scope(actor, book_id, "edit")
        with self.db.transaction(
            write=True, actor=actor, company_id=book["company_id"], write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, book_id, "edit")
            existing = conn.execute(
                "SELECT * FROM tax_receipt_import_batches WHERE book_id=? AND idempotency_key=?",
                (book["id"], idempotency_key),
            ).fetchone()
            if existing:
                if existing["file_sha256"] != file_sha256:
                    raise AccountingError("幂等键已被其他导入内容使用，请更换幂等键", 409)
                return {"batch": self._present_batch(existing, replayed=True)}
            text = content.lstrip("\ufeff")
            reader = csv.reader(io.StringIO(text))
            header = next(reader, None)
            if header is None:
                raise AccountingError(
                    "导入文件为空，表头必须为 " + ",".join(RECEIPT_CSV_COLUMNS), 422
                )
            header = [str(cell).strip() for cell in header]
            if header != RECEIPT_CSV_COLUMNS:
                raise AccountingError("导入文件表头必须为 " + ",".join(RECEIPT_CSV_COLUMNS), 422)
            data_rows = []
            for raw in reader:
                if not raw or all(not str(cell).strip() for cell in raw):
                    continue
                data_rows.append(raw)
            if not data_rows:
                raise AccountingError("导入文件没有数据行", 422)
            if len(data_rows) > MAX_IMPORT_ROWS:
                raise AccountingError(f"单次导入最多 {MAX_IMPORT_ROWS} 行", 422)
            inserted: list[tuple] = []
            errors: list[dict] = []
            seen_keys: set[tuple[str, str, str]] = set()
            for index, raw in enumerate(data_rows, start=2):
                if len(raw) != len(RECEIPT_CSV_COLUMNS):
                    errors.append({"row": index, "error": "列数与表头不一致"})
                    continue
                cells = [str(cell).strip() for cell in raw]
                return_id, receipt_type, external_ref, occurred_at, amount, note = cells
                row_error = None
                if receipt_type not in RECEIPT_TYPES:
                    row_error = "回执类型只能是 filing 或 payment"
                elif not 3 <= len(external_ref) <= 100:
                    row_error = "回执编号需为 3-100 字"
                elif not 2 <= len(return_id) <= 100:
                    row_error = "申报表编号不合法"
                else:
                    try:
                        occurred_at = validate_date(occurred_at)
                    except ValueError:
                        row_error = "回执日期必须为有效的 YYYY-MM-DD"
                if row_error is None and len(note) > 300:
                    row_error = "备注不能超过 300 字"
                amount_cents = None
                if row_error is None:
                    try:
                        amount_cents = _money(amount, "回执金额")
                    except AccountingError as exc:
                        row_error = exc.detail
                if row_error is None:
                    key = (return_id, receipt_type, external_ref)
                    if key in seen_keys:
                        row_error = "导入文件内回执重复（申报表+类型+编号）"
                    else:
                        seen_keys.add(key)
                ret = None
                if row_error is None:
                    ret = conn.execute(
                        "SELECT * FROM tax_return_runs WHERE id=? AND book_id=? AND firm_id=? AND company_id=?",
                        (return_id, book["id"], actor.firm_id, book["company_id"]),
                    ).fetchone()
                    if not ret:
                        row_error = "申报表不存在或无权访问"
                    elif ret["status"] != "confirmed":
                        row_error = "只能为已确认的申报表登记回执"
                    else:
                        try:
                            self._verify_return(ret)
                        except AccountingError:
                            row_error = "申报表内容校验失败，请重新生成后再登记"
                if (
                    row_error is None
                    and conn.execute(
                        "SELECT 1 FROM tax_filing_receipts WHERE return_id=? AND receipt_type=? AND external_ref=?",
                        (return_id, receipt_type, external_ref),
                    ).fetchone()
                ):
                    row_error = "同一申报表已登记相同类型与编号的回执"
                if row_error is not None:
                    errors.append({"row": index, "error": row_error})
                    continue
                receipt_id = str(uuid4())
                inserted.append(
                    (
                        receipt_id,
                        actor.firm_id,
                        book["company_id"],
                        book["id"],
                        return_id,
                        ret["period"],
                        ret["tax_kind"],
                        int(ret["version_no"]),
                        ret["fingerprint"],
                        receipt_type,
                        external_ref,
                        occurred_at,
                        amount_cents,
                        note,
                        "import",
                        actor.user_id,
                        now(),
                    )
                )
            batch_id = str(uuid4())
            receipt_ids = [item[0] for item in inserted]
            result = {"receipt_ids": receipt_ids, "errors": errors}
            conn.execute(
                "INSERT INTO tax_receipt_import_batches(id,firm_id,company_id,book_id,filename,"
                "file_sha256,idempotency_key,row_count,receipt_count,result_json,created_by,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    batch_id,
                    actor.firm_id,
                    book["company_id"],
                    book["id"],
                    filename,
                    file_sha256,
                    idempotency_key,
                    len(data_rows),
                    len(inserted),
                    _encode(result),
                    actor.user_id,
                    now(),
                ),
            )
            for item in inserted:
                conn.execute(
                    "INSERT INTO tax_filing_receipts(id,firm_id,company_id,book_id,return_id,period,"
                    "tax_kind,return_version_no,return_fingerprint,receipt_type,external_ref,"
                    "occurred_at,amount_cents,note,source,import_batch_id,created_by,created_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        item[0],
                        item[1],
                        item[2],
                        item[3],
                        item[4],
                        item[5],
                        item[6],
                        item[7],
                        item[8],
                        item[9],
                        item[10],
                        item[11],
                        item[12],
                        item[13],
                        "import",
                        batch_id,
                        item[15],
                        item[16],
                    ),
                )
            self._audit(
                conn,
                actor,
                book,
                "tax.receipt.import",
                batch_id,
                {
                    "filename": filename,
                    "file_sha256": file_sha256,
                    "idempotency_key": idempotency_key,
                    "row_count": len(data_rows),
                    "receipt_count": len(inserted),
                    "error_count": len(errors),
                },
            )
            row = conn.execute(
                "SELECT * FROM tax_receipt_import_batches WHERE id=?", (batch_id,)
            ).fetchone()
        return {"batch": self._present_batch(row)}

    def list_receipts(self, actor, book_id, return_id=None, period_value=None, tax_kind=None):
        from ..accounting.staffing_actions import tax_coverage

        if tax_kind is not None and tax_kind not in TAX_KIND_LABELS:
            raise AccountingError("回执税种只能是 vat 或 surtax", 422)
        as_of = _period(period_value, "查询期间") if period_value else None
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            sql = "SELECT * FROM tax_filing_receipts WHERE book_id=? AND firm_id=? AND company_id=?"
            params = [book["id"], actor.firm_id, book["company_id"]]
            if return_id:
                sql += " AND return_id=?"
                params.append(return_id)
            if as_of:
                sql += " AND period=?"
                params.append(as_of)
            if tax_kind:
                sql += " AND tax_kind=?"
                params.append(tax_kind)
            rows = conn.execute(sql + " ORDER BY created_at DESC, id LIMIT 500", params).fetchall()
            items = [self._present_receipt(row) for row in rows]
            coverage = (
                tax_coverage(conn, book, actor) if not (tax_kind or return_id or as_of) else {}
            )
        return {"items": items, "as_of": as_of, **coverage}

    def list_import_batches(self, actor, book_id):
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            rows = conn.execute(
                "SELECT * FROM tax_receipt_import_batches WHERE book_id=? AND firm_id=? AND company_id=? "
                "ORDER BY created_at DESC, id LIMIT 100",
                (book["id"], actor.firm_id, book["company_id"]),
            ).fetchall()
            items = [self._present_batch(row) for row in rows]
        return {"items": items}

    def _present_receipt(self, row):
        return {
            "id": row["id"],
            "firm_id": row["firm_id"],
            "company_id": row["company_id"],
            "book_id": row["book_id"],
            "return_id": row["return_id"],
            "period": row["period"],
            "tax_kind": row["tax_kind"],
            "tax_kind_label": TAX_KIND_LABELS.get(row["tax_kind"], row["tax_kind"]),
            "return_version_no": int(row["return_version_no"]),
            "return_fingerprint": row["return_fingerprint"],
            "receipt_type": row["receipt_type"],
            "receipt_type_label": RECEIPT_TYPES.get(row["receipt_type"], row["receipt_type"]),
            "external_ref": row["external_ref"],
            "occurred_at": row["occurred_at"],
            "amount_cents": int(row["amount_cents"]),
            "amount": cents_to_money(row["amount_cents"]),
            "note": row["note"],
            "source": row["source"],
            "import_batch_id": row["import_batch_id"],
            "created_by": row["created_by"],
            "created_at": row["created_at"],
        }

    def _present_batch(self, row, replayed=False):
        result = _parse_json(row["result_json"], {})
        if not isinstance(result, dict):
            result = {}
        return {
            "id": row["id"],
            "firm_id": row["firm_id"],
            "company_id": row["company_id"],
            "book_id": row["book_id"],
            "filename": row["filename"],
            "file_sha256": row["file_sha256"],
            "idempotency_key": row["idempotency_key"],
            "row_count": int(row["row_count"]),
            "receipt_count": int(row["receipt_count"]),
            "error_count": len(result.get("errors") or []),
            "result": result,
            "created_by": row["created_by"],
            "created_at": row["created_at"],
            "replayed": bool(replayed),
        }

    # ---- variance recompute ---------------------------------------------
    def _verify_workpaper(self, row):
        source = _parse_json(row["source_snapshot_json"], None)
        if (
            not isinstance(source, dict)
            or source.get("schema") != SOURCE_SCHEMA
            or fingerprint(source) != row["source_digest"]
        ):
            raise AccountingError("底稿缺少有效的版本化来源快照，无法复算", 409)
        lines = _parse_json(row["lines_json"], None)
        if not isinstance(lines, list):
            raise AccountingError("底稿明细数据损坏，无法复算", 409)
        return {
            "output_net": int(row["output_net_cents"]),
            "output_tax": int(row["output_tax_cents"]),
            "input_net": int(row["input_net_cents"]),
            "input_tax": int(row["input_tax_cents"]),
            "tax": int(row["tax_cents"]),
            "surtax": int(row["surtax_cents"]),
            "credit_carry": int(row["credit_carry_cents"]),
            "ledger": int(row["ledger_cents"]),
        }

    def recompute_variance(self, actor, payload):
        if not isinstance(payload, dict):
            raise AccountingError("请求内容不合法", 422)
        book_id = payload.get("book_id")
        if not isinstance(book_id, str) or not book_id.strip():
            raise AccountingError("账套不能为空", 422)
        return_id = payload.get("return_id")
        if not isinstance(return_id, str) or not return_id.strip():
            raise AccountingError("必须指定申报表", 422)
        reason = _optional_text(payload, "reason", "复算说明", 500)
        book = self._scope(actor, book_id, "edit")
        with self.db.transaction(
            write=True, actor=actor, company_id=book["company_id"], write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, book_id, "edit")
            company_id = book["company_id"]
            ret = conn.execute(
                "SELECT * FROM tax_return_runs WHERE id=? AND book_id=? AND firm_id=? AND company_id=?",
                (return_id, book["id"], actor.firm_id, company_id),
            ).fetchone()
            if not ret:
                raise AccountingError("申报表不存在或无权访问", 404)
            if ret["status"] != "confirmed":
                raise AccountingError("差异复算只能针对已确认的申报表；草稿请先完成独立确认", 409)
            lines_ret, refs_ret = self._verify_return(ret)
            period_value = ret["period"]
            tax_kind = ret["tax_kind"]
            differences: list[dict] = []

            wp = conn.execute(
                "SELECT * FROM tax_workpapers WHERE book_id=? AND period=? ORDER BY version DESC LIMIT 1",
                (book["id"], period_value),
            ).fetchone()
            wp_valid = False
            wp_totals = None
            if wp is None:
                differences.append(
                    _diff(
                        "workpaper_missing",
                        f"{period_value} 当前没有可用的税务底稿，无法复算申报差异",
                    )
                )
            else:
                try:
                    wp_totals = self._verify_workpaper(wp)
                    wp_valid = True
                except AccountingError as exc:
                    differences.append(_diff("workpaper_snapshot_invalid", exc.detail))
                wp_changed = (
                    int(wp["version"]) != int(ret["workpaper_version"])
                    or wp["source_digest"] != ret["workpaper_source_digest"]
                    or wp["status"] != "reviewed"
                )
                if wp_changed:
                    differences.append(
                        _diff(
                            "workpaper_changed",
                            f"当前底稿 v{int(wp['version'])}（{wp['status']}）与申报表绑定底稿 v{int(ret['workpaper_version'])} 不一致，或底稿不再处于已复核状态",
                            {
                                "workpaper_id": ret["workpaper_id"],
                                "workpaper_version": int(ret["workpaper_version"]),
                                "source_digest": ret["workpaper_source_digest"],
                                "status": "reviewed",
                            },
                            {
                                "workpaper_id": wp["id"],
                                "workpaper_version": int(wp["version"]),
                                "source_digest": wp["source_digest"],
                                "status": wp["status"],
                            },
                        )
                    )
                elif wp_valid and wp["period"] == book["period"]:
                    try:
                        self.workpapers.assert_current(conn, book, wp)
                    except AccountingError as exc:
                        differences.append(
                            _diff("workpaper_stale", f"当前底稿来源已变化：{exc.detail}")
                        )

            basis = conn.execute(
                "SELECT * FROM tax_basis_versions WHERE company_id=? AND tax_kind=? "
                "AND status='active' ORDER BY version_no DESC LIMIT 1",
                (company_id, tax_kind),
            ).fetchone()
            if basis is None:
                differences.append(
                    _diff("basis_missing", f"当前没有生效中的{TAX_KIND_LABELS[tax_kind]}申报口径")
                )
            else:
                basis_current = (
                    int(basis["version_no"]) == int(ret["basis_version_no"])
                    and basis["id"] == ret["basis_version_id"]
                    and basis["fingerprint"] == ret["basis_fingerprint"]
                    and basis["book_id"] == book["id"]
                    and basis["applicable_from"] <= period_value
                    and (basis["applicable_to"] is None or basis["applicable_to"] >= period_value)
                )
                if not basis_current:
                    differences.append(
                        _diff(
                            "basis_changed",
                            f"当前生效口径 v{int(basis['version_no'])} 与申报表绑定口径 v{int(ret['basis_version_no'])} 不一致或不再覆盖该期间",
                            {
                                "basis_version_id": ret["basis_version_id"],
                                "basis_version_no": int(ret["basis_version_no"]),
                                "basis_fingerprint": ret["basis_fingerprint"],
                            },
                            {
                                "basis_version_id": basis["id"],
                                "basis_version_no": int(basis["version_no"]),
                                "basis_fingerprint": basis["fingerprint"],
                            },
                        )
                    )
                else:
                    refs_basis = _parse_json(basis["policy_refs_json"], None)
                    if refs_basis != refs_ret:
                        differences.append(
                            _diff("policy_changed", "口径引用的政策条目与申报表绑定的引用不一致")
                        )
                    elif isinstance(refs_ret, list):
                        for ref in refs_ret:
                            if not isinstance(ref, dict):
                                differences.append(_diff("policy_changed", "政策引用数据损坏"))
                                break
                            entry = conn.execute(
                                "SELECT * FROM tax_policy_entries WHERE id=? AND company_id=?",
                                (ref.get("entry_id"), company_id),
                            ).fetchone()
                            if (
                                entry is None
                                or int(entry["version_no"]) != int(ref.get("version_no", -1))
                                or entry["fingerprint"] != ref.get("fingerprint")
                            ):
                                differences.append(
                                    _diff(
                                        "policy_changed",
                                        f"政策条目 {ref.get('code')} 已被取代或不再存在，请核对口径引用",
                                        ref,
                                        None,
                                    )
                                )
                                break

            current_period_templates = conn.execute(
                "SELECT * FROM tax_return_templates WHERE company_id=? AND tax_kind=? "
                "AND effective_from<=? AND (effective_to IS NULL OR effective_to>=?) "
                "ORDER BY version_no DESC",
                (company_id, tax_kind, period_value, period_value),
            ).fetchall()
            template_eff = current_period_templates[0] if current_period_templates else None
            if template_eff is None:
                differences.append(
                    _diff(
                        "template_not_effective", f"申报期间 {period_value} 没有生效中的申报表模板"
                    )
                )
            else:
                template_same = (
                    template_eff["id"] == ret["template_id"]
                    and int(template_eff["version_no"]) == int(ret["template_version_no"])
                    and template_eff["fingerprint"] == ret["template_fingerprint"]
                )
                if not template_same:
                    differences.append(
                        _diff(
                            "template_changed",
                            f"当前适用模板 v{int(template_eff['version_no'])} 与申报表绑定模板 v{int(ret['template_version_no'])} 不一致",
                            {
                                "template_id": ret["template_id"],
                                "template_key": ret["template_key"],
                                "template_version_no": int(ret["template_version_no"]),
                                "template_fingerprint": ret["template_fingerprint"],
                            },
                            {
                                "template_id": template_eff["id"],
                                "template_key": template_eff["template_key"],
                                "template_version_no": int(template_eff["version_no"]),
                                "template_fingerprint": template_eff["fingerprint"],
                            },
                        )
                    )

            current_lines: list[dict] = []
            current_total: int | None = None
            current_template = template_eff if template_eff is not None else None
            if wp_valid and wp_totals is not None and current_template is not None:
                raw_lines = _parse_json(current_template["lines_json"], None)
                if not isinstance(raw_lines, list) or not raw_lines:
                    differences.append(
                        _diff("template_not_effective", "当前适用模板行数据损坏，无法复算")
                    )
                else:
                    for raw in raw_lines:
                        source = raw.get("source")
                        sign = raw.get("sign")
                        if source not in LINE_SOURCES or sign not in (1, -1):
                            differences.append(
                                _diff("template_not_effective", "当前适用模板行数据损坏，无法复算")
                            )
                            current_lines = []
                            break
                        cents = int(sign) * int(wp_totals[source])
                        current_lines.append(
                            {
                                "code": raw["code"],
                                "label": raw["label"],
                                "source": source,
                                "sign": int(sign),
                                "amount_cents": cents,
                                "amount": signed_cents_to_money(cents),
                            }
                        )
                    else:
                        total_line = next(
                            (
                                line
                                for line in current_lines
                                if line["code"] == current_template["total_line_code"]
                            ),
                            None,
                        )
                        if total_line is None:
                            differences.append(
                                _diff("template_not_effective", "当前适用模板缺少合计行，无法复算")
                            )
                        else:
                            current_total = total_line["amount_cents"]

            if current_lines and current_template is not None:
                ret_by_code = {
                    line.get("code"): line for line in lines_ret if isinstance(line, dict)
                }
                cur_by_code = {line["code"]: line for line in current_lines}
                for current in current_lines:
                    original = ret_by_code.get(current["code"])
                    if original is None:
                        differences.append(
                            _diff(
                                "line_missing_in_return",
                                f"申报表缺少模板行 {current['code']}（{current['label']}）",
                                None,
                                {"code": current["code"], "amount_cents": current["amount_cents"]},
                            )
                        )
                    elif original.get("amount_cents") != current["amount_cents"]:
                        differences.append(
                            _diff(
                                "line_amount_diff",
                                f"第 {current['code']} 行金额与按当前底稿复算金额不一致",
                                {
                                    "code": current["code"],
                                    "amount_cents": original.get("amount_cents"),
                                },
                                {"code": current["code"], "amount_cents": current["amount_cents"]},
                            )
                        )
                for original in lines_ret:
                    if isinstance(original, dict) and original.get("code") not in cur_by_code:
                        differences.append(
                            _diff(
                                "line_missing_in_current",
                                f"申报表存在当前模板之外的行 {original.get('code')}",
                                {
                                    "code": original.get("code"),
                                    "amount_cents": original.get("amount_cents"),
                                },
                                None,
                            )
                        )
                if current_total is not None and current_total != int(ret["total_cents"]):
                    differences.append(
                        _diff(
                            "total_amount_diff",
                            "申报表合计与按当前底稿复算合计不一致",
                            {"total_cents": int(ret["total_cents"])},
                            {"total_cents": current_total},
                        )
                    )

            receipts = conn.execute(
                "SELECT * FROM tax_filing_receipts WHERE return_id=? AND firm_id=? AND company_id=? "
                "ORDER BY created_at, id",
                (ret["id"], actor.firm_id, company_id),
            ).fetchall()
            receipts_digest = fingerprint(
                [
                    {
                        "id": item["id"],
                        "receipt_type": item["receipt_type"],
                        "external_ref": item["external_ref"],
                        "occurred_at": item["occurred_at"],
                        "amount_cents": int(item["amount_cents"]),
                    }
                    for item in receipts
                ]
            )
            filing = [item for item in receipts if item["receipt_type"] == "filing"]
            payments = [item for item in receipts if item["receipt_type"] == "payment"]
            if not filing:
                differences.append(_diff("filing_receipt_missing", "尚未登记申报回执"))
            if int(ret["total_cents"]) > 0:
                if not payments:
                    differences.append(
                        _diff("payment_receipt_missing", "有应纳税额但尚未登记缴款回执")
                    )
                else:
                    paid = sum(int(item["amount_cents"]) for item in payments)
                    if paid != int(ret["total_cents"]):
                        differences.append(
                            _diff(
                                "payment_amount_diff",
                                "缴款回执金额合计与申报表应纳税额不一致",
                                {"total_cents": int(ret["total_cents"])},
                                {"paid_cents": paid},
                            )
                        )
            confirmed_on = str(ret["confirmed_at"] or "")[:10]
            if confirmed_on and any(str(item["occurred_at"]) < confirmed_on for item in receipts):
                differences.append(
                    _diff(
                        "receipt_before_confirmation",
                        f"存在回执日期早于申报表确认日期 {confirmed_on} 的记录，请核对回执时间",
                        {"confirmed_on": confirmed_on},
                        {
                            "occurred_at": [
                                item["occurred_at"]
                                for item in receipts
                                if str(item["occurred_at"]) < confirmed_on
                            ]
                        },
                    )
                )

            version_no = (
                conn.execute(
                    "SELECT MAX(version_no) AS v FROM tax_variance_runs WHERE book_id=? AND period=? AND tax_kind=?",
                    (book["id"], period_value, tax_kind),
                ).fetchone()["v"]
                or 0
            ) + 1
            differences.sort(key=lambda item: item["code"])
            record = {
                "book_id": book["id"],
                "period": period_value,
                "tax_kind": tax_kind,
                "version_no": version_no,
                "return_id": ret["id"],
                "return_version_no": int(ret["version_no"]),
                "return_fingerprint": ret["fingerprint"],
                "current_workpaper_id": wp["id"] if wp is not None else None,
                "current_workpaper_version": int(wp["version"]) if wp is not None else None,
                "current_workpaper_source_digest": wp["source_digest"] if wp is not None else None,
                "current_basis_id": basis["id"] if basis is not None else None,
                "current_basis_version_no": int(basis["version_no"]) if basis is not None else None,
                "current_template_id": template_eff["id"] if template_eff is not None else None,
                "lines": current_lines,
                "differences": differences,
                "receipts_sha256": receipts_digest,
            }
            digest = _variance_fingerprint(record)
            status = "differences" if differences else "clean"
            variance_id = str(uuid4())
            conn.execute(
                "INSERT INTO tax_variance_runs(id,firm_id,company_id,book_id,period,tax_kind,"
                "version_no,return_id,return_version_no,return_fingerprint,current_workpaper_id,"
                "current_workpaper_version,current_workpaper_source_digest,current_basis_id,"
                "current_basis_version_no,current_template_id,receipts_count,receipts_sha256,"
                "lines_json,differences_json,difference_count,blocking_count,status,content_sha256,"
                "created_by,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    variance_id,
                    actor.firm_id,
                    company_id,
                    book["id"],
                    period_value,
                    tax_kind,
                    version_no,
                    ret["id"],
                    int(ret["version_no"]),
                    ret["fingerprint"],
                    record["current_workpaper_id"],
                    record["current_workpaper_version"],
                    record["current_workpaper_source_digest"],
                    record["current_basis_id"],
                    record["current_basis_version_no"],
                    record["current_template_id"],
                    len(receipts),
                    receipts_digest,
                    _encode(current_lines),
                    _encode(differences),
                    len(differences),
                    len(differences),
                    status,
                    digest,
                    actor.user_id,
                    now(),
                ),
            )
            self._audit(
                conn,
                actor,
                book,
                "tax.variance.recompute",
                variance_id,
                {
                    "return_id": ret["id"],
                    "period": period_value,
                    "tax_kind": tax_kind,
                    "version_no": version_no,
                    "difference_count": len(differences),
                    "status": status,
                    "reason": reason,
                },
            )
            row = conn.execute(
                "SELECT * FROM tax_variance_runs WHERE id=?", (variance_id,)
            ).fetchone()
        return {"variance": self._present_variance(row)}

    def list_variances(self, actor, book_id, period_value=None, tax_kind=None, return_id=None):
        if tax_kind is not None and tax_kind not in TAX_KIND_LABELS:
            raise AccountingError("差异税种只能是 vat 或 surtax", 422)
        as_of = _period(period_value, "查询期间") if period_value else None
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            sql = "SELECT * FROM tax_variance_runs WHERE book_id=? AND firm_id=? AND company_id=?"
            params = [book["id"], actor.firm_id, book["company_id"]]
            if as_of:
                sql += " AND period=?"
                params.append(as_of)
            if tax_kind:
                sql += " AND tax_kind=?"
                params.append(tax_kind)
            if return_id:
                sql += " AND return_id=?"
                params.append(return_id)
            rows = conn.execute(
                sql + " ORDER BY period DESC, tax_kind, version_no DESC LIMIT 200", params
            ).fetchall()
            items = [self._present_variance(row) for row in rows]
        return {"items": items, "as_of": as_of}

    def get_variance(self, actor, book_id, variance_id):
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            row = conn.execute(
                "SELECT * FROM tax_variance_runs WHERE id=? AND book_id=? AND firm_id=? AND company_id=?",
                (variance_id, book["id"], actor.firm_id, book["company_id"]),
            ).fetchone()
        if not row:
            raise AccountingError("差异复算记录不存在或无权访问", 404)
        return {"variance": self._present_variance(row)}

    def _present_variance(self, row):
        lines = _parse_json(row["lines_json"], [])
        differences = _parse_json(row["differences_json"], [])
        return {
            "id": row["id"],
            "firm_id": row["firm_id"],
            "company_id": row["company_id"],
            "book_id": row["book_id"],
            "period": row["period"],
            "tax_kind": row["tax_kind"],
            "tax_kind_label": TAX_KIND_LABELS.get(row["tax_kind"], row["tax_kind"]),
            "version_no": int(row["version_no"]),
            "return_id": row["return_id"],
            "return_version_no": int(row["return_version_no"]),
            "return_fingerprint": row["return_fingerprint"],
            "current_workpaper_id": row["current_workpaper_id"],
            "current_workpaper_version": row["current_workpaper_version"],
            "current_workpaper_source_digest": row["current_workpaper_source_digest"],
            "current_basis_id": row["current_basis_id"],
            "current_basis_version_no": row["current_basis_version_no"],
            "current_template_id": row["current_template_id"],
            "receipts_count": int(row["receipts_count"]),
            "receipts_sha256": row["receipts_sha256"],
            "lines": lines if isinstance(lines, list) else [],
            "differences": differences if isinstance(differences, list) else [],
            "difference_count": int(row["difference_count"]),
            "blocking_count": int(row["blocking_count"]),
            "status": row["status"],
            "content_sha256": row["content_sha256"],
            "created_by": row["created_by"],
            "created_at": row["created_at"],
        }

    # ---- OPT08: external tax facts projection & verification ------------
    def get_facts(self, actor, book_id):
        from . import facts

        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read", allow_delegation=False)
            data = facts.project(conn, book, book["period"])
            qualified = book["permissions"]["review"] and facts.roster_verifier(conn, book, actor)
            for kind in data["kinds"].values():
                for row in kind.get("receipts", []):
                    row["can_verify"] = bool(
                        qualified
                        and not row.get("superseded")
                        and actor.user_id not in (row.get("registered_by"), row.get("created_by"))
                    )
            return data

    def verify_receipt(self, actor, payload):
        from . import facts

        return facts.verify_receipt(self, actor, payload)

    def verify_fund(self, actor, payload):
        from . import facts

        return facts.verify_fund(self, actor, payload)

    def fund_source_lines(self, actor, book_id, receipt_id):
        from . import facts

        return facts.fund_source_lines(self, actor, book_id, receipt_id)
