"""OPT08：税务外部事实统一投影、独立核验与边界。

覆盖：
* 本地确认申报表不等同于已向税务机关申报；外部申报/缴款事实仅来自人工登记回执
  并经非登记人的独立复核人核验；
* 核验记录只追加（触发器禁止改删），撤销/改判以新行 supersede 旧行；
* 申报表新版本使旧版回执核验失效（stale），需按新版重新登记并核验；
* 缴款回执登记与缴款资金核验分离，资金核验绑定同公司/同账套/同期间、金额一致、
  未排除、未占用且不超应纳税额的银行流水；
* 企业所得税预缴未接入外部核验、印花税仅本地登记，不得冒充已申报。
"""

import pytest

from app.accounting.domain import AccountingError
from app.tax_workbench.service import TaxWorkbenchService
from test_business import business  # noqa: F401  (pytest fixture re-export)
from test_tax_workpaper import invoices, profile, row, tax  # noqa: F401  (pytest fixtures)

PERIOD = "2026-10"
BOOK_PERIOD = "2026-10"

VAT_TEMPLATE = {
    "template_key": "vat-opt08",
    "tax_kind": "vat",
    "name": "增值税申报表（OPT08 合成模板）",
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
    "citation": "合成测试模板，依据内部申报口径文档",
    "reason": "建立 OPT08 合成增值税申报模板",
}

SURTAX_TEMPLATE = {
    "template_key": "surtax-opt08",
    "tax_kind": "surtax",
    "name": "附加税费申报表（OPT08 合成模板）",
    "effective_from": "2026-01",
    "total_line_code": "SUR-TOTAL",
    "lines": [
        {"code": "SUR-TOTAL", "label": "本期附加税费合计", "source": "surtax", "sign": 1},
    ],
    "citation": "合成测试模板，依据内部申报口径文档",
    "reason": "建立 OPT08 合成附加税费申报模板",
}


@pytest.fixture
def case(tax):
    tax.workbench = TaxWorkbenchService(tax.db)
    return tax


def _status(error):
    return error.value.status


def _detail(error):
    return error.value.detail


def _prepare_workpaper(case):
    book_id = case.book["id"]
    case.tax.set_profile(case.manager, book_id, profile())
    invoices(case, [row("output", 100_000, 3_000)])
    paper = case.tax.generate(case.actor_accountant, book_id, PERIOD, "OPT08 合成增值税底稿")
    reviewed = case.tax.review(case.manager, book_id, paper["id"], "OPT08 已核对底稿", 1)
    assert reviewed["status"] == "reviewed"
    assert reviewed["tax"] == "30.00"
    assert reviewed["surtax"] == "3.60"


def _prepare_template(case, tax_kind):
    book_id = case.book["id"]
    wb = case.workbench
    template_def = VAT_TEMPLATE if tax_kind == "vat" else SURTAX_TEMPLATE
    template = wb.create_template(case.manager, {"book_id": book_id, **template_def})["template"]
    wb.create_basis(
        case.manager,
        {
            "book_id": book_id,
            "tax_kind": tax_kind,
            "name": "增值税月报口径" if tax_kind == "vat" else "附加税费月报口径",
            "filing_cycle": "monthly",
            "template_id": template["id"],
            "applicable_from": "2026-01",
            "reason": "OPT08 合成申报口径",
            "policy_entry_ids": [],
        },
    )
    return template


def _generate_return(case, tax_kind):
    draft = case.workbench.generate_return(
        case.actor_accountant,
        {"book_id": case.book["id"], "tax_kind": tax_kind, "reason": "生成申报表草稿"},
    )["return"]
    return draft


def _confirm_return(case, draft, actor=None):
    return case.workbench.confirm_return(
        actor or case.manager,
        draft["id"],
        {
            "book_id": case.book["id"],
            "expected_version": draft["version_no"],
            "confirmed": True,
            "note": "已核对申报表与底稿一致",
        },
    )["return"]


def _register_receipt(case, ret, receipt_type, ref, amount, actor=None, occurred="2026-11-05"):
    return case.workbench.register_receipt(
        actor or case.actor_accountant,
        {
            "book_id": case.book["id"],
            "return_id": ret["id"],
            "receipt_type": receipt_type,
            "external_ref": ref,
            "occurred_at": occurred,
            "amount": amount,
            "note": "人工取得的外部回执，仅用于合成测试",
            "confirmed": True,
        },
    )["receipt"]


