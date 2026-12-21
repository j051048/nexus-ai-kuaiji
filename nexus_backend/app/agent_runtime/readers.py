"""Bounded, single-transaction projections. Only internal adapters can produce facts."""

import json
import time

from ..accounting.access import AccessControl
from ..accounting.domain import AccountingError
from ..accounting.service import fingerprint
from ..assistant.investigation import READERS
from ..b04_close.period_end import review_queue
from ..b04_close.service import CloseService
from .contracts import Effect, Evidence, Observation, ReadInput, ToolSpec
from .registry import register
from .scope import authorize


def delivery(db, conn, actor, s, args):
    raw = READERS["delivery_status"](conn, s.book_id, s.period)
    rows = conn.execute(
        "SELECT p.id,p.version,p.manifest_sha256,a.manifest_sha256 AS ack,"
        "a.created_by AS signer,p.contact_user_id FROM monthly_delivery_packages p "
        "LEFT JOIN monthly_delivery_acknowledgements a ON a.package_id=p.id "
        "AND a.book_id=p.book_id AND a.firm_id=p.firm_id AND a.company_id=p.company_id "
        "WHERE p.book_id=? AND p.period=? AND p.company_id=? AND p.firm_id=? "
        "ORDER BY p.version DESC LIMIT 11",
        (s.book_id, s.period, s.company_id, s.firm_id),
    ).fetchall()
    if len(rows) > 10:
        return "unknown", {}, [], [], ["package_range"]
    keys = [r["id"] for r in rows]
    if len(rows) > 1 and rows[0]["version"] == rows[1]["version"]:
        return "conflict", {}, [], [], ["two_latest"]
    if args.package_id and args.package_id not in keys:
        raise AccountingError("交付批次不可用", 404)
    facts = {
        "packages": keys,
        "selected": args.package_id,
        "version": None,
        "signed": None,
        "opened": None,
        "notifications": None,
    }
    if not rows:
        return "ok", facts, [], ["close.blockers"], []
    row = rows[keys.index(args.package_id)] if args.package_id else rows[0]
    if not raw["package"] or raw["package"]["version"] != rows[0]["version"]:
        return "stale", {}, [], [], ["delivery_changed"]
    if len(rows) > 1 and not args.package_id:
        return "unknown", facts, [dict(r) for r in rows], [], ["delivery_batch"]
    if row["id"] != keys[0]:
        return "stale", {}, [], [], ["old_batch"]
    if row["ack"] is not None and (
        row["ack"] != row["manifest_sha256"] or row["signer"] != row["contact_user_id"]
    ):
        return "conflict", {}, [], [], ["signature_mismatch"]
    facts.update(
        version=int(row["version"]),
        selected=row["id"],
        signed=row["ack"] is not None,
        opened=raw["opened"],
        notifications=sum(raw["notifications"].values()),
    )
    return "ok", facts, [dict(row), raw], [], []


def close(db, conn, actor, s, args):
    row = conn.execute(
        "SELECT * FROM internal_close_runs WHERE book_id=? AND period=? "
        "ORDER BY version DESC LIMIT 1",
        (s.book_id, s.period),
    ).fetchone()
    if not row:
        return "unknown", {"state": "no_run"}, [], [], ["close_check"]
    try:
        checks = json.loads(row["checks_json"])
        if (
            not isinstance(checks, list)
            or not checks
            or not all(
                isinstance(c, dict)
                and c.get("status") in {"pass", "blocked", "warning"}
                and isinstance(c.get("code"), str)
                for c in checks
            )
        ):
            raise ValueError
        data = READERS["close_blockers"](conn, s.book_id, s.period)
        if data.get("unknown") or data["version"] != row["version"]:
            raise ValueError
        book = AccessControl().book(conn, actor, s.book_id, "review")
        if book["period_status"] == "open" and row["status"] not in {"locked", "published"}:
            current, deps, digest = CloseService(db)._snapshot(
                conn, actor, book, s.period, row["report_run_id"]
            )
            if (
                digest != row["inputs_fingerprint"]
                or deps != json.loads(row["dependencies_json"])
                or current != checks
            ):
                return "stale", {}, [], [], ["close_changed"]
    except (TypeError, ValueError, KeyError):
        return "unknown", {}, [], [], ["close_check"]
    except AccountingError as exc:
        if exc.status not in {404, 409}:
            raise
        return "stale", {}, [], [], ["close_changed"]
    codes = [b["code"] for b in data["blockers"]]
    if len(codes) > 32 or any(
        not code.isascii() or not code.replace("_", "").isalnum() or len(code) > 64
        for code in codes
    ):
        return "unknown", {}, [], [], ["close_check"]
    if (data["status"] == "preflight_failed") != bool(codes):
        return "conflict", {}, [], [], ["inconsistent_check"]
    candidates = ["review.pending"] if "unapproved_drafts" in codes else []
    if {"unposted_manual", "unposted_periodic"} & set(codes):
        candidates.append("voucher.status")
    return (
        "ok",
        {"state": data["status"], "version": data["version"], "blockers": codes},
        [row["id"], row["inputs_fingerprint"], row["checks_json"]],
        candidates,
        [],
    )


