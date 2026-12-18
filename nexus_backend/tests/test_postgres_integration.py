"""Real PostgreSQL checks, enabled only with dedicated explicit test DSNs."""
import csv
import hashlib
import io
import json
import os
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from uuid import uuid4

import pytest

from period_fixtures import complete_month_close

from app.accounting.database import Database
from app.accounting.models import ApprovalRequest, BookCreate, ExportRequest, ImportRequest
from app.accounting.directory import DirectoryService
from app.accounting.models import BookMemberGrant, CompanyMemberGrant, DepartmentCreate, FirmCreate
from app.accounting.service import AccountingError, AccountingService, Actor

ADMIN_URL = os.getenv("ACCOUNTING_TEST_POSTGRES_URL")
APP_URL = os.getenv("ACCOUNTING_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not ADMIN_URL or not APP_URL, reason="需要独立测试 PostgreSQL 的管理员及受限运行 DSN")


@pytest.fixture(scope="module")
def postgres():
    import psycopg
    from scripts.migrate_accounting import migrate
    migrate(ADMIN_URL)
    return Database(APP_URL), psycopg


@pytest.fixture
def case(postgres):
    db, psycopg = postgres
    suffix = uuid4().hex
    actor = Actor(user_id="pg-user-" + suffix, firm_id="pg-firm-" + suffix)
    with psycopg.connect(ADMIN_URL) as conn:
        conn.execute("INSERT INTO accounting.users(id,name,email) VALUES(%s,%s,%s)", (actor.user_id, "测试会计", suffix + "@example.test"))
        conn.execute("INSERT INTO accounting.firms(id,name,created_by) VALUES(%s,%s,%s)", (actor.firm_id, "隔离测试事务所", actor.user_id))
        conn.execute("INSERT INTO accounting.memberships(firm_id,user_id,role) VALUES(%s,%s,'owner')", (actor.firm_id, actor.user_id))
    service = AccountingService(db)
    book = service.create_book(actor, BookCreate(name="真实PG测试企业", period="2026-10"))
    result = SimpleNamespace(db=db, psycopg=psycopg, service=service, actor=actor, book=book["id"], company=book["company_id"])
    # A real, separate reviewer; the maker gains no additional permission.
    result.reviewer = peer(result, firm_role="reviewer", book_role="reviewer")
    return result


def request(**changes):
    row = {"external_id": "bank-001", "date": "2026-10-01", "description": "办公用品", "counterparty": "测试供应商", "amount": "0.30", "direction": "expense", "evidence_ref": "测试发票"}
    return ImportRequest(source_name="PG集成测试", rows=[{**row, **changes}])


def create_draft(case, **changes):
    case.service.import_sources(case.actor, case.book, request(**changes))
    case.service.suggestions(case.actor, case.book)
    return next(
        draft
        for draft in case.service.get_book(case.actor, case.book)["drafts"]
        if draft["status"] == "draft"
    )


def peer(case, firm_role=None, book_role=None, company_role=None, other_firm=False):
    actor = Actor(user_id="pg-peer-" + uuid4().hex, firm_id="other-firm-" + uuid4().hex if other_firm else case.actor.firm_id)
    with case.psycopg.connect(ADMIN_URL) as conn:
        conn.execute("INSERT INTO accounting.users(id,name) VALUES(%s,'测试协作者')", (actor.user_id,))
        if other_firm:
            conn.execute("INSERT INTO accounting.firms(id,name) VALUES(%s,'其他测试事务所')", (actor.firm_id,))
        if firm_role:
            conn.execute("INSERT INTO accounting.memberships VALUES(%s,%s,%s)", (actor.firm_id, actor.user_id, firm_role))
        if company_role:
            conn.execute("INSERT INTO accounting.company_memberships(company_id,user_id,role) VALUES(%s,%s,%s)", (case.company, actor.user_id, company_role))
        if book_role:
            conn.execute("INSERT INTO accounting.book_access(book_id,firm_id,user_id,role) VALUES(%s,%s,%s,%s)", (case.book, case.actor.firm_id, actor.user_id, book_role))
    return actor


def test_postgres_full_workflow_precision_dedup_close_and_receipt(case):
    draft = create_draft(case, amount="999999999999.99")
    assert draft["source_amount"] == "999999999999.99"
    assert case.service.import_sources(case.actor, case.book, request(amount="999999999999.99")) == {"imported": 0, "duplicates": 1}
    case.service.approve(case.reviewer, case.book, draft["id"], ApprovalRequest(expected_version=draft["version"]))
    export = ExportRequest(draft_ids=[draft["id"]], idempotency_key="pg-complete-export")
    receipt = case.service.export(case.actor, case.book, export)
    assert receipt["purpose"] == "formal" and receipt["rehearsal"] is False
    complete_month_close(case.service, case.actor, case.book)
    assert case.service.export(case.actor, case.book, export) == receipt
    detail = case.service.get_export(case.actor, case.book, receipt["id"])
    assert detail.pop("ledger_authority")["authority"] == "ours"
    assert detail.pop("read_only") is False
    assert detail.pop("synthetic_lineage") is False
    assert detail == receipt
    with pytest.raises(AccountingError, match="已关闭"):
        case.service.import_sources(case.actor, case.book, request(external_id="new"))
    with case.db.transaction(actor=case.actor) as conn:
        row = conn.execute("SELECT sum(amount_cents) AS total FROM sources WHERE book_id=?", (case.book,)).fetchone()
        assert row[0] == row["total"] == 99999999999999 and isinstance(row[0], int)


def _insert_legacy_payroll_request_pg(case, request_id="pg-legacy-payroll-request"):
    content = {
        "book_id": case.book,
        "command_key": "payroll:g0-legacy-pg-0001",
        "voucher_date": "2026-10-31",
        "voucher_type": "记",
        "description": "旧版本遗留合成工资计提",
        "reason": "旧版本遗留合成工资申请",
        "relation_kind": None,
        "original_voucher_id": None,
        "lines": [
            {
                "account_id": "legacy-expense-account",
                "account_version": 1,
                "debit": "100.00",
                "credit": "0.00",
                "auxiliary_values": {},
                "source_ref": "legacy-payroll",
            },
            {
                "account_id": "legacy-payable-account",
                "account_version": 1,
                "debit": "0.00",
                "credit": "100.00",
                "auxiliary_values": {},
                "source_ref": "legacy-payroll",
            },
        ],
    }
    raw = json.dumps(content, ensure_ascii=False, separators=(",", ":"))
    fingerprint = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    # 以真实操作者事务写入旧版本遗留的合成工资待审申请，触发器会按当前身份与策略版本校验；
    # 之后的导出、派生标志与阻断均由真实服务读取该历史来源。
    with case.db.transaction(write=True, actor=case.actor) as conn:
        conn.execute(
            "INSERT INTO manual_review_requests(id,book_id,version,prepared_by,status,"
            "policy_version,content_json,content_fingerprint,command_key,reason,independent,"
            "review_reason,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                request_id,
                case.book,
                1,
                case.actor.user_id,
                "pending",
                0,
                raw,
                fingerprint,
                content["command_key"],
                content["reason"],
                0,
                "",
                "2026-10-31T00:00:00.000Z",
            ),
        )


