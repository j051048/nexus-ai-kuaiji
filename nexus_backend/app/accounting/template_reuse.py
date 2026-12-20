"""Detached journal rule candidates. Only structure can cross a company boundary."""

import json
import re

from pydantic import Field, StrictBool, StrictStr

from .catalog_models import TemplateUpdate
from .domain import AccountingError
from .models import InputModel
from .service import fingerprint, now


class CopyDecision(InputModel):
    expected_version: int = Field(strict=True, ge=1)
    approve: StrictBool
    reason: StrictStr = Field(min_length=3, max_length=200)


def structure(data):
    return {
        key: data.get(key)
        for key in ("business_type", "direction", "category", "payment_status", "lines")
    }


def _codes(rule):
    return sorted({line["account_code"] for line in rule["lines"]})


def _accounts(conn, book_id):
    from ..opening.foundation import _basis

    rows = conn.execute(
        "SELECT code,name,category,normal_balance,active,auxiliary_requirements,version FROM accounts WHERE book_id=?",
        (book_id,),
    ).fetchall()
    return _basis(conn, book_id), {r["code"]: dict(r) for r in rows}


def _stamp(accounts, rule):
    basis, chart = accounts
    return fingerprint([basis, rule, [chart.get(code) for code in _codes(rule)]])


def _compare(rule, source, target):
    issues = []
    for code in _codes(rule):
        old = source.get(code)
        new = target.get(code)
        if not old or not old["active"] or not new or not new["active"]:
            issues.append(f"科目 {code} 缺失或已停用")
        elif any(old[k] != new[k] for k in ("category", "normal_balance", "name")):
            issues.append(f"科目 {code} 名称、分类或余额方向不一致")
        elif set(json.loads(old["auxiliary_requirements"])) != set(
            json.loads(new["auxiliary_requirements"])
        ):
            issues.append(f"科目 {code} 辅助核算要求不同，请分别核对")
    return issues


def _conflict(rule, other):
    # A tie in CatalogService.generate_in_transaction for at least one common payload.
    fields = ("category", "payment_status")
    return (
        rule["business_type"] == other["business_type"]
        and rule["direction"] == other["direction"]
        and all(not rule[k] or not other[k] or rule[k] == other[k] for k in fields)
        and sum(bool(rule[k]) for k in fields) == sum(bool(other[k]) for k in fields)
    )


def _legacy(row):
    return (
        not row["active"]
        and row["current_version"] == 1
        and re.fullmatch(r"待核对 · [a-f0-9]{10}", json.loads(row["definition"])["name"])
        is not None
    )


def _copies(conn, book_id):
    return {
        r["template_id"]: r
        for r in conn.execute(
            "SELECT * FROM journal_template_copies WHERE book_id=?", (book_id,)
        ).fetchall()
    }


def _formal_issues(conn, book_id):
    # Formal mappings are optional during setup. An existing mapping must remain valid.
    from ..opening.foundation import _facts

    facts = _facts(conn, book_id)
    chart = {a["id"]: a for a in facts["accounts"]}
    period = facts["book"]["period"]
    issues = {}
    for mapping in facts["mappings"]:
        formal = chart.get(mapping["account_id"])
        code = mapping["book_account_code"]
        if (
            not formal
            or not formal["is_leaf"]
            or formal["status"] != "active"
            or formal["current_version"] != mapping["account_version"]
            or formal["effective_from"] > period
            or (formal["effective_to"] and formal["effective_to"] < period)
        ):
            issues[code] = f"{code} 请映射到本期有效的末级科目"
        elif set(formal["auxiliary_requirements"]) != set(mapping["auxiliary_requirements"]):
            issues[code] = f"{code} 制单科目与正式科目辅助核算不一致"
    return issues


