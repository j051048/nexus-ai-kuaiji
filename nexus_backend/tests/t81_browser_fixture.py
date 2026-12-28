"""Synthetic five-person browser rehearsal. Only used by the local P02 host."""

from types import SimpleNamespace
from uuid import uuid4

from pytest import MonkeyPatch
from app.accounting.domain import Actor
from app.accounting.models import BookCreate, BookMemberGrant, ImportRequest
from p02_session_fixture import PrivateHeaders
from test_opt15_pilot_dual_period import TEAM_ROLES, _prepare_matrix, _grant_roles, _run_flows


def process_bank_handoffs(session, fixture):
    """Drain only the two browser-created jobs in the new rehearsal book."""
    import psycopg
    from app.accounting.database import Database
    from app.automation.followups import process_one
    from app.exception_pool.inspections import inspect_one

    book = fixture["live"][0]
    assert book["name"].startswith("T74演练1") and book["period"] == "2026-11"
    bid = book["id"]
    author = fixture["accounts"]["B"]["user_id"]
    with psycopg.connect(session.config["admin"]) as reader:
        reader.read_only = True

        def states():
            with reader.transaction():
                rows = reader.execute(
                    "SELECT id,state FROM accounting.automation_followups "
                    "WHERE book_id=%s AND kind='bank_intake' AND created_by=%s",
                    (bid, author),
                ).fetchall()
                assert len(rows) == 2
                assert (
                    reader.execute(
                        "SELECT count(*) FROM accounting.writeoff_receipts WHERE book_id=%s",
                        (bid,),
                    ).fetchone()[0]
                    == 2
                )
                assert not reader.execute(
                    "SELECT 1 FROM accounting.writeoff_orders WHERE book_id=%s", (bid,)
                ).fetchall()
                return rows

        jobs = states()
        worker = Database(session.config["worker"])
        try:
            for job_id, status in jobs:
                assert status == "queued"
                process_one(worker, job_id=job_id)
            inspect_one(worker, book_id=bid)
            assert all(status == "done" for _, status in states())
        finally:
            worker.close()


def _continuous(env, matrix, team):
    from test_fsc_r05_audit_industry import prepare_zero_book
    from app.service_plans.models import PlanSave

    def login(person):
        return dict(email=person.email, password=person.password, user_id=person.id)

    live = []
    recipients = {}
    for index, item in matrix.companies.items():
        book = env.app.state.service.create_book(
            env.owner_actor,
            BookCreate(
                company_id=item.company["id"], name=f"五岗连续办理{index + 1}", period="2026-10"
            ),
        )
        bid = book["id"]
        for key, _, _, role in TEAM_ROLES:
            env.directory.grant_book_member(
                env.owner_actor, bid, team[key].id, BookMemberGrant(role=role)
            )
        _grant_roles(env, bid, team, "五岗连续办理合成账套")
        env.directory.grant_book_member(
            env.owner_actor, bid, item.customer.id, BookMemberGrant(role="viewer")
        )
        live.append(
            dict(id=bid, company_id=item.company["id"], name=book["name"], period=book["period"])
        )
        recipients[bid] = login(item.customer)
        if index not in (0, 1):
            continue
        db = env.app.state.service.db
        prepare_zero_book(
            SimpleNamespace(db=db, manager=env.owner_actor, book=book),
            Actor(team["E"].id, env.firm_id),
        )
        env.app.state.service_plans.save_plan(
            env.owner_actor,
            bid,
            PlanSave(
                expected_version=0,
                contact_user_id=item.customer.id,
                due_on="2026-11-10",
                reason="指定本机合成独立签收人",
            ),
        )
        with db.transaction(actor=env.owner_actor) as conn:
            for table in ("drafts", "vouchers", "fsc_import_envelopes", "internal_period_locks"):
                assert (
                    conn.execute(
                        f"SELECT COUNT(*) FROM {table} WHERE book_id=?", (bid,)
                    ).fetchone()[0]
                    == 0
                )
    return dict(
        books=[],
        live=live,
        accounts={k: login(v) for k, v in team.items()},
        recipients=recipients,
        continuous=True,
    )