def test_postgres_receipt_flags_survive_rehearsal_and_legacy_lineage(case):
    draft = create_draft(case)
    case.service.approve(case.reviewer, case.book, draft["id"], ApprovalRequest(expected_version=draft["version"]))
    request = ExportRequest(draft_ids=[draft["id"]], idempotency_key="pg-formal-receipt-001")
    receipt = case.service.export(case.actor, case.book, request)
    assert receipt["purpose"] == "formal" and receipt["rehearsal"] is False
    detail = case.service.get_export(case.actor, case.book, receipt["id"])
    assert detail["purpose"] == "formal" and detail["rehearsal"] is False
    assert detail.pop("ledger_authority")["authority"] == "ours"
    assert detail.pop("read_only") is False and detail.pop("synthetic_lineage") is False
    assert detail == receipt

    with case.psycopg.connect(ADMIN_URL) as conn:
        conn.execute("UPDATE accounting.books SET purpose='rehearsal' WHERE id=%s", (case.book,))
    second = create_draft(case, external_id="bank-001:0002", evidence_ref="测试发票002")
    case.service.approve(case.reviewer, case.book, second["id"], ApprovalRequest(expected_version=second["version"]))
    rehearsal_request = ExportRequest(draft_ids=[second["id"]], idempotency_key="pg-rehearsal-receipt-002")
    rehearsal = case.service.export(case.actor, case.book, rehearsal_request)
    assert rehearsal["purpose"] == "rehearsal" and rehearsal["rehearsal"] is True
    rows = list(csv.reader(io.StringIO(rehearsal["csv"].lstrip("\ufeff"))))
    assert rows[0][-1] == "数据性质" and rows[1][-1] == "演练数据（不可作为正式账务）"
    _insert_legacy_payroll_request_pg(case)
    listed = case.service.list_exports(case.actor, case.book)
    assert listed["purpose"] == "rehearsal" and listed["rehearsal"] is True
    assert listed["synthetic_lineage"] is True
    assert {row["id"]: row for row in listed["exports"]}[rehearsal["id"]]["read_only"] is False
    detail = case.service.get_export(case.actor, case.book, rehearsal["id"])
    assert detail["purpose"] == "rehearsal" and detail["rehearsal"] is True
    assert detail.pop("ledger_authority")["authority"] == "ours"
    assert detail.pop("synthetic_lineage") is True and detail.pop("read_only") is False
    assert detail == rehearsal

    with case.psycopg.connect(ADMIN_URL) as conn:
        conn.execute("UPDATE accounting.books SET purpose='formal' WHERE id=%s", (case.book,))
        stored = conn.execute(
            "SELECT csv,count,filename FROM accounting.exports WHERE id=%s", (rehearsal["id"],)
        ).fetchone()
    detail = case.service.get_export(case.actor, case.book, rehearsal["id"])
    assert detail["purpose"] == "formal" and detail["rehearsal"] is False
    assert detail.pop("ledger_authority")["authority"] == "ours"
    assert detail.pop("synthetic_lineage") is True and detail.pop("read_only") is True
    persistent = ("id", "csv", "count", "filename")
    assert {key: detail[key] for key in persistent} == {key: rehearsal[key] for key in persistent}
    assert stored == (rehearsal["csv"], rehearsal["count"], rehearsal["filename"])
    listed = case.service.list_exports(case.actor, case.book)
    assert listed["purpose"] == "formal" and listed["rehearsal"] is False
    assert listed["synthetic_lineage"] is True
    assert {row["id"]: row for row in listed["exports"]}[rehearsal["id"]]["read_only"] is True
    for replay in (rehearsal_request, ExportRequest(draft_ids=[second["id"]], idempotency_key="pg-formal-blocked-003")):
        with pytest.raises(AccountingError, match="合成工资演练来源记录") as error:
            case.service.export(case.actor, case.book, replay)
        assert error.value.status == 409
    assert len(case.service.list_exports(case.actor, case.book)["exports"]) == 2


