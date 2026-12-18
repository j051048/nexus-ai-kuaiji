"""FIX04：缴款资金核验必须遵循银行流水真实收支方向。

覆盖：
* 支出方向（负数）缴税流水可按回执金额核验为已缴；收入方向（正数）同额流水不
  得作为缴税证据，任何路径都不取绝对值猜测方向；
* 先成功/先失败两种执行顺序互不污染；失败不写核验记录，不靠“已占用”兜底；
* 分笔缴款中收入方向流水不能抵充；零金额、排除、错账套/错期间继续拒绝；
* 写回元数据方向/符号/金额与流水冲突时拒绝并提示人工核对，修正后可按真实
  支出方向核验；
* 历史上已写入的错误“核验通过”行保持原样不可改删，但读侧隔离，不驱动已缴款
  与月结/驾驶舱口径；撤销后可按正确方向重新核验；
* 从差异直达原流水核对接口只读、权限/归属校验完整，并返回逐行方向与差额；
* 四税支持边界：增值税、附加税可按方向核验；企业所得税预缴、印花税仍未接入
  资金核验，不得显示为已缴。
"""

import hashlib

import pytest

from app.accounting.domain import AccountingError
from app.accounting.models import BookCreate
from app.accounting.service import AccountingService
from app.business.service import BusinessService
from app.cases.service import CaseService
from app.monthly.workbench import MonthlyWorkbenchService
from test_business import business  # noqa: F401  (pytest fixture re-export)
from test_opt08_tax_external_facts import (  # noqa: F401
    case,
    tax,
    _bank_line,
    _confirm_return,
    _generate_return,
    _prepare_template,
    _prepare_vat_confirmed,
    _prepare_workpaper,
    _register_receipt,
    _status,
    _detail,
    _verification_rows,
    _verify_fund,
    _verify_receipt,
)
from test_tax_workpaper import invoices, profile, row  # noqa: F401


def _payment_fund_rows(case):
    return [item for item in _verification_rows(case) if item["target_kind"] == "payment_fund"]


def _cockpit_tax_node(case):
    business_service = BusinessService(case.db)
    service = MonthlyWorkbenchService(
        case.db,
        AccountingService(case.db),
        business_service,
        CaseService(case.db, business_service),
    )
    result = service.cockpit(case.manager, case.book["period"])
    item = next(it for it in result["items"] if it["book_id"] == case.book["id"])
    return next(node for node in item["nodes"] if node["key"] == "tax")


def _insert_bank_file_and_meta(case, line_id, *, direction, signed_cents, amount_cents, uid):
    book = case.book
    now = "2026-11-06T00:00:00+00:00"
    file_id = f"fix04-bank-file-{uid}"
    sha = hashlib.sha256(file_id.encode()).hexdigest()
    with case.db.transaction(write=True, actor=case.manager) as conn:
        conn.execute(
            "INSERT INTO writeoff_bank_files(id,firm_id,company_id,book_id,bank,kind,"
            "filename,sha256,idempotency_key,reason,created_by,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                file_id,
                case.manager.firm_id,
                book["company_id"],
                book["id"],
                "icbc",
                "bank_statement",
                f"{file_id}.csv",
                sha,
                file_id,
                "FIX04 合成方向测试",
                case.manager.user_id,
                now,
            ),
        )
        conn.execute(
            "INSERT INTO writeoff_statement_meta(line_id,firm_id,company_id,book_id,bank,"
            "our_name,our_account,serial_no,trade_date,direction,amount_cents,signed_cents,"
            "external_key,source_file_id,source_row,created_by,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                line_id,
                case.manager.firm_id,
                book["company_id"],
                book["id"],
                "icbc",
                "合成测试企业",
                "6222000000000001",
                f"SN-{line_id}",
                f"{book['period']}-06",
                direction,
                amount_cents,
                signed_cents,
                f"fix04-meta-{uid}",
                file_id,
                1,
                case.manager.user_id,
                now,
            ),
        )


def _update_meta(case, line_id, *, direction, signed_cents, amount_cents):
    with case.db.transaction(write=True, actor=case.manager) as conn:
        conn.execute(
            "UPDATE writeoff_statement_meta SET direction=?,signed_cents=?,amount_cents=? "
            "WHERE line_id=?",
            (direction, signed_cents, amount_cents, line_id),
        )


