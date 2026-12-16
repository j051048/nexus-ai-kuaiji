"""E1/E4：税务工作台（模板/申报口径/申报表/回执/差异复算）与政策库确定性问答。

全部使用合成数据；不连接电子税局、不登录、不代申报、不伪造回执；
模板/口径/政策版本按生效月份隔离，过期政策不得当作现行；
问答只引用政策库并给出来源，无依据时明确拒答；税额只来自已复核底稿。
"""

import pytest

from app.accounting.domain import AccountingError
from app.main import create_app
from app.tax_policy.library import TaxPolicyLibraryService
from app.tax_policy.qa import TaxPolicyQaService
from app.tax_workbench.service import TaxWorkbenchService
from test_business import business  # noqa: F401  (pytest fixture re-export)
from test_p1_01_document_chain import _http_auth, _http_client
from test_tax_workpaper import invoices, profile, row, tax  # noqa: F401  (pytest fixtures)

VAT_TEMPLATE = {
    "template_key": "vat-main",
    "tax_kind": "vat",
    "name": "增值税申报表（合成模板）",
    "effective_from": "2026-01",
    "total_line_code": "VAT-TOTAL",
    "lines": [
        {"code": "VAT-TOTAL", "label": "本期应纳税额合计", "source": "tax", "sign": 1},
    ],
    "citation": "合成测试模板，依据内部申报口径文档",
    "reason": "建立 E1 合成测试模板",
}

SURTAX_TEMPLATE = {
    "template_key": "surtax-main",
    "tax_kind": "surtax",
    "name": "附加税费申报表（合成模板）",
    "effective_from": "2026-01",
    "total_line_code": "SUR-TOTAL",
    "lines": [
        {"code": "SUR-TOTAL", "label": "本期附加税费合计", "source": "surtax", "sign": 1},
    ],
    "citation": "合成测试模板，依据内部申报口径文档",
    "reason": "建立 E1 合成附加税测试模板",
}

ENTRY_PAYLOAD = {
    "kind": "surtax",
    "code": "SURTAX-LOCAL",
    "name": "附加税费（合成 12%）",
    "rate_bp": 1200,
    "basis": "以实际缴纳的增值税为计税依据",
    "authority": "合成测试文号〔2026〕第1号",
    "source_ref": "synthetic://policy/surtax-2026-1",
    "taxpayer_type": "all",
    "effective_from": "2026-01",
    "note": "E4 合成数据，仅用于测试",
    "reason": "录入 E4 合成政策条目用于测试",
}


def _template(tax_kind, **changes):
    base = VAT_TEMPLATE if tax_kind == "vat" else SURTAX_TEMPLATE
    return {**base, **changes}


def _entry(**changes):
    return {**ENTRY_PAYLOAD, **changes}


def _setup_templates_and_bases(case):
    workbench = TaxWorkbenchService(case.db)
    library = TaxPolicyLibraryService(case.db)
    book_id = case.book["id"]
    vat_template = workbench.create_template(
        case.manager, {"book_id": book_id, **_template("vat")}
    )["template"]
    surtax_template = workbench.create_template(
        case.manager, {"book_id": book_id, **_template("surtax")}
    )["template"]
    entry = library.create_entry(case.manager, {"book_id": book_id, **_entry()})
    vat_basis = workbench.create_basis(
        case.manager,
        {
            "book_id": book_id,
            "tax_kind": "vat",
            "name": "增值税月报口径",
            "filing_cycle": "monthly",
            "template_id": vat_template["id"],
            "applicable_from": "2026-01",
            "reason": "E1 合成增值税申报口径",
            "policy_entry_ids": [],
        },
    )["basis"]
    surtax_basis = workbench.create_basis(
        case.manager,
        {
            "book_id": book_id,
            "tax_kind": "surtax",
            "name": "附加税费月报口径",
            "filing_cycle": "monthly",
            "template_id": surtax_template["id"],
            "applicable_from": "2026-01",
            "reason": "E1 合成附加税费申报口径",
            "policy_entry_ids": [entry["id"]],
        },
    )["basis"]
    return workbench, library, entry, vat_template, surtax_template, vat_basis, surtax_basis


def _reviewed_workpaper(case):
    case.tax.set_profile(case.manager, case.book["id"], profile())
    invoices(case, [row("output", 100_000, 3_000)])
    paper = case.tax.generate(case.actor_accountant, case.book["id"], "2026-10")
    return case.tax.review(case.manager, case.book["id"], paper["id"], "已核对，账表差异补提", 1)


def _audit_actions(case):
    with case.db.transaction() as conn:
        return [
            item["action"]
            for item in conn.execute(
                "SELECT action FROM audit_events WHERE firm_id=? ORDER BY rowid",
                (case.manager.firm_id,),
            ).fetchall()
        ]