def test_postgres_revoked_access_cannot_read_or_export_receipt(case):
    draft = create_draft(case)
    case.service.approve(case.reviewer, case.book, draft["id"], ApprovalRequest(expected_version=draft["version"]))
    request = ExportRequest(draft_ids=[draft["id"]], idempotency_key="pg-revoked-receipt-001")
    receipt = case.service.export(case.reviewer, case.book, request)
    assert case.service.get_export(case.reviewer, case.book, receipt["id"])["id"] == receipt["id"]
    assert len(case.service.list_exports(case.reviewer, case.book)["exports"]) == 1
    with case.psycopg.connect(ADMIN_URL) as conn:
        conn.execute(
            "DELETE FROM accounting.book_access WHERE book_id=%s AND user_id=%s",
            (case.book, case.reviewer.user_id),
        )
    for call in (
        lambda: case.service.get_export(case.reviewer, case.book, receipt["id"]),
        lambda: case.service.list_exports(case.reviewer, case.book),
        lambda: case.service.export(case.reviewer, case.book, request),
    ):
        with pytest.raises(AccountingError) as error:
            call()
        assert error.value.status == 404
    assert len(case.service.list_exports(case.actor, case.book)["exports"]) == 1


def test_postgres_export_rejects_stale_preview_version_without_receipt(case):
    draft = create_draft(case)
    stale = [{"draft_id": draft["id"], "version": draft["version"]}]
    approved = case.service.approve(case.reviewer, case.book, draft["id"], ApprovalRequest(expected_version=draft["version"]))
    request = ExportRequest(draft_ids=[draft["id"]], idempotency_key="pg-stale-preview-001")
    with pytest.raises(AccountingError, match="预览后凭证集合或版本已变化") as error:
        case.service.export(case.actor, case.book, request, expected_drafts=stale)
    assert error.value.status == 409
    assert case.service.list_exports(case.actor, case.book)["exports"] == []
    current = [{"draft_id": draft["id"], "version": approved["version"]}]
    receipt = case.service.export(case.actor, case.book, request, expected_drafts=current)
    assert receipt["count"] == 1