def _legacy_insert_verified_fund(case, ret, payment, line_id, *, row_id, amount_cents=3_000):
    with case.db.transaction(write=True, actor=case.manager) as conn:
        conn.execute(
            "INSERT INTO tax_external_verifications(id,firm_id,company_id,book_id,period,"
            "target_kind,return_id,receipt_id,receipt_type,bank_line_id,return_version_no,"
            "return_fingerprint,receipt_amount_cents,amount_cents,return_total_cents,"
            "decision,checks_json,failed_json,note,supersedes_id,verified_by,verified_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                row_id,
                case.manager.firm_id,
                case.book["company_id"],
                case.book["id"],
                case.book["period"],
                "payment_fund",
                ret["id"],
                payment["id"],
                "payment",
                line_id,
                int(ret["version_no"]),
                ret["fingerprint"],
                amount_cents,
                amount_cents,
                int(ret["total_cents"]),
                "verified",
                "[]",
                "[]",
                "历史错误核验行（用于隔离测试）",
                None,
                case.manager.user_id,
                "2026-11-06T00:00:00+00:00",
            ),
        )


def _confirmed_payment(case):
    ret = _prepare_vat_confirmed(case)
    payment = _register_receipt(case, ret, "payment", "FIX04-VAT-PAY-1", "30.00")
    _verify_receipt(case, payment)
    return ret, payment


def test_fix04_outflow_line_can_be_verified(case):
    ret, payment = _confirmed_payment(case)
    line = _bank_line(case, "fix04-out-3000", -3_000)
    result = _verify_fund(case, payment, line, note="支出方向缴税流水与回执一致")
    verification = result["verification"]
    assert verification["decision"] == "verified"
    assert verification["target_kind"] == "payment_fund"
    assert verification["amount_cents"] == 3_000
    assert verification["bank_line_id"] == line
    vat = result["facts"]["kinds"]["vat"]
    assert vat["paid_state"] == "paid_verified"
    assert vat["verified_paid_cents"] == 3_000
    rows = _payment_fund_rows(case)
    assert len(rows) == 1
    # 余额约束 amount_cents>=0 存回执金额量级，方向由流水与流水绑定表达。
    assert rows[0]["amount_cents"] == 3_000
    assert rows[0]["bank_line_id"] == line


def test_fix04_inflow_line_cannot_be_verified_then_outflow_works(case):
    ret, payment = _confirmed_payment(case)
    inflow = _bank_line(case, "fix04-in-3000", 3_000)
    with pytest.raises(AccountingError) as error:
        _verify_fund(case, payment, inflow)
    assert _status(error) == 409
    detail = _detail(error)
    assert "收入方向" in detail
    assert "不能作为缴款资金证据" in detail
    assert "占用" not in detail  # 不是靠已占用兜底
    assert _payment_fund_rows(case) == []

    facts = case.workbench.get_facts(case.manager, case.book["id"])
    vat = facts["kinds"]["vat"]
    assert vat["paid_state"] == "paid_unverified"
    assert vat["verified_paid_cents"] == 0
    assert _cockpit_tax_node(case)["counts"]["vat_paid_state"] == "paid_unverified"

    # 先失败后成功：失败尝试不留下占用，真实支出流水仍可按回执核验。
    outflow = _bank_line(case, "fix04-out-after-fail", -3_000)
    ok = _verify_fund(case, payment, outflow, note="改用支出方向原流水核对")
    assert ok["facts"]["kinds"]["vat"]["paid_state"] == "paid_verified"
    assert ok["facts"]["kinds"]["vat"]["verified_paid_cents"] == 3_000
    assert _cockpit_tax_node(case)["counts"]["vat_paid_state"] == "paid_verified"
    rows = _payment_fund_rows(case)
    assert len(rows) == 1
    assert rows[0]["bank_line_id"] == outflow


