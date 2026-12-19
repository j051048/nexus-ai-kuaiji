"""Read-only administrative history, projected from existing append-only events."""

import json
import re

from ..security.redaction import mask_tax_id


COMPANY = ("company.create", "company.update", "company.status")
SOURCE = ("admin.intake_mode.update", "admin.source.update")
ACCOUNT = tuple(
    "admin.account." + name
    for name in ("request", "password_created", "link_created", "failed", "cancel", "accept")
)
FIRM_MEMBERS = ("firm.member.grant", "firm.member.revoke")
MEMBERS = ("company.member.grant", "company.member.revoke")
APPROVERS = ("company.department.approver.grant", "company.department.approver.revoke")
DUTIES = tuple(
    f"{role}.{op}"
    for role in ("duty_role", "payment_role", "document_voucher_role")
    for op in ("grant", "revoke")
)
WORKFLOW = tuple("workflow.definition." + op for op in ("create", "publish", "rollback"))
CALIBER = tuple(
    "fsc.caliber." + op
    for op in ("created", "trialed", "confirmed", "activated", "retired", "deactivated")
)
PACK = tuple("industry_template.pack." + op for op in ("create", "submit", "review"))
BOOK_RULES = (
    "review.policy.configure",
    "catalog.account.create",
    "catalog.account.update",
    "catalog.template.create",
    "catalog.template.update",
) + tuple(
    "industry_template.application." + op
    for op in ("create", "prepare", "confirm", "pilot_verified", "switch_blocked", "completed")
)
AI = ("admin.ai.configure", "admin.ai.policy", "admin.ai.default_enabled")
SECURITY = ("security.sensitive.reveal",)
CATEGORIES = {
    "category.company": COMPANY + ("company.department.create",),
    "category.source": SOURCE,
    "category.people": MEMBERS + FIRM_MEMBERS + ACCOUNT + ("member.handover",),
    "category.roles": DUTIES
    + APPROVERS
    + (
        "book.member.grant",
        "book.member.revoke",
        "firm.review_control.configure",
    ),
    "category.workflow": WORKFLOW,
    "category.rules": BOOK_RULES + PACK + CALIBER + ("admin.preset.create",),
    "category.ai": AI,
    "category.security": SECURITY,
}
CENTRE = FIRM_MEMBERS + PACK + ("member.handover", "firm.review_control.configure")
MANAGER_ONLY = CENTRE + WORKFLOW + SECURITY + DUTIES + BOOK_RULES

# Do not return hashes, credentials, free-form provider responses, contact fields,
# or arbitrary nested data from older versions of the audit schema.
_PRIVATE_TEXT = re.compile(
    r"https?://\S+|[\w.+-]+@[\w.-]+|(?:bearer|password|token|secret|密码|密钥)[\s:=：]+\S+"
    r"|(?<![a-z0-9])(?:[a-z0-9]{15,}|\+?\d(?:[- ]?\d){9,})(?![a-z0-9])",
    re.I,
)


def _text(value):
    return _PRIVATE_TEXT.sub("【已隐藏】", value) if isinstance(value, str) else value


def _fields(data, fields):
    return {
        key: _text(data[key])
        for key in fields
        if key in data and (data[key] is None or isinstance(data[key], (str, int, bool)))
    }