def test_postgres_concurrent_import_approval_and_export_are_atomic(case):
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: case.service.import_sources(case.actor, case.book, request()), range(4)))
    assert sum(x["imported"] for x in results) == 1
    case.service.suggestions(case.actor, case.book)
    draft = case.service.get_book(case.actor, case.book)["drafts"][0]
    def approve(_):
        try:
            return case.service.approve(case.reviewer, case.book, draft["id"], ApprovalRequest(expected_version=draft["version"]))["status"]
        except AccountingError as error:
            return error.status
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(approve, range(4)))
    assert results.count("approved") == 1 and results.count(409) == 3
    export = ExportRequest(draft_ids=[draft["id"]], idempotency_key="pg-concurrent-export")
    with ThreadPoolExecutor(max_workers=4) as pool:
        receipts = list(pool.map(lambda _: case.service.export(case.actor, case.book, export), range(4)))
    assert all(item == receipts[0] for item in receipts)
    assert len(case.service.list_exports(case.actor, case.book)["exports"]) == 1


def test_postgres_service_bypass_queries_still_respect_rls(case):
    create_draft(case)
    actors = [peer(case, firm_role="reviewer"), peer(case, firm_role="owner", other_firm=True), peer(case, company_role="employee", book_role="editor")]
    for actor in actors:
        with case.db.transaction(actor=actor) as conn:
            assert conn.execute("SELECT * FROM books WHERE id=?", (case.book,)).fetchall() == []
            assert conn.execute("SELECT * FROM sources WHERE book_id=?", (case.book,)).fetchall() == []
            assert conn.execute("SELECT * FROM drafts WHERE book_id=?", (case.book,)).fetchall() == []
    finance = peer(case, company_role="finance", book_role="editor")
    assert case.service.get_book(finance, case.book)["sources"]
    with case.db.transaction(actor=finance) as conn:
        assert conn.execute("SELECT * FROM sources WHERE book_id=?", (case.book,)).fetchone()
    with pytest.raises(case.psycopg.errors.InsufficientPrivilege):
        peer(case, company_role="finance", book_role="reviewer")


def test_postgres_viewer_cannot_write_and_operator_cannot_approve(case):
    draft = create_draft(case)
    viewer = peer(case, firm_role="viewer", book_role="viewer")
    with case.db.transaction(write=True, actor=viewer) as conn:
        assert conn.execute("UPDATE drafts SET description='forbidden' WHERE id=?", (draft["id"],)).rowcount == 0
    with pytest.raises(AccountingError) as error:
        case.service.import_sources(viewer, case.book, request(external_id="forbidden"))
    assert error.value.status == 403
    operator = peer(case, firm_role="operator", book_role="editor")
    with pytest.raises(AccountingError) as error:
        case.service.approve(operator, case.book, draft["id"], ApprovalRequest(expected_version=draft["version"]))
    assert error.value.status == 403
    with pytest.raises(case.psycopg.errors.InsufficientPrivilege):
        peer(case, firm_role="operator", book_role="reviewer")