def _verify_receipt(
    case, receipt, decision="verified", actor=None, confirmed=True, note="核验无误"
):
    return case.workbench.verify_receipt(
        actor or case.manager,
        {
            "book_id": case.book["id"],
            "receipt_id": receipt["id"],
            "decision": decision,
            "confirmed": confirmed,
            "note": note,
        },
    )


def _bank_line(case, line_id, amount_cents, book=None, status="unmatched", day="06"):
    book = book or case.book
    with case.db.transaction(write=True, actor=case.manager) as conn:
        conn.execute(
            "INSERT INTO bank_statement_lines(id,book_id,period,line_date,description,"
            "amount_cents,status,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (
                line_id,
                book["id"],
                book["period"],
                f"{book['period']}-{day}",
                "合成测试缴款流水",
                amount_cents,
                status,
                case.manager.user_id,
                "2026-11-06T00:00:00+00:00",
            ),
        )
    return line_id


def _verify_fund(
    case, receipt, line_id, decision="verified", actor=None, confirmed=True, note="缴款资金核对一致"
):
    return case.workbench.verify_fund(
        actor or case.manager,
        {
            "book_id": case.book["id"],
            "receipt_id": receipt["id"],
            "bank_line_id": line_id,
            "decision": decision,
            "confirmed": confirmed,
            "note": note,
        },
    )


def _stage_status(fact, key):
    return fact["stages"][key]["status"]


def _verification_rows(case):
    with case.db.transaction() as conn:
        return [
            dict(item)
            for item in conn.execute(
                "SELECT * FROM tax_external_verifications ORDER BY verified_at, id"
            ).fetchall()
        ]


def _audit_actions(case):
    with case.db.transaction() as conn:
        return [
            item["action"]
            for item in conn.execute(
                "SELECT action FROM audit_events WHERE firm_id=? ORDER BY created_at, id",
                (case.manager.firm_id,),
            ).fetchall()
        ]


def _prepare_vat_confirmed(case):
    _prepare_workpaper(case)
    _prepare_template(case, "vat")
    draft = _generate_return(case, "vat")
    assert draft["total_cents"] == 3_000
    ret = _confirm_return(case, draft)
    assert ret["status"] == "confirmed"
    return ret


