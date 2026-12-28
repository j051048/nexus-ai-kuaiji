"""Read-only, manager-only qualification preview. Never grant or claim a task."""

from ..tax.filings import filing_history
from ..tax_workbench.facts import _effective_groups
from ..tplus.service import TplusService
from ..writeoff.intake import _may_register
from ..writeoff.service import WriteoffService
from .domain import Actor


def _item(kind, label, ref, people, reason, next_step, *, blocked=None):
    candidates = (
        []
        if blocked
        else [
            {
                "user_id": u["user_id"],
                "name": u["user_name"],
                "until": u["delegation_ends_at"] if u["book_role"] != "reviewer" else None,
            }
            for u in people
        ]
    )
    return {
        "kind": kind,
        "ref": ref,
        "label": label,
        "candidates": candidates,
        "reason": "" if candidates else blocked or reason,
        "next": "" if candidates else next_step,
    }


def _bank(conn, book, people):
    rows = conn.execute(
        """SELECT i.id,i.kind,i.created_by FROM writeoff_intakes i
        WHERE i.firm_id=? AND i.company_id=? AND i.book_id=? AND i.period=?
        AND NOT EXISTS (SELECT 1 FROM writeoff_bank_files f WHERE f.book_id=i.book_id
            AND f.kind=i.kind AND f.sha256=i.sha256) ORDER BY i.created_at,i.id""",
        (book["firm_id"], book["company_id"], book["id"], book["period"]),
    ).fetchall()
    if not rows:
        return
    problem = WriteoffService._period_problem(conn, book)
    eligible = {}
    for row in rows:
        kind = row["kind"]
        if kind not in eligible:
            eligible[kind] = [
                u
                for u in people
                if u["capabilities"]["edit"]
                and _may_register(
                    conn,
                    Actor(u["user_id"], book["firm_id"]),
                    {**book, "permissions": u["capabilities"]},
                    kind,
                )
            ]
        statement = kind == "bank_statement"
        yield _item(
            kind,
            "银行流水登记" if statement else "银行回单登记",
            row["id"],
            (u for u in eligible[kind] if u["user_id"] != row["created_by"]),
            "交接人不能自行登记，缺少其他具备登记资格的人员",
            "核对账期和锁定状态"
            if problem
            else ("安排有账套编辑权和复核权的人员" if statement else "安排有登记权限的核算会计"),
            blocked=problem,
        )


def pending_tax_receipts(conn, book):
    # Apply the same current-return and supersession rules as receipt verification.
    scope = (book["firm_id"], book["company_id"], book["id"], book["period"])
    receipts = conn.execute(
        """SELECT r.id,r.created_by,r.tax_kind,r.receipt_type,r.external_ref
        FROM tax_filing_receipts r JOIN tax_return_runs t ON t.id=r.return_id
            AND t.book_id=r.book_id AND t.period=r.period AND t.tax_kind=r.tax_kind
            AND t.firm_id=r.firm_id AND t.company_id=r.company_id
        WHERE r.firm_id=? AND r.company_id=? AND r.book_id=? AND r.period=?
            AND t.status='confirmed' AND r.return_version_no=t.version_no
            AND r.return_fingerprint=t.fingerprint AND NOT EXISTS (
                SELECT 1 FROM tax_return_runs n WHERE n.book_id=t.book_id AND n.period=t.period
                AND n.tax_kind=t.tax_kind AND n.version_no>t.version_no)
        ORDER BY r.created_at,r.id""",
        scope,
    ).fetchall()
    if not receipts:
        return
    verified = _effective_groups(
        conn.execute(
            """SELECT id,receipt_id,target_kind,decision,verified_at,supersedes_id
        FROM tax_external_verifications
        WHERE firm_id=? AND company_id=? AND book_id=? AND period=?""",
            scope,
        ).fetchall()
    )
    history = filing_history(conn, book["id"], book["period"])
    for r in receipts:
        target = r["receipt_type"] + "_receipt"
        current = verified.get((r["id"], target))
        if current and current["decision"] == "verified":
            continue
        excluded = {r["created_by"]}
        stale = False
        if target == "filing_receipt":
            for f in history:
                if f["external_ref"] == r["external_ref"] and f["kind"] == r["tax_kind"]:
                    if not f["current"]:
                        stale = True
                    excluded.add(f["registered_by"])
        yield r, excluded, stale


def _tax(conn, book, people):
    for r, excluded, stale in pending_tax_receipts(conn, book):
        yield _item(
            "tax_receipt",
            "申报回执核验" if r["receipt_type"] == "filing" else "缴款回执核验",
            r["id"],
            (
                u
                for u in people
                if u["user_id"] not in excluded
                and u["capabilities"]["review"]
                and u["book_role"] == "reviewer"
            ),
            "排除登记人、录入人和仅有临时复核权的人员后，无独立核验人",
            "核对最新回执" if stale else "另行安排具备独立核验资格的复核人",
            blocked="申报登记已更正或作废" if stale else None,
        )


