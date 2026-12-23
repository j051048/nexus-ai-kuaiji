"""FIX10: 跨入口银行账户规范化与防重、隐式尾号预览二次鉴权/歧义重验与同尾号可辨识标签。"""

from __future__ import annotations

from uuid import uuid4

import pytest

from app.accounting.directory import DirectoryService
from app.accounting.domain import AccountingError, Actor
from app.accounting.models import (
    BookCreate,
    BookMemberGrant,
    CompanyCreate,
    FirmMemberGrant,
    ImportRequest,
    SourceRow,
    money_to_cents,
)
from app.accounting.seed import LOCAL_ACTOR
from app.import_wizard.models import MappingSettings, PreviewRequest
from app.import_wizard.service import ImportWizardService
from test_accounting import service  # noqa: F401
from test_opt07_writeoff import _user
from test_stage12_import_wizard import wizard  # noqa: F401

MAPPING = MappingSettings(
    columns={
        "stable_transaction_id": 0,
        "date": 1,
        "description": 2,
        "counterparty": 3,
        "income": 4,
        "expense": 5,
    },
    date_format="ymd",
    amount_mode="split",
)


def _csv_line(tx: str, dt: str, amount: str) -> bytes:
    return (
        "交易编号,交易日期,摘要,交易对方,收入金额,支出金额\n"
        f"{tx},{dt},合成收款,甲客户,{amount},0.00\n"
    ).encode("utf-8")


def test_fix10_cross_entry_masked_rejected_and_spaced_account_deduplicated(
    service, wizard: ImportWizardService
):
    """P0-01: 通用导入入口须拒收掩码账号，且含空格账号与向导完整账号必须归一为同一防重键。"""
    directory = DirectoryService(service.db)
    comp = directory.create_company(LOCAL_ACTOR, CompanyCreate(name="FIX10跨入口企业"))
    b10 = service.create_book(
        LOCAL_ACTOR, BookCreate(company_id=comp["id"], name="10月账", period="2026-10")
    )
    b11 = service.create_book(
        LOCAL_ACTOR, BookCreate(company_id=comp["id"], name="11月账", period="2026-11")
    )

    # 10 月在向导保存两个尾号 8888 账号
    for idx, acct in enumerate(("6222020000018888", "6222020000028888"), 1):
        up = wizard.upload(LOCAL_ACTOR, b10["id"], f"oct-{idx}.csv", _csv_line(f"OCT-{idx}", "2026-10-08", "10.00"))
        p = wizard.preview(
            LOCAL_ACTOR,
            b10["id"],
            PreviewRequest(file_id=up["file_id"], namespace="statement", bank_account=acct, mapping=MAPPING),
        )
        wizard.confirm(LOCAL_ACTOR, b10["id"], p["id"], remember=True)

    # 11 月通过原有通用导入入口传入脱敏掩码 ****8888，必须拒绝，绝不入库
    with pytest.raises(AccountingError) as masked_err:
        service.import_sources(
            LOCAL_ACTOR,
            b11["id"],
            ImportRequest(
                source_name="旧入口掩码",
                namespace="statement",
                bank_account="****8888",
                rows=[
                    SourceRow(
                        external_id="S2",
                        stable_transaction_id="S2",
                        date="2026-11-05",
                        description="合成收款",
                        counterparty="甲客户",
                        amount="12.00",
                        direction="income",
                    )
                ],
            ),
        )
    assert masked_err.value.status in (409, 422)

    # 通过通用导入入口用含空格的完整账号导入 12 元流水 S2
    first = service.import_sources(
        LOCAL_ACTOR,
        b11["id"],
        ImportRequest(
            source_name="旧入口带空格",
            namespace="statement",
            bank_account="6222 0200 0001 8888",
            rows=[
                SourceRow(
                    external_id="S2",
                    stable_transaction_id="S2",
                    date="2026-11-05",
                    description="合成收款",
                    counterparty="甲客户",
                    amount="12.00",
                    direction="income",
                )
            ],
        ),
    )
    assert first["imported"] == 1 and first["duplicates"] == 0

    # 再通过新向导用无空格完整账号导入同一笔 S2（12 元）-> 必须判重，不可生成第 2 条来源
    up11 = wizard.upload(LOCAL_ACTOR, b11["id"], "nov.csv", _csv_line("S2", "2026-11-05", "12.00"))
    prev11 = wizard.preview(
        LOCAL_ACTOR,
        b11["id"],
        PreviewRequest(
            file_id=up11["file_id"],
            namespace="statement",
            bank_account="6222020000018888",
            mapping=MAPPING,
        ),
    )
    assert prev11["new_count"] == 0 and prev11["duplicate_count"] == 1
    conf11 = wizard.confirm(LOCAL_ACTOR, b11["id"], prev11["id"], remember=False)
    assert conf11["imported"] == 0 and conf11["duplicates"] == 1

    # 数据库最终只有 1 条来源、合计 1200 分
    sources = service.get_book(LOCAL_ACTOR, b11["id"])["sources"]
    assert len(sources) == 1
    assert sum(money_to_cents(s["amount"]) for s in sources) == 1200

    # 反向：同号 S2 若金额改为 15.00，无论经通用入口还是向导均须 409 拒绝
    with pytest.raises(AccountingError) as diff_err:
        service.import_sources(
            LOCAL_ACTOR,
            b11["id"],
            ImportRequest(
                source_name="同号异额",
                namespace="statement",
                bank_account="6222-0200-0001-8888",
                rows=[
                    SourceRow(
                        external_id="S2",
                        stable_transaction_id="S2",
                        date="2026-11-05",
                        description="合成收款",
                        counterparty="甲客户",
                        amount="15.00",
                        direction="income",
                    )
                ],
            ),
        )
    assert diff_err.value.status == 409


