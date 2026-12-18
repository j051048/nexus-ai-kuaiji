"""V2-FIX05 真实 PostgreSQL 双连接复验（PG16 / PG17）。

仅在显式配置 `ACCOUNTING_TEST_POSTGRES_URL`（管理员，仅用于迁移）与
`ACCOUNTING_TEST_DATABASE_URL`（非超级用户运行角色）时运行。
全部为合成虚构银行回单/流水；不接真实模型与真实银行。
"""

from __future__ import annotations

import os
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.accounting.database import Database
from app.accounting.directory import DirectoryService
from app.accounting.domain import AccountingError, Actor
from app.accounting.models import (
    BookCreate,
    BookMemberGrant,
    CompanyCreate,
    FirmCreate,
    FirmMemberGrant,
)
from app.accounting.service import AccountingService
from app.agent.models import ActionConfirm, ActionPreview, RunTakeoverRequest
from app.agent.service import AgentOrchestratorService
from app.ledgers.models import EntityCreate, ManagerGrant
from app.ledgers.service import LedgersService
from app.opening.models import (
    AccountCreate,
    OpeningCommand,
    OpeningImport,
    OpeningLineInput,
    OpeningPackageCreate,
    PolicyCreate,
)
from app.opening.service import OpeningService
from app.posting.models import OpeningBind
from app.posting.service import PostingService
from app.subledger.models import BankAccountCreate, ControlAccountCreate, OpenItemCreate
from app.subledger.service import SubledgerService
from app.writeoff.models import WriteoffImportCreate
from app.writeoff.service import WriteoffService
from test_opt07_writeoff import (
    CD_RECEIPT_HEADER,
    CD_STATEMENT_HEADER,
    _csv,
    _version,
)
from test_opt11_investigation import _inv, _run

ADMIN_URL = os.getenv("ACCOUNTING_TEST_POSTGRES_URL")
APP_URL = os.getenv("ACCOUNTING_TEST_DATABASE_URL")
PERIOD = "2026-10"
pytestmark = pytest.mark.skipif(
    not ADMIN_URL or not APP_URL,
    reason="需要独立测试 PostgreSQL 的管理员及受限运行 DSN",
)


def _migrate():
    from scripts.migrate_accounting import migrate

    migrate(ADMIN_URL)


def _user(directory, name):
    identity = SimpleNamespace(user_id=name, display_name=name, email=f"{name}@example.test")
    directory.register_identity(identity)
    return identity


