"""Periodic, principal-bound exception checks. Only inspection notices are mutable here."""

from datetime import datetime, timedelta
import json
import logging

from ..accounting.access import AccessControl
from ..accounting.domain import AccountingError, Actor
from ..accounting.service import now
from .inspection_rules import collect
from .models import SHANGHAI
from .service import ExceptionPoolService


from .practice_checks import DESKS, prefix, payment_risks, gaps

logger = logging.getLogger(__name__)
AUTO_CLEAR = "自动复查已通过，仅撤下系统提醒，未办理原业务"


def schedule(conn, actor, book):
    """Coalesce changes in the caller's company write transaction."""
    scope = AccessControl().book(conn, actor, book["id"])
    if not scope["permissions"]["edit"]:
        return
    conn.execute(
        "INSERT INTO inspection_watches(book_id,firm_id,company_id,period,run_as,state,next_at,revision) "
        "VALUES(?,?,?,?,?,'pending',?,1) ON CONFLICT(book_id) DO UPDATE SET "
        "run_as=excluded.run_as,state='pending',next_at=excluded.next_at,revision=inspection_watches.revision+1",
        (scope["id"], actor.firm_id, scope["company_id"], scope["period"], actor.user_id, now()),
    )


def _dispatch(db, at, book_id, stop=None):
    # No exception content, bank data or invoice information is granted to the dispatcher.
    conn = db.connect()
    try:
        if db.is_postgres:
            conn.begin(write=stop is not None, role="accounting_worker")
        else:
            conn.execute("BEGIN IMMEDIATE" if stop else "BEGIN")
        if stop:
            conn.execute(
                "UPDATE inspection_watches SET state='attention' WHERE book_id=? AND revision=? "
                "AND state IN ('pending','scheduled')",
                (stop["book_id"], stop["revision"]),
            )
            conn.commit()
            return None
        job = conn.execute(
            "SELECT book_id,firm_id,company_id,run_as,revision FROM inspection_watches "
            "WHERE state IN ('pending','scheduled') AND next_at<=? "
            + ("AND book_id=? " if book_id else "")
            + "ORDER BY next_at,book_id LIMIT 1",
            (at, book_id) if book_id else (at,),
        ).fetchone()
        conn.commit()
        return job
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _watch(conn, book):
    return conn.execute(
        "SELECT * FROM inspection_watches WHERE book_id=? AND firm_id=? AND company_id=? AND period=?",
        (book["id"], book["firm_id"], book["company_id"], book["period"]),
    ).fetchone()


def _unattended(conn, row):
    # Operator text is not an authorization signal. A comment, manual resolution,
    # assignment or merge hands responsibility to people, even if later reopened.
    if row["merged_into"] or row["assignee_id"] or row["other_sources"] or row["has_merges"]:
        return False
    if row["version"] == 1:
        return True
    events = conn.execute(
        "SELECT action,payload_json FROM exception_pool_events WHERE item_id=? AND sequence>1",
        (row["id"],),
    ).fetchall()
    return bool(events) and all(
        e["action"] in {"resolved", "reopened"}
        and json.loads(e["payload_json"]).get("origin") == "periodic_inspection"
        for e in events
    )


def _transition(pool, conn, actor, row, at, *, reopen=False, successor=None):
    # Never close a pre-existing exception, assigned work, merged issue or
    # human-reviewed item. Each transition is independently visible in history.
    note = "自动复查发现问题再次出现" if reopen else AUTO_CLEAR
    if successor:
        note = "原表已更正，仅撤下旧版本的系统提醒；新版本须另行核对。"
    status = "open" if reopen else "resolved"
    code = None if reopen else "fixed"
    result = conn.execute(
        "UPDATE exception_pool_items SET status=?,resolved_at=?,resolved_by=?,resolution_code=?,"
        "resolution_note=?,version=version+1,updated_by=?,updated_at=? WHERE id=? AND version=? "
        "AND merged_into IS NULL" + ("" if reopen else " AND assignee_id IS NULL"),
        (
            status,
            None if reopen else at,
            None if reopen else actor.user_id,
            code,
            None if reopen else note,
            actor.user_id,
            at,
            row["id"],
            row["version"],
        ),
    )
    if result.rowcount != 1:
        raise AccountingError("异常状态已变化，请重新核对", 409)
    pool._append_event(
        conn,
        row,
        "reopened" if reopen else "resolved",
        actor,
        at,
        note=note,
        from_status=row["status"],
        to_status=status,
        payload={
            "origin": "periodic_inspection",
            "resolution_code": code,
            "resolution_note": note,
            **({"replacement_id": successor} if successor else {}),
        },
    )