def test_postgres_suspended_customer_and_revoked_user_lose_access_immediately(case):
    create_draft(case)
    with case.psycopg.connect(ADMIN_URL) as conn:
        conn.execute("UPDATE accounting.firm_clients SET status='suspended' WHERE firm_id=%s AND company_id=%s", (case.actor.firm_id, case.company))
    with case.db.transaction(actor=case.actor) as conn:
        assert conn.execute("SELECT * FROM sources WHERE book_id=?", (case.book,)).fetchall() == []
    with pytest.raises(AccountingError) as error:
        case.service.get_book(case.actor, case.book)
    assert error.value.status == 404
    with case.psycopg.connect(ADMIN_URL) as conn:
        conn.execute("UPDATE accounting.firm_clients SET status='active' WHERE firm_id=%s AND company_id=%s", (case.actor.firm_id, case.company))
        conn.execute("UPDATE accounting.users SET active=0 WHERE id=%s", (case.actor.user_id,))
    with case.db.transaction(actor=case.actor) as conn:
        assert conn.execute("SELECT * FROM sources WHERE book_id=?", (case.book,)).fetchall() == []
    with pytest.raises(AccountingError) as error:
        case.service.get_book(case.actor, case.book)
    assert error.value.status == 403


def test_postgres_read_transaction_keeps_consistent_snapshot(case):
    with case.db.transaction(actor=case.actor) as conn:
        assert conn.execute("SELECT COUNT(*) FROM sources WHERE book_id=?", (case.book,)).fetchone()[0] == 0
        case.service.import_sources(case.actor, case.book, request())
        assert conn.execute("SELECT COUNT(*) FROM sources WHERE book_id=?", (case.book,)).fetchone()[0] == 0
    assert len(case.service.get_book(case.actor, case.book)["sources"]) == 1


def test_postgres_system_role_cannot_access_ledger_and_runtime_is_restricted(case):
    # Projection reads moved to the dedicated accounting_projection login.
    # accounting_system must not read business sources or the formal ledger.
    with pytest.raises(case.psycopg.errors.InsufficientPrivilege):
        with case.db.transaction(system=True) as conn:
            conn.execute("SELECT COUNT(*) FROM sources")
    with pytest.raises(case.psycopg.errors.InsufficientPrivilege):
        with case.db.transaction(system=True) as conn:
            conn.execute("SELECT * FROM vouchers")
    with pytest.raises(case.psycopg.errors.InsufficientPrivilege):
        with case.db.transaction(write=True, system=True) as conn:
            conn.execute("INSERT INTO sources(id,book_id) VALUES('x','y')")
    # Migration159 defines an administrator-only, global recovery audit.
    # It is not a tenant table and application users must not read or write it.
    with pytest.raises(case.psycopg.errors.InsufficientPrivilege):
        with case.db.transaction(actor=case.actor) as conn:
            conn.execute("SELECT * FROM recovery_release_audit")
    with pytest.raises(case.psycopg.errors.InsufficientPrivilege):
        with case.db.transaction(write=True, actor=case.actor) as conn:
            conn.execute(
                "INSERT INTO recovery_release_audit(restore_id,operator,reason,proof_json,inventory_sha256,created_at) VALUES(?,?,?,?,?,?)",
                (uuid4().hex, "synthetic", "runtime must not release", "{}", "0" * 64, "2026-10-25T10:00:00Z"),
            )
    with pytest.raises(RuntimeError, match="禁止"):
        Database(ADMIN_URL)
    with pytest.raises(ValueError, match="actor"):
        with case.db.transaction():
            pass
    with case.db.transaction(actor=case.actor) as conn:
        tables = conn.execute("SELECT relname,relrowsecurity,relforcerowsecurity FROM pg_class JOIN pg_namespace n ON n.oid=relnamespace WHERE n.nspname='accounting' AND relkind='r'").fetchall()
        # Explicit global catalogs/control records are not tenant rows.
        # Every tenant table must still have both ENABLE and FORCE RLS.
        global_catalogs = {
            "ai_endpoint_capabilities",
            "report_templates",
            "restore_state",
            "recovery_release_audit",
        }
        tenant_tables = [row for row in tables if row["relname"] not in global_catalogs]
        assert tenant_tables and all(
            row["relrowsecurity"] and row["relforcerowsecurity"] for row in tenant_tables
        )
        assert {row["relname"] for row in tables} >= global_catalogs


