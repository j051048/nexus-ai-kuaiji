from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from test_opt02_ctrl01_writeoff_postgres import pytestmark, APP_URL  # noqa: F401
from app.accounting.database import Database
from test_flow3_bridge import run_bridge


def test_r30a_rejects_different_carried_contract(pg_migrated):
    run_bridge(Database(APP_URL), "2026-12", "2027-01", wrong_contract=True)


def test_locked_carry_and_reviewed_posting(pg_migrated):
    run_bridge(Database(APP_URL), "2026-12", "2027-01")


from test_opt02_ctrl01_writeoff_postgres import _build_pg_case, pg_migrated, _version  # noqa: F401
from app.subledger.models import BankAccountCreate
from test_flow3 import data


def test_two_sessions_one_handoff_and_one_statement(pg_migrated):
    from app.writeoff.intake import Intake, Upload

    c = _build_pg_case()
    book = c.book["id"]
    from app.accounting.duty_roles import DutyRoleService
    from app.accounting.directory import DirectoryService
    from app.accounting.models import BookMemberGrant

    DirectoryService(c.db).grant_book_member(
        c.manager, book, c.maker.user_id, BookMemberGrant(role="viewer")
    )
    grant = DutyRoleService(c.db).grant(
        c.manager, book, c.maker.user_id, role="funds_operator", reason="出纳核对银行资料"
    )
    c.bank_account = c.subledger.create_bank_account(
        c.manager,
        BankAccountCreate(
            book_id=book,
            name="合成基本户",
            ledger_account_id=c.accounts["1002"]["id"],
            ledger_account_version=_version(c.accounts["1002"]),
            reason="测试收款核对",
        ),
    )
    with c.db.transaction(actor=c.manager) as conn:
        name = c.writeoff.access.book(conn, c.manager, book)["company_name"]
    upload = Upload(**data(c, name))
    flow = Intake(c.writeoff)
    fp = flow.preview(c.maker, upload)["fingerprint"]
    start = Barrier(2)

    def double(fn):
        def run(i):
            start.wait(timeout=10)
            return fn()

        with ThreadPoolExecutor(2) as pool:
            return list(pool.map(run, range(2)))

    tasks = double(lambda: flow.submit(c.maker, upload, fp))
    assert tasks[0]["id"] == tasks[1]["id"]
    saved = double(lambda: flow.register(c.reviewer, book, tasks[0]["id"], fp))
    assert sorted(x["replay"] for x in saved) == [False, True]
    assert len(flow.tasks(c.maker, book)["items"]) == 1
    assert len(c.writeoff.overview(c.manager, book)["statement_lines"]) == 1
    import pytest
    from app.accounting.domain import AccountingError

    changed = upload.model_copy(update={"content": upload.content.replace("LS-01", "LS-02")})
    preview = flow.preview(c.maker, changed)
    DutyRoleService(c.db).revoke(c.manager, book, grant["id"], reason="撤销出纳岗位")
    with pytest.raises(AccountingError):
        flow.submit(c.maker, changed, preview["fingerprint"])
    with c.db.transaction(actor=c.maker) as conn:
        assert not conn.execute(
            "SELECT id FROM writeoff_intakes WHERE book_id=?", (book,)
        ).fetchall()


def test_two_operators_only_one_pending_income(pg_migrated):
    from app.connectors.income import Income
    from app.connectors.models import ImportCreate
    from app.connectors.service import ConnectorService
    from test_c2c4_connectors_business import CONTRACT_HEADER, RECEIVABLE_HEADER

    c = _build_pg_case()
    book = c.book["id"]
    with c.db.transaction(actor=c.manager) as conn:
        company = c.writeoff.access.book(conn, c.manager, book)["company_id"]
    svc = ConnectorService(c.db)
    for channel, content in [
        (
            "chuguan_contract",
            CONTRACT_HEADER + "\nHT-1,张三,车辆合同,2026-10-01,2026-10-01,2026-12-31,800.00,有效",
        ),
        (
            "chuguan_receivable",
            RECEIVABLE_HEADER + "\nYS-1,HT-1,张三,2026-10-15,2026-10-31,800.00,未收",
        ),
    ]:
        p = ImportCreate(
            book_id=book,
            company_id=company,
            channel=channel,
            filename="清单.csv",
            content=content,
            idempotency_key="flow3-" + channel,
        )
        svc.create_import(c.manager, p, preview=svc.preview_import(c.manager, p)["fingerprint"])
    flow = Income(c.db)
    item = flow.pending(c.maker, book)[0]
    gate = Barrier(2)

    def prepare(actor):
        gate.wait(timeout=10)
        return flow.prepare(actor, book, item["id"], item["fingerprint"])

    with ThreadPoolExecutor(2) as pool:
        rows = list(pool.map(prepare, [c.manager, c.maker]))
    assert rows[0]["id"] == rows[1]["id"] and rows[0]["status"] == "draft"


def test_r30a_partial_collection_across_year_pg(pg_migrated):
    run_bridge(Database(APP_URL), "2026-12", "2027-01", partial=True)
