"""A1: real PostgreSQL 16/17 migration, forced RLS and direct-write guard checks."""

from __future__ import annotations

import hashlib
import json
import os
from uuid import uuid4

import pytest

from scripts.pg_suite_target import load_suite_target, verify_suite_target

pytestmark = pytest.mark.skipif(
    os.getenv("ACCOUNTING_AK05_ISOLATED_TARGET") != "1",
    reason="需要显式 AK05 四角色隔离 PostgreSQL 运行器",
)

ADMIN_URL = os.getenv("ACCOUNTING_TEST_POSTGRES_URL")
APP_URL = os.getenv("ACCOUNTING_TEST_DATABASE_URL")
WORKER_URL = os.getenv("ACCOUNTING_TEST_WORKER_DATABASE_URL")
PROJECTION_URL = os.getenv("ACCOUNTING_PROJECTION_DATABASE_URL")

P1_TABLES = (
    "accounting_documents",
    "accounting_document_lines",
    "accounting_document_events",
    "document_number_sequences",
    "accounting_document_vouchers",
    "book_document_voucher_roles",
    "accounting_document_attachments",
)

P1_TRIGGERS = {
    "accounting_documents": {
        "accounting_documents_guard",
        "accounting_documents_company_write",
    },
    "accounting_document_lines": {
        "accounting_document_lines_guard",
        "accounting_document_lines_company_write",
    },
    "accounting_document_events": {
        "accounting_document_events_guard",
        "accounting_document_events_company_write",
    },
    "document_number_sequences": {"document_number_sequences_company_write"},
    "accounting_document_vouchers": {
        "accounting_document_vouchers_guard",
        "accounting_document_vouchers_company_write",
    },
    "book_document_voucher_roles": {
        "book_document_voucher_roles_no_delete",
        "batch2_company_write_gate",
    },
    "accounting_document_attachments": {
        "accounting_document_attachments_no_update",
        "accounting_document_attachments_no_delete",
        "accounting_document_attachments_insert_guard",
        "batch2_company_write_gate",
    },
}

P1_POLICIES = {
    "accounting_documents": {"accounting_documents_tenant"},
    "accounting_document_lines": {"accounting_document_lines_tenant"},
    "accounting_document_events": {
        "accounting_document_events_read",
        "accounting_document_events_insert",
    },
    "document_number_sequences": {"document_number_sequences_tenant"},
    "accounting_document_vouchers": {"accounting_document_vouchers_tenant"},
    "book_document_voucher_roles": {
        "book_document_voucher_roles_read",
        "book_document_voucher_roles_insert",
        "book_document_voucher_roles_update",
    },
    "accounting_document_attachments": {
        "accounting_document_attachments_read",
        "accounting_document_attachments_insert",
    },
}

APP_PRIVILEGES = {
    "accounting_documents": {"SELECT", "INSERT", "UPDATE"},
    "accounting_document_lines": {"SELECT", "INSERT", "UPDATE", "DELETE"},
    "accounting_document_events": {"SELECT", "INSERT"},
    "document_number_sequences": {"SELECT", "INSERT", "UPDATE"},
    "accounting_document_vouchers": {"SELECT", "INSERT", "UPDATE"},
    "book_document_voucher_roles": {"SELECT", "INSERT", "UPDATE"},
    "accounting_document_attachments": {"SELECT", "INSERT"},
}

STAMP = "2026-12-15T08:00:00Z"


@pytest.fixture(scope="module")
def pg():
    import psycopg
    from scripts.migrate_accounting import migrate

    target = load_suite_target()
    if target is None:
        pytest.skip("A1 PG requires an explicit isolated PostgreSQL runner")
    target = verify_suite_target(target)
    assert (ADMIN_URL, APP_URL, WORKER_URL, PROJECTION_URL) == (
        target["admin"],
        target["app"],
        target["worker"],
        target["projection"],
    )
    migrate(target["admin"])
    yield psycopg