def test_postgres_onboarding_first_owner_and_multi_firm_discovery(postgres):
    db, _ = postgres
    user_id = "pg-new-user-" + uuid4().hex
    with db.transaction(write=True, system=True) as conn:
        conn.execute("INSERT INTO users(id,name) VALUES(?,'新会计')", (user_id,))
    firms = ["pg-new-firm-" + uuid4().hex for _ in range(2)]
    for firm in firms:
        with db.transaction(write=True, actor=Actor(user_id=user_id, firm_id="")) as conn:
            conn.execute("INSERT INTO firms(id,name,created_by) VALUES(?,'新事务所',?)", (firm, user_id))
            conn.execute("INSERT INTO memberships VALUES(?,?,'owner')", (firm, user_id))
    with db.transaction(actor=Actor(user_id=user_id, firm_id="")) as conn:
        discovered = {row[0] for row in conn.execute("SELECT f.id FROM firms f JOIN memberships m ON m.firm_id=f.id WHERE m.user_id=?", (user_id,))}
        assert set(firms) <= discovered


def test_postgres_export_audit_failure_rolls_back_status_and_receipt(case, monkeypatch):
    draft = create_draft(case)
    case.service.approve(case.reviewer, case.book, draft["id"], ApprovalRequest(expected_version=draft["version"]))
    def fail(*args):
        raise RuntimeError("模拟审计失败")
    monkeypatch.setattr(case.service, "_audit", fail)
    with pytest.raises(RuntimeError, match="模拟"):
        case.service.export(case.actor, case.book, ExportRequest(draft_ids=[draft["id"]], idempotency_key="pg-rollback-export"))
    listed = case.service.list_exports(case.actor, case.book)
    assert listed["exports"] == []
    assert listed["ledger_authority"]["authority"] == "ours"
    assert case.service.get_book(case.actor, case.book)["drafts"][0]["status"] == "approved"


def test_postgres_company_admin_cannot_change_mixed_firm_member_book_permissions(case):
    directory = DirectoryService(case.db)
    client_admin = peer(case, company_role="admin", book_role="viewer")
    mixed = peer(case, firm_role="operator", company_role="finance", book_role="editor")
    for action in (
        lambda: directory.grant_book_member(client_admin, case.book, mixed.user_id, BookMemberGrant(role="reviewer")),
        lambda: directory.revoke_book_member(client_admin, case.book, mixed.user_id),
    ):
        with pytest.raises(AccountingError) as error:
            action()
        assert error.value.status == 403


def test_postgres_directory_grants_department_and_client_firm_discovery(case):
    directory = DirectoryService(case.db)
    department = directory.create_department(case.actor, case.company, DepartmentCreate(name="销售部"))
    user_id = "pg-client-" + uuid4().hex
    email = uuid4().hex + "@example.test"
    with case.db.transaction(write=True, system=True) as conn:
        conn.execute("INSERT INTO users(id,name,email) VALUES(?,?,?)", (user_id, "企业财务", email))
    directory.grant_company_member(case.actor, case.company, CompanyMemberGrant(email=email, role="finance", department_id=department["id"]))
    with pytest.raises(AccountingError) as denied_reviewer:
        directory.grant_book_member(case.actor, case.book, user_id, BookMemberGrant(role="reviewer"))
    assert denied_reviewer.value.status == 403
    directory.grant_book_member(case.actor, case.book, user_id, BookMemberGrant(role="editor"))
    discovered = directory.me(user_id)
    assert discovered["current_firm_id"] == case.actor.firm_id
    assert discovered["permissions"]["manage_firm"] is False
    finance = Actor(user_id, case.actor.firm_id)
    draft = create_draft(case)
    assert case.service.get_book(finance, case.book)["drafts"]
    with pytest.raises(AccountingError) as cannot_approve:
        case.service.approve(finance, case.book, draft["id"], ApprovalRequest(expected_version=draft["version"]))
    assert cannot_approve.value.status == 403
    directory.revoke_company_member(case.actor, case.company, user_id)
    with pytest.raises(AccountingError) as error:
        case.service.get_book(finance, case.book)
    assert error.value.status == 404