def test_template_and_basis_versions_never_mix_periods(tax):
    workbench, library = TaxWorkbenchService(tax.db), TaxPolicyLibraryService(tax.db)
    book_id = tax.book["id"]

    # 普通复核人无管理权限，不得建立模板/口径。
    with pytest.raises(AccountingError) as error:
        workbench.create_template(tax.actor_accountant, {"book_id": book_id, **_template("vat")})
    assert error.value.status == 403

    vat_v1 = workbench.create_template(tax.manager, {"book_id": book_id, **_template("vat")})[
        "template"
    ]
    assert vat_v1["version_no"] == 1
    assert vat_v1["effective_to"] is None
    assert vat_v1["lines"][0]["code"] == "VAT-TOTAL"

    # 同月再建版本或倒序生效月都必须被拒绝，防止版本重叠。
    with pytest.raises(AccountingError) as error:
        workbench.create_template(tax.manager, {"book_id": book_id, **_template("vat")})
    assert error.value.status == 422
    with pytest.raises(AccountingError) as error:
        workbench.create_template(
            tax.manager,
            {"book_id": book_id, **_template("vat", effective_from="2025-12")},
        )
    assert error.value.status == 422

    vat_v2 = workbench.create_template(
        tax.manager,
        {"book_id": book_id, **_template("vat", effective_from="2026-11", name="增值税申报表 v2")},
    )["template"]
    assert vat_v2["version_no"] == 2
    old = workbench.get_template(tax.manager, book_id, vat_v1["id"])["template"]
    assert old["effective_to"] == "2026-10"

    # 期间 2026-10 只看到 v1；2026-11 只看到 v2。
    october = workbench.list_templates(
        tax.actor_accountant, book_id, tax_kind="vat", period_value="2026-10"
    )["items"]
    assert [item["version_no"] for item in october] == [1]
    november = workbench.list_templates(
        tax.actor_accountant, book_id, tax_kind="vat", period_value="2026-11"
    )["items"]
    assert [item["version_no"] for item in november] == [2]

    # 政策条目版本：同一税种+编码按生效月份递增，旧版自动标为 superseded。
    entry_v1 = library.create_entry(tax.manager, {"book_id": book_id, **_entry()})
    assert entry_v1["version_no"] == 1 and entry_v1["status"] == "active"
    with pytest.raises(AccountingError) as error:
        library.create_entry(tax.manager, {"book_id": book_id, **_entry()})
    assert error.value.status == 422
    with pytest.raises(AccountingError) as error:
        library.create_entry(
            tax.manager, {"book_id": book_id, **_entry(effective_from="2025-12")}
        )
    assert error.value.status == 422
    entry_v2 = library.create_entry(
        tax.manager,
        {"book_id": book_id, **_entry(effective_from="2026-11", rate_bp=1000, name="附加税费（合成 10%）")},
    )
    assert entry_v2["version_no"] == 2 and entry_v2["status"] == "active"
    old_entry = library.get_entry(tax.manager, book_id, entry_v1["id"])
    assert old_entry["status"] == "superseded"
    assert old_entry["effective_to"] == "2026-10"
    assert [item["version_no"] for item in entry_v2["history"]] == [2, 1]

    # 申报口径版本：同一税种仅允许一个生效版本，且适用起始月份必须递增。
    vat_basis = workbench.create_basis(
        tax.manager,
        {
            "book_id": book_id,
            "tax_kind": "vat",
            "name": "增值税月报口径",
            "filing_cycle": "monthly",
            "template_id": vat_v1["id"],
            "applicable_from": "2026-01",
            "reason": "E1 合成增值税申报口径",
            "policy_entry_ids": [],
        },
    )["basis"]
    assert vat_basis["version_no"] == 1 and vat_basis["applicable_from"] == "2026-01"
    with pytest.raises(AccountingError) as error:
        workbench.create_basis(
            tax.manager,
            {
                "book_id": book_id,
                "tax_kind": "vat",
                "name": "重复口径",
                "filing_cycle": "monthly",
                "template_id": vat_v1["id"],
                "applicable_from": "2026-05",
                "reason": "重复建立应被拒绝",
                "policy_entry_ids": [],
            },
        )
    assert error.value.status == 409
    with pytest.raises(AccountingError) as error:
        workbench.close_basis(
            tax.manager, vat_basis["id"], {"book_id": book_id, "effective_to": "2025-12", "reason": "错误结束"}
        )
    assert error.value.status == 422

    closed = workbench.close_basis(
        tax.manager,
        vat_basis["id"],
        {"book_id": book_id, "effective_to": "2026-09", "reason": "切换新版口径"},
    )["basis"]
    assert closed["status"] == "closed" and closed["applicable_to"] == "2026-09"

    # 新版本绑定的模板必须在其适用起始月生效：v2 模板 2026-11 生效，2026-10 不得绑定。
    with pytest.raises(AccountingError) as error:
        workbench.create_basis(
            tax.manager,
            {
                "book_id": book_id,
                "tax_kind": "vat",
                "name": "提前绑定未来模板",
                "filing_cycle": "monthly",
                "template_id": vat_v2["id"],
                "applicable_from": "2026-10",
                "reason": "模板在适用起始月份尚未生效",
                "policy_entry_ids": [],
            },
        )
    assert error.value.status == 422
    assert "模板" in error.value.detail

    vat_basis_v2 = workbench.create_basis(
        tax.manager,
        {
            "book_id": book_id,
            "tax_kind": "vat",
            "name": "增值税月报口径 v2",
            "filing_cycle": "monthly",
            "template_id": vat_v2["id"],
            "applicable_from": "2026-11",
            "reason": "从 2026-11 起启用新模版",
            "policy_entry_ids": [],
        },
    )["basis"]
    assert vat_basis_v2["version_no"] == 2

    # 已复核底稿存在，但当前生效口径从 2026-11 才开始，2026-10 不得回退使用旧版。
    _reviewed_workpaper(tax)
    with pytest.raises(AccountingError) as error:
        workbench.generate_return(
            tax.actor_accountant, {"book_id": book_id, "tax_kind": "vat", "reason": "跨版本测试"}
        )
    assert error.value.status == 409
    assert "不覆盖该申报期间" in error.value.detail

    actions = _audit_actions(tax)
    for action in (
        "tax.template.create",
        "tax.basis.create",
        "tax.basis.close",
        "tax.policy.entry.create",
    ):
        assert action in actions


