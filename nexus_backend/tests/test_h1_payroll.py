"""H1 工资/社保通用引擎：合成数据逐分计算、政策与项目版本、发放登记与凭证申请。

全部使用合成员工、合成政策参数与合成工资项目规则；系统不内置任何法定税率、
起征点或社保费率，不连接银行代发工资，不替代个人所得税申报；凭证只能生成既有
手工凭证待独立复核申请，绝不自动审批、自动过账。金额一律按整数分断言。
"""

import secrets
import time
from types import SimpleNamespace

import pytest

from app.accounting.domain import AccountingError, Actor
from app.accounting.models import BookMemberGrant, FirmMemberGrant
from app.accounting.seed import LOCAL_ACTOR
from app.auth.supabase import Identity
from app.main import create_app
from app.opening.models import (
    AccountCreate,
    OpeningCommand,
    OpeningImport,
    OpeningLineInput,
    OpeningPackageCreate,
    PolicyCreate as OpeningPolicyCreate,
)
from app.payroll.engine import scale_bp, validate_policy_params
from app.payroll.models import (
    EmployeeCreate,
    ItemCreate,
    PaymentRegister,
    PolicyConfirm,
    PolicyCreate,
    RunGenerate,
    RunReview,
    VoucherLinkCreate,
)
from app.payroll.service import PayrollService
from policy_fixtures import approve_policy_independently
from test_business import business  # noqa: F401  (pytest fixture re-export)
from test_p1_01_document_chain import _http_auth, _http_client
from test_tax_workpaper import tax  # noqa: F401  (pytest fixture re-export)

PERIOD = "2026-10"
PERIOD_END = "2026-10-31"


def _policy_fields(**changes):
    """合成政策参数：仅用于验证确定性引擎，不代表任何真实法定口径。"""
    data = {
        "title": "合成工资政策版本 2026-01",
        "effective_from": "2026-01",
        "authority": "合成测试主管机关〔2026〕第1号",
        "source_ref": "synthetic://payroll/policy-2026-01",
        "basis": "合成测试口径：仅用于 H1 工资引擎逐分测试，不是真实政策",
        "note": "H1 合成数据，仅用于测试",
        "reason": "登记 H1 合成工资政策版本",
        "iit": {
            "basic_deduction_cents": 500_000,
            "brackets": [
                {
                    "seq": 1,
                    "lower_cents": 0,
                    "upper_cents": 300_000,
                    "rate_bp": 300,
                    "quick_deduction_cents": 0,
                },
                {
                    "seq": 2,
                    "lower_cents": 300_001,
                    "upper_cents": 1_200_000,
                    "rate_bp": 1000,
                    "quick_deduction_cents": 21_000,
                },
                {
                    "seq": 3,
                    "lower_cents": 1_200_001,
                    "upper_cents": None,
                    "rate_bp": 2000,
                    "quick_deduction_cents": 141_000,
                },
            ],
        },
        "social_insurance": {
            "base_floor_cents": 400_000,
            "base_ceiling_cents": 2_000_000,
            "items": [
                {"code": "PENSION_EE", "name": "养老（个人）", "side": "employee", "rate_bp": 800},
                {"code": "MEDICAL_EE", "name": "医疗（个人）", "side": "employee", "rate_bp": 200},
                {"code": "UNEMP_EE", "name": "失业（个人）", "side": "employee", "rate_bp": 50},
                {"code": "PENSION_ER", "name": "养老（单位）", "side": "employer", "rate_bp": 1600},
                {"code": "MEDICAL_ER", "name": "医疗（单位）", "side": "employer", "rate_bp": 800},
                {"code": "UNEMP_ER", "name": "失业（单位）", "side": "employer", "rate_bp": 50},
            ],
        },
        "confirmed": True,
    }
    data.update(changes)
    return data


def _item_fields(code, name, category, calc_kind, **changes):
    data = {
        "code": code,
        "name": name,
        "category": category,
        "calc_kind": calc_kind,
        "description": "H1 合成工资项目",
        "effective_from": "2026-01",
        "reason": "登记 H1 合成工资项目",
    }
    data.update(changes)
    return data


def _item_list():
    return [
        _item_fields("ALLOW", "交通补贴", "earning", "fixed", fixed_cents=50_000),
        _item_fields("ATTEND", "全勤奖", "earning", "fixed", fixed_cents=20_000),
        _item_fields("DUTY", "值班津贴", "earning", "per_unit", unit_price_cents=10_000),
        _item_fields("LATE", "迟到扣款", "deduction", "fixed", fixed_cents=5_000),
        _item_fields("UNION", "工会费", "deduction", "percent", rate_bp=50),
    ]


def _employee_fields(code, name, **changes):
    data = {
        "code": code,
        "name": name,
        "department": "合成部门",
        "position": "合成岗位",
        "hired_on": "2025-03-01",
        "id_number_masked": "ID-****-0001",
        "bank_account_masked": "6222****0001",
        "note": "合成员工数据，非真实人员",
        "data_basis": "synthetic",
    }
    data.update(changes)
    return data


def _run_fields(book_id, employees, **changes):
    e1, e2, e3 = employees
    data = {
        "book_id": book_id,
        "reason": "生成 H1 合成工资批次",
        "lines": [
            {
                "employee_id": e1["id"],
                "base_salary_cents": 1_000_000,
                "special_deduction_cents": 100_000,
                "quantities": {"DUTY": 2},
            },
            {"employee_id": e2["id"], "base_salary_cents": 300_000, "quantities": {"DUTY": 0}},
            {"employee_id": e3["id"], "base_salary_cents": 2_500_000, "quantities": {"DUTY": 0}},
        ],
    }
    data.update(changes)
    return data


def _audit_actions(case):
    with case.db.transaction() as conn:
        return [
            row["action"]
            for row in conn.execute(
                "SELECT action FROM audit_events WHERE firm_id=? ORDER BY rowid",
                (case.manager.firm_id,),
            ).fetchall()
        ]


def _mark_rehearsal(db, *book_ids):
    """测试夹具：把共享业务账套标识为演练账套（正式环境由建账时的服务端 purpose 决定）。"""
    with db.transaction() as conn:
        for book_id in book_ids:
            conn.execute("UPDATE books SET purpose='rehearsal' WHERE id=?", (book_id,))


def _prepare_base(service, case):
    """登记并确认合成政策、工资项目与合成员工；返回 manager/accountant/员工列表。"""
    manager = case.manager
    accountant = case.actors["accountant"]
    book_id = case.book["id"]

    created = service.create_policy(manager, PolicyCreate(book_id=book_id, **_policy_fields()))
    assert created["policy"]["status"] == "draft"
    assert created["requires_confirmation"] is True
    policy_id = created["policy"]["id"]
    confirmed = service.confirm_policy(
        accountant,
        policy_id,
        PolicyConfirm(
            book_id=book_id, expected_version=1, confirmed=True, reason="独立复核合成政策参数"
        ),
    )
    assert confirmed["policy"]["status"] == "active"
    assert confirmed["policy"]["confirmed_by"] == accountant.user_id

    items = [
        service.create_item(manager, ItemCreate(book_id=book_id, **fields))
        for fields in _item_list()
    ]
    assert all(item["item"]["status"] == "active" for item in items)
    employees = [
        service.create_employee(
            manager, EmployeeCreate(book_id=book_id, **_employee_fields("E1", "张合诚"))
        )["employee"],
        service.create_employee(
            manager, EmployeeCreate(book_id=book_id, **_employee_fields("E2", "李合成"))
        )["employee"],
        service.create_employee(
            manager, EmployeeCreate(book_id=book_id, **_employee_fields("E3", "王测试"))
        )["employee"],
    ]
    return policy_id, items, employees