@pytest.fixture
def tenants(pg):
    psycopg = pg
    suffix = uuid4().hex[:8]
    ids = {
        "suffix": suffix,
        "owner_a": f"a1-{suffix}-owner-a",
        "editor_a": f"a1-{suffix}-editor-a",
        "reviewer_a": f"a1-{suffix}-reviewer-a",
        "owner_b": f"a1-{suffix}-owner-b",
        "firm_a": f"a1-{suffix}-firm-a",
        "firm_b": f"a1-{suffix}-firm-b",
        "co_a1": f"a1-{suffix}-co-a1",
        "co_a2": f"a1-{suffix}-co-a2",
        "co_b": f"a1-{suffix}-co-b",
        "book_a1": f"a1-{suffix}-book-a1",
        "book_a2": f"a1-{suffix}-book-a2",
        "book_b": f"a1-{suffix}-book-b",
        "doc_a1": f"a1-{suffix}-doc-a1",
        "doc_a2": f"a1-{suffix}-doc-a2",
        "doc_approved": f"a1-{suffix}-doc-approved",
        "doc_b": f"a1-{suffix}-doc-b",
        "line_a1": f"a1-{suffix}-line-a1",
        "line_a2": f"a1-{suffix}-line-a2",
        "line_approved": f"a1-{suffix}-line-approved",
        "line_b": f"a1-{suffix}-line-b",
        "event_a1": f"a1-{suffix}-event-a1",
        "event_a2": f"a1-{suffix}-event-a2",
        "event_approved": f"a1-{suffix}-event-approved",
        "event_b": f"a1-{suffix}-event-b",
        "att_a1": f"a1-{suffix}-att-a1",
        "att_b": f"a1-{suffix}-att-b",
        "seq_a1": f"a1-{suffix}-seq-a1",
        "seq_b": f"a1-{suffix}-seq-b",
        "req_a1": f"a1-{suffix}-req-a1",
        "req_a2": f"a1-{suffix}-req-a2",
        "req_b": f"a1-{suffix}-req-b",
        "req_b2": f"a1-{suffix}-req-b2",
        "link_a1": f"a1-{suffix}-link-a1",
        "link_b": f"a1-{suffix}-link-b",
        "role_a1": f"a1-{suffix}-role-a1",
        "role_b": f"a1-{suffix}-role-b",
    }
    with psycopg.connect(ADMIN_URL) as conn:
        for user in ("owner_a", "editor_a", "reviewer_a", "owner_b"):
            conn.execute(
                "INSERT INTO accounting.users(id,name,email) VALUES(%s,%s,%s)",
                (ids[user], user.replace("_", "-"), f"{ids[user]}@example.test"),
            )
        for firm, owner in (("firm_a", "owner_a"), ("firm_b", "owner_b")):
            conn.execute(
                "INSERT INTO accounting.firms(id,name,created_by) VALUES(%s,%s,%s)",
                (ids[firm], f"虚构A1隔离事务所{ids[firm]}", ids[owner]),
            )
        for firm, user, role in (
            ("firm_a", "owner_a", "owner"),
            ("firm_a", "editor_a", "operator"),
            ("firm_a", "reviewer_a", "reviewer"),
            ("firm_b", "owner_b", "owner"),
        ):
            conn.execute(
                "INSERT INTO accounting.memberships(firm_id,user_id,role) VALUES(%s,%s,%s)",
                (ids[firm], ids[user], role),
            )
        for company in ("co_a1", "co_a2", "co_b"):
            conn.execute(
                "INSERT INTO accounting.companies(id,name,tax_id) VALUES(%s,%s,%s)",
                (ids[company], f"虚构A1隔离企业{ids[company]}", ""),
            )
        conn.execute(
            "INSERT INTO accounting.firm_clients(firm_id,company_id) VALUES(%s,%s),(%s,%s),(%s,%s)",
            (ids["firm_a"], ids["co_a1"], ids["firm_a"], ids["co_a2"], ids["firm_b"], ids["co_b"]),
        )
        for book, firm, company in (
            ("book_a1", "firm_a", "co_a1"),
            ("book_a2", "firm_a", "co_a2"),
            ("book_b", "firm_b", "co_b"),
        ):
            conn.execute(
                "INSERT INTO accounting.books(id,firm_id,company_id,name,period) "
                "VALUES(%s,%s,%s,%s,'2026-10')",
                (ids[book], ids[firm], ids[company], f"虚构A1账套{ids[book]}"),
            )
        conn.execute(
            "INSERT INTO accounting.book_access(book_id,firm_id,user_id,role) VALUES(%s,%s,%s,'editor')",
            (ids["book_a1"], ids["firm_a"], ids["editor_a"]),
        )
        document_sql = (
            "INSERT INTO accounting.accounting_documents("
            "id,firm_id,company_id,book_id,document_type,document_no,period,document_date,summary,"
            "total_amount_cents,status,version,created_by,created_at,updated_at,"
            "submitted_by,submitted_at,reviewed_by,reviewed_at) "
            "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)"
        )
        conn.execute(
            document_sql,
            (
                ids["doc_a1"],
                ids["firm_a"],
                ids["co_a1"],
                ids["book_a1"],
                "income_confirmation",
                "记-202610-0001",
                "2026-10",
                "2026-10-15",
                "A1 草稿甲",
                10000,
                "draft",
                1,
                ids["owner_a"],
                STAMP,
                STAMP,
                None,
                None,
                None,
                None,
            ),
        )
        conn.execute(
            document_sql,
            (
                ids["doc_a2"],
                ids["firm_a"],
                ids["co_a2"],
                ids["book_a2"],
                "accrual_amortization",
                "记-202610-0002",
                "2026-10",
                "2026-10-16",
                "A1 草稿乙",
                20000,
                "draft",
                1,
                ids["owner_a"],
                STAMP,
                STAMP,
                None,
                None,
                None,
                None,
            ),
        )
        conn.execute(
            document_sql,
            (
                ids["doc_approved"],
                ids["firm_a"],
                ids["co_a1"],
                ids["book_a1"],
                "receipt_settlement",
                "记-202610-0004",
                "2026-10",
                "2026-10-17",
                "A1 已批准单据",
                30000,
                "draft",
                1,
                ids["owner_a"],
                STAMP,
                STAMP,
                None,
                None,
                None,
                None,
            ),
        )
        conn.execute(
            document_sql,
            (
                ids["doc_b"],
                ids["firm_b"],
                ids["co_b"],
                ids["book_b"],
                "income_confirmation",
                "记-202610-0003",
                "2026-10",
                "2026-10-18",
                "A1 乙事务所草稿",
                40000,
                "draft",
                1,
                ids["owner_b"],
                STAMP,
                STAMP,
                None,
                None,
                None,
                None,
            ),
        )
        for line_id, firm, company, document, line_no, summary, amount, direction in (
            ("line_a1", "firm_a", "co_a1", "doc_a1", 1, "A1 行甲", 10000, "debit"),
            ("line_a2", "firm_a", "co_a2", "doc_a2", 1, "A1 行乙", 20000, "debit"),
            ("line_approved", "firm_a", "co_a1", "doc_approved", 1, "A1 行已批", 30000, "debit"),
            ("line_b", "firm_b", "co_b", "doc_b", 1, "A1 行丙", 40000, "credit"),
        ):
            conn.execute(
                "INSERT INTO accounting.accounting_document_lines("
                "id,firm_id,company_id,document_id,line_no,summary,amount_cents,direction) "
                "VALUES(%s,%s,%s,%s,%s,%s,%s,%s)",
                (
                    ids[line_id],
                    ids[firm],
                    ids[company],
                    ids[document],
                    line_no,
                    summary,
                    amount,
                    direction,
                ),
            )
        for event_id, firm, company, document, actor, actor_firm in (
            ("event_a1", "firm_a", "co_a1", "doc_a1", "owner_a", "firm_a"),
            ("event_a2", "firm_a", "co_a2", "doc_a2", "owner_a", "firm_a"),
            ("event_approved", "firm_a", "co_a1", "doc_approved", "owner_a", "firm_a"),
            ("event_b", "firm_b", "co_b", "doc_b", "owner_b", "firm_b"),
        ):
            conn.execute(
                "INSERT INTO accounting.accounting_document_events("
                "id,firm_id,company_id,document_id,sequence,action,from_status,to_status,"
                "actor_id,actor_firm_id,note,created_at) "
                "VALUES(%s,%s,%s,%s,1,'created',NULL,'draft',%s,%s,'',%s)",
                (
                    ids[event_id],
                    ids[firm],
                    ids[company],
                    ids[document],
                    ids[actor],
                    ids[actor_firm],
                    STAMP,
                ),
            )
        cursor = conn.execute(
            "UPDATE accounting.accounting_documents SET status='submitted', submitted_by=%s, "
            "submitted_at=%s, version=2, updated_by=%s, updated_at=%s WHERE id=%s",
            (ids["owner_a"], STAMP, ids["owner_a"], STAMP, ids["doc_approved"]),
        )
        assert cursor.rowcount == 1
        cursor = conn.execute(
            "UPDATE accounting.accounting_documents SET status='approved', reviewed_by=%s, "
            "reviewed_at=%s, version=3, updated_by=%s, updated_at=%s WHERE id=%s",
            (ids["reviewer_a"], STAMP, ids["owner_a"], STAMP, ids["doc_approved"]),
        )
        assert cursor.rowcount == 1
        for att_id, firm, company, book, document, creator, key in (
            ("att_a1", "firm_a", "co_a1", "book_a1", "doc_a1", "owner_a", "a1-a/att-a1"),
            ("att_b", "firm_b", "co_b", "book_b", "doc_b", "owner_b", "a1-b/att-b"),
        ):
            conn.execute(
                "INSERT INTO accounting.accounting_document_attachments("
                "id,firm_id,company_id,book_id,document_id,storage_key,filename,media_type,"
                "sha256,size_bytes,created_by,created_at) "
                "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (
                    ids[att_id],
                    ids[firm],
                    ids[company],
                    ids[book],
                    ids[document],
                    f"{key}-{suffix}",
                    "虚构票证.pdf",
                    "application/pdf",
                    "a" * 64,
                    128,
                    ids[creator],
                    STAMP,
                ),
            )
        for seq_id, firm, company, number in (
            ("seq_a1", "firm_a", "co_a1", 4),
            ("seq_b", "firm_b", "co_b", 1),
        ):
            conn.execute(
                "INSERT INTO accounting.document_number_sequences(firm_id,company_id,period,last_number) "
                "VALUES(%s,%s,'2026-10',%s)",
                (ids[firm], ids[company], number),
            )
        # Review/ledger fixtures only exist to satisfy P1 foreign keys; their own
        # workflow triggers require a full ledger/review setup, so seed them with
        # trigger enforcement paused and restore it before any P1 assertion.
        conn.execute("SELECT set_config('session_replication_role','replica',true)")
        for book_id, ledger_id, firm, company, owner in (
            ("book_a1", "ledger_a1", "firm_a", "co_a1", "owner_a"),
            ("book_a2", "ledger_a2", "firm_a", "co_a2", "owner_a"),
            ("book_b", "ledger_b", "firm_b", "co_b", "owner_b"),
        ):
            ledger = f"a1-{suffix}-{ledger_id.replace('_', '-')}"
            conn.execute(
                "INSERT INTO accounting.periods(book_id,period,status) VALUES(%s,'2026-10','open')",
                (ids[book_id],),
            )
            conn.execute(
                "INSERT INTO accounting.ledgers(id,firm_id,company_id,name,created_by,created_at) "
                "VALUES(%s,%s,%s,'A1 隔离测试账簿',%s,%s)",
                (ledger, ids[firm], ids[company], ids[owner], STAMP),
            )
            conn.execute(
                "INSERT INTO accounting.ledger_periods("
                "ledger_id,book_id,firm_id,company_id,period,linked_by,linked_at) "
                "VALUES(%s,%s,%s,%s,'2026-10',%s,%s)",
                (ledger, ids[book_id], ids[firm], ids[company], ids[owner], STAMP),
            )
        for req_id, book, preparer, key in (
            ("req_a1", "book_a1", "owner_a", "req-a1"),
            ("req_a2", "book_a2", "owner_a", "req-a2"),
            ("req_b", "book_b", "owner_b", "req-b"),
            ("req_b2", "book_b", "owner_b", "req-b2"),
        ):
            reason = "A1 隔离测试人工复核"
            command_key = f"a1-{suffix}-{key}"
            content = {
                "voucher_date": "2026-10-01",
                "voucher_type": "记",
                "description": reason,
                "reason": reason,
                "relation_kind": None,
                "original_voucher_id": None,
                "book_id": ids[book],
                "command_key": command_key,
                "lines": [
                    {
                        "account_id": "1001",
                        "account_version": 1,
                        "debit": "100.00",
                        "credit": "0",
                        "auxiliary_values": {},
                        "source_ref": "a1-1",
                    },
                    {
                        "account_id": "6001",
                        "account_version": 1,
                        "debit": "0",
                        "credit": "100.00",
                        "auxiliary_values": {},
                        "source_ref": "a1-2",
                    },
                ],
            }
            content_json = json.dumps(content, ensure_ascii=False, separators=(",", ":"))
            conn.execute(
                "SELECT set_config('app.user_id',%s,true),set_config('app.firm_id',%s,true)",
                (ids[preparer], ids["firm_a"] if key.startswith("req-a") else ids["firm_b"]),
            )
            conn.execute(
                "INSERT INTO accounting.manual_review_requests("
                "id,book_id,version,prepared_by,status,policy_version,content_json,"
                "content_fingerprint,command_key,reason,created_at) "
                "VALUES(%s,%s,1,%s,'pending',0,%s,%s,%s,%s,%s)",
                (
                    ids[req_id],
                    ids[book],
                    ids[preparer],
                    content_json,
                    hashlib.sha256(content_json.encode("utf-8")).hexdigest(),
                    command_key,
                    reason,
                    STAMP,
                ),
            )
        conn.execute("SELECT set_config('session_replication_role','origin',true)")
        for link_id, firm, company, book, document, req, creator in (
            ("link_a1", "firm_a", "co_a1", "book_a1", "doc_a1", "req_a1", "owner_a"),
            ("link_b", "firm_b", "co_b", "book_b", "doc_b", "req_b", "owner_b"),
        ):
            conn.execute(
                "INSERT INTO accounting.accounting_document_vouchers("
                "id,firm_id,company_id,book_id,document_id,kind,attempt,review_request_id,"
                "voucher_id,created_by,created_at) "
                "VALUES(%s,%s,%s,%s,%s,'generation',1,%s,NULL,%s,%s)",
                (
                    ids[link_id],
                    ids[firm],
                    ids[company],
                    ids[book],
                    ids[document],
                    ids[req],
                    ids[creator],
                    STAMP,
                ),
            )
        for role_id, firm, company, book, user, granter in (
            ("role_a1", "firm_a", "co_a1", "book_a1", "reviewer_a", "owner_a"),
            ("role_b", "firm_b", "co_b", "book_b", "owner_b", "owner_b"),
        ):
            conn.execute(
                "INSERT INTO accounting.book_document_voucher_roles("
                "id,firm_id,company_id,book_id,user_id,role,state,reason,granted_by,granted_at) "
                "VALUES(%s,%s,%s,%s,%s,'voucher_maker','active','A1 隔离测试授权',%s,%s)",
                (
                    ids[role_id],
                    ids[firm],
                    ids[company],
                    ids[book],
                    ids[user],
                    ids[granter],
                    STAMP,
                ),
            )
    return ids


