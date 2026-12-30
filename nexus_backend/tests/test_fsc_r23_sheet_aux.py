"""Explicit sheet-to-archive bindings, from preview through independent review."""

import pytest

from app.accounting.catalog import CatalogService
from app.accounting.catalog_models import AccountUpdate
from app.accounting.directory import DirectoryService
from app.accounting.domain import AccountingError
from app.accounting.models import DepartmentCreate, DraftUpdate
from app.fsc.sheet_vouchers import SheetSelection
from app.ledgers.models import EntityCreate, EntityUpdate
from app.ledgers.service import LedgersService
from app.posting.models import PostDraft
from test_b04_pilot import setup_b03
from test_business import business  # noqa: F401
from test_fsc_r01_r02 import approve, fixture, preview


def require_aux(c, code, *required):
    catalog = CatalogService(c.db)
    bid = c.book["id"]
    row = next(x for x in catalog.get(c.manager, bid)["accounts"] if x["code"] == code)
    row["expected_version"] = row.pop("version")
    row["auxiliary_requirements"] = list(required)
    catalog.update_account(c.manager, bid, code, AccountUpdate(**row))


def entity(c, code, name, kind="project", book=None):
    return LedgersService(c.db).create_entity(
        c.manager, book or c.book["id"], EntityCreate(kind=kind, code=code, name=name)
    )


def issue_projects(c, tmp_path):
    require_aux(c, "1122", "project")
    f = fixture(c, tmp_path)
    account = f.flow.imports.registered_sheet(f.B, f.bid, "taxi")["accounts"]
    assert any(a["code"] == "1122" for a in account), "带辅助项的科目无法选用"
    with pytest.raises(AccountingError, match="辅助"):
        f.flow.prepare(*f.make)
    choice = SheetSelection(debit="1002", credit="1122", credit_sources={"project": "车牌号"})
    args = (*f.make[:3], choice)
    first = entity(c, "川A12345", "模拟一车")
    with pytest.raises(AccountingError, match="川A12346"):
        f.flow.prepare(*args)
    second = entity(c, "川A12346", "模拟二车")
    plan = f.flow.prepare(*args)
    assert [item["credit_aux"]["project"]["id"] for item in plan["items"]] == [
        first["id"],
        second["id"],
    ]
    assert [item["total_cents"] for item in plan["items"]] == [1204, 805]
    result = f.flow.prepare(*args, plan["fingerprint"])
    assert f.flow.prepare(*args, plan["fingerprint"])["state"] == "replayed"
    draft = result["items"][0]["draft_id"]
    lines = f.ledger.get_draft(f.E, f.bid, draft)["lines"]
    assert not f.ledger.get_draft(f.E, f.bid, draft)["issues"]
    assert lines[0]["auxiliary_values"] == {}
    assert lines[1]["auxiliary_values"] == {"project": first["id"]}
    for wrong in ({}, {"project": second["id"]}):
        with pytest.raises(AccountingError, match="辅助"):
            f.ledger.update_draft(
                f.B,
                f.bid,
                draft,
                DraftUpdate(
                    expected_version=1,
                    description="修正收款",
                    correction_reason="验证不得换车",
                    lines=[
                        dict(account_code="1002", debit="12.04", credit="0.00"),
                        dict(
                            account_code="1122",
                            debit="0.00",
                            credit="12.04",
                            auxiliary_values=wrong,
                        ),
                    ],
                ),
            )
    request = approve(f, draft)
    frozen = f.ledger.export(f.E, f.bid, request, freeze_only=True)
    with pytest.raises(AccountingError):
        f.ledger.get_export(f.B, f.bid, frozen["id"])
    assert first["id"] in f.ledger.get_export(f.A, f.bid, frozen["id"])["csv"]
    LedgersService(c.db).update_entity(
        c.manager,
        f.bid,
        first["id"],
        EntityUpdate(expected_version=1, name="模拟一车", active=False, reason="停用本次合成档案"),
    )
    with pytest.raises(AccountingError):
        f.ledger.get_export(f.A, f.bid, frozen["id"])


def test_project_groups_bound_through_authorized_download(business, tmp_path):
    issue_projects(business, tmp_path)


def test_taxi_receipts_to_project_ledger_and_handoff(business, tmp_path):
    exercise_taxi(business, tmp_path)