def test_opt08_local_confirmation_is_not_external_filing(case):
    book_id = case.book["id"]
    ret = _prepare_vat_confirmed(case)
    facts = case.workbench.get_facts(case.manager, book_id)

    assert facts["book_id"] == book_id
    assert facts["period"] == PERIOD
    assert facts["auto_filing"] is False and facts["auto_payment"] is False
    assert facts["boundary"]["local_confirmation_is_not_filing"] is True
    assert facts["boundary"]["no_fabricated_receipts"] is True
    assert facts["boundary"]["verification_records"] == "append_only"
    assert "不等同于已" in facts["boundary"]["statement"]
    assert [item["key"] for item in facts["stages"]] == [
        "calculation",
        "review",
        "local_return",
        "manual_filing",
        "external_receipt",
        "payment_registration",
        "fund_verification",
    ]

    vat = facts["kinds"]["vat"]
    assert vat["supported"] is True
    assert vat["return_id"] == ret["id"]
    assert vat["return_version_no"] == 1
    assert vat["return_status"] == "confirmed"
    assert vat["return_total_cents"] == 3_000
    assert vat["return_fingerprint"] == ret["fingerprint"]
    assert vat["local_confirmed"] is True
    # 本地确认了申报表，但没有外部回执：绝不能显示为已申报/已缴款。
    assert vat["external_verified"] is False
    assert vat["external_state"] == "missing"
    assert vat["filing_state"] == "local_confirmed_only"
    assert "不等同于已申报" in vat["filing_state_label"]
    assert vat["paid_state"] == "unpaid"
    assert vat["registered_paid_cents"] == 0 and vat["verified_paid_cents"] == 0
    assert vat["latest_valid"] == []
    assert vat["receipts"] == []
    for key in ("calculation", "review", "local_return"):
        assert _stage_status(vat, key) == "done"
        assert vat["stages"][key]["evidence"]
    for key in ("manual_filing", "external_receipt", "payment_registration", "fund_verification"):
        assert _stage_status(vat, key) == "pending"
        assert vat["stages"][key]["reason"]
        assert vat["stages"][key]["action"]["kind"] == "open_tax_workbench"
    assert any("税务" in item and "申报" in item for item in vat["pending_manual"])
    assert any("回执" in item for item in vat["pending_manual"])

    summary = facts["summary"]
    assert summary["vat_external_verified"] is False
    assert summary["surtax_external_verified"] is False
    assert summary["external_filing_verified"] is False
    assert summary["local_confirmed_only_kinds"] == ["vat"]
    assert summary["supported_kinds"] == ["vat", "surtax"]
    assert summary["auto_filing"] is False and summary["auto_payment"] is False

    # 未生成的附加税、未接入的企业所得税预缴与仅本地登记的印花税。
    surtax = facts["kinds"]["surtax"]
    assert surtax["return_id"] is None
    assert surtax["local_confirmed"] is False
    assert surtax["external_state"] == "missing"
    assert surtax["filing_state"] == "not_confirmed"
    assert surtax["paid_state"] == "not_confirmed"
    assert _stage_status(surtax, "local_return") == "pending"

    cit = facts["kinds"]["cit"]
    assert cit["supported"] is False
    assert cit["external_verified"] is False
    assert cit["local_confirmed"] is False
    assert cit["filing_state"] == "not_confirmed"
    assert all(stage["status"] == "pending" for stage in cit["stages"].values())

    stamp = facts["kinds"]["stamp_duty"]
    assert stamp["supported"] is False
    assert stamp["external_verified"] is False
    assert stamp["external_state"] == "missing"
    assert stamp["filing_state"] == "not_confirmed"
    assert all(stage["status"] == "pending" for stage in stamp["stages"].values())

    # 不构造任何外部事实记录，也没有改动只读来源。
    assert _verification_rows(case) == []
    with case.db.transaction() as conn:
        assert conn.execute("SELECT COUNT(*) AS n FROM tax_filing_receipts").fetchone()["n"] == 0

    # 权限：无账套访问权的员工不能读取税务事实。
    with pytest.raises(AccountingError) as error:
        case.workbench.get_facts(case.actors["employee"], book_id)
    assert _status(error) in (403, 404)


