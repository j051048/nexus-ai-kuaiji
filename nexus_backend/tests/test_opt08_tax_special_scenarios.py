"""OPT08 专项：零税额/免缴边界、错期间与跨账套隔离、更正撤销、部分缴款。

补充 OPT06/OPT08 覆盖审计指出的缺口，全部复用现有税务事实投影
（app.tax_workbench.facts）与既有台账，不新建第二套申报台账、不伪造外部回执。
"""

import pytest

from app.accounting.domain import AccountingError
from app.tax.filings import current_for as current_filings
from app.tax.filings import evidence_for as filing_evidence
from app.tax.filings import record as record_filing
from app.tax_workbench import facts as tax_facts
from test_business import business  # noqa: F401  (pytest fixture re-export)
from test_opt08_tax_external_facts import (
    SURTAX_TEMPLATE,  # noqa: F401
    VAT_TEMPLATE,  # noqa: F401
    _bank_line,
    _confirm_return,
    _generate_return,
    _prepare_template,
    _prepare_vat_confirmed,
    _register_receipt,
    _stage_status,
    _verify_fund,
    _verify_receipt,
    case,  # noqa: F401  (pytest fixture re-export)
    tax,  # noqa: F401  (pytest fixture re-export)
)
from test_tax_workpaper import invoices, row

PERIOD = "2026-10"
BOOK_PERIOD = "2026-10"


def _zero_tax_workpaper(case):
    """仅进项发票：销项为 0 → 应纳税额 0、附加税费 0（免缴/无需缴款场景）。"""
    book_id = case.book["id"]
    case.tax.set_profile(
        case.manager,
        book_id,
        {
            "effective_from": "2026-01",
            "taxpayer_type": "small_scale",
            "vat_rate_bp": 300,
            "surtax_rate_bp": 1200,
            "filing_cycle": "monthly",
            "reason": "小规模纳税人 3% 征收率，附加税按增值税 12% 计提",
        },
    )
    invoices(case, [row("input", 100_000, 3_000)])
    paper = case.tax.generate(case.actor_accountant, book_id, PERIOD, "零税额合成底稿")
    reviewed = case.tax.review(case.manager, book_id, paper["id"], "零税额底稿已核对", 1)
    assert reviewed["status"] == "reviewed"
    assert reviewed["tax"] == "0.00"
    assert reviewed["surtax"] == "0.00"
    return reviewed


def _zero_confirmed_return(case, tax_kind="vat"):
    if not getattr(case, "_opt08_zero_workpaper_ready", False):
        _zero_tax_workpaper(case)
        case._opt08_zero_workpaper_ready = True
    _prepare_template(case, tax_kind)
    draft = _generate_return(case, tax_kind)
    assert draft["total_cents"] == 0
    return _confirm_return(case, draft)