def test_fix04_partial_payments_reject_inflow_and_accept_outflow(case):
    ret = _prepare_vat_confirmed(case)
    pay1 = _register_receipt(case, ret, "payment", "FIX04-PART-P1", "10.00")
    pay2 = _register_receipt(case, ret, "payment", "FIX04-PART-P2", "20.00")
    _verify_receipt(case, pay1)
    _verify_receipt(case, pay2)

    plus1 = _bank_line(case, "fix04-part-plus-1", 1_000)
    plus2 = _bank_line(case, "fix04-part-plus-2", 2_000)
    for payment, line in ((pay1, plus1), (pay2, plus2)):
        with pytest.raises(AccountingError) as error:
            _verify_fund(case, payment, line)
        assert _status(error) == 409
        assert "收入方向" in _detail(error)
    assert _payment_fund_rows(case) == []
    facts = case.workbench.get_facts(case.manager, case.book["id"])
    assert facts["kinds"]["vat"]["paid_state"] == "paid_unverified"
    assert facts["kinds"]["vat"]["verified_paid_cents"] == 0

    # 同额负数流水不能与正数流水“相互抵消”后仍被接受：+1000/-1000 不产生已缴。
    mixed = _bank_line(case, "fix04-part-mixed", -1_000)
    with pytest.raises(AccountingError) as error:
        _verify_fund(case, pay1, plus1)
    assert "收入方向" in _detail(error)
    assert _verify_fund(case, pay1, mixed)["facts"]["kinds"]["vat"]["verified_paid_cents"] == 1_000
    # 两张回执均已核验登记（合计已覆盖），但资金只核验一部分：不得为 paid_verified。
    vat_before = case.workbench.get_facts(case.manager, case.book["id"])["kinds"]["vat"]
    assert vat_before["paid_state"] == "paid_unverified"
    assert vat_before["verified_paid_cents"] == 1_000

    minus2 = _bank_line(case, "fix04-part-minus-2", -2_000)
    funded = _verify_fund(case, pay2, minus2)
    vat = funded["facts"]["kinds"]["vat"]
    assert vat["paid_state"] == "paid_verified"
    assert vat["verified_paid_cents"] == 3_000
    assert len(_payment_fund_rows(case)) == 2


def test_fix04_zero_excluded_cross_book_and_wrong_period_lines_rejected(case):
    ret, payment = _confirmed_payment(case)
    zero = _bank_line(case, "fix04-zero", 0)
    with pytest.raises(AccountingError) as error:
        _verify_fund(case, payment, zero)
    assert _status(error) == 409
    assert "金额为 0" in _detail(error)

    excluded = _bank_line(case, "fix04-excluded-out", -3_000, status="excluded")
    with pytest.raises(AccountingError) as error:
        _verify_fund(case, payment, excluded)
    assert _status(error) == 409
    assert "排除" in _detail(error)

    other_book = _bank_line(case, "fix04-other-book-out", -3_000, book=case.other_book)
    with pytest.raises(AccountingError) as error:
        _verify_fund(case, payment, other_book)
    assert _status(error) == 409
    assert "银行流水" in _detail(error)

    # 库内触发器已禁止把 2026-11 流水写入 2026-10 账套；用同一公司的下期账套
    # 验证“错期间/错账套”仍被拒绝，不得跨期核验。
    next_book = case.ledger.create_book(
        case.manager,
        BookCreate(
            name="下期缴款核对账套",
            period="2026-11",
            company_id=case.book["company_id"],
        ),
    )
    _bank_line(case, "fix04-next-period-out", -3_000, book=next_book)
    with pytest.raises(AccountingError) as error:
        _verify_fund(case, payment, "fix04-next-period-out")
    assert _status(error) == 409
    assert "银行流水" in _detail(error)

    assert _payment_fund_rows(case) == []
    vat = case.workbench.get_facts(case.manager, case.book["id"])["kinds"]["vat"]
    assert vat["paid_state"] == "paid_unverified"
    assert vat["verified_paid_cents"] == 0


def test_fix04_writeoff_meta_direction_conflict_rejected_then_corrected(case):
    ret, payment = _confirmed_payment(case)
    line = _bank_line(case, "fix04-meta-out", -3_000)
    _insert_bank_file_and_meta(
        case,
        line,
        direction="in",
        signed_cents=-3_000,
        amount_cents=3_000,
        uid="a",
    )
    with pytest.raises(AccountingError) as error:
        _verify_fund(case, payment, line)
    assert _status(error) == 409
    assert "写回元数据" in _detail(error)
    assert _payment_fund_rows(case) == []

    _update_meta(case, line, direction="out", signed_cents=3_000, amount_cents=3_000)
    with pytest.raises(AccountingError) as error:
        _verify_fund(case, payment, line)
    assert _status(error) == 409
    assert "写回元数据" in _detail(error)

    _update_meta(case, line, direction="out", signed_cents=-3_000, amount_cents=2_500)
    with pytest.raises(AccountingError) as error:
        _verify_fund(case, payment, line)
    assert _status(error) == 409
    assert "写回元数据" in _detail(error)
    assert _payment_fund_rows(case) == []

    _update_meta(case, line, direction="out", signed_cents=-3_000, amount_cents=3_000)
    ok = _verify_fund(case, payment, line, note="修正写回元数据后按支出方向核对")
    assert ok["facts"]["kinds"]["vat"]["paid_state"] == "paid_verified"
    assert ok["verification"]["bank_line_id"] == line


