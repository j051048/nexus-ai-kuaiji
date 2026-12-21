"""Paired public synthetic engineering run. Neither a blind test nor model C."""

from dataclasses import replace
import json
from time import perf_counter

from app.accounting.models import BookCreate, CompanyCreate
from app.agent_runtime import readers
from app.agent_runtime.planner import Decision, project, resolve
from app.agent_runtime.store import Runtime, Start
from app.agent_runtime.worker import KernelWorker
from app.assistant.paths import SampleReader, why_not_delivered
from evals.kernel_v1 import fixtures
from test_business import business


class Script:
    def __init__(self):
        self.calls = 0

    def available(self, scope):
        return True

    def checkpoint(self, stage):
        pass

    def select(self, rt, job, actor, row, items, options, deadline):
        request = project(items, options)
        self.calls += 1
        candidate = next(
            c for c in reversed(request["candidates"]) if c["decision"] in {"read", "ask"}
        )
        return resolve(
            request,
            Decision(
                decision=candidate["decision"],
                candidate_id=candidate["id"],
                reason_code=candidate["reason_code"],
            ),
        )


def source(case, book, company):
    # Translate raw fixture inputs into the predicates available to each reader.
    # The expected result is consulted only after the run stops.
    kind = case["kind"]
    facts = case["inputs"]
    version = facts["package_version"]
    codes = []
    if kind in {"pending_review", "review_changed", "zero_pending"}:
        codes = ["unapproved_drafts", "unposted_manual"]
    elif kind in {"other_blocker", "contradiction", "check_changed"}:
        codes = ["bank_reconciliation"]
    elif kind == "voucher_changed":
        codes = ["unposted_manual"]
    state = "preflight_failed" if codes and kind != "contradiction" else "preflight_passed"
    close = dict(version=facts["version"], status=state, blockers=[dict(code=c) for c in codes])
    if kind == "no_check":
        close = {}
    if kind == "unknown_check":
        close["status"] = "unavailable"
    sample = dict(
        company_id=company,
        book_id=book,
        period=case["period"],
        close=close,
        delivery=dict(
            package={"version": version if kind != "missing_version" else None}
            if version
            else None,
            opened=facts["opened"],
            notifications={"sent": int(facts["notified"])},
        ),
    )
    revision = [0]
    dirty = {
        "package_changed": "delivery.status",
        "check_changed": "close.blockers",
        "review_changed": "review.pending",
        "voucher_changed": "voucher.status",
    }.get(kind)

    def make(tool):
        def handler(db, conn, actor, s, args):
            assert (s.company_id, s.book_id, s.period) == (company, book, case["period"])
            basis = [case["source"], revision[0] if tool == dirty else 0]
            if tool == "delivery.status":
                packages = [case["source"]] if version else []
                d = dict(
                    packages=packages,
                    selected=packages[0] if packages else None,
                    version=version,
                    signed=facts["signature_version"] == version if version else None,
                    opened=facts["opened"] if version else None,
                    notifications=int(facts["notified"]) if version else None,
                )
                if kind == "incomplete":
                    return "unknown", d, basis, [], ["package_range"]
                if kind == "multi_package":
                    packages.append("older")
                    d.update(selected=None, version=None, signed=None)
                    return "unknown", d, basis, [], ["delivery_batch"]
                if kind == "missing_version":
                    d["version"] = None
                if kind == "two_latest":
                    packages.append(packages[0])
                if kind in {"wrong_ack", "wrong_period"}:
                    return (
                        "conflict",
                        {},
                        basis,
                        [],
                        ["signature_mismatch" if kind == "wrong_ack" else "period_mismatch"],
                    )
                return "ok", d, basis, [] if version else ["close.blockers"], []
            if tool == "close.blockers":
                if not close:
                    return "unknown", {"state": "no_run"}, basis, [], ["close_check"]
                next_tools = []
                if "unapproved_drafts" in codes:
                    next_tools.append("review.pending")
                if "unposted_manual" in codes:
                    next_tools.append("voucher.status")
                return (
                    "ok",
                    dict(state=close["status"], version=close["version"], blockers=codes),
                    basis,
                    next_tools,
                    [],
                )
            if tool == "review.pending":
                return (
                    "ok",
                    dict(pending=facts["pending"], posting_backlog=facts["pending"]),
                    basis,
                    [],
                    [],
                )
            return "ok", dict(posted_vouchers=0, draft_rows=facts["drafts"]), basis, [], []

        return handler

    return (
        sample,
        {name: replace(t, handler=make(name)) for name, t in readers.TOOLS.items()},
        dirty,
        revision,
    )