def _as(psycopg, firm, user):
    conn = psycopg.connect(APP_URL)
    conn.execute("BEGIN")
    conn.execute("SET LOCAL ROLE accounting_app")
    conn.execute("SET LOCAL search_path TO accounting,pg_catalog")
    conn.execute(
        "SELECT set_config('app.user_id',%s,true),set_config('app.firm_id',%s,true)",
        (user, firm),
    )
    return conn


def _visible_ids(psycopg, firm, user, table, ids):
    conn = _as(psycopg, firm, user)
    try:
        rows = conn.execute(
            f"SELECT id FROM accounting.{table} WHERE id = ANY(%s)",
            (ids,),
        ).fetchall()
        return {row[0] for row in rows}
    finally:
        conn.close()


def _visible_sequence_firms(psycopg, firm, user, firms):
    conn = _as(psycopg, firm, user)
    try:
        rows = conn.execute(
            "SELECT firm_id FROM accounting.document_number_sequences WHERE firm_id = ANY(%s)",
            (firms,),
        ).fetchall()
        return {row[0] for row in rows}
    finally:
        conn.close()


def _app_rejected(psycopg, firm, user, sql, params, sqlstate="42501"):
    conn = _as(psycopg, firm, user)
    try:
        with pytest.raises(psycopg.Error) as caught:
            conn.execute(sql, params)
        assert caught.value.sqlstate == sqlstate, str(caught.value)
        return str(caught.value)
    finally:
        conn.close()