def exercise_taxi(c, tmp_path):
    from app.opening.models import AccountCreate, MappingCreate
    from app.opening.service import OpeningService
    from app.tplus.models import ExportBatchCreate, ReceiptSubmit
    from app.tplus.service import TplusService
    from test_d1d3_tplus import _receipt_csv
    from test_fsc_r09_tplus import _sign
    from test_posting_service import ledger_of

    require_aux(c, "1122", "project")
    opening = OpeningService(c.db)
    ar = opening.create_account(
        c.manager,
        AccountCreate(
            ledger_id=ledger_of(c),
            code="1122",
            name="应收账款",
            category="asset",
            normal_balance="debit",
            auxiliary_requirements=["project"],
            effective_from="2026-01",
            effective_to="2026-12",
            reason="合成单车核算",
        ),
    )
    opening.create_mapping(
        c.manager,
        MappingCreate(
            book_id=c.book["id"],
            book_account_code="1122",
            account_id=ar["id"],
            account_version=1,
            reason="合成单车科目映射",
        ),
    )
    _, posting = setup_b03(c)
    f = fixture(c, tmp_path)
    posting.accounting.sheet_storage = f.ledger.sheet_storage
    plates = ["川A12345", "川A12346"]
    projects = [entity(c, plate, "演练车辆" + plate) for plate in plates]
    args = (
        *f.make[:3],
        SheetSelection(debit="1002", credit="1122", credit_sources={"project": "车牌号"}),
    )
    plan = f.flow.prepare(*args)
    made = f.flow.prepare(*args, plan["fingerprint"])
    assert plan["total_cents"] == made["total_cents"] == 2009
    for row, project, amount in zip(made["items"], projects, [1204, 805], strict=True):
        assert row["total_cents"] == amount
        draft = row["draft_id"]
        assert row["credit_aux"]["project"]["id"] == project["id"]
        approve(f, draft)
        posting.post_draft(
            f.E,
            f.bid,
            draft,
            PostDraft(
                command_key="post-" + draft,
                expected_version=f.ledger.get_draft(f.E, f.bid, draft)["version"],
                voucher_date=row["date"],
            ),
        )
        aux = posting.aux_ledger(f.E, f.bid, {"project": project["id"]})["vouchers"]
        assert len(aux) == 1 and aux[0]["credit_cents"] == amount
    bridge = TplusService(c.db)
    request = ExportBatchCreate(**_sign(bridge, f.E, f.bid, "vouchers"))
    with pytest.raises(AccountingError):
        bridge.create_batch(f.B, request)
    detail = bridge.create_batch(f.A, request)
    batch = detail["batch"]
    content = bridge.get_batch_content(f.A, batch["id"])["content"]
    assert all(plate in content for plate in plates)
    items = sorted(detail["items"], key=lambda row: row["debit_cents"])
    responses = []
    for i, (item, cents, money) in enumerate(
        zip(items, [805, 1204], ["8.05", "12.04"], strict=True)
    ):
        assert item["debit_cents"] == item["credit_cents"] == cents
        responses.append(dict(key=item["item_key"], ref=f"TP-TAXI-{i}", debit=money, credit=money))
    data = _receipt_csv(batch["id"], batch["current_version"], batch["content_sha256"], responses)
    receipt = bridge.submit_receipt(
        f.A, batch["id"], ReceiptSubmit(receipt_ref="出租车本机双车回执", content=data)
    )["receipt"]
    assert receipt["result_status"] == "matched" and receipt["external_verified"] is False


def test_scope_ambiguity_and_changed_version(business, tmp_path):
    c = business
    require_aux(c, "1122", "project")
    f = fixture(c, tmp_path)
    entity(c, "川A12345", "别家车辆", book=c.other_book["id"])
    args = (
        *f.make[:3],
        SheetSelection(debit="1002", credit="1122", credit_sources={"project": "车牌号"}),
    )
    with pytest.raises(AccountingError, match="川A12345"):
        f.flow.prepare(*args)
    a = entity(c, "川A12345", "甲车")
    entity(c, "川A12346", "乙车")
    plan = f.flow.prepare(*args)
    LedgersService(c.db).update_entity(
        c.manager,
        f.bid,
        a["id"],
        EntityUpdate(expected_version=1, name="更新后的甲车", active=True, reason="测试预览失效"),
    )
    with pytest.raises(AccountingError, match="预览"):
        f.flow.prepare(*args, plan["fingerprint"])
    entity(c, "OTHER", "川A12345")
    with pytest.raises(AccountingError, match="川A12345"):
        f.flow.prepare(*args)


def test_management_posts_and_traces_auxiliary_balance(business, tmp_path):
    exercise_management(business, tmp_path)


def test_auxiliary_recheck_cannot_replace_review_or_change_archive(business, tmp_path):
    exercise_management(business, tmp_path, recheck=True)


