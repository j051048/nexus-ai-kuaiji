"""Review a real L2 suggestion against the independently approved business document.

The append-only trail and the ordinary settings row must both authorize a draft.
A legacy switch alone grants nothing. All mutations share the company transaction.
"""

import hashlib
import json
from uuid import uuid4

from ..accounting.access import AccessControl
from ..accounting.domain import AccountingError
from ..accounting.invariants import money_to_cents
from ..accounting.service import now
from .rules import AUTOMATION_DOCUMENT_TYPES, source_matches


def latest(conn, book_id, kind):
    return conn.execute(
        "SELECT * FROM draft_controls WHERE book_id=? AND kind=? AND state<>'linked' ORDER BY seq DESC LIMIT 1",
        (book_id, kind),
    ).fetchone()


def _record(conn, actor, book, kind, state, *, suggestion=None, doc=None, stamp="", differences=()):
    conn.execute(
        "INSERT INTO draft_controls(id,firm_id,company_id,book_id,kind,seq,state,suggestion_id,"
        "document_id,document_version,rule_stamp,differences,actor_id,created_at) "
        "VALUES(?,?,?,?,?,(SELECT COALESCE(MAX(seq),0)+1 FROM draft_controls WHERE book_id=? AND kind=?),?,?,?,?,?,?,?,?)",
        (
            uuid4().hex,
            actor.firm_id,
            book["company_id"],
            book["id"],
            kind,
            book["id"],
            kind,
            state,
            suggestion,
            doc["id"] if doc else None,
            doc["version"] if doc else None,
            stamp,
            json.dumps(differences),
            actor.user_id,
            now(),
        ),
    )


def _stamp(conn, book, payload, rule_id):
    document = payload.get("document")
    if not document or document["document_date"][:7] != book["period"]:
        return ""
    template = payload.get("template")
    if (
        template
        and not conn.execute(
            "SELECT 1 FROM accrual_mapping_templates WHERE id=? AND book_id=? AND current_version=? AND status='active'",
            (template["id"], book["id"], template["current_version"]),
        ).fetchone()
    ):
        return ""
    mapping = []
    ledger = conn.execute(
        "SELECT ledger_id FROM ledger_periods WHERE book_id=?", (book["id"],)
    ).fetchone()
    for line in document["lines"]:
        code = line["account_code"]
        catalog = conn.execute(
            "SELECT name,auxiliary_requirements FROM accounts WHERE book_id=? AND code=? AND active=1",
            (book["id"], code),
        ).fetchone()
        if not catalog or json.loads(catalog["auxiliary_requirements"]):
            return ""
        formal = None
        if ledger:
            matches = conn.execute(
                "SELECT a.id,v.version,v.auxiliary_requirements FROM ledger_accounts a JOIN ledger_account_versions v "
                "ON v.account_id=a.id AND v.version=a.current_version WHERE a.ledger_id=? AND v.code=? "
                "AND a.status='active' AND v.status='active' AND v.is_leaf=1 AND v.effective_from<=? "
                "AND (v.effective_to IS NULL OR v.effective_to>=?)",
                (ledger["ledger_id"], code, book["period"], book["period"]),
            ).fetchall()
            if len(matches) != 1 or json.loads(matches[0]["auxiliary_requirements"]):
                return ""
            formal = [matches[0]["id"], matches[0]["version"]]
        mapping.append([code, catalog["name"], formal, line["direction"], line.get("payload", {})])
    raw = [
        book["firm_id"],
        book["company_id"],
        book["id"],
        book["period"],
        rule_id,
        document["document_type"],
        template,
        mapping,
    ]
    return hashlib.sha256(json.dumps(raw, sort_keys=True).encode()).hexdigest()


def _verified_source(book, row):
    request = json.loads(row["request_json"])
    return (
        request.get("task_type") == "document_classification"
        and request.get("book_id") == book["id"]
        and request.get("source_ref") == row["source_ref"]
        and source_matches(request, json.loads(row["payload_json"]))
    )