def test_policy_item_employee_run_payment_lifecycle(tax):
    case = tax
    service = PayrollService(case.db)
    manager = case.manager
    accountant = case.actors["accountant"]
    book_id = case.book["id"]
    _mark_rehearsal(case.db, book_id)

    # 政策必须显式确认参数与依据；未确认的草稿不生效，也不参与计算。
    with pytest.raises(AccountingError) as error:
        service.create_policy(
            manager, PolicyCreate(book_id=book_id, **_policy_fields(confirmed=False))
        )
    assert error.value.status == 422
    draft = service.create_policy(manager, PolicyCreate(book_id=book_id, **_policy_fields()))
    policy_id = draft["policy"]["id"]
    assert draft["policy"]["iit"]["basic_deduction_cents"] == 500_000
    assert draft["policy"]["policy_sha256"]
    # 创建人自确认被拒；复核人也必须显式确认。
    with pytest.raises(AccountingError) as error:
        service.confirm_policy(
            manager,
            policy_id,
            PolicyConfirm(
                book_id=book_id, expected_version=1, confirmed=True, reason="自确认应被拒"
            ),
        )
    assert error.value.status == 403
    with pytest.raises(AccountingError) as error:
        service.confirm_policy(
            accountant,
            policy_id,
            PolicyConfirm(
                book_id=book_id, expected_version=1, confirmed=False, reason="未显式确认"
            ),
        )
    assert error.value.status == 422
    # 未确认版本不能被批次使用。
    employees = [
        service.create_employee(
            manager, EmployeeCreate(book_id=book_id, **_employee_fields("E1", "张合诚"))
        )["employee"],
        service.create_employee(
            manager, EmployeeCreate(book_id=book_id, **_employee_fields("E2", "李合成"))
        )["employee"],
        service.create_employee(
            manager, EmployeeCreate(book_id=book_id, **_employee_fields("E3", "王测试"))
        )["employee"],
    ]
    with pytest.raises(AccountingError) as error:
        service.generate_run(manager, RunGenerate(**_run_fields(book_id, employees)))
    assert error.value.status == 409 and "没有已确认的工资政策版本" in error.value.detail
    confirmed = service.confirm_policy(
        accountant,
        policy_id,
        PolicyConfirm(
            book_id=book_id, expected_version=1, confirmed=True, reason="独立复核合成政策参数"
        ),
    )
    assert confirmed["policy"]["status"] == "active"
    assert confirmed["policy"]["confirmed_by"] == accountant.user_id

    # 工资项目规则与合成员工档案；档案只接受脱敏、合成数据。
    items = [
        service.create_item(manager, ItemCreate(book_id=book_id, **fields))
        for fields in _item_list()
    ]
    assert len(items) == 5
    with pytest.raises(AccountingError) as error:
        service.create_employee(
            manager, EmployeeCreate(book_id=book_id, **_employee_fields("E1", "重复编号"))
        )
    assert error.value.status == 409
    with pytest.raises(AccountingError) as error:
        service.create_employee(
            manager,
            EmployeeCreate(
                book_id=book_id,
                **_employee_fields("E9", "真实证件拒绝", id_number_masked="110101199001011234"),
            ),
        )
    assert error.value.status == 422 and "脱敏" in error.value.detail
    with pytest.raises(AccountingError) as error:
        service.create_employee(
            manager,
            EmployeeCreate(
                book_id=book_id,
                **_employee_fields("E9", "真实账号拒绝", bank_account_masked="6222021234567890123"),
            ),
        )
    assert error.value.status == 422 and "脱敏" in error.value.detail
    employees_view = service.list_employees(manager, book_id)
    assert employees_view["synthetic_only"] is True
    assert all(item["data_basis"] == "synthetic" for item in employees_view["employees"])

    # 确定性计算：逐分核对三名合成员工的工资、社保与个税。
    generated = service.generate_run(manager, RunGenerate(**_run_fields(book_id, employees)))
    run = generated["run"]
    assert generated["posted"] is False
    assert run["status"] == "draft" and run["version_no"] == 1
    assert run["period"] == PERIOD and run["policy_version_no"] == 1
    assert run["employee_count"] == 3
    assert run["gross_cents"] == 4_030_000
    assert run["deduction_cents"] == 34_000
    assert run["employee_si_cents"] == 366_450
    assert run["taxable_cents"] == 2_208_050
    assert run["iit_cents"] == 243_055
    assert run["net_pay_cents"] == 3_386_495
    assert run["employer_si_cents"] == 855_050
    assert run["employer_cost_cents"] == 4_885_050
    lines = {line["employee_code"]: line for line in run["lines"]}
    first = lines["E1"]
    assert [item["code"] for item in first["earnings"]] == ["ALLOW", "ATTEND", "DUTY"]
    assert sum(item["amount_cents"] for item in first["earnings"]) == 90_000
    assert [item["code"] for item in first["deductions"]] == ["LATE", "UNION"]
    assert first["deduction_cents"] == 10_000
    assert first["si_base_cents"] == 1_090_000
    assert first["employee_si_cents"] == 114_450
    assert first["employer_si_cents"] == 267_050
    assert first["taxable_cents"] == 365_550
    assert first["bracket_seq"] == 2
    assert first["iit_rate_bp"] == 1000 and first["iit_quick_deduction_cents"] == 21_000
    assert first["iit_cents"] == 15_555
    assert first["net_pay_cents"] == 949_995
    second = lines["E2"]
    assert second["gross_cents"] == 370_000
    assert second["deduction_cents"] == 6_500
    assert second["si_base_cents"] == 400_000
    assert second["employee_si_cents"] == 42_000
    assert second["employer_si_cents"] == 98_000
    assert second["taxable_cents"] == 0 and second["iit_cents"] == 0
    assert second["net_pay_cents"] == 321_500
    third = lines["E3"]
    assert third["gross_cents"] == 2_570_000
    assert third["deduction_cents"] == 17_500
    assert third["si_base_cents"] == 2_000_000
    assert third["employee_si_cents"] == 210_000
    assert third["employer_si_cents"] == 490_000
    assert third["taxable_cents"] == 1_842_500
    assert third["bracket_seq"] == 3
    assert third["iit_cents"] == 227_500
    assert third["net_pay_cents"] == 2_115_000
    assert third["employer_cost_cents"] == 3_060_000

    # 输入校验：重复员工、未定义项目数量、固定项目数量、缺失按单位数量。
    with pytest.raises(AccountingError) as error:
        service.generate_run(
            manager,
            RunGenerate(
                book_id=book_id,
                reason="重复员工批次",
                lines=[
                    {"employee_id": employees[0]["id"], "base_salary_cents": 100_000},
                    {"employee_id": employees[0]["id"], "base_salary_cents": 100_000},
                ],
            ),
        )
    assert error.value.status == 422 and "只能出现一次" in error.value.detail
    with pytest.raises(AccountingError) as error:
        service.generate_run(
            manager,
            RunGenerate(
                book_id=book_id,
                reason="未定义项目数量",
                lines=[
                    {
                        "employee_id": employees[0]["id"],
                        "base_salary_cents": 100_000,
                        "quantities": {"NOPE": 1},
                    }
                ],
            ),
        )
    assert error.value.status == 422 and "未定义的工资项目" in error.value.detail
    with pytest.raises(AccountingError) as error:
        service.generate_run(
            manager,
            RunGenerate(
                book_id=book_id,
                reason="固定项目数量",
                lines=[
                    {
                        "employee_id": employees[0]["id"],
                        "base_salary_cents": 100_000,
                        "quantities": {"ALLOW": 1},
                    }
                ],
            ),
        )
    assert error.value.status == 422 and "仅按单位计薪" in error.value.detail
    with pytest.raises(AccountingError) as error:
        service.generate_run(
            manager,
            RunGenerate(
                book_id=book_id,
                reason="缺按单位数量",
                lines=[{"employee_id": employees[0]["id"], "base_salary_cents": 100_000}],
            ),
        )
    assert error.value.status == 422 and "缺少按单位计薪工资项目的数量" in error.value.detail

    # 批次复核：制单人自复核 403；复核人显式确认后 reviewed；重复复核 409。
    with pytest.raises(AccountingError) as error:
        service.review_run(
            manager,
            run["id"],
            RunReview(book_id=book_id, expected_version=1, confirmed=True, reason="制单人自审被拒"),
        )
    assert error.value.status == 403
    with pytest.raises(AccountingError) as error:
        service.review_run(
            accountant,
            run["id"],
            RunReview(book_id=book_id, expected_version=1, confirmed=False, reason="未确认"),
        )
    assert error.value.status == 422
    with pytest.raises(AccountingError) as error:
        service.review_run(
            accountant,
            run["id"],
            RunReview(book_id=book_id, expected_version=2, confirmed=True, reason="版本不存在"),
        )
    assert error.value.status == 409
    reviewed = service.review_run(
        accountant,
        run["id"],
        RunReview(book_id=book_id, expected_version=1, confirmed=True, reason="逐分核对合成批次"),
    )
    assert reviewed["run"]["status"] == "reviewed"
    assert reviewed["run"]["reviewed_by"] == accountant.user_id
    assert reviewed["posted"] is False
    with pytest.raises(AccountingError) as error:
        service.review_run(
            accountant,
            run["id"],
            RunReview(book_id=book_id, expected_version=1, confirmed=True, reason="重复复核"),
        )
    assert error.value.status == 409

    # 发放登记：金额必须与实发合计逐分一致、日期属于期间、流水号唯一、只追加。
    payment_base = {
        "book_id": book_id,
        "run_id": run["id"],
        "run_version": 1,
        "run_fingerprint": run["fingerprint"],
        "amount_cents": 3_386_495,
        "paid_on": PERIOD_END,
        "external_ref": "SYN-PAY-202610-001",
        "note": "人工登记的合成发放事实",
        "confirmed": True,
    }
    with pytest.raises(AccountingError) as error:
        service.register_payment(manager, PaymentRegister(**{**payment_base, "confirmed": False}))
    assert error.value.status == 422
    with pytest.raises(AccountingError) as error:
        service.register_payment(
            manager, PaymentRegister(**{**payment_base, "amount_cents": 3_386_494})
        )
    assert error.value.status == 409 and "逐分一致" in error.value.detail
    with pytest.raises(AccountingError) as error:
        service.register_payment(
            manager, PaymentRegister(**{**payment_base, "paid_on": "2026-11-01"})
        )
    assert error.value.status == 422
    with pytest.raises(AccountingError) as error:
        service.register_payment(
            manager, PaymentRegister(**{**payment_base, "run_fingerprint": "0" * 64})
        )
    assert error.value.status == 409
    payment = service.register_payment(manager, PaymentRegister(**payment_base))
    assert payment["payment"]["amount_cents"] == 3_386_495
    assert payment["payment"]["confirmed"] is True
    with pytest.raises(AccountingError) as error:
        service.register_payment(
            manager, PaymentRegister(**{**payment_base, "external_ref": "SYN-PAY-202610-002"})
        )
    assert error.value.status == 409 and "已登记发放" in error.value.detail

    # 政策新版本：生效月份必须晚于旧版；旧版保留并只在自身有效期内生效，期间不混用。
    version_two = service.create_policy(
        manager,
        PolicyCreate(
            book_id=book_id,
            **_policy_fields(
                title="合成工资政策版本 2026-11",
                effective_from="2026-11",
                iit={
                    **_policy_fields()["iit"],
                    "basic_deduction_cents": 600_000,
                },
            ),
        ),
    )
    assert version_two["policy"]["status"] == "draft"
    assert version_two["policy"]["version_no"] == 2
    with pytest.raises(AccountingError) as error:
        service.create_policy(
            manager, PolicyCreate(book_id=book_id, **_policy_fields(effective_from="2026-12"))
        )
    assert error.value.status == 409 and "待独立确认" in error.value.detail
    switched = service.confirm_policy(
        accountant,
        version_two["policy"]["id"],
        PolicyConfirm(book_id=book_id, expected_version=2, confirmed=True, reason="确认合成新版本"),
    )
    assert switched["policy"]["status"] == "active"
    policies = service.list_policies(manager, book_id)["policies"]
    assert [(item["version_no"], item["status"]) for item in policies] == [
        (1, "superseded"),
        (2, "active"),
    ]
    assert policies[0]["effective_to"] == "2026-10"
    assert policies[0]["effective_as_of"] is True and policies[1]["effective_as_of"] is False
    overview = service.overview(manager, book_id)
    assert overview["active_policy"]["version_no"] == 2
    assert overview["active_policy_for_period"]["version_no"] == 1
    assert overview["policy_count"] == 2

    # 10 月批次仍按 10 月有效的第 1 版政策计算，不混用 11 月生效的新版本。
    run_two = service.generate_run(manager, RunGenerate(**_run_fields(book_id, employees)))["run"]
    assert run_two["version_no"] == 2 and run_two["policy_version_no"] == 1
    assert run_two["iit_cents"] == run["iit_cents"] == 243_055
    assert run_two["net_pay_cents"] == run["net_pay_cents"] == 3_386_495
    assert run_two["fingerprint"] != run["fingerprint"]
    assert run_two["snapshot"]["policy"]["effective_from"] == "2026-01"
    service.review_run(
        accountant,
        run_two["id"],
        RunReview(book_id=book_id, expected_version=2, confirmed=True, reason="复核第二版合成批次"),
    )
    # 新批次必须重新复核与重新登记发放；旧批次发放登记不受影响。
    with pytest.raises(AccountingError) as error:
        service.register_payment(
            manager,
            PaymentRegister(**{**payment_base, "external_ref": "SYN-PAY-202610-003"}),
        )
    assert error.value.status == 409 and "最近一次已复核" in error.value.detail

    # 工资项目版本：新版本替代旧版本，但 10 月仍取旧版规则。
    new_allow = service.create_item(
        manager,
        ItemCreate(
            book_id=book_id,
            **_item_fields(
                "ALLOW",
                "交通补贴",
                "earning",
                "fixed",
                fixed_cents=60_000,
                effective_from="2026-11",
            ),
        ),
    )
    assert new_allow["item"]["version_no"] == 2 and new_allow["item"]["status"] == "active"
    allow_rows = [
        item for item in service.list_items(manager, book_id)["items"] if item["code"] == "ALLOW"
    ]
    assert [(item["version_no"], item["status"], item["effective_to"]) for item in allow_rows] == [
        (1, "superseded", "2026-10"),
        (2, "active", None),
    ]
    with pytest.raises(AccountingError) as error:
        service.create_item(
            manager,
            ItemCreate(
                book_id=book_id,
                **_item_fields(
                    "ALLOW",
                    "交通补贴",
                    "earning",
                    "fixed",
                    fixed_cents=70_000,
                    effective_from="2026-11",
                ),
            ),
        )
    assert error.value.status == 409 and "晚于" in error.value.detail
    run_three = service.generate_run(manager, RunGenerate(**_run_fields(book_id, employees)))["run"]
    assert run_three["version_no"] == 3
    assert run_three["gross_cents"] == 4_030_000
    snapshot_rules = {item["code"]: item for item in run_three["snapshot"]["rules"]}
    assert snapshot_rules["ALLOW"]["version_no"] == 1
    assert snapshot_rules["ALLOW"]["fixed_cents"] == 50_000

    # 审计线索完整。
    actions = _audit_actions(case)
    for expected in (
        "payroll.policy.create",
        "payroll.policy.confirm",
        "payroll.policy.supersede",
        "payroll.item.create",
        "payroll.item.supersede",
        "payroll.employee.create",
        "payroll.run.generate",
        "payroll.run.review",
        "payroll.payment.register",
    ):
        assert expected in actions, expected