def test_opt08_zero_tax_and_exempt_payment_boundaries(case):
    """零税额/免缴：本地确认不等于申报成功，无需缴款但仍须人工外部登记并核验。"""
    book_id = case.book["id"]
    ret = _zero_confirmed_return(case, "vat")
    assert ret["total_cents"] == 0

    facts = case.workbench.get_facts(case.manager, book_id)
    vat = facts["kinds"]["vat"]
    assert vat["return_total_cents"] == 0
    assert vat["paid_state"] == "not_required"
    assert _stage_status(vat, "payment_registration") == "not_applicable"
    assert _stage_status(vat, "fund_verification") == "not_applicable"
    assert "应纳税额为 0" in vat["stages"]["payment_registration"]["reason"]
    assert "应纳税额为 0" in vat["stages"]["fund_verification"]["reason"]
    assert not any("缴款" in item for item in vat["pending_manual"])
    # 仅本地确认：不得显示为已申报、已缴款。
    assert vat["external_verified"] is False
    assert vat["filing_state"] == "local_confirmed_only"
    assert facts["summary"]["vat_external_verified"] is False
    assert facts["summary"]["external_filing_verified"] is False
    assert "vat" in facts["summary"]["local_confirmed_only_kinds"]

    # 零税额申报仍需人工在外部办理并登记、由独立复核人核验申报回执。
    filing = _register_receipt(case, ret, "filing", "OPT08-ZERO-FILE-1", "0.00")
    verified = _verify_receipt(case, filing)
    vat = verified["facts"]["kinds"]["vat"]
    assert vat["external_verified"] is True
    assert vat["filing_state"] == "external_verified"
    assert vat["paid_state"] == "not_required"
    assert _stage_status(vat, "fund_verification") == "not_applicable"
    assert verified["facts"]["summary"]["vat_external_verified"] is True
    assert verified["facts"]["summary"]["external_filing_verified"] is False

    # 零税额/免缴不得核验非零缴款回执。
    bad_payment = _register_receipt(case, ret, "payment", "OPT08-ZERO-PAY-BAD-1", "0.01")
    with pytest.raises(AccountingError) as error:
        _verify_receipt(case, bad_payment)
    assert error.value.status == 409
    assert "零税额" in error.value.detail
    vat = case.workbench.get_facts(case.manager, book_id)["kinds"]["vat"]
    assert vat["paid_state"] == "not_required"
    assert vat["verified_paid_cents"] == 0

    # 零金额缴款回执可核验，但缴款状态仍为“无需缴款”，阶段不要求资金核验。
    zero_payment = _register_receipt(case, ret, "payment", "OPT08-ZERO-PAY-ZERO-1", "0.00")
    zero_verified = _verify_receipt(case, zero_payment)
    vat = zero_verified["facts"]["kinds"]["vat"]
    assert vat["paid_state"] == "not_required"
    assert vat["registered_paid_cents"] == 0
    assert _stage_status(vat, "payment_registration") == "not_applicable"
    assert _stage_status(vat, "fund_verification") == "not_applicable"

    # 附加税费同样为 0：单独确认与外部核验，不互相替代。
    surtax_ret = _zero_confirmed_return(case, "surtax")
    assert surtax_ret["total_cents"] == 0
    facts = case.workbench.get_facts(case.manager, book_id)
    surtax = facts["kinds"]["surtax"]
    assert surtax["paid_state"] == "not_required"
    assert surtax["external_verified"] is False
    assert _stage_status(surtax, "fund_verification") == "not_applicable"
    assert facts["summary"]["surtax_external_verified"] is False
    surtax_filing = _register_receipt(case, surtax_ret, "filing", "OPT08-ZERO-SUR-FILE-1", "0.00")
    surtax_verified = _verify_receipt(case, surtax_filing)
    facts = surtax_verified["facts"]
    assert facts["kinds"]["surtax"]["external_verified"] is True
    assert facts["kinds"]["vat"]["external_verified"] is True
    assert facts["summary"]["surtax_external_verified"] is True