def _details(event, row, manager):
    action = event["action"]
    try:
        raw = json.loads(row["details"])
    except (TypeError, ValueError):
        raw = {}
    data = raw if isinstance(raw, dict) else {}
    if action == "member.handover":
        return {
            key + "_count": len(data[key + "s"]) if isinstance(data.get(key + "s"), list) else None
            for key in ("book", "plan", "case")
        }
    if action in WORKFLOW:
        return {
            "version": row["version"],
            "process_kind": row["kind"],
            "rollback_from_version": row["rollback_from_version"],
        }
    if action in SECURITY:
        return {"fields": ["tax_id"]}
    if action in CALIBER:
        return {
            "version": row["version"],
            "subject": _text(row["kind"]),
            **_fields(data, ("note",)),
        }
    if action in ACCOUNT:
        return _fields(data, ("role", "request_attempt"))
    fields = ("reason",)
    snapshot = ()
    if action in COMPANY:
        fields += ("tax_id_action", "tax_id_supplied")
        snapshot = ("name", "status", "version")
    elif action == "admin.preset.create":
        fields += ("version", "industry", "period")
        snapshot = ("version", "industry", "period")
    elif action in SOURCE:
        fields += ("source",)
        snapshot = ("mode", "frequency", "position", "template", "template_version", "version")
    elif action == "company.department.create":
        fields += ("name",)
    elif action in AI:
        fields += ("enabled", "before_enabled", "version")
        if manager:
            fields += ("quota_enabled", "monthly_limit")
    elif action in BOOK_RULES + PACK:
        fields += ("version", "previous_version", "mode", "pack_version", "decision", "note")
    elif action == "firm.review_control.configure":
        fields += (
            "version",
            "previous_version",
            "single_operator_disabled",
            "management_review_separation",
        )
    else:
        fields += ("role",)
        snapshot = ("role",)
    details = _fields(data, fields)
    if "reason" in details and not isinstance(details["reason"], str):
        details.pop("reason")
    if "reason" in details:
        for source in (data, data.get("before"), data.get("after")):
            tax = source.get("tax_id") if isinstance(source, dict) else None
            if isinstance(tax, str) and tax:
                details["reason"] = details["reason"].replace(tax, mask_tax_id(tax))
    for key in ("before", "after"):
        if not snapshot or key not in data:
            continue
        value = data[key]
        if value is None:
            details[key] = None
        elif isinstance(value, dict):
            details[key] = _fields(value, snapshot)
            if action in MEMBERS + APPROVERS and "department_id" in value:
                details[key]["department_id"] = value["department_id"]
            if action in COMPANY and isinstance(value.get("tax_id"), str):
                details[key]["tax_id"] = mask_tax_id(value["tax_id"])
    return details


def _event(row, manager):
    event = {
        key: row[key]
        for key in (
            "id",
            "action",
            "firm_id",
            "company_id",
            "book_id",
            "user_id",
            "object_id",
            "created_at",
        )
    }
    for key in ("user_name", "company_name", "book_name", "target_name"):
        event[key] = _text(row[key])
    event["details"] = _details(event, row, manager)
    return event


def _department_names(conn, events):
    # Resolve IDs only within the event's company. Do not expose an untrusted
    # or unresolvable identifier as the department label.
    pending = []
    for event in events:
        if event["action"] not in MEMBERS + APPROVERS:
            continue
        for key in ("before", "after"):
            snapshot = event["details"].get(key)
            if not snapshot or "department_id" not in snapshot:
                continue
            identifier = snapshot.pop("department_id")
            if isinstance(identifier, str):
                pending.append((event["company_id"], identifier, snapshot))
            elif identifier is None:
                snapshot["department_name"] = None
    if pending:
        marks = ",".join("?" for _ in pending)
        rows = conn.execute(
            f"SELECT id,company_id,name FROM departments WHERE id IN ({marks}) AND company_id IN ({marks})",
            [item[1] for item in pending] + [item[0] for item in pending],
        ).fetchall()
        names = {(row["company_id"], row["id"]): _text(row["name"]) for row in rows}
        for company, identifier, snapshot in pending:
            snapshot["department_name"] = names.get((company, identifier), "待核实")


def _in(actions):
    # Only constant action names from the registry above enter this expression.
    return "(" + ",".join("'" + item + "'" for item in actions) + ")"