def _sample(conn, book, path):
    if not path or path["state"] not in ("matched", "enabled"):
        return None
    row = conn.execute(
        "SELECT d.id,d.version,d.document_no,d.created_by,d.submitted_by,s.payload_json,s.rule_id,s.source_ref,r.request_json "
        "FROM accounting_documents d JOIN automation_suggestions s ON s.id=? AND s.book_id=d.book_id "
        "JOIN automation_runs r ON r.id=s.run_id AND r.book_id=s.book_id AND r.firm_id=s.firm_id AND r.company_id=s.company_id "
        "WHERE d.id=? AND d.book_id=? AND d.version=? AND d.status='approved' "
        "AND d.reviewed_by<>d.created_by AND d.reviewed_by<>d.submitted_by",
        (path["suggestion_id"], path["document_id"], book["id"], path["document_version"]),
    ).fetchone()
    if (
        not row
        or not _verified_source(book, row)
        or not path["rule_stamp"]
        or path["rule_stamp"] != _stamp(conn, book, json.loads(row["payload_json"]), row["rule_id"])
    ):
        return None
    return row


def describe(conn, actor, book, settings):
    paths = {}
    effective = []
    for kind in AUTOMATION_DOCUMENT_TYPES:
        path = latest(conn, book["id"], kind)
        sample = _sample(conn, book, path)
        state = path["state"] if path else "observing"
        differences = json.loads(path["differences"]) if path else []
        if state in ("matched", "enabled") and not sample:
            state = "stopped"
            differences = ["rule"]
        selected = settings["l3_enabled"] and kind in settings["l3_whitelist"]
        if state == "enabled" and selected:
            effective.append(kind)
        elif state == "enabled":
            state = "disabled"
        paths[kind] = dict(
            state=state,
            differences=differences,
            changed_at=path["created_at"] if path else None,
            sample=sample["document_no"] if sample else None,
            source=sample["source_ref"] if sample else None,
            control_id=path["id"] if path else None,
            can_enable=bool(
                state == "matched"
                and sample
                and book["permissions"]["manage"]
                and book["period_status"] == "open"
                and actor.user_id not in (sample["created_by"], sample["submitted_by"])
            ),
        )
    settings.update(draft_paths=paths, l3_enabled=bool(effective), l3_whitelist=effective)
    settings["effective_levels"]["document_classification"] = "L3" if effective else "L2"
    return settings


def change(conn, actor, book, payload, previous):
    requested = set(payload.l3_whitelist if payload.l3_enabled else [])
    for kind in AUTOMATION_DOCUMENT_TYPES:
        path = latest(conn, book["id"], kind)
        if kind not in requested:
            if path and path["state"] == "enabled":
                _record(conn, actor, book, kind, "disabled")
            continue
        if (
            path
            and path["state"] == "enabled"
            and kind in previous["l3_whitelist"]
            and previous["l3_enabled"]
            and _sample(conn, book, path)
        ):
            continue
        if not path or path["state"] != "matched" or book["period_status"] != "open":
            raise AccountingError("请先完成人工对照和独立复核，暂不能启用自动草稿", 409)
        sample = _sample(conn, book, path)
        if not sample:
            raise AccountingError("对照单据或科目规则已变化，请重新对照", 409)
        if actor.user_id in (sample["created_by"], sample["submitted_by"]):
            raise AccountingError("请由未参与本单制单与提交的管理人员批准", 403)
        if payload.expected_version is None or payload.trial_ids.get(kind) != path["id"]:
            raise AccountingError("对照记录已变化，请刷新后核实样本", 409)
        _record(
            conn,
            actor,
            book,
            kind,
            "enabled",
            suggestion=path["suggestion_id"],
            doc=sample,
            stamp=path["rule_stamp"],
        )


def link(conn, actor, book, suggestion, doc):
    kind = doc["document_type"]
    stamp = _stamp(conn, book, json.loads(suggestion["payload_json"]), suggestion["rule_id"])
    _record(conn, actor, book, kind, "linked", suggestion=suggestion["id"], doc=doc, stamp=stamp)