def _pg_case(db, suffix):
    directory = DirectoryService(db)
    accounting = AccountingService(db)
    ledgers = LedgersService(db)
    opening = OpeningService(db)
    posting = PostingService(db)
    subledger = SubledgerService(db)
    writeoff = WriteoffService(db)

    def named(part):
        return f"fix05-{suffix}-{part}"

    owner = _user(directory, named("owner"))
    firm = directory.create_firm(owner.user_id, FirmCreate(name=f"FIX05 PG合成回单事务所-{suffix}"))
    manager = Actor(owner.user_id, firm["id"])
    company = directory.create_company(
        manager, CompanyCreate(name=f"FIX05 PG合成回单公司-{suffix}")
    )
    book = accounting.create_book(
        manager,
        BookCreate(
            name=f"FIX05 PG合成回单账套-{suffix}",
            period=PERIOD,
            company_id=company["id"],
        ),
    )

    def member(name: str, firm_role: str, book_role: str) -> Actor:
        identity = _user(directory, named(name))
        directory.grant_firm_member(manager, FirmMemberGrant(email=identity.email, role=firm_role))
        directory.grant_book_member(
            manager, book["id"], identity.user_id, BookMemberGrant(role=book_role)
        )
        return Actor(identity.user_id, firm["id"])

    maker = member("maker", "operator", "editor")
    reviewer = member("reviewer", "reviewer", "reviewer")
    viewer = member("viewer", "operator", "viewer")
    ledgers.grant_manager(
        manager,
        book["id"],
        ManagerGrant(user_id=reviewer.user_id, reason="FIX05 PG合成期初独立复核"),
    )
    with db.transaction(actor=manager) as conn:
        ledger_id = conn.execute(
            "SELECT ledger_id FROM ledger_periods WHERE book_id=?", (book["id"],)
        ).fetchone()[0]
    policy = opening.create_policy(
        manager,
        PolicyCreate(
            ledger_id=ledger_id,
            standard_kind="small_enterprise",
            taxpayer_kind="small_scale",
            formal_book_system="local",
            effective_from="2026-01",
            effective_to="2026-12",
            reason="FIX05 PG合成核算政策",
        ),
    )
    opening.approve_policy(reviewer, policy["id"])
    accounts = {
        code: opening.create_account(
            manager,
            AccountCreate(
                ledger_id=ledger_id,
                code=code,
                name=name,
                category=category,
                normal_balance=normal,
                effective_from="2026-01",
                effective_to="2026-12",
                reason="FIX05 PG合成核算科目",
            ),
        )
        for code, name, category, normal in (
            ("1002", "银行存款", "asset", "debit"),
            ("1122", "应收账款", "asset", "debit"),
            ("2202", "应付账款", "liability", "credit"),
            ("2241", "其他应付款", "liability", "credit"),
            ("6001", "主营业务收入", "income", "credit"),
            ("6601", "销售费用", "expense", "debit"),
            ("6602", "管理费用", "expense", "debit"),
        )
    }
    package = opening.create_package(
        manager,
        OpeningPackageCreate(ledger_id=ledger_id, target_period=PERIOD, policy_id=policy["id"]),
    )
    version = opening.import_version(
        manager,
        package["package"]["id"],
        OpeningImport(
            idempotency_key=f"fix05-pg-opening-{suffix}",
            reason="FIX05 PG合成零期初，不编造业务余额",
            lines=[
                OpeningLineInput(
                    account_id=account["id"],
                    account_version=_version(account),
                    year_opening="0.00",
                    ytd_debit="0.00",
                    ytd_credit="0.00",
                    opening="0.00",
                )
                for account in accounts.values()
            ],
        ),
    )
    version_id = version["version"]["id"]
    opening.validate_version(manager, version_id)
    opening.submit_version(
        manager,
        version_id,
        OpeningCommand(expected_version=1, reason="提交 FIX05 PG 零余额期初"),
    )
    opening.approve_version(
        reviewer,
        version_id,
        OpeningCommand(expected_version=1, reason="独立确认 FIX05 PG 期初"),
    )
    opening.freeze_version(
        reviewer,
        version_id,
        OpeningCommand(expected_version=1, reason="冻结 FIX05 PG 期初"),
    )
    posting.bind_opening(
        manager,
        OpeningBind(
            book_id=book["id"],
            package_version_id=version_id,
            reason="FIX05 PG 绑定期初",
        ),
    )
    entities = {}
    for code, name in (
        ("CUST-A", "合成客户甲"),
        ("CUST-B", "合成客户乙"),
        ("SUP-A", "合成供方甲"),
    ):
        entities[name] = ledgers.create_entity(
            manager,
            book["id"],
            EntityCreate(kind="counterparty", code=code, name=name),
        )
    for kind, code in (("receivable", "1122"), ("payable", "2202")):
        subledger.configure_control_account(
            manager,
            ControlAccountCreate(
                book_id=book["id"],
                kind=kind,
                control_account_id=accounts[code]["id"],
                control_account_version=_version(accounts[code]),
                required_aux=[],
                effective_from="2026-01",
                reason="FIX05 PG合成控制科目",
            ),
        )
    bank_account = subledger.create_bank_account(
        manager,
        BankAccountCreate(
            book_id=book["id"],
            name="合成基本户",
            ledger_account_id=accounts["1002"]["id"],
            ledger_account_version=_version(accounts["1002"]),
            reason="FIX05 PG合成银行账户",
        ),
    )

    def item(name, kind, amount, day, account_code):
        return subledger.create_item(
            manager,
            OpenItemCreate(
                book_id=book["id"],
                kind=kind,
                counterparty_id=entities[name]["id"],
                control_account_id=accounts[account_code]["id"],
                control_account_version=_version(accounts[account_code]),
                original_date=f"2026-10-{day:02d}",
                due_date="2026-10-28",
                amount=amount,
                reason="FIX05 PG合成未结事项",
            ),
        )

    return SimpleNamespace(
        db=db,
        directory=directory,
        accounting=accounting,
        opening=opening,
        posting=posting,
        subledger=subledger,
        writeoff=writeoff,
        manager=manager,
        maker=maker,
        reviewer=reviewer,
        viewer=viewer,
        book=book,
        accounts=accounts,
        entities=entities,
        bank_account=bank_account,
        item=item,
    )