def test_opt08_wrong_period_and_cross_book_isolation(case):
    """错期间/跨账套：跨期申报、错期流水、跨账套回执与错期投影均被隔离。"""
    book_id = case.book["id"]
    # 跨期生成申报表被拒绝。
    with pytest.raises(AccountingError) as error:
        case.workbench.generate_return(
            case.actor_accountant,
            {
                "book_id": book_id,
                "tax_kind": "vat",
                "period": "2026-11",
                "reason": "跨期生成申报表",
            },
        )
    assert error.value.status == 409
    assert "账套月份一致" in error.value.detail

    ret = _prepare_vat_confirmed(case)

    # 会计期间 2026-11 的投影不得读取 2026-10 的底稿/申报表/回执。
    with case.db.transaction(actor=case.manager) as conn:
        book = dict(conn.execute("SELECT * FROM books WHERE id=?", (book_id,)).fetchone())
        wrong_period = tax_facts.project(conn, book, "2026-11")
        wrong_verified = tax_facts.verified_filing_fact(conn, book_id, "2026-11", "vat")
    wrong_vat = wrong_period["kinds"]["vat"]
    assert wrong_vat["local_confirmed"] is False
    assert wrong_vat["return_id"] is None
    assert wrong_vat["receipts"] == []
    assert wrong_vat["external_state"] == "missing"
    assert wrong_vat["filing_state"] == "not_confirmed"
    assert wrong_vat["paid_state"] == "not_confirmed"
    assert wrong_period["summary"]["vat_external_verified"] is False
    assert wrong_verified["available"] is False

    # 同账套 2026-10 的投影仍正常。
    current = case.workbench.get_facts(case.manager, book_id)
    assert current["kinds"]["vat"]["local_confirmed"] is True
    assert current["kinds"]["vat"]["return_id"] == ret["id"]

    # 缴款回执与缴款资金核验：资金核验必须绑定同账套、同公司、同期间的流水。
    payment = _register_receipt(case, ret, "payment", "OPT08-WRONG-PERIOD-PAY-1", "30.00")
    _verify_receipt(case, payment)

    # 错误账套的银行流水同样不能核验（跨公司/跨账套）。
    line_other = _bank_line(case, "bank-other-book-opt08", -3_000, book=case.other_book)
    with pytest.raises(AccountingError) as error:
        _verify_fund(case, payment, line_other)
    assert error.value.status == 409
    assert "银行流水" in error.value.detail
    vat = case.workbench.get_facts(case.manager, book_id)["kinds"]["vat"]
    assert vat["verified_paid_cents"] == 0
    assert vat["paid_state"] == "paid_unverified"

    # 用另一账套提交本账套申报表的回执：申报表不属于该账套 → 404。
    with pytest.raises(AccountingError) as error:
        case.workbench.register_receipt(
            case.manager,
            {
                "book_id": case.other_book["id"],
                "return_id": ret["id"],
                "receipt_type": "filing",
                "external_ref": "OPT08-CROSS-BOOK-1",
                "occurred_at": "2026-11-05",
                "amount": "30.00",
                "note": "跨账套回执隔离测试",
                "confirmed": True,
            },
        )
    assert error.value.status == 404
    assert "申报表" in error.value.detail

    # 另一账套的事实投影不读取本账套的申报表与回执。
    other = case.workbench.get_facts(case.manager, case.other_book["id"])
    assert other["kinds"]["vat"]["local_confirmed"] is False
    assert other["kinds"]["vat"]["return_id"] is None
    assert other["kinds"]["vat"]["receipts"] == []
    assert other["summary"]["vat_external_verified"] is False

    # 人工申报登记（tax_filings）错期间被拒绝。
    with pytest.raises(AccountingError) as error:
        record_filing(
            case.workbench,
            case.manager,
            {
                "book_id": book_id,
                "period": "2026-11",
                "kind": "vat",
                "status": "filed",
                "external_ref": "OPT08-LEGACY-WRONG-PERIOD",
                "occurred_at": "2026-11-05",
                "amount_cents": 3_000,
            },
        )
    assert error.value.status == 422
    assert "办理期间必须与账套期间一致" in error.value.detail