def exercise_management(c, tmp_path, recheck=False):
    from app.tplus.models import ExportBatchCreate, ReceiptSubmit
    from app.tplus.service import TplusService
    from test_d1d3_tplus import _receipt_csv
    from test_fsc_r09_tplus import _sign

    require_aux(c, "6602.02", "department", "counterparty")
    _, posting = setup_b03(c)
    f = fixture(c, tmp_path, "management")
    posting.accounting.sheet_storage = f.ledger.sheet_storage
    party = entity(c, "ORG02", "乙单位", "counterparty")
    dept = DirectoryService(c.db).create_department(
        c.manager, c.book["company_id"], DepartmentCreate(name="财务部")
    )
    args = (
        *f.make[:3],
        SheetSelection(
            debit="6602.02",
            credit="1002",
            debit_sources={"department": "部门", "counterparty": "关联方"},
        ),
    )
    plan = f.flow.prepare(*args)
    draft = f.flow.prepare(*args, plan["fingerprint"])["items"][0]["draft_id"]
    expected = {"department": dept["id"], "counterparty": party["id"]}
    assert f.ledger.get_draft(f.E, f.bid, draft)["lines"][0]["auxiliary_values"] == expected
    assert preview(f, draft, 1)["items"][0]["ready"]
    if recheck:

        def edit(version):
            LedgersService(c.db).update_entity(
                c.manager,
                f.bid,
                party["id"],
                EntityUpdate(
                    expected_version=version, name="乙单位", active=True, reason="同一档案再次核定"
                ),
            )

        args = (*f.make[:3], draft)
        edit(1)
        assert not preview(f, draft, 1)["items"][0]["ready"]
        registered = f.flow.imports.registered_sheet(f.B, f.bid, "management")
        assert registered["vouchers"][0]["can_recheck_aux"]
        check = f.flow.recheck_aux(*args)
        assert check["changes"][0]["current"]["version"] == 2
        with pytest.raises(AccountingError):
            f.flow.recheck_aux(f.E, *args[1:], check["fingerprint"])
        edit(2)
        with pytest.raises(AccountingError, match="重新核对"):
            f.flow.recheck_aux(*args, check["fingerprint"])
        check = f.flow.recheck_aux(*args)
        updated = f.flow.recheck_aux(*args, check["fingerprint"])
        assert updated["version"] > 1
        assert f.ledger.get_draft(f.E, f.bid, draft)["status"] == "draft"
        with pytest.raises(AccountingError):
            f.flow.recheck_aux(*args, check["fingerprint"])
        approve(f, draft, updated["version"])
        edit(3)
        check = f.flow.recheck_aux(*args)
        f.flow.recheck_aux(*args, check["fingerprint"])
        from app.accounting.models import ApprovalRequest
        from app.accounting.posting_review import RECHECK

        fresh = f.ledger.get_draft(f.E, f.bid, draft)
        assert fresh["issues"] == [RECHECK]
        request = ApprovalRequest(
            expected_version=fresh["version"],
            expected_posting_fingerprint=fresh["posting_preview"]["fingerprint"],
            expected_policy_version=fresh["review_responsibility"]["policy_version"],
        )
        with pytest.raises(AccountingError):
            f.ledger.approve(f.B, f.bid, draft, request)
        assert not f.ledger.approve(f.E, f.bid, draft, request)["issues"]
    else:
        approve(f, draft)
    posting.post_draft(
        f.E,
        f.bid,
        draft,
        PostDraft(
            command_key="post-" + draft,
            expected_version=f.ledger.get_draft(f.E, f.bid, draft)["version"],
            voucher_date="2026-10-04",
        ),
    )
    rows = posting.aux_ledger(f.E, f.bid, expected)["vouchers"]
    assert len(rows) == 1 and rows[0]["debit_cents"] == 1204
    bridge = TplusService(c.db)
    request = ExportBatchCreate(**_sign(bridge, f.E, f.bid, "vouchers"))
    with pytest.raises(AccountingError):
        bridge.create_batch(f.B, request)
    detail = bridge.create_batch(f.A, request)
    batch = detail["batch"]
    content = bridge.get_batch_content(f.A, batch["id"])["content"]
    assert "ORG02" in content and dept["id"] in content and "12.04" in content
    assert len(detail["items"]) == 1
    data = _receipt_csv(
        batch["id"],
        batch["current_version"],
        batch["content_sha256"],
        [dict(key=detail["items"][0]["item_key"], ref="TP-012", debit="12.04", credit="12.04")],
    )
    receipt = bridge.submit_receipt(
        f.A, batch["id"], ReceiptSubmit(receipt_ref="本机模拟回执", content=data)
    )["receipt"]
    assert receipt["result_status"] == "matched"
    assert receipt["external_verified"] is False