def test_fix04_legacy_wrong_verified_row_preserved_but_isolated(case):
    ret, payment = _confirmed_payment(case)
    inflow = _bank_line(case, "fix04-legacy-in", 3_000)
    _legacy_insert_verified_fund(case, ret, payment, inflow, row_id="fix04-legacy-verified")
    # 历史错误行原样保留且不可改删。
    rows = _payment_fund_rows(case)
    assert [item["id"] for item in rows] == ["fix04-legacy-verified"]
    assert rows[0]["decision"] == "verified"

    facts = case.workbench.get_facts(case.manager, case.book["id"])
    vat = facts["kinds"]["vat"]
    assert vat["paid_state"] == "paid_unverified"
    assert vat["verified_paid_cents"] == 0
    assert _cockpit_tax_node(case)["counts"]["vat_paid_state"] == "paid_unverified"

    # 不允许用“再插一行撤销”篡改历史，必须按追加语义新行 supersede 旧行。
    with case.db.transaction(write=True, actor=case.manager) as conn:
        with pytest.raises(Exception):
            conn.execute(
                "UPDATE tax_external_verifications SET decision='revoked' WHERE id=?",
                ("fix04-legacy-verified",),
            )
    with case.db.transaction(write=True, actor=case.manager) as conn:
        with pytest.raises(Exception):
            conn.execute(
                "DELETE FROM tax_external_verifications WHERE id=?",
                ("fix04-legacy-verified",),
            )

    # 历史 verified 行仍占据“该回执已核验”的结论：需先按追加语义撤销，不能直接
    # 再核验；撤销不删除/不改写旧行，而是新增 revoked 行指向旧行。
    outflow = _bank_line(case, "fix04-legacy-out", -3_000)
    with pytest.raises(AccountingError) as error:
        _verify_fund(case, payment, outflow)
    assert _status(error) == 409
    assert "先撤销" in _detail(error)
    revoked = _verify_fund(
        case, payment, inflow, decision="revoked", note="历史方向错误核验，撤销后重核"
    )
    assert revoked["verification"]["decision"] == "revoked"
    assert revoked["verification"]["supersedes_id"] == "fix04-legacy-verified"
    assert revoked["verification"]["bank_line_id"] == inflow
    facts = revoked["facts"]["kinds"]["vat"]
    assert facts["paid_state"] == "paid_unverified"
    assert facts["verified_paid_cents"] == 0
    rows = _payment_fund_rows(case)
    assert [item["id"] for item in rows] == [
        "fix04-legacy-verified",
        revoked["verification"]["id"],
    ]
    assert rows[0]["decision"] == "verified"  # 历史行原样保留

    # 撤销后可按真实支出方向重新核验，历史错误行仍保留在追加台账中。
    again = _verify_fund(case, payment, outflow, note="按支出方向重新核验一致")
    assert again["verification"]["decision"] == "verified"
    assert again["verification"]["bank_line_id"] == outflow
    vat = again["facts"]["kinds"]["vat"]
    assert vat["paid_state"] == "paid_verified"
    assert vat["verified_paid_cents"] == 3_000
    assert [item["decision"] for item in _payment_fund_rows(case)] == [
        "verified",
        "revoked",
        "verified",
    ]


