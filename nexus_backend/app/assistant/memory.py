"""PLT08-D：三类受控记忆的硬约束。

- 个人偏好：归属个人，只影响排序与展示，可删除，永不参与金额与结论。
- 企业规则：助手只能提议；须有权者提交、另一人批准；带生效期与版本；
  按企业隔离；撤销或过期后立即不可见；引用时在「依据」写明规则标识与版本。
- 当前事实：永不记忆，每次调查都重新读取来源（本模块不存任何账务事实）。
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone

from ..accounting.access import AccessControl
from ..accounting.domain import AccountingError

PREFERENCE_KEYS = ("queue_order", "default_period", "panel_density")
PREFERENCE_VALUES = {
    "queue_order": {"due_first", "created_first", "owner_first"},
    "default_period": {"current", "previous", "latest_closed"},
    "panel_density": {"compact", "comfortable"},
}
RULE_PAYLOAD_KEYS = {"priority", "tags", "match", "note"}
RULE_MATCH_KEYS = {"keyword", "process_kind", "department", "account_code"}
FORBIDDEN_TOKENS = ("amount", "cents", "money", "price", "threshold", "total", "rate")
RULE_STATUSES = ("proposed", "approved", "rejected", "retired", "expired")
PERIOD_RE = re.compile(r"^20\d{2}-(0[1-9]|1[0-2])$")
SCOPE_TYPES = ("company", "group")
SOURCE_TYPES = ("manual", "correction", "group_policy")
EVALUATION_STATES = ("not_evaluated", "passed", "failed")


def _now(now=None):
    return now or datetime.now(timezone.utc).isoformat()


def _json(value):
    if isinstance(value, (dict, list)):
        return value
    if value is None:
        return None
    return json.loads(value)


def _parse_ts(value, label="时间"):
    """把 ISO 时间解析为 UTC aware datetime；空值返回 None。"""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        text += "T00:00:00+00:00"
    try:
        stamp = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        raise AccountingError(f"{label}格式不合法，需为 ISO 时间", 422) from None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone(timezone.utc)


def _clean_ts(value, label="时间"):
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    _parse_ts(text, label)
    return text


def _check_period(value, label="期间"):
    if value is None:
        return None
    text = str(value).strip()
    if not PERIOD_RE.fullmatch(text):
        raise AccountingError(f"{label}格式应为 YYYY-MM", 422)
    return text


def _validate_window(effective_from, expires_at):
    start = _clean_ts(effective_from, "规则生效时间")
    end = _clean_ts(expires_at, "规则过期时间")
    if start and end and _parse_ts(start) >= _parse_ts(end):
        raise AccountingError("规则生效时间必须早于过期时间", 422)
    return start, end


def _validate_period_window(period_from, period_to):
    start = _check_period(period_from, "规则适用期间起点")
    end = _check_period(period_to, "规则适用期间终点")
    if start and end and start > end:
        raise AccountingError("规则适用期间起点不能晚于终点", 422)
    return start, end


def _normalize_key(value):
    text = str(value or "").strip()
    if not re.fullmatch(r"[a-z][a-z0-9_.-]{1,59}", text):
        raise AccountingError("记忆标识只能是小写字母、数字、点、下划线与短横线", 422)
    return text


def _book_readable(conn, actor, book_id, company_id=None):
    """Re-check the actor's current read grant on a book before scoped memory is exposed."""
    if not book_id:
        return False
    try:
        row = conn.execute(
            "SELECT company_id FROM books WHERE id=? AND firm_id=?",
            (str(book_id), actor.firm_id),
        ).fetchone()
        if not row or (company_id and row["company_id"] != company_id):
            return False
        AccessControl().book(conn, actor, str(book_id), "read")
        return True
    except AccountingError:
        return False


def _book_memory_allowed(conn, actor, book_id, company_id=None):
    """Book-scoped memory for readers requires a book grant; company-level
    managers may configure memory for any book that belongs to their company."""
    if _book_readable(conn, actor, book_id, company_id):
        return True
    if not book_id:
        return False
    try:
        AccessControl().company(conn, actor, company_id, manage=True)
        row = conn.execute(
            "SELECT company_id FROM books WHERE id=? AND firm_id=?",
            (str(book_id), actor.firm_id),
        ).fetchone()
        return bool(row and row["company_id"] == company_id)
    except AccountingError:
        return False


def _validate_payload(payload):
    """企业规则只承载路由与提示，不允许夹带任何金额或阈值。"""
    if not isinstance(payload, dict):
        raise AccountingError("企业规则内容必须是对象", 422)
    # 先按「像金额的字段」拒绝：这类尝试要给出明确原因，而不是当成未知字段放过。
    for key, value in payload.items():
        _reject_money(key, value)
    unknown = sorted(set(payload) - RULE_PAYLOAD_KEYS)
    if unknown:
        raise AccountingError("企业规则含未知字段：" + "、".join(unknown), 422)
    match = payload.get("match")
    if match is not None:
        if not isinstance(match, dict):
            raise AccountingError("企业规则的匹配条件必须是对象", 422)
        for key, value in match.items():
            _reject_money(key, value)
        extra = sorted(set(match) - RULE_MATCH_KEYS)
        if extra:
            raise AccountingError("企业规则匹配条件含未知字段：" + "、".join(extra), 422)
        for key, value in match.items():
            if not isinstance(value, str):
                raise AccountingError("企业规则匹配条件只能是文本", 422)
    tags = payload.get("tags")
    if tags is not None and (
        not isinstance(tags, list) or any(not isinstance(tag, str) for tag in tags)
    ):
        raise AccountingError("企业规则标签必须是文本列表", 422)
    priority = payload.get("priority")
    if priority is not None and (type(priority) is not int or priority < 0 or priority > 100):
        raise AccountingError("企业规则优先级必须是 0 到 100 的整数", 422)
    return payload


def _reject_money(key, value):
    text = str(key).lower()
    if any(token in text for token in FORBIDDEN_TOKENS):
        raise AccountingError("企业规则不能包含金额、阈值或费率字段", 422)
    if isinstance(value, dict):
        for inner_key, inner_value in value.items():
            _reject_money(inner_key, inner_value)
    elif isinstance(value, list):
        for item in value:
            if isinstance(item, dict):
                _reject_money(key, item)


def list_preferences(actor, company_id, *, db):
    with db.transaction(actor=actor) as conn:
        AccessControl().company(conn, actor, company_id)
        rows = conn.execute(
            "SELECT pref_key,pref_value,updated_at FROM assistant_preferences "
            "WHERE firm_id=? AND company_id=? AND user_id=? ORDER BY pref_key",
            (actor.firm_id, company_id, actor.user_id),
        ).fetchall()
    return [dict(row) for row in rows]


def set_preference(actor, company_id, key, value, *, db, now=None):
    pref_key = _normalize_key(key)
    if pref_key not in PREFERENCE_KEYS:
        raise AccountingError("个人偏好只支持排序与展示项：" + "、".join(PREFERENCE_KEYS), 422)
    if str(value) not in PREFERENCE_VALUES[pref_key]:
        raise AccountingError(
            "个人偏好取值不合法：" + "、".join(sorted(PREFERENCE_VALUES[pref_key])),
            422,
        )
    stamp = _now(now)
    with db.transaction(
        write=True,
        actor=actor,
        company_id=company_id,
        write_scope="company",
    ) as conn:
        AccessControl().company(conn, actor, company_id)
        existing = conn.execute(
            "SELECT id FROM assistant_preferences "
            "WHERE firm_id=? AND company_id=? AND user_id=? AND pref_key=?",
            (actor.firm_id, company_id, actor.user_id, pref_key),
        ).fetchone()
        if existing:
            conn.execute(
                "UPDATE assistant_preferences SET pref_value=?,updated_at=? WHERE id=?",
                (str(value), stamp, existing["id"]),
            )
        else:
            conn.execute(
                "INSERT INTO assistant_preferences "
                "(id,firm_id,company_id,user_id,pref_key,pref_value,created_at,updated_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (
                    uuid.uuid4().hex,
                    actor.firm_id,
                    company_id,
                    actor.user_id,
                    pref_key,
                    str(value),
                    stamp,
                    stamp,
                ),
            )
    return {"key": pref_key, "value": str(value), "updated_at": stamp}