def _pg_bank_receipt(case, suffix):
    case.item("合成客户甲", "receivable", "100.00", 5, "1122")
    receipt_result = case.writeoff.import_file(
        case.maker,
        WriteoffImportCreate(
            book_id=case.book["id"],
            bank="chengdu_bank",
            kind="bank_receipt",
            filename="chengdu_bank-receipts.csv",
            content=_csv(
                CD_RECEIPT_HEADER,
                [
                    "CD-1101,2026-10-15,收款,合成客户甲,622200001111,合成回单公司,622200009999,"
                    "80.00,规费,十月规费,HT-2026-11"
                ],
            ),
            bank_account_id=case.bank_account["id"],
            idempotency_key=f"fix05-pg-receipt-{suffix}",
            reason="FIX05 PG合成导入",
        ),
    )
    statement_result = case.writeoff.import_file(
        case.reviewer,
        WriteoffImportCreate(
            book_id=case.book["id"],
            bank="chengdu_bank",
            kind="bank_statement",
            filename="chengdu_bank-statement.csv",
            content=_csv(
                CD_STATEMENT_HEADER,
                [
                    "LS-1101,2026-10-15,合成回单公司,622200009999,合成客户甲,622200001111,"
                    "贷,80.00,1800.00,规费,十月规费,HT-2026-11,CD-1101"
                ],
            ),
            bank_account_id=case.bank_account["id"],
            idempotency_key=f"fix05-pg-statement-{suffix}",
            reason="FIX05 PG合成导入",
        ),
    )
    assert statement_result["created"]["statement_lines"]
    return receipt_result["created"]["receipts"][0]


def _pg_confirm(service, case, finding, key):
    preview = service.preview_action(
        case.maker, finding["id"], ActionPreview(note="FIX05 PG 人工预览")
    )
    assert preview["status"] == "prepared"
    return preview, service.confirm_action(
        case.maker,
        preview["id"],
        ActionConfirm(
            fingerprint=preview["fingerprint"],
            confirmed=True,
            idempotency_key=key,
            note="FIX05 PG 人工核对后确认生成核销草稿单",
        ),
    )


