"""E4 versioned tax policy library (company-scoped, effective-dated, cited).

Entries are never deleted and historical versions are retained read-only.  A new
version must take effect strictly later than the previous one; the previous
active version is ended the month before the new version takes effect.  Every
rate is an integer in basis points and every question of applicability is
answered from the recorded effective range, never from the system clock.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

from ..accounting.access import AccessControl
from ..accounting.domain import AccountingError
from ..accounting.invariants import validate_period
from ..accounting.service import fingerprint
from ..assistant import tax_rates
from .models import LIBRARY_BOUNDARY_NOTE

# Reuse the established kind taxonomy and taxpayer labels from the assistant
# rate module so the workbench, assistant and library never drift apart.
KINDS: dict[str, str] = {code: label for code, label, _ in tax_rates.KINDS}
KIND_WORDS: dict[str, tuple[str, ...]] = {
    code: words for code, _, words in tax_rates.KINDS
}
TAXPAYER_LABELS: dict[str, str] = dict(tax_rates.TAXPAYER_LABELS)
TAXPAYER_LABELS["all"] = "全部纳税人"
TAXPAYER_TYPES = ("all", "small_scale", "general")
STATUS_LABELS = {"active": "生效中", "superseded": "已被新版本替代", "retired": "已停用"}
CODE_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{1,39}\Z")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def period(value, label: str = "期间") -> str:
    try:
        return validate_period(value)
    except ValueError as exc:
        raise AccountingError(f"{label}必须为2000至2099年内的有效YYYY-MM月份", 422) from exc


def previous_month(value: str) -> str:
    """Return the calendar month immediately before a validated YYYY-MM period."""
    year, month = int(value[:4]), int(value[5:7])
    if month == 1:
        return f"{year - 1:04d}-12"
    return f"{year:04d}-{month - 1:02d}"


def rate_text(rate_bp: int) -> str:
    """Render basis points as a percentage without floats (300 -> ``3``)."""
    value = Decimal(int(rate_bp)) / Decimal(100)
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def entry_fingerprint(payload: dict) -> str:
    """Deterministic digest of the immutable content of one policy entry."""
    return fingerprint(
        {
            "kind": payload["kind"],
            "code": payload["code"],
            "name": payload["name"],
            "version_no": int(payload["version_no"]),
            "rate_bp": int(payload["rate_bp"]),
            "basis": payload["basis"],
            "authority": payload["authority"],
            "source_ref": payload["source_ref"],
            "taxpayer_type": payload["taxpayer_type"],
            "effective_from": payload["effective_from"],
            "note": payload["note"],
            "reason": payload["reason"],
        }
    )


def cite(row) -> dict:
    """Citation block shown next to every grounded answer."""
    return {
        "entry_id": row["id"],
        "kind": row["kind"],
        "kind_label": KINDS[row["kind"]],
        "code": row["code"],
        "name": row["name"],
        "version_no": int(row["version_no"]),
        "rate_bp": int(row["rate_bp"]),
        "rate_text": rate_text(row["rate_bp"]),
        "taxpayer_type": row["taxpayer_type"],
        "taxpayer_label": TAXPAYER_LABELS[row["taxpayer_type"]],
        "basis": row["basis"],
        "authority": row["authority"],
        "source_ref": row["source_ref"],
        "effective_from": row["effective_from"],
        "effective_to": row["effective_to"],
        "status": row["status"],
        "fingerprint": row["fingerprint"],
    }


def status_at(row, period_value: str | None) -> str | None:
    if not period_value:
        return None
    if period_value < row["effective_from"]:
        return "not_yet"
    if row["effective_to"] is not None and period_value > row["effective_to"]:
        return "expired"
    return "effective"


def present_entry(row, period_value: str | None = None, history: list | None = None) -> dict:
    effective_to = row["effective_to"]
    data = {
        "id": row["id"],
        "firm_id": row["firm_id"],
        "company_id": row["company_id"],
        "kind": row["kind"],
        "kind_label": KINDS[row["kind"]],
        "code": row["code"],
        "name": row["name"],
        "version_no": int(row["version_no"]),
        "rate_bp": int(row["rate_bp"]),
        "rate_text": rate_text(row["rate_bp"]),
        "basis": row["basis"],
        "authority": row["authority"],
        "source_ref": row["source_ref"],
        "taxpayer_type": row["taxpayer_type"],
        "taxpayer_label": TAXPAYER_LABELS[row["taxpayer_type"]],
        "effective_from": row["effective_from"],
        "effective_to": effective_to,
        "effective_period_text": (
            f"{row['effective_from']} 至 {effective_to}" if effective_to else f"{row['effective_from']} 起"
        ),
        "status": row["status"],
        "status_label": STATUS_LABELS[row["status"]],
        "note": row["note"],
        "reason": row["reason"],
        "fingerprint": row["fingerprint"],
        "created_by": row["created_by"],
        "created_at": row["created_at"],
        "ended_by": row["ended_by"],
        "ended_at": row["ended_at"],
        "effective_as_of": status_at(row, period_value),
    }
    if history is not None:
        data["history"] = history
    return data


class TaxPolicyLibraryService:
    def __init__(self, db):
        self.db = db
        self.access = AccessControl()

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
                json.dumps(details, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
                _now(),
            ),
        )

    # ---- query ----------------------------------------------------------
    def list_entries(
        self, actor, book_id, kind=None, code=None, status=None, period_value=None
    ):
        if kind is not None and kind not in KINDS:
            raise AccountingError("政策税种类型不合法", 422)
        if status is not None and status not in STATUS_LABELS:
            raise AccountingError("政策条目状态不合法", 422)
        if code is not None and not code.strip():
            raise AccountingError("条目编码不能为空", 422)
        as_of = period(period_value) if period_value else None
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            sql = "SELECT * FROM tax_policy_entries WHERE company_id=?"
            params = [book["company_id"]]
            if kind:
                sql += " AND kind=?"
                params.append(kind)
            if code:
                sql += " AND code=?"
                params.append(code.strip())
            if status:
                sql += " AND status=?"
                params.append(status)
            rows = conn.execute(
                sql + " ORDER BY kind, code, version_no DESC LIMIT 500", params
            ).fetchall()
            items = [present_entry(row, as_of) for row in rows]
            active_counts: dict[tuple[str, str], int] = {}
            if not status:
                for row in conn.execute(
                    "SELECT kind, code, COUNT(*) AS n FROM tax_policy_entries "
                    "WHERE company_id=? AND status='active' GROUP BY kind, code",
                    (book["company_id"],),
                ).fetchall():
                    active_counts[(row["kind"], row["code"])] = int(row["n"])
        return {
            "as_of": as_of,
            "items": items,
            "kinds": [{"kind": key, "label": label} for key, label in KINDS.items()],
            "taxpayer_types": [
                {"value": key, "label": TAXPAYER_LABELS[key]} for key in TAXPAYER_TYPES
            ],
            "counts": {"entries": len(items), "active_groups": len(active_counts)},
            "boundary": LIBRARY_BOUNDARY_NOTE,
        }

    def get_entry(self, actor, book_id, entry_id):
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            row = conn.execute(
                "SELECT * FROM tax_policy_entries WHERE id=? AND company_id=?",
                (entry_id, book["company_id"]),
            ).fetchone()
            if not row:
                raise AccountingError("政策条目不存在或无权访问", 404)
            history_rows = conn.execute(
                "SELECT * FROM tax_policy_entries WHERE company_id=? AND kind=? AND code=? "
                "ORDER BY version_no DESC",
                (book["company_id"], row["kind"], row["code"]),
            ).fetchall()
        history = [
            {
                key: item[key]
                for key in (
                    "id",
                    "version_no",
                    "rate_bp",
                    "rate_text",
                    "status",
                    "status_label",
                    "effective_from",
                    "effective_to",
                    "authority",
                    "source_ref",
                    "taxpayer_type",
                    "fingerprint",
                    "created_at",
                    "ended_at",
                )
            }
            for item in (present_entry(other) for other in history_rows)
        ]
        return present_entry(row, history=history)

    def references(self, actor, book_id, entry_id):
        """Where an entry (or the basis versions citing it) is referenced."""
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            row = conn.execute(
                "SELECT * FROM tax_policy_entries WHERE id=? AND company_id=?",
                (entry_id, book["company_id"]),
            ).fetchone()
            if not row:
                raise AccountingError("政策条目不存在或无权访问", 404)
            basis_rows = conn.execute(
                "SELECT * FROM tax_basis_versions WHERE company_id=? ORDER BY tax_kind, version_no DESC",
                (book["company_id"],),
            ).fetchall()
            basis_versions, return_runs = [], []
            for basis in basis_rows:
                try:
                    refs = json.loads(basis["policy_refs_json"] or "[]")
                except (TypeError, ValueError):
                    refs = []
                if not isinstance(refs, list):
                    continue
                if not any(isinstance(ref, dict) and ref.get("entry_id") == entry_id for ref in refs):
                    continue
                basis_versions.append(
                    {
                        "id": basis["id"],
                        "tax_kind": basis["tax_kind"],
                        "tax_kind_label": KINDS.get(basis["tax_kind"], basis["tax_kind"]),
                        "version_no": int(basis["version_no"]),
                        "name": basis["name"],
                        "status": basis["status"],
                        "applicable_from": basis["applicable_from"],
                        "applicable_to": basis["applicable_to"],
                        "fingerprint": basis["fingerprint"],
                    }
                )
                runs = conn.execute(
                    "SELECT * FROM tax_return_runs WHERE basis_version_id=? ORDER BY period DESC, version_no DESC",
                    (basis["id"],),
                ).fetchall()
                for run in runs:
                    return_runs.append(
                        {
                            "id": run["id"],
                            "period": run["period"],
                            "tax_kind": run["tax_kind"],
                            "version_no": int(run["version_no"]),
                            "status": run["status"],
                            "total_cents": int(run["total_cents"]),
                            "basis_version_no": int(run["basis_version_no"]),
                            "created_at": run["created_at"],
                        }
                    )
            like = f"%{entry_id}%"
            audit_rows = conn.execute(
                "SELECT action, object_id, details, created_at FROM audit_events "
                "WHERE firm_id=? AND action='tax.policy.qa' AND details LIKE ? "
                "ORDER BY created_at DESC LIMIT 200",
                (actor.firm_id, like),
            ).fetchall()
        qa_events = []
        for item in audit_rows:
            try:
                details = json.loads(item["details"] or "{}")
            except (TypeError, ValueError):
                continue
            if entry_id not in (details.get("citation_ids") or []):
                continue
            qa_events.append(
                {
                    "object_id": item["object_id"],
                    "result_code": details.get("result_code"),
                    "period": details.get("period"),
                    "taxpayer_type": details.get("taxpayer_type"),
                    "kind": details.get("kind"),
                    "created_at": item["created_at"],
                    "question_excerpt": details.get("question_excerpt") or "",
                }
            )
        return {
            "entry": cite(row),
            "basis_versions": basis_versions,
            "return_runs": return_runs,
            "qa_events": qa_events[:100],
            "qa_event_count": len(qa_events),
        }

    # ---- mutation -------------------------------------------------------
    def create_entry(self, actor, payload: dict):
        data = _validated_entry(payload)
        book = self._scope(actor, payload["book_id"], "manage")
        with self.db.transaction(
            write=True, actor=actor, company_id=book["company_id"], write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, payload["book_id"], "manage")
            history = conn.execute(
                "SELECT * FROM tax_policy_entries WHERE company_id=? AND kind=? AND code=? "
                "ORDER BY version_no DESC",
                (book["company_id"], data["kind"], data["code"]),
            ).fetchall()
            version_no = 1
            superseded_id = None
            if history:
                last = history[0]
                version_no = int(last["version_no"]) + 1
                if data["effective_from"] <= last["effective_from"]:
                    raise AccountingError(
                        "新版本生效月份必须晚于上一版本生效月份", 422
                    )
                if last["status"] == "active":
                    closed_at = previous_month(data["effective_from"])
                    if closed_at < last["effective_from"]:
                        raise AccountingError("新版本生效月份必须晚于上一版本生效月份", 422)
                    changed = conn.execute(
                        "UPDATE tax_policy_entries SET status='superseded',effective_to=?,"
                        "ended_by=?,ended_at=? WHERE id=? AND company_id=? AND status='active'",
                        (closed_at, actor.user_id, _now(), last["id"], book["company_id"]),
                    ).rowcount
                    if changed != 1:
                        raise AccountingError("政策条目状态已变化，请刷新后重试", 409)
                    superseded_id = last["id"]
            entry_id = str(uuid4())
            record = {
                **data,
                "version_no": version_no,
            }
            digest = entry_fingerprint(record)
            conn.execute(
                "INSERT INTO tax_policy_entries(id,firm_id,company_id,kind,code,name,version_no,"
                "rate_bp,basis,authority,source_ref,taxpayer_type,effective_from,effective_to,"
                "status,note,reason,fingerprint,created_by,created_at,ended_by,ended_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    entry_id,
                    actor.firm_id,
                    book["company_id"],
                    data["kind"],
                    data["code"],
                    data["name"],
                    version_no,
                    data["rate_bp"],
                    data["basis"],
                    data["authority"],
                    data["source_ref"],
                    data["taxpayer_type"],
                    data["effective_from"],
                    None,
                    "active",
                    data["note"],
                    data["reason"],
                    digest,
                    actor.user_id,
                    _now(),
                    None,
                    None,
                ),
            )
            self._audit(
                conn,
                actor,
                book,
                "tax.policy.entry.create",
                entry_id,
                {
                    "kind": data["kind"],
                    "code": data["code"],
                    "version_no": version_no,
                    "rate_bp": data["rate_bp"],
                    "taxpayer_type": data["taxpayer_type"],
                    "effective_from": data["effective_from"],
                    "superseded_entry_id": superseded_id,
                },
            )
        return self.get_entry(actor, payload["book_id"], entry_id)

    def retire_entry(self, actor, payload: dict, entry_id: str):
        effective_to = period(payload.get("effective_to"), "停用月份")
        reason = str(payload.get("reason") or "").strip()
        if not 3 <= len(reason) <= 500:
            raise AccountingError("停用原因需为 3-500 字", 422)
        book = self._scope(actor, payload["book_id"], "manage")
        with self.db.transaction(
            write=True, actor=actor, company_id=book["company_id"], write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, payload["book_id"], "manage")
            row = conn.execute(
                "SELECT * FROM tax_policy_entries WHERE id=? AND company_id=?",
                (entry_id, book["company_id"]),
            ).fetchone()
            if not row:
                raise AccountingError("政策条目不存在或无权访问", 404)
            if row["status"] != "active":
                raise AccountingError("只能停用当前生效中的政策条目；历史版本保留只读", 409)
            if effective_to < row["effective_from"]:
                raise AccountingError("停用月份不能早于条目生效月份", 422)
            changed = conn.execute(
                "UPDATE tax_policy_entries SET status='retired',effective_to=?,ended_by=?,ended_at=? "
                "WHERE id=? AND company_id=? AND status='active'",
                (effective_to, actor.user_id, _now(), entry_id, book["company_id"]),
            ).rowcount
            if changed != 1:
                raise AccountingError("政策条目状态已变化，请刷新后重试", 409)
            self._audit(
                conn,
                actor,
                book,
                "tax.policy.entry.retire",
                entry_id,
                {
                    "kind": row["kind"],
                    "code": row["code"],
                    "version_no": int(row["version_no"]),
                    "effective_to": effective_to,
                    "reason": reason,
                },
            )
        return self.get_entry(actor, payload["book_id"], entry_id)


def _validated_entry(payload: dict) -> dict:
    kind = payload.get("kind")
    if kind not in KINDS:
        raise AccountingError("政策税种类型不合法", 422)
    code = str(payload.get("code") or "").strip()
    if not CODE_PATTERN.fullmatch(code):
        raise AccountingError("政策条目编码需为 2-40 位字母、数字、下划线、点或短横线", 422)
    name = str(payload.get("name") or "").strip()
    if not 2 <= len(name) <= 100:
        raise AccountingError("政策条目名称需为 2-100 字", 422)
    rate_bp = payload.get("rate_bp")
    if type(rate_bp) is not int or not 0 <= rate_bp <= 100000:
        raise AccountingError("税率必须以万分之一为单位的整数给出（0-100000）", 422)
    basis = str(payload.get("basis") or "").strip()
    if not 2 <= len(basis) <= 200:
        raise AccountingError("计税依据说明需为 2-200 字", 422)
    authority = str(payload.get("authority") or "").strip()
    if not 3 <= len(authority) <= 200:
        raise AccountingError("政策出处（文号/发布机关）需为 3-200 字，且必须是经确认的来源", 422)
    source_ref = str(payload.get("source_ref") or "").strip()
    if len(source_ref) > 100:
        raise AccountingError("来源链接或文件引用不能超过 100 字", 422)
    taxpayer_type = payload.get("taxpayer_type", "all")
    if taxpayer_type not in TAXPAYER_TYPES:
        raise AccountingError("适用纳税人类型只能是 all、small_scale 或 general", 422)
    effective_from = period(payload.get("effective_from"), "生效月份")
    note = str(payload.get("note") or "").strip()
    if len(note) > 500:
        raise AccountingError("备注不能超过 500 字", 422)
    reason = str(payload.get("reason") or "").strip()
    if not 3 <= len(reason) <= 500:
        raise AccountingError("必须说明录入依据与确认过程（3-500 字）", 422)
    return {
        "kind": kind,
        "code": code,
        "name": name,
        "rate_bp": rate_bp,
        "basis": basis,
        "authority": authority,
        "source_ref": source_ref,
        "taxpayer_type": taxpayer_type,
        "effective_from": effective_from,
        "note": note,
        "reason": reason,
    }