def delete_preference(actor, company_id, key, *, db, now=None):
    pref_key = _normalize_key(key)
    with db.transaction(
        write=True,
        actor=actor,
        company_id=company_id,
        write_scope="company",
    ) as conn:
        AccessControl().company(conn, actor, company_id)
        row = conn.execute(
            "SELECT id,pref_value FROM assistant_preferences "
            "WHERE firm_id=? AND company_id=? AND user_id=? AND pref_key=?",
            (actor.firm_id, company_id, actor.user_id, pref_key),
        ).fetchone()
        if not row:
            return {"key": pref_key, "deleted": False}
        conn.execute("DELETE FROM assistant_preferences WHERE id=?", (row["id"],))
        _audit(
            conn,
            actor,
            "assistant.preference.delete",
            company_id,
            pref_key,
            {"value": row["pref_value"]},
            now=now,
        )
    return {"key": pref_key, "deleted": True}


def list_rules(actor, company_id, *, db):
    with db.transaction(actor=actor) as conn:
        AccessControl().company(conn, actor, company_id)
        rows = []
        for row in conn.execute(
            "SELECT * FROM assistant_rule_proposals "
            "WHERE firm_id=? AND company_id=? ORDER BY rule_key,version DESC",
            (actor.firm_id, company_id),
        ).fetchall():
            value = dict(row)
            bound = value.get("book_id")
            if bound and not _book_readable(conn, actor, bound, company_id):
                continue
            rows.append(value)
    return [_rule(row) for row in rows]


def _rule(row):
    value = dict(row)
    value["payload"] = _json(value.get("payload_json")) or {}
    value.pop("payload_json", None)
    value["evaluation"] = _json(value.get("evaluation_json")) or {}
    value.pop("evaluation_json", None)
    return value


def propose_rule(
    actor,
    company_id,
    rule_key,
    title,
    payload,
    *,
    db,
    effective_from=None,
    expires_at=None,
    scope_type="company",
    book_id=None,
    period_from=None,
    period_to=None,
    owner_id=None,
    source_type=None,
    source_ref="",
    evaluation_state="not_evaluated",
    evaluation_json=None,
    now=None,
):
    rule_key = _normalize_key(rule_key)
    clean = _validate_payload(payload or {})
    label = str(title or "").strip()
    if not 2 <= len(label) <= 60:
        raise AccountingError("规则标题需要 2 到 60 个字", 422)
    scope = str(scope_type or "company").strip()
    if scope not in SCOPE_TYPES:
        raise AccountingError("记忆范围只支持企业或集团", 422)
    if source_type is None:
        source = "group_policy" if scope == "group" else "manual"
    else:
        source = str(source_type).strip()
    if source not in SOURCE_TYPES:
        raise AccountingError("规则来源不合法", 422)
    if scope == "group" and source != "group_policy":
        raise AccountingError("集团范围规则必须使用集团政策来源", 422)
    if scope == "company" and source == "group_policy":
        raise AccountingError("集团政策必须使用集团范围", 422)
    state = str(evaluation_state or "not_evaluated").strip()
    if state not in EVALUATION_STATES:
        raise AccountingError("规则评测状态不合法", 422)
    start, end = _validate_window(effective_from, expires_at)
    p_start, p_end = _validate_period_window(period_from, period_to)
    book = str(book_id).strip() if book_id else None
    if scope == "group" and book:
        raise AccountingError("集团政策不能绑定单一企业账套", 422)
    owner = str(owner_id).strip() if owner_id else actor.user_id
    ref = str(source_ref or "").strip()
    evaluation = json.dumps(
        evaluation_json if isinstance(evaluation_json, dict) else {},
        ensure_ascii=False,
        sort_keys=True,
    )
    stamp = _now(now)
    with db.transaction(
        write=True,
        actor=actor,
        company_id=company_id,
        write_scope="company",
    ) as conn:
        AccessControl().company(conn, actor, company_id, manage=True)
        if book:
            book_row = conn.execute(
                "SELECT company_id FROM books WHERE id=? AND firm_id=?",
                (book, actor.firm_id),
            ).fetchone()
            if not book_row or book_row["company_id"] != company_id:
                raise AccountingError("规则适用账套不存在或不属于该企业", 422)
            if not _book_memory_allowed(conn, actor, book, company_id):
                raise AccountingError("当前账号无权使用该账套的规则范围", 403)
        if owner != actor.user_id:
            member = conn.execute(
                "SELECT 1 FROM memberships WHERE firm_id=? AND user_id=?",
                (actor.firm_id, owner),
            ).fetchone()
            if not member:
                raise AccountingError("规则责任人不存在或不属于本事务所", 422)
        version = _next_version(conn, actor.firm_id, company_id, rule_key)
        proposal_id = uuid.uuid4().hex
        conn.execute(
            "INSERT INTO assistant_rule_proposals "
            "(id,firm_id,company_id,rule_key,title,payload_json,version,status,"
            "proposed_by,approved_by,effective_from,expires_at,state_version,"
            "created_at,updated_at,scope_type,book_id,period_from,period_to,"
            "owner_id,source_type,source_ref,"
            "evaluation_state,evaluation_json) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                proposal_id,
                actor.firm_id,
                company_id,
                rule_key,
                label,
                json.dumps(clean, ensure_ascii=False, sort_keys=True),
                version,
                "proposed",
                actor.user_id,
                None,
                effective_from,
                expires_at,
                1,
                stamp,
                stamp,
                scope,
                book,
                p_start,
                p_end,
                owner,
                source,
                ref,
                state,
                evaluation,
            ),
        )
        _audit(
            conn,
            actor,
            "assistant.rule.propose",
            company_id,
            proposal_id,
            {
                "rule_key": rule_key,
                "version": version,
                "scope_type": scope,
                "book_id": book,
                "source_type": source,
            },
            now=now,
        )
        row = conn.execute(
            "SELECT * FROM assistant_rule_proposals WHERE id=?", (proposal_id,)
        ).fetchone()
    result = _rule(row)
    result.update(
        {
            "id": proposal_id,
            "rule_key": rule_key,
            "title": label,
            "payload": clean,
            "version": version,
            "status": "proposed",
            "proposed_by": actor.user_id,
            "effective_from": start,
            "expires_at": end,
            "scope_type": scope,
            "book_id": book,
            "period_from": p_start,
            "period_to": p_end,
            "owner_id": owner,
            "source_type": source,
            "source_ref": ref,
            "evaluation_state": state,
        }
    )
    return result


def _next_version(conn, firm_id, company_id, rule_key):
    row = conn.execute(
        "SELECT COALESCE(MAX(version),0) AS version FROM assistant_rule_proposals "
        "WHERE firm_id=? AND company_id=? AND rule_key=?",
        (firm_id, company_id, rule_key),
    ).fetchone()
    return int(row["version"]) + 1