def _project(pool, conn, actor, book, check, at, refresh):
    from .assignment import SOURCE_STEPS

    bid = book["id"]
    if check.code == "materials" and not book["permissions"]["edit"]:
        # The archive role can count inspection notices, never read a request
        # or obtain a pool link. No historical notice is not evidence of zero.
        archive = (
            not refresh
            and book["permissions"]["export"]
            and "archive_manager" in AccessControl.duty_roles(conn, actor, bid)
        )
        count = None
        if archive:
            watch = _watch(conn, book)
            if watch and watch["last_background_at"]:
                count = conn.execute(
                    "SELECT SUM(CASE WHEN status='resolved' THEN 0 ELSE 1 END) "
                    "FROM exception_pool_items WHERE book_id=? AND firm_id=? AND company_id=? "
                    "AND source_type='manual' AND dedup_key LIKE ? "
                    "AND source_id=dedup_key AND dedup_key NOT LIKE ?",
                    (
                        bid,
                        actor.firm_id,
                        book["company_id"],
                        "inspection:materials:%",
                        prefix("carrygap") + "%",
                    ),
                ).fetchone()[0]
        return {
            "code": check.code,
            "label": "缺件提醒汇总" if archive else check.label,
            "owner_role": check.owner_role,
            "next_action": "仅供查缺，资料核对与验收请联系核算会计"
            if archive
            else check.next_action,
            "summary_only": archive,
            "checked": 0,
            "count": count if archive else 0,
            "pool_ids": [],
            "resolved": 0,
            "unexamined": ("暂无已检查的缺件记录，请核算会计复查" if count is None else None)
            if archive
            else check.unexamined,
        }
    prior = {
        r["dedup_key"]: r
        for r in conn.execute(
            "SELECT p.*,EXISTS(SELECT 1 FROM exception_pool_sources s WHERE s.item_id=p.id "
            "AND s.source_id<>p.source_id) AS other_sources,"
            "EXISTS(SELECT 1 FROM exception_pool_items m WHERE m.merged_into=p.id) AS has_merges "
            "FROM exception_pool_items p WHERE p.book_id=? AND p.firm_id=? AND p.company_id=? AND p.dedup_key LIKE ?",
            (bid, book["firm_id"], book["company_id"], prefix(check.code) + "%"),
        )
        if not any(
            r["dedup_key"].startswith(prefix(k))
            for k, parent in DESKS.items()
            if parent == check.code
        )
    }
    links = {}
    linked_ids = sorted({link for _, link in check.findings.values() if link})
    for start in range(0, len(linked_ids), 100):
        subset = linked_ids[start : start + 100]
        rows = conn.execute(
            "SELECT * FROM exception_pool_items WHERE book_id=? AND firm_id=? AND company_id=? AND id IN ("
            + ",".join("?" for _ in subset)
            + ")",
            (bid, book["firm_id"], book["company_id"], *subset),
        )
        links.update({r["id"]: r for r in rows})
    ids = set()
    resolved = set()
    new = 0
    evidence_by_key = {}
    for key, (evidence, linked) in check.findings.items():
        if check.code in DESKS or check.code in {"industry", "sheetconfirm", "sheetprepare"}:
            evidence_by_key[key] = {"text": evidence, "id": None}
        current = prior.get(key)
        item = links.get(linked) if linked else current
        if item is not None:
            if item["merged_into"]:
                item = pool._surviving_item(conn, item)
            if (
                item["book_id"] != bid
                or item["firm_id"] != actor.firm_id
                or item["company_id"] != book["company_id"]
            ):
                check.unexamined = "部分来源不属于当前账套，未显示其内容"
                evidence_by_key.pop(key, None)
                continue
            if item["status"] == "resolved":
                if (
                    not linked
                    and current
                    and current["id"] == item["id"]
                    and (check.code in SOURCE_STEPS or _unattended(conn, current))
                ):
                    if refresh:
                        _transition(pool, conn, actor, item, at, reopen=True)
                    else:
                        new += 1
                        continue
                else:
                    resolved.add(item["id"])
                    evidence_by_key.pop(key, None)
                    continue
            ids.add(item["id"])
            if key in evidence_by_key:
                evidence_by_key[key]["id"] = item["id"]
        elif not refresh:
            new += 1
        elif not linked:
            source = {
                "book_id": bid,
                "source_type": "manual",
                "source_id": key,
                "dedup_key": key,
                "source_ref": evidence,
                "title": f"{check.label} · {check.owner_role} · {evidence}",
                "category": "incomplete" if check.code == "materials" else "other",
                "severity": "warning",
                "priority": "normal",
                "detail": f"{book['period']} · {check.owner_role} · {check.next_action}",
                "collection_note": f"主动检查 · {check.owner_role} · {evidence}",
            }
            created = pool._collect_source(
                conn,
                actor,
                actor.firm_id,
                book["company_id"],
                source,
                at,
                {"sources_added": 0, "items_created": 0, "unchanged": 0, "merged": 0},
            )
            if created:
                ids.add(created)
                if key in evidence_by_key:
                    evidence_by_key[key]["id"] = created
            else:
                raise AccountingError("检查来源已变化，请重新核对", 409)
        else:
            check.unexamined = "已有异常来源不可见，未重复登记"
    # Material acceptance and a unique receipt candidate are positive evidence.
    # A truncated check or an unavailable dataset is never evidence of resolution.
    if (
        refresh
        and (check.code in {"materials", "bank", "close"} or check.verified)
        and not (
            check.code in {"bank", "materials"}
            and check.unexamined
            or check.code == "close"
            and not check.checked
        )
    ):
        for key, row in prior.items():
            if check.verified and key not in check.verified:
                continue
            if key in check.findings and not check.findings[key][1]:
                continue
            if row["status"] == "open" and _unattended(conn, row):
                _transition(pool, conn, actor, row, at)
    return {
        "code": check.code,
        "label": check.label,
        "owner_role": check.owner_role,
        "next_action": check.next_action,
        "checked": check.checked,
        "count": len(ids) + new,
        "pool_ids": sorted(ids),
        **({"observations": list(evidence_by_key.values())} if evidence_by_key else {}),
        "resolved": len(resolved),
        "unexamined": check.unexamined,
    }


