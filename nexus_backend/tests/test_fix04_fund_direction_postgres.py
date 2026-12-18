"""FIX04 · PG16/17 定向：缴款资金方向口径、双会话同一流水单一有效占用与 DB 约束。

仅针对本轮独占隔离 PostgreSQL 簇运行（ACCOUNTING_TEST_POSTGRES_URL 管理员 /
ACCOUNTING_TEST_DATABASE_URL 非 superuser/BYPASSRLS 运行角色），不接真实税局或银行。
"""

from __future__ import annotations

import json
import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest

from app.accounting.domain import AccountingError
from app.subledger.models import BankLineCreate
from app.subledger.service import SubledgerService
from app.tax.workpaper import TaxWorkpaperService
from app.tax_workbench.service import TaxWorkbenchService
from test_business_postgres import business_case, business_postgres  # noqa: F401

ADMIN_URL = os.getenv("ACCOUNTING_TEST_POSTGRES_URL")
APP_URL = os.getenv("ACCOUNTING_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not ADMIN_URL or not APP_URL,
    reason="需要专用 PostgreSQL 管理员及受限运行测试连接",
)

VAT_TEMPLATE = {
    "template_key": "vat-fix04",
    "tax_kind": "vat",
    "name": "增值税申报表（FIX04 合成模板）",
    "effective_from": "2026-01",
    "total_line_code": "VAT-TOTAL",
    "lines": [
        {
            "code": "OUTPUT-NET",
            "label": "应征增值税不含税销售额（销项）",
            "source": "output_net",
            "sign": 1,
        },
        {"code": "VAT-TOTAL", "label": "本期应纳税额合计", "source": "tax", "sign": 1},
    ],
    "citation": "FIX04 合成测试模板，依据内部申报口径文档",
    "reason": "建立 FIX04 合成增值税申报模板",
}


def _admin_insert(case, sql, params):
    with case.psycopg.connect(ADMIN_URL) as conn:
        conn.execute(sql, params)


def _prepare_tax_state(case):
    """真实服务建立已复核底稿、已确认申报表与两张已核验缴款回执。"""
    workpaper = TaxWorkpaperService(case.db)
    workpaper.set_profile(
        case.owner,
        case.book,
        {
            "effective_from": "2026-01",
            "taxpayer_type": "small_scale",
            "vat_rate_bp": 300,
            "surtax_rate_bp": 1200,
            "filing_cycle": "monthly",
            "reason": "FIX04 PG 合成纳税人档案",
        },
    )
    _admin_insert(
        case,
        "INSERT INTO accounting.invoice_import_batches(id,book_id,firm_id,company_id,filename,"
        "storage_key,sha256,size_bytes,row_count,direction,rows_json,notes_json,"
        "created_by,created_at) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
        (
            "fix04-pg-batch-" + uuid4().hex,
            case.book,
            case.owner.firm_id,
            case.company,
            "fix04-invoice.xlsx",
            "invoice/fix04-" + uuid4().hex + ".xlsx",
            "a" * 64,
            1024,
            1,
            "output",
            json.dumps(
                [
                    {
                        "date": "2026-10-05",
                        "direction": "output",
                        "amount_cents": 100_000,
                        "tax_cents": 3_000,
                        "total_cents": 103_000,
                        "counterparty": "合成客户",
                    }
                ],
                ensure_ascii=False,
            ),
            "[]",
            case.reviewer.user_id,
            "2026-10-05T00:00:00+00:00",
        ),
    )
    paper = workpaper.generate(case.reviewer, case.book, "2026-10", "FIX04 PG 合成增值税底稿")
    reviewed = workpaper.review(case.owner, case.book, paper["id"], "FIX04 已核对底稿", 1)
    assert reviewed["status"] == "reviewed" and reviewed["tax"] == "30.00"

    wb = TaxWorkbenchService(case.db)
    template = wb.create_template(case.owner, {"book_id": case.book, **VAT_TEMPLATE})["template"]
    wb.create_basis(
        case.owner,
        {
            "book_id": case.book,
            "tax_kind": "vat",
            "name": "FIX04 增值税月报口径",
            "filing_cycle": "monthly",
            "template_id": template["id"],
            "applicable_from": "2026-01",
            "reason": "FIX04 PG 合成申报口径",
            "policy_entry_ids": [],
        },
    )
    draft = wb.generate_return(
        case.reviewer,
        {"book_id": case.book, "tax_kind": "vat", "reason": "FIX04 PG 生成申报表草稿"},
    )["return"]
    assert draft["status"] == "draft" and draft["total_cents"] == 3_000
    confirmed = wb.confirm_return(
        case.owner,
        draft["id"],
        {
            "book_id": case.book,
            "expected_version": draft["version_no"],
            "confirmed": True,
            "note": "FIX04 PG 独立确认申报表",
        },
    )["return"]
    assert confirmed["status"] == "confirmed"
    confirmed_on = confirmed["confirmed_at"][:10]
    payments = []
    for tag in ("1", "2"):
        payment = wb.register_receipt(
            case.reviewer,
            {
                "book_id": case.book,
                "return_id": confirmed["id"],
                "receipt_type": "payment",
                "external_ref": f"FIX04-PG-PAY-{tag}-{uuid4().hex[:8]}",
                "occurred_at": confirmed_on,
                "amount": "15.00",
                "note": "FIX04 PG 合成缴款回执",
                "confirmed": True,
            },
        )["receipt"]
        wb.verify_receipt(
            case.owner,
            {
                "book_id": case.book,
                "receipt_id": payment["id"],
                "decision": "verified",
                "confirmed": True,
                "note": "FIX04 PG 独立核验缴款回执",
            },
        )
        payments.append(payment)
    return wb, confirmed, payments


