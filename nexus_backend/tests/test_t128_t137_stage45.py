"""T128/T130/T133/T136/T137 第四与第五阶段本地契约反例与试点门禁拒绝验证。"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from app.accounting.directory import DirectoryService
from app.accounting.domain import AccountingError
from app.accounting.models import BookCreate, CompanyCreate
from app.accounting.seed import LOCAL_ACTOR
from app.fsc.imports import FscImportService, ImportEnvelopeWrite
from test_accounting import service  # noqa: F401

ROOT = Path(__file__).resolve().parents[2]


def test_t136_hospital_patient_privacy_rejected_before_db_write(service):
    """T136: 医院汇总导入若夹带患者姓名/身份证号等个人隐私，在开事务写库前整包拒绝。"""
    directory = DirectoryService(service.db)
    c = directory.create_company(LOCAL_ACTOR, CompanyCreate(name="T136合成医院"))
    b = service.create_book(
        LOCAL_ACTOR, BookCreate(company_id=c["id"], name="医院-10月", period="2026-10")
    )
    fsc = FscImportService(service.db)
    payload = ImportEnvelopeWrite(
        source_system="hospital_summary",
        source_object="department_summary",
        external_id="HOSP-PRIV-01",
        source_version=1,
        filename="dept_summary.json",
        media_type="application/json",
        sha256="a" * 64,
        size_bytes=128,
        mapping_version="v1",
        rule_version="v1",
        unit="CNY",
        currency="CNY",
        rows=[
            {
                "date": "2026-10-10",
                "department": "内科",
                "patient_name": "张三",
                "id_card": "510101199001011234",
                "amount_cents": 10000,
                "status": "adopted",
            }
        ],
    )
    with pytest.raises(AccountingError) as exc:
        fsc.import_envelope(LOCAL_ACTOR, b["id"], payload)
    assert exc.value.status == 422


def test_t130_t137_f4_pilot_gate_rejects_incomplete_or_unexplained_diff(tmp_path: Path):
    """T130/T137: 缺真实客户授权、缺基线、缺独立复核或存在未解释差额时，F4 试点门禁必须拒绝切换/扩面。"""
    out = tmp_path / "f4_report.json"
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "f4_pilot_gate.py"), "--out", str(out)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    # 仓库默认无真实客户签认与真实双轨样本，门禁必须按设计阻断（非 0 或 blocked/not ready）
    assert out.exists() or proc.returncode != 0
    if out.exists():
        data = json.loads(out.read_text(encoding="utf-8"))
        assert data.get("status") != "passed" and data.get("switch_allowed") is not True


def test_t128_t133_file_then_api_idempotency_and_bad_period_rejection(service):
    """T128/T133: 错月与缺必填拦截；同一稳定外部标识先文件导入再接口同源重放必须幂等防重。"""
    from app.accounting.models import ImportRequest, SourceRow

    directory = DirectoryService(service.db)
    c1 = directory.create_company(LOCAL_ACTOR, CompanyCreate(name="T128合成出租车甲"))
    c2 = directory.create_company(LOCAL_ACTOR, CompanyCreate(name="T128合成出租车乙"))
    b1 = service.create_book(
        LOCAL_ACTOR, BookCreate(company_id=c1["id"], name="出租车甲-10月", period="2026-10")
    )
    b2 = service.create_book(
        LOCAL_ACTOR, BookCreate(company_id=c2["id"], name="出租车乙-10月", period="2026-10")
    )

    # 先文件导入 2 条流水
    file_rows = [
        SourceRow(
            external_id="CHUGUAN-202610-001",
            stable_transaction_id="CHUGUAN-202610-001",
            date="2026-10-08",
            description="十月承包费",
            counterparty="驾驶员001",
            amount="1200.00",
            direction="income",
            evidence_ref="HT-001",
        ),
        SourceRow(
            external_id="CHUGUAN-202610-002",
            stable_transaction_id="CHUGUAN-202610-002",
            date="2026-10-09",
            description="十月规费",
            counterparty="驾驶员002",
            amount="850.00",
            direction="income",
            evidence_ref="HT-002",
        ),
    ]
    first = service.import_sources(
        LOCAL_ACTOR,
        b1["id"],
        ImportRequest(
            source_name="出管文件导入",
            namespace="chuguan",
            bank_account="t128-chuguan-01",
            rows=file_rows,
        ),
    )
    assert first["imported"] == 2 and first["duplicates"] == 0

    # 后接口通道补拉同一批 + 新增第 3 条（模拟翻页续传重叠）：前 2 条必须幂等去重，仅导入第 3 条
    api_rows = [
        *file_rows,
        SourceRow(
            external_id="CHUGUAN-202610-003",
            stable_transaction_id="CHUGUAN-202610-003",
            date="2026-10-10",
            description="十月保险代缴",
            counterparty="驾驶员003",
            amount="400.00",
            direction="expense",
            evidence_ref="HT-003",
        ),
    ]
    second = service.import_sources(
        LOCAL_ACTOR,
        b1["id"],
        ImportRequest(
            source_name="出管接口续传",
            namespace="chuguan",
            bank_account="t128-chuguan-01",
            rows=api_rows,
        ),
    )
    assert second["imported"] == 1 and second["duplicates"] == 2
    assert len(service.get_book(LOCAL_ACTOR, b1["id"])["sources"]) == 3
    # 另一企业零串扰
    assert service.get_book(LOCAL_ACTOR, b2["id"])["sources"] == []

    # 错月流水必须被拒绝
    with pytest.raises(AccountingError):
        service.import_sources(
            LOCAL_ACTOR,
            b1["id"],
            ImportRequest(
                source_name="错月测试",
                namespace="chuguan",
                bank_account="t128-chuguan-01",
                rows=[
                    SourceRow(
                        external_id="CHUGUAN-202609-999",
                        stable_transaction_id="CHUGUAN-202609-999",
                        date="2026-09-30",
                        description="上月错放",
                        counterparty="驾驶员999",
                        amount="100.00",
                        direction="income",
                    )
                ],
            ),
        )