def approve_rule(actor, proposal_id, *, db, now=None):
    stamp = _now(now)
    with db.transaction(actor=actor) as conn:
        head = _proposal_row(conn, actor, proposal_id)
        company_id = head["company_id"]
    with db.transaction(
        write=True, actor=actor, company_id=company_id, write_scope="company"
    ) as conn:
        row = _proposal_row(conn, actor, proposal_id)
        AccessControl().company(conn, actor, row["company_id"], manage=True)
        if row["book_id"] and not _book_memory_allowed(
            conn, actor, row["book_id"], row["company_id"]
        ):
            raise AccountingError("当前账号无权访问该规则绑定的账套", 403)
        if row["status"] != "proposed":
            raise AccountingError("只有待批准的提议可以批准", 409)
        if row["proposed_by"] == actor.user_id:
            raise AccountingError("不能批准自己提议的企业规则", 403)
        if row["evaluation_state"] == "failed":
            raise AccountingError("规则候选离线评测未通过，不能批准", 409)
        if row["source_type"] == "correction" and row["evaluation_state"] != "passed":
            raise AccountingError(
                "修正来源的规则候选必须先完成离线评测并达到 passed，才能由另一人批准", 409
            )
        existing = conn.execute(
            "SELECT id FROM assistant_rule_proposals WHERE firm_id=? AND company_id=? "
            "AND rule_key=? AND status='approved' AND id<>?",
            (actor.firm_id, row["company_id"], row["rule_key"], proposal_id),
        ).fetchone()
        if existing:
            raise AccountingError("同一规则已有生效版本，请先撤销旧版本", 409)
        conn.execute(
            "UPDATE assistant_rule_proposals SET status='approved',approved_by=?,"
            "approved_at=?,state_version=state_version+1,updated_at=? WHERE id=?",
            (actor.user_id, stamp, stamp, proposal_id),
        )
        _audit(
            conn,
            actor,
            "assistant.rule.approve",
            row["company_id"],
            proposal_id,
            {"rule_key": row["rule_key"], "version": row["version"]},
            now=now,
        )
    return {
        "id": proposal_id,
        "status": "approved",
        "approved_by": actor.user_id,
        "approved_at": stamp,
    }


def retire_rule(actor, proposal_id, reason, *, db, now=None):
    text = str(reason or "").strip()
    if len(text) < 2:
        raise AccountingError("撤销企业规则必须填写原因", 422)
    stamp = _now(now)
    with db.transaction(actor=actor) as conn:
        head = _proposal_row(conn, actor, proposal_id)
        company_id = head["company_id"]
    with db.transaction(
        write=True, actor=actor, company_id=company_id, write_scope="company"
    ) as conn:
        row = _proposal_row(conn, actor, proposal_id)
        AccessControl().company(conn, actor, row["company_id"], manage=True)
        if row["book_id"] and not _book_memory_allowed(
            conn, actor, row["book_id"], row["company_id"]
        ):
            raise AccountingError("当前账号无权访问该规则绑定的账套", 403)
        if row["status"] not in ("approved", "proposed"):
            raise AccountingError("该规则已经失效，无需撤销", 409)
        conn.execute(
            "UPDATE assistant_rule_proposals SET status='retired',retired_by=?,retired_at=?,"
            "invalidation_reason=?,state_version=state_version+1,updated_at=? WHERE id=?",
            (actor.user_id, stamp, text, stamp, proposal_id),
        )
        _audit(
            conn,
            actor,
            "assistant.rule.retire",
            row["company_id"],
            proposal_id,
            {"reason": text},
            now=now,
        )
    return {
        "id": proposal_id,
        "status": "retired",
        "retired_by": actor.user_id,
        "retired_at": stamp,
        "invalidation_reason": text,
    }


def _proposal_row(conn, actor, proposal_id):
    row = conn.execute(
        "SELECT * FROM assistant_rule_proposals WHERE id=? AND firm_id=?",
        (proposal_id, actor.firm_id),
    ).fetchone()
    if not row:
        raise AccountingError("企业规则提议不存在或无权访问", 404)
    return row


def _grant_view(row, *, now_dt=None):
    value = dict(row)
    stamp = _parse_ts(value.get("revoked_at"), "撤销时间") if value.get("revoked_at") else None
    expires = (
        _parse_ts(value.get("expires_at"), "授权过期时间") if value.get("expires_at") else None
    )
    if value.get("revoked_at") and stamp is not None:
        status = "revoked"
    elif now_dt is not None and expires is not None and expires <= now_dt:
        status = "expired"
    else:
        status = "active"
    return {
        "id": value["id"],
        "firm_id": value["firm_id"],
        "company_id": value["company_id"],
        "policy_id": value["policy_id"],
        "grantor_company_id": value["grantor_company_id"],
        "grantee_company_id": value["grantee_company_id"],
        "granted_by": value["granted_by"],
        "granted_at": value["granted_at"],
        "expires_at": value["expires_at"],
        "revoked_by": value["revoked_by"],
        "revoked_at": value["revoked_at"],
        "revocation_reason": value["revocation_reason"],
        "status": status,
    }


def _grant_exclusion(grant, now_dt):
    revoked_at = grant.get("revoked_at") or grant.get("grant_revoked_at")
    if revoked_at:
        reason = grant.get("revocation_reason") or grant.get("grant_revocation_reason") or ""
        detail = f"授权已于 {revoked_at} 撤销"
        if reason:
            detail += f"（原因：{reason}）"
        return "grant_revoked", detail
    expires_at = grant.get("expires_at") or grant.get("grant_expires_at")
    expiry = _parse_ts(expires_at, "授权过期时间") if expires_at else None
    if expiry is not None and expiry <= now_dt:
        return "grant_expired", f"授权已于 {expires_at} 到期"
    return None


def _rule_exclusion(row, now_dt, book_id, period):
    status = row.get("status")
    if status != "approved":
        if status in ("retired", "expired"):
            detail = "规则已撤销或失效"
            if row.get("invalidation_reason"):
                detail += f"：{row['invalidation_reason']}"
            if row.get("retired_at"):
                detail += f"（{row['retired_at']}）"
            return "rule_retired", detail
        return "rule_not_approved", f"规则当前状态为 {status}，未生效"
    effective_from = row.get("effective_from")
    if effective_from:
        start = _parse_ts(effective_from, "规则生效时间")
        if start is not None and start > now_dt:
            return "not_effective", f"规则尚未生效（生效时间 {effective_from}）"
    expires_at = row.get("expires_at")
    if expires_at:
        end = _parse_ts(expires_at, "规则过期时间")
        if end is not None and end <= now_dt:
            return "expired", f"规则已过期（过期时间 {expires_at}）"
    if row.get("book_id") and row.get("book_id") != book_id:
        return "book_mismatch", "规则限定其他账套，不适用于当前账套"
    period_from = row.get("period_from")
    period_to = row.get("period_to")
    if period_from or period_to:
        if not period:
            return "period_mismatch", "规则限定适用期间，当前未提供期间上下文"
        if (period_from and period < period_from) or (period_to and period > period_to):
            return "period_mismatch", "规则适用期间与当前期间不符"
    return None