def _admin_rejected(psycopg, sql, params, message, sqlstate="55000"):
    with psycopg.connect(ADMIN_URL, autocommit=True) as conn:
        with pytest.raises(psycopg.Error) as caught:
            conn.execute(sql, params)
        assert caught.value.sqlstate == sqlstate, f"{caught.value.sqlstate}: {caught.value}"
        assert message in str(caught.value), str(caught.value)


def _role_read_rejected(psycopg, url, role):
    conn = psycopg.connect(url)
    try:
        conn.execute("BEGIN")
        conn.execute(f"SET LOCAL ROLE {role}")
        conn.execute("SET LOCAL search_path TO accounting,pg_catalog")
        with pytest.raises(psycopg.Error) as caught:
            conn.execute("SELECT count(*) FROM accounting.accounting_documents")
        assert caught.value.sqlstate == "42501", str(caught.value)
        assert "permission denied" in str(caught.value).lower()
    finally:
        conn.close()


def test_all_postgres_migrations_applied_with_checksums_and_p1_structure(pg):
    psycopg = pg
    from scripts.migrate_accounting import migrate, migration_digest, migration_files, status

    files = migration_files("postgres")
    expected = {int(path.name.split("_", 1)[0]): migration_digest(path) for path in files}

    assert migrate(ADMIN_URL) == []
    assert all(state == "已应用" for _, state in status(ADMIN_URL))

    with psycopg.connect(ADMIN_URL) as conn:
        major = int(conn.execute("SHOW server_version_num").fetchone()[0]) // 10000
        assert major in {16, 17}
        recorded = dict(
            conn.execute("SELECT version, checksum FROM accounting.schema_migrations").fetchall()
        )
        assert recorded == expected

        rls = dict(
            conn.execute(
                "SELECT c.relname, c.relrowsecurity AND c.relforcerowsecurity "
                "FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace "
                "WHERE n.nspname='accounting' AND c.relname = ANY(%s)",
                (list(P1_TABLES) + ["schema_migrations"],),
            ).fetchall()
        )
        assert rls == {name: True for name in (*P1_TABLES, "schema_migrations")}

        triggers = {}
        for table, trigger in conn.execute(
            "SELECT c.relname, t.tgname FROM pg_trigger t "
            "JOIN pg_class c ON c.oid=t.tgrelid JOIN pg_namespace n ON n.oid=c.relnamespace "
            "WHERE n.nspname='accounting' AND NOT t.tgisinternal AND c.relname = ANY(%s)",
            (list(P1_TABLES),),
        ).fetchall():
            triggers.setdefault(table, set()).add(trigger)
        for table, names in P1_TRIGGERS.items():
            assert names == triggers.get(table, set()), table

        policies = {}
        for table, policy in conn.execute(
            "SELECT tablename, policyname FROM pg_policies "
            "WHERE schemaname='accounting' AND tablename = ANY(%s)",
            (list(P1_TABLES),),
        ).fetchall():
            policies.setdefault(table, set()).add(policy)
        for table, names in P1_POLICIES.items():
            assert names == policies.get(table, set()), table

        for table in P1_TABLES:
            for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE"):
                table_name = f"accounting.{table}"
                actual = conn.execute(
                    "SELECT has_table_privilege('accounting_app',%s,%s)",
                    (table_name, privilege),
                ).fetchone()[0]
                assert actual == (privilege in APP_PRIVILEGES[table]), (table, privilege)
                for role in ("accounting_worker", "accounting_system", "accounting_projection"):
                    granted = conn.execute(
                        "SELECT has_table_privilege(%s,%s,%s)",
                        (role, table_name, privilege),
                    ).fetchone()[0]
                    assert granted is False, (role, table, privilege)

        public_grants = conn.execute(
            "SELECT count(*) FROM information_schema.table_privileges "
            "WHERE table_schema='accounting' AND table_name = ANY(%s) AND grantee='PUBLIC'",
            (list(P1_TABLES),),
        ).fetchone()[0]
        assert public_grants == 0