def test_postgres_first_owner_cannot_claim_another_created_firm(case):
    stranger = peer(case)
    with pytest.raises(case.psycopg.errors.InsufficientPrivilege):
        with case.db.transaction(write=True, actor=stranger) as conn:
            conn.execute("INSERT INTO memberships(firm_id,user_id,role) VALUES(?,?,'owner')", (case.actor.firm_id, stranger.user_id))


def test_postgres_firm_revocation_removes_grants_for_suspended_customers(case):
    directory = DirectoryService(case.db)
    member = peer(case, firm_role="reviewer", book_role="reviewer")
    with case.psycopg.connect(ADMIN_URL) as conn:
        conn.execute("UPDATE accounting.firm_clients SET status='suspended' WHERE firm_id=%s AND company_id=%s", (case.actor.firm_id, case.company))
    assert directory.revoke_firm_member(case.actor, member.user_id) == {"revoked": True}
    with case.psycopg.connect(ADMIN_URL) as conn:
        assert conn.execute("SELECT COUNT(*) FROM accounting.book_access WHERE book_id=%s AND user_id=%s", (case.book, member.user_id)).fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM accounting.memberships WHERE firm_id=%s AND user_id=%s", (case.actor.firm_id, member.user_id)).fetchone()[0] == 0


@pytest.mark.parametrize("table", ["sources", "source_evidence", "exports"])
def test_postgres_runtime_cannot_rewrite_source_or_delivered_receipt(case, table):
    with pytest.raises(case.psycopg.errors.InsufficientPrivilege):
        with case.db.transaction(write=True, actor=case.actor) as conn:
            conn.execute(f"UPDATE {table} SET book_id=? WHERE book_id=?", (case.book, case.book))


def test_postgres_close_period_and_import_race_cannot_write_after_close(case):
    import threading
    from app.closing.service import ClosingService
    from app.closing.models import PreflightRequest, SnapshotReview, CloseRequest
    closing = ClosingService(case.db)
    snapshot = closing.preflight(case.actor, case.book, PreflightRequest(idempotency_key=uuid4().hex))
    closing.review(case.actor, case.book, snapshot['id'], SnapshotReview(reason='核实当前空月份全部资料完整', materials_confirmed=True))
    barrier = threading.Barrier(2)
    def import_source():
        barrier.wait()
        try:
            return case.service.import_sources(case.actor, case.book, request())
        except AccountingError as error:
            return error.status
    def close():
        barrier.wait()
        try:
            return closing.close(case.actor, case.book, CloseRequest(snapshot_id=snapshot['id'], reason='当前月结快照复核完毕'))
        except AccountingError as error:
            return error.status
    with ThreadPoolExecutor(max_workers=2) as pool:
        imported = pool.submit(import_source)
        closed = pool.submit(close)
        close_result = closed.result()
        result = imported.result()
    if isinstance(close_result, dict):
        assert close_result['status'] == 'closed' and result == 403
        assert case.service.get_book(case.actor, case.book)['sources'] == []
        with pytest.raises(AccountingError, match="已关闭"):
            case.service.import_sources(case.actor, case.book, request(external_id="later"))
    else:
        assert close_result == 409 and result == {"imported": 1, "duplicates": 0}
        assert closing.overview(case.actor, case.book)['period_status'] == 'open'
        assert closing.get_snapshot(case.actor, case.book, snapshot['id'])['stale']