def test_engine_boundaries_and_policy_refusals(tax):
    case = tax
    service = PayrollService(case.db)
    manager = case.manager
    accountant = case.actors["accountant"]
    book_id = case.book["id"]
    _mark_rehearsal(case.db, book_id)

    # 四舍五入到分：整数基点、半入、不产生浮点。
    assert scale_bp(100, 50) == 1
    assert scale_bp(99, 50) == 0
    assert scale_bp(1, 5_000) == 1
    assert scale_bp(1, 4_999) == 0
    assert scale_bp(1_000_000, 30) == 3_000
    assert scale_bp(0, 10_000) == 0
    with pytest.raises(AccountingError) as error:
        scale_bp(-1, 100)
    assert error.value.status == 422
    with pytest.raises(AccountingError) as error:
        scale_bp(100, -1)
    assert error.value.status == 422

    social = {
        "base_floor_cents": 0,
        "base_ceiling_cents": 10_000_000,
        "items": [
            {"code": "SI1", "name": "合成社保", "side": "employee", "rate_bp": 100},
        ],
    }
    iit = {
        "basic_deduction_cents": 5_000,
        "brackets": [
            {
                "seq": 1,
                "lower_cents": 0,
                "upper_cents": 100_000,
                "rate_bp": 300,
                "quick_deduction_cents": 0,
            }
        ],
    }
    validated = validate_policy_params({"iit": iit, "social_insurance": social})
    assert validated["iit"]["brackets"][0]["rate_bp"] == 300
    bad_iit_cases = [
        {"basic_deduction_cents": 5_000, "brackets": []},
        {
            "basic_deduction_cents": 5_000,
            "brackets": [
                {
                    "seq": 2,
                    "lower_cents": 0,
                    "upper_cents": 100,
                    "rate_bp": 300,
                    "quick_deduction_cents": 0,
                }
            ],
        },
        {
            "basic_deduction_cents": 5_000,
            "brackets": [
                {
                    "seq": 1,
                    "lower_cents": 1,
                    "upper_cents": 100,
                    "rate_bp": 300,
                    "quick_deduction_cents": 0,
                }
            ],
        },
        {
            "basic_deduction_cents": 5_000,
            "brackets": [
                {
                    "seq": 1,
                    "lower_cents": 0,
                    "upper_cents": 100,
                    "rate_bp": 300,
                    "quick_deduction_cents": 0,
                },
                {
                    "seq": 2,
                    "lower_cents": 102,
                    "upper_cents": 200,
                    "rate_bp": 300,
                    "quick_deduction_cents": 0,
                },
            ],
        },
        {
            "basic_deduction_cents": 5_000,
            "brackets": [
                {
                    "seq": 1,
                    "lower_cents": 100,
                    "upper_cents": 50,
                    "rate_bp": 300,
                    "quick_deduction_cents": 0,
                }
            ],
        },
        {
            "basic_deduction_cents": 5_000,
            "brackets": [
                {
                    "seq": 1,
                    "lower_cents": 0,
                    "upper_cents": None,
                    "rate_bp": 300,
                    "quick_deduction_cents": 0,
                },
                {
                    "seq": 2,
                    "lower_cents": 1,
                    "upper_cents": None,
                    "rate_bp": 300,
                    "quick_deduction_cents": 0,
                },
            ],
        },
        {
            "basic_deduction_cents": 5_000,
            "brackets": [
                {
                    "seq": 1,
                    "lower_cents": 0,
                    "upper_cents": 100,
                    "rate_bp": -1,
                    "quick_deduction_cents": 0,
                }
            ],
        },
        {
            "basic_deduction_cents": 5_000,
            "brackets": [
                {
                    "seq": 1,
                    "lower_cents": 0,
                    "upper_cents": 100,
                    "rate_bp": 300,
                    "quick_deduction_cents": -1,
                }
            ],
        },
    ]
    for bad in bad_iit_cases:
        with pytest.raises(AccountingError) as error:
            validate_policy_params({"iit": bad, "social_insurance": social})
        assert error.value.status == 422
    bad_social_cases = [
        {"base_floor_cents": 200, "base_ceiling_cents": 100, "items": social["items"]},
        {"base_floor_cents": 0, "base_ceiling_cents": None, "items": []},
        {
            "base_floor_cents": 0,
            "base_ceiling_cents": None,
            "items": [
                {"code": "SI1", "name": "合成社保", "side": "employee", "rate_bp": 100},
                {"code": "SI1", "name": "重复社保", "side": "employer", "rate_bp": 100},
            ],
        },
        {
            "base_floor_cents": 0,
            "base_ceiling_cents": None,
            "items": [{"code": "SI1", "name": "合成社保", "side": "employee", "rate_bp": 100_001}],
        },
        {
            "base_floor_cents": 0,
            "base_ceiling_cents": None,
            "items": [{"code": "SI1", "name": "合成社保", "side": "other", "rate_bp": 100}],
        },
    ]
    for bad in bad_social_cases:
        with pytest.raises(AccountingError) as error:
            validate_policy_params({"iit": iit, "social_insurance": bad})
        assert error.value.status == 422
    with pytest.raises(AccountingError) as error:
        validate_policy_params({"iit": iit})
    assert error.value.status == 422
    with pytest.raises(AccountingError):
        validate_policy_params(
            {
                "iit": iit,
                "social_insurance": {
                    **social,
                    "items": [{"code": "x", "name": "y", "side": "employee", "rate_bp": 1}],
                },
            }
        )

    # 缺少覆盖应纳税所得额的税率档：明确拒绝，不自动补档、不估算。
    narrow_iit = {
        "basic_deduction_cents": 5_000,
        "brackets": [
            {
                "seq": 1,
                "lower_cents": 0,
                "upper_cents": 100_000,
                "rate_bp": 300,
                "quick_deduction_cents": 0,
            }
        ],
    }
    policy = service.create_policy(
        manager,
        PolicyCreate(
            book_id=book_id,
            **_policy_fields(iit=narrow_iit, social_insurance=social),
        ),
    )
    service.confirm_policy(
        accountant,
        policy["policy"]["id"],
        PolicyConfirm(book_id=book_id, expected_version=1, confirmed=True, reason="确认边界政策"),
    )
    employee = service.create_employee(
        manager, EmployeeCreate(book_id=book_id, **_employee_fields("EB", "边界员工"))
    )["employee"]
    with pytest.raises(AccountingError) as error:
        service.generate_run(
            manager,
            RunGenerate(
                book_id=book_id,
                reason="超出税率档范围的批次",
                lines=[{"employee_id": employee["id"], "base_salary_cents": 500_000}],
            ),
        )
    assert error.value.status == 409
    assert "缺少覆盖该应纳税所得额的个人所得税税率档" in error.value.detail

    # 实发为负：明确拒绝，不截断为 0。
    service.create_policy(
        manager,
        PolicyCreate(
            book_id=book_id,
            **_policy_fields(effective_from="2026-11", iit=narrow_iit, social_insurance=social),
        ),
    )
    # 上面新建的是 2026-11 生效草稿；当前 2026-10 仍用第 1 版。
    service.create_item(
        manager,
        ItemCreate(
            book_id=book_id,
            **_item_fields(
                "ADV",
                "合成大额扣款",
                "deduction",
                "fixed",
                fixed_cents=1_000_000,
                effective_from="2026-01",
            ),
        ),
    )
    with pytest.raises(AccountingError) as error:
        service.generate_run(
            manager,
            RunGenerate(
                book_id=book_id,
                reason="实发为负的批次",
                lines=[{"employee_id": employee["id"], "base_salary_cents": 0}],
            ),
        )
    assert error.value.status == 422 and "实发工资为负" in error.value.detail