def test_opt08_receipt_verification_independent_and_append_only(case):
    book_id = case.book["id"]
    ret = _prepare_vat_confirmed(case)
    # 登记人（accountant）登记了外部申报回执；本人不能核验自己登记的回执。
    receipt = _register_receipt(case, ret, "filing", "VAT-FILING-0001", "30.00")
    assert receipt["created_by"] == case.actor_accountant.user_id

    facts = case.workbench.get_facts(case.manager, book_id)
    vat = facts["kinds"]["vat"]
    assert vat["external_state"] == "unverified"
    assert vat["external_verified"] is False
    assert vat["filing_state"] == "local_confirmed_only"
    assert _stage_status(vat, "external_receipt") == "pending"
    assert "尚未" in vat["external_reason"]

    with pytest.raises(AccountingError) as error:
        _verify_receipt(case, receipt, actor=case.actor_accountant)
    assert _status(error) == 403
    assert "登记人不能" in _detail(error)

    with pytest.raises(AccountingError) as error:
        _verify_receipt(case, receipt, confirmed=False)
    assert _status(error) == 422

    with pytest.raises(AccountingError) as error:
        _verify_receipt(case, receipt, actor=case.actors["employee"])
    assert _status(error) in (403, 404)

    result = _verify_receipt(case, receipt, note="已核对电子税务局回执")
    verification = result["verification"]
    assert verification["decision"] == "verified"
    assert verification["target_kind"] == "filing_receipt"
    assert verification["receipt_id"] == receipt["id"]
    assert verification["return_version_no"] == 1
    assert verification["return_fingerprint"] == ret["fingerprint"]
    assert verification["amount_cents"] == 3_000
    assert verification["failed"] == []
    assert all(item["passed"] for item in verification["checks"])
    assert verification["verified_by"] == case.manager.user_id
    assert verification["supersedes_id"] is None

    facts = result["facts"]
    vat = facts["kinds"]["vat"]
    assert vat["external_verified"] is True
    assert vat["external_state"] == "verified"
    assert vat["filing_state"] == "external_verified"
    assert _stage_status(vat, "external_receipt") == "done"
    assert vat["latest_valid"][0]["id"] == verification["id"]
    assert vat["latest_valid"][0]["external_ref"] == "VAT-FILING-0001"
    assert facts["summary"]["vat_external_verified"] is True
    assert facts["summary"]["external_filing_verified"] is False
    assert facts["summary"]["local_confirmed_only_kinds"] == []
    # 申报已核验但缴款尚未登记，仍是 unpaid。
    assert vat["paid_state"] == "unpaid"
    assert "自动" not in vat["external_state_label"]
    assert "人工" in vat["stages"]["manual_filing"]["reason"]

    # 重复核验被拒绝（需先撤销）。
    with pytest.raises(AccountingError) as error:
        _verify_receipt(case, receipt)
    assert _status(error) == 409

    # 核验记录只能追加：数据库触发器禁止修改和删除。
    with pytest.raises(Exception):
        with case.db.transaction(write=True) as conn:
            conn.execute(
                "UPDATE tax_external_verifications SET decision='rejected' WHERE id=?",
                (verification["id"],),
            )
    with pytest.raises(Exception):
        with case.db.transaction(write=True) as conn:
            conn.execute("DELETE FROM tax_external_verifications WHERE id=?", (verification["id"],))
    assert [item["decision"] for item in _verification_rows(case)] == ["verified"]

    # 撤销核验：必须填写原因，生成新行并指向旧行，旧行保留。
    with pytest.raises(AccountingError) as error:
        _verify_receipt(case, receipt, decision="revoked", note="")
    assert _status(error) == 422
    revoked = _verify_receipt(case, receipt, decision="revoked", note="回执编号录入有误，需撤销")
    assert revoked["verification"]["decision"] == "revoked"
    assert revoked["verification"]["supersedes_id"] == verification["id"]
    vat = revoked["facts"]["kinds"]["vat"]
    assert vat["external_verified"] is False
    assert vat["external_state"] == "revoked"
    assert vat["filing_state"] == "local_confirmed_only"
    assert vat["latest_valid"] == []
    assert revoked["facts"]["summary"]["vat_external_verified"] is False
    rows = _verification_rows(case)
    assert [item["decision"] for item in rows] == ["verified", "revoked"]
    assert rows[0]["decision"] == "verified"

    # 撤销后可按正确信息重新核验，新记录指向被撤销记录。
    again = _verify_receipt(case, receipt, note="重新核对无误")
    assert again["verification"]["decision"] == "verified"
    assert again["verification"]["id"] not in (verification["id"], revoked["verification"]["id"])
    assert again["facts"]["kinds"]["vat"]["external_verified"] is True
    assert [item["decision"] for item in _verification_rows(case)] == [
        "verified",
        "revoked",
        "verified",
    ]
    actions = _audit_actions(case)
    assert "tax.receipt.verify" in actions
    assert "tax.receipt.revoke" in actions


def test_opt08_receipt_mismatch_rejection_and_duplicate_refs(case):
    book_id = case.book["id"]
    ret = _prepare_vat_confirmed(case)
    # 金额与申报表不一致的回执不能通过核验，只能记录“核验未通过”。
    wrong = _register_receipt(case, ret, "filing", "VAT-FILING-BAD-1", "29.99")
    with pytest.raises(AccountingError) as error:
        _verify_receipt(case, wrong)
    assert _status(error) == 409
    assert "未通过" in _detail(error)

    rejected = _verify_receipt(case, wrong, decision="rejected", note="回执金额与申报表不一致")
    assert rejected["verification"]["decision"] == "rejected"
    assert rejected["verification"]["failed"]
    assert any(item["code"] == "amount" for item in rejected["verification"]["failed"])
    vat = rejected["facts"]["kinds"]["vat"]
    assert vat["external_verified"] is False
    assert vat["external_state"] == "rejected"
    assert rejected["facts"]["summary"]["vat_external_verified"] is False

    with pytest.raises(AccountingError) as error:
        _verify_receipt(case, wrong, decision="rejected")
    assert _status(error) == 409
    with pytest.raises(AccountingError) as error:
        _verify_receipt(case, wrong, decision="revoked", note="无法撤销")
    assert _status(error) == 409

    # 同一申报表同类型同编号回执不得重复登记。
    _register_receipt(case, ret, "filing", "VAT-FILING-0002", "30.00")
    with pytest.raises(AccountingError) as error:
        _register_receipt(case, ret, "filing", "VAT-FILING-0002", "30.00", actor=case.manager)
    assert _status(error) == 409

    # 申报回执与缴款回执编号相同不冲突（类型不同）。
    payment = _register_receipt(case, ret, "payment", "VAT-FILING-0002", "30.00")
    assert payment["receipt_type"] == "payment"
    assert len(case.workbench.get_facts(case.manager, book_id)["kinds"]["vat"]["receipts"]) == 3