def vouchers(db, conn, actor, s, args):
    facts = READERS["voucher_status"](conn, s.book_id, s.period)
    versions = conn.execute(
        "SELECT COALESCE(SUM(version),0) FROM drafts WHERE book_id=?", (s.book_id,)
    ).fetchone()[0]
    return "ok", facts, [int(versions)], [], []


def review(db, conn, actor, s, args):
    # Close blockers include approved but unposted documents. Count only current
    # preparations with an identified maker as awaiting review (review_policy).
    queue = review_queue(conn, s.book_id)
    row = conn.execute(
        "SELECT COUNT(*) AS total,MAX(p.updated_at) AS updated FROM drafts d "
        "JOIN draft_preparations p ON p.book_id=d.book_id AND p.draft_id=d.id "
        "AND p.version=d.version WHERE d.book_id=? AND d.status='draft' "
        "AND p.maker_user_id IS NOT NULL",
        (s.book_id,),
    ).fetchone()
    return (
        "ok",
        {"pending": int(row["total"]), "posting_backlog": queue["total"]},
        [str(row["updated"]), queue],
        [],
        [],
    )


def _spec(name, handler, fields, dependencies, rows=1):
    return ToolSpec(
        name,
        "review",
        Effect.READ,
        handler,
        ReadInput,
        Observation,
        fields=tuple(fields.split()),
        dependencies=tuple(dependencies.split()),
        max_rows=rows,
    )


TOOLS = register(
    [
        _spec(
            "delivery.status",
            delivery,
            "packages selected version signed opened notifications",
            "monthly_delivery_packages monthly_delivery_acknowledgements monthly_delivery_opens delivery_notifications",
            10,
        ),
        _spec("close.blockers", close, "state version blockers", "internal_close_runs report_runs"),
        _spec("voucher.status", vouchers, "posted_vouchers draft_rows", "vouchers drafts"),
        _spec(
            "review.pending",
            review,
            "pending posting_backlog",
            "draft_preparations drafts accounting_documents vouchers",
        ),
    ],
    Effect.READ,
    {"delivery.status", "close.blockers", "voucher.status", "review.pending"},
)


def read(db, conn, actor, scope, name, args=None):
    spec = TOOLS.get(name)
    if spec is None or spec.effect != Effect.READ:
        raise AccountingError("调查未授权此工具", 403)
    args = ReadInput.model_validate(args or {})
    if args.package_id and name != "delivery.status":
        raise AccountingError("调查参数与工具不符", 422)
    start = time.monotonic()
    authorize(conn, actor, scope)
    status, facts, basis, candidates, missing = spec.handler(db, conn, actor, scope, args)
    if not facts.keys() <= set(spec.fields) or not set(candidates) <= TOOLS.keys():
        raise AccountingError("调查字段不在许可范围内", 409)
    reference = Evidence(
        scope=scope,
        object_type=name,
        object_id=f"{scope.book_id}/{scope.period}",
        fields=tuple(sorted(facts)),
        version=fingerprint([name, spec.version, facts, basis, status, missing]),
    )
    result = Observation(
        tool=name,
        version=spec.version,
        status=status,
        facts=facts,
        evidence_refs=(reference,),
        dependencies=spec.dependencies,
        coverage="complete" if not missing else "limited",
        missing=tuple(missing),
        next_candidates=tuple(candidates),
    )
    authorize(conn, actor, scope)
    if time.monotonic() - start > spec.timeout_seconds:
        raise TimeoutError("调查读取超时")
    return result


def verify(db, conn, actor, scope, item):
    # Rebuild the projection. A copied digest alone cannot validate altered facts.
    args = {"package_id": item.facts.get("selected")} if item.tool == "delivery.status" else {}
    if (
        any(ref.scope != scope for ref in item.evidence_refs)
        or read(db, conn, actor, scope, item.tool, args) != item
    ):
        raise AccountingError("调查证据已变化或不可核验", 409)
