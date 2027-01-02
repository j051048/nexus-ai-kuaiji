"""Supplementary, read-only rollout checks for the current legal entity and period."""

import json

from ..accounting.book_permissions import permissions_view
from ..accounting.domain import AccountingError
from ..accounting.review_delegations import ReviewDelegationService
from ..opening.foundation import _facts, active_config, archives_for


def suggestions(sources, accounts, mappings, period):
    mapped = {r["book_account_code"] for r in mappings}
    result = []
    for source in sources:
        if source["code"] in mapped:
            continue
        candidates = [
            a
            for a in accounts
            if a["status"] == "active"
            and a["is_leaf"]
            and a["effective_from"] <= period
            and (not a["effective_to"] or a["effective_to"] >= period)
            and all(source[k] == a[k] for k in ("name", "category", "normal_balance"))
            and set(json.loads(source["auxiliary_requirements"]))
            == set(a["auxiliary_requirements"])
        ]
        if len(candidates) == 1:
            item = candidates[0]
            result.append(
                dict(
                    code=source["code"],
                    name=source["name"],
                    target=item["code"],
                    account_id=item["id"],
                    version=item["current_version"],
                )
            )
    return result


def _staff(conn, bid):
    names = {
        "archive_manager": "档案管理",
        "accounting_operator": "核算会计",
        "tax_operator": "税务会计",
        "funds_operator": "出纳",
        "review_supervisor": "复核主管",
    }
    users = {role: set() for role in names}
    for row in conn.execute(
        "SELECT a.user_id,a.role AS access_role,m.role AS firm_role,d.role,p.can_edit,p.can_review, "
        "EXISTS(SELECT 1 FROM book_document_voucher_roles v WHERE v.book_id=a.book_id "
        "AND v.user_id=a.user_id AND v.role='voucher_maker' AND v.state='active') AS maker "
        "FROM effective_book_access a JOIN users u ON u.id=a.user_id AND u.active=1 "
        "JOIN memberships m ON m.firm_id=a.firm_id AND m.user_id=a.user_id AND m.role IN ('operator','reviewer') "
        f"JOIN {permissions_view(conn)} p ON p.book_id=a.book_id AND p.user_id=a.user_id "
        "LEFT JOIN book_duty_roles d ON d.book_id=a.book_id AND d.user_id=a.user_id AND d.state='active' WHERE a.book_id=?",
        (bid,),
    ).fetchall():
        role = row["role"]
        if (
            row["access_role"] == "reviewer"
            and row["can_review"]
            and not row["maker"]
            and role in (None, "independent_reviewer", "review_supervisor")
        ):
            users["review_supervisor"].add(row["user_id"])
        elif (
            role == "archive_manager"
            and row["firm_role"] == "reviewer"
            and not row["maker"]
            and not row["can_review"]
        ):
            users[role].add(row["user_id"])
        elif (
            role in {"accounting_operator", "tax_operator", "funds_operator"}
            and row["can_edit"]
            and not row["can_review"]
            and bool(row["maker"]) == (role == "accounting_operator")
        ):
            users[role].add(row["user_id"])
    # Do not count the same account as two independent operators.
    return [
        names[k]
        for k, ids in users.items()
        if not ids.difference(*(v for role, v in users.items() if role != k))
    ]


def rollout(service, conn, actor, book, period, ledger, mode, base):
    bid = book["id"]
    facts = _facts(conn, bid) if ledger else {}
    policy = facts.get("policy")
    accounts = facts.get("accounts", [])
    maps = facts.get("mappings", [])
    sources = conn.execute(
        "SELECT code,name,category,normal_balance,auxiliary_requirements FROM accounts WHERE book_id=? AND active=1 ORDER BY code",
        (bid,),
    ).fetchall()
    chart = {a["id"]: a for a in accounts}
    current = {
        r["book_account_code"]
        for r in maps
        if (item := chart.get(r["account_id"]))
        and item["status"] == "active"
        and item["is_leaf"]
        and item["current_version"] == r["account_version"]
        and item["effective_from"] <= period
        and (not item["effective_to"] or item["effective_to"] >= period)
        and set(item["auxiliary_requirements"]) == set(r["auxiliary_requirements"])
    }
    active = [r for r in sources if r["code"] not in current]
    required = {dim for r in sources for dim in json.loads(r["auxiliary_requirements"])}
    archives = archives_for(conn, actor, book)
    absent = sorted(required - {r["kind"] for r in archives if r["active"]})
    missing = _staff(conn, bid)
    reserves = []
    if service.admin.access.firm_role(conn, actor) in {"owner", "admin"}:
        reserves = ReviewDelegationService(service.db).eligible_reserves(conn, actor, bid)

    def exists(sql, *params):
        return bool(conn.execute(sql, (bid, *params)).fetchone())

    configured = exists("SELECT 1 FROM journal_templates WHERE book_id=? AND active=1")
    trial = exists(
        "SELECT 1 FROM fsc_import_envelopes WHERE book_id=? AND period=? AND company_id=? "
        "AND source_system='industry_original' AND status='confirmed' AND created_by<>confirmed_by",
        period,
        book["company_id"],
    )
    compared = exists(
        "SELECT 1 FROM tplus_recon_tasks WHERE book_id=? AND period=? AND company_id=? AND frequency='monthly' "
        "AND source_type='tplus_report' AND status='signed' AND signed_run_id=latest_run_id AND latest_balanced=1 AND latest_diff_count=0",
        period,
        book["company_id"],
    )
    try:
        enabled = bool(ledger and active_config(conn, book))
    except AccountingError as e:
        if e.status != 409:
            raise
        enabled = False
    steps = []

    def add(code, title, condition, **extra):
        steps.append(dict(id=code, title=title, complete=bool(condition), **extra))

    add("book", "创建单位及账套", True)
    add(
        "policy",
        "选择制度并核准本期政策",
        policy and policy["approved_by"] and not policy["is_synthetic"],
    )
    add("directory", "导入科目和辅助档案", accounts and sources and not absent, missing=absent)
    add("mapping", "核对科目映射", sources and not active, unmapped=len(active))
    add(
        "opening",
        "核平并绑定本期期初",
        facts.get("opening") and policy and facts["opening"]["policy_id"] == policy["id"],
    )
    add("rules", "复用并核准制单模板", configured)
    add("team", "落实五岗与独立复核", mode != "single_operator" and not missing, missing=missing)
    add("reserve", "核对可用替补", reserves)
    add("sample", "上传样表并独立核对", trial)
    add("comparison", "复核原系统月报比对与账套启用", compared and enabled)
    return dict(
        steps=steps,
        ready=base and all(s["complete"] for s in steps),
        suggestions=suggestions(sources, accounts, maps, period)[:100],
        activated=enabled,
        compared=compared,
    )