def test_opt08_old_return_version_invalidates_verified_receipt(case):
    book_id = case.book["id"]
    ret = _prepare_vat_confirmed(case)
    receipt = _register_receipt(case, ret, "filing", "VAT-FILING-V1", "30.00")
    verified = _verify_receipt(case, receipt)
    assert verified["facts"]["kinds"]["vat"]["external_verified"] is True

    # 重新生成申报表 v2（草稿）：旧版回执核验立刻失效，不得沿用。
    draft2 = _generate_return(case, "vat")
    assert draft2["version_no"] == 2
    facts = case.workbench.get_facts(case.manager, book_id)
    vat = facts["kinds"]["vat"]
    assert vat["return_version_no"] == 2
    assert vat["return_status"] == "draft"
    assert vat["external_verified"] is False
    assert vat["external_state"] == "stale"
    assert vat["filing_state"] == "not_confirmed"
    assert vat["latest_valid"] == []
    assert facts["summary"]["vat_external_verified"] is False
    assert "旧版" in vat["external_reason"]

    with pytest.raises(AccountingError) as error:
        _verify_receipt(case, receipt)
    assert _status(error) == 409
    assert "旧版申报表" in _detail(error)

    # 新版确认后，旧版回执仍需按新版重新登记并核验。
    ret2 = _confirm_return(case, draft2)
    facts = case.workbench.get_facts(case.manager, book_id)
    vat = facts["kinds"]["vat"]
    assert vat["return_version_no"] == 2
    assert vat["local_confirmed"] is True
    assert vat["external_state"] == "stale"
    assert vat["external_verified"] is False
    assert vat["filing_state"] == "local_confirmed_only"

    new_receipt = _register_receipt(case, ret2, "filing", "VAT-FILING-V2", "30.00")
    verified2 = _verify_receipt(case, new_receipt)
    assert verified2["verification"]["return_version_no"] == 2
    assert verified2["verification"]["return_fingerprint"] == ret2["fingerprint"]
    vat = verified2["facts"]["kinds"]["vat"]
    assert vat["external_verified"] is True
    assert vat["external_state"] == "verified"
    assert vat["filing_state"] == "external_verified"
    assert vat["latest_valid"][0]["return_version_no"] == 2
    assert verified2["facts"]["summary"]["vat_external_verified"] is True
    # 旧版核验记录仍保留，不得删除或修改。
    rows = _verification_rows(case)
    assert len(rows) == 2
    assert {item["receipt_id"] for item in rows} == {receipt["id"], new_receipt["id"]}
    assert all(item["decision"] == "verified" for item in rows)