def _report(db, conn, actor, book, at, *, refresh):
    day = datetime.fromisoformat(at).astimezone(SHANGHAI).date()
    pool = ExceptionPoolService(db)
    if refresh and book["permissions"]["edit"]:
        from .assignment import replaced_steps

        replaced = replaced_steps(conn, book["firm_id"], book["company_id"], book["id"])
        if replaced:
            # The previous "prepare" check can disappear entirely when the
            # corrected sheet returns to "confirm". A missing check by itself
            # must never count as completion.
            rows = conn.execute(
                "SELECT p.*, EXISTS(SELECT 1 FROM exception_pool_sources s WHERE s.item_id=p.id "
                "AND s.source_id<>p.source_id) AS other_sources, "
                "EXISTS(SELECT 1 FROM exception_pool_items m WHERE m.merged_into=p.id) AS has_merges "
                "FROM exception_pool_items p WHERE p.firm_id=? AND p.company_id=? AND p.book_id=? "
                "AND p.status='open' AND p.assignee_id IS NULL AND p.merged_into IS NULL",
                (book["firm_id"], book["company_id"], book["id"]),
            ).fetchall()
            for row in rows:
                if row["dedup_key"] in replaced and _unattended(conn, row):
                    _transition(pool, conn, actor, row, at, successor=replaced[row["dedup_key"]])
    from .receipts import schedule_summary

    receipts = schedule_summary(conn, book, day)
    results = [
        _project(pool, conn, actor, book, check, at, refresh)
        for check in [
            *collect(conn, db, book, day, receipts=receipts),
            *payment_risks(conn, db, book),
            *gaps(conn, db, actor, book, day),
        ]
    ]
    watch = _watch(conn, book)
    return {
        "book_id": book["id"],
        "period": book["period"],
        "checked_at": at,
        "checks": results,
        **({"receipts": receipts} if receipts and receipts["items"] else {}),
        "background_state": watch["state"] if watch else "not_registered",
        "last_background_at": watch["last_background_at"] if watch else None,
        "next_background_at": watch["next_at"] if watch and watch["state"] == "scheduled" else None,
    }


def inspections(db, actor, book_id, *, refresh=False):
    access = AccessControl()
    with db.transaction(actor=actor) as conn:
        book = access.book(conn, actor, book_id, "edit" if refresh else "read")
        if not refresh:
            return _report(db, conn, actor, book, now(), refresh=False)
    with db.transaction(
        write=True, actor=actor, company_id=book["company_id"], write_scope="company"
    ) as conn:
        book = access.book(conn, actor, book_id, "edit")
        schedule(conn, actor, book)
        report = _report(db, conn, actor, book, now(), refresh=True)
        access.book(conn, actor, book_id, "edit")
        return report


def inspect_one(db, *, book_id=None):
    """Maintenance lane. Claim and recheck one due book under the company lock."""
    at = now()
    job = _dispatch(db, at, book_id)
    if job is None:
        return False
    actor = Actor(job["run_as"], job["firm_id"])
    access = AccessControl()
    try:
        with db.transaction(
            write=True, actor=actor, company_id=job["company_id"], write_scope="company"
        ) as conn:
            book = access.book(conn, actor, job["book_id"], "edit")
            task = _watch(conn, book)
            if not task or task["company_id"] != job["company_id"]:
                raise AccountingError("巡检账套范围已变化", 409)
            if (
                task["revision"] != job["revision"]
                or task["run_as"] != actor.user_id
                or task["state"] == "attention"
            ):
                return False
            _report(db, conn, actor, book, at, refresh=True)
            access.book(conn, actor, book["id"], "edit")
            delay = timedelta(minutes=5) if book["period_status"] == "open" else timedelta(hours=24)
            updated = conn.execute(
                "UPDATE inspection_watches SET next_at=?,last_background_at=?,state='scheduled',revision=revision+1 "
                "WHERE book_id=? AND run_as=? AND revision=?",
                (
                    (datetime.fromisoformat(at) + delay).isoformat(),
                    at,
                    book["id"],
                    actor.user_id,
                    job["revision"],
                ),
            )
            if updated.rowcount != 1:
                raise AccountingError("巡检任务已变化", 409)
    except Exception as exc:
        logger.warning("自动巡检转人工，请重新核对。错误类型 %s", type(exc).__name__)
        _dispatch(db, at, book_id, stop=job)
    return True
