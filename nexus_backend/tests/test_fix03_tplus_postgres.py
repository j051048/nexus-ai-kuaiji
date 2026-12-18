"""FIX03 · PG16/17 定向：T+ 导出正文权限、撤权重查、演练阻断与权威切换串行化。

仅针对 V2 专用隔离 PostgreSQL 簇运行（ACCOUNTING_TEST_POSTGRES_URL 管理员 /
ACCOUNTING_TEST_DATABASE_URL 受限运行角色），不接真实 T+ 或任何外部服务。
"""

from __future__ import annotations

import csv
import io
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest

from app.accounting.database import Database
from app.accounting.directory import DirectoryService
from app.accounting.domain import AccountingError
from app.accounting.invariants import signed_cents_to_money
from app.accounting.models import BookMemberGrant
from app.opening.models import (
    AccountCreate,
    OpeningCommand,
    OpeningImport,
    OpeningLineInput,
    OpeningPackageCreate,
    PolicyCreate,
)
from app.opening.service import OpeningService
from app.posting.models import ManualLine, ManualVoucher, OpeningBind
from app.posting.service import PostingService
from app.tplus.models import AuthoritySwitchRequest, ExportBatchCreate, ExportBatchRebuild
from app.tplus.service import TplusService
from app.tplus_recon.models import ReconRunCreate, ReconSignoffRequest, ReconTaskCreate
from app.tplus_recon.service import TplusReconService
from policy_fixtures import approve_policy_independently
from review_policy_fixtures import post_reviewed_manual, reviewed_manual
from test_business_postgres import business_case, business_postgres  # noqa: F401

ADMIN_URL = os.getenv("ACCOUNTING_TEST_POSTGRES_URL")
APP_URL = os.getenv("ACCOUNTING_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not ADMIN_URL or not APP_URL,
    reason="需要专用 PostgreSQL 管理员及受限运行测试连接",
)


def _create_batch(service, case, actor, prefix):
    return service.create_batch(
        actor,
        ExportBatchCreate(
            book_id=case.book,
            dataset="vouchers",
            idempotency_key=f"{prefix}-{uuid4().hex[:10]}",
        ),
    )


def _posted(case):
    """真实服务路径建立零余额期初并过账一张经独立复核的手工凭证。"""
    opening = OpeningService(case.db)
    with case.db.transaction(actor=case.owner) as conn:
        ledger_id = conn.execute(
            "SELECT ledger_id FROM ledger_periods WHERE book_id=?", (case.book,)
        ).fetchone()[0]
    policy = opening.create_policy(
        case.owner,
        PolicyCreate(
            ledger_id=ledger_id,
            standard_kind="small_enterprise",
            taxpayer_kind="general",
            formal_book_system="local",
            effective_from="2026-01",
            effective_to="2026-12",
            reason="FIX03 PG 定向合成政策",
        ),
    )
    approve_policy_independently(opening, case.db, case.owner, policy["id"])
    accounts = [
        opening.create_account(
            case.owner,
            AccountCreate(
                ledger_id=ledger_id,
                code=code,
                name=name,
                category=category,
                normal_balance=normal,
                effective_from="2026-01",
                effective_to="2026-12",
                reason="FIX03 PG 定向合成科目",
            ),
        )
        for code, name, category, normal in (
            ("1002", "银行存款", "asset", "debit"),
            ("2202", "应付账款", "liability", "credit"),
            ("6001", "主营业务收入", "income", "credit"),
        )
    ]
    package = opening.create_package(
        case.owner,
        OpeningPackageCreate(ledger_id=ledger_id, target_period="2026-10", policy_id=policy["id"]),
    )
    version = opening.import_version(
        case.owner,
        package["package"]["id"],
        OpeningImport(
            idempotency_key="fix03-pg-opening-" + uuid4().hex,
            reason="FIX03 PG 零余额期初",
            lines=[
                OpeningLineInput(
                    account_id=account["id"],
                    account_version=1,
                    year_opening="0.00",
                    ytd_debit="0.00",
                    ytd_credit="0.00",
                    opening="0.00",
                )
                for account in accounts
            ],
        ),
    )["version"]["id"]
    approver = case.person(firm_role="admin")
    opening.validate_version(case.owner, version)
    command = OpeningCommand(expected_version=1, reason="FIX03 PG 期初验证")
    opening.submit_version(case.owner, version, command)
    opening.approve_version(approver, version, command)
    opening.freeze_version(approver, version, command)
    posting = PostingService(case.db)
    posting.bind_opening(
        case.owner, OpeningBind(book_id=case.book, package_version_id=version, reason="绑定期初")
    )
    with case.db.transaction(actor=case.owner) as conn:
        rows = conn.execute(
            "SELECT a.id, v.code FROM ledger_accounts a JOIN ledger_account_versions v "
            "ON v.account_id=a.id AND v.version=a.current_version WHERE a.ledger_id=?",
            (ledger_id,),
        ).fetchall()
    by_code = {row["code"]: {"id": row["id"]} for row in rows}
    post_reviewed_manual(
        posting,
        case.owner,
        ManualVoucher(
            command_key="fix03-pg-post-" + uuid4().hex,
            book_id=case.book,
            voucher_date="2026-10-16",
            description="FIX03 PG 合成已记账凭证",
            lines=[
                ManualLine(account_id=by_code["1002"]["id"], account_version=1, debit="1.00"),
                ManualLine(account_id=by_code["2202"]["id"], account_version=1, credit="1.00"),
            ],
        ),
    )
    return by_code