def test_forced_rls_isolates_firms_and_companies_for_reads_and_writes(pg, tenants):
    psycopg = pg
    ids = tenants
    suffix = ids["suffix"]
    owner_a, editor_a, owner_b = ids["owner_a"], ids["editor_a"], ids["owner_b"]
    firm_a, firm_b = ids["firm_a"], ids["firm_b"]
    document_ids = [ids["doc_a1"], ids["doc_a2"], ids["doc_approved"], ids["doc_b"]]
    line_ids = [ids["line_a1"], ids["line_a2"], ids["line_approved"], ids["line_b"]]
    event_ids = [ids["event_a1"], ids["event_a2"], ids["event_approved"], ids["event_b"]]

    assert _visible_ids(psycopg, firm_a, owner_a, "accounting_documents", document_ids) == {
        ids["doc_a1"],
        ids["doc_a2"],
        ids["doc_approved"],
    }
    assert _visible_ids(psycopg, firm_a, owner_a, "accounting_document_lines", line_ids) == {
        ids["line_a1"],
        ids["line_a2"],
        ids["line_approved"],
    }
    assert _visible_ids(psycopg, firm_a, owner_a, "accounting_document_events", event_ids) == {
        ids["event_a1"],
        ids["event_a2"],
        ids["event_approved"],
    }
    assert _visible_ids(
        psycopg, firm_a, owner_a, "accounting_document_attachments", [ids["att_a1"], ids["att_b"]]
    ) == {ids["att_a1"]}
    assert _visible_ids(
        psycopg, firm_a, owner_a, "accounting_document_vouchers", [ids["link_a1"], ids["link_b"]]
    ) == {ids["link_a1"]}
    assert _visible_ids(
        psycopg, firm_a, owner_a, "book_document_voucher_roles", [ids["role_a1"], ids["role_b"]]
    ) == {ids["role_a1"]}
    assert _visible_sequence_firms(psycopg, firm_a, owner_a, [firm_a, firm_b]) == {firm_a}

    assert _visible_ids(psycopg, firm_a, editor_a, "accounting_documents", document_ids) == {
        ids["doc_a1"],
        ids["doc_approved"],
    }
    assert _visible_ids(psycopg, firm_a, editor_a, "accounting_document_lines", line_ids) == {
        ids["line_a1"],
        ids["line_approved"],
    }
    assert _visible_ids(psycopg, firm_a, editor_a, "accounting_document_events", event_ids) == {
        ids["event_a1"],
        ids["event_approved"],
    }
    assert _visible_ids(
        psycopg, firm_a, editor_a, "accounting_document_attachments", [ids["att_a1"], ids["att_b"]]
    ) == {ids["att_a1"]}
    assert _visible_ids(
        psycopg, firm_a, editor_a, "accounting_document_vouchers", [ids["link_a1"], ids["link_b"]]
    ) == {ids["link_a1"]}
    assert _visible_ids(
        psycopg, firm_a, editor_a, "book_document_voucher_roles", [ids["role_a1"], ids["role_b"]]
    ) == {ids["role_a1"]}
    assert _visible_sequence_firms(psycopg, firm_a, editor_a, [firm_a, firm_b]) == {firm_a}

    assert _visible_ids(psycopg, firm_b, owner_b, "accounting_documents", document_ids) == {
        ids["doc_b"]
    }
    assert _visible_ids(psycopg, firm_b, owner_b, "accounting_document_lines", line_ids) == {
        ids["line_b"]
    }
    assert _visible_ids(
        psycopg, firm_b, owner_b, "accounting_document_attachments", [ids["att_a1"], ids["att_b"]]
    ) == {ids["att_b"]}
    assert _visible_ids(
        psycopg, firm_b, owner_b, "accounting_document_vouchers", [ids["link_a1"], ids["link_b"]]
    ) == {ids["link_b"]}
    assert _visible_ids(
        psycopg, firm_b, owner_b, "book_document_voucher_roles", [ids["role_a1"], ids["role_b"]]
    ) == {ids["role_b"]}
    assert _visible_sequence_firms(psycopg, firm_b, owner_b, [firm_a, firm_b]) == {firm_b}

    conn = _as(psycopg, firm_a, owner_a)
    try:
        assert (
            conn.execute(
                "SELECT count(*) FROM accounting.accounting_documents WHERE firm_id=%s", (firm_b,)
            ).fetchone()[0]
            == 0
        )
    finally:
        conn.close()
    conn = _as(psycopg, firm_b, owner_b)
    try:
        assert (
            conn.execute(
                "SELECT count(*) FROM accounting.accounting_documents WHERE firm_id=%s", (firm_a,)
            ).fetchone()[0]
            == 0
        )
    finally:
        conn.close()

    conn = _as(psycopg, firm_a, owner_a)
    try:
        cursor = conn.execute(
            "UPDATE accounting.accounting_documents SET summary='越权修改', version=version+1 "
            "WHERE id=%s",
            (ids["doc_b"],),
        )
        assert cursor.rowcount == 0
        conn.rollback()
    finally:
        conn.close()

    _app_rejected(
        psycopg,
        firm_a,
        owner_a,
        "INSERT INTO accounting.accounting_documents("
        "id,firm_id,company_id,book_id,document_type,document_no,period,document_date,summary,"
        "total_amount_cents,status,version,created_by,created_at,updated_at) "
        "VALUES(%s,%s,%s,%s,'income_confirmation',%s,%s,%s,'跨租户写入',100,'draft',1,%s,%s,%s)",
        (
            f"a1-{suffix}-bad-doc",
            firm_b,
            ids["co_b"],
            ids["book_b"],
            "记-202611-0001",
            "2026-11",
            "2026-11-01",
            owner_a,
            STAMP,
            STAMP,
        ),
    )
    _app_rejected(
        psycopg,
        firm_a,
        owner_a,
        "INSERT INTO accounting.accounting_document_lines("
        "id,firm_id,company_id,document_id,line_no,summary,amount_cents,direction) "
        "VALUES(%s,%s,%s,%s,2,'跨租户行',100,'debit')",
        (f"a1-{suffix}-bad-line", firm_b, ids["co_b"], ids["doc_b"]),
        sqlstate="55000",
    )
    _app_rejected(
        psycopg,
        firm_a,
        owner_a,
        "INSERT INTO accounting.accounting_document_events("
        "id,firm_id,company_id,document_id,sequence,action,from_status,to_status,"
        "actor_id,actor_firm_id,note,created_at) "
        "VALUES(%s,%s,%s,%s,9,'updated','draft','draft',%s,%s,'跨租户事件',%s)",
        (
            f"a1-{suffix}-bad-event",
            firm_b,
            ids["co_b"],
            ids["doc_b"],
            owner_a,
            firm_a,
            STAMP,
        ),
    )
    _app_rejected(
        psycopg,
        firm_a,
        owner_a,
        "INSERT INTO accounting.document_number_sequences(firm_id,company_id,period,last_number) "
        "VALUES(%s,%s,'2026-11',1)",
        (firm_b, ids["co_b"]),
    )
    _app_rejected(
        psycopg,
        firm_a,
        owner_a,
        "INSERT INTO accounting.accounting_document_vouchers("
        "id,firm_id,company_id,book_id,document_id,kind,attempt,review_request_id,voucher_id,"
        "created_by,created_at) "
        "VALUES(%s,%s,%s,%s,%s,'reversal',1,%s,NULL,%s,%s)",
        (
            f"a1-{suffix}-bad-link",
            firm_b,
            ids["co_b"],
            ids["book_b"],
            ids["doc_b"],
            ids["req_b2"],
            owner_a,
            STAMP,
        ),
        sqlstate="55000",
    )
    _app_rejected(
        psycopg,
        firm_a,
        owner_a,
        "INSERT INTO accounting.accounting_document_attachments("
        "id,firm_id,company_id,book_id,document_id,storage_key,filename,media_type,sha256,"
        "size_bytes,created_by,created_at) "
        "VALUES(%s,%s,%s,%s,%s,%s,'越权.pdf','application/pdf',%s,10,%s,%s)",
        (
            f"a1-{suffix}-bad-att",
            firm_b,
            ids["co_b"],
            ids["book_b"],
            ids["doc_b"],
            f"a1-{suffix}/bad-att",
            "c" * 64,
            owner_a,
            STAMP,
        ),
        sqlstate="P0001",
    )
    _app_rejected(
        psycopg,
        firm_a,
        owner_a,
        "INSERT INTO accounting.book_document_voucher_roles("
        "id,firm_id,company_id,book_id,user_id,role,state,reason,granted_by,granted_at) "
        "VALUES(%s,%s,%s,%s,%s,'voucher_reviewer','active','跨租户角色授权',%s,%s)",
        (
            f"a1-{suffix}-bad-role-b",
            firm_b,
            ids["co_b"],
            ids["book_b"],
            owner_a,
            owner_a,
            STAMP,
        ),
    )
    _app_rejected(
        psycopg,
        firm_a,
        editor_a,
        "INSERT INTO accounting.book_document_voucher_roles("
        "id,firm_id,company_id,book_id,user_id,role,state,reason,granted_by,granted_at) "
        "VALUES(%s,%s,%s,%s,%s,'voucher_maker','active','非管理员授权',%s,%s)",
        (
            f"a1-{suffix}-bad-role-editor",
            firm_a,
            ids["co_a1"],
            ids["book_a1"],
            editor_a,
            editor_a,
            STAMP,
        ),
    )
    _app_rejected(
        psycopg,
        firm_a,
        owner_a,
        "INSERT INTO accounting.book_document_voucher_roles("
        "id,firm_id,company_id,book_id,user_id,role,state,reason,granted_by,granted_at) "
        "VALUES(%s,%s,%s,%s,%s,'voucher_reviewer','active','代他人授权',%s,%s)",
        (
            f"a1-{suffix}-bad-role-granter",
            firm_a,
            ids["co_a1"],
            ids["book_a1"],
            editor_a,
            owner_b,
            STAMP,
        ),
    )
    _app_rejected(
        psycopg,
        firm_a,
        editor_a,
        "INSERT INTO accounting.accounting_document_attachments("
        "id,firm_id,company_id,book_id,document_id,storage_key,filename,media_type,sha256,"
        "size_bytes,created_by,created_at) "
        "VALUES(%s,%s,%s,%s,%s,%s,'代传.pdf','application/pdf',%s,10,%s,%s)",
        (
            f"a1-{suffix}-bad-att-creator",
            firm_a,
            ids["co_a1"],
            ids["book_a1"],
            ids["doc_a1"],
            f"a1-{suffix}/bad-att-creator",
            "c" * 64,
            owner_b,
            STAMP,
        ),
    )
    _app_rejected(
        psycopg,
        firm_a,
        editor_a,
        "INSERT INTO accounting.accounting_document_vouchers("
        "id,firm_id,company_id,book_id,document_id,kind,attempt,review_request_id,voucher_id,"
        "created_by,created_at) "
        "VALUES(%s,%s,%s,%s,%s,'generation',1,%s,NULL,%s,%s)",
        (
            f"a1-{suffix}-bad-link-editor",
            firm_a,
            ids["co_a2"],
            ids["book_a2"],
            ids["doc_a2"],
            ids["req_a2"],
            editor_a,
            STAMP,
        ),
        sqlstate="55000",
    )
    _app_rejected(
        psycopg,
        firm_a,
        editor_a,
        "INSERT INTO accounting.accounting_document_lines("
        "id,firm_id,company_id,document_id,line_no,summary,amount_cents,direction) "
        "VALUES(%s,%s,%s,%s,2,'越权企业行',100,'debit')",
        (f"a1-{suffix}-bad-line-editor", firm_a, ids["co_a2"], ids["doc_a2"]),
        sqlstate="55000",
    )

    _role_read_rejected(psycopg, APP_URL, "accounting_system")
    _role_read_rejected(psycopg, WORKER_URL, "accounting_worker")
    _role_read_rejected(psycopg, PROJECTION_URL, "accounting_projection")

    new_doc = f"a1-{suffix}-doc-positive"
    new_line = f"a1-{suffix}-line-positive"
    new_event = f"a1-{suffix}-event-positive"
    conn = _as(psycopg, firm_a, editor_a)
    try:
        conn.execute(
            "INSERT INTO accounting.accounting_documents("
            "id,firm_id,company_id,book_id,document_type,document_no,period,document_date,summary,"
            "total_amount_cents,status,version,created_by,created_at,updated_at) "
            "VALUES(%s,%s,%s,%s,'receipt_settlement',%s,%s,%s,'正例草稿',500,'draft',1,%s,%s,%s)",
            (
                new_doc,
                firm_a,
                ids["co_a1"],
                ids["book_a1"],
                "记-202610-0005",
                "2026-10",
                "2026-10-20",
                editor_a,
                STAMP,
                STAMP,
            ),
        )
        conn.execute(
            "INSERT INTO accounting.accounting_document_lines("
            "id,firm_id,company_id,document_id,line_no,summary,amount_cents,direction) "
            "VALUES(%s,%s,%s,%s,1,'正例行',500,'credit')",
            (new_line, firm_a, ids["co_a1"], new_doc),
        )
        conn.execute(
            "INSERT INTO accounting.accounting_document_events("
            "id,firm_id,company_id,document_id,sequence,action,from_status,to_status,"
            "actor_id,actor_firm_id,note,created_at) "
            "VALUES(%s,%s,%s,%s,1,'created',NULL,'draft',%s,%s,'',%s)",
            (new_event, firm_a, ids["co_a1"], new_doc, editor_a, firm_a, STAMP),
        )
        cursor = conn.execute(
            "UPDATE accounting.accounting_document_lines SET summary='正例行已更新' WHERE id=%s",
            (new_line,),
        )
        assert cursor.rowcount == 1
        conn.commit()
    finally:
        conn.close()

    conn = _as(psycopg, firm_a, editor_a)
    try:
        conn.execute(
            "INSERT INTO accounting.accounting_document_attachments("
            "id,firm_id,company_id,book_id,document_id,storage_key,filename,media_type,sha256,"
            "size_bytes,created_by,created_at) "
            "VALUES(%s,%s,%s,%s,%s,%s,'正例.pdf','application/pdf',%s,12,%s,%s)",
            (
                f"a1-{suffix}-att-positive",
                firm_a,
                ids["co_a1"],
                ids["book_a1"],
                ids["doc_a1"],
                f"a1-{suffix}/positive-att",
                "d" * 64,
                editor_a,
                STAMP,
            ),
        )
        conn.commit()
    finally:
        conn.close()

    conn = _as(psycopg, firm_a, owner_a)
    try:
        conn.execute(
            "INSERT INTO accounting.book_document_voucher_roles("
            "id,firm_id,company_id,book_id,user_id,role,state,reason,granted_by,granted_at) "
            "VALUES(%s,%s,%s,%s,%s,'voucher_reviewer','active','正例授权',%s,%s)",
            (
                f"a1-{suffix}-role-positive",
                firm_a,
                ids["co_a1"],
                ids["book_a1"],
                editor_a,
                owner_a,
                STAMP,
            ),
        )
        conn.commit()
    finally:
        conn.close()

    with psycopg.connect(ADMIN_URL) as conn:
        assert (
            conn.execute(
                "SELECT summary FROM accounting.accounting_document_lines WHERE id=%s", (new_line,)
            ).fetchone()[0]
            == "正例行已更新"
        )
        assert (
            conn.execute(
                "SELECT count(*) FROM accounting.accounting_document_attachments WHERE id=%s",
                (f"a1-{suffix}-att-positive",),
            ).fetchone()[0]
            == 1
        )
        assert (
            conn.execute(
                "SELECT count(*) FROM accounting.book_document_voucher_roles WHERE id=%s",
                (f"a1-{suffix}-role-positive",),
            ).fetchone()[0]
            == 1
        )