def _eligible_rule_view(candidate, grant=None):
    row = candidate["row"]
    view = {
        "id": row["id"],
        "rule_key": row["rule_key"],
        "title": row["title"],
        "payload": _json(row.get("payload_json")) or {},
        "version": row["version"],
        "effective_from": row.get("effective_from"),
        "expires_at": row.get("expires_at"),
        "status": row.get("status"),
        "scope_type": row.get("scope_type") or "company",
        "company_id": row["company_id"],
        "book_id": row.get("book_id"),
        "period_from": row.get("period_from"),
        "period_to": row.get("period_to"),
        "source_type": row.get("source_type") or "manual",
        "source_ref": row.get("source_ref") or "",
        "owner_id": row.get("owner_id"),
        "approved_by": row.get("approved_by"),
        "approved_at": row.get("approved_at"),
        "origin": "company" if candidate["origin"] == "own" else "group_grant",
        "grant": _grant_view(grant) if grant is not None else None,
    }
    return view


def resolve_rules(conn, actor, company_id, *, book_id=None, period=None, now=None):
    """解析当前企业对某账套/期间真正适用的规则，返回生效、冲突与排除依据。

    同一规则键出现不同定义时按冲突处理：全部不采用，绝不按票数或版本高低
    私自挑一条生效；同一内容有多个来源时按企业规则 > 本企业集团政策 >
    限定账套/期间 > 高版本 的顺序取一条，其余记入排除依据。
    """
    stamp = _now(now)
    now_dt = _parse_ts(stamp, "当前时间")
    AccessControl().company(conn, actor, company_id)
    book = str(book_id).strip() if book_id else None
    if book:
        # 先按当前 actor 对账套的真实访问权判定，再校验账套归属企业；真实 PG
        # 下 `books` 受 RLS 约束，无权用户看不到账套行，若先查库会误报 422。
        AccessControl().book(conn, actor, book, "read")
        book_row = conn.execute(
            "SELECT company_id FROM books WHERE id=? AND firm_id=?",
            (book, actor.firm_id),
        ).fetchone()
        if not book_row or book_row["company_id"] != company_id:
            raise AccountingError("规则适用账套不存在或不属于该企业", 422)
    per = _check_period(period, "当前期间") if period else None

    candidates = []
    own_rows = conn.execute(
        "SELECT * FROM assistant_rule_proposals "
        "WHERE firm_id=? AND company_id=? "
        "ORDER BY rule_key,version DESC,id",
        (actor.firm_id, company_id),
    ).fetchall()
    for row in own_rows:
        value = dict(row)
        bound = value.get("book_id")
        if bound and (not book or not _book_readable(conn, actor, bound, company_id)):
            continue
        candidates.append({"row": value, "origin": "own", "grant": None})
    grant_rows = conn.execute(
        "SELECT g.id AS grant_id,g.company_id AS grant_company_id,"
        "g.policy_id,g.grantor_company_id,g.grantee_company_id,"
        "g.granted_by AS grant_granted_by,g.granted_at AS grant_granted_at,"
        "g.expires_at AS grant_expires_at,g.revoked_by AS grant_revoked_by,"
        "g.revoked_at AS grant_revoked_at,g.revocation_reason AS grant_revocation_reason,"
        "p.* "
        "FROM assistant_group_policy_grants g "
        "JOIN assistant_rule_proposals p ON p.id=g.policy_id AND p.firm_id=g.firm_id "
        "WHERE g.firm_id=? AND g.grantee_company_id=? AND g.grantor_company_id<>? "
        "AND p.scope_type='group' "
        "ORDER BY g.granted_at DESC,g.id DESC",
        (actor.firm_id, company_id, company_id),
    ).fetchall()
    for row in grant_rows:
        value = dict(row)
        bound = value.get("book_id")
        if bound and (not book or not _book_readable(conn, actor, bound, company_id)):
            continue
        grant = {
            "id": value["grant_id"],
            "firm_id": actor.firm_id,
            "company_id": value["grantor_company_id"],
            "policy_id": value["policy_id"],
            "grantor_company_id": value["grantor_company_id"],
            "grantee_company_id": value["grantee_company_id"],
            "granted_by": value["grant_granted_by"],
            "granted_at": value["grant_granted_at"],
            "expires_at": value["grant_expires_at"],
            "revoked_by": value["grant_revoked_by"],
            "revoked_at": value["grant_revoked_at"],
            "revocation_reason": value["grant_revocation_reason"],
        }
        candidates.append({"row": value, "origin": "grant", "grant": grant})

    excluded = []
    eligible = []

    def exclude(candidate, rule_key, reason, detail):
        row = candidate["row"]
        grant = candidate["grant"] or {}
        item = {
            "id": row["id"],
            "rule_key": row.get("rule_key", rule_key),
            "title": row.get("title"),
            "version": row.get("version"),
            "scope_type": row.get("scope_type") or "company",
            "company_id": row.get("company_id"),
            "origin": "company" if candidate["origin"] == "own" else "group_grant",
            "grant_id": grant.get("id"),
            "reason": reason,
            "detail": detail,
        }
        excluded.append(item)

    for candidate in candidates:
        row = candidate["row"]
        if candidate["origin"] == "grant":
            reason = _grant_exclusion(candidate["grant"], now_dt)
            if reason:
                exclude(candidate, row.get("rule_key"), reason[0], reason[1])
                continue
        reason = _rule_exclusion(row, now_dt, book, per)
        if reason:
            exclude(candidate, row.get("rule_key"), reason[0], reason[1])
            continue
        eligible.append(candidate)

    by_key = {}
    for candidate in eligible:
        by_key.setdefault(candidate["row"]["rule_key"], []).append(candidate)

    rules = []
    conflicts = []
    for rule_key, group in sorted(by_key.items()):
        definitions = {}
        for candidate in group:
            payload = _json(candidate["row"].get("payload_json")) or {}
            canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True)
            definitions.setdefault(canonical, payload)
        if len(definitions) > 1:
            conflict = {
                "rule_key": rule_key,
                "reason": "conflicting_rules",
                "message": "同名规则存在相互冲突的生效定义，未自动采用任何一条，需人工处理后重新查询",
                "candidates": [
                    {
                        "id": candidate["row"]["id"],
                        "title": candidate["row"].get("title"),
                        "version": candidate["row"].get("version"),
                        "scope_type": candidate["row"].get("scope_type") or "company",
                        "company_id": candidate["row"]["company_id"],
                        "source_type": candidate["row"].get("source_type") or "manual",
                        "payload": _json(candidate["row"].get("payload_json")) or {},
                        "origin": "company" if candidate["origin"] == "own" else "group_grant",
                        "grant_id": (candidate["grant"] or {}).get("id"),
                    }
                    for candidate in group
                ],
            }
            conflicts.append(conflict)
            for candidate in group:
                exclude(
                    candidate,
                    rule_key,
                    "conflict",
                    "同名规则存在冲突定义，未自动采用任何一条",
                )
            continue

        def _priority(candidate):
            row = candidate["row"]
            return (
                0 if candidate["origin"] == "own" else 1,
                0 if (row.get("scope_type") or "company") == "company" else 1,
                0 if row.get("book_id") else 1,
                0 if (row.get("period_from") or row.get("period_to")) else 1,
                -int(row.get("version") or 0),
                row["id"],
            )

        ordered = sorted(group, key=_priority)
        winner = ordered[0]
        grant = winner["grant"]
        rules.append(
            _eligible_rule_view(
                winner,
                grant,
            )
        )
        for candidate in ordered[1:]:
            exclude(
                candidate,
                rule_key,
                "superseded",
                "同内容存在优先级更高的生效规则版本或来源",
            )

    return {
        "rules": rules,
        "conflicts": conflicts,
        "excluded": excluded,
        "conclusion": "conflict" if conflicts else "resolved",
        "scope": {
            "firm_id": actor.firm_id,
            "company_id": company_id,
            "book_id": book,
            "period": per,
            "as_of": stamp,
        },
        "counts": {
            "rules": len(rules),
            "conflicts": len(conflicts),
            "excluded": len(excluded),
        },
    }