def test_return_confirm_receipts_import_and_variance_recompute(tax):
    (
        workbench,
        library,
        entry,
        vat_template,
        surtax_template,
        vat_basis,
        surtax_basis,
    ) = _setup_templates_and_bases(tax)
    book_id = tax.book["id"]
    _reviewed_workpaper(tax)

    draft = workbench.generate_return(
        tax.actor_accountant, {"book_id": book_id, "tax_kind": "vat", "reason": "生成增值税申报表草稿"}
    )["return"]
    assert draft["status"] == "draft"
    assert draft["version_no"] == 1
    assert draft["total_cents"] == 3_000
    assert draft["total"] == "30.00"
    assert draft["filing_status"] == "not_filed"
    assert draft["basis_version_no"] == 1
    assert draft["template_version_no"] == 1
    assert draft["lines"][0]["code"] == "VAT-TOTAL"
    assert draft["lines"][0]["sign"] == 1

    surtax_draft = workbench.generate_return(
        tax.actor_accountant,
        {"book_id": book_id, "tax_kind": "surtax", "reason": "生成附加税费申报表草稿"},
    )["return"]
    assert surtax_draft["total_cents"] == 360
    assert surtax_draft["total"] == "3.60"
    assert surtax_draft["policy_refs"][0]["entry_id"] == entry["id"]

    # 确认必须是独立复核人显式确认，草稿未确认不得登记回执。
    with pytest.raises(AccountingError) as error:
        workbench.confirm_return(
            tax.manager,
            draft["id"],
            {"book_id": book_id, "expected_version": 1, "confirmed": False, "note": "未确认"},
        )
    assert error.value.status == 422
    with pytest.raises(AccountingError) as error:
        workbench.confirm_return(
            tax.actor_accountant,
            draft["id"],
            {"book_id": book_id, "expected_version": 1, "confirmed": True, "note": "本人确认"},
        )
    assert error.value.status == 403
    assert "制单人" in error.value.detail
    for actor in (tax.actors["employee"], tax.actors["finance"]):
        with pytest.raises(AccountingError) as error:
            workbench.confirm_return(
                actor,
                draft["id"],
                {"book_id": book_id, "expected_version": 1, "confirmed": True, "note": "无权确认"},
            )
        assert error.value.status in (403, 404)
    with pytest.raises(AccountingError) as error:
        workbench.confirm_return(
            tax.manager,
            draft["id"],
            {"book_id": book_id, "expected_version": 9, "confirmed": True, "note": "版本错误"},
        )
    assert error.value.status == 409
    with pytest.raises(AccountingError) as error:
        workbench.register_receipt(
            tax.actor_accountant,
            {
                "book_id": book_id,
                "return_id": draft["id"],
                "receipt_type": "filing",
                "external_ref": "SYN-EARLY-1",
                "occurred_at": "2026-10-21",
                "amount": "30.00",
                "note": "草稿不可登记",
                "confirmed": True,
            },
        )
    assert error.value.status == 409

    confirmed = workbench.confirm_return(
        tax.manager,
        draft["id"],
        {
            "book_id": book_id,
            "expected_version": 1,
            "confirmed": True,
            "note": "已核对申报表与底稿一致",
        },
    )["return"]
    assert confirmed["status"] == "confirmed"
    assert confirmed["confirmed_by"] == tax.manager.user_id
    assert confirmed["filing_status"] == "not_filed"
    confirmed_on = confirmed["confirmed_at"][:10]
    with pytest.raises(AccountingError) as error:
        workbench.confirm_return(
            tax.manager,
            draft["id"],
            {"book_id": book_id, "expected_version": 1, "confirmed": True, "note": "重复确认"},
        )
    assert error.value.status == 409

    # 回执：必须显式 confirmed=true，重复回执（类型+编号）被拒。
    with pytest.raises(AccountingError) as error:
        workbench.register_receipt(
            tax.actor_accountant,
            {
                "book_id": book_id,
                "return_id": draft["id"],
                "receipt_type": "filing",
                "external_ref": "SYN-FILING-0001",
                "occurred_at": confirmed_on,
                "amount": "30.00",
                "note": "未确认回执",
                "confirmed": False,
            },
        )
    assert error.value.status == 422
    filing = workbench.register_receipt(
        tax.actor_accountant,
        {
            "book_id": book_id,
            "return_id": draft["id"],
            "receipt_type": "filing",
            "external_ref": "SYN-FILING-0001",
            "occurred_at": confirmed_on,
            "amount": "30.00",
            "note": "人工录入合成申报回执",
            "confirmed": True,
        },
    )["receipt"]
    assert filing["source"] == "manual" and filing["amount_cents"] == 3_000
    with pytest.raises(AccountingError) as error:
        workbench.register_receipt(
            tax.actor_accountant,
            {
                "book_id": book_id,
                "return_id": draft["id"],
                "receipt_type": "filing",
                "external_ref": "SYN-FILING-0001",
                "occurred_at": confirmed_on,
                "amount": "30.00",
                "note": "重复回执",
                "confirmed": True,
            },
        )
    assert error.value.status == 409
    payment = workbench.register_receipt(
        tax.actor_accountant,
        {
            "book_id": book_id,
            "return_id": draft["id"],
            "receipt_type": "payment",
            "external_ref": "SYN-PAY-0001",
            "occurred_at": confirmed_on,
            "amount": "30.00",
            "note": "人工录入合成缴款回执",
            "confirmed": True,
        },
    )["receipt"]
    assert payment["receipt_type_label"] == "缴款回执"

    # 差异复算：回执齐全且日期不早于确认日时，复算为 clean。
    clean = workbench.recompute_variance(
        tax.actor_accountant, {"book_id": book_id, "return_id": draft["id"], "reason": "核对回执"}
    )["variance"]
    assert clean["status"] == "clean"
    assert clean["blocking_count"] == 0 and clean["differences"] == []
    assert clean["receipts_count"] == 2
    assert clean["version_no"] == 1
    assert len(clean["content_sha256"]) == 64
    assert [(item["code"], item["amount_cents"], item["sign"], item["source"]) for item in clean["lines"]] == [
        (item["code"], item["amount_cents"], item["sign"], item["source"]) for item in draft["lines"]
    ]

    # 附加税申报表：独立确认后逐步登记回执，差异按类别逐项暴露且不自动核销。
    surtax_confirmed = workbench.confirm_return(
        tax.manager,
        surtax_draft["id"],
        {
            "book_id": book_id,
            "expected_version": 1,
            "confirmed": True,
            "note": "附加税费申报表已核对",
        },
    )["return"]
    surtax_on = surtax_confirmed["confirmed_at"][:10]
    without_payment = workbench.recompute_variance(
        tax.actor_accountant,
        {"book_id": book_id, "return_id": surtax_draft["id"], "reason": "尚未取得缴款回执"},
    )["variance"]
    assert without_payment["status"] == "differences"
    assert "payment_receipt_missing" in {item["code"] for item in without_payment["differences"]}
    assert without_payment["blocking_count"] == len(without_payment["differences"]) >= 1

    # CSV 导入：逐行校验、错误保留在批次中，合法行入库；幂等键重放不重复入库。
    header = "return_id,receipt_type,external_ref,occurred_at,amount,note"
    csv_rows = [
        f"{surtax_draft['id']},filing,SYN-SUR-FILE-1,{surtax_on},3.60,导入合成申报回执",
        f"{surtax_draft['id']},filing,SYN-SUR-FILE-1,{surtax_on},3.60,文件内重复",
        f"{surtax_draft['id']},refund,SYN-SUR-BAD-1,{surtax_on},3.60,错误回执类型",
        f"missing-return,payment,SYN-SUR-BAD-2,{surtax_on},3.60,不存在的申报表",
    ]
    content = header + "\n" + "\n".join(csv_rows) + "\n"
    with pytest.raises(AccountingError) as error:
        workbench.import_receipts(
            tax.actor_accountant,
            {
                "book_id": book_id,
                "filename": "receipts.csv",
                "content": content,
                "idempotency_key": "e1e4-import-key-0001",
                "confirmed": False,
            },
        )
    assert error.value.status == 422
    batch = workbench.import_receipts(
        tax.actor_accountant,
        {
            "book_id": book_id,
            "filename": "receipts.csv",
            "content": content,
            "idempotency_key": "e1e4-import-key-0001",
            "confirmed": True,
        },
    )["batch"]
    assert batch["row_count"] == 4
    assert batch["receipt_count"] == 1
    assert batch["error_count"] == 3
    assert batch["replayed"] is False
    error_rows = {item["row"] for item in batch["result"]["errors"]}
    assert error_rows == {3, 4, 5}
    replay = workbench.import_receipts(
        tax.actor_accountant,
        {
            "book_id": book_id,
            "filename": "receipts.csv",
            "content": content,
            "idempotency_key": "e1e4-import-key-0001",
            "confirmed": True,
        },
    )["batch"]
    assert replay["id"] == batch["id"] and replay["replayed"] is True
    with pytest.raises(AccountingError) as error:
        workbench.import_receipts(
            tax.actor_accountant,
            {
                "book_id": book_id,
                "filename": "receipts-other.csv",
                "content": header + "\n" + csv_rows[0] + "\n",
                "idempotency_key": "e1e4-import-key-0001",
                "confirmed": True,
            },
        )
    assert error.value.status == 409
    imported = workbench.list_receipts(
        tax.actor_accountant, book_id, return_id=surtax_draft["id"]
    )
    assert any(item["source"] == "import" for item in imported["items"])
    batches = workbench.list_import_batches(tax.actor_accountant, book_id)
    assert [item["id"] for item in batches["items"]] == [batch["id"]]

    # 仅申报回执 → 缺缴款回执；录入 3.00 → 缴款金额不符（逐分比较）。
    workbench.register_receipt(
        tax.actor_accountant,
        {
            "book_id": book_id,
            "return_id": surtax_draft["id"],
            "receipt_type": "payment",
            "external_ref": "SYN-SUR-PAY-1",
            "occurred_at": surtax_on,
            "amount": "3.00",
            "note": "部分缴款",
            "confirmed": True,
        },
    )
    partial = workbench.recompute_variance(
        tax.actor_accountant,
        {"book_id": book_id, "return_id": surtax_draft["id"], "reason": "缴款金额核对"},
    )["variance"]
    codes = {item["code"] for item in partial["differences"]}
    assert "payment_amount_diff" in codes
    assert partial["version_no"] == 2

    # 补录 0.60 但回执日期早于确认日：金额已对齐，仍须暴露日期异常。
    workbench.register_receipt(
        tax.actor_accountant,
        {
            "book_id": book_id,
            "return_id": surtax_draft["id"],
            "receipt_type": "payment",
            "external_ref": "SYN-SUR-PAY-2",
            "occurred_at": "2026-10-01",
            "amount": "0.60",
            "note": "日期异常的补录回执",
            "confirmed": True,
        },
    )
    dated = workbench.recompute_variance(
        tax.actor_accountant,
        {"book_id": book_id, "return_id": surtax_draft["id"], "reason": "回执日期核对"},
    )["variance"]
    codes = {item["code"] for item in dated["differences"]}
    assert "receipt_before_confirmation" in codes
    assert "payment_amount_diff" not in codes

    # 底稿改版（新增发票 → 新版本并复核）后，原申报表复算必须暴露底稿变化。
    invoices(tax, [row("output", 50_000, 1_500, day="06")], tag="2")
    new_paper = tax.tax.generate(tax.actor_accountant, book_id, "2026-10")
    assert new_paper["version"] == 2
    tax.tax.review(tax.manager, book_id, new_paper["id"], "新增发票已复核", 2)
    changed = workbench.recompute_variance(
        tax.actor_accountant,
        {"book_id": book_id, "return_id": draft["id"], "reason": "底稿改版后复算"},
    )["variance"]
    changed_codes = {item["code"] for item in changed["differences"]}
    assert changed["status"] == "differences"
    assert "workpaper_changed" in changed_codes

    listed_returns = workbench.list_returns(tax.actor_accountant, book_id, period_value="2026-10")
    assert len(listed_returns["items"]) == 2
    variances = workbench.list_variances(tax.actor_accountant, book_id, return_id=draft["id"])
    assert len(variances["items"]) == 2 and variances["items"][0]["version_no"] == 2
    fetched = workbench.get_variance(tax.actor_accountant, book_id, clean["id"])["variance"]
    assert fetched["status"] == "clean"

    actions = _audit_actions(tax)
    for action in (
        "tax.return.generate",
        "tax.return.confirm",
        "tax.receipt.register",
        "tax.receipt.import",
        "tax.variance.recompute",
    ):
        assert action in actions