def test_fix10_implicit_masked_preview_rechecks_revocation_and_new_ambiguity_on_confirm(
    service, wizard: ImportWizardService
):
    """P0-01: 不传 profile_id 仅凭唯一尾号预览后，若撤权或新增同尾号账户，confirm 必须拒绝。"""
    directory = DirectoryService(service.db)
    comp = directory.create_company(LOCAL_ACTOR, CompanyCreate(name="FIX10隐式授权企业"))
    b10 = service.create_book(
        LOCAL_ACTOR, BookCreate(company_id=comp["id"], name="10月账", period="2026-10")
    )
    b11 = service.create_book(
        LOCAL_ACTOR, BookCreate(company_id=comp["id"], name="11月账", period="2026-11")
    )
    staff_id = f"fix10-staff-{uuid4().hex[:8]}"
    _user(directory, staff_id)
    directory.grant_firm_member(
        LOCAL_ACTOR, FirmMemberGrant(email=f"{staff_id}@example.test", role="operator")
    )
    directory.grant_book_member(LOCAL_ACTOR, b10["id"], staff_id, BookMemberGrant(role="editor"))
    directory.grant_book_member(LOCAL_ACTOR, b11["id"], staff_id, BookMemberGrant(role="editor"))
    staff = Actor(staff_id, LOCAL_ACTOR.firm_id)

    # 10 月仅存 1 个 8888 账号映射
    up10 = wizard.upload(LOCAL_ACTOR, b10["id"], "oct1.csv", _csv_line("O1", "2026-10-08", "10.00"))
    p10 = wizard.preview(
        LOCAL_ACTOR,
        b10["id"],
        PreviewRequest(file_id=up10["file_id"], namespace="statement", bank_account="6222020000018888", mapping=MAPPING),
    )
    wizard.confirm(LOCAL_ACTOR, b10["id"], p10["id"], remember=True)

    # 场景 A：staff 在 11 月不传 profile_id 仅用 ****8888 预览 -> 成功；随后撤销 staff 对 10 月账套权限 -> confirm 必须 403 拒绝
    up_a = wizard.upload(staff, b11["id"], "nov-a.csv", _csv_line("N-A", "2026-11-08", "20.00"))
    prev_a = wizard.preview(
        staff,
        b11["id"],
        PreviewRequest(file_id=up_a["file_id"], namespace="statement", bank_account="****8888", mapping=MAPPING),
    )
    directory.revoke_book_member(LOCAL_ACTOR, b10["id"], staff_id)
    with pytest.raises(AccountingError) as revoke_err:
        wizard.confirm(staff, b11["id"], prev_a["id"], remember=False)
    assert revoke_err.value.status in (403, 409)

    # 场景 B：owner 在 11 月不传 profile_id 仅用 ****8888 预览 -> 成功；随后 10 月新增第二个尾号 8888 账号 -> confirm 必须 409 拒绝
    up_b = wizard.upload(LOCAL_ACTOR, b11["id"], "nov-b.csv", _csv_line("N-B", "2026-11-09", "30.00"))
    prev_b = wizard.preview(
        LOCAL_ACTOR,
        b11["id"],
        PreviewRequest(file_id=up_b["file_id"], namespace="statement", bank_account="****8888", mapping=MAPPING),
    )
    up10_2 = wizard.upload(LOCAL_ACTOR, b10["id"], "oct2.csv", _csv_line("O2", "2026-10-09", "10.00"))
    p10_2 = wizard.preview(
        LOCAL_ACTOR,
        b10["id"],
        PreviewRequest(file_id=up10_2["file_id"], namespace="statement", bank_account="6222020000028888", mapping=MAPPING),
    )
    wizard.confirm(LOCAL_ACTOR, b10["id"], p10_2["id"], remember=True)
    with pytest.raises(AccountingError) as ambig_err:
        wizard.confirm(LOCAL_ACTOR, b11["id"], prev_b["id"], remember=False)
    assert ambig_err.value.status == 409


def test_fix10_same_suffix_profiles_provide_distinguishable_masked_labels(
    service, wizard: ImportWizardService
):
    """P1-2: 同尾号 8888 的两个银行账户映射须提供可区分的脱敏展示标签，且不泄露完整账号。"""
    directory = DirectoryService(service.db)
    comp = directory.create_company(LOCAL_ACTOR, CompanyCreate(name="FIX10同尾号区分企业"))
    b10 = service.create_book(
        LOCAL_ACTOR, BookCreate(company_id=comp["id"], name="10月账", period="2026-10")
    )
    accts = ("6214830000018888", "6222020000028888")
    for idx, acct in enumerate(accts, 1):
        up = wizard.upload(LOCAL_ACTOR, b10["id"], f"a{idx}.csv", _csv_line(f"A-{idx}", "2026-10-05", "50.00"))
        p = wizard.preview(
            LOCAL_ACTOR,
            b10["id"],
            PreviewRequest(file_id=up["file_id"], namespace="statement", bank_account=acct, mapping=MAPPING),
        )
        wizard.confirm(LOCAL_ACTOR, b10["id"], p["id"], remember=True)

    profiles = wizard.profiles(LOCAL_ACTOR, b10["id"])["profiles"]
    assert len(profiles) == 2
    labels = [p.get("account_label") for p in profiles]
    assert all(labels)
    assert len(set(labels)) == 2
    for acct in accts:
        for p in profiles:
            assert acct not in str(p)