def test_fix05_postgres_two_connections_revocation_takeover_and_single_write():
    _migrate()
    suffix = uuid4().hex[:10]
    db_a = Database(APP_URL)
    db_b = Database(APP_URL)
    case = _pg_case(db_a, suffix)
    receipt = _pg_bank_receipt(case, suffix)
    service_a = AgentOrchestratorService(db_a)
    service_b = AgentOrchestratorService(db_b)
    payload = {"investigation": _inv("bank_unmatched", receipt)}
    result = _run(
        service_a,
        case.maker,
        case.book["id"],
        "bank_match",
        payload,
        key=f"fix05-pg-run-{suffix}-1",
    )
    assert result["run"]["status"] == "completed", result
    finding = result["findings"][0]
    preview = service_a.preview_action(
        case.maker, finding["id"], ActionPreview(note="FIX05 PG 撤权前预览")
    )
    assert preview["status"] == "prepared"

    # 撤权（另一连接写入）后：确认/接管立即被拒，不产生任何写入。
    case.directory.grant_book_member(
        case.manager, case.book["id"], case.maker.user_id, BookMemberGrant(role="viewer")
    )
    with pytest.raises(AccountingError) as revoked_confirm:
        service_b.confirm_action(
            case.maker,
            preview["id"],
            ActionConfirm(
                fingerprint=preview["fingerprint"],
                confirmed=True,
                idempotency_key=f"fix05-pg-revoked-confirm-{suffix}",
            ),
        )
    assert revoked_confirm.value.status in (403, 404)
    with pytest.raises(AccountingError) as revoked_takeover:
        service_a.takeover_run(
            case.maker,
            result["run"]["id"],
            RunTakeoverRequest(reason="撤权后尝试接管"),
        )
    assert revoked_takeover.value.status in (403, 404)
    with case.db.transaction(actor=case.manager) as conn:
        assert conn.execute("SELECT COUNT(*) FROM writeoff_orders").fetchone()[0] == 0

    # 复核人经第二连接接管；旧预览确认被拒且不能重复接管。
    taken = service_b.takeover_run(
        case.reviewer,
        result["run"]["id"],
        RunTakeoverRequest(reason="FIX05 PG 人工发现回单疑点并接管"),
    )
    assert taken["run"]["status"] == "taken_over"
    assert taken["permissions"]["can_takeover"] is False
    assert taken["takeover_verification"]["current_source_version"]
    # 恢复编制权限后旧预览仍不能确认：接管在服务端使旧预览失效（409）。
    case.directory.grant_book_member(
        case.manager, case.book["id"], case.maker.user_id, BookMemberGrant(role="editor")
    )
    with pytest.raises(AccountingError) as after_takeover:
        service_a.confirm_action(
            case.maker,
            preview["id"],
            ActionConfirm(
                fingerprint=preview["fingerprint"],
                confirmed=True,
                idempotency_key=f"fix05-pg-after-takeover-{suffix}",
            ),
        )
    assert after_takeover.value.status == 409
    with pytest.raises(AccountingError) as repeated:
        service_b.takeover_run(
            case.reviewer,
            result["run"]["id"],
            RunTakeoverRequest(reason="重复接管"),
        )
    assert repeated.value.status == 409
    with case.db.transaction(actor=case.manager) as conn:
        assert conn.execute("SELECT COUNT(*) FROM writeoff_orders").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM agent_actions").fetchone()[0] == 1

    # 恢复编制权限后重新调查，经第二连接人工确认：唯一有效写入 + 幂等重放。
    fresh = _run(
        service_b,
        case.maker,
        case.book["id"],
        "bank_match",
        payload,
        key=f"fix05-pg-run-{suffix}-2",
    )
    assert fresh["run"]["status"] == "completed", fresh
    fresh_preview, confirmed = _pg_confirm(
        service_a, case, fresh["findings"][0], f"fix05-pg-confirm-{suffix}"
    )
    assert confirmed["action"]["status"] == "confirmed"
    assert confirmed["receipt"]["status"] == "succeeded"
    assert confirmed["result"]["auto_posting"] is False
    replay = service_b.confirm_action(
        case.maker,
        fresh_preview["id"],
        ActionConfirm(
            fingerprint=fresh_preview["fingerprint"],
            confirmed=True,
            idempotency_key=f"fix05-pg-confirm-{suffix}",
        ),
    )
    assert replay["replayed"] is True
    assert replay["result"]["order"]["id"] == confirmed["result"]["order"]["id"]
    with case.db.transaction(actor=case.manager) as conn:
        assert conn.execute("SELECT COUNT(*) FROM writeoff_orders").fetchone()[0] == 1
    overview = service_a.overview(case.manager, case.book["id"])
    assert overview["cost"]["model_calls"] == 0
    assert overview["cost"]["model_cost_micros"] == 0


def test_fix05_postgres_late_worker_after_two_connection_takeover_is_discarded():
    _migrate()
    suffix = uuid4().hex[:10]
    db_a = Database(APP_URL)
    db_b = Database(APP_URL)
    case = _pg_case(db_a, suffix)
    receipt = _pg_bank_receipt(case, suffix)
    service_a = AgentOrchestratorService(db_a)
    service_b = AgentOrchestratorService(db_b)
    holder = {}

    def hook(stage, ctx):
        if stage == "load_target" and stage not in holder:
            holder[stage] = ctx.get("run_id")
            holder["taken"] = service_b.takeover_run(
                case.reviewer,
                ctx["run_id"],
                RunTakeoverRequest(reason="FIX05 PG 运行中经第二连接人工接管"),
            )

    service_a._investigation_hook = hook
    try:
        late = _run(
            service_a,
            case.maker,
            case.book["id"],
            "bank_match",
            {"investigation": _inv("bank_unmatched", receipt)},
            key=f"fix05-pg-late-{suffix}",
        )
    finally:
        service_a._investigation_hook = None
    assert late["late_worker_discarded"] is True
    assert late["run"]["status"] == "taken_over"
    assert late["findings"] == []
    assert holder["taken"]["run"]["status"] == "taken_over"
    assert holder["taken"]["takeover_verification"]["current_source_version"]
    with case.db.transaction(actor=case.manager) as conn:
        assert conn.execute("SELECT COUNT(*) FROM agent_actions").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM writeoff_orders").fetchone()[0] == 0
        run_row = conn.execute(
            "SELECT status, summary_json FROM agent_runs WHERE id=?",
            (late["run"]["id"],),
        ).fetchone()
    assert run_row["status"] == "taken_over"
    assert run_row["summary_json"] in (None, "", "{}")
