"""FIX13: 五企六列月结进度（资料收集/银行核销/凭证复核/税务核对/T+交接/归档）与服务端真实完成信号。"""

from __future__ import annotations

from uuid import uuid4

from app.accounting.directory import DirectoryService
from app.accounting.models import (
    BookCreate,
    BookMemberGrant,
    CompanyCreate,
    FirmMemberGrant,
    ImportRequest,
    SourceRow,
)
from app.accounting.seed import LOCAL_ACTOR
from app.cases.service import CaseService
from app.monthly.workbench import MonthlyWorkbenchService
from app.opening.models import AccountCreate, PolicyCreate
from app.opening.service import OpeningService
from app.subledger.models import BankAccountCreate
from app.subledger.service import SubledgerService
from app.business.service import BusinessService
from app.business.storage import AttachmentStore
from app.ledgers.service import LedgersService
from policy_fixtures import approve_policy_independently
from test_accounting import service  # noqa: F401
from test_opt07_writeoff import _user


def _workbench(service, tmp_path):
    biz = BusinessService(service.db)
    cases = CaseService(service.db, biz)
    return MonthlyWorkbenchService(service.db, service, biz, cases)


def test_fix13_five_companies_six_columns_truthful_signals_and_dual_bank_gap(service, tmp_path):
    """P0-04: 五家单位（含一企两账套、双银行缺一户覆盖、税务核对独立列、无权隐藏）须由服务端给出真实六列信号。"""
    directory = DirectoryService(service.db)
    ledgers = LedgersService(service.db)
    opening = OpeningService(service.db)
    sub = SubledgerService(service.db)
    wb = _workbench(service, tmp_path)

    # 创建五家合成单位
    companies = [
        directory.create_company(LOCAL_ACTOR, CompanyCreate(name=f"FIX13合成企业{i}"))
        for i in range(1, 6)
    ]
    books = []
    for idx, comp in enumerate(companies, 1):
        b = service.create_book(
            LOCAL_ACTOR, BookCreate(company_id=comp["id"], name=f"企业{idx}-10月主账", period="2026-10")
        )
        books.append(b)
    # 企业一额外建第二套账（验证一企多账套独立统计不混算）
    b1_extra = service.create_book(
        LOCAL_ACTOR, BookCreate(company_id=companies[0]["id"], name="企业1-10月专项账", period="2026-10")
    )

    # 企业一主账：导入1条合法流水（无缺失原件、无必交缺口），检查资料收集应为 done（不受 intake_pending=None 卡死）
    service.import_sources(
        LOCAL_ACTOR,
        books[0]["id"],
        ImportRequest(
            source_name="银行流水",
            rows=[
                SourceRow(
                    external_id="F13-1",
                    date="2026-10-08",
                    description="收入",
                    counterparty="客户甲",
                    amount="500.00",
                    direction="income",
                    evidence_ref="EV-1",
                )
            ],
        ),
    )

    # 企业二主账：配置双银行账户但 0 份已核验覆盖声明 -> 资料收集必须标 attention（双银行缺覆盖）
    with service.db.transaction(write=True, actor=LOCAL_ACTOR, company_id=companies[1]["id"], write_scope="company") as conn:
        ledger2_id = ledgers.ensure_book_in_transaction(conn, LOCAL_ACTOR, books[1])
    pol2 = opening.create_policy(
        LOCAL_ACTOR,
        PolicyCreate(
            ledger_id=ledger2_id,
            standard_kind="small_enterprise",
            taxpayer_kind="general",
            formal_book_system="local",
            effective_from="2026-01",
            effective_to="2026-12",
            reason="FIX13 企业二政策",
        ),
    )
    approve_policy_independently(opening, service.db, LOCAL_ACTOR, pol2["id"])
    for code, bname in (("100201", "基本户"), ("100202", "一般户")):
        acct = opening.create_account(
            LOCAL_ACTOR,
            AccountCreate(
                ledger_id=ledger2_id,
                code=code,
                name=f"银行存款-{bname}",
                category="asset",
                normal_balance="debit",
                effective_from="2026-01",
                effective_to="2026-12",
                reason=f"FIX13 {bname}科目",
            ),
        )
        sub.create_bank_account(
            LOCAL_ACTOR,
            BankAccountCreate(
                book_id=books[1]["id"],
                name=bname,
                ledger_account_id=acct["id"],
                ledger_account_version=1,
                reason="FIX13 双银行",
            ),
        )
    service.import_sources(
        LOCAL_ACTOR,
        books[1]["id"],
        ImportRequest(
            source_name="基本户流水",
            rows=[
                SourceRow(
                    external_id="F13-2",
                    date="2026-10-08",
                    description="单户收入",
                    counterparty="客户乙",
                    amount="300.00",
                    direction="income",
                    evidence_ref="EV-2",
                )
            ],
        ),
    )

    # 查询月结总表：全部五家单位共 6 本账套都返回 stage_summary 六列
    result = wb.list(LOCAL_ACTOR, "2026-10", limit=50)
    by_book = {r["book_id"]: r for r in result["rows"] if r["book_id"]}
    assert {b["id"] for b in books} | {b1_extra["id"]} <= set(by_book.keys())

    expected_cols = ("materials", "reconcile", "review", "tax", "delivery", "archive")
    for bid in (*[b["id"] for b in books], b1_extra["id"]):
        summary = by_book[bid].get("stage_summary")
        assert isinstance(summary, dict)
        assert tuple(summary.keys()) == expected_cols

    # 企业一主账：资料收集应真实完成（done），但企业一专项账无来源为 not_started（一企两账套不混算）
    assert by_book[books[0]["id"]]["stage_summary"]["materials"]["status"] == "done"
    assert by_book[b1_extra["id"]]["stage_summary"]["materials"]["status"] == "not_started"
    # 企业一主账：有来源但未制单 -> 凭证复核应为 attention，归档不得为 done
    assert by_book[books[0]["id"]]["stage_summary"]["review"]["status"] == "attention"
    assert by_book[books[0]["id"]]["stage_summary"]["archive"]["status"] != "done"

    # 企业二主账：双银行未覆盖 -> 资料收集必须为 attention，绝不误报 done
    assert by_book[books[1]["id"]]["stage_summary"]["materials"]["status"] == "attention"

    # 权限隔离：只授企业三查看权（非复核权）的用户，仅能看到企业三且敏感列返回 restricted
    viewer_id = f"fix13-viewer-{uuid4().hex[:8]}"
    _user(directory, viewer_id)
    directory.grant_firm_member(
        LOCAL_ACTOR, FirmMemberGrant(email=f"{viewer_id}@example.test", role="viewer")
    )
    directory.grant_book_member(LOCAL_ACTOR, books[2]["id"], viewer_id, BookMemberGrant(role="viewer"))
    from app.accounting.domain import Actor

    viewer = Actor(viewer_id, LOCAL_ACTOR.firm_id)
    v_res = wb.list(viewer, "2026-10", limit=50)
    v_books = [r["book_id"] for r in v_res["rows"] if r["book_id"]]
    assert v_books == [books[2]["id"]]
    v_sum = v_res["rows"][0]["stage_summary"]
    assert v_sum["tax"]["status"] == "restricted"
    assert v_sum["delivery"]["status"] == "restricted"
    assert v_sum["archive"]["status"] == "restricted"