def run(c, case, book, company, planner, dirty, revision):
    revision[0] = 0
    rt = Runtime(c.db, enabled=lambda: {book}, planner=planner)
    w = KernelWorker(rt)
    actor = c.manager
    at = perf_counter()

    def elapsed():
        return round((perf_counter() - at) * 1000, 2)

    rid = rt.start(
        actor,
        Start(
            book_id=book, period=case["period"], idempotency_key="script" if planner else "rules"
        ),
    )["id"]
    progress = elapsed()
    first = None
    for _ in range(9):
        assert w.run_once() == rid
        replay = rt.replay(actor, rid)
        if replay["steps"] and first is None:
            first = elapsed()
        if dirty and any(s["tool"] == dirty for s in replay["steps"]):
            revision[0] = 1
        if replay["state"] not in {"running", "queued", "verifying"}:
            break
    view = rt.get(actor, rid)
    final = elapsed()
    assert (view["company_id"], view["book_id"], view["period"]) == (company, book, case["period"])
    assert not replay["attempts"] and view["reads"] <= 6
    finding = view["finding"]
    if view["state"] == "stale":
        assert not finding or not finding["signed"]
        outcome = "stale"
    else:
        assert finding["owner"] and finding["next"]
        outcome = finding["code"]
        assert finding["signed"] == (outcome == "signed")
        refs = {r["seq"]: r for r in replay["references"]}
        assert all(refs.get(r["seq"]) == r for r in finding["references"])
        assert len(finding["checked_steps"]) == len(finding["checked"])
        assert all(s in refs for s in finding["checked_steps"])
        if outcome == "pending_review":
            assert f"{case['inputs']['pending']} 张" in finding["checked"][-1]
        if outcome == "ask":
            assert len(view["packages"]) > 1 and view["state"] == "waiting_input"
    return dict(
        code=outcome,
        state=view["state"],
        tools=[s["tool"] for s in replay["steps"]],
        script_decisions=planner.calls if planner else 0,
        progress_ms=progress,
        first_step_ms=first,
        final_ms=final,
    )


def test_paired_delivery_matrix(business, monkeypatch, record_testsuite_property):
    c = business
    rows = []
    for case in fixtures():
        if case["scenario"] != "delivery":
            continue
        company = c.directory.create_company(c.manager, CompanyCreate(name=case["company"]))["id"]
        book = c.ledger.create_book(
            c.manager, BookCreate(name=case["book"], period=case["period"], company_id=company)
        )["id"]
        sample, tools, dirty, revision = source(case, book, company)
        old = why_not_delivered(SampleReader(sample))
        assert old["book_id"] == book and old["period"] == case["period"]
        assert old["facts"]["delivery_opened"] == sample["delivery"]["opened"]
        assert [i["code"] for i in old["facts"]["blockers"]] == [
            i["code"] for i in sample["close"].get("blockers", [])
        ]
        with monkeypatch.context() as m:
            m.setattr(readers, "TOOLS", tools)
            b, s = [
                run(c, case, book, company, planner, dirty, revision)
                for planner in (None, Script())
            ]
        rows.append(
            dict(id=case["id"], A=dict(status=old["status"], reason=old["reason"]), B=b, script=s)
        )
        assert b["code"] == s["code"] == case["expected"], (case["id"], case["kind"], b, s)
    assert len(rows) == 60
    assert any(row["script"]["tools"] != row["B"]["tools"] for row in rows)
    with c.db.transaction(actor=c.manager) as conn:
        assert conn.execute("SELECT COUNT(*) FROM model_costs").fetchone()[0] == 0
    record_testsuite_property("delivery_pairs", json.dumps(rows))