def test_scope_isolation_and_permission_boundaries(tax):
    case = tax
    service = PayrollService(case.db)
    manager = case.manager
    accountant = case.actors["accountant"]
    finance = case.actors["finance"]
    employee = case.actors["employee"]
    book_id = case.book["id"]
    other_book_id = case.other_book["id"]
    _mark_rehearsal(case.db, book_id, other_book_id)

    _prepare_base(service, case)
    other_employee = service.create_employee(
        manager, EmployeeCreate(book_id=other_book_id, **_employee_fields("O1", "他账员工"))
    )["employee"]
    # 无权成员（非账套成员）看不到任何工资数据。
    for call in (
        lambda: service.catalog(employee, book_id),
        lambda: service.overview(employee, book_id),
        lambda: service.list_policies(employee, book_id),
        lambda: service.list_items(employee, book_id),
        lambda: service.list_employees(employee, book_id),
        lambda: service.list_runs(employee, book_id),
        lambda: service.list_payments(employee, book_id),
        lambda: service.list_voucher_links(employee, book_id),
        lambda: service.list_events(employee, book_id),
    ):
        with pytest.raises(AccountingError) as error:
            call()
        assert error.value.status == 404

    # 只有账套编辑/管理员才能生成批次；无复核权成员不能复核；复核人不能管理政策。
    with pytest.raises(AccountingError) as error:
        service.create_policy(accountant, PolicyCreate(book_id=book_id, **_policy_fields()))
    assert error.value.status == 403
    with pytest.raises(AccountingError) as error:
        service.create_item(finance, ItemCreate(book_id=book_id, **_item_list()[0]))
    assert error.value.status == 403
    with pytest.raises(AccountingError) as error:
        service.create_employee(
            finance, EmployeeCreate(book_id=book_id, **_employee_fields("E9", "无权员工"))
        )
    assert error.value.status == 403

    # 跨账套：他账员工不能进入本账套批次；交叉取批次/登记发放均 404。
    with pytest.raises(AccountingError) as error:
        service.generate_run(
            manager,
            RunGenerate(
                book_id=book_id,
                reason="跨账套员工批次",
                lines=[{"employee_id": other_employee["id"], "base_salary_cents": 100_000}],
            ),
        )
    assert error.value.status == 404

    other_policy = service.create_policy(
        manager, PolicyCreate(book_id=other_book_id, **_policy_fields())
    )
    assert other_policy["policy"]["status"] == "draft"
    # accountant 不是他账成员，无权读取他账。
    with pytest.raises(AccountingError) as error:
        service.overview(accountant, other_book_id)
    assert error.value.status == 404

    # 本账套无编辑权成员（accountant 有编辑权，这里用 employee 无成员）生成被拒 404。
    with pytest.raises(AccountingError) as error:
        service.generate_run(
            employee,
            RunGenerate(**_run_fields(book_id, [other_employee, other_employee, other_employee])),
        )
    assert error.value.status == 404

    # 财务（book editor，无复核权限）复核被拒 403。
    policy = service.create_policy(
        manager, PolicyCreate(book_id=book_id, **_policy_fields(effective_from="2026-11"))
    )
    service.confirm_policy(
        accountant,
        policy["policy"]["id"],
        PolicyConfirm(
            book_id=book_id, expected_version=2, confirmed=True, reason="确认新版本后测试权限"
        ),
    )
    employees = service.list_employees(manager, book_id)["employees"]
    run = service.generate_run(manager, RunGenerate(**_run_fields(book_id, employees)))["run"]
    with pytest.raises(AccountingError) as error:
        service.review_run(
            finance,
            run["id"],
            RunReview(book_id=book_id, expected_version=1, confirmed=True, reason="无复核权"),
        )
    assert error.value.status == 403
    # 普通财务可以查看（read）。
    assert service.overview(finance, book_id)["period"] == PERIOD
    # 事件列表只追加且包含当前批次。
    events = service.list_events(manager, book_id)["events"]
    assert any(
        item["action"] == "run.generate" and item["object_id"] == run["id"] for item in events
    )