def test_permissions_isolation_and_audit_trail(tax):
    workbench, library, entry, vat_template, _st, _vb, surtax_basis = _setup_templates_and_bases(
        tax
    )
    book_id = tax.book["id"]

    for actor in (tax.actors["employee"], tax.actors["other_employee"]):
        with pytest.raises(AccountingError) as error:
            workbench.catalog(actor, book_id)
        assert error.value.status in (403, 404)
        with pytest.raises(AccountingError) as error:
            workbench.list_templates(actor, book_id)
        assert error.value.status in (403, 404)
        with pytest.raises(AccountingError) as error:
            library.list_entries(actor, book_id)
        assert error.value.status in (403, 404)
    with pytest.raises(AccountingError) as error:
        workbench.catalog(
            type(tax.manager)("no-such-user", tax.manager.firm_id), book_id
        )
    assert error.value.status in (403, 404)

    # 普通财务可读可编辑草稿，但无管理/复核权限。
    overview = workbench.overview(tax.actors["finance"], book_id)
    assert overview["book_id"] == book_id
    assert overview["template_count"] >= 2
    with pytest.raises(AccountingError) as error:
        workbench.create_template(
            tax.actors["finance"], {"book_id": book_id, **_template("vat")}
        )
    assert error.value.status == 403
    with pytest.raises(AccountingError) as error:
        library.create_entry(tax.actors["finance"], {"book_id": book_id, **_entry()})
    assert error.value.status == 403
    with pytest.raises(AccountingError) as error:
        library.retire_entry(
            tax.actors["finance"],
            {"book_id": book_id, "effective_to": "2026-10", "reason": "越权停用"},
            entry["id"],
        )
    assert error.value.status == 403

    # 跨公司隔离：另一公司的模板/政策条目相互不可见、不可引用。
    other_book_id = tax.other_book["id"]
    other_template = workbench.create_template(
        tax.manager, {"book_id": other_book_id, **_template("vat", template_key="vat-other")}
    )["template"]
    with pytest.raises(AccountingError) as error:
        workbench.create_basis(
            tax.manager,
            {
                "book_id": book_id,
                "tax_kind": "vat",
                "name": "引用其他公司模板",
                "filing_cycle": "monthly",
                "template_id": other_template["id"],
                "applicable_from": "2026-01",
                "reason": "跨公司模板不应被引用",
                "policy_entry_ids": [],
            },
        )
    assert error.value.status == 404
    with pytest.raises(AccountingError) as error:
        library.get_entry(tax.manager, other_book_id, entry["id"])
    assert error.value.status == 404
    other_entries = library.list_entries(tax.manager, other_book_id)
    assert other_entries["items"] == []
    with pytest.raises(AccountingError) as error:
        workbench.get_template(tax.actor_accountant, other_book_id, vat_template["id"])
    assert error.value.status == 404

    # 审计只追加关键动作。
    actions = _audit_actions(tax)
    for action in (
        "tax.template.create",
        "tax.basis.create",
        "tax.policy.entry.create",
    ):
        assert action in actions