def effective_rules(conn, actor, company_id, *, now=None, book_id=None, period=None):
    """当前对本企业生效且无冲突的规则；兼容原有薄接口。"""
    return resolve_rules(
        conn,
        actor,
        company_id,
        book_id=book_id,
        period=period,
        now=now,
    )["rules"]


def grant_group_policy(actor, policy_id, grantee_company_id, *, db, expires_at=None, now=None):
    stamp = _now(now)
    now_dt = _parse_ts(stamp, "当前时间")
    expiry_text = _clean_ts(expires_at, "授权过期时间")
    if expiry_text and _parse_ts(expiry_text) <= now_dt:
        raise AccountingError("授权有效期必须晚于当前时间", 422)
    grantee = str(grantee_company_id or "").strip()
    if not grantee:
        raise AccountingError("必须指定被授权企业", 422)
    with db.transaction(actor=actor) as conn:
        policy = conn.execute(
            "SELECT * FROM assistant_rule_proposals WHERE id=? AND firm_id=?",
            (policy_id, actor.firm_id),
        ).fetchone()
        if not policy:
            raise AccountingError("集团政策不存在或无权访问", 404)
        if (policy["scope_type"] or "company") != "group":
            raise AccountingError("只有集团政策可以授权给其他企业", 409)
        if policy["status"] != "approved":
            raise AccountingError("只有已批准的集团政策可以授权", 409)
        if policy["company_id"] == grantee:
            raise AccountingError("集团政策只能授权给其他企业", 422)
        AccessControl().company(conn, actor, policy["company_id"], manage=True)
        target = conn.execute(
            "SELECT c.id FROM companies c JOIN firm_clients fc ON fc.company_id=c.id "
            "WHERE c.id=? AND fc.firm_id=? AND fc.status='active'",
            (grantee, actor.firm_id),
        ).fetchone()
        if not target:
            raise AccountingError("被授权企业不存在或不属于本事务所", 404)
        company_id = policy["company_id"]
    with db.transaction(
        write=True, actor=actor, company_id=company_id, write_scope="company"
    ) as conn:
        row = conn.execute(
            "SELECT * FROM assistant_rule_proposals WHERE id=? AND firm_id=?",
            (policy_id, actor.firm_id),
        ).fetchone()
        if not row:
            raise AccountingError("集团政策不存在或无权访问", 404)
        AccessControl().company(conn, actor, row["company_id"], manage=True)
        if (row["scope_type"] or "company") != "group" or row["status"] != "approved":
            raise AccountingError("只有已批准的集团政策可以授权", 409)
        existing = conn.execute(
            "SELECT id FROM assistant_group_policy_grants WHERE policy_id=? "
            "AND grantee_company_id=? AND revoked_at IS NULL",
            (policy_id, grantee),
        ).fetchone()
        if existing:
            raise AccountingError("该集团政策已授权给目标企业", 409)
        grant_id = uuid.uuid4().hex
        conn.execute(
            "INSERT INTO assistant_group_policy_grants "
            "(id,firm_id,company_id,policy_id,grantor_company_id,grantee_company_id,"
            "granted_by,granted_at,expires_at,revoked_by,revoked_at,revocation_reason) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                grant_id,
                actor.firm_id,
                row["company_id"],
                policy_id,
                row["company_id"],
                grantee,
                actor.user_id,
                stamp,
                expiry_text,
                None,
                None,
                "",
            ),
        )
        _audit(
            conn,
            actor,
            "assistant.group_policy.grant",
            row["company_id"],
            grant_id,
            {
                "policy_id": policy_id,
                "grantee_company_id": grantee,
                "expires_at": expiry_text,
            },
            now=now,
        )
        created = conn.execute(
            "SELECT * FROM assistant_group_policy_grants WHERE id=?", (grant_id,)
        ).fetchone()
    return _grant_view(created, now_dt=now_dt)


def revoke_group_policy(actor, grant_id, reason, *, db, now=None):
    text = str(reason or "").strip()
    if len(text) < 2:
        raise AccountingError("撤销集团政策授权必须填写原因", 422)
    stamp = _now(now)
    now_dt = _parse_ts(stamp, "当前时间")
    with db.transaction(actor=actor) as conn:
        head = conn.execute(
            "SELECT * FROM assistant_group_policy_grants WHERE id=? AND firm_id=?",
            (grant_id, actor.firm_id),
        ).fetchone()
        if not head:
            raise AccountingError("集团政策授权不存在或无权访问", 404)
        company_id = head["company_id"]
    with db.transaction(
        write=True, actor=actor, company_id=company_id, write_scope="company"
    ) as conn:
        row = conn.execute(
            "SELECT * FROM assistant_group_policy_grants WHERE id=? AND firm_id=?",
            (grant_id, actor.firm_id),
        ).fetchone()
        if not row:
            raise AccountingError("集团政策授权不存在或无权访问", 404)
        AccessControl().company(conn, actor, row["company_id"], manage=True)
        if row["revoked_at"] is not None:
            raise AccountingError("该集团政策授权已撤销", 409)
        conn.execute(
            "UPDATE assistant_group_policy_grants SET revoked_by=?,revoked_at=?,"
            "revocation_reason=? WHERE id=?",
            (actor.user_id, stamp, text, grant_id),
        )
        _audit(
            conn,
            actor,
            "assistant.group_policy.revoke",
            row["company_id"],
            grant_id,
            {
                "policy_id": row["policy_id"],
                "grantee_company_id": row["grantee_company_id"],
                "reason": text,
            },
            now=now,
        )
        updated = conn.execute(
            "SELECT * FROM assistant_group_policy_grants WHERE id=?", (grant_id,)
        ).fetchone()
    return _grant_view(updated, now_dt=now_dt)


def _canonical_payload(value):
    payload = _json(value) if isinstance(value, str) else (value or {})
    return json.dumps(payload or {}, ensure_ascii=False, sort_keys=True)