def compare_templates(catalog, conn, source, target, rows):
    source_accounts = _accounts(conn, source["id"])
    target_accounts = _accounts(conn, target["id"])
    mappings = {**_formal_issues(conn, source["id"]), **_formal_issues(conn, target["id"])}
    copies = _copies(conn, target["id"])
    existing = set()
    active = []
    for row in catalog._templates(conn, target["id"]):
        copy = copies.get(row["id"])
        if (copy and copy["status"] == "rejected") or (not copy and _legacy(row)):
            continue
        rule = structure(json.loads(row["definition"]))
        existing.add(fingerprint(rule))
        if row["active"]:
            active.append(rule)
    frozen = list(active)
    differences = []
    incoming = []
    for row in rows:
        rule = structure(json.loads(row["definition"]))
        key = fingerprint(rule)
        issues = _compare(rule, source_accounts[1], target_accounts[1])
        issues.extend(mappings[code] for code in _codes(rule) if code in mappings)
        status = "existing" if key in existing else "new"
        if status == "new":
            if any(_conflict(rule, other) for other in active):
                issues.append("同优先级的分录规则会重复匹配，请先调整模板")
            if issues:
                status = "blocked"
            else:
                incoming.append((rule, key, _stamp(target_accounts, rule)))
                existing.add(key)
                active.append(rule)
        differences.append(
            dict(
                business_type=rule["business_type"],
                status=status,
                codes=_codes(rule),
                direction=rule["direction"],
                category=rule["category"],
                payment_status=rule["payment_status"],
                issues=issues,
            )
        )
    # Pending rows are deliberately excluded so an identical retried copy is idempotent.
    returned = sorted(key for key, value in copies.items() if value["status"] == "rejected")
    snapshot = fingerprint([source_accounts, target_accounts, frozen, returned])
    return differences, incoming, snapshot


def register_copy(conn, actor, target, template_id, digest):
    conn.execute(
        "INSERT INTO journal_template_copies(template_id,book_id,firm_id,company_id,target_digest,created_by,created_at) VALUES(?,?,?,?,?,?,?)",
        (
            template_id,
            target["id"],
            actor.firm_id,
            target["company_id"],
            digest,
            actor.user_id,
            now(),
        ),
    )


def _review_issues(rule, copy, accounts, active):
    issues = []
    if copy["target_digest"] != _stamp(accounts, rule):
        issues.append("目标科目、辅助核算或账套设置已变化，请退回后重新比较")
    if any(_conflict(rule, other) for other in active):
        issues.append("同优先级的分录规则会重复匹配，请退回核对")
    return issues


def attach_reviews(conn, actor, book, rows, templates):
    if not rows:
        return
    copies = _copies(conn, book["id"])
    active = [structure(item) for item in templates if item["active"]]
    can_manage = book["permissions"]["review"] and book["period_status"] == "open"
    accounts = None
    for row, item in zip(rows, templates):
        copy = copies.get(item["id"])
        if not copy:
            if _legacy(row):
                item["copy_review"] = dict(
                    status="legacy",
                    can_review=False,
                    own=False,
                    accounts=[],
                    issues=["历史候选缺少核对依据，请重新复制"],
                )
            continue
        if copy["status"] == "approved":
            continue
        own = copy["created_by"] == actor.user_id
        review = dict(
            status=copy["status"],
            own=own,
            can_review=can_manage and not own and copy["status"] == "pending",
            accounts=[],
            issues=[],
        )
        if copy["status"] == "pending" and can_manage:
            if accounts is None:
                accounts = _accounts(conn, book["id"])
            rule = structure(item)
            review["issues"] = _review_issues(rule, copy, accounts, active)
            for code in _codes(rule):
                account = accounts[1].get(code)
                if account:
                    review["accounts"].append(
                        dict(
                            code=code,
                            name=account["name"],
                            auxiliary=json.loads(account["auxiliary_requirements"]),
                        )
                    )
        if copy["status"] == "rejected" and can_manage:
            review["reason"] = copy["reason"]
        item["copy_review"] = review