def test_policy_library_versions_references_and_deterministic_qa(tax):
    workbench, library, entry_v1, _vt, surtax_template, _vb, surtax_basis = (
        _setup_templates_and_bases(tax)
    )
    qa = TaxPolicyQaService(tax.db)
    book_id = tax.book["id"]
    _reviewed_workpaper(tax)

    entry_v2 = library.create_entry(
        tax.manager,
        {"book_id": book_id, **_entry(effective_from="2026-11", rate_bp=1000, name="附加税费（合成 10%）")},
    )
    assert entry_v2["version_no"] == 2
    assert entry_v2["effective_from"] == "2026-11"

    # 历史版本不可停用；当前版本停用月份不得早于生效月份。
    with pytest.raises(AccountingError) as error:
        library.retire_entry(
            tax.manager,
            {"book_id": book_id, "effective_to": "2026-10", "reason": "尝试停用历史版本"},
            entry_v1["id"],
        )
    assert error.value.status == 409
    with pytest.raises(AccountingError) as error:
        library.retire_entry(
            tax.manager,
            {"book_id": book_id, "effective_to": "2026-10", "reason": "停用月份早于生效"},
            entry_v2["id"],
        )
    assert error.value.status == 422
    retired = library.retire_entry(
        tax.manager,
        {"book_id": book_id, "effective_to": "2026-12", "reason": "合成测试到期停用"},
        entry_v2["id"],
    )
    assert retired["status"] == "retired" and retired["effective_to"] == "2026-12"

    # 按期间查询条目时给出 as_of 状态：历史月份仍查得到当时有效的版本。
    historical = library.list_entries(
        tax.actor_accountant, book_id, kind="surtax", period_value="2026-08"
    )
    statuses = {(item["version_no"], item["effective_as_of"]) for item in historical["items"]}
    assert (1, "effective") in statuses
    assert all(item["effective_as_of"] != "effective" for item in historical["items"] if item["version_no"] == 2)

    # 引用查询：口径版本、申报表与问答记录都可追溯。
    surtax_return = workbench.generate_return(
        tax.actor_accountant, {"book_id": book_id, "tax_kind": "surtax", "reason": "生成附加税草稿"}
    )["return"]

    grounded = qa.answer(
        tax.actor_accountant,
        {
            "book_id": book_id,
            "question": "2026年10月附加税税率是多少？",
            "taxpayer_type": "small_scale",
        },
    )
    assert grounded["code"] == "policy_grounded" and grounded["status"] == "grounded"
    assert grounded["model_used"] is False and grounded["deterministic"] is True
    assert grounded["calculation_performed"] is False
    assert grounded["matched_entry"]["entry_id"] == entry_v1["id"]
    assert grounded["matched_entry"]["version_no"] == 1
    assert grounded["matched_entry"]["rate_bp"] == 1200
    assert grounded["citations"][0]["authority"] == ENTRY_PAYLOAD["authority"]
    assert "12%" in grounded["answer"]
    assert ENTRY_PAYLOAD["authority"] in grounded["answer"]
    assert "2026-01" in grounded["answer"] and "2026-10" in grounded["answer"]
    assert "不计算税额" in grounded["disclaimer"]

    # 2026-11 用 v2，且未明说纳税人类型时从税务档案（小规模）推断。
    newer = qa.answer(
        tax.actor_accountant,
        {"book_id": book_id, "question": "2026年11月附加税税率是多少"},
    )
    assert newer["code"] == "policy_grounded"
    assert newer["taxpayer_source"] == "tax_profile"
    assert newer["taxpayer_type"] == "small_scale"
    assert newer["matched_entry"]["entry_id"] == entry_v2["id"]
    assert "10%" in newer["answer"]

    # 停用当月末仍是有效期：2026-12 可答；2027-01 无有效条目，必须拒答而不是拿过期政策充现行。
    december = qa.answer(
        tax.actor_accountant,
        {"book_id": book_id, "question": "2026年12月附加税税率是多少", "taxpayer_type": "small_scale"},
    )
    assert december["code"] == "policy_grounded"
    assert december["matched_entry"]["version_no"] == 2
    expired = qa.answer(
        tax.actor_accountant,
        {"book_id": book_id, "question": "2027年1月附加税税率是多少", "taxpayer_type": "small_scale"},
    )
    assert expired["code"] == "policy_not_effective" and expired["status"] == "refused"
    assert expired["citations"] == []

    refusals = {
        "policy_missing_period": {"book_id": book_id, "question": "附加税税率是多少？"},
        "policy_missing_taxpayer": {
            "book_id": book_id,
            "question": "2025年12月附加税税率是多少？",
        },
        "policy_not_calculation": {
            "book_id": book_id,
            "question": "2026年10月附加税应纳税额怎么计算？",
            "taxpayer_type": "small_scale",
        },
        "policy_missing_kind": {
            "book_id": book_id,
            "question": "2026年10月关税税率是多少？",
            "taxpayer_type": "small_scale",
        },
        "policy_missing_basis": {
            "book_id": book_id,
            "question": "2026年10月印花税税率是多少？",
            "taxpayer_type": "small_scale",
        },
        "policy_ambiguous_kind": {
            "book_id": book_id,
            "question": "2026年10月增值税和附加税税率分别是多少？",
            "taxpayer_type": "small_scale",
        },
        "policy_conflict_period": {
            "book_id": book_id,
            "question": "2026年11月附加税税率是多少？",
            "period": "2026-10",
            "taxpayer_type": "small_scale",
        },
        "policy_conflict_taxpayer": {
            "book_id": book_id,
            "question": "2026年10月小规模纳税人附加税税率是多少？",
            "taxpayer_type": "general",
        },
    }
    for expected_code, payload in refusals.items():
        result = qa.answer(tax.actor_accountant, payload)
        assert result["code"] == expected_code, (expected_code, result)
        assert result["status"] == "refused"
        assert result["citations"] == []
        assert result["model_used"] is False and result["calculation_performed"] is False

    references = library.references(tax.actor_accountant, book_id, entry_v1["id"])
    assert references["entry"]["entry_id"] == entry_v1["id"]
    assert any(item["id"] == surtax_basis["id"] for item in references["basis_versions"])
    assert any(item["id"] == surtax_return["id"] for item in references["return_runs"])
    assert references["qa_event_count"] >= 1
    assert any(item["result_code"] == "policy_grounded" for item in references["qa_events"])
    assert references["qa_events"][0]["question_excerpt"]

    # 员工无账套权限，不得读取政策库或提问。
    for actor in (tax.actors["employee"], tax.actors["other_employee"]):
        with pytest.raises(AccountingError) as error:
            qa.answer(actor, {"book_id": book_id, "question": "2026年10月附加税税率是多少？"})
        assert error.value.status in (403, 404)

    qa_actions = [action for action in _audit_actions(tax) if action == "tax.policy.qa"]
    assert len(qa_actions) >= 1 + 1 + 2 + len(refusals)