def governance_overview(actor, company_id, *, db, book_id=None, period=None, now=None):
    """五类受控记忆盘点：任务上下文/个人偏好/企业规则/集团政策/历史案例。"""
    stamp = _now(now)
    now_dt = _parse_ts(stamp, "当前时间")
    requested_book = str(book_id).strip() if book_id else None
    with db.transaction(actor=actor) as conn:
        AccessControl().company(conn, actor, company_id)
        # A company member without a grant on the requested book keeps the
        # company-level overview entry, but never enlarges into book-scoped
        # memory (which could otherwise leak a book-bound rule or sample).
        requested_book_accessible = bool(
            requested_book and _book_readable(conn, actor, requested_book, company_id)
        )
        book = requested_book if requested_book_accessible else None
        resolution = resolve_rules(
            conn,
            actor,
            company_id,
            book_id=book,
            period=period,
            now=stamp,
        )
        try:
            AccessControl().company(conn, actor, company_id, manage=True)
            can_manage = True
        except AccountingError:
            can_manage = False
        active_ids = {rule["id"] for rule in resolution["rules"]}
        conflict_ids = {
            item["id"]
            for conflict in resolution["conflicts"]
            for item in conflict.get("candidates") or []
        }
        excluded_map = {
            item["id"]: item.get("reason") or "excluded" for item in resolution["excluded"]
        }
        own_rows = conn.execute(
            "SELECT * FROM assistant_rule_proposals WHERE firm_id=? AND company_id=? "
            "ORDER BY rule_key,version DESC,id",
            (actor.firm_id, company_id),
        ).fetchall()
        company_rules = []
        for row in own_rows:
            value = dict(row)
            bound = value.get("book_id")
            if bound and (
                not book or bound != book or not _book_readable(conn, actor, bound, company_id)
            ):
                continue
            rule = _rule(value)
            rule_id = rule["id"]
            if rule_id in active_ids:
                state = "active"
            elif rule_id in conflict_ids:
                state = "conflict"
            elif rule_id in excluded_map:
                state = excluded_map[rule_id]
            else:
                state = "not_applicable"
            rule["resolution_state"] = state
            rule["lifecycle"] = {
                "status": rule.get("status"),
                "scope_type": rule.get("scope_type") or "company",
                "version": rule.get("version"),
                "source_type": rule.get("source_type") or "manual",
                "source_ref": rule.get("source_ref") or "",
                "owner_id": rule.get("owner_id"),
                "proposed_by": rule.get("proposed_by"),
                "approved_by": rule.get("approved_by"),
                "approved_at": rule.get("approved_at"),
                "effective_from": rule.get("effective_from"),
                "expires_at": rule.get("expires_at"),
                "book_id": rule.get("book_id"),
                "period_from": rule.get("period_from"),
                "period_to": rule.get("period_to"),
                "retired_by": rule.get("retired_by"),
                "retired_at": rule.get("retired_at"),
                "invalidation_reason": rule.get("invalidation_reason") or "",
                "evaluation_state": rule.get("evaluation_state") or "not_evaluated",
            }
            company_rules.append(rule)

        grant_select = (
            "SELECT g.id AS grant_id,g.firm_id AS grant_firm_id,"
            "g.company_id AS grant_company_id,g.policy_id,"
            "g.grantor_company_id,g.grantee_company_id,"
            "g.granted_by AS grant_granted_by,g.granted_at AS grant_granted_at,"
            "g.expires_at AS grant_expires_at,g.revoked_by AS grant_revoked_by,"
            "g.revoked_at AS grant_revoked_at,"
            "g.revocation_reason AS grant_revocation_reason,"
            "p.company_id AS policy_company_id,p.rule_key AS policy_rule_key,"
            "p.title AS policy_title,p.version AS policy_version,"
            "p.status AS policy_status,p.scope_type AS policy_scope_type,"
            "p.book_id AS policy_book_id,p.period_from AS policy_period_from,"
            "p.period_to AS policy_period_to,p.effective_from AS policy_effective_from,"
            "p.expires_at AS policy_expires_at,p.payload_json AS policy_payload_json,"
            "p.source_type AS policy_source_type,p.source_ref AS policy_source_ref,"
            "p.owner_id AS policy_owner_id,p.approved_by AS policy_approved_by,"
            "p.approved_at AS policy_approved_at,"
            "p.invalidation_reason AS policy_invalidation_reason "
            "FROM assistant_group_policy_grants g "
            "JOIN assistant_rule_proposals p ON p.id=g.policy_id AND p.firm_id=g.firm_id "
        )
        outbound_rows = conn.execute(
            grant_select + "WHERE g.firm_id=? AND g.grantor_company_id=? "
            "ORDER BY g.granted_at DESC,g.id DESC",
            (actor.firm_id, company_id),
        ).fetchall()
        inbound_rows = conn.execute(
            grant_select
            + "WHERE g.firm_id=? AND g.grantee_company_id=? AND g.grantor_company_id<>? "
            "ORDER BY g.granted_at DESC,g.id DESC",
            (actor.firm_id, company_id, company_id),
        ).fetchall()

        def _grant_visible(row):
            bound = row["policy_book_id"]
            if not bound:
                return True
            return bool(book and bound == book and _book_readable(conn, actor, bound, company_id))

        outbound_rows = [row for row in outbound_rows if _grant_visible(row)]
        inbound_rows = [row for row in inbound_rows if _grant_visible(row)]

    def grant_base(row):
        grant = _grant_view(
            {
                "id": row["grant_id"],
                "firm_id": row["grant_firm_id"],
                "company_id": row["grant_company_id"],
                "policy_id": row["policy_id"],
                "grantor_company_id": row["grantor_company_id"],
                "grantee_company_id": row["grantee_company_id"],
                "granted_by": row["grant_granted_by"],
                "granted_at": row["grant_granted_at"],
                "expires_at": row["grant_expires_at"],
                "revoked_by": row["grant_revoked_by"],
                "revoked_at": row["grant_revoked_at"],
                "revocation_reason": row["grant_revocation_reason"],
            },
            now_dt=now_dt,
        )
        policy_meta = {
            "id": row["policy_id"],
            "rule_key": row["policy_rule_key"],
            "title": row["policy_title"],
            "version": row["policy_version"],
            "status": row["policy_status"],
            "scope_type": row["policy_scope_type"] or "group",
            "company_id": row["policy_company_id"],
            "book_id": row["policy_book_id"],
            "period_from": row["policy_period_from"],
            "period_to": row["policy_period_to"],
            "effective_from": row["policy_effective_from"],
            "expires_at": row["policy_expires_at"],
            "source_type": row["policy_source_type"] or "group_policy",
            "source_ref": row["policy_source_ref"] or "",
            "owner_id": row["policy_owner_id"],
            "approved_by": row["policy_approved_by"],
            "approved_at": row["policy_approved_at"],
            "invalidation_reason": row["policy_invalidation_reason"] or "",
        }
        return grant, policy_meta

    outbound = []
    for row in outbound_rows:
        grant, policy_meta = grant_base(row)
        policy_id = row["policy_id"]
        if grant["status"] != "active":
            state = grant["status"]
        elif policy_id in active_ids:
            state = "active"
        elif policy_id in conflict_ids:
            state = "conflict"
        else:
            state = excluded_map.get(policy_id, "not_active")
        outbound.append(
            {
                **grant,
                "grant_id": grant["id"],
                "policy_id": policy_id,
                "policy": policy_meta,
                "origin_company_id": row["policy_company_id"],
                "resolution_state": state,
                "is_active": state == "active",
            }
        )

    inbound = []
    for row in inbound_rows:
        grant, policy_meta = grant_base(row)
        policy_id = row["policy_id"]
        if grant["status"] != "active":
            state = grant["status"]
        elif policy_id in active_ids:
            state = "active"
        elif policy_id in conflict_ids:
            state = "conflict"
        else:
            state = excluded_map.get(policy_id, "not_active")
        active = state == "active"
        inbound.append(
            {
                **grant,
                "grant_id": grant["id"],
                "policy_id": policy_id,
                "policy": policy_meta,
                "payload": (_json(row["policy_payload_json"]) or {}) if active else None,
                "origin_company_id": row["policy_company_id"],
                "resolution_state": state,
                "is_active": active,
                "authorization": {
                    "grantor_company_id": row["grantor_company_id"],
                    "grantee_company_id": row["grantee_company_id"],
                    "granted_by": row["grant_granted_by"],
                    "granted_at": row["grant_granted_at"],
                    "expires_at": row["grant_expires_at"],
                    "revoked_at": row["grant_revoked_at"],
                    "revocation_reason": row["grant_revocation_reason"],
                },
            }
        )

    with db.transaction(actor=actor) as conn:
        pref_rows = conn.execute(
            "SELECT pref_key,pref_value,updated_at FROM assistant_preferences "
            "WHERE firm_id=? AND company_id=? AND user_id=? ORDER BY pref_key",
            (actor.firm_id, company_id, actor.user_id),
        ).fetchall()
        sample_filter = ""
        sample_args = [actor.firm_id, company_id]
        if book:
            sample_filter = " AND book_id=?"
            sample_args.append(book)
        else:
            # Company-only overview never expands to book-scoped history.
            sample_filter = " AND 1=0"
        sample_total = conn.execute(
            "SELECT COUNT(*) AS total FROM learning_samples WHERE firm_id=? AND company_id=?"
            + sample_filter,
            tuple(sample_args),
        ).fetchone()["total"]
        sample_rows = conn.execute(
            "SELECT id,book_id,period,corrected,reviewed_by,approved_version,created_at "
            "FROM learning_samples WHERE firm_id=? AND company_id=?"
            + sample_filter
            + " ORDER BY created_at DESC,id DESC LIMIT 50",
            tuple(sample_args),
        ).fetchall()

    if requested_book and not requested_book_accessible:
        book_scope_notice = (
            "指定账套不在当前账号的读取权限范围内，未返回任何账套级记忆；仅展示公司级信息。"
        )
    elif not requested_book:
        book_scope_notice = "未指定账套：仅展示公司级记忆，不自动包含任何账套绑定规则或历史案例。"
    else:
        book_scope_notice = "已按指定账套的读取权限展示记忆范围。"

    return {
        "schema": "opt12-memory-governance-v1",
        "firm_id": actor.firm_id,
        "company_id": company_id,
        "book_id": book,
        "requested_book_id": requested_book,
        "requested_book_accessible": (requested_book_accessible if requested_book else None),
        "book_scope_notice": book_scope_notice,
        "period": _check_period(period, "当前期间") if period else None,
        "as_of": stamp,
        "can_manage": can_manage,
        "categories": {
            "task_context": {
                "key": "task_context",
                "label": "任务上下文",
                "persistence": "ephemeral",
                "is_persistent": False,
                "is_fact": False,
                "requires_human_review": False,
                "items": [],
                "boundary": "仅本次任务临时使用，不写入长期记忆；每次调查重新读取来源事实。",
            },
            "personal_preferences": {
                "key": "personal_preferences",
                "label": "个人偏好",
                "persistence": "personal",
                "is_persistent": True,
                "display_only": True,
                "affects_amounts": False,
                "affects_permissions": False,
                "is_fact": False,
                "requires_human_review": False,
                "items": [
                    {
                        "key": row["pref_key"],
                        "value": row["pref_value"],
                        "updated_at": row["updated_at"],
                    }
                    for row in pref_rows
                ],
                "boundary": "仅归属本人，只影响排序与展示，不参与金额、结论与权限。",
            },
            "company_rules": {
                "key": "company_rules",
                "label": "企业规则",
                "persistence": "company",
                "is_persistent": True,
                "is_fact": False,
                "requires_human_review": True,
                "items": company_rules,
                "boundary": "规则只承载路由与提示，不替代当前事实，也不含金额或阈值；须由有权者提议、另一人批准，并受范围、期间、版本与有效期约束。",
            },
            "group_policies": {
                "key": "group_policies",
                "label": "集团政策",
                "persistence": "group",
                "is_persistent": True,
                "is_fact": False,
                "requires_human_review": True,
                "outbound": outbound,
                "inbound": inbound,
                "boundary": "集团政策仅对已授权、未撤销、未过期且不冲突的目标企业生效；撤销后立即停止命中，授权记录留痕不可删除。",
            },
            "historical_cases": {
                "key": "historical_cases",
                "label": "历史案例",
                "persistence": "company",
                "is_persistent": True,
                "advisory_only": True,
                "is_fact": False,
                "requires_human_review": True,
                "total": sample_total,
                "items": [
                    {
                        "id": row["id"],
                        "book_id": row["book_id"],
                        "period": row["period"],
                        "corrected": bool(row["corrected"]),
                        "reviewed_by": row["reviewed_by"],
                        "approved_version": row["approved_version"],
                        "created_at": row["created_at"],
                        "advisory_only": True,
                        "is_fact": False,
                        "requires_human_review": True,
                    }
                    for row in sample_rows
                ],
                "boundary": "仅作为建议参考，不自动成为规则，不作为当前事实，必须经人工审核后才能转为规则候选并再次审批。",
            },
        },
        "resolution": resolution,
        "boundaries": [
            "每项规则与集团政策均按企业、账套、期间、版本、有效期、审核与撤销治理；跨企业仅通过显式授权共享。",
            "个人偏好与任务上下文不参与金额、结论与权限；历史案例不是事实。",
            "冲突规则不投票、不自动择优，全部不采用并说明原因。",
        ],
    }