def _insert_bank_line(case, amount_cents):
    """通过真实服务写入银行原流水（C01 触发器要求当前复核权限与作者上下文）。"""
    sign = "-" if amount_cents < 0 else ""
    amount = f"{sign}{abs(amount_cents) // 100}.{abs(amount_cents) % 100:02d}"
    line = SubledgerService(case.db).add_bank_line(
        case.reviewer,
        BankLineCreate(
            book_id=case.book,
            line_date="2026-10-20",
            description="FIX04 PG 合成缴款流水",
            amount=amount,
        ),
    )
    return line["id"]


def test_pg_payment_uses_only_real_outflow_and_dual_sessions_occupy_once(business_case):
    case = business_case
    wb, ret, payments = _prepare_tax_state(case)
    positive_line = _insert_bank_line(case, 1_500)
    with pytest.raises(AccountingError) as error:
        wb.verify_fund(
            case.owner,
            {
                "book_id": case.book,
                "receipt_id": payments[0]["id"],
                "bank_line_id": positive_line,
                "decision": "verified",
                "confirmed": True,
                "note": "FIX04 PG 收入方向不得证明缴款",
            },
        )
    assert error.value.status == 409
    assert "收入方向（正数）" in error.value.detail
    facts = wb.get_facts(case.owner, case.book)
    assert facts["kinds"]["vat"]["verified_paid_cents"] == 0
    assert facts["kinds"]["vat"]["paid_state"] != "paid_verified"

    outflow_line = _insert_bank_line(case, -1_500)
    barrier = Barrier(2)

    def verify(receipt):
        barrier.wait()
        try:
            result = wb.verify_fund(
                case.owner,
                {
                    "book_id": case.book,
                    "receipt_id": receipt["id"],
                    "bank_line_id": outflow_line,
                    "decision": "verified",
                    "confirmed": True,
                    "note": "FIX04 PG 双会话争用同一支出流水",
                },
            )
            return ("ok", result["verification"]["id"])
        except AccountingError as failure:
            return ("error", failure.status, str(failure.detail))

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(verify, payments))
    successes = [item for item in outcomes if item[0] == "ok"]
    failures = [item for item in outcomes if item[0] == "error"]
    assert len(successes) == 1, outcomes
    assert len(failures) == 1, outcomes
    assert failures[0][1] == 409
    assert "已被其他资金核验占用" in failures[0][2]

    with case.db.transaction(actor=case.owner) as conn:
        rows = conn.execute(
            "SELECT receipt_id, bank_line_id, decision FROM tax_external_verifications "
            "WHERE target_kind='payment_fund'"
        ).fetchall()
        effective = [row for row in rows if row["bank_line_id"] == outflow_line]
    assert len(effective) == 1 and effective[0]["decision"] == "verified"
    facts = wb.get_facts(case.owner, case.book)
    assert facts["kinds"]["vat"]["verified_paid_cents"] == 1_500
    assert facts["kinds"]["vat"]["paid_state"] == "paid_unverified"

    # PG365 数据库约束：核验金额必须非负量级、payment_fund 只能绑定缴款回执与流水。
    with pytest.raises(Exception):
        _admin_insert(
            case,
            "INSERT INTO accounting.tax_external_verifications(id,firm_id,company_id,book_id,period,"
            "target_kind,return_id,receipt_id,receipt_type,bank_line_id,return_version_no,"
            "return_fingerprint,receipt_amount_cents,amount_cents,return_total_cents,"
            "decision,checks_json,failed_json,note,supersedes_id,verified_by,verified_at) "
            "VALUES(%s,%s,%s,%s,'2026-10','payment_fund',%s,%s,'payment',%s,%s,%s,3000,-3000,"
            "3000,'verified','[]','[]','FIX04 PG 负量级应被数据库拒绝',NULL,%s,"
            "'2026-10-20T00:00:00+00:00')",
            (
                "fix04-pg-bad-row-" + uuid4().hex,
                case.owner.firm_id,
                case.company,
                case.book,
                ret["id"],
                payments[0]["id"],
                outflow_line,
                int(ret["version_no"]),
                ret["fingerprint"],
                case.owner.user_id,
            ),
        )
    with pytest.raises(Exception):
        _admin_insert(
            case,
            "INSERT INTO accounting.tax_external_verifications(id,firm_id,company_id,book_id,period,"
            "target_kind,return_id,receipt_id,receipt_type,bank_line_id,return_version_no,"
            "return_fingerprint,receipt_amount_cents,amount_cents,return_total_cents,"
            "decision,checks_json,failed_json,note,supersedes_id,verified_by,verified_at) "
            "VALUES(%s,%s,%s,%s,'2026-10','payment_fund',%s,%s,'filing',%s,%s,%s,3000,3000,"
            "3000,'verified','[]','[]','FIX04 PG 错回执类型应被数据库拒绝',NULL,%s,"
            "'2026-10-20T00:00:00+00:00')",
            (
                "fix04-pg-bad-row-" + uuid4().hex,
                case.owner.firm_id,
                case.company,
                case.book,
                ret["id"],
                payments[0]["id"],
                outflow_line,
                int(ret["version_no"]),
                ret["fingerprint"],
                case.owner.user_id,
            ),
        )