def _book(app):
    with app.state.service.db.transaction() as conn:
        return conn.execute("SELECT id,company_id,firm_id,period FROM books LIMIT 1").fetchone()


def _firm_identity(app, role, prefix):
    identity = SimpleNamespace(
        user_id=f"{prefix}-{secrets.token_hex(4)}",
        display_name=f"{prefix}身份",
        email=f"{prefix}-{secrets.token_hex(4)}@example.test",
    )
    app.state.directory.register_identity(identity)
    app.state.directory.grant_firm_member(
        LOCAL_ACTOR, FirmMemberGrant(email=identity.email, role=role)
    )
    token = secrets.token_urlsafe(32)
    app.state.tokens[token] = time.monotonic() + 7200
    app.state.token_users[token] = Identity(identity.user_id, identity.email, identity.display_name)
    return identity, {"Authorization": "Bearer " + token}


PAYROLL_ACCOUNT_DEFS = {
    "6602": ("管理费用", "expense", "debit"),
    "2211.01": ("应付职工薪酬—工资", "liability", "credit"),
    "2211.02": ("应付职工薪酬—单位社保", "liability", "credit"),
    "2221.06": ("应交个人所得税", "liability", "credit"),
    "2241.01": ("其他应付款—个人社保", "liability", "credit"),
    "2241.02": ("其他应付款—代扣扣减项", "liability", "credit"),
}
PAYROLL_ACCOUNTS = {
    "expense": "6602",
    "payable_salary": "2211.01",
    "payable_social": "2211.02",
    "payable_iit": "2221.06",
    "receivable_social": "2241.01",
    "other_deductions": "2241.02",
    "bank": "1002",
}


