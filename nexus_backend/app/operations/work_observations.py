"""Estimate active handling separately from explicit sessions and offline declarations.

No keystrokes, filenames, document text or personal identifiers in aggregate outputs.
"""

from datetime import datetime

from ..accounting.domain import AccountingError
from ..accounting.service import fingerprint


def _elapsed(end, start):
    return max(
        0, int((datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds() * 1000)
    )


def _window(conn, actor, request, previous, stamp):
    if not previous:
        return 0, 0
    previous_elapsed = _elapsed(stamp, previous["observed_at"])
    if previous_elapsed > 60_000:
        return 0, 0
    # Only the wall time after the actor's most recent observation can be
    # attributed to this tab. Existing manual sessions take precedence.
    scope = actor.firm_id, actor.user_id
    last = conn.execute(
        "SELECT MAX(observed_at) FROM human_work_observations "
        "WHERE firm_id=? AND user_id=? AND offline_minutes=0",
        scope,
    ).fetchone()[0]
    manual = conn.execute(
        "SELECT MAX(last_active_at) AS latest, MAX(CASE WHEN state='active' THEN 1 ELSE 0 END) AS counting "
        "FROM human_work_sessions WHERE firm_id=? AND user_id=?",
        scope,
    ).fetchone()
    available = min(30_000, previous_elapsed, _elapsed(stamp, last))
    if manual["latest"]:
        available = min(available, _elapsed(stamp, manual["latest"]))
    waiting = min(request.wait_ms, available)
    working = 0 if manual["counting"] else min(request.active_ms, available - waiting)
    return working, waiting


def observe(conn, actor, company_id, request, stamp):
    key = actor.firm_id, actor.user_id, request.stream
    digest = fingerprint(request.model_dump())
    query = "SELECT * FROM human_work_observations WHERE firm_id=? AND user_id=? AND stream=?"
    row = conn.execute(query + " AND seq=?", (*key, request.sequence)).fetchone()
    if row:
        if row["request_hash"] != digest:
            raise AccountingError("计时序号已用于其他内容", 409)
        return {k: row[k] for k in ("active_ms", "wait_ms", "offline_minutes")}
    previous = conn.execute(query + " ORDER BY seq DESC LIMIT 1", key).fetchone()
    if previous and (
        previous["seq"] > request.sequence
        or previous["offline_minutes"]
        or any(
            previous[k] != getattr(request, k)
            for k in ("book_id", "source", "complexity", "activity")
        )
    ):
        raise AccountingError("当前计时范围已变更，请重新办理", 409)
    if not previous and request.sequence:
        raise AccountingError("缺少本次办理的开始记录", 409)
    active, waiting = _window(conn, actor, request, previous, stamp)
    conn.execute(
        "INSERT INTO human_work_observations(firm_id,user_id,stream,seq,request_hash,company_id,book_id,source,"
        "activity,complexity,touches,active_ms,wait_ms,offline_minutes,basis,observed_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            *key,
            request.sequence,
            digest,
            company_id,
            request.book_id,
            request.source,
            request.activity,
            request.complexity,
            request.touches,
            active,
            waiting,
            request.offline_minutes,
            request.basis,
            stamp,
        ),
    )
    return {"active_ms": active, "wait_ms": waiting, "offline_minutes": request.offline_minutes}


def observations_by_book(conn, firm, ids):
    result = {book_id: [] for book_id in ids}
    if ids:
        marks = ",".join("?" for _ in ids)
        for row in conn.execute(
            "SELECT book_id,source,complexity,activity,SUM(touches) AS touches,"
            "SUM(CASE WHEN seq>0 THEN active_ms END) AS active_ms,"
            "SUM(CASE WHEN seq>0 THEN wait_ms END) AS wait_ms,"
            "SUM(NULLIF(offline_minutes,0)) AS offline_minutes "
            f"FROM human_work_observations WHERE firm_id=? AND book_id IN ({marks}) "
            "GROUP BY book_id,source,complexity,activity ORDER BY book_id,source,complexity,activity",
            [firm, *ids],
        ):
            result[row["book_id"]].append(dict(row))
    return result


def aggregate(groups):
    totals = {}
    for key in ("active_ms", "wait_ms", "offline_minutes"):
        values = [item[key] for item in groups if item[key] is not None]
        totals[key] = sum(values) if values else None
    return {"groups": groups, **totals}