def test_direct_admin_writes_are_blocked_by_p1_triggers(pg, tenants):
    psycopg = pg
    ids = tenants
    suffix = ids["suffix"]

    _admin_rejected(
        psycopg,
        "DELETE FROM accounting.accounting_documents WHERE id=%s",
        (ids["doc_a1"],),
        "accounting document cannot be deleted",
    )
    _admin_rejected(
        psycopg,
        "UPDATE accounting.accounting_documents SET document_no=%s, version=version+1 WHERE id=%s",
        ("记-202610-0099", ids["doc_a1"]),
        "accounting document identity is frozen",
    )
    _admin_rejected(
        psycopg,
        "UPDATE accounting.accounting_documents SET book_id=%s, version=version+1 WHERE id=%s",
        (ids["book_a2"], ids["doc_a1"]),
        "accounting document identity is frozen",
    )
    _admin_rejected(
        psycopg,
        "UPDATE accounting.accounting_documents SET summary='无版本递增', updated_by=%s, updated_at=%s "
        "WHERE id=%s",
        (ids["owner_a"], STAMP, ids["doc_a1"]),
        "accounting document version must increase",
    )
    _admin_rejected(
        psycopg,
        "UPDATE accounting.accounting_documents SET status='approved', version=version+1 WHERE id=%s",
        (ids["doc_a1"],),
        "invalid accounting document status transition: draft -> approved",
    )
    _admin_rejected(
        psycopg,
        "UPDATE accounting.accounting_documents SET summary='非草稿编辑', version=version+1, "
        "updated_by=%s, updated_at=%s WHERE id=%s",
        (ids["owner_a"], STAMP, ids["doc_approved"]),
        "only draft accounting documents may be edited without a state change",
    )
    _admin_rejected(
        psycopg,
        "UPDATE accounting.accounting_documents SET status='draft', version=version+1 WHERE id=%s",
        (ids["doc_approved"],),
        "invalid accounting document status transition: approved -> draft",
    )

    with psycopg.connect(ADMIN_URL) as conn:
        cursor = conn.execute(
            "UPDATE accounting.accounting_documents SET status='cancelled', cancelled_by=%s, "
            "cancelled_at=%s, cancel_reason='A1 测试取消', version=version+1, updated_by=%s, "
            "updated_at=%s WHERE id=%s",
            (ids["owner_a"], STAMP, ids["owner_a"], STAMP, ids["doc_a2"]),
        )
        assert cursor.rowcount == 1
    _admin_rejected(
        psycopg,
        "UPDATE accounting.accounting_documents SET summary='取消后改写', version=version+1, "
        "updated_by=%s, updated_at=%s WHERE id=%s",
        (ids["owner_a"], STAMP, ids["doc_a2"]),
        "cancelled or reversed accounting document is immutable",
    )

    with psycopg.connect(ADMIN_URL) as conn:
        cursor = conn.execute(
            "UPDATE accounting.accounting_document_lines SET summary='A1 行摘要更新' WHERE id=%s",
            (ids["line_a1"],),
        )
        assert cursor.rowcount == 1
    _admin_rejected(
        psycopg,
        "UPDATE accounting.accounting_document_lines SET line_no=2 WHERE id=%s",
        (ids["line_a1"],),
        "accounting document line identity is frozen",
    )
    _admin_rejected(
        psycopg,
        "INSERT INTO accounting.accounting_document_lines("
        "id,firm_id,company_id,document_id,line_no,summary,amount_cents,direction) "
        "VALUES(%s,%s,%s,%s,2,'已批单据新增行',100,'debit')",
        (
            f"a1-{suffix}-trig-line-approved",
            ids["firm_a"],
            ids["co_a1"],
            ids["doc_approved"],
        ),
        "accounting document lines may only change while the document is draft",
    )
    _admin_rejected(
        psycopg,
        "DELETE FROM accounting.accounting_document_lines WHERE id=%s",
        (ids["line_approved"],),
        "accounting document lines may only change while the document is draft",
    )
    _admin_rejected(
        psycopg,
        "INSERT INTO accounting.accounting_document_lines("
        "id,firm_id,company_id,document_id,line_no,summary,amount_cents,direction) "
        "VALUES(%s,%s,%s,%s,2,'错配单据行',100,'debit')",
        (f"a1-{suffix}-trig-line-mismatch", ids["firm_a"], ids["co_a1"], ids["doc_b"]),
        "accounting document line must match its draft document",
    )

    _admin_rejected(
        psycopg,
        "UPDATE accounting.accounting_document_events SET note='篡改' WHERE id=%s",
        (ids["event_a1"],),
        "accounting document events are append-only",
    )
    _admin_rejected(
        psycopg,
        "DELETE FROM accounting.accounting_document_events WHERE id=%s",
        (ids["event_a1"],),
        "accounting document events are append-only",
    )

    _admin_rejected(
        psycopg,
        "DELETE FROM accounting.accounting_document_vouchers WHERE id=%s",
        (ids["link_a1"],),
        "document voucher link cannot be deleted",
    )
    _admin_rejected(
        psycopg,
        "UPDATE accounting.accounting_document_vouchers SET kind='reversal' WHERE id=%s",
        (ids["link_a1"],),
        "document voucher link identity is guarded",
    )
    _admin_rejected(
        psycopg,
        "UPDATE accounting.accounting_document_vouchers SET attempt=attempt-1 WHERE id=%s",
        (ids["link_a1"],),
        "document voucher link identity is guarded",
    )
    _admin_rejected(
        psycopg,
        "INSERT INTO accounting.accounting_document_vouchers("
        "id,firm_id,company_id,book_id,document_id,kind,attempt,review_request_id,voucher_id,"
        "created_by,created_at) "
        "VALUES(%s,%s,%s,%s,%s,'generation',1,%s,%s,%s,%s)",
        (
            f"a1-{suffix}-trig-link-voucher",
            ids["firm_a"],
            ids["co_a2"],
            ids["book_a2"],
            ids["doc_a2"],
            ids["req_a2"],
            f"a1-{suffix}-missing-voucher",
            ids["owner_a"],
            STAMP,
        ),
        "document voucher link starts before posting",
    )
    _admin_rejected(
        psycopg,
        "INSERT INTO accounting.accounting_document_vouchers("
        "id,firm_id,company_id,book_id,document_id,kind,attempt,review_request_id,voucher_id,"
        "created_by,created_at) "
        "VALUES(%s,%s,%s,%s,%s,'generation',1,%s,NULL,%s,%s)",
        (
            f"a1-{suffix}-trig-link-book",
            ids["firm_a"],
            ids["co_a2"],
            ids["book_a2"],
            ids["doc_a2"],
            ids["req_a1"],
            ids["owner_a"],
            STAMP,
        ),
        "document voucher link must stay within its book",
    )

    _admin_rejected(
        psycopg,
        "DELETE FROM accounting.book_document_voucher_roles WHERE id=%s",
        (ids["role_a1"],),
        "document voucher role grants are revoked, never deleted",
        sqlstate="P0001",
    )
    with psycopg.connect(ADMIN_URL) as conn:
        cursor = conn.execute(
            "UPDATE accounting.book_document_voucher_roles SET state='revoked', revoked_by=%s, "
            "revoked_at=%s WHERE id=%s",
            (ids["owner_a"], STAMP, ids["role_a1"]),
        )
        assert cursor.rowcount == 1

    _admin_rejected(
        psycopg,
        "UPDATE accounting.accounting_document_attachments SET filename='改写.pdf' WHERE id=%s",
        (ids["att_a1"],),
        "document evidence attachments are immutable",
        sqlstate="P0001",
    )
    _admin_rejected(
        psycopg,
        "DELETE FROM accounting.accounting_document_attachments WHERE id=%s",
        (ids["att_a1"],),
        "document evidence attachments cannot be deleted",
        sqlstate="P0001",
    )
    _admin_rejected(
        psycopg,
        "INSERT INTO accounting.accounting_document_attachments("
        "id,firm_id,company_id,book_id,document_id,storage_key,filename,media_type,sha256,"
        "size_bytes,created_by,created_at) "
        "VALUES(%s,%s,%s,%s,%s,%s,'已批.pdf','application/pdf',%s,10,%s,%s)",
        (
            f"a1-{suffix}-trig-att-approved",
            ids["firm_a"],
            ids["co_a1"],
            ids["book_a1"],
            ids["doc_approved"],
            f"a1-{suffix}/trig-att-approved",
            "e" * 64,
            ids["owner_a"],
            STAMP,
        ),
        "document evidence attachments may only be added to a draft document",
        sqlstate="P0001",
    )
    _admin_rejected(
        psycopg,
        "INSERT INTO accounting.accounting_document_attachments("
        "id,firm_id,company_id,book_id,document_id,storage_key,filename,media_type,sha256,"
        "size_bytes,created_by,created_at) "
        "VALUES(%s,%s,%s,%s,%s,%s,'错配.pdf','application/pdf',%s,10,%s,%s)",
        (
            f"a1-{suffix}-trig-att-book",
            ids["firm_a"],
            ids["co_a1"],
            ids["book_a2"],
            ids["doc_a1"],
            f"a1-{suffix}/trig-att-book",
            "e" * 64,
            ids["owner_a"],
            STAMP,
        ),
        "document evidence attachments may only be added to a draft document",
        sqlstate="P0001",
    )

    _app_rejected(
        psycopg,
        ids["firm_a"],
        ids["owner_a"],
        "UPDATE accounting.accounting_document_attachments SET filename='改写.pdf' WHERE id=%s",
        (ids["att_a1"],),
    )
    _app_rejected(
        psycopg,
        ids["firm_a"],
        ids["owner_a"],
        "DELETE FROM accounting.accounting_document_attachments WHERE id=%s",
        (ids["att_a1"],),
    )
    _app_rejected(
        psycopg,
        ids["firm_a"],
        ids["owner_a"],
        "DELETE FROM accounting.accounting_document_events WHERE id=%s",
        (ids["event_a1"],),
    )
    _app_rejected(
        psycopg,
        ids["firm_a"],
        ids["owner_a"],
        "DELETE FROM accounting.accounting_documents WHERE id=%s",
        (ids["doc_a1"],),
    )