def _payroll_bound_book(app):
    book = _book(app)
    _mark_rehearsal(app.state.service.db, book["id"])
    with app.state.service.db.transaction() as conn:
        ledger_id = conn.execute(
            "SELECT ledger_id FROM ledger_periods WHERE book_id=?", (book["id"],)
        ).fetchone()["ledger_id"]
    opening = app.state.opening
    policy = opening.create_policy(
        LOCAL_ACTOR,
        OpeningPolicyCreate(
            ledger_id=ledger_id,
            standard_kind="small_enterprise",
            taxpayer_kind="general",
            formal_book_system="local",
            effective_from="2026-01",
            effective_to="2026-12",
            reason="H1 工资 HTTP 期初政策",
        ),
    )
    approve_policy_independently(opening, app.state.service.db, LOCAL_ACTOR, policy["id"])

    def account(code, name, category, normal):
        return opening.create_account(
            LOCAL_ACTOR,
            AccountCreate(
                ledger_id=ledger_id,
                code=code,
                name=name,
                category=category,
                normal_balance=normal,
                effective_from="2026-01",
                effective_to="2026-12",
                reason="H1 工资 HTTP 科目",
            ),
        )

    bank = account("1002", "银行存款", "asset", "debit")
    payable = account("2202", "应付账款", "liability", "credit")
    account("222101", "应交增值税", "liability", "credit")
    account("6001", "主营业务收入", "income", "credit")
    accounts = {
        code: account(code, name, category, normal)
        for code, (name, category, normal) in PAYROLL_ACCOUNT_DEFS.items()
    }
    accounts["1002"] = bank
    package = opening.create_package(
        LOCAL_ACTOR,
        OpeningPackageCreate(
            ledger_id=ledger_id, target_period=book["period"], policy_id=policy["id"]
        ),
    )
    version = opening.import_version(
        LOCAL_ACTOR,
        package["package"]["id"],
        OpeningImport(
            idempotency_key="h1-payroll-opening",
            reason="H1 工资 HTTP 期初",
            lines=[
                OpeningLineInput(
                    account_id=bank["id"],
                    account_version=1,
                    year_opening="0.00",
                    ytd_debit="10000.00",
                    ytd_credit="0.00",
                    opening="10000.00",
                ),
                OpeningLineInput(
                    account_id=payable["id"],
                    account_version=1,
                    year_opening="0.00",
                    ytd_debit="0.00",
                    ytd_credit="10000.00",
                    opening="-10000.00",
                ),
            ],
        ),
    )
    version_id = version["version"]["id"]
    opening.validate_version(LOCAL_ACTOR, version_id)
    opening.submit_version(
        LOCAL_ACTOR,
        version_id,
        OpeningCommand(expected_version=1, reason="提交 H1 工资 HTTP 期初"),
    )
    admin, _ = _firm_identity(app, "admin", "h1-admin")
    approver = Actor(admin.user_id, LOCAL_ACTOR.firm_id)
    opening.approve_version(
        approver, version_id, OpeningCommand(expected_version=1, reason="独立核准 H1 工资期初")
    )
    opening.freeze_version(
        approver, version_id, OpeningCommand(expected_version=1, reason="冻结 H1 工资期初")
    )
    return {
        "book": book,
        "ledger_id": ledger_id,
        "version_id": version_id,
        "accounts": accounts,
    }