def propose_rule_from_correction(
    actor,
    sample_id,
    *,
    db,
    rule_key=None,
    title=None,
    payload=None,
    owner_id=None,
    effective_from=None,
    expires_at=None,
    book_id=None,
    period_from=None,
    period_to=None,
    now=None,
):
    """把已审核修正样本转为候选规则并做离线评测；绝不自动批准或发布。"""
    sample_key = str(sample_id or "").strip()
    if not sample_key:
        raise AccountingError("必须提供历史案例标识", 422)
    with db.transaction(actor=actor) as conn:
        sample = conn.execute(
            "SELECT * FROM learning_samples WHERE id=? AND firm_id=?",
            (sample_key, actor.firm_id),
        ).fetchone()
        if not sample:
            raise AccountingError("历史案例不存在或无权访问", 404)
        company_id = sample["company_id"]
        AccessControl().company(conn, actor, company_id, manage=True)
        if not _book_memory_allowed(conn, actor, sample["book_id"], company_id):
            raise AccountingError("当前账号无权访问该历史案例所属账套", 403)
        if not sample["reviewed_by"] or not sample["approved_version"]:
            raise AccountingError("历史案例尚未完成人工审核，不能转为规则候选", 409)
        draft = conn.execute(
            "SELECT status,version,approved_by FROM drafts WHERE id=? AND book_id=?",
            (sample["draft_id"], sample["book_id"]),
        ).fetchone()
        if (
            not draft
            or draft["status"] != "approved"
            or int(draft["version"]) != int(sample["approved_version"])
            or draft["approved_by"] != sample["reviewed_by"]
        ):
            raise AccountingError("历史案例缺少已审核的修订记录，不能转为规则候选", 409)
        default_key = "correction_" + re.sub(r"[^a-z0-9]", "", sample_key.lower())[:8]
        default_title = f"修正经验 {sample['period']}"
        period_default = sample["period"]
        book_default = sample["book_id"]
    chosen_key = rule_key or default_key
    chosen_title = title or default_title
    chosen_payload = payload
    if chosen_payload is None:
        chosen_payload = {
            "note": "来自已审核修正样本的处理经验，仅作人工提示，不替代当前事实",
            "priority": 10,
        }
    proposal = propose_rule(
        actor,
        company_id,
        chosen_key,
        chosen_title,
        chosen_payload,
        db=db,
        effective_from=effective_from,
        expires_at=expires_at,
        scope_type="company",
        book_id=book_id if book_id is not None else book_default,
        period_from=period_from if period_from is not None else period_default,
        period_to=period_to if period_to is not None else period_default,
        owner_id=owner_id,
        source_type="correction",
        source_ref=f"learning_sample:{sample_key}",
        now=now,
    )
    evaluated = evaluate_rule_candidate_offline(actor, proposal["id"], db=db, now=now)
    return {
        "proposal": evaluated,
        "evaluation": evaluated["evaluation"],
        "sample_id": sample_key,
        "applied": False,
        "requires_human_approval": True,
    }


