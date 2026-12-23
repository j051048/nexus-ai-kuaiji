"""FIX07 & FIX01 PostgreSQL 16/17 隔离验证：13 个月正式账务闭环与银行掩码/跨月映射授权。"""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import pytest

from app.accounting.directory import DirectoryService
from app.accounting.domain import AccountingError, Actor
from app.accounting.models import BookCreate, BookMemberGrant, CompanyCreate
from app.accounting.service import AccountingService
from app.business.storage import AttachmentStore
from app.import_wizard.models import ConfirmRequest, MappingSettings, PreviewRequest
from app.import_wizard.service import ImportWizardService
import test_t123_year_end_cycle as _fix07_cycle
from test_business_postgres import ADMIN_URL, APP_URL, business_postgres  # noqa: F401

pytestmark = pytest.mark.skipif(
    not ADMIN_URL or not APP_URL, reason="需要专用PostgreSQL管理员及受限运行测试连接"
)


def _pg_service_with_local_actor(business_postgres):
    db, psycopg = business_postgres
    with psycopg.connect(ADMIN_URL) as conn:
        conn.execute(
            "INSERT INTO accounting.users(id,name) VALUES('local-accountant','本地主办') ON CONFLICT DO NOTHING"
        )
        conn.execute(
            "INSERT INTO accounting.firms(id,name,created_by) VALUES('local-firm','本地隔离事务所','local-accountant') ON CONFLICT DO NOTHING"
        )
        conn.execute(
            "INSERT INTO accounting.memberships(firm_id,user_id,role) VALUES('local-firm','local-accountant','owner') ON CONFLICT DO NOTHING"
        )
    return AccountingService(db), db, psycopg


def test_pg_fix07_thirteen_month_formal_cycle_and_fault(business_postgres, tmp_path: Path):
    """在真实 PostgreSQL 受限应用角色上完整验证 13 个月正式闭环与差一分拒绝。"""
    service, _, _ = _pg_service_with_local_actor(business_postgres)
    _fix07_cycle.test_t123_thirteen_month_continuous_rollforward_and_company_isolation(
        service, tmp_path / "main"
    )
    _fix07_cycle.test_fix07_fault_one_cent_opening_mismatch_rejected(service, tmp_path / "fault")


def test_pg_fix01_masked_account_ambiguity_and_cross_month_profile_isolation(
    business_postgres, tmp_path: Path
):
    """在真实 PostgreSQL RLS 下验证双 8888 尾号拒绝与单月账套权限不得见未授权月映射。"""
    service, db, psycopg = _pg_service_with_local_actor(business_postgres)
    suffix = uuid4().hex[:8]
    owner = Actor(f"fix01-pg-owner-{suffix}", f"fix01-pg-firm-{suffix}")
    staff = Actor(f"fix01-pg-staff-{suffix}", owner.firm_id)
    with psycopg.connect(ADMIN_URL) as conn:
        for uid, name in ((owner.user_id, "所长"), (staff.user_id, "十月以外会计")):
            conn.execute("INSERT INTO accounting.users(id,name) VALUES(%s,%s)", (uid, name))
        conn.execute(
            "INSERT INTO accounting.firms(id,name,created_by) VALUES(%s,'FIX01隔离所',%s)",
            (owner.firm_id, owner.user_id),
        )
        conn.execute(
            "INSERT INTO accounting.memberships(firm_id,user_id,role) VALUES(%s,%s,'owner')",
            (owner.firm_id, owner.user_id),
        )
        conn.execute(
            "INSERT INTO accounting.memberships(firm_id,user_id,role) VALUES(%s,%s,'operator')",
            (owner.firm_id, staff.user_id),
        )

    directory = DirectoryService(db)
    wizard = ImportWizardService(db, AttachmentStore(tmp_path), service)
    comp = directory.create_company(owner, CompanyCreate(name=f"PG银行隔离-{suffix}"))
    b10 = service.create_book(
        owner, BookCreate(company_id=comp["id"], name="10月正式账", period="2026-10")
    )
    b11 = service.create_book(
        owner, BookCreate(company_id=comp["id"], name="11月正式账", period="2026-11")
    )
    directory.grant_book_member(owner, b11["id"], staff.user_id, BookMemberGrant(role="editor"))

    csv10 = (
        "交易编号,交易日期,摘要,交易对方,金额,方向\nPG-10-1,2026-10-08,收款A,甲,100.00,收入\n"
    ).encode("utf-8")
    for acct in ("6222020000018888", "6222020000028888"):
        up = wizard.upload(owner, b10["id"], f"{acct}.csv", csv10)
        p = wizard.preview(
            owner,
            b10["id"],
            PreviewRequest(
                file_id=up["file_id"],
                namespace="bank_pg",
                bank_account=acct,
                mapping=MappingSettings(
                    columns={
                        "stable_transaction_id": 0,
                        "date": 1,
                        "description": 2,
                        "counterparty": 3,
                        "amount": 4,
                        "direction": 5,
                    },
                    date_format="ymd",
                    amount_mode="direction",
                ),
            ),
        )
        wizard.confirm(owner, b10["id"], p["id"], ConfirmRequest(remember_mapping=True))

    # 仅有 11 月权限的会计，不得在 11 月看到 10 月保存的 2 条银行映射
    assert wizard.profiles(staff, b11["id"])["profiles"] == []

    # 拥有 10 月权限的所长，传入歧义掩码 ****8888 必须被 409 明确拒绝
    up2 = wizard.upload(owner, b10["id"], "ambig.csv", csv10)
    with pytest.raises(AccountingError) as exc:
        wizard.preview(
            owner,
            b10["id"],
            PreviewRequest(
                file_id=up2["file_id"],
                namespace="bank_pg",
                bank_account="****8888",
                mapping=MappingSettings(
                    columns={
                        "stable_transaction_id": 0,
                        "date": 1,
                        "description": 2,
                        "counterparty": 3,
                        "amount": 4,
                        "direction": 5,
                    },
                    date_format="ymd",
                    amount_mode="direction",
                ),
            ),
        )
    assert exc.value.status == 409


def test_pg_fix10_cross_entry_dedup_and_masked_reauth(business_postgres, tmp_path: Path):
    """在真实 PostgreSQL RLS 下验证 FIX10：直接导入拒绝掩码、统一规范防重、隐式尾号确认重验。"""
    import test_fix10_bank_dedup_auth as _fix10

    service, db, _ = _pg_service_with_local_actor(business_postgres)
    wizard = ImportWizardService(db, AttachmentStore(tmp_path), service)
    _fix10.test_fix10_cross_entry_masked_rejected_and_spaced_account_deduplicated(
        service, wizard
    )
    _fix10.test_fix10_implicit_masked_preview_rechecks_revocation_and_new_ambiguity_on_confirm(
        service, wizard
    )
    _fix10.test_fix10_same_suffix_profiles_provide_distinguishable_masked_labels(
        service, wizard
    )


def test_pg_fix13_five_companies_six_columns(business_postgres, tmp_path: Path):
    """在真实 PostgreSQL RLS 下验证 FIX13：五企六列 O(1) 批量聚合、双银行覆盖缺口与权限隔离。"""
    import test_fix13_monthly_six_columns as _fix13

    service, _, _ = _pg_service_with_local_actor(business_postgres)
    _fix13.test_fix13_five_companies_six_columns_truthful_signals_and_dual_bank_gap(
        service, tmp_path / "fix13"
    )