def audit_page(service, conn, actor, manager, company_id, action, limit, offset):
    allowed = {item for group in CATEGORIES.values() for item in group}
    if not manager:
        allowed.difference_update(MANAGER_ONLY)
    if company_id:
        allowed.difference_update(CENTRE)
    if action:
        allowed.intersection_update(CATEGORIES.get(action, (action,)))
    page = {"events": [], "total": 0, "limit": limit, "offset": offset}
    if not allowed:
        return page

    # Resolve older book and workflow records against their authoritative owners.
    # Never grant scope from company IDs embedded in the free-form JSON.
    at = (
        """to_char(e.at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"+00:00"')"""
        if service.db.is_postgres
        else "e.at"
    )
    audit_actions = sorted(allowed.difference(CALIBER))
    history = f"""
        SELECT CAST(a.id AS TEXT) AS id,a.id AS seq,a.firm_id,a.user_id,a.action,a.object_id,
               a.book_id,COALESCE(a.company_id,d.company_id,b.company_id) AS company_id,
               a.created_at,a.details,d.version,d.process_kind AS kind,d.rollback_from_version
        FROM audit_events a
        LEFT JOIN workflow_definitions d ON a.action IN {_in(WORKFLOW)}
             AND d.id=a.object_id AND d.firm_id=a.firm_id
             AND (a.company_id IS NULL OR a.company_id=d.company_id)
        LEFT JOIN books b ON b.id=a.book_id AND b.firm_id=a.firm_id
             AND (a.company_id IS NULL OR a.company_id=b.company_id)
        WHERE a.firm_id=? AND a.action IN {_in(audit_actions) if audit_actions else "(NULL)"}
          AND (a.action NOT IN {_in(WORKFLOW)} OR d.id IS NOT NULL)
          AND (a.action NOT IN {_in(DUTIES + BOOK_RULES)} OR b.id IS NOT NULL)
          AND (a.action NOT IN {_in(COMPANY + SOURCE + AI + SECURITY + ("admin.preset.create",))} OR a.object_id=a.company_id)
          AND (a.action NOT IN {_in(CENTRE)} OR (a.company_id IS NULL AND a.book_id IS NULL))
    """
    params = [actor.firm_id]
    if allowed.intersection(CALIBER):
        history += f"""
            UNION ALL
            SELECT 'rule-' || e.id,0,e.firm_id,e.actor_id,'fsc.caliber.' || e.event,e.rule_id,
                   NULL,e.company_id,{at},CAST(e.detail_json AS TEXT),r.version,r.subject,NULL
            FROM fsc_caliber_events e JOIN fsc_caliber_rules r
              ON r.id=e.rule_id AND r.firm_id=e.firm_id AND r.company_id=e.company_id
            WHERE e.firm_id=? AND ('fsc.caliber.' || e.event) IN {_in(tuple(sorted(allowed.intersection(CALIBER))))}
        """
        params.append(actor.firm_id)
    scope, scope_params = service._scope(actor, manager)
    params.extend(scope_params)
    base = f"""FROM ({history}) h
        LEFT JOIN firm_clients fc ON fc.firm_id=h.firm_id AND fc.company_id=h.company_id
        LEFT JOIN companies c ON c.id=fc.company_id
        WHERE ({scope}) AND (c.id IS NOT NULL OR
            (h.company_id IS NULL AND h.action IN {_in(CENTRE + ACCOUNT)}))"""
    if company_id:
        base += " AND h.company_id=?"
        params.append(company_id)
    page["total"] = conn.execute("SELECT COUNT(*) " + base, params).fetchone()[0]
    rows = conn.execute(
        f"""
        SELECT p.*,u.name AS user_name,b.name AS book_name,t.name AS target_name
        FROM (
            SELECT h.*,c.name AS company_name {base}
            ORDER BY h.created_at DESC,h.seq DESC,h.id DESC LIMIT ? OFFSET ?
        ) p
        LEFT JOIN users u ON u.id=p.user_id
        LEFT JOIN books b ON b.id=p.book_id AND b.company_id=p.company_id AND b.firm_id=p.firm_id
        LEFT JOIN book_duty_roles dr ON dr.id=p.object_id AND dr.book_id=b.id AND dr.firm_id=p.firm_id
        LEFT JOIN book_payment_roles pr ON pr.id=p.object_id AND pr.book_id=b.id AND pr.firm_id=p.firm_id
        LEFT JOIN book_document_voucher_roles vr ON vr.id=p.object_id AND vr.book_id=b.id AND vr.firm_id=p.firm_id
        LEFT JOIN users t ON t.id=CASE
            WHEN p.action IN {_in(MEMBERS + APPROVERS + FIRM_MEMBERS + ("book.member.grant", "book.member.revoke"))} THEN p.object_id
            WHEN p.action IN {_in(DUTIES)} THEN COALESCE(dr.user_id,pr.user_id,vr.user_id)
        END
        ORDER BY p.created_at DESC,p.seq DESC,p.id DESC
    """,
        [*params, limit, offset],
    ).fetchall()
    page["events"] = [_event(row, manager) for row in rows]
    _department_names(conn, page["events"])
    return page