def test_opt08_payment_registration_and_fund_verification(case):
    book_id = case.book["id"]
    ret = _prepare_vat_confirmed(case)
    payment = _register_receipt(case, ret, "payment", "VAT-PAY-0001", "30.00")

    facts = case.workbench.get_facts(case.manager, book_id)
    vat = facts["kinds"]["vat"]
    assert vat["paid_state"] == "unpaid"
    assert _stage_status(vat, "payment_registration") == "pending"
    assert vat["registered_paid_cents"] == 0  # 缴款回执尚未核验，不计入已登记缴款

    # 缴款回执尚未核验时，不能核验缴款资金。
    line_ok = _bank_line(case, "bank-ok-1", -3_000)
    with pytest.raises(AccountingError) as error:
        _verify_fund(case, payment, line_ok)
    assert _status(error) == 409
    assert "缴款回执" in _detail(error)

    # 缴款回执经独立复核人核验后，只是“已登记未核验资金”。
    paid_receipt = _verify_receipt(case, payment)
    assert paid_receipt["verification"]["target_kind"] == "payment_receipt"
    vat = paid_receipt["facts"]["kinds"]["vat"]
    assert vat["paid_state"] == "paid_unverified"
    assert vat["registered_paid_cents"] == 3_000
    assert vat["verified_paid_cents"] == 0
    assert _stage_status(vat, "payment_registration") == "done"
    assert _stage_status(vat, "fund_verification") == "pending"
    assert paid_receipt["facts"]["summary"]["vat_external_verified"] is False

    # 资金核验：排除/跨公司/金额不符的流水都不能通过。
    line_excluded = _bank_line(case, "bank-excluded-1", -3_000, status="excluded")
    with pytest.raises(AccountingError) as error:
        _verify_fund(case, payment, line_excluded)
    assert _status(error) == 409
    assert "排除" in _detail(error)

    line_other = _bank_line(case, "bank-other-1", -3_000, book=case.other_book)
    with pytest.raises(AccountingError) as error:
        _verify_fund(case, payment, line_other)
    assert _status(error) == 409

    line_wrong = _bank_line(case, "bank-wrong-1", -1_000)
    with pytest.raises(AccountingError) as error:
        _verify_fund(case, payment, line_wrong)
    assert _status(error) == 409
    assert "金额" in _detail(error)

    # 申报回执不能用于资金核验；同人（回执登记人）不能核验。
    filing = _register_receipt(case, ret, "filing", "VAT-FILING-PAY-1", "30.00")
    with pytest.raises(AccountingError) as error:
        _verify_fund(case, filing, line_ok)
    assert _status(error) == 422
    own = _register_receipt(case, ret, "payment", "VAT-PAY-OWN-1", "0.00", actor=case.manager)
    with pytest.raises(AccountingError) as error:
        _verify_receipt(case, own, actor=case.manager)
    assert _status(error) == 403

    verified = _verify_fund(case, payment, line_ok, note="银行回单与缴款回执一致")
    fund_verification = verified["verification"]
    assert fund_verification["decision"] == "verified"
    assert fund_verification["target_kind"] == "payment_fund"
    assert fund_verification["bank_line_id"] == line_ok
    assert fund_verification["amount_cents"] == 3_000
    assert fund_verification["return_version_no"] == 1
    vat = verified["facts"]["kinds"]["vat"]
    assert vat["paid_state"] == "paid_verified"
    assert vat["verified_paid_cents"] == 3_000
    assert _stage_status(vat, "fund_verification") == "done"
    assert "已核验缴款资金" in vat["stages"]["fund_verification"]["evidence"]
    assert any("回执" in item or "申报" in item for item in vat["pending_manual"])

    # 已核验资金再次核验需先撤销；撤销后降回 paid_unverified。
    with pytest.raises(AccountingError) as error:
        _verify_fund(case, payment, line_ok)
    assert _status(error) == 409
    with pytest.raises(AccountingError) as error:
        _verify_fund(case, payment, line_ok, decision="revoked", note="")
    assert _status(error) == 422
    revoked = _verify_fund(case, payment, line_ok, decision="revoked", note="流水归属需重新核对")
    assert revoked["verification"]["decision"] == "revoked"
    assert revoked["verification"]["supersedes_id"] == fund_verification["id"]
    vat = revoked["facts"]["kinds"]["vat"]
    assert vat["paid_state"] == "paid_unverified"
    assert vat["verified_paid_cents"] == 0
    assert _stage_status(vat, "fund_verification") == "pending"

    again = _verify_fund(case, payment, line_ok, note="重新核对一致")
    assert again["facts"]["kinds"]["vat"]["paid_state"] == "paid_verified"
    assert again["facts"]["kinds"]["vat"]["verified_paid_cents"] == 3_000
    assert "tax.fund.verify" in _audit_actions(case)
    assert "tax.fund.revoke" in _audit_actions(case)