def _versions(case, batch_id):
    with case.db.transaction(actor=case.owner) as conn:
        rows = conn.execute(
            "SELECT version, content_text, content_sha256 FROM tplus_export_versions "
            "WHERE batch_id=? ORDER BY version",
            (batch_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def test_pg_tplus_export_content_requires_export_and_rechecks_revocation(business_case):
    case = business_case
    _posted(case)
    service = TplusService(case.db)
    directory = DirectoryService(case.db)
    created = _create_batch(service, case, case.owner, "pg-fix03-formal")
    batch_id = created["batch"]["id"]

    owner_view = service.get_batch(case.owner, batch_id)
    assert owner_view["content_available"] is True
    assert owner_view["content"]["content"]
    assert len(owner_view["items"]) == 1
    body = owner_view["content"]["content"]
    owner_download = service.get_batch_content(case.owner, batch_id)
    assert owner_download["content"] == body
    assert owner_download["batch_version"] == 1

    # 独立复核人同时具备账套复核与导出权限：可读元数据与正文；仅元数据口径不适用于有导出权者。
    reviewer_view = service.get_batch(case.reviewer, batch_id)
    assert reviewer_view["content_available"] is True
    assert reviewer_view["content"]["content"] == body
    assert len(reviewer_view["items"]) == 1
    assert service.get_batch_content(case.reviewer, batch_id)["content"] == body

    # 财务编辑人可读批次元数据，但无导出权：不得读取正文、items 或回执明细。
    finance_view = service.get_batch(case.finance, batch_id)
    assert finance_view["batch"]["id"] == batch_id
    assert finance_view["content_available"] is False
    assert finance_view["content"]["content"] is None
    assert finance_view["items"] == []
    assert "导出权限" in finance_view["content_restricted_reason"]
    assert body not in repr(finance_view)
    with pytest.raises(AccountingError) as denied:
        service.get_batch_content(case.finance, batch_id)
    assert denied.value.status == 403
    assert "导出权限" in denied.value.detail

    viewer_view = service.get_batch(case.viewer, batch_id)
    assert viewer_view["batch"]["id"] == batch_id
    assert viewer_view["content_available"] is False
    assert viewer_view["content"]["content"] is None
    assert viewer_view["items"] == []
    with pytest.raises(AccountingError) as denied:
        service.get_batch_content(case.viewer, batch_id)
    assert denied.value.status == 403

    # 生成后撤权：旧链接（同一内容端点）立即失效，元数据也不可再访问；历史版本不被改写。
    directory.revoke_book_member(case.owner, case.book, case.reviewer.user_id)
    for call in (
        lambda: service.get_batch(case.reviewer, batch_id),
        lambda: service.get_batch_content(case.reviewer, batch_id),
        lambda: service.get_batch_content(case.reviewer, batch_id, version=1),
    ):
        with pytest.raises(AccountingError) as denied:
            call()
        assert denied.value.status == 404
    assert _versions(case, batch_id) == [
        {"version": 1, "content_text": body, "content_sha256": created["batch"]["content_sha256"]}
    ]
    assert service.get_batch_content(case.owner, batch_id)["content"] == body

    # 重新授权后恢复读取；内容与指纹保持不变。
    directory.grant_book_member(
        case.owner, case.book, case.reviewer.user_id, BookMemberGrant(role="reviewer")
    )
    assert service.get_batch_content(case.reviewer, batch_id)["content"] == body
    assert _versions(case, batch_id) == [
        {"version": 1, "content_text": body, "content_sha256": created["batch"]["content_sha256"]}
    ]


def test_pg_tplus_rehearsal_blocks_outputs_until_formal_restored(business_case):
    case = business_case
    _posted(case)
    service = TplusService(case.db)
    created = _create_batch(service, case, case.owner, "pg-fix03-rehearsal")
    batch_id = created["batch"]["id"]
    body = service.get_batch_content(case.owner, batch_id)["content"]

    with case.psycopg.connect(ADMIN_URL) as conn:
        conn.execute("UPDATE accounting.books SET purpose='rehearsal' WHERE id=%s", (case.book,))

    detail = service.get_batch(case.owner, batch_id)
    assert detail["batch"]["id"] == batch_id
    assert detail["content_available"] is False
    assert detail["content"]["content"] is None
    assert detail["items"] == []
    assert "演练" in detail["content_restricted_reason"]
    with pytest.raises(AccountingError) as denied:
        service.get_batch_content(case.owner, batch_id)
    assert denied.value.status == 409
    assert "演练" in denied.value.detail
    with pytest.raises(AccountingError) as denied:
        service.get_batch_content(case.owner, batch_id, version=1)
    assert denied.value.status == 409
    with pytest.raises(AccountingError) as denied:
        _create_batch(service, case, case.owner, "pg-fix03-rehearsal-new")
    assert denied.value.status == 409
    assert "演练" in denied.value.detail
    with pytest.raises(AccountingError) as denied:
        service.rebuild_batch(
            case.owner,
            batch_id,
            ExportBatchRebuild(expected_version=1, reason="演练账套不应重建"),
        )
    assert denied.value.status == 409
    assert "演练" in denied.value.detail
    assert _versions(case, batch_id)[0]["content_text"] == body

    with case.psycopg.connect(ADMIN_URL) as conn:
        conn.execute("UPDATE accounting.books SET purpose='formal' WHERE id=%s", (case.book,))
    assert service.get_batch_content(case.owner, batch_id)["content"] == body
    assert service.get_batch(case.owner, batch_id)["items"]


def _switch_request(company_id, authority, expected_version, reason="PG 定向权威切换用例"):
    return AuthoritySwitchRequest(
        company_id=company_id,
        authority=authority,
        expected_version=expected_version,
        reason=reason,
        confirmed=True,
    )


def test_pg_authority_switch_rechecks_open_batches_and_serializes_concurrent_switches(
    business_case,
):
    case = business_case
    _posted(case)
    service = TplusService(case.db)
    created = _create_batch(service, case, case.owner, "pg-fix03-switch")
    assert created["batch"]["status"] == "exported"

    # 未回执匹配的导出批次阻断切换；拒绝前已确认对象存在，设置保持默认 ours。
    with pytest.raises(AccountingError) as denied:
        service.switch_authority(
            case.owner, _switch_request(case.company, "external", 0, "存在未匹配批次时切换")
        )
    assert denied.value.status == 409
    assert "尚未回执匹配的导出批次 1 项" in denied.value.detail
    before = service.get_authority(case.owner, case.company)
    assert before["authority"] == "ours"
    assert before["version"] == 0

    # 另一企业无未匹配批次：两连接同时以 expected_version=0 切换，仅一条成功，另一条 409。
    barrier = Barrier(2)

    def worker(_):
        db = Database(APP_URL)
        try:
            barrier.wait(timeout=20)
            return TplusService(db).switch_authority(
                case.owner,
                _switch_request(case.other_company, "external", 0, "并发切换仅一条生效"),
            )
        except AccountingError as exc:
            return exc
        finally:
            db.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(worker, range(2)))
    successes = [item for item in outcomes if isinstance(item, dict)]
    failures = [item for item in outcomes if isinstance(item, AccountingError)]
    assert len(successes) == 1
    assert successes[0]["switched"] is True
    assert successes[0]["authority"] == "external"
    assert successes[0]["version"] == 1
    assert len(failures) == 1
    assert failures[0].status == 409
    assert "账务权威设置已被更新，请刷新后重试" in failures[0].detail

    after = service.get_authority(case.owner, case.other_company)
    assert after["authority"] == "external"
    assert after["version"] == 1
    history = service.authority_history(case.owner, case.other_company)
    assert len(history["events"]) == 1
    assert history["events"][0]["action"] == "switch_to_external"
    assert history["events"][0]["from_authority"] == "ours"
    assert history["events"][0]["to_authority"] == "external"


REPORT_HEADERS = ["科目编码", "科目名称", "期初余额", "借方发生额", "贷方发生额", "期末余额"]


def _report_from_balance(case, as_of=None):
    posting = PostingService(case.db)
    with case.db.transaction(actor=case.owner) as conn:
        balance = posting.trial_balance_in_transaction(conn, case.owner, case.book, as_of=as_of)
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(REPORT_HEADERS)
    for row in balance["rows"]:
        writer.writerow(
            [
                row["code"],
                row["name"],
                signed_cents_to_money(int(row["opening_cents"])),
                signed_cents_to_money(int(row["debit_cents"])),
                signed_cents_to_money(int(row["credit_cents"])),
                signed_cents_to_money(int(row["closing_cents"])),
            ]
        )
    return buffer.getvalue()


def _task_version(case, task_id):
    with case.db.transaction(actor=case.owner) as conn:
        return int(
            conn.execute("SELECT version FROM tplus_recon_tasks WHERE id=?", (task_id,)).fetchone()[
                0
            ]
        )


def test_pg_tplus_recon_signoff_and_switch_reject_stale_after_concurrent_posting(business_case):
    case = business_case
    by_code = _posted(case)
    tplus = TplusService(case.db)
    recon = TplusReconService(case.db)
    company_id = case.company
    tplus.switch_authority(
        case.owner, _switch_request(company_id, "external", 0, "PG 并发切换基线")
    )
    task = recon.create_task(
        case.owner,
        ReconTaskCreate(
            book_id=case.book,
            frequency="monthly",
            source_type="tplus_report",
            note="PG 并发月度双轨对账",
        ),
    )
    run1 = recon.create_run(
        case.owner,
        task["id"],
        ReconRunCreate(
            idempotency_key="pg-fix03-recon-1-" + uuid4().hex,
            expected_version=task["version"],
            source_name="合成 T+ 余额表",
            source_content=_report_from_balance(case),
        ),
    )
    assert run1["status"] == "balanced"
    recon.signoff(
        case.reviewer,
        run1["id"],
        ReconSignoffRequest(
            expected_version=_task_version(case, task["id"]),
            note="独立复核逐分核对一致，签认对账结果",
            confirmed=True,
        ),
    )
    daily_task = recon.create_task(
        case.owner,
        ReconTaskCreate(
            book_id=case.book,
            frequency="daily",
            scope_date="2026-10-31",
            source_type="tplus_report",
            note="PG 并发期间日度对账",
        ),
    )
    daily_run = recon.create_run(
        case.owner,
        daily_task["id"],
        ReconRunCreate(
            idempotency_key="pg-fix03-recon-daily-" + uuid4().hex,
            expected_version=daily_task["version"],
            source_name="合成 T+ 余额表",
            source_content=_report_from_balance(case, as_of="2026-10-31"),
        ),
    )
    assert daily_run["status"] == "balanced"
    daily_version = _task_version(case, daily_task["id"])

    manual = ManualVoucher(
        command_key="pg-fix03-concurrent-manual-" + uuid4().hex,
        book_id=case.book,
        voucher_date="2026-10-20",
        description="PG 并发手工凭证",
        lines=[
            ManualLine(
                account_id=by_code["1002"]["id"],
                account_version=1,
                debit="88.00",
                credit="0.00",
            ),
            ManualLine(
                account_id=by_code["6001"]["id"],
                account_version=1,
                debit="0.00",
                credit="88.00",
            ),
        ],
    )
    prepared = reviewed_manual(PostingService(case.db), case.owner, manual)
    auth = tplus.get_authority(case.owner, company_id)
    outcomes = {}
    writer_ready = threading.Event()

    def writer():
        db = Database(APP_URL)
        try:
            with db.transaction(
                write=True, actor=case.owner, company_id=company_id, write_scope="company"
            ) as conn:
                PostingService(db).post_manual_in_transaction(conn, case.owner, prepared)
                writer_ready.set()
                time.sleep(0.6)
            outcomes["writer"] = "posted"
        except Exception as exc:  # pragma: no cover - diagnostic
            outcomes["writer"] = f"error:{exc}"
            writer_ready.set()
        finally:
            db.close()

    def switcher():
        writer_ready.wait(timeout=15)
        db = Database(APP_URL)
        try:
            outcomes["switch"] = TplusService(db).switch_authority(
                case.owner,
                _switch_request(company_id, "ours", auth["version"], "PG 并发期间切回"),
            )
        except AccountingError as exc:
            outcomes["switch"] = exc
        except Exception as exc:  # pragma: no cover - diagnostic
            outcomes["switch"] = exc
        finally:
            db.close()

    def signer():
        writer_ready.wait(timeout=15)
        db = Database(APP_URL)
        try:
            outcomes["sign"] = TplusReconService(db).signoff(
                case.reviewer,
                daily_run["id"],
                ReconSignoffRequest(
                    expected_version=daily_version,
                    note="PG 并发期间签认日度对账",
                    confirmed=True,
                ),
            )
        except AccountingError as exc:
            outcomes["sign"] = exc
        except Exception as exc:  # pragma: no cover - diagnostic
            outcomes["sign"] = exc
        finally:
            db.close()

    threads = [
        threading.Thread(target=writer, daemon=True),
        threading.Thread(target=switcher, daemon=True),
        threading.Thread(target=signer, daemon=True),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)
        assert not thread.is_alive()
    assert outcomes["writer"] == "posted"

    switch_outcome = outcomes["switch"]
    assert isinstance(switch_outcome, AccountingError)
    assert switch_outcome.status == 409 and switch_outcome.code == "RECON_STALE"
    assert switch_outcome.details["action"] == "rerun_recon"
    assert any(
        reason["code"] == "internal_ledger_changed"
        for entry in switch_outcome.details["stale_recon"]
        for reason in entry["reasons"]
    )
    sign_outcome = outcomes["sign"]
    assert isinstance(sign_outcome, AccountingError)
    assert sign_outcome.status == 409 and sign_outcome.code == "RECON_STALE"
    assert any(
        reason["code"] == "internal_ledger_changed" for reason in sign_outcome.details["reasons"]
    )

    current = tplus.get_authority(case.owner, company_id)
    assert current["authority"] == "external" and current["version"] == auth["version"]
    with case.db.transaction(actor=case.owner) as conn:
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM tplus_recon_signoffs WHERE run_id=?", (daily_run["id"],)
            ).fetchone()[0]
            == 0
        )
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM tplus_recon_signoffs WHERE run_id=?", (run1["id"],)
            ).fetchone()[0]
            == 1
        )
        assert conn.execute("SELECT COUNT(*) FROM vouchers").fetchone()[0] == 2

    run_final = recon.create_run(
        case.owner,
        task["id"],
        ReconRunCreate(
            idempotency_key="pg-fix03-recon-final-" + uuid4().hex,
            expected_version=_task_version(case, task["id"]),
            source_name="合成 T+ 余额表",
            source_content=_report_from_balance(case),
        ),
    )
    assert run_final["status"] == "balanced"
    recon.signoff(
        case.reviewer,
        run_final["id"],
        ReconSignoffRequest(
            expected_version=_task_version(case, task["id"]),
            note="重跑后独立复核签认",
            confirmed=True,
        ),
    )
    switched = tplus.switch_authority(
        case.owner, _switch_request(company_id, "ours", auth["version"], "重跑签认后切回")
    )
    assert switched["authority"] == "ours"