def test_fix04_fund_source_lines_readonly_direction_and_difference(case):
    ret, payment = _confirmed_payment(case)
    inflow = _bank_line(case, "fix04-src-in", 3_000, day="05")
    outflow = _bank_line(case, "fix04-src-out", -3_000, day="06")
    partial = _bank_line(case, "fix04-src-part", -2_000, day="07")
    excluded = _bank_line(case, "fix04-src-excluded", -3_000, status="excluded", day="08")
    # 其他账套流水不属于本账套本期，不应出现在清单。
    _bank_line(case, "fix04-src-other", -3_000, book=case.other_book)

    result = case.workbench.fund_source_lines(case.manager, case.book["id"], payment["id"])
    assert result["book_id"] == case.book["id"]
    assert result["period"] == case.book["period"]
    assert result["receipt_id"] == payment["id"]
    assert result["receipt_amount_cents"] == 3_000
    by_id = {item["id"]: item for item in result["lines"]}
    assert set(by_id) == {inflow, outflow, partial, excluded}

    assert by_id[inflow]["direction"] == "in"
    assert by_id[inflow]["direction_ok"] is False
    assert by_id[inflow]["difference_cents"] == 0
    assert by_id[inflow]["matches_receipt"] is False
    assert by_id[inflow]["usable"] is False
    assert "收入" in by_id[inflow]["direction_label"]

    assert by_id[outflow]["direction"] == "out"
    assert by_id[outflow]["direction_ok"] is True
    assert by_id[outflow]["amount_cents"] == -3_000
    assert by_id[outflow]["amount"] == "-30.00"
    assert by_id[outflow]["absolute_amount_cents"] == 3_000
    assert by_id[outflow]["difference_cents"] == 0
    assert by_id[outflow]["matches_receipt"] is True
    assert by_id[outflow]["usable"] is True

    assert by_id[partial]["difference_cents"] == -1_000
    assert by_id[partial]["matches_receipt"] is False
    assert by_id[excluded]["status"] == "excluded"
    assert by_id[excluded]["matches_receipt"] is False
    assert result["matched_count"] == 1
    assert result["line_count"] == 4

    # 只读：不创建核验记录、不改流水与账套。
    assert _payment_fund_rows(case) == []
    with case.db.transaction() as conn:
        assert (
            conn.execute(
                "SELECT status FROM bank_statement_lines WHERE id=?", (inflow,)
            ).fetchone()["status"]
            == "unmatched"
        )

    # 核验支出流水后，同一行显示为已由本回执占用但仍可用于本回执复核。
    _verify_fund(case, payment, outflow)
    after = case.workbench.fund_source_lines(case.manager, case.book["id"], payment["id"])
    by_id = {item["id"]: item for item in after["lines"]}
    assert by_id[outflow]["occupied"] is True
    assert by_id[outflow]["occupied_by_receipt_ids"] == [payment["id"]]
    assert by_id[outflow]["usable"] is True
    assert by_id[inflow]["usable"] is False

    # 权限与归属：员工无账套读取权；申报回执不适用；其他账套回执不可读。
    with pytest.raises(AccountingError) as error:
        case.workbench.fund_source_lines(case.actors["employee"], case.book["id"], payment["id"])
    assert _status(error) in (403, 404)
    filing = _register_receipt(case, ret, "filing", "FIX04-FILING-1", "30.00")
    with pytest.raises(AccountingError) as error:
        case.workbench.fund_source_lines(case.manager, case.book["id"], filing["id"])
    assert _status(error) == 422
    with pytest.raises(AccountingError) as error:
        case.workbench.fund_source_lines(case.manager, case.other_book["id"], payment["id"])
    assert _status(error) in (404, 409)
    with pytest.raises(AccountingError) as error:
        case.workbench.fund_source_lines(case.manager, case.book["id"], "not-a-receipt")
    assert _status(error) == 404


def test_fix04_surtax_direction_boundary_and_unsupported_kinds(case):
    book_id = case.book["id"]
    _prepare_vat_confirmed(case)
    _prepare_template(case, "surtax")
    surtax_ret = _confirm_return(case, _generate_return(case, "surtax"))
    payment = _register_receipt(case, surtax_ret, "payment", "FIX04-SUR-PAY-1", "3.60")
    _verify_receipt(case, payment)

    inflow = _bank_line(case, "fix04-sur-in", 360)
    with pytest.raises(AccountingError) as error:
        _verify_fund(case, payment, inflow)
    assert _status(error) == 409
    assert "收入方向" in _detail(error)
    assert (
        case.workbench.get_facts(case.manager, book_id)["kinds"]["surtax"]["paid_state"]
        == "paid_unverified"
    )

    outflow = _bank_line(case, "fix04-sur-out", -360)
    funded = _verify_fund(case, payment, outflow)
    surtax = funded["facts"]["kinds"]["surtax"]
    assert surtax["paid_state"] == "paid_verified"
    assert surtax["verified_paid_cents"] == 360

    # 企业所得税预缴、印花税仍未接入外部资金核验：不得被显示为已缴。
    facts = case.workbench.get_facts(case.manager, book_id)
    cit = facts["kinds"]["cit"]
    assert cit["supported"] is False
    assert cit["paid_state"] == "not_confirmed"
    assert cit["verified_paid_cents"] == 0
    assert all(stage["status"] == "pending" for stage in cit["stages"].values())
    stamp = facts["kinds"]["stamp_duty"]
    assert stamp["supported"] is False
    assert stamp["paid_state"] == "not_confirmed"
    assert stamp["verified_paid_cents"] == 0
    assert all(stage["status"] == "pending" for stage in stamp["stages"].values())
    assert facts["kinds"]["vat"]["paid_state"] != "paid_verified"
