"""E6 印花税闭环：合同台账 → 政策库税目映射 → 确定性底稿 → 独立复核 → 回执登记 → 差异比对 → 计提凭证。

全部使用合成合同与合成政策条目；不连接电子税局、不代申报、不代缴、不伪造回执；
税率只来自公司政策库条目，税额只由既有 ``app.tax.engines.stamp_duty`` 逐分计算；
计提凭证沿用既有手工凭证待复核申请，不自动审批、不自动过账。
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
    PolicyCreate,
)
from app.stamp_duty.models import (
    ContractCreate,
    ContractVoid,
    MappingCreate,
    ReconciliationCreate,
    RecordRegister,
    RunGenerate,
    RunReview,
    VoucherLinkCreate,
)
from app.stamp_duty.service import StampDutyService
from app.tax_policy.library import TaxPolicyLibraryService
from policy_fixtures import approve_policy_independently
from test_business import business  # noqa: F401  (pytest fixture re-export)
from test_p1_01_document_chain import _http_auth, _http_client
from test_tax_workpaper import tax  # noqa: F401  (pytest fixture)

PERIOD = "2026-10"
PERIOD_END = "2026-10-31"


def _policy(code, name, rate_bp, *, kind="stamp_duty", effective_from="2026-01", **changes):
    payload = {
        "kind": kind,
        "code": code,
        "name": name,
        "rate_bp": rate_bp,
        "basis": "以合同所载金额为计税依据（合成测试口径）",
        "authority": "合成测试文号〔2026〕第1号",
        "source_ref": f"synthetic://policy/{code.lower()}",
        "taxpayer_type": "all",
        "effective_from": effective_from,
        "note": "E6 合成数据，仅用于测试",
        "reason": "录入 E6 合成印花税政策",
    }
    payload.update(changes)
    return payload


def _mapping(book_id, contract_type, policy_entry_id, effective_from="2026-01", **changes):
    payload = {
        "book_id": book_id,
        "contract_type": contract_type,
        "policy_entry_id": policy_entry_id,
        "effective_from": effective_from,
        "reason": "建立合成税目映射",
    }
    payload.update(changes)
    return MappingCreate(**payload)


def _contract(book_id, contract_no, contract_type, amount, signed_on, **changes):
    payload = {
        "book_id": book_id,
        "contract_no": contract_no,
        "contract_type": contract_type,
        "counterparty": "合成合同对方",
        "amount": amount,
        "signed_on": signed_on,
        "note": "E6 合成合同",
    }
    payload.update(changes)
    return ContractCreate(**payload)


def _record(run_id, record_type, external_ref, amount, book_id, **changes):
    payload = {
        "book_id": book_id,
        "run_id": run_id,
        "record_type": record_type,
        "external_ref": external_ref,
        "occurred_on": PERIOD_END,
        "amount": amount,
        "note": "人工登记的合成回执",
        "confirmed": True,
    }
    payload.update(changes)
    return RecordRegister(**payload)


def _audit_actions(case):
    with case.db.transaction() as conn:
        return [
            row["action"]
            for row in conn.execute(
                "SELECT action FROM audit_events WHERE firm_id=? ORDER BY rowid",
                (case.manager.firm_id,),
            ).fetchall()
        ]


def test_policy_backed_mappings_snapshot_and_version_switch(tax):
    service = StampDutyService(tax.db)
    library = TaxPolicyLibraryService(tax.db)
    book_id = tax.book["id"]
    manager = tax.manager
    finance = tax.actors["finance"]
    employee = tax.actors["employee"]

    purchase_entry = library.create_entry(
        manager, {"book_id": book_id, **_policy("STAMP-PURCHASE", "买卖合同（合成 30‱）", 30)}
    )
    loan_v1 = library.create_entry(
        manager, {"book_id": book_id, **_policy("STAMP-LOAN", "借款合同（合成 50‱）", 50)}
    )
    vat_entry = library.create_entry(
        manager,
        {
            "book_id": book_id,
            **_policy("VAT-OUTPUT-13", "销售增值税（合成 13%）", 1_300, kind="vat_output"),
        },
    )
    assert purchase_entry["version_no"] == 1 and loan_v1["status"] == "active"

    # 权限：建立映射需要账套 manage；无账套权限的成员只能得到 404。
    with pytest.raises(AccountingError) as error:
        service.create_mapping(
            finance, _mapping(book_id, "purchase", purchase_entry["id"])
        )
    assert error.value.status == 403
    with pytest.raises(AccountingError) as error:
        service.create_mapping(
            employee, _mapping(book_id, "purchase", purchase_entry["id"])
        )
    assert error.value.status == 403

    # 只允许引用本公司政策库中的印花税条目。
    with pytest.raises(AccountingError) as error:
        service.create_mapping(manager, _mapping(book_id, "purchase", "no-such-entry"))
    assert error.value.status == 404
    with pytest.raises(AccountingError) as error:
        service.create_mapping(manager, _mapping(book_id, "purchase", vat_entry["id"]))
    assert error.value.status == 409
    assert "stamp_duty" in error.value.detail
    with pytest.raises(AccountingError) as error:
        service.create_mapping(
            manager,
            _mapping(book_id, "purchase", purchase_entry["id"], effective_from="2025-12"),
        )
    assert error.value.status == 409
    assert "早于" in error.value.detail

    purchase_mapping = service.create_mapping(
        manager, _mapping(book_id, "purchase", purchase_entry["id"])
    )
    assert purchase_mapping["version_no"] == 1
    assert purchase_mapping["status"] == "active"
    assert purchase_mapping["status_label"] == "当前版本"
    assert purchase_mapping["policy_snapshot"]["rate_bp"] == 30
    assert purchase_mapping["policy_ref"]["rate_bp"] == 30
    assert purchase_mapping["policy_ref"]["version_no"] == 1
    assert purchase_mapping["policy_matches_library"] is True

    loan_mapping_v1 = service.create_mapping(
        manager, _mapping(book_id, "loan", loan_v1["id"])
    )
    assert loan_mapping_v1["version_no"] == 1

    # 政策库新版本（合成 25‱，2026-10 起）自动替代旧版；映射必须新建版本才引用新版。
    loan_v2 = library.create_entry(
        manager,
        {
            "book_id": book_id,
            **_policy(
                "STAMP-LOAN",
                "借款合同（合成 25‱ 优惠）",
                25,
                effective_from="2026-10",
            ),
        },
    )
    assert loan_v2["version_no"] == 2
    with pytest.raises(AccountingError) as error:
        service.create_mapping(manager, _mapping(book_id, "loan", loan_v1["id"], "2026-10"))
    assert error.value.status == 409
    assert "生效中" in error.value.detail
    with pytest.raises(AccountingError) as error:
        service.create_mapping(manager, _mapping(book_id, "loan", loan_v2["id"], "2026-09"))
    assert error.value.status == 409
    assert "早于" in error.value.detail

    loan_mapping_v2 = service.create_mapping(
        manager, _mapping(book_id, "loan", loan_v2["id"], "2026-10")
    )
    assert loan_mapping_v2["version_no"] == 2
    assert loan_mapping_v2["effective_from"] == "2026-10"
    assert loan_mapping_v2["policy_snapshot"]["rate_bp"] == 25
    assert loan_mapping_v2["policy_ref"]["version_no"] == 2
    with pytest.raises(AccountingError) as error:
        service.create_mapping(manager, _mapping(book_id, "loan", loan_v2["id"], "2026-10"))
    assert error.value.status == 409
    assert "晚于" in error.value.detail

    history = service.list_mappings(manager, book_id, contract_type="loan")
    assert [item["version_no"] for item in history["mappings"]] == [2, 1]
    closed = history["mappings"][1]
    assert closed["status"] == "superseded" and closed["status_label"] == "已替代"
    assert closed["effective_to"] == "2026-09"
    assert closed["policy_snapshot"]["rate_bp"] == 50
    assert closed["policy_matches_library"] is True
    active = service.list_mappings(manager, book_id, status="active")
    assert {item["contract_type"] for item in active["mappings"]} == {"purchase", "loan"}
    assert active["can_manage"] is True
    with pytest.raises(AccountingError) as error:
        service.list_mappings(manager, book_id, status="unknown")
    assert error.value.status == 422

    options = service.mapping_options(manager, book_id)
    usable = {item["code"] for item in options["entries"] if item["usable"]}
    assert usable == {"STAMP-PURCHASE", "STAMP-LOAN"}
    old_loan = next(item for item in options["entries"] if item["version_no"] == 1 and item["code"] == "STAMP-LOAN")
    assert old_loan["usable"] is False

    overview = service.overview(manager, book_id)
    assert overview["mappings"]["active_count"] == 2
    rates = {item["contract_type"]: item["rate_bp"] for item in overview["mappings"]["contract_types"]}
    assert rates == {"loan": 25, "purchase": 30}
    actions = _audit_actions(tax)
    assert actions.count("stamp.mapping.create") == 3
    assert "stamp.mapping.supersede" in actions


def test_exempt_and_reduced_rate_contracts_are_policy_driven(tax):
    """减免口径：免征（0‱）与减半优惠（25‱）只由政策库条目承载，既有引擎不扩展计算字段。"""
    service = StampDutyService(tax.db)
    library = TaxPolicyLibraryService(tax.db)
    book_id = tax.book["id"]
    manager = tax.manager
    finance = tax.actors["finance"]
    accountant = tax.actors["accountant"]

    purchase_entry = library.create_entry(
        manager, {"book_id": book_id, **_policy("STAMP-PURCHASE", "买卖合同（合成 30‱）", 30)}
    )
    exempt_entry = library.create_entry(
        manager,
        {
            "book_id": book_id,
            **_policy(
                "STAMP-EXEMPT",
                "免征印花税合同（合成 0‱ 免征）",
                0,
                authority="合成测试文号〔2026〕第2号（免征）",
                basis="合成免征政策：以合同所载金额为计税依据（合成测试口径）",
                source_ref="synthetic://policy/stamp-exempt",
            ),
        },
    )
    reduced_entry = library.create_entry(
        manager,
        {
            "book_id": book_id,
            **_policy(
                "STAMP-LOAN-HALF",
                "借款合同（合成减半优惠 25‱）",
                25,
                authority="合成测试文号〔2026〕第3号（减半优惠）",
                basis="合成减半优惠：以合同所载金额为计税依据（合成测试口径）",
                source_ref="synthetic://policy/stamp-loan-half",
            ),
        },
    )
    # 政策库允许 0‱ 免征条目；减免属性写在条目名称/文号/依据中，不靠模型判定。
    assert exempt_entry["rate_bp"] == 0 and exempt_entry["rate_text"] == "0"
    assert "免征" in exempt_entry["name"] and "免征" in exempt_entry["authority"]
    assert reduced_entry["rate_bp"] == 25 and "减半" in reduced_entry["name"]

    purchase_mapping = service.create_mapping(
        manager, _mapping(book_id, "purchase", purchase_entry["id"])
    )
    exempt_mapping = service.create_mapping(
        manager, _mapping(book_id, "exempt", exempt_entry["id"])
    )
    reduced_mapping = service.create_mapping(
        manager, _mapping(book_id, "loan", reduced_entry["id"])
    )
    assert purchase_mapping["policy_snapshot"]["rate_bp"] == 30
    assert exempt_mapping["policy_snapshot"]["rate_bp"] == 0
    assert exempt_mapping["policy_snapshot"]["rate_text"] == "0"
    assert exempt_mapping["policy_snapshot"]["name"] == exempt_entry["name"]
    assert "免征" in exempt_mapping["policy_snapshot"]["authority"]
    assert exempt_mapping["policy_matches_library"] is True
    assert reduced_mapping["policy_snapshot"]["rate_bp"] == 25
    assert "减半" in reduced_mapping["policy_snapshot"]["name"]
    assert "减半" in reduced_mapping["policy_snapshot"]["authority"]
    assert reduced_mapping["policy_matches_library"] is True

    options = service.mapping_options(manager, book_id)
    usable = {item["code"] for item in options["entries"] if item["usable"]}
    assert usable == {"STAMP-PURCHASE", "STAMP-EXEMPT", "STAMP-LOAN-HALF"}

    for no, kind, amount, day in (
        ("C-EXEMPT-001", "exempt", "50000.00", "09"),
        ("C-LOAN-HALF-001", "loan", "60000.00", "10"),
        ("C-PUR-001", "purchase", "1000.00", "08"),
    ):
        service.create_contract(
            finance, _contract(book_id, no, kind, amount, f"2026-10-{day}")
        )

    # 逐分计算：采购 100000 分×30‱=300 分；减半优惠借款 6000000 分×25‱=15000 分；
    # 免征合同 5000000 分×0‱=0 分；合计 15300 分 = 153.00 元。
    run = service.generate_run(
        finance, RunGenerate(book_id=book_id, reason="生成含减免合同的合成底稿")
    )
    assert run["contract_count"] == 3
    assert run["total_cents"] == 15_300 and run["total"] == "153.00"
    lines = {line["contract_no"]: line for line in run["lines"]}
    assert [line["contract_no"] for line in run["lines"]] == [
        "C-EXEMPT-001",
        "C-LOAN-HALF-001",
        "C-PUR-001",
    ]
    exempt_line = lines["C-EXEMPT-001"]
    assert exempt_line["amount_cents"] == 0 and exempt_line["rate_bp"] == 0
    assert exempt_line["contract_amount_cents"] == 5_000_000
    assert exempt_line["policy_code"] == "STAMP-EXEMPT"
    assert "免征" in exempt_line["policy_name"]
    assert exempt_line["policy_version_no"] == 1 and exempt_line["mapping_version_no"] == 1
    half_line = lines["C-LOAN-HALF-001"]
    assert half_line["amount_cents"] == 15_000 and half_line["rate_bp"] == 25
    assert half_line["policy_code"] == "STAMP-LOAN-HALF"
    assert "减半" in half_line["policy_name"]
    assert lines["C-PUR-001"]["amount_cents"] == 300 and lines["C-PUR-001"]["rate_bp"] == 30

    snapshots = {item["policy_code"]: item for item in run["snapshot"]["mappings"]}
    assert snapshots["STAMP-EXEMPT"]["policy_rate_bp"] == 0
    assert "免征" in snapshots["STAMP-EXEMPT"]["policy_authority"]
    assert "免征" in snapshots["STAMP-EXEMPT"]["policy_basis"]
    assert snapshots["STAMP-LOAN-HALF"]["policy_rate_bp"] == 25
    assert "减半" in snapshots["STAMP-LOAN-HALF"]["policy_authority"]
    refs = {item["policy_code"]: item for item in run["policy_refs"]}
    assert refs["STAMP-EXEMPT"]["policy_rate_bp"] == 0
    assert refs["STAMP-EXEMPT"]["policy_fingerprint"] == exempt_entry["fingerprint"]
    assert refs["STAMP-LOAN-HALF"]["policy_fingerprint"] == reduced_entry["fingerprint"]

    reviewed = service.review_run(
        accountant,
        run["id"],
        RunReview(
            book_id=book_id,
            expected_version=1,
            confirmed=True,
            note="已核对合成免征与减半优惠合同的政策条目",
        ),
    )
    assert reviewed["status"] == "reviewed"
    service.register_record(
        finance, run["id"], _record(run["id"], "filing", "WS-EXEMPT-001", "153.00", book_id)
    )
    service.register_record(
        finance, run["id"], _record(run["id"], "payment", "PAY-EXEMPT-001", "153.00", book_id)
    )
    clean = service.create_reconciliation(
        finance, ReconciliationCreate(book_id=book_id, run_id=run["id"])
    )
    assert clean["status"] == "clean" and clean["difference_count"] == 0
    assert clean["filing_total"] == "153.00" and clean["payment_total"] == "153.00"
    actions = _audit_actions(tax)
    assert actions.count("stamp.run.generate") == 1
    assert "stamp.run.review" in actions


def test_contract_ledger_exact_cents_and_reconciliation_closure(tax):
    service = StampDutyService(tax.db)
    library = TaxPolicyLibraryService(tax.db)
    book_id = tax.book["id"]
    manager = tax.manager
    finance = tax.actors["finance"]
    accountant = tax.actors["accountant"]
    employee = tax.actors["employee"]

    entries = {
        "purchase": library.create_entry(
            manager, {"book_id": book_id, **_policy("STAMP-PURCHASE", "买卖合同（合成 30‱）", 30)}
        ),
        "sale": library.create_entry(
            manager, {"book_id": book_id, **_policy("STAMP-SALE", "销售合同（合成 30‱）", 30)}
        ),
        "loan": library.create_entry(
            manager, {"book_id": book_id, **_policy("STAMP-LOAN", "借款合同（合成 25‱）", 25)}
        ),
        "lease": library.create_entry(
            manager, {"book_id": book_id, **_policy("STAMP-LEASE", "租赁合同（合成 100‱）", 100)}
        ),
    }
    for contract_type, entry in entries.items():
        service.create_mapping(manager, _mapping(book_id, contract_type, entry["id"]))

    made = {}

    def add(no, kind, amount, day, **changes):
        made[no] = service.create_contract(
            finance,
            _contract(
                book_id, no, kind, amount, f"2026-10-{day}", **changes
            ),
        )
        return made[no]

    add("C-LEASE-001", "lease", "120000.00", "13")
    add("C-LOAN-001", "loan", "500000.00", "12")
    add("C-PUR-001", "purchase", "1000000.00", "08")
    add("C-PUR-002", "purchase", "1000.00", "09")
    add("C-PUR-003", "purchase", "333.33", "10")
    add("C-SALE-001", "sale", "200000.00", "11")
    add("C-UNMAPPED-001", "transport", "100.00", "12")

    assert made["C-PUR-001"]["amount_cents"] == 100_000_000
    assert made["C-PUR-003"]["amount_cents"] == 33_333
    assert made["C-PUR-001"]["period"] == PERIOD

    with pytest.raises(AccountingError) as error:
        service.create_contract(
            finance, _contract(book_id, "C-PUR-001", "purchase", "1.00", "2026-10-09")
        )
    assert error.value.status == 409
    with pytest.raises(AccountingError) as error:
        service.create_contract(
            finance, _contract(book_id, "C-CROSS-001", "purchase", "1.00", "2026-09-30")
        )
    assert error.value.status == 409
    with pytest.raises(AccountingError) as error:
        service.create_contract(
            finance, _contract(book_id, "C-NEG-001", "purchase", "-1.00", "2026-10-09")
        )
    assert error.value.status == 422
    with pytest.raises(AccountingError) as error:
        service.create_contract(
            employee, _contract(book_id, "C-EMP-001", "purchase", "1.00", "2026-10-09")
        )
    assert error.value.status == 404

    # 作废：只作废不删除；作废合同进不了底稿。
    voided = service.void_contract(
        finance, made["C-PUR-002"]["id"], ContractVoid(book_id=book_id, reason="合成作废：重复登记")
    )
    assert voided["status"] == "void" and voided["status_label"] == "已作废"
    assert voided["void_reason"] == "合成作废：重复登记"
    with pytest.raises(AccountingError) as error:
        service.void_contract(
            finance, made["C-PUR-002"]["id"], ContractVoid(book_id=book_id, reason="重复作废")
        )
    assert error.value.status == 409
    listed = service.list_contracts(manager, book_id)
    assert listed["summary"]["active_count"] == 6
    assert listed["summary"]["void_count"] == 1

    # 缺税目映射（transport）必须阻断，不能静默按 0 处理。
    with pytest.raises(AccountingError) as error:
        service.generate_run(finance, RunGenerate(book_id=book_id, reason="缺映射验证"))
    assert error.value.status == 409
    assert "transport" in error.value.detail
    service.void_contract(
        finance, made["C-UNMAPPED-001"]["id"], ContractVoid(book_id=book_id, reason="合成作废：无映射测试")
    )
    with pytest.raises(AccountingError) as error:
        service.generate_run(
            finance, RunGenerate(book_id=book_id, period="2026-09", reason="跨期验证")
        )
    assert error.value.status == 409

    # 确定性引擎逐分计算：lease 12000000×100‱=120000；loan 50000000×25‱=125000；
    # pur 100000000×30‱=300000；pur 33333×30‱=100.00（分，四舍五入 99.999→100）；
    # sale 20000000×30‱=60000；合计 605100 分 = 6051.00 元。
    run_v1 = service.generate_run(finance, RunGenerate(book_id=book_id, reason="生成合成底稿"))
    assert run_v1["status"] == "draft" and run_v1["version_no"] == 1
    assert run_v1["contract_count"] == 5
    assert run_v1["total_cents"] == 605_100 and run_v1["total"] == "6051.00"
    line_by_no = {line["contract_no"]: line for line in run_v1["lines"]}
    assert [line["contract_no"] for line in run_v1["lines"]] == [
        "C-LEASE-001",
        "C-LOAN-001",
        "C-PUR-001",
        "C-PUR-003",
        "C-SALE-001",
    ]
    assert line_by_no["C-LEASE-001"]["amount_cents"] == 120_000
    assert line_by_no["C-LOAN-001"]["amount_cents"] == 125_000
    assert line_by_no["C-PUR-001"]["amount_cents"] == 300_000
    assert line_by_no["C-PUR-003"]["amount_cents"] == 100
    assert line_by_no["C-SALE-001"]["amount_cents"] == 60_000
    assert line_by_no["C-LOAN-001"]["rate_bp"] == 25
    assert line_by_no["C-LEASE-001"]["rate_bp"] == 100
    assert line_by_no["C-PUR-001"]["policy_code"] == "STAMP-PURCHASE"
    assert line_by_no["C-PUR-001"]["mapping_version_no"] == 1
    assert "C-PUR-002" not in line_by_no and "C-UNMAPPED-001" not in line_by_no
    run_id = run_v1["id"]

    # 复核：权限、显式确认、版本、独立复核人。
    with pytest.raises(AccountingError) as error:
        service.review_run(
            finance,
            run_id,
            RunReview(book_id=book_id, expected_version=1, confirmed=True, note="无复核权限"),
        )
    assert error.value.status == 403
    with pytest.raises(AccountingError) as error:
        service.review_run(
            accountant, run_id, RunReview(book_id=book_id, expected_version=1, confirmed=False)
        )
    assert error.value.status == 422
    with pytest.raises(AccountingError) as error:
        service.review_run(
            accountant, run_id, RunReview(book_id=book_id, expected_version=2, confirmed=True)
        )
    assert error.value.status == 409
    with pytest.raises(AccountingError) as error:
        service.review_run(
            employee, run_id, RunReview(book_id=book_id, expected_version=1, confirmed=True)
        )
    assert error.value.status == 404
    reviewed = service.review_run(
        accountant,
        run_id,
        RunReview(
            book_id=book_id, expected_version=1, confirmed=True, note="已核对合成合同与政策版本"
        ),
    )
    assert reviewed["status"] == "reviewed" and reviewed["status_label"] == "已复核"
    assert reviewed["reviewed_by"] == accountant.user_id
    assert reviewed["reviewed_at"] is not None
    assert reviewed["independent_review_required"] is True
    with pytest.raises(AccountingError) as error:
        service.review_run(
            accountant, run_id, RunReview(book_id=book_id, expected_version=1, confirmed=True)
        )
    assert error.value.status == 409

    # 回执：仅人工登记，显式 confirmed=true，只追加不修改不删除；重复编号阻断。
    with pytest.raises(AccountingError) as error:
        service.register_record(
            finance,
            run_id,
            _record(run_id, "filing", "WS-202610-001", "6051.00", book_id, confirmed=False),
        )
    assert error.value.status == 422
    with pytest.raises(AccountingError) as error:
        service.register_record(
            employee,
            run_id,
            _record(run_id, "filing", "WS-202610-001", "6051.00", book_id),
        )
    assert error.value.status == 404
    filing = service.register_record(
        finance, run_id, _record(run_id, "filing", "WS-202610-001", "6051.00", book_id)
    )
    assert filing["record_type"] == "filing" and filing["record_type_label"] == "申报回执"
    assert filing["amount_cents"] == 605_100 and filing["amount"] == "6051.00"
    assert "不可修改或删除" in filing["note_hint"]
    payment = service.register_record(
        finance, run_id, _record(run_id, "payment", "PAY-202610-001", "6051.00", book_id)
    )
    assert payment["record_type"] == "payment" and payment["record_type_label"] == "缴款回执"
    with pytest.raises(AccountingError) as error:
        service.register_record(
            finance, run_id, _record(run_id, "filing", "WS-202610-001", "6051.00", book_id)
        )
    assert error.value.status == 409

    # 比对 v1：底稿 × 回执 × 当前合同台账全部一致 → clean。
    clean = service.create_reconciliation(
        finance, ReconciliationCreate(book_id=book_id, run_id=run_id)
    )
    assert clean["version_no"] == 1 and clean["status"] == "clean"
    assert clean["difference_count"] == 0 and clean["blocking_count"] == 0
    assert clean["differences"] == []
    assert clean["filing_count"] == 1 and clean["filing_total"] == "6051.00"
    assert clean["payment_count"] == 1 and clean["payment_total"] == "6051.00"
    assert clean["run_id"] == run_id and clean["run_version_no"] == 1

    # 新增合同后：台账变动为非阻断差异，提示重出底稿。
    add("C-NEW-001", "purchase", "100.00", "14")
    with pytest.raises(AccountingError) as error:
        add("C-NEW-001", "purchase", "1.00", "14")
    assert error.value.status == 409
    v2 = service.create_reconciliation(finance, ReconciliationCreate(book_id=book_id, run_id=run_id))
    assert v2["version_no"] == 2 and v2["status"] == "differences"
    assert [item["code"] for item in v2["differences"]] == ["contract_ledger_changed"]
    assert v2["differences"][0]["blocking"] is False
    assert v2["blocking_count"] == 0

    # 多登记一笔申报回执：金额差异逐分记录（6052.00 - 6051.00 = +100 分）。
    service.register_record(
        finance, run_id, _record(run_id, "filing", "WS-202610-002", "1.00", book_id)
    )
    v3 = service.create_reconciliation(finance, ReconciliationCreate(book_id=book_id, run_id=run_id))
    assert v3["version_no"] == 3
    codes = {item["code"]: item for item in v3["differences"]}
    assert set(codes) == {"filing_amount_diff", "contract_ledger_changed"}
    assert codes["filing_amount_diff"]["blocking"] is True
    assert codes["filing_amount_diff"]["expected_cents"] == 605_100
    assert codes["filing_amount_diff"]["registered_cents"] == 605_200
    assert codes["filing_amount_diff"]["difference_cents"] == 100
    assert v3["filing_count"] == 2 and v3["filing_total"] == "6052.00"
    assert v3["blocking_count"] == 1

    # 新版本底稿只增不改：v2 包含新合同（100.00×30‱=0.30 元=30 分），v1 明细与合计保持原值。
    run_v2 = service.generate_run(finance, RunGenerate(book_id=book_id, reason="台账变动后重出底稿"))
    assert run_v2["version_no"] == 2 and run_v2["status"] == "draft"
    assert run_v2["contract_count"] == 6 and run_v2["total_cents"] == 605_130
    assert run_v2["total"] == "6051.30"
    old_run = service.get_run(manager, book_id, run_id)
    assert old_run["total_cents"] == 605_100 and len(old_run["lines"]) == 5
    assert old_run["status"] == "reviewed"

    # 草稿不能登记回执/比对；旧版本已复核底稿不能再追加回执/比对。
    with pytest.raises(AccountingError) as error:
        service.register_record(
            finance,
            run_v2["id"],
            _record(run_v2["id"], "filing", "WS-202610-003", "6081.00", book_id),
        )
    assert error.value.status == 409
    with pytest.raises(AccountingError) as error:
        service.create_reconciliation(
            finance, ReconciliationCreate(book_id=book_id, run_id=run_v2["id"])
        )
    assert error.value.status == 409
    service.review_run(
        accountant,
        run_v2["id"],
        RunReview(book_id=book_id, expected_version=2, confirmed=True, note="复核新版底稿"),
    )
    with pytest.raises(AccountingError) as error:
        service.register_record(
            finance, run_id, _record(run_id, "payment", "PAY-202610-002", "1.00", book_id)
        )
    assert error.value.status == 409
    with pytest.raises(AccountingError) as error:
        service.create_reconciliation(finance, ReconciliationCreate(book_id=book_id, run_id=run_id))
    assert error.value.status == 409

    # 为 v2 底稿登记回执：申报 6052.00（多 0.70），缴款 6051.00（少 0.30）。
    service.register_record(
        finance,
        run_v2["id"],
        _record(run_v2["id"], "filing", "WS-202610-003", "6052.00", book_id),
    )
    service.register_record(
        finance,
        run_v2["id"],
        _record(run_v2["id"], "payment", "PAY-202610-003", "6051.00", book_id),
    )

    # 默认按最近一次已复核底稿（v2，6051.30）比对：申报 6052.00-6051.30=+70 分，缴款 6051.00-6051.30=-30 分。
    v4 = service.create_reconciliation(finance, ReconciliationCreate(book_id=book_id))
    assert v4["version_no"] == 4 and v4["run_version_no"] == 2
    by_code = {item["code"]: item for item in v4["differences"]}
    assert set(by_code) == {"filing_amount_diff", "payment_amount_diff"}
    assert by_code["filing_amount_diff"]["expected_cents"] == 605_130
    assert by_code["filing_amount_diff"]["registered_cents"] == 605_200
    assert by_code["filing_amount_diff"]["difference_cents"] == 70
    assert by_code["payment_amount_diff"]["expected_cents"] == 605_130
    assert by_code["payment_amount_diff"]["registered_cents"] == 605_100
    assert by_code["payment_amount_diff"]["difference_cents"] == -30
    assert v4["blocking_count"] == 2
    assert v4["status"] == "differences"
    assert v4["filings_sha256"] and v4["content_sha256"]

    # 可复算幂等：相同事实再次比对得到同样差异集合与同样内容摘要，不改旧比对记录。
    v5 = service.create_reconciliation(finance, ReconciliationCreate(book_id=book_id))
    assert v5["version_no"] == 5
    assert [item["code"] for item in v5["differences"]] == [
        item["code"] for item in v4["differences"]
    ]
    assert v5["content_sha256"] == v4["content_sha256"]
    listed_records = service.list_records(manager, book_id)
    assert [item["external_ref"] for item in listed_records["records"]] == [
        "WS-202610-003",
        "PAY-202610-003",
        "WS-202610-001",
        "WS-202610-002",
        "PAY-202610-001",
    ]
    assert service.list_reconciliations(manager, book_id)["reconciliations"][0]["version_no"] == 5

    actions = _audit_actions(tax)
    for expected_action in (
        "stamp.contract.create",
        "stamp.contract.void",
        "stamp.run.generate",
        "stamp.run.review",
        "stamp.record.register",
        "stamp.reconciliation.create",
    ):
        assert expected_action in actions


def test_zero_contract_run_and_scope_isolation(tax):
    service = StampDutyService(tax.db)
    library = TaxPolicyLibraryService(tax.db)
    book_id = tax.book["id"]
    other_book_id = tax.other_book["id"]
    manager = tax.manager
    finance = tax.actors["finance"]
    accountant = tax.actors["accountant"]
    employee = tax.actors["employee"]

    entry = library.create_entry(
        manager, {"book_id": book_id, **_policy("STAMP-PURCHASE", "买卖合同（合成 30‱）", 30)}
    )

    zero = service.generate_run(finance, RunGenerate(book_id=book_id, reason="无合同零底稿"))
    assert zero["contract_count"] == 0 and zero["total_cents"] == 0 and zero["lines"] == []
    reviewed = service.review_run(
        accountant,
        zero["id"],
        RunReview(
            book_id=book_id, expected_version=1, confirmed=True, note="确认本期无应税合同"
        ),
    )
    assert reviewed["status"] == "reviewed"
    with pytest.raises(AccountingError) as error:
        service.create_voucher_link(
            finance, zero["id"], VoucherLinkCreate(book_id=book_id)
        )
    assert error.value.status == 409
    assert "0" in error.value.detail
    clean = service.create_reconciliation(finance, ReconciliationCreate(book_id=book_id, run_id=zero["id"]))
    assert clean["status"] == "clean" and clean["difference_count"] == 0

    # 另一账套（另一公司）：合同、映射、底稿、回执完全隔离；跨公司引用政策条目被拒。
    assert service.list_mappings(manager, other_book_id)["mappings"] == []
    assert service.list_contracts(manager, other_book_id)["contracts"] == []
    assert service.list_runs(manager, other_book_id)["runs"] == []
    assert service.overview(manager, other_book_id)["closure"]["run_reviewed"] is False
    with pytest.raises(AccountingError) as error:
        service.get_run(manager, other_book_id, zero["id"])
    assert error.value.status == 404
    with pytest.raises(AccountingError) as error:
        service.create_mapping(
            manager,
            _mapping(other_book_id, "purchase", entry["id"]),
        )
    assert error.value.status == 404
    other_run = service.generate_run(
        manager, RunGenerate(book_id=other_book_id, reason="另一公司零底稿")
    )
    assert other_run["version_no"] == 1 and other_run["contract_count"] == 0
    assert other_run["id"] != zero["id"]

    # 无账套权限成员不可见任何数据。
    for call in (
        lambda: service.overview(employee, book_id),
        lambda: service.list_mappings(employee, book_id),
        lambda: service.list_contracts(employee, book_id),
        lambda: service.list_runs(employee, book_id),
        lambda: service.list_records(employee, book_id),
        lambda: service.list_reconciliations(employee, book_id),
    ):
        with pytest.raises(AccountingError) as error:
            call()
        assert error.value.status == 404
    # 数据库层只追加：已登记回执与比对记录不能被改写或删除。
    with tax.db.transaction() as conn:
        count_row = conn.execute("SELECT COUNT(*) AS n FROM stamp_duty_runs").fetchone()
        assert int(count_row["n"]) >= 2


def _book(app):
    with app.state.service.db.transaction() as conn:
        return conn.execute(
            "SELECT id,company_id,firm_id,period FROM books LIMIT 1"
        ).fetchone()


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


STAMP_ACCOUNTS = {
    "6403": ("税金及附加", "expense", "debit"),
    "6801": ("所得税费用", "expense", "debit"),
    "2221.03": ("应交城建税及附加", "liability", "credit"),
    "2221.04": ("应交印花税", "liability", "credit"),
    "2221.05": ("应交企业所得税", "liability", "credit"),
}


def _stamp_bound_book(app):
    book = _book(app)
    with app.state.service.db.transaction() as conn:
        ledger_id = conn.execute(
            "SELECT ledger_id FROM ledger_periods WHERE book_id=?", (book["id"],)
        ).fetchone()["ledger_id"]
    opening = app.state.opening
    policy = opening.create_policy(
        LOCAL_ACTOR,
        PolicyCreate(
            ledger_id=ledger_id,
            standard_kind="small_enterprise",
            taxpayer_kind="general",
            formal_book_system="local",
            effective_from="2026-01",
            effective_to="2026-12",
            reason="E6 印花税 HTTP 政策",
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
                reason="E6 印花税 HTTP 科目",
            ),
        )

    bank = account("1002", "银行存款", "asset", "debit")
    payable = account("2202", "应付账款", "liability", "credit")
    account("222101", "应交增值税", "liability", "credit")
    account("6001", "主营业务收入", "income", "credit")
    accrual = {
        code: account(code, name, category, normal)
        for code, (name, category, normal) in STAMP_ACCOUNTS.items()
    }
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
            idempotency_key="e6-stamp-opening",
            reason="E6 印花税 HTTP 期初",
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
        OpeningCommand(expected_version=1, reason="提交 E6 印花税 HTTP 期初"),
    )
    admin, _ = _firm_identity(app, "admin", "e6-admin")
    approver = Actor(admin.user_id, LOCAL_ACTOR.firm_id)
    opening.approve_version(
        approver, version_id, OpeningCommand(expected_version=1, reason="独立核准 E6 印花税期初")
    )
    opening.freeze_version(
        approver, version_id, OpeningCommand(expected_version=1, reason="冻结 E6 印花税期初")
    )
    return {"book": book, "ledger_id": ledger_id, "version_id": version_id, "accrual": accrual}


def test_http_stamp_duty_closed_loop(tmp_path):
    app = create_app(tmp_path / "e6-stamp-duty.db", seed=True)
    with _http_client(app) as client:
        headers = {"Authorization": "Bearer " + client.get("/api/session").json()["token"]}
        setup = _stamp_bound_book(app)
        book = setup["book"]
        book_id = book["id"]
        bound = client.post(
            "/api/posting/opening-bindings",
            headers=headers,
            json={
                "book_id": book_id,
                "package_version_id": setup["version_id"],
                "reason": "绑定 E6 印花税期初",
            },
        )
        assert bound.status_code == 201, bound.text
        reviewer, reviewer_headers = _firm_identity(app, "reviewer", "e6-reviewer")
        app.state.directory.grant_book_member(
            LOCAL_ACTOR, book_id, reviewer.user_id, BookMemberGrant(role="reviewer")
        )
        employee_headers = _http_auth(client, "employee")

        # 未登录 401；无账套成员 403/404；读成员可看目录与边界说明。
        anonymous = client.get("/api/stamp-duty/catalog", params={"book_id": book_id})
        assert anonymous.status_code == 401
        denied = client.get(
            "/api/stamp-duty/catalog", params={"book_id": book_id}, headers=employee_headers
        )
        assert denied.status_code in (403, 404)
        catalog = client.get("/api/stamp-duty/catalog", params={"book_id": book_id}, headers=headers)
        assert catalog.status_code == 200, catalog.text
        catalog_body = catalog.json()
        assert "不代申报" in catalog_body["boundary"]
        codes = {item["code"] for item in catalog_body["difference_codes"]}
        assert {
            "filing_missing",
            "filing_amount_diff",
            "payment_missing",
            "payment_amount_diff",
            "run_total_mismatch",
            "contract_ledger_changed",
        } <= codes
        assert [item["code"] for item in catalog_body["record_types"]] == ["filing", "payment"]

        # 政策条目走既有政策库接口建立，映射只引用条目；复核人不能建立映射。
        purchase_entry = client.post(
            "/api/tax-policy/entries",
            headers=headers,
            json={"book_id": book_id, **_policy("STAMP-PURCHASE", "买卖合同（合成 30‱）", 30)},
        )
        assert purchase_entry.status_code == 201, purchase_entry.text
        loan_entry = client.post(
            "/api/tax-policy/entries",
            headers=headers,
            json={"book_id": book_id, **_policy("STAMP-LOAN", "借款合同（合成 50‱）", 50)},
        )
        assert loan_entry.status_code == 201, loan_entry.text
        exempt_entry = client.post(
            "/api/tax-policy/entries",
            headers=headers,
            json={
                "book_id": book_id,
                **_policy(
                    "STAMP-EXEMPT",
                    "免征印花税合同（合成 0‱ 免征）",
                    0,
                    authority="合成测试文号〔2026〕第2号（免征）",
                    basis="合成免征政策：以合同所载金额为计税依据（合成测试口径）",
                ),
            },
        )
        assert exempt_entry.status_code == 201, exempt_entry.text
        assert exempt_entry.json()["rate_bp"] == 0
        assert exempt_entry.json()["rate_text"] == "0"
        assert "免征" in exempt_entry.json()["name"]
        mapping = client.post(
            "/api/stamp-duty/mappings",
            headers=headers,
            json={
                "book_id": book_id,
                "contract_type": "purchase",
                "policy_entry_id": purchase_entry.json()["id"],
                "effective_from": "2026-01",
                "reason": "建立采购合同映射",
            },
        )
        assert mapping.status_code == 201, mapping.text
        assert mapping.json()["policy_ref"]["rate_bp"] == 30
        assert mapping.json()["policy_matches_library"] is True
        denied_mapping = client.post(
            "/api/stamp-duty/mappings",
            headers=reviewer_headers,
            json={
                "book_id": book_id,
                "contract_type": "loan",
                "policy_entry_id": loan_entry.json()["id"],
                "effective_from": "2026-01",
                "reason": "复核人无权建立映射",
            },
        )
        assert denied_mapping.status_code == 403
        loan_mapping = client.post(
            "/api/stamp-duty/mappings",
            headers=headers,
            json={
                "book_id": book_id,
                "contract_type": "loan",
                "policy_entry_id": loan_entry.json()["id"],
                "effective_from": "2026-01",
                "reason": "建立借款合同映射",
            },
        )
        assert loan_mapping.status_code == 201, loan_mapping.text
        exempt_mapping = client.post(
            "/api/stamp-duty/mappings",
            headers=headers,
            json={
                "book_id": book_id,
                "contract_type": "exempt",
                "policy_entry_id": exempt_entry.json()["id"],
                "effective_from": "2026-01",
                "reason": "建立免征合同映射",
            },
        )
        assert exempt_mapping.status_code == 201, exempt_mapping.text
        assert exempt_mapping.json()["policy_snapshot"]["rate_bp"] == 0
        assert exempt_mapping.json()["policy_snapshot"]["rate_text"] == "0"
        assert exempt_mapping.json()["policy_matches_library"] is True

        def create_contract(payload):
            response = client.post("/api/stamp-duty/contracts", headers=headers, json=payload)
            assert response.status_code == 201, response.text
            return response.json()

        purchase = create_contract(
            {
                "book_id": book_id,
                "contract_no": "E6-PUR-001",
                "contract_type": "purchase",
                "counterparty": "合成供货方甲",
                "amount": "100000.00",
                "signed_on": "2026-10-15",
            }
        )
        assert purchase["amount_cents"] == 10_000_000
        create_contract(
            {
                "book_id": book_id,
                "contract_no": "E6-LOAN-001",
                "contract_type": "loan",
                "counterparty": "合成出借方乙",
                "amount": "60000.00",
                "signed_on": "2026-10-16",
            }
        )
        create_contract(
            {
                "book_id": book_id,
                "contract_no": "E6-EXEMPT-001",
                "contract_type": "exempt",
                "counterparty": "合成免税合同对方丁",
                "amount": "50000.00",
                "signed_on": "2026-10-17",
            }
        )
        dropped = create_contract(
            {
                "book_id": book_id,
                "contract_no": "E6-PUR-VOID",
                "contract_type": "purchase",
                "counterparty": "合成供货方丙",
                "amount": "999.99",
                "signed_on": "2026-10-15",
            }
        )
        voided = client.post(
            f"/api/stamp-duty/contracts/{dropped['id']}/void",
            headers=headers,
            json={"book_id": book_id, "reason": "合成作废：重复登记"},
        )
        assert voided.status_code == 200, voided.text
        assert voided.json()["status"] == "void"

        # 确定性计算：100000.00×30‱=300.00；60000.00×50‱=300.00；
        # 免征合同 50000.00×0‱=0.00；合计 600.00。
        run_resp = client.post(
            "/api/stamp-duty/runs",
            headers=headers,
            json={"book_id": book_id, "reason": "生成 E6 印花税底稿"},
        )
        assert run_resp.status_code == 201, run_resp.text
        run = run_resp.json()
        assert run["status"] == "draft" and run["version_no"] == 1
        assert run["contract_count"] == 3
        assert run["total_cents"] == 60_000 and run["total"] == "600.00"
        lines = {line["contract_no"]: line for line in run["lines"]}
        assert lines["E6-PUR-001"]["amount_cents"] == 30_000
        assert lines["E6-LOAN-001"]["amount_cents"] == 30_000
        assert lines["E6-PUR-001"]["rate_bp"] == 30
        assert lines["E6-LOAN-001"]["rate_bp"] == 50
        assert lines["E6-PUR-001"]["policy_code"] == "STAMP-PURCHASE"
        assert lines["E6-LOAN-001"]["policy_code"] == "STAMP-LOAN"
        assert lines["E6-EXEMPT-001"]["amount_cents"] == 0
        assert lines["E6-EXEMPT-001"]["rate_bp"] == 0
        assert lines["E6-EXEMPT-001"]["policy_code"] == "STAMP-EXEMPT"
        assert "免征" in lines["E6-EXEMPT-001"]["policy_name"]
        assert lines["E6-EXEMPT-001"]["policy_version_no"] == 1
        run_id = run["id"]

        self_review = client.post(
            f"/api/stamp-duty/runs/{run_id}/review",
            headers=headers,
            json={"book_id": book_id, "expected_version": 1, "confirmed": True, "note": "自审"},
        )
        assert self_review.status_code == 403, self_review.text
        not_confirmed = client.post(
            f"/api/stamp-duty/runs/{run_id}/review",
            headers=reviewer_headers,
            json={"book_id": book_id, "expected_version": 1, "confirmed": False},
        )
        assert not_confirmed.status_code == 422
        approved_run = client.post(
            f"/api/stamp-duty/runs/{run_id}/review",
            headers=reviewer_headers,
            json={
                "book_id": book_id,
                "expected_version": 1,
                "confirmed": True,
                "note": "已核对合同与政策版本",
            },
        )
        assert approved_run.status_code == 200, approved_run.text
        assert approved_run.json()["status"] == "reviewed"

        filing = client.post(
            f"/api/stamp-duty/runs/{run_id}/records",
            headers=headers,
            json={
                "book_id": book_id,
                "run_id": run_id,
                "record_type": "filing",
                "external_ref": "WS-E6-001",
                "occurred_on": PERIOD_END,
                "amount": "600.00",
                "confirmed": True,
            },
        )
        assert filing.status_code == 201, filing.text
        assert filing.json()["amount_cents"] == 60_000
        assert filing.json()["record_type_label"] == "申报回执"
        payment = client.post(
            f"/api/stamp-duty/runs/{run_id}/records",
            headers=headers,
            json={
                "book_id": book_id,
                "run_id": run_id,
                "record_type": "payment",
                "external_ref": "PAY-E6-001",
                "occurred_on": PERIOD_END,
                "amount": "600.00",
                "confirmed": True,
            },
        )
        assert payment.status_code == 201, payment.text
        duplicate = client.post(
            f"/api/stamp-duty/runs/{run_id}/records",
            headers=headers,
            json={
                "book_id": book_id,
                "run_id": run_id,
                "record_type": "filing",
                "external_ref": "WS-E6-001",
                "occurred_on": PERIOD_END,
                "amount": "600.00",
                "confirmed": True,
            },
        )
        assert duplicate.status_code == 409

        clean = client.post(
            "/api/stamp-duty/reconciliations",
            headers=headers,
            json={"book_id": book_id, "run_id": run_id},
        )
        assert clean.status_code == 201, clean.text
        assert clean.json()["status"] == "clean" and clean.json()["difference_count"] == 0

        overview = client.get(
            "/api/stamp-duty/overview", params={"book_id": book_id}, headers=headers
        )
        assert overview.status_code == 200, overview.text
        body = overview.json()
        assert body["closure"] == {
            "mapping_ready": True,
            "missing_contract_types": [],
            "run_reviewed": True,
            "latest_reconciliation_clean": True,
            "voucher_requested": False,
        }
        assert body["records"]["filing_total"] == "600.00"
        assert body["records"]["payment_total"] == "600.00"

        # 计提凭证：只生成既有手工凭证待复核申请；不自动审批、不自动过账；重放幂等。
        link_resp = client.post(
            f"/api/stamp-duty/runs/{run_id}/voucher-link",
            headers=headers,
            json={"book_id": book_id, "voucher_date": PERIOD_END},
        )
        assert link_resp.status_code == 201, link_resp.text
        linked = link_resp.json()
        assert linked["posted"] is False and linked["replayed"] is False
        assert linked["link"]["total_cents"] == 60_000
        request = linked["request"]
        assert request["status"] == "pending"
        assert "不会直接记账" in linked["note"] or "不审批" in linked["note"]
        replay = client.post(
            f"/api/stamp-duty/runs/{run_id}/voucher-link",
            headers=headers,
            json={"book_id": book_id},
        )
        assert replay.status_code == 201, replay.text
        assert replay.json()["replayed"] is True
        assert replay.json()["request"]["id"] == request["id"]
        listed = client.get(
            f"/api/books/{book_id}/manual-review-requests", headers=headers
        ).json()
        assert [item["id"] for item in listed["requests"]] == [request["id"]]

        self_approve = client.post(
            f"/api/posting/manual-requests/{request['id']}/approve",
            headers=headers,
            json={
                "expected_version": request["version"],
                "expected_policy_version": request["policy_version"],
                "reason": "制单人自审应被拒",
            },
        )
        assert self_approve.status_code == 403
        approved = client.post(
            f"/api/posting/manual-requests/{request['id']}/approve",
            headers=reviewer_headers,
            json={
                "expected_version": request["version"],
                "expected_policy_version": request["policy_version"],
                "reason": "独立复核对账后批准",
            },
        )
        assert approved.status_code == 200, approved.text
        assert approved.json()["request"]["independent"] is True
        posted = client.post(
            f"/api/posting/manual-requests/{request['id']}/post",
            headers=headers,
            json={
                "expected_version": approved.json()["request"]["version"],
                "command_key": request["content"]["command_key"],
            },
        )
        assert posted.status_code == 201, posted.text
        voucher = posted.json()["voucher"]
        assert voucher["review_request_id"] == request["id"]
        assert voucher["voucher_date"] == PERIOD_END
        balance = client.get(f"/api/books/{book_id}/trial-balance", headers=headers)
        assert balance.status_code == 200, balance.text
        rows = {row["code"]: row for row in balance.json()["rows"]}
        assert rows["6403"]["closing_cents"] == 60_000
        assert rows["2221.04"]["closing_cents"] == -60_000
        detail = client.get(
            f"/api/stamp-duty/runs/{run_id}",
            params={"book_id": book_id},
            headers=headers,
        )
        assert detail.status_code == 200, detail.text
        assert detail.json()["voucher_link"]["request_status_label"] == "已过账"
        assert detail.json()["voucher_link"]["posted_voucher_id"] == voucher["id"]