def test_opt08_legacy_filing_correction_and_void_chain(case):
    """更正/撤销：人工登记链只追加不覆盖，作废后不得再替代，且不替代外部核验。"""
    book_id = case.book["id"]
    _prepare_vat_confirmed(case)

    first = record_filing(
        case.workbench,
        case.manager,
        {
            "book_id": book_id,
            "period": PERIOD,
            "kind": "vat",
            "status": "filed",
            "external_ref": "OPT08-LEGACY-VAT-0001",
            "occurred_at": "2026-11-01",
            "amount_cents": 3_000,
            "evidence_note": "人工登记外部申报结果",
        },
    )
    assert first["entry_kind"] == "registration"
    assert first["current"] is True

    facts = case.workbench.get_facts(case.manager, book_id)["kinds"]["vat"]
    assert _stage_status(facts, "manual_filing") == "done"
    assert "OPT08-LEGACY-VAT-0001" in facts["stages"]["manual_filing"]["evidence"]
    # 仅有本地确认 + 人工登记，不得显示为已申报/已核验。
    assert facts["external_verified"] is False
    assert facts["filing_state"] == "local_confirmed_only"
    assert any(item["type"] == "tax_filing" for item in facts["evidence_sources"])

    corrected = record_filing(
        case.workbench,
        case.manager,
        {
            "book_id": book_id,
            "period": PERIOD,
            "kind": "vat",
            "status": "filed",
            "external_ref": "OPT08-LEGACY-VAT-0002",
            "occurred_at": "2026-11-02",
            "amount_cents": 3_000,
            "entry_kind": "correction",
            "supersedes_id": first["id"],
            "correction_reason": "回执编号录入更正",
        },
    )
    assert corrected["entry_kind"] == "correction"
    assert corrected["supersedes_id"] == first["id"]
    assert corrected["current"] is True

    facts = case.workbench.get_facts(case.manager, book_id)["kinds"]["vat"]
    assert _stage_status(facts, "manual_filing") == "done"
    assert "OPT08-LEGACY-VAT-0002" in facts["stages"]["manual_filing"]["evidence"]
    assert "OPT08-LEGACY-VAT-0001" not in facts["stages"]["manual_filing"]["evidence"]

    with case.db.transaction() as conn:
        current = current_filings(conn, book_id, PERIOD)
        chain = filing_evidence(conn, book_id, PERIOD)
    assert [item["id"] for item in current] == [corrected["id"]]
    assert first["id"] not in {item["id"] for item in current}
    assert {item["id"] for item in chain["history"]} == {first["id"], corrected["id"]}

    # 已更正的旧记录不能再被替代或作废。
    with pytest.raises(AccountingError) as error:
        record_filing(
            case.workbench,
            case.manager,
            {
                "book_id": book_id,
                "period": PERIOD,
                "kind": "vat",
                "status": "filed",
                "external_ref": "OPT08-LEGACY-VAT-0003",
                "occurred_at": "2026-11-03",
                "amount_cents": 3_000,
                "entry_kind": "correction",
                "supersedes_id": first["id"],
                "correction_reason": "基于旧回执再次更正",
            },
        )
    assert error.value.status == 409
    assert "更新版本" in error.value.detail

    voided = record_filing(
        case.workbench,
        case.manager,
        {
            "book_id": book_id,
            "period": PERIOD,
            "kind": "vat",
            "status": "filed",
            "external_ref": "OPT08-LEGACY-VAT-0004",
            "occurred_at": "2026-11-03",
            "amount_cents": 3_000,
            "entry_kind": "void",
            "supersedes_id": corrected["id"],
            "correction_reason": "人工登记有误，撤销申报记录",
        },
    )
    assert voided["entry_kind"] == "void"
    assert voided["current"] is False
    with case.db.transaction() as conn:
        assert current_filings(conn, book_id, PERIOD) == []
        chain = filing_evidence(conn, book_id, PERIOD)
    assert {item["id"] for item in chain["history"]} == {first["id"], corrected["id"], voided["id"]}
    facts = case.workbench.get_facts(case.manager, book_id)["kinds"]["vat"]
    assert _stage_status(facts, "manual_filing") == "pending"
    assert facts["stages"]["manual_filing"]["evidence"] == ""

    # 已作废记录不能再更正或作废。
    with pytest.raises(AccountingError) as error:
        record_filing(
            case.workbench,
            case.manager,
            {
                "book_id": book_id,
                "period": PERIOD,
                "kind": "vat",
                "status": "filed",
                "external_ref": "OPT08-LEGACY-VAT-0005",
                "occurred_at": "2026-11-04",
                "amount_cents": 3_000,
                "entry_kind": "void",
                "supersedes_id": voided["id"],
                "correction_reason": "重复作废测试",
            },
        )
    assert error.value.status == 409
    assert "已作废" in error.value.detail