def evaluate_rule_candidate_offline(actor, proposal_id, *, db, now=None):
    """确定性离线校验候选规则；结果仅用于人工审批参考，不代表真实模型准确率。"""
    stamp = _now(now)
    with db.transaction(actor=actor) as conn:
        head = _proposal_row(conn, actor, proposal_id)
        AccessControl().company(conn, actor, head["company_id"], manage=True)
        if head["book_id"] and not _book_memory_allowed(
            conn, actor, head["book_id"], head["company_id"]
        ):
            raise AccountingError("当前账号无权访问该规则绑定的账套", 403)
        row = dict(head)
        checks = []

        def add(code, ok, detail):
            checks.append(
                {
                    "code": code,
                    "status": "passed" if ok else "failed",
                    "detail": detail,
                }
            )

        try:
            _validate_payload(_json(row.get("payload_json")) or {})
            add("payload_valid", True, "规则内容仅含路由与提示字段，不含金额或阈值")
        except AccountingError as failure:
            add("payload_valid", False, str(failure))

        scope = row.get("scope_type") or "company"
        source = row.get("source_type") or "manual"
        scope_ok = (
            scope in SCOPE_TYPES
            and source in SOURCE_TYPES
            and ((scope == "group") == (source == "group_policy"))
        )
        add(
            "scope_valid",
            scope_ok,
            "范围与来源一致" if scope_ok else "范围与来源不一致或取值不合法",
        )

        try:
            _validate_window(row.get("effective_from"), row.get("expires_at"))
            add("validity_window", True, "生效与过期时间顺序合法")
        except AccountingError as failure:
            add("validity_window", False, str(failure))

        try:
            _validate_period_window(row.get("period_from"), row.get("period_to"))
            add("period_window", True, "适用期间格式与顺序合法")
        except AccountingError as failure:
            add("period_window", False, str(failure))

        book_id = row.get("book_id")
        if book_id:
            book = conn.execute(
                "SELECT company_id FROM books WHERE id=? AND firm_id=?",
                (book_id, actor.firm_id),
            ).fetchone()
            book_ok = bool(book and book["company_id"] == row["company_id"] and scope != "group")
            add(
                "book_scope",
                book_ok,
                "适用账套属于本企业"
                if book_ok
                else "适用账套不存在、不属于本企业或集团政策绑定了账套",
            )
        else:
            add("book_scope", True, "未限定单一账套")

        source_ok = True
        source_detail = ""
        if source == "correction":
            prefix = "learning_sample:"
            ref = row.get("source_ref") or ""
            sample_id = ref[len(prefix) :] if ref.startswith(prefix) else ""
            sample = None
            if sample_id:
                sample = conn.execute(
                    "SELECT * FROM learning_samples WHERE id=? AND firm_id=? AND company_id=?",
                    (sample_id, actor.firm_id, row["company_id"]),
                ).fetchone()
                draft = None
                if sample:
                    draft = conn.execute(
                        "SELECT status,version,approved_by FROM drafts WHERE id=? AND book_id=?",
                        (sample["draft_id"], sample["book_id"]),
                    ).fetchone()
                source_ok = bool(
                    sample
                    and draft
                    and sample["reviewed_by"]
                    and draft["status"] == "approved"
                    and int(draft["version"]) == int(sample["approved_version"])
                    and draft["approved_by"] == sample["reviewed_by"]
                )
            else:
                source_ok = False
            source_detail = (
                "修正来源已关联经人工审核的历史案例"
                if source_ok
                else "修正来源缺少已审核的历史案例依据"
            )
        elif source == "manual":
            source_detail = "人工提议须由另一人批准"
        else:
            source_detail = "集团政策须由另一人批准并逐企业授权"
        add("source_verified", source_ok, source_detail)

        owner_id = row.get("owner_id") or row.get("proposed_by")
        member = conn.execute(
            "SELECT 1 FROM memberships WHERE firm_id=? AND user_id=? "
            "UNION ALL SELECT 1 FROM company_memberships WHERE company_id=? AND user_id=? "
            "LIMIT 1",
            (actor.firm_id, owner_id, row["company_id"], owner_id),
        ).fetchone()
        add(
            "owner_valid",
            bool(member),
            "责任人属于本事务所" if member else "责任人不在本事务所",
        )

        others = conn.execute(
            "SELECT id,version,payload_json FROM assistant_rule_proposals "
            "WHERE firm_id=? AND company_id=? AND rule_key=? AND status='approved' AND id<>?",
            (actor.firm_id, row["company_id"], row["rule_key"], proposal_id),
        ).fetchall()
        own_canonical = _canonical_payload(row.get("payload_json"))
        different = [
            other for other in others if _canonical_payload(other["payload_json"]) != own_canonical
        ]
        add(
            "conflict_free",
            not different,
            "未与已生效同名规则冲突"
            if not different
            else "同名规则已有不同定义的生效版本，存在冲突",
        )

    failed = [check for check in checks if check["status"] == "failed"]
    passed = not failed
    evaluation = {
        "passed": passed,
        "evaluator": "offline_deterministic_v1",
        "checks": checks,
        "metrics": {
            "total": len(checks),
            "passed": len(checks) - len(failed),
            "failed": len(failed),
        },
        "evaluated_at": stamp,
        "disclaimer": "离线确定性校验只验证候选规则的结构、范围与来源依据，不代表真实模型准确率，也不自动批准或发布。",
    }
    state = "passed" if passed else "failed"
    with db.transaction(
        write=True, actor=actor, company_id=head["company_id"], write_scope="company"
    ) as conn:
        row = _proposal_row(conn, actor, proposal_id)
        AccessControl().company(conn, actor, row["company_id"], manage=True)
        if row["status"] != "proposed":
            raise AccountingError("只有待批准的规则候选可以离线评测", 409)
        conn.execute(
            "UPDATE assistant_rule_proposals SET evaluation_state=?,evaluation_json=?,"
            "state_version=state_version+1,updated_at=? WHERE id=?",
            (
                state,
                json.dumps(evaluation, ensure_ascii=False, sort_keys=True),
                stamp,
                proposal_id,
            ),
        )
        _audit(
            conn,
            actor,
            "assistant.rule.evaluate_offline",
            row["company_id"],
            proposal_id,
            {
                "rule_key": row["rule_key"],
                "version": row["version"],
                "passed": passed,
                "failed_checks": [check["code"] for check in failed],
            },
            now=now,
        )
        updated = conn.execute(
            "SELECT * FROM assistant_rule_proposals WHERE id=?", (proposal_id,)
        ).fetchone()
    result = _rule(updated)
    result["evaluation"] = evaluation
    return result


def suggest_rule_from_correction(correction, *, company_id=None):
    """一次人工更正只生成「是否提议为规则」的建议，绝不自动生效。"""
    text = str((correction or {}).get("note") or "").strip()
    if not text:
        return {"applied": False, "suggestion": None}
    return {
        "applied": False,
        "requires_human_proposal": True,
        "company_id": company_id,
        "suggestion": {
            "rule_key": "correction_suggestion",
            "title": text[:60],
            "payload": {"note": text[:200], "priority": 10},
            "reason": "一次人工更正不等于企业规则，需要有权者提交并由另一人批准",
        },
    }


def _audit(conn, actor, action, company_id, object_id, details, *, now=None):
    conn.execute(
        "INSERT INTO audit_events "
        "(firm_id,book_id,user_id,action,object_id,details,created_at,company_id) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (
            actor.firm_id,
            None,
            actor.user_id,
            action,
            object_id,
            json.dumps(details, ensure_ascii=False, sort_keys=True),
            _now(now),
            company_id,
        ),
    )