def guard_activation(conn, book_id, definition):
    """Creating a new ID, renaming or reordering lines cannot sidestep a pending copy."""
    if not definition["active"]:
        return
    rows = conn.execute(
        "SELECT c.status,v.definition FROM journal_template_copies c "
        "JOIN journal_template_versions v ON v.template_id=c.template_id AND v.book_id=c.book_id AND v.version=1 "
        "WHERE c.book_id=? ORDER BY c.created_at DESC,c.template_id",
        (book_id,),
    ).fetchall()

    def signature(data):
        rule = structure(data)
        rule["lines"] = sorted(fingerprint(line) for line in rule["lines"])
        return rule

    expected = signature(definition)
    for row in rows:
        if signature(json.loads(row["definition"])) == expected:
            if row["status"] != "approved":
                raise AccountingError("相同分录规则需先完成复用模板独立审核", 409)
            break


def guard_edit(conn, book_id, row):
    copy = conn.execute(
        "SELECT status FROM journal_template_copies WHERE book_id=? AND template_id=?",
        (book_id, row["id"]),
    ).fetchone()
    if copy:
        if copy["status"] != "approved":
            raise AccountingError("复用模板须独立审核，不能直接修改或启用", 409)
    elif row["current_version"] == 1 and not row["active"]:
        version = conn.execute(
            "SELECT definition FROM journal_template_versions WHERE book_id=? AND template_id=? AND version=1",
            (book_id, row["id"]),
        ).fetchone()
        if version and _legacy({**dict(row), "definition": version["definition"]}):
            raise AccountingError("历史候选缺少独立审核依据，请重新复制", 409)


def decide_copy(catalog, actor, book_id, template_id, decision):
    company_id = catalog._company_of_book(actor, book_id)
    with catalog.db.transaction(
        actor=actor, write=True, company_id=company_id, write_scope="company"
    ) as conn:
        catalog._book(conn, actor, book_id, True)
        copy = conn.execute(
            "SELECT * FROM journal_template_copies WHERE firm_id=? AND company_id=? AND book_id=? AND template_id=?",
            (actor.firm_id, company_id, book_id, template_id),
        ).fetchone()
        if not copy:
            raise AccountingError("模板候选不存在或无权访问", 404)
        if copy["created_by"] == actor.user_id:
            raise AccountingError("不能审核本人复制的模板，请交另一名有权人员审核", 403)
        rows = catalog._templates(conn, book_id)
        template = next((r for r in rows if r["id"] == template_id), None)
        if (
            copy["status"] != "pending"
            or not template
            or template["active"]
            or template["current_version"] != decision.expected_version
            or decision.expected_version != 1
        ):
            raise AccountingError("模板已处理或版本变化，请刷新", 409)
        rule = structure(json.loads(template["definition"]))
        if decision.approve:
            issues = _review_issues(
                rule,
                copy,
                _accounts(conn, book_id),
                [structure(json.loads(r["definition"])) for r in rows if r["active"]],
            )
            if issues:
                raise AccountingError("；".join(issues), 409)
        status = "approved" if decision.approve else "rejected"
        result = conn.execute(
            "UPDATE journal_template_copies SET status=?,reviewed_by=?,reviewed_at=?,reason=? WHERE book_id=? AND template_id=? AND status='pending'",
            (status, actor.user_id, now(), decision.reason, book_id, template_id),
        )
        if result.rowcount != 1:
            raise AccountingError("模板已处理，请刷新", 409)
        if decision.approve:
            request = TemplateUpdate(
                **rule,
                name="复用模板 · " + fingerprint(rule)[:10],
                active=True,
                expected_version=decision.expected_version,
            )
            catalog.save_template_in_transaction(conn, actor, book_id, request, template_id)
        catalog._audit(
            conn,
            actor,
            book_id,
            "catalog.copy.approve" if decision.approve else "catalog.copy.reject",
            template_id,
            dict(
                reason=decision.reason,
                version=decision.expected_version,
                target_digest=copy["target_digest"],
            ),
        )
        return {"status": status, "id": template_id}