def test_opt08_external_receipt_revoke_reject_and_reverify(case):
    """外部回执核验的撤销/改判/恢复：只追加，撤销后不得显示已申报。"""
    book_id = case.book["id"]
    ret = _prepare_vat_confirmed(case)

    filing_a = _register_receipt(case, ret, "filing", "OPT08-FILE-A-1", "30.00")
    first = _verify_receipt(case, filing_a, note="申报回执与申报表一致")
    assert first["facts"]["kinds"]["vat"]["external_verified"] is True
    assert first["facts"]["kinds"]["vat"]["filing_state"] == "external_verified"
    assert first["facts"]["summary"]["vat_external_verified"] is True

    # 撤销核验：必须填写原因，撤销后降回“仅本地确认”。
    with pytest.raises(AccountingError) as error:
        _verify_receipt(case, filing_a, decision="revoked", note="")
    assert error.value.status == 422
    revoked = _verify_receipt(case, filing_a, decision="revoked", note="回执编号需重新核对")
    vat = revoked["facts"]["kinds"]["vat"]
    assert vat["external_verified"] is False
    assert vat["external_state"] == "revoked"
    assert vat["filing_state"] == "local_confirmed_only"
    assert revoked["facts"]["summary"]["vat_external_verified"] is False
    assert revoked["verification"]["supersedes_id"] == first["verification"]["id"]

    # 改判为未通过（rejected）：仍不得显示为已申报。
    filing_b = _register_receipt(case, ret, "filing", "OPT08-FILE-B-1", "1.00")
    with pytest.raises(AccountingError) as error:
        _verify_receipt(case, filing_b)
    assert error.value.status == 409
    assert "金额" in error.value.detail
    rejected = _verify_receipt(case, filing_b, decision="rejected", note="回执金额与申报表不符")
    vat = rejected["facts"]["kinds"]["vat"]
    assert vat["external_verified"] is False
    assert vat["external_state"] == "rejected"
    assert vat["filing_state"] == "local_confirmed_only"
    assert vat["external_reason"]
    assert rejected["facts"]["summary"]["vat_external_verified"] is False

    # 已撤销的回执可按原编号重新核验（新记录 supersede 撤销记录）。
    again = _verify_receipt(case, filing_a, note="重新核对无误")
    vat = again["facts"]["kinds"]["vat"]
    assert vat["external_verified"] is True
    assert vat["filing_state"] == "external_verified"
    assert again["verification"]["supersedes_id"] == revoked["verification"]["id"]

    # 同一回执再次核验需先撤销。
    with pytest.raises(AccountingError) as error:
        _verify_receipt(case, filing_a)
    assert error.value.status == 409
    assert "已通过核验" in error.value.detail

    # 大小写不同的重复回执编号：登记可通过字符串校验，但核验时因编号重复被拒。
    duplicate = _register_receipt(case, ret, "filing", "opt08-file-a-1", "30.00")
    with pytest.raises(AccountingError) as error:
        _verify_receipt(case, duplicate)
    assert error.value.status == 409
    assert "回执编号" in error.value.detail or "唯一" in error.value.detail

    # 变更申报表版本后，旧回执核验失效（stale），不得显示已申报。
    new_draft = case.workbench.generate_return(
        case.actor_accountant,
        {"book_id": book_id, "tax_kind": "vat", "reason": "生成新版申报表"},
    )["return"]
    assert new_draft["version_no"] == 2
    _confirm_return(case, new_draft)
    vat = case.workbench.get_facts(case.manager, book_id)["kinds"]["vat"]
    assert vat["external_verified"] is False
    assert vat["external_state"] == "stale"
    assert vat["filing_state"] == "local_confirmed_only"
    assert "重新登记" in vat["external_reason"] or "旧版" in vat["external_reason"]