def test_http_e1_e4_routes(tmp_path):
    app = create_app(tmp_path / "e1e4-http.db", seed=True)
    with _http_client(app) as client:
        with app.state.service.db.transaction() as conn:
            book = conn.execute(
                "SELECT id, company_id, firm_id, period FROM books ORDER BY rowid LIMIT 1"
            ).fetchone()
            user_id = conn.execute("SELECT id FROM users ORDER BY rowid LIMIT 1").fetchone()["id"]
        book_id = book["id"]
        period = book["period"]

        # 种子演示身份：accountant=事务所所有者（管理/复核），reviewer=独立复核人（制单），
        # employee=企业员工（无账套权限）。制单与确认必须由不同人完成。
        accountant = _http_auth(client, "accountant")
        reviewer = _http_auth(client, "reviewer")
        employee = _http_auth(client, "employee")
        token = client.get("/api/session").json()["token"]
        default_headers = {"Authorization": "Bearer " + token}

        # 未登录 401；无账套权限员工 403/404。
        assert client.get("/api/tax-workbench/catalog", params={"book_id": book_id}).status_code == 401
        denied = client.get("/api/tax-workbench/catalog", params={"book_id": book_id}, headers=employee)
        assert denied.status_code in (403, 404)
        denied_policy = client.get("/api/tax-policy/entries", params={"book_id": book_id}, headers=employee)
        assert denied_policy.status_code in (403, 404)

        catalog = client.get("/api/tax-workbench/catalog", params={"book_id": book_id}, headers=accountant)
        assert catalog.status_code == 200, catalog.text
        body = catalog.json()
        assert "receipt_csv_columns" in body and "variance_codes" in body
        assert any("不代申报" in item or "不连接电子税局" in item for item in _boundary_texts(body))

        # 复核人不能建立模板（manage），默认会话（管理者）可以。
        forbidden = client.post(
            "/api/tax-workbench/templates",
            headers=reviewer,
            json={"book_id": book_id, **_template("vat")},
        )
        assert forbidden.status_code == 403
        vat_template = client.post(
            "/api/tax-workbench/templates",
            headers=default_headers,
            json={"book_id": book_id, **_template("vat")},
        )
        assert vat_template.status_code == 201, vat_template.text
        vat_template_id = vat_template.json()["template"]["id"]
        surtax_template = client.post(
            "/api/tax-workbench/templates",
            headers=default_headers,
            json={"book_id": book_id, **_template("surtax")},
        )
        assert surtax_template.status_code == 201, surtax_template.text
        surtax_template_id = surtax_template.json()["template"]["id"]

        entry_resp = client.post(
            "/api/tax-policy/entries",
            headers=default_headers,
            json={"book_id": book_id, **_entry(effective_from=period)},
        )
        assert entry_resp.status_code == 201, entry_resp.text
        entry_id = entry_resp.json()["id"]
        assert entry_resp.json()["version_no"] == 1

        listed_entries = client.get(
            "/api/tax-policy/entries", params={"book_id": book_id}, headers=accountant
        )
        assert listed_entries.status_code == 200
        assert any(item["id"] == entry_id for item in listed_entries.json()["items"])
        detail = client.get(
            f"/api/tax-policy/entries/{entry_id}",
            params={"book_id": book_id, "period": period},
            headers=accountant,
        )
        assert detail.status_code == 200 and detail.json()["effective_as_of"] == "effective"

        vat_basis = client.post(
            "/api/tax-workbench/bases",
            headers=default_headers,
            json={
                "book_id": book_id,
                "tax_kind": "vat",
                "name": "HTTP 增值税口径",
                "filing_cycle": "monthly",
                "template_id": vat_template_id,
                "applicable_from": period,
                "reason": "HTTP 合成增值税口径",
                "policy_entry_ids": [],
            },
        )
        assert vat_basis.status_code == 201, vat_basis.text
        surtax_basis = client.post(
            "/api/tax-workbench/bases",
            headers=default_headers,
            json={
                "book_id": book_id,
                "tax_kind": "surtax",
                "name": "HTTP 附加税口径",
                "filing_cycle": "monthly",
                "template_id": surtax_template_id,
                "applicable_from": period,
                "reason": "HTTP 合成附加税口径",
                "policy_entry_ids": [entry_id],
            },
        )
        assert surtax_basis.status_code == 201, surtax_basis.text

        # 登记档案 + 发票 + 底稿复核：通过已有税务接口，使用合成数据。
        profile_resp = client.put(
            "/api/tax/profile",
            headers=default_headers,
            json={
                "book_id": book_id,
                "taxpayer_type": "small_scale",
                "vat_rate_bp": 300,
                "surtax_rate_bp": 1200,
                "filing_cycle": "monthly",
                "effective_from": period,
                "reason": "HTTP 合成小规模档案",
            },
        )
        assert profile_resp.status_code == 200, profile_resp.text
        rows = [
            {
                "date": f"{period}-05",
                "direction": "output",
                "amount_cents": 100_000,
                "tax_cents": 3_000,
                "total_cents": 103_000,
                "counterparty": "合成客户甲",
            }
        ]
        with app.state.service.db.transaction(write=True) as conn:
            conn.execute(
                "INSERT INTO invoice_import_batches(id,book_id,firm_id,company_id,filename,storage_key,"
                "sha256,size_bytes,row_count,direction,rows_json,notes_json,created_by,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    "batch-e1e4-http",
                    book_id,
                    book["firm_id"],
                    book["company_id"],
                    f"{period}.xlsx",
                    "invoice/e1e4-http.xlsx",
                    "a" * 64,
                    1024,
                    len(rows),
                    "mixed",
                    '[{"date":"' + period + '-05","direction":"output","amount_cents":100000,'
                    '"tax_cents":3000,"total_cents":103000,"counterparty":"合成客户甲"}]',
                    "[]",
                    user_id,
                    f"{period}-05T00:00:00+00:00",
                ),
            )
        workpaper = client.post(
            "/api/tax/workpapers",
            headers=reviewer,
            json={"book_id": book_id, "period": period, "reason": "HTTP 生成底稿"},
        )
        assert workpaper.status_code == 201, workpaper.text
        reviewed = client.post(
            f"/api/tax/workpapers/{workpaper.json()['id']}/review",
            headers=accountant,
            json={"book_id": book_id, "reason": "HTTP 复核底稿", "expected_version": 1},
        )
        assert reviewed.status_code == 200, reviewed.text

        return_draft = client.post(
            "/api/tax-workbench/returns",
            headers=reviewer,
            json={"book_id": book_id, "tax_kind": "vat", "reason": "HTTP 生成申报表草稿"},
        )
        assert return_draft.status_code == 201, return_draft.text
        return_body = return_draft.json()["return"]
        assert return_body["status"] == "draft"
        assert return_body["total_cents"] == 3_000
        assert return_body["filing_status"] == "not_filed"

        not_confirmed = client.post(
            f"/api/tax-workbench/returns/{return_body['id']}/confirm",
            headers=default_headers,
            json={"book_id": book_id, "expected_version": 1, "confirmed": False, "note": "未确认"},
        )
        assert not_confirmed.status_code == 422
        confirmed_resp = client.post(
            f"/api/tax-workbench/returns/{return_body['id']}/confirm",
            headers=default_headers,
            json={
                "book_id": book_id,
                "expected_version": 1,
                "confirmed": True,
                "note": "HTTP 独立确认申报表",
            },
        )
        assert confirmed_resp.status_code == 200, confirmed_resp.text
        confirmed = confirmed_resp.json()["return"]
        assert confirmed["status"] == "confirmed"
        confirmed_on = confirmed["confirmed_at"][:10]

        receipt_resp = client.post(
            "/api/tax-workbench/receipts",
            headers=reviewer,
            json={
                "book_id": book_id,
                "return_id": return_body["id"],
                "receipt_type": "filing",
                "external_ref": "HTTP-FILING-0001",
                "occurred_at": confirmed_on,
                "amount": "30.00",
                "note": "HTTP 合成申报回执",
                "confirmed": True,
            },
        )
        assert receipt_resp.status_code == 201, receipt_resp.text
        pay_resp = client.post(
            "/api/tax-workbench/receipts",
            headers=reviewer,
            json={
                "book_id": book_id,
                "return_id": return_body["id"],
                "receipt_type": "payment",
                "external_ref": "HTTP-PAY-0001",
                "occurred_at": confirmed_on,
                "amount": "30.00",
                "note": "HTTP 合成缴款回执",
                "confirmed": True,
            },
        )
        assert pay_resp.status_code == 201, pay_resp.text

        csv_content = (
            "return_id,receipt_type,external_ref,occurred_at,amount,note\n"
            f"{return_body['id']},filing,HTTP-IMPORT-0001,{confirmed_on},30.00,导入合成回执\n"
        )
        import_resp = client.post(
            "/api/tax-workbench/receipts/import",
            headers=reviewer,
            json={
                "book_id": book_id,
                "filename": "receipts-http.csv",
                "content": csv_content,
                "idempotency_key": "e1e4-http-import-0001",
                "confirmed": True,
            },
        )
        assert import_resp.status_code == 200, import_resp.text
        assert import_resp.json()["batch"]["receipt_count"] == 1

        variance = client.post(
            "/api/tax-workbench/variances",
            headers=reviewer,
            json={"book_id": book_id, "return_id": return_body["id"], "reason": "HTTP 差异复算"},
        )
        assert variance.status_code == 201, variance.text
        assert variance.json()["variance"]["status"] == "clean"

        # 读取接口与下钻。
        for path in (
            "/api/tax-workbench/overview",
            "/api/tax-workbench/templates",
            "/api/tax-workbench/templates/" + vat_template_id,
            "/api/tax-workbench/returns",
            "/api/tax-workbench/receipts",
            "/api/tax-workbench/receipt-batches",
            "/api/tax-workbench/variances",
        ):
            resp = client.get(path, params={"book_id": book_id}, headers=accountant)
            assert resp.status_code == 200, (path, resp.text)

        # 政策问答：2026-10 有依据条目→引用应答；无依据税种→明确拒答。
        grounded = client.post(
            "/api/tax-policy/qa",
            headers=accountant,
            json={"book_id": book_id, "question": "2026年10月附加税税率是多少？"},
        )
        assert grounded.status_code == 200, grounded.text
        grounded_body = grounded.json()
        assert grounded_body["code"] == "policy_grounded", grounded_body
        assert grounded_body["matched_entry"]["entry_id"] == entry_id
        assert grounded_body["model_used"] is False
        assert grounded_body["calculation_performed"] is False
        assert grounded_body["taxpayer_source"] == "tax_profile"
        assert "合成测试文号" in grounded_body["answer"]
        assert "模型不选择税率" in grounded_body["boundary"]
        refused = client.post(
            "/api/tax-policy/qa",
            headers=accountant,
            json={"book_id": book_id, "question": "2026年10月印花税税率是多少？"},
        )
        assert refused.status_code == 200, refused.text
        assert refused.json()["code"] in {"policy_missing_basis", "policy_not_effective"}
        assert refused.json()["status"] == "refused"
        assert refused.json()["citations"] == []
        assert refused.json()["model_used"] is False

        all_audit = client.get(
            f"/api/tax-policy/entries/{entry_id}/references",
            params={"book_id": book_id},
            headers=accountant,
        )
        assert all_audit.status_code == 200
        assert all_audit.json()["entry"]["entry_id"] == entry_id
        assert any(
            item["id"] == surtax_basis.json()["basis"]["id"]
            for item in all_audit.json()["basis_versions"]
        )


def _boundary_texts(body):
    """Flatten boundary notes regardless of whether they are strings or dicts."""
    boundary = body.get("boundary")
    texts = []
    if isinstance(boundary, str):
        texts.append(boundary)
    elif isinstance(boundary, dict):
        texts.extend(str(value) for value in boundary.values())
    elif isinstance(boundary, list):
        for item in boundary:
            if isinstance(item, str):
                texts.append(item)
            elif isinstance(item, dict):
                texts.extend(str(value) for value in item.values())
    return texts
