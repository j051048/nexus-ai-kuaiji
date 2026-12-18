"""V2-P0-01 PostgreSQL 口径表：强制 RLS、租户隔离与历史不可变。

仅在显式配置 `ACCOUNTING_TEST_POSTGRES_URL` / `ACCOUNTING_TEST_DATABASE_URL` 时运行；
使用随机测试事务所/公司，不清理共享测试库中的既有业务数据。
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from uuid import uuid4

import pytest

from app.accounting.database import Database
from app.accounting.domain import Actor
from app.accounting.models import BookCreate
from app.accounting.service import AccountingService

ADMIN_URL = os.getenv("ACCOUNTING_TEST_POSTGRES_URL")
APP_URL = os.getenv("ACCOUNTING_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not ADMIN_URL or not APP_URL,
    reason="需要独立测试 PostgreSQL 的管理员及受限运行 DSN",
)

TABLES = ("fsc_caliber_rules", "fsc_caliber_events", "fsc_document_caliber_bindings")


def _actor(psycopg, suffix: str) -> Actor:
    actor = Actor(user_id="p001-user-" + suffix, firm_id="p001-firm-" + suffix)
    with psycopg.connect(ADMIN_URL) as conn:
        conn.execute(
            "INSERT INTO accounting.users(id,name,email) VALUES(%s,%s,%s)",
            (actor.user_id, "P0-01隔离测试", suffix + "@example.test"),
        )
        conn.execute(
            "INSERT INTO accounting.firms(id,name,created_by) VALUES(%s,%s,%s)",
            (actor.firm_id, "P0-01隔离测试事务所", actor.user_id),
        )
        conn.execute(
            "INSERT INTO accounting.memberships(firm_id,user_id,role) VALUES(%s,%s,'owner')",
            (actor.firm_id, actor.user_id),
        )
    return actor


def _rule_row(rule_id: str, actor: Actor, company_id: str, *, status: str = "active") -> dict:
    now = datetime.now(timezone.utc)
    return {
        "id": rule_id,
        "firm_id": actor.firm_id,
        "company_id": company_id,
        "subject": "收入确认口径",
        "version": 1,
        "period_from": "2026-12",
        "period_to": "2027-01",
        "authority_source": "T+主账+独立复核",
        "authority_ref": "合成授权-001",
        "unique_business_key_json": json.dumps(["company_id", "document_id"]),
        "evidence_required_json": json.dumps(["T+回执", "复核记录"]),
        "preparer_role": "核算员",
        "reviewer_role": "独立复核员",
        "approval_boundary": "对外完成前须独立复核并取得T+回执",
        "pending_allowed_json": json.dumps(["暂估"]),
        "pending_forbidden_json": json.dumps(["对外已完成"]),
        "status": status,
        "fingerprint": "a" * 64,
        "created_by": actor.user_id,
        "created_at": now,
    }


def _firm_member(psycopg, owner: Actor, suffix: str) -> Actor:
    actor = Actor(user_id="p001-user-" + suffix, firm_id=owner.firm_id)
    with psycopg.connect(ADMIN_URL) as conn:
        conn.execute(
            "INSERT INTO accounting.users(id,name,email) VALUES(%s,%s,%s)",
            (actor.user_id, "P0-01第二授权人", suffix + "@example.test"),
        )
        conn.execute(
            "INSERT INTO accounting.memberships(firm_id,user_id,role) VALUES(%s,%s,'admin')",
            (owner.firm_id, actor.user_id),
        )
    return actor


def test_postgres_caliber_tables_force_rls_isolation_and_immutability():
    import psycopg
    from scripts.migrate_accounting import migrate

    migrate(ADMIN_URL)
    db = Database(APP_URL)
    psycopg = pytest.importorskip("psycopg")
    suffix = uuid4().hex
    actor_a = _actor(psycopg, "a-" + suffix)
    actor_b = _actor(psycopg, "b-" + suffix)
    service = AccountingService(db)
    book_a = service.create_book(actor_a, BookCreate(name="P0-01合成口径甲", period="2026-12"))
    service.create_book(actor_b, BookCreate(name="P0-01合成口径乙", period="2026-12"))
    company_a = book_a["company_id"]

    with db.transaction(actor=actor_a) as conn:
        rows = conn.execute(
            "SELECT relname, relrowsecurity, relforcerowsecurity "
            "FROM pg_class JOIN pg_namespace n ON n.oid = relnamespace "
            "WHERE n.nspname = 'accounting' AND relname = ANY(?)",
            (list(TABLES),),
        ).fetchall()
        assert {row["relname"] for row in rows} == set(TABLES)
        assert all(row["relrowsecurity"] and row["relforcerowsecurity"] for row in rows)
    with db.transaction(write=True, actor=actor_a) as conn:
        policies = conn.execute(
            "SELECT tablename, roles FROM pg_policies "
            "WHERE schemaname = 'accounting' AND tablename = ANY(?)",
            (list(TABLES),),
        ).fetchall()
        assert {row["tablename"] for row in policies} == set(TABLES)
        assert all("accounting_app" in row["roles"] for row in policies)

        rule_a = _rule_row("p001-rule-a-" + suffix, actor_a, company_a)
        columns = ",".join(rule_a)
        placeholders = ",".join("?" for _ in rule_a)
        conn.execute(
            f"INSERT INTO accounting.fsc_caliber_rules({columns}) VALUES({placeholders})",
            tuple(rule_a.values()),
        )
        event_a = {
            "id": "p001-event-a-" + suffix,
            "rule_id": rule_a["id"],
            "firm_id": actor_a.firm_id,
            "company_id": company_a,
            "event": "activated",
            "actor_id": actor_a.user_id,
            "at": datetime.now(timezone.utc),
            "detail_json": "{}",
        }
        conn.execute(
            "INSERT INTO accounting.fsc_caliber_events"
            "(id,rule_id,firm_id,company_id,event,actor_id,at,detail_json) VALUES(?,?,?,?,?,?,?,?)",
            tuple(event_a.values()),
        )
        binding_a = {
            "document_id": "p001-doc-a-" + suffix,
            "firm_id": actor_a.firm_id,
            "company_id": company_a,
            "subject": "收入确认口径",
            "period": "2026-12",
            "rule_id": rule_a["id"],
            "rule_version": 1,
            "rule_fingerprint": "a" * 64,
            "authority_source": "T+主账+独立复核",
            "bound_by": actor_a.user_id,
            "bound_at": datetime.now(timezone.utc),
        }
        conn.execute(
            "INSERT INTO accounting.fsc_document_caliber_bindings"
            "(document_id,firm_id,company_id,subject,period,rule_id,rule_version,"
            "rule_fingerprint,authority_source,bound_by,bound_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            tuple(binding_a.values()),
        )

    # 他企业/其他事务所既看不到规则、事件和绑定，也不能向可见公司之外写入。
    with db.transaction(actor=actor_a) as conn:
        assert (
            len(
                conn.execute(
                    "SELECT * FROM accounting.fsc_caliber_rules WHERE id = ?", (rule_a["id"],)
                ).fetchall()
            )
            == 1
        )
        assert (
            len(
                conn.execute(
                    "SELECT * FROM accounting.fsc_caliber_events WHERE rule_id = ?", (rule_a["id"],)
                ).fetchall()
            )
            == 1
        )
        assert (
            len(
                conn.execute(
                    "SELECT * FROM accounting.fsc_document_caliber_bindings WHERE rule_id = ?",
                    (rule_a["id"],),
                ).fetchall()
            )
            == 1
        )
    with db.transaction(actor=actor_b) as conn:
        assert conn.execute("SELECT * FROM accounting.fsc_caliber_rules").fetchall() == []
        assert conn.execute("SELECT * FROM accounting.fsc_caliber_events").fetchall() == []
        assert (
            conn.execute("SELECT * FROM accounting.fsc_document_caliber_bindings").fetchall() == []
        )
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with db.transaction(write=True, actor=actor_b) as conn:
            conn.execute(
                "INSERT INTO accounting.fsc_caliber_rules"
                "(id,firm_id,company_id,subject,version,period_from,period_to,authority_source,"
                "authority_ref,unique_business_key_json,evidence_required_json,preparer_role,"
                "reviewer_role,approval_boundary,pending_allowed_json,pending_forbidden_json,"
                "status,fingerprint,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    "p001-rule-cross-" + suffix,
                    actor_b.firm_id,
                    company_a,
                    "越权写入",
                    1,
                    "2026-12",
                    "2027-01",
                    "合成来源",
                    "",
                    "[]",
                    "[]",
                    "经办",
                    "复核",
                    "不得对外完成",
                    "[]",
                    "[]",
                    "draft",
                    "b" * 64,
                    actor_b.user_id,
                    datetime.now(timezone.utc),
                ),
            )
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with db.transaction(write=True, actor=actor_b) as conn:
            conn.execute(
                "INSERT INTO accounting.fsc_caliber_events"
                "(id,rule_id,firm_id,company_id,event,actor_id,at,detail_json) VALUES(?,?,?,?,?,?,?,?)",
                (
                    "p001-event-cross-" + suffix,
                    rule_a["id"],
                    actor_b.firm_id,
                    company_a,
                    "cross",
                    actor_b.user_id,
                    datetime.now(timezone.utc),
                    "{}",
                ),
            )
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with db.transaction(write=True, actor=actor_b) as conn:
            conn.execute(
                "INSERT INTO accounting.fsc_document_caliber_bindings"
                "(document_id,firm_id,company_id,subject,period,rule_id,rule_version,"
                "rule_fingerprint,authority_source,bound_by,bound_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (
                    "p001-doc-cross-" + suffix,
                    actor_b.firm_id,
                    company_a,
                    "越权绑定",
                    "2026-12",
                    rule_a["id"],
                    1,
                    "a" * 64,
                    "合成来源",
                    actor_b.user_id,
                    datetime.now(timezone.utc),
                ),
            )

    # 历史不可变：已生效规则内容不可覆盖/删除；事件只追加；绑定不可改删。
    with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState):
        with db.transaction(write=True, actor=actor_a) as conn:
            conn.execute(
                "UPDATE accounting.fsc_caliber_rules SET authority_source = '篡改来源' WHERE id = ?",
                (rule_a["id"],),
            )
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with db.transaction(write=True, actor=actor_a) as conn:
            conn.execute("DELETE FROM accounting.fsc_caliber_rules WHERE id = ?", (rule_a["id"],))
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with db.transaction(write=True, actor=actor_a) as conn:
            conn.execute(
                "UPDATE accounting.fsc_caliber_events SET event = 'tampered' WHERE rule_id = ?",
                (rule_a["id"],),
            )
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with db.transaction(write=True, actor=actor_a) as conn:
            conn.execute(
                "DELETE FROM accounting.fsc_document_caliber_bindings WHERE rule_id = ?",
                (rule_a["id"],),
            )
    db.close()


def test_postgres_caliber_service_company_scope_lifecycle():
    """口径规则五个服务写事务在 PG 真实写锁/RLS 下完成生命周期。"""

    import psycopg
    from scripts.migrate_accounting import migrate

    from app.fsc.caliber import (
        CaliberDecision,
        CaliberRuleWrite,
        CaliberTrialRequest,
        FscCaliberService,
    )

    migrate(ADMIN_URL)
    db = Database(APP_URL)
    suffix = uuid4().hex
    owner = _actor(psycopg, "svc-owner-" + suffix)
    second = _firm_member(psycopg, owner, "svc-second-" + suffix)
    book = AccountingService(db).create_book(
        owner, BookCreate(name="P0-01口径服务写锁", period="2026-12")
    )
    company_id = book["company_id"]
    service = FscCaliberService(db)
    payload = CaliberRuleWrite(
        subject="income_confirmation",
        period_from="2026-12",
        period_to="2026-12",
        authority_source="contract_and_receivable",
        authority_ref="出管合同/应收清单（PG 合成）",
        unique_business_key=["company_id", "document_no"],
        evidence_required=["signed_contract"],
        preparer_role="记账会计",
        reviewer_role="项目复核人",
        approval_boundary="单笔超过 5000 元须第二授权人审批",
        pending_allowed=["review", "export"],
        pending_forbidden=["payment", "writeoff"],
    )
    draft = service.create_draft(owner, company_id, payload)
    assert draft["status"] == "draft" and draft["version"] == 1
    trialed = service.trial(
        owner,
        draft["id"],
        CaliberTrialRequest(
            samples=[
                {
                    "business_key": {
                        "company_id": company_id,
                        "document_no": "DOC-PG-SVC-001",
                    },
                    "authority_source": "contract_and_receivable",
                    "evidence": ["signed_contract"],
                    "preparer": "maker",
                    "reviewer": "reviewer",
                    "pending_action": "review",
                    "amount_cents": 120000,
                }
            ],
            note="PG 合成试算",
        ),
    )
    assert trialed["rule"]["status"] == "trialed"
    confirmed = service.confirm(second, draft["id"], CaliberDecision(note="另一授权人确认"))
    assert confirmed["status"] == "confirmed"
    activated = service.activate(second, draft["id"], CaliberDecision(note="启用"))
    assert activated["rule"]["status"] == "active"
    deactivated = service.deactivate(second, draft["id"], CaliberDecision(note="停用"))
    assert deactivated["status"] == "inactive"
    with db.transaction(actor=owner) as conn:
        events = [
            row["event"]
            for row in conn.execute(
                "SELECT event FROM accounting.fsc_caliber_events WHERE rule_id = ? ORDER BY at, id",
                (draft["id"],),
            ).fetchall()
        ]
    assert {"created", "trialed", "confirmed", "activated", "deactivated"} <= set(events)
    db.close()