def test_opt08_partial_payments_and_overpay_guards(case):
    """部分缴款：登记缴款与资金核验两阶段累积，覆盖应纳税额才算完成，超额被拒。"""
    book_id = case.book["id"]
    ret = _prepare_vat_confirmed(case)
    assert ret["total_cents"] == 3_000

    payment_one = _register_receipt(case, ret, "payment", "OPT08-PAY-PART-1", "10.00")
    verified_one = _verify_receipt(case, payment_one, note="首笔缴款回执核对无误")
    vat = verified_one["facts"]["kinds"]["vat"]
    assert vat["paid_state"] == "partial"
    assert vat["registered_paid_cents"] == 1_000
    assert vat["verified_paid_cents"] == 0
    assert _stage_status(vat, "payment_registration") == "pending"
    assert "尚未覆盖应纳税额" in vat["stages"]["payment_registration"]["reason"]
    assert _stage_status(vat, "fund_verification") == "pending"
    assert verified_one["facts"]["summary"]["external_filing_verified"] is False

    # 资金核验只接受与缴款回执金额一致的流水（金额不符被拒）。
    line_wrong = _bank_line(case, "bank-part-wrong", -1_999)
    with pytest.raises(AccountingError) as error:
        _verify_fund(case, payment_one, line_wrong)
    assert error.value.status == 409
    assert "金额" in error.value.detail

    # 首笔资金核验后仍为部分缴款。
    line_one = _bank_line(case, "bank-part-1", -1_000)
    funded_one = _verify_fund(case, payment_one, line_one, note="首笔缴款流水一致")
    vat = funded_one["facts"]["kinds"]["vat"]
    assert vat["paid_state"] == "partial"
    assert vat["verified_paid_cents"] == 1_000
    assert _stage_status(vat, "fund_verification") == "pending"
    assert "尚未覆盖应纳税额" in vat["stages"]["fund_verification"]["reason"]

    # 第二笔缴款回执核验后：已登记覆盖全部，但资金只核验一部分 → paid_unverified。
    payment_two = _register_receipt(case, ret, "payment", "OPT08-PAY-PART-2", "20.00")
    verified_two = _verify_receipt(case, payment_two, note="第二笔缴款回执核对无误")
    vat = verified_two["facts"]["kinds"]["vat"]
    assert vat["paid_state"] == "paid_unverified"
    assert vat["registered_paid_cents"] == 3_000
    assert vat["verified_paid_cents"] == 1_000
    assert _stage_status(vat, "payment_registration") == "done"
    assert _stage_status(vat, "fund_verification") == "pending"

    # 第二笔资金核验后：完全覆盖 → paid_verified。
    line_two = _bank_line(case, "bank-part-2", -2_000)
    funded_two = _verify_fund(case, payment_two, line_two, note="第二笔缴款流水一致")
    vat = funded_two["facts"]["kinds"]["vat"]
    assert vat["paid_state"] == "paid_verified"
    assert vat["verified_paid_cents"] == 3_000
    assert _stage_status(vat, "fund_verification") == "done"
    assert "已核验缴款资金" in vat["stages"]["fund_verification"]["evidence"]
    assert "vat" not in funded_two["facts"]["summary"]["external_verified_kinds"]
    assert not any("缴款" in item for item in vat["pending_manual"])

    # 已覆盖应纳税额后再登记并核验新缴款回执 → 超额，被拒。
    payment_over = _register_receipt(case, ret, "payment", "OPT08-PAY-OVER-1", "5.00")
    with pytest.raises(AccountingError) as error:
        _verify_receipt(case, payment_over)
    assert error.value.status == 409
    assert "缴款回执合计不超过应纳税额" in error.value.detail
    vat = case.workbench.get_facts(case.manager, book_id)["kinds"]["vat"]
    assert vat["paid_state"] == "paid_verified"
    assert vat["registered_paid_cents"] == 3_000
    assert vat["verified_paid_cents"] == 3_000