def test_opt08_surtax_verified_and_partial_payments(case):
    book_id = case.book["id"]
    vat_ret = _prepare_vat_confirmed(case)
    _prepare_template(case, "surtax")
    surtax_draft = _generate_return(case, "surtax")
    assert surtax_draft["total_cents"] == 360
    surtax_ret = _confirm_return(case, surtax_draft)

    # 附加税缴款回执核验（金额 3.60）。
    surtax_payment = _register_receipt(case, surtax_ret, "payment", "SURTAX-PAY-0001", "3.60")
    _verify_receipt(case, surtax_payment)
    line_surtax = _bank_line(case, "bank-surtax-1", -360)
    funded_surtax = _verify_fund(case, surtax_payment, line_surtax)
    assert funded_surtax["facts"]["kinds"]["surtax"]["paid_state"] == "paid_verified"

    # 附加税外部申报回执核验后，只有“增值税+附加税”都核验才算外部申报完整。
    surtax_filing = _register_receipt(case, surtax_ret, "filing", "SURTAX-FILING-0001", "3.60")
    verified_surtax = _verify_receipt(case, surtax_filing)
    summary = verified_surtax["facts"]["summary"]
    assert summary["surtax_external_verified"] is True
    assert summary["vat_external_verified"] is False
    assert summary["external_filing_verified"] is False
    assert summary["external_verified_kinds"] == ["surtax"]

    vat_filing = _register_receipt(case, vat_ret, "filing", "VAT-FILING-0001", "30.00")
    verified_vat = _verify_receipt(case, vat_filing)
    summary = verified_vat["facts"]["summary"]
    assert summary["vat_external_verified"] is True
    assert summary["surtax_external_verified"] is True
    assert summary["external_filing_verified"] is True
    assert summary["external_verified_kinds"] == ["vat", "surtax"]
    assert summary["local_confirmed_only_kinds"] == []
    # 外部申报已核验，但增值税缴款尚未登记/核验，仍待人工办理缴款环节。
    assert "vat" in summary["pending_manual_kinds"]

    # 增值税分次缴款：核验一张缴款回执时只能 partial，两张合计覆盖才是 paid_unverified。
    pay1 = _register_receipt(case, vat_ret, "payment", "VAT-PAY-P1", "10.00")
    pay2 = _register_receipt(case, vat_ret, "payment", "VAT-PAY-P2", "20.00")
    _verify_receipt(case, pay1)
    partial = case.workbench.get_facts(case.manager, book_id)
    vat = partial["kinds"]["vat"]
    assert vat["paid_state"] == "partial"
    assert vat["registered_paid_cents"] == 1_000
    assert _stage_status(vat, "payment_registration") == "pending"
    assert "尚未覆盖" in vat["stages"]["payment_registration"]["reason"]

    # 超过应纳税额的缴款回执不能通过核验。
    extra = _register_receipt(case, vat_ret, "payment", "VAT-PAY-EXTRA", "5.00")
    with pytest.raises(AccountingError) as error:
        _verify_receipt(case, extra)
    assert _status(error) == 409
    assert "未通过" in _detail(error)

    covered = _verify_receipt(case, pay2)
    vat = covered["facts"]["kinds"]["vat"]
    assert vat["paid_state"] == "paid_unverified"
    assert vat["registered_paid_cents"] == 3_000
    assert _stage_status(vat, "payment_registration") == "done"

    # 资金核验合计不得超过应纳税额：第一张 10.00 核验后，第二张用 20.00 流水核验成功。
    line1 = _bank_line(case, "bank-part-1", -1_000)
    line2 = _bank_line(case, "bank-part-2", -2_000)
    funded1 = _verify_fund(case, pay1, line1)
    vat = funded1["facts"]["kinds"]["vat"]
    assert vat["paid_state"] == "paid_unverified"
    assert vat["verified_paid_cents"] == 1_000
    assert _stage_status(vat, "fund_verification") == "pending"
    assert "尚未覆盖" in vat["stages"]["fund_verification"]["reason"]
    funded2 = _verify_fund(case, pay2, line2)
    vat = funded2["facts"]["kinds"]["vat"]
    assert vat["paid_state"] == "paid_verified"
    assert vat["verified_paid_cents"] == 3_000
    assert _stage_status(vat, "fund_verification") == "done"