def prepare(session, identity, *, trial=False, continuous=False):
    # Each browser uses its own email and password. RealGoTrue authenticates the
    # local application; no synthetic JWT or demo role switch is exposed.
    env = SimpleNamespace(
        client=session.client,
        app=session.app,
        provider=session.provider,
        directory=session.app.state.directory,
        firm_id=session.ids["firm"],
        identity=SimpleNamespace(
            provision=lambda email, password, **_: identity.provision(
                str(uuid4()), email, password
            ),
            login=identity.login,
        ),
        owner_headers=PrivateHeaders(dict(session.headers["owner"])),
        owner_actor=Actor(session.ids["users"]["owner"], session.ids["firm"]),
    )
    matrix = _prepare_matrix(env, uuid4().hex[:8], shared=True)
    team = matrix.companies[0].team
    assert len({v.id for v in team.values()}) == 5
    print("T81 five identities provisioned", flush=True)
    if continuous:
        return _continuous(env, matrix, team)
    with MonkeyPatch.context() as mp:
        _run_flows(env, matrix, mp, independent=True)
    books = []
    for index, item in matrix.companies.items():
        assert len(item.states) == 2
        for book, state in zip(item.books, item.states, strict=True):
            assert state["archive_id"]
            books.append(
                dict(
                    id=book["id"],
                    company_id=item.company["id"],
                    name=book["name"],
                    period=book["period"],
                )
            )
    # Separate open month for a real browser handoff; do not reopen the ten locked books.
    live = []
    for index, item in matrix.companies.items():
        book = env.app.state.service.create_book(
            env.owner_actor,
            BookCreate(
                company_id=item.company["id"],
                name=f"T74演练{index + 1}·"
                + ["云途出租车", "云庭物业", "云帆广告", "云集商贸", "云和医院"][index],
                period="2026-11",
            ),
        )
        bid = book["id"]
        for key, _, _, role in TEAM_ROLES:
            env.directory.grant_book_member(
                env.owner_actor, bid, team[key].id, BookMemberGrant(role=role)
            )
        _grant_roles(env, bid, team, "T81 本机五岗测试")
        live.append(
            dict(id=bid, company_id=item.company["id"], name=book["name"], period=book["period"])
        )
        if index < 2:
            supported = {49, 50} if trial and index == 0 else {50}

            rows = [
                dict(
                    external_id=f"T74-{index + 1}-11-{i:03d}",
                    date="2026-11-15",
                    description=(
                        ("公共区域水电费" if index else "驾驶员代付待查")
                        if i not in supported
                        else "停车场租金"
                    )
                    + f" · T74-{index + 1}-11-{i:03d}",
                    counterparty="模拟往来单位",
                    direction="expense",
                    amount="260.40" if index else ("248.42" if i in supported else "168.24"),
                    evidence_ref="模拟索引" if i in supported else "",
                )
                for i in range(1, 51)
            ]
            service = env.app.state.service
            service.import_sources(
                Actor(team["D"].id, env.firm_id),
                bid,
                ImportRequest(source_name="T74模拟流水", rows=rows),
            )
            service.suggestions(Actor(team["B"].id, env.firm_id), bid)
    extras = {}
    if trial:
        from test_opt15_pilot_dual_period import _provision

        reserve = _provision(
            env,
            env.firm_id,
            f"reserve-{uuid4().hex[:8]}@example.test",
            "Trial-only-" + uuid4().hex,
            "合成独立替岗",
            "reviewer",
        )
        env.directory.grant_book_member(
            env.owner_actor, live[4]["id"], reserve.id, BookMemberGrant(role="reviewer")
        )
        extras["reserve"] = dict(email=reserve.email, password=reserve.password, user_id=reserve.id)
    return dict(
        **extras,
        books=books,
        live=live,
        accounts={
            k: dict(email=v.email, password=v.password, user_id=v.id) for k, v in team.items()
        },
    )


def exercise_absence(session, fixture):
    # The T81 host owns all users and books. Only act on its own fixture IDs.
    owner = Actor(session.ids["users"]["owner"], session.ids["firm"])
    directory = session.app.state.directory
    book = fixture["live"][0]
    assert book["name"].startswith("T74演练1")
    directory.revoke_book_member(owner, book["id"], fixture["accounts"]["E"]["user_id"])
    directory.grant_book_member(
        owner, book["id"], fixture["reserve"]["user_id"], BookMemberGrant(role="reviewer")
    )
    directory.revoke_book_member(
        owner, fixture["books"][7]["id"], fixture["accounts"]["A"]["user_id"]
    )