def compare(conn, actor, book, doc, lines):
    if doc["document_type"] not in AUTOMATION_DOCUMENT_TYPES:
        return
    trial = conn.execute(
        "SELECT t.*,s.payload_json,s.source_ref,s.rule_id,s.level,r.request_json FROM draft_controls t "
        "JOIN automation_suggestions s ON s.id=t.suggestion_id AND s.book_id=t.book_id "
        "JOIN automation_runs r ON r.id=s.run_id AND r.book_id=s.book_id AND r.firm_id=s.firm_id AND r.company_id=s.company_id "
        "WHERE t.book_id=? AND t.document_id=? AND t.state='linked'",
        (book["id"], doc["id"]),
    ).fetchone()
    if not trial:
        return
    payload = json.loads(trial["payload_json"])
    original = payload["document"]
    differences = []
    if doc["status"] != "approved":
        differences.append("rejected")
    if (
        not trial["source_ref"].strip()
        or not _verified_source(book, trial)
        or any(doc[k] != original[k] for k in ("counterparty", "document_date", "document_type"))
    ):
        differences.append("source")
    if not trial["rule_stamp"] or trial["rule_stamp"] != _stamp(
        conn, book, payload, trial["rule_id"]
    ):
        differences.append("rule")
    expected = original["lines"]
    if [money_to_cents(x["amount"]) for x in expected] != [x["amount_cents"] for x in lines]:
        differences.append("amount")
    if [(x["account_code"], x["direction"]) for x in expected] != [
        (x["account_code"], x["direction"]) for x in lines
    ]:
        differences.append("account")
    if [x.get("payload", {}) for x in expected] != [x["payload"] for x in lines]:
        differences.append("aux")
    kind = trial["kind"]
    path = latest(conn, book["id"], kind)
    # An old L3 draft may stop a path, but must never reactivate it.
    if not differences and (trial["level"] == "L3" or (path and path["state"] == "enabled")):
        return
    _record(
        conn,
        actor,
        book,
        kind,
        "stopped" if differences else "matched",
        suggestion=trial["suggestion_id"],
        doc=doc,
        stamp=trial["rule_stamp"],
        differences=differences,
    )


def duplicate(conn, book, source, *, exclude=""):
    return (
        source
        and conn.execute(
            "SELECT 1 FROM automation_suggestions WHERE book_id=? AND task_type='document_classification' "
            "AND upper(trim(source_ref))=upper(trim(?)) AND status='confirmed' AND id<>? LIMIT 1",
            (book["id"], source, exclude),
        ).fetchone()
    )


def _hazard(conn, book, actor, kind, path, payload, rule_id, source):
    if not source.strip():
        return "source"
    doc = payload["document"]
    debit = sum(
        money_to_cents(line["amount"]) for line in doc["lines"] if line["direction"] == "debit"
    )
    if (
        duplicate(conn, book, source)
        or conn.execute(
            "SELECT 1 FROM accounting_documents WHERE book_id=? AND document_type=? AND document_date=? "
            "AND trim(counterparty)=trim(?) AND total_amount_cents=? AND status<>'cancelled' LIMIT 1",
            (book["id"], kind, doc["document_date"], doc["counterparty"], debit),
        ).fetchone()
    ):
        return "duplicate"
    if not _sample(conn, book, path) or path["rule_stamp"] != _stamp(conn, book, payload, rule_id):
        return "rule"
    roles = AccessControl.duty_roles(conn, actor, book["id"])
    if roles and "accounting_operator" not in roles:
        return "duty"
    return ""


def guard(conn, actor, book, item):
    if item["level"] != "L3":
        return
    payload = item["payload"]
    kind = payload["document"]["document_type"]
    path = latest(conn, book["id"], kind)
    if not path or path["state"] != "enabled":
        item["level"] = "L2"
        return
    # Exact retransmissions are replayed by _store_suggestion and are not a new issue.
    if conn.execute(
        "SELECT 1 FROM automation_suggestions WHERE book_id=? AND dedup_key=?",
        (book["id"], item["dedup_key"]),
    ).fetchone():
        return
    reason = _hazard(conn, book, actor, kind, path, payload, item["rule_id"], item["source_ref"])
    if not reason:
        return
    if reason in ("duplicate", "rule"):
        _record(conn, actor, book, kind, "stopped", differences=[reason])
    message = {
        "duplicate": "来源单号重复或已有同日同户同额单据，请核对原单",
        "rule": "对照规则、辅助项或科目已变，请重新核对",
        "source": "缺来源单号，请补齐依据",
        "duty": "请交核算岗办理",
    }[reason]
    item.update(
        level="L2",
        decision="manual_review",
        confidence_band="low",
        exception={
            "title": message,
            "category": "other",
            "severity": "warning",
            "priority": "normal",
            "detail": message,
            "source_ref": item["source_ref"],
        },
    )
    item["reasons"].append({"code": reason, "message": message})
    item["evidence"]["auto_eligible"] = False


def validate(conn, actor, book, suggestion):
    payload = json.loads(suggestion["payload_json"])
    kind = payload["document"]["document_type"]
    path = latest(conn, book["id"], kind)
    if (
        not path
        or path["state"] != "enabled"
        or _hazard(
            conn, book, actor, kind, path, payload, suggestion["rule_id"], suggestion["source_ref"]
        )
    ):
        raise AccountingError("自动草稿对照失效或来源重复，请重新核查", 409)