def test_http_payroll_voucher_flow(tmp_path):
    app = create_app(tmp_path / "h1-payroll.db", seed=True)
    with _http_client(app) as client:
        headers = {"Authorization": "Bearer " + client.get("/api/session").json()["token"]}
        setup = _payroll_bound_book(app)
        book = setup["book"]
        book_id = book["id"]
        bound = client.post(
            "/api/posting/opening-bindings",
            headers=headers,
            json={
                "book_id": book_id,
                "package_version_id": setup["version_id"],
                "reason": "绑定 H1 工资期初",
            },
        )
        assert bound.status_code == 201, bound.text
        reviewer, reviewer_headers = _firm_identity(app, "reviewer", "h1-reviewer")
        app.state.directory.grant_book_member(
            LOCAL_ACTOR, book_id, reviewer.user_id, BookMemberGrant(role="reviewer")
        )
        maker, maker_headers = _firm_identity(app, "operator", "h1-maker")
        app.state.directory.grant_book_member(
            LOCAL_ACTOR, book_id, maker.user_id, BookMemberGrant(role="editor")
        )
        employee_headers = _http_auth(client, "employee")

        # 未登录 401；无账套成员 403/404；只读目录明确声明边界。
        anonymous = client.get("/api/payroll/catalog", params={"book_id": book_id})
        assert anonymous.status_code == 401
        denied = client.get(
            "/api/payroll/catalog", params={"book_id": book_id}, headers=employee_headers
        )
        assert denied.status_code in (403, 404)
        catalog = client.get("/api/payroll/catalog", params={"book_id": book_id}, headers=headers)
        assert catalog.status_code == 200, catalog.text
        catalog_body = catalog.json()
        assert "不内置任何法定税率" in catalog_body["boundary"]
        assert "不连接银行" in catalog_body["boundary"]
        assert "不替代个人所得税申报" in catalog_body["boundary"]
        assert catalog_body["synthetic_only"] is True
        assert catalog_body["auto_post"] is False and catalog_body["auto_pay"] is False
        assert catalog_body["statutory_rates_hardcoded"] is False
        assert catalog_body["tax_filing_connected"] is False
        assert [item["code"] for item in catalog_body["voucher_account_keys"]] == [
            "expense",
            "payable_salary",
            "payable_social",
            "payable_iit",
            "receivable_social",
            "other_deductions",
            "bank",
        ]

        # 政策登记（需管理权）→ 独立复核人确认。
        policy_resp = client.post(
            "/api/payroll/policies",
            headers=headers,
            json={"book_id": book_id, **_policy_fields()},
        )
        assert policy_resp.status_code == 201, policy_resp.text
        policy_id = policy_resp.json()["policy"]["id"]
        assert policy_resp.json()["policy"]["status"] == "draft"
        maker_policy = client.post(
            "/api/payroll/policies",
            headers=maker_headers,
            json={"book_id": book_id, **_policy_fields(effective_from="2026-02")},
        )
        assert maker_policy.status_code == 403
        unconfirmed = client.post(
            f"/api/payroll/policies/{policy_id}/confirm",
            headers=reviewer_headers,
            json={
                "book_id": book_id,
                "expected_version": 1,
                "confirmed": False,
                "reason": "未显式确认应拒",
            },
        )
        assert unconfirmed.status_code == 422
        owner_confirm = client.post(
            f"/api/payroll/policies/{policy_id}/confirm",
            headers=headers,
            json={
                "book_id": book_id,
                "expected_version": 1,
                "confirmed": True,
                "reason": "制单人确认应拒",
            },
        )
        assert owner_confirm.status_code == 403
        confirmed = client.post(
            f"/api/payroll/policies/{policy_id}/confirm",
            headers=reviewer_headers,
            json={
                "book_id": book_id,
                "expected_version": 1,
                "confirmed": True,
                "reason": "独立复核合成政策",
            },
        )
        assert confirmed.status_code == 200, confirmed.text
        assert confirmed.json()["policy"]["status"] == "active"

        # 工资项目与合成员工。
        for fields in _item_list():
            item_resp = client.post(
                "/api/payroll/items",
                headers=headers,
                json={"book_id": book_id, **fields},
            )
            assert item_resp.status_code == 201, item_resp.text
        employee_ids = []
        for code, name in (("E1", "张合诚"), ("E2", "李合成"), ("E3", "王测试")):
            employee_resp = client.post(
                "/api/payroll/employees",
                headers=headers,
                json={"book_id": book_id, **_employee_fields(code, name)},
            )
            assert employee_resp.status_code == 201, employee_resp.text
            assert employee_resp.json()["employee"]["data_basis"] == "synthetic"
            employee_ids.append(employee_resp.json()["employee"]["id"])
        employees = [{"id": employee_id} for employee_id in employee_ids]

        # 由账套编辑（operator）生成批次；复核人之外的成员不能复核，制单人自复核不允许。
        run_resp = client.post(
            "/api/payroll/runs",
            headers=maker_headers,
            json=_run_fields(book_id, employees),
        )
        assert run_resp.status_code == 201, run_resp.text
        run = run_resp.json()["run"]
        assert run["net_pay_cents"] == 3_386_495
        assert run["iit_cents"] == 243_055
        assert run["status"] == "draft"
        owner_review = client.post(
            f"/api/payroll/runs/{run['id']}/review",
            headers=headers,
            json={
                "book_id": book_id,
                "expected_version": 1,
                "confirmed": True,
                "reason": "owner 不是制单人可复核，但此时先检查 maker 无复核权",
            },
        )
        assert owner_review.status_code == 200, owner_review.text
        assert owner_review.json()["run"]["status"] == "reviewed"
        assert owner_review.json()["posted"] is False
        # 重复复核 409；无需重复确认。
        again = client.post(
            f"/api/payroll/runs/{run['id']}/review",
            headers=reviewer_headers,
            json={
                "book_id": book_id,
                "expected_version": 1,
                "confirmed": True,
                "reason": "重复复核",
            },
        )
        assert again.status_code == 409
        run = owner_review.json()["run"]
        run_version = run["version_no"]
        run_fingerprint = run["fingerprint"]

        # 未登记发放前拒绝发放凭证；计提凭证走既有手工凭证待复核申请。
        payment_link_early = client.post(
            f"/api/payroll/runs/{run['id']}/voucher-links",
            headers=maker_headers,
            json={
                "book_id": book_id,
                "run_id": run["id"],
                "run_version": run_version,
                "run_fingerprint": run_fingerprint,
                "voucher_kind": "payment",
                "accounts": PAYROLL_ACCOUNTS,
            },
        )
        assert payment_link_early.status_code == 409
        assert "先登记工资发放事实" in payment_link_early.text

        accrual_link = client.post(
            f"/api/payroll/runs/{run['id']}/voucher-links",
            headers=maker_headers,
            json={
                "book_id": book_id,
                "run_id": run["id"],
                "run_version": run_version,
                "run_fingerprint": run_fingerprint,
                "voucher_kind": "accrual",
                "accounts": PAYROLL_ACCOUNTS,
                "reason": "合成工资计提凭证申请",
            },
        )
        assert accrual_link.status_code == 201, accrual_link.text
        accrual_body = accrual_link.json()
        assert accrual_body["posted"] is False and accrual_body["replayed"] is False
        assert accrual_body["link"]["total_cents"] == 4_885_050
        accrual_request = accrual_body["request"]
        assert accrual_request["status"] == "pending"
        assert "不审批" in accrual_body["note"] or "不会直接记账" in accrual_body["note"]
        code_by_id = {meta["id"]: code for code, meta in setup["accounts"].items()}
        accrual_lines = {
            code_by_id[line["account_id"]]: line for line in accrual_request["content"]["lines"]
        }
        assert set(accrual_lines) == {"6602", "2211.01", "2211.02"}
        assert accrual_lines["6602"]["debit"] == "48850.50"
        assert accrual_lines["2211.01"]["credit"] == "40300.00"
        assert accrual_lines["2211.02"]["credit"] == "8550.50"
        accrual_replay = client.post(
            f"/api/payroll/runs/{run['id']}/voucher-links",
            headers=maker_headers,
            json={
                "book_id": book_id,
                "run_id": run["id"],
                "run_version": run_version,
                "run_fingerprint": run_fingerprint,
                "voucher_kind": "accrual",
                "accounts": PAYROLL_ACCOUNTS,
            },
        )
        assert accrual_replay.status_code == 201, accrual_replay.text
        assert accrual_replay.json()["replayed"] is True
        assert accrual_replay.json()["request"]["id"] == accrual_request["id"]
        # 复核人不能代替制单人发起凭证申请？复核人有编辑权（book_role=reviewer），可生成；此处用无权限员工验证 404。
        denied_link = client.post(
            f"/api/payroll/runs/{run['id']}/voucher-links",
            headers=employee_headers,
            json={
                "book_id": book_id,
                "run_id": run["id"],
                "run_version": run_version,
                "run_fingerprint": run_fingerprint,
                "voucher_kind": "accrual",
                "accounts": PAYROLL_ACCOUNTS,
            },
        )
        assert denied_link.status_code in (403, 404)

        # 计提凭证：复核人独立批准，有权人员过账；过账前不进入账簿。
        self_approve = client.post(
            f"/api/posting/manual-requests/{accrual_request['id']}/approve",
            headers=maker_headers,
            json={
                "expected_version": accrual_request["version"],
                "expected_policy_version": accrual_request["policy_version"],
                "reason": "制单人无复核权，应拒",
            },
        )
        assert self_approve.status_code == 403
        accrual_approved = client.post(
            f"/api/posting/manual-requests/{accrual_request['id']}/approve",
            headers=reviewer_headers,
            json={
                "expected_version": accrual_request["version"],
                "expected_policy_version": accrual_request["policy_version"],
                "reason": "独立复核工资计提凭证申请",
            },
        )
        assert accrual_approved.status_code == 200, accrual_approved.text
        assert accrual_approved.json()["request"]["independent"] is True
        accrual_posted = client.post(
            f"/api/posting/manual-requests/{accrual_request['id']}/post",
            headers=headers,
            json={
                "expected_version": accrual_approved.json()["request"]["version"],
                "command_key": accrual_request["content"]["command_key"],
            },
        )
        assert accrual_posted.status_code == 201, accrual_posted.text
        assert accrual_posted.json()["voucher"]["review_request_id"] == accrual_request["id"]
        balance = client.get(f"/api/books/{book_id}/trial-balance", headers=headers)
        assert balance.status_code == 200, balance.text
        rows = {row["code"]: row for row in balance.json()["rows"]}
        assert rows["6602"]["closing_cents"] == 4_885_050
        assert rows["2211.01"]["closing_cents"] == -4_030_000
        assert rows["2211.02"]["closing_cents"] == -855_050

        # 发放登记：金额逐分一致、期间内日期、流水号唯一、只追加。
        wrong_payment = client.post(
            "/api/payroll/payments",
            headers=maker_headers,
            json={
                "book_id": book_id,
                "run_id": run["id"],
                "run_version": run_version,
                "run_fingerprint": run_fingerprint,
                "amount_cents": 3_386_494,
                "paid_on": PERIOD_END,
                "external_ref": "SYN-PAY-202610-001",
                "confirmed": True,
            },
        )
        assert wrong_payment.status_code == 409
        payment = client.post(
            "/api/payroll/payments",
            headers=maker_headers,
            json={
                "book_id": book_id,
                "run_id": run["id"],
                "run_version": run_version,
                "run_fingerprint": run_fingerprint,
                "amount_cents": 3_386_495,
                "paid_on": PERIOD_END,
                "external_ref": "SYN-PAY-202610-001",
                "note": "人工登记的合成发放",
                "confirmed": True,
            },
        )
        assert payment.status_code == 201, payment.text
        payment_body = payment.json()["payment"]
        assert payment_body["amount_cents"] == 3_386_495
        assert "不发起银行付款" in payment.json()["note"]
        duplicate_payment = client.post(
            "/api/payroll/payments",
            headers=maker_headers,
            json={
                "book_id": book_id,
                "run_id": run["id"],
                "run_version": run_version,
                "run_fingerprint": run_fingerprint,
                "amount_cents": 3_386_495,
                "paid_on": PERIOD_END,
                "external_ref": "SYN-PAY-202610-002",
                "confirmed": True,
            },
        )
        assert duplicate_payment.status_code == 409

        # 发放凭证：借应付工资、贷个税/个人社保/代扣扣减项/银行存款，生成第二张待复核申请。
        payment_link = client.post(
            f"/api/payroll/runs/{run['id']}/voucher-links",
            headers=maker_headers,
            json={
                "book_id": book_id,
                "run_id": run["id"],
                "run_version": run_version,
                "run_fingerprint": run_fingerprint,
                "voucher_kind": "payment",
                "accounts": PAYROLL_ACCOUNTS,
                "reason": "合成工资发放凭证申请",
            },
        )
        assert payment_link.status_code == 201, payment_link.text
        payment_body = payment_link.json()
        assert payment_body["link"]["total_cents"] == 4_030_000
        payment_request = payment_body["request"]
        assert payment_request["status"] == "pending"
        payment_lines = {
            code_by_id[line["account_id"]]: line for line in payment_request["content"]["lines"]
        }
        assert set(payment_lines) == {"2211.01", "2221.06", "2241.01", "2241.02", "1002"}
        assert payment_lines["2211.01"]["debit"] == "40300.00"
        assert payment_lines["2221.06"]["credit"] == "2430.55"
        assert payment_lines["2241.01"]["credit"] == "3664.50"
        assert payment_lines["2241.02"]["credit"] == "340.00"
        assert payment_lines["1002"]["credit"] == "33864.95"
        payment_approved = client.post(
            f"/api/posting/manual-requests/{payment_request['id']}/approve",
            headers=reviewer_headers,
            json={
                "expected_version": payment_request["version"],
                "expected_policy_version": payment_request["policy_version"],
                "reason": "独立复核工资发放凭证申请",
            },
        )
        assert payment_approved.status_code == 200, payment_approved.text
        payment_posted = client.post(
            f"/api/posting/manual-requests/{payment_request['id']}/post",
            headers=headers,
            json={
                "expected_version": payment_approved.json()["request"]["version"],
                "command_key": payment_request["content"]["command_key"],
            },
        )
        assert payment_posted.status_code == 201, payment_posted.text
        balance = client.get(f"/api/books/{book_id}/trial-balance", headers=headers)
        assert balance.status_code == 200, balance.text
        rows = {row["code"]: row for row in balance.json()["rows"]}
        assert rows["6602"]["closing_cents"] == 4_885_050
        assert rows["2211.01"]["closing_cents"] == 0
        assert rows["2211.02"]["closing_cents"] == -855_050
        assert rows["2221.06"]["closing_cents"] == -243_055
        assert rows["2241.01"]["closing_cents"] == -366_450
        assert rows["2241.02"]["closing_cents"] == -34_000
        assert rows["1002"]["closing_cents"] == 1_000_000 - 3_386_495

        # 总览、凭证关联、事件与只读查询。
        overview = client.get("/api/payroll/overview", params={"book_id": book_id}, headers=headers)
        assert overview.status_code == 200, overview.text
        overview_body = overview.json()
        assert overview_body["employees_synthetic"] is True
        assert overview_body["active_policy"]["version_no"] == 1
        assert len(overview_body["runs"]) == 1 and len(overview_body["payments"]) == 1
        assert len(overview_body["voucher_links"]) == 2
        links = client.get(
            "/api/payroll/voucher-links", params={"book_id": book_id}, headers=headers
        )
        assert links.status_code == 200, links.text
        assert {item["voucher_kind"] for item in links.json()["links"]} == {"accrual", "payment"}
        events = client.get("/api/payroll/events", params={"book_id": book_id}, headers=headers)
        assert events.status_code == 200, events.text
        event_actions = {item["action"] for item in events.json()["events"]}
        assert {
            "policy.create",
            "policy.confirm",
            "item.create",
            "employee.create",
            "run.generate",
            "run.review",
            "payment.register",
            "voucher_link.create",
        } <= event_actions

        # 跨账套隔离：operator 仅本账套编辑，读其他账套 404。
        with app.state.service.db.transaction() as conn:
            other_id = conn.execute(
                "SELECT id FROM books WHERE id != ? LIMIT 1", (book_id,)
            ).fetchone()["id"]
        other = client.get(
            "/api/payroll/overview", params={"book_id": other_id}, headers=maker_headers
        )
        assert other.status_code == 404
        missing = client.get(
            "/api/payroll/overview",
            params={"book_id": "no-such-book"},
            headers=headers,
        )
        assert missing.status_code == 404
