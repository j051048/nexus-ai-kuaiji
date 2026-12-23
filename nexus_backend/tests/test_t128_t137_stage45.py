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


def _run_f4_cli(args: list[str]):
    return subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "f4_pilot_gate.py"), *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def _write_f4_bundle(tmp_path: Path, script, data: dict) -> list[str]:
    from test_f4_taxi_pilot_kit import _write_rows

    mapping = [
        ("register", script.REGISTER_COLUMNS),
        ("thresholds", script.THRESHOLD_COLUMNS),
        ("metrics", script.METRIC_COLUMNS),
        ("signoffs", script.SIGNOFF_COLUMNS),
        ("scope", script.SCOPE_COLUMNS),
        ("samples", script.SAMPLE_COLUMNS),
        ("worktime", script.WORKTIME_COLUMNS),
        ("evidence", script.EVIDENCE_COLUMNS),
    ]
    cli_args: list[str] = []
    for key, cols in mapping:
        path = tmp_path / f"{key}.csv"
        _write_rows(path, cols, data[key])
        cli_args.extend([f"--{key}", str(path)])
    return cli_args


def test_t130_t137_f4_pilot_gate_real_contract_and_single_factor_mutations(tmp_path: Path):
    """FIX08.1: 严禁把参数解析报错当业务拦截；按真实 CLI stdout JSON 校验正向对照与逐项单因素变异阻断。"""
    from test_f4_taxi_pilot_kit import _fixture, _load_script

    # 1) 错误参数（如 --out）退出码 2 且 stdout 非业务 JSON：不得被当作业务阻断通过
    bad_cli = _run_f4_cli(["--out", str(tmp_path / "never.json")])
    assert bad_cli.returncode == 2
    assert bad_cli.stdout.strip() == ""

    # 2) 默认空模板：退出码 2 且 stdout 为合法 schema v2 JSON，明确 status=blocked 与具体缺口
    default_run = _run_f4_cli([])
    assert default_run.returncode == 2
    default_json = json.loads(default_run.stdout)
    assert default_json["schema"] == "f4-taxi-pilot-gate-v2"
    assert default_json["status"] == "blocked"
    assert default_json["blocked_reasons"] or default_json["missing_inputs"]

    # 3) 完整合成正向对照（两个连续试点月）：退出码 0，status=evaluated
    script = _load_script()
    good_data = _fixture(script, pilot_periods=("2026-11", "2026-12"))
    good_dir = tmp_path / "good"
    good_dir.mkdir()
    good_run = _run_f4_cli(_write_f4_bundle(good_dir, script, good_data))
    assert good_run.returncode == 0, good_run.stderr + good_run.stdout
    good_json = json.loads(good_run.stdout)
    assert good_json["schema"] == "f4-taxi-pilot-gate-v2"
    assert good_json["status"] == "evaluated"

    # 4) 单因素变异 A：仅注入 1 分未解释差额（data_diff_cents = 1）-> 仍评估但不得达标/切换
    diff_data = _fixture(script, pilot_periods=("2026-11", "2026-12"), diff_cents=1.0)
    diff_dir = tmp_path / "diff_one_cent"
    diff_dir.mkdir()
    diff_run = _run_f4_cli(_write_f4_bundle(diff_dir, script, diff_data))
    assert diff_run.returncode == 0, diff_run.stderr + diff_run.stdout
    diff_json = json.loads(diff_run.stdout)
    assert diff_json["status"] == "evaluated"
    assert diff_json["decision"] == "rollback_recommended"
    assert diff_json["decision"] != "expand_l3_recommended"
    assert "data_diff_cents" in json.dumps(diff_json, ensure_ascii=False)

    # 5) 单因素变异 B：仅缺独立签认（F4S-03 改待签）-> blocked（退出码 2）
    nosign_data = _fixture(script, pilot_periods=("2026-11", "2026-12"))
    for row in nosign_data["signoffs"]:
        if row["signoff_id"] == "F4S-03":
            row["status"] = "待签署"
            row["signed_by"] = ""
    nosign_dir = tmp_path / "no_signoff"
    nosign_dir.mkdir()
    nosign_run = _run_f4_cli(_write_f4_bundle(nosign_dir, script, nosign_data))
    assert nosign_run.returncode == 2
    nosign_json = json.loads(nosign_run.stdout)
    assert nosign_json["status"] == "blocked"
    assert "F4S-03" in json.dumps(nosign_json["unsigned_signoffs"], ensure_ascii=False)

    # 6) 单因素变异 C：仅剩单月（缺第 2 个试点月）-> 不得扩面切换
    single_month_data = _fixture(script, pilot_periods=("2026-11",))
    sm_dir = tmp_path / "single_month"
    sm_dir.mkdir()
    sm_run = _run_f4_cli(_write_f4_bundle(sm_dir, script, single_month_data))
    assert sm_run.returncode == 0, sm_run.stderr + sm_run.stdout
    sm_json = json.loads(sm_run.stdout)
    assert sm_json["decision"] == "single_month_observation_only"
    assert sm_json["decision"] != "expand_l3_recommended"

    # 7) 单因素变异 D：无配对基线（删除 baseline 样本与指标）-> 退出码 1/2 阻断
    nobase_data = _fixture(script, pilot_periods=("2026-11", "2026-12"))
    nobase_data["metrics"] = [r for r in nobase_data["metrics"] if r["phase"] != "baseline"]
    nobase_data["samples"] = [r for r in nobase_data["samples"] if r["phase"] != "baseline"]
    nobase_data["worktime"] = [r for r in nobase_data["worktime"] if r["phase"] != "baseline"]
    nobase_data["scope"] = [r for r in nobase_data["scope"] if r["phase"] != "baseline"]
    nb_dir = tmp_path / "no_baseline"
    nb_dir.mkdir()
    nb_run = _run_f4_cli(_write_f4_bundle(nb_dir, script, nobase_data))
    assert nb_run.returncode in (1, 2)
    nb_json = json.loads(nb_run.stdout)
    assert nb_json["status"] in ("blocked", "rejected")
    assert nb_json.get("decision") != "expand_l3_recommended"

    # 8) 单因素变异 E：伪造合成来源标识（provenance=synthetic）-> 明确退出码 1 拒绝
    synth_data = _fixture(script, pilot_periods=("2026-11", "2026-12"))
    synth_data["metrics"][0]["provenance"] = "synthetic"
    synth_dir = tmp_path / "synthetic_prov"
    synth_dir.mkdir()
    synth_run = _run_f4_cli(_write_f4_bundle(synth_dir, script, synth_data))
    assert synth_run.returncode == 1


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