def tax_coverage(conn, book, actor):
    """Early warning only. Never use an advisory count to authorize a write."""
    from .access import AccessControl
    from .database import PostgresConnection

    if (
        not book["permissions"]["edit"]
        or not conn.execute(
            "SELECT 1 FROM book_duty_roles WHERE book_id=? AND firm_id=? LIMIT 1",
            (book["id"], actor.firm_id),
        ).fetchone()
    ):
        return {}
    pending = list(pending_tax_receipts(conn, book))
    if isinstance(conn, PostgresConnection):
        gaps = {
            (r["kind"], r["ref"])
            for r in conn.execute(
                "SELECT kind,ref FROM accounting.fsc_tax_verification_gaps(?)", (book["id"],)
            )
        }
        risk = ("new", book["id"]) in gaps
        filings = sum(key == "filing" for key, _ in gaps)
        receipts = sum(not stale and ("receipt", r["id"]) in gaps for r, _, stale in pending)
    else:
        access = AccessControl()
        candidates = conn.execute(
            "SELECT a.user_id FROM effective_book_access a JOIN memberships m "
            "ON a.user_id=m.user_id AND a.firm_id=m.firm_id JOIN users u ON m.user_id=u.id "
            "WHERE a.book_id=? AND a.firm_id=? AND m.role='reviewer' AND a.role='reviewer' AND u.active=1",
            (book["id"], actor.firm_id),
        ).fetchall()
        independent = {
            r["user_id"]
            for r in candidates
            if access.review_books(
                conn, Actor(r["user_id"], actor.firm_id), [book["id"]], allow_delegation=False
            )
        }
        remaining = independent - {actor.user_id}
        risk = not remaining
        filings = sum(
            row["current"] and not (remaining - {row["registered_by"]})
            for row in filing_history(conn, book["id"], book["period"])
        )
        receipts = sum(not stale and not (independent - excluded) for _, excluded, stale in pending)
    return {
        "verification_coverage": {
            "would_lack_verifier": risk,
            "filings_at_risk": filings,
            "pending_without_verifier": receipts,
            "guidance": "请另行安排未参与申报和回执登记的本账套复核人独立核验，临时复核授权或管理员身份不能代替。"
            if risk or filings or receipts
            else "",
        }
    }


def _reviews(conn, book, people):
    pending = conn.execute(
        """SELECT id,created_by,submitted_by,'document' AS kind FROM accounting_documents
        WHERE firm_id=? AND company_id=? AND book_id=? AND period=? AND status='submitted'
        UNION ALL
        SELECT m.id,m.prepared_by,NULL,
          CASE WHEN v.review_request_id IS NULL THEN 'manual' ELSE 'voucher' END
        FROM manual_review_requests m LEFT JOIN accounting_document_vouchers v
          ON v.book_id=m.book_id AND v.review_request_id=m.id
        WHERE m.book_id=? AND m.status='pending' AND NOT EXISTS (
          SELECT 1 FROM manual_review_withdrawals w WHERE w.book_id=m.book_id AND w.request_id=m.id)
        ORDER BY id""",
        (book["firm_id"], book["company_id"], book["id"], book["period"], book["id"]),
    ).fetchall()
    labels = {"document": "业务单据复核", "manual": "手工凭证复核", "voucher": "单据凭证复核"}
    for row in pending:
        capability = "voucher_review" if row["kind"] == "voucher" else "review"
        yield _item(
            row["kind"],
            labels[row["kind"]],
            row["id"],
            (
                u
                for u in people
                if u["capabilities"][capability]
                and u["user_id"] not in (row["created_by"], row["submitted_by"])
            ),
            "制单人、提交人不得自审，暂无其他合格复核人",
            "另行配置单据凭证复核岗" if capability == "voucher_review" else "安排独立复核人",
            blocked="本期已关闭" if book["period_status"] != "open" else None,
        )


def _exports(conn, book, people, db):
    # Reuse T+ read-only validation, including the exact delegation, version and digest.
    service = TplusService(db)
    for dataset, label in (("vouchers", "T+ 凭证领取"), ("trial_balance", "T+ 余额表领取")):
        yield from _export_pickup(conn, book, people, service, dataset, label)


def _export_pickup(conn, book, people, service, dataset, label):
    review = service._latest_review(conn, book, dataset)
    if not review:
        return
    archives = [
        u
        for u in people
        if u["capabilities"]["export"]
        and not u["capabilities"]["review"]
        and any(d["role"] == "archive_manager" for d in u["duty_roles"])
    ]
    eligible = []
    for u in archives:
        grant, batch = service._pending_grant(
            conn,
            Actor(u["user_id"], book["firm_id"]),
            {**book, "permissions": u["capabilities"]},
            dataset,
        )
        if grant:
            if batch and batch["claimed"]:
                return
            eligible.append(u)
    yield _item(
        "tplus",
        label,
        review["object_id"],
        eligible,
        "签认失效或文件版本已变化" if archives else "缺少独立档案导出岗",
        "重新核对签认授权、期限及文件版本" if archives else "安排另一名有导出权限的档案员",
    )


def check_actions(conn, book, users, db):
    people = [
        u
        for u in users
        if u["firm_role"] in ("reviewer", "operator")
        and u["capabilities"]["read"]
        and not u["conflicts"]
    ]
    return [
        *_bank(conn, book, people),
        *_tax(conn, book, people),
        *_reviews(conn, book, people),
        *_exports(conn, book, people, db),
    ]
