import pytest
from app.accounting.domain import AccountingError
from test_business import business  # noqa: F401
from test_opt07_writeoff import case  # noqa: F401
from test_posting_service import approved_draft
from test_tax02_closing import _post, _line
from app.tplus.service import TplusService
from app.tplus.models import ExportBatchCreate
from test_business import approved, handoff
from test_catalog import template
from test_t123_foundation import check_activation, options
from app.posting.service import PostingService
from app.posting.models import PostDraft
from app.opening.models import MappingCreate, AccountRevision
from app.opening.service import OpeningService
from app.opening.foundation import Decision
from policy_fixtures import independent_manager
from app.accounting.catalog import CatalogService
from app.accounting.catalog_models import AccountUpdate
from app.accounting.models import ApprovalRequest
from app.ledgers.service import LedgersService
from app.ledgers.models import EntityCreate


def check_review(case):
    svc, ctx = check_activation(case)
    d = approved_draft(case)
    b = case.book["id"]
    OpeningService(case.db).create_mapping(
        case.manager,
        MappingCreate(
            book_id=b,
            book_account_code="6602.02",
            account_id=ctx["payable"]["id"],
            account_version=1,
            reason="替换科目映射",
            expected_mapping=ctx["expense"]["id"] + ":1",
        ),
    )
    svc.save(case.manager, b, options(expected_version=1))
    other = independent_manager(case.db, case.manager)
    svc.approve(other, b, Decision(expected_version=2, reason="测试同版本复核"))
    posting = PostingService(case.db)
    req = PostDraft(
        command_key="t123-bad-mapping",
        expected_version=d["version"],
        voucher_date="2026-10-15",
        voucher_type="记",
    )

    with pytest.raises(AccountingError, match="重新.*核|重审"):
        posting.post_draft(case.manager, b, d["id"], req)
    current = case.ledger.get_draft(case.manager, b, d["id"])
    preview = current["posting_preview"]
    assert preview["needs_review"]
    assert preview["lines"][0]["code"] == "2202"
    assert preview["lines"][0]["debit_cents"] == 30

    def recheck(actor, fp):
        return case.ledger.approve(
            actor,
            b,
            d["id"],
            ApprovalRequest(expected_version=d["version"], expected_posting_fingerprint=fp),
        )

    with pytest.raises(AccountingError):
        recheck(case.actors["accountant"], "0" * 64)
    with pytest.raises(AccountingError):
        recheck(case.manager, preview["fingerprint"])
    recheck(case.actors["accountant"], preview["fingerprint"])
    posted = posting.post_draft(case.manager, b, d["id"], req)
    assert posted["voucher"]["voucher_no"] == 1
    after = case.ledger.get_draft(case.manager, b, d["id"])
    assert after["posting_preview"]["lines"] == preview["lines"]
    assert not after["posting_preview"]["needs_review"]


def check_word(case):
    svc, ctx = check_activation(case)
    d = approved_draft(case)
    b = case.book["id"]
    posting = PostingService(case.db)
    req = PostDraft(
        command_key="t123-activated",
        expected_version=d["version"],
        voucher_date="2026-10-15",
        voucher_type="收",
    )
    posting.post_draft(case.manager, b, d["id"], req)
    _post(
        case,
        posting,
        [_line(ctx["expense"], debit="23.00"), _line(ctx["bank"], credit="23.00")],
        "t10-test-word-duplicate",
    )

    with case.db.transaction(actor=case.manager) as conn:
        assert [
            (v["voucher_type"], v["voucher_no"])
            for v in conn.execute(
                "SELECT voucher_type, voucher_no FROM vouchers WHERE book_id=? ORDER BY voucher_no",
                (b,),
            ).fetchall()
        ] == [("收", 1), ("记", 2)]
    batch = TplusService(case.db).create_batch(
        case.manager,
        ExportBatchCreate(book_id=b, dataset="vouchers", idempotency_key="t10-word-short"),
    )
    assert len(batch["items"]) == 2


def check_future(case):
    svc, ctx = check_activation(case)
    d = approved_draft(case)
    b = case.book["id"]
    posting = PostingService(case.db)
    req = PostDraft(
        command_key="t123-activated",
        expected_version=d["version"],
        voucher_date="2026-10-15",
        voucher_type="收",
    )
    posting.post_draft(case.manager, b, d["id"], req)
    from app.opening.service import OpeningService
    from app.opening.models import AccountCreate
    from app.opening.foundation import Decision
    from policy_fixtures import independent_manager
    from app.tplus.models import ExportBatchCreate

    s = TplusService(case.db)
    batch = s.create_batch(
        case.manager,
        ExportBatchCreate(book_id=b, dataset="vouchers", idempotency_key="t10-audit-test"),
    )

    OpeningService(case.db).create_account(
        case.manager,
        AccountCreate(
            ledger_id=ctx["ledger_id"],
            code="100201",
            name="下月子科目",
            category="asset",
            normal_balance="debit",
            parent_account_id=ctx["bank"]["id"],
            effective_from="2026-11",
            reason="下月开始拆分账户",
        ),
    )
    overview = svc.overview(case.manager, b)

    assert overview["status"] == "active"
    from test_d1d3_tplus import _receipt_csv, cents_to_money
    from app.tplus.models import ReceiptSubmit

    i = batch["items"][0]
    row = dict(
        key=i["item_key"],
        ref="记-1",
        status="成功",
        debit=cents_to_money(i["debit_cents"]),
        credit=cents_to_money(i["credit_cents"]),
    )
    batch_id = batch["batch"]["id"]
    receipt = ReceiptSubmit(
        receipt_ref="本期回执",
        content=_receipt_csv(batch_id, 1, batch["batch"]["content_sha256"], [row]),
    )

    assert s.submit_receipt(case.manager, batch_id, receipt)["batch"]["id"] == batch_id


@pytest.mark.parametrize("verify", [check_review, check_word, check_future])
def test_formal_controls(business, verify):
    verify(business)


@pytest.mark.parametrize("problem", [None, "duplicate", "inactive", "empty"])
def test_business_project(business, problem):
    case = business
    svc, ctx = check_activation(case)
    b = case.book["id"]
    o = OpeningService(case.db)
    c = CatalogService(case.db)
    a = o.revise_account(
        case.manager,
        ctx["expense"]["id"],
        AccountRevision(
            ledger_id=ctx["ledger_id"],
            expected_version=1,
            code="6602.02",
            name="办公费",
            category="expense",
            normal_balance="debit",
            effective_from="2026-10",
            auxiliary_requirements=["project"],
            reason="项目维度",
        ),
    )
    c.update_account(
        case.manager,
        b,
        "6602.02",
        AccountUpdate(
            code="6602.02",
            name="办公费",
            category="expense",
            normal_balance="debit",
            auxiliary_requirements=["project"],
            expected_version=1,
        ),
    )
    o.create_mapping(
        case.manager,
        MappingCreate(
            book_id=b,
            book_account_code="6602.02",
            account_id=a["id"],
            account_version=2,
            expected_mapping=a["id"] + ":1",
            reason="办公费维度",
        ),
    )
    c.save_template(
        case.manager, b, template(business_type="reimbursement", payment_status="unpaid")
    )
    entity = LedgersService(case.db).create_entity(
        case.manager, b, EntityCreate(kind="project", code="XM01", name="项目甲")
    )

    svc.save(case.manager, b, options(expected_version=1))
    svc.approve(
        independent_manager(case.db, case.manager),
        b,
        Decision(expected_version=2, reason="测试同版本复核"),
    )
    if problem == "duplicate":
        LedgersService(case.db).create_entity(
            case.manager, b, EntityCreate(kind="project", code="XM02", name="项目甲")
        )
    elif problem == "inactive":
        from app.ledgers.models import EntityUpdate

        LedgersService(case.db).update_entity(
            case.manager,
            b,
            entity["id"],
            EntityUpdate(expected_version=1, name="项目甲", active=False, reason="测试停用档案"),
        )
    event = approved(case, project="" if problem == "empty" else "项目甲")
    draft = handoff(case, event)
    from app.intelligence.service import IntelligenceService

    intelligence = IntelligenceService(case.db, None, object())
    for item in intelligence.reconcile(case.actors["accountant"], event["id"])["findings"]:
        if item["severity"] == "blocking" and not item["resolved"]:
            intelligence.resolve(
                case.actors["accountant"],
                item["id"],
                "合成原件已由会计独立核对，确认识别结果与业务一致",
            )
    d = case.ledger.get_draft(case.manager, b, draft["draft_id"])

    if problem:
        assert any("项目" in issue or "辅助" in issue for issue in d["issues"])
        with pytest.raises(AccountingError):
            case.ledger.approve(
                case.actors["accountant"],
                b,
                d["id"],
                ApprovalRequest(expected_version=d["version"]),
            )
        return
    assert d["lines"][0]["auxiliary_values"]["project"] == entity["id"]
    case.ledger.approve(
        case.actors["accountant"], b, d["id"], ApprovalRequest(expected_version=d["version"])
    )
    d = case.ledger.get_draft(case.manager, b, d["id"])

    req = PostDraft(
        command_key="test-approved-project",
        expected_version=d["version"],
        voucher_date="2026-10-15",
        voucher_type="记",
    )

    assert (
        PostingService(case.db).post_draft(case.manager, b, d["id"], req)["voucher"]["voucher_no"]
        == 1
    )


def test_workbook_vehicle_is_not_a_project(case):
    from app.documents.month_end import MonthEnd
    from app.documents.service import DocumentService
    from app.opening.models import AccountCreate
    from month4_samples import sample

    b = case.book["id"]
    with case.db.transaction(actor=case.manager) as conn:
        ledger = conn.execute(
            "SELECT ledger_id FROM ledger_periods WHERE book_id=?", (b,)
        ).fetchone()[0]
    case.opening.create_account(
        case.manager,
        AccountCreate(
            ledger_id=ledger,
            code="6603",
            name="车辆费用",
            category="expense",
            normal_balance="debit",
            effective_from="2026-01",
            reason="测试车辆费用",
            auxiliary_requirements=["project"],
        ),
    )
    s = MonthEnd(DocumentService(case.db))
    bad = s.submit(case.maker, b, sample(code="6603"))
    assert bad["status"] == "blocked" and "项目" in str(bad)
    entity = LedgersService(case.db).create_entity(
        case.manager, b, EntityCreate(kind="project", code="XM01", name="项目甲")
    )
    good = s.submit(case.maker, b, sample(code="6603", revision=1, auxiliary="车001|项目=XM01"))
    assert good["status"] == "ready"
    signed = s.sign(case.reviewer, b, "workbook", good["revision"])
    draft = s.generate(case.maker, b, signed["revision"], signed["digest"])["items"][0]
    with case.db.transaction(actor=case.manager) as conn:
        assert (
            entity["id"]
            in conn.execute(
                "SELECT aux_json FROM periodic_draft_lines WHERE draft_id=? ORDER BY line_no",
                (draft["id"],),
            ).fetchone()[0]
        )

    from app.periodic.models import DraftCommand, DraftPost
    from app.periodic.service import PeriodicService

    svc = PeriodicService(case.db)
    command = DraftCommand(expected_version=draft["version"], reason="复核正式辅助核算档案")
    svc.approve(case.reviewer, draft["id"], command)
    with pytest.raises(AccountingError):
        s.withdraw(case.maker, b, signed["revision"], signed["digest"], "异议退回补充")
    s.withdraw(case.reviewer, b, signed["revision"], signed["digest"], "异议退回补充")
    with pytest.raises(AccountingError):
        s.generate(case.maker, b, signed["revision"], signed["digest"])
    good = s.submit(
        case.maker,
        b,
        sample(code="6603", revision=signed["revision"] + 1, auxiliary="车001|项目=XM01"),
    )
    signed = s.sign(case.reviewer, b, "workbook", good["revision"])
    new = s.generate(case.maker, b, signed["revision"], signed["digest"])["items"][0]
    assert new["id"] != draft["id"]
    doc = svc.approve(case.reviewer, new["id"], command)
    svc.post(
        case.reviewer,
        new["id"],
        DraftPost(
            expected_version=doc["draft"]["version"],
            voucher_date="2026-10-31",
            reason="核对后记账",
            command_key="synthetic-aux-workbook-post",
        ),
    )
    with pytest.raises(AccountingError):
        s.withdraw(case.reviewer, b, signed["revision"], signed["digest"], "禁止修改已记账底稿")


def test_return_unposted_workbook(case):
    from app.documents.month_end import MonthEnd
    from app.documents.service import DocumentService
    from month4_samples import sample

    s = MonthEnd(DocumentService(case.db))
    b = case.book["id"]
    x = s.submit(case.maker, b, sample(code="6602"))
    signed = s.sign(case.reviewer, b, "workbook", x["revision"])
    s.generate(case.maker, b, signed["revision"], signed["digest"])
    with pytest.raises(AccountingError):
        s.withdraw(case.reviewer, b, signed["revision"], "0" * 64, "退回后补资料")
    withdrawn = s.withdraw(case.reviewer, b, signed["revision"], signed["digest"], "退回后补资料")
    assert withdrawn["status"] == "blocked"


def test_explicit_vehicle_driver_contract_check(case):
    from app.documents.month_end import MonthEnd
    from app.documents.service import DocumentService
    from app.opening.models import AccountCreate
    from app.ledgers.models import (
        TransportAssignmentCreate,
        TransportRelationCreate,
        TransportSubjectCreate,
        TransportSubjectUpdate,
    )
    from month4_samples import sample

    bid = case.book["id"]
    mgr = case.manager
    ledger = LedgersService(case.db)
    with case.db.transaction(actor=mgr) as conn:
        lid = conn.execute(
            "SELECT ledger_id FROM ledger_periods WHERE book_id=?", (bid,)
        ).fetchone()[0]
    case.opening.create_account(
        mgr,
        AccountCreate(
            ledger_id=lid,
            code="6603",
            name="车辆费用",
            category="expense",
            normal_balance="debit",
            effective_from="2026-01",
            reason="验证车辆对照",
            auxiliary_requirements=["project", "counterparty"],
        ),
    )
    s = MonthEnd(DocumentService(case.db))
    assert not ledger.transport_overview(case.maker, bid)["can_manage"]
    assert not ledger.transport_overview(case.reviewer, bid)["can_manage"]
    assert ledger.transport_overview(case.manager, bid)["can_manage"]
    project = ledger.create_entity(
        mgr, bid, EntityCreate(kind="project", code="XM01", name="甲项目")
    )
    source = "车001|项目=XM01|往来=CUST-A|车辆=V001|驾驶员=D001|合同=HT01|日期=2026-10-12"

    def upload(rev, value=source):
        return s.submit(case.maker, bid, sample(code="6603", revision=rev, auxiliary=value))

    assert "未核定" in str(upload(0))

    def bind(kind, ext, target):
        obj = ledger.create_transport_subject(
            mgr, bid, TransportSubjectCreate(kind=kind, external_id=ext, display_name=ext)
        )
        ledger.create_transport_relation(
            mgr,
            bid,
            TransportRelationCreate(
                subject_id=obj["id"],
                target_id=target,
                contract_external_id="HT01",
                operating_right="合成核定依据",
                valid_from="2026-10-10",
                valid_to="2026-10-31",
            ),
        )
        return obj["id"]

    vehicle = bind("vehicle", "V001", project["id"])
    with case.db.transaction(actor=mgr) as conn:
        cid = conn.execute(
            "SELECT id FROM company_master_entities WHERE company_id=? AND kind='counterparty' AND code='CUST-A'",
            (case.book["company_id"],),
        ).fetchone()[0]
    driver = bind("driver", "D001", cid)
    ledger.create_transport_assignment(
        mgr,
        bid,
        TransportAssignmentCreate(
            vehicle_id=vehicle,
            driver_id=driver,
            shift="day",
            contract_external_id="HT01",
            valid_from="2026-10-10",
            valid_to="2026-10-31",
        ),
    )
    for n, wrong in enumerate(
        (
            source.replace("CUST-A", "CUST-B"),
            source.replace("HT01", "HT02"),
            source.replace("10-12", "10-01"),
            source.replace("10-12", "11-12"),
        ),
        1,
    ):
        assert upload(n, wrong)["status"] == "blocked"
    x = upload(5)
    assert x["status"] == "ready"
    signed = s.sign(case.reviewer, bid, "workbook", x["revision"])
    ledger.update_transport_subject(
        mgr,
        bid,
        driver,
        TransportSubjectUpdate(
            expected_version=1, display_name="已停用司机", active=False, reason="驾驶员退出运输"
        ),
    )
    with pytest.raises(AccountingError):
        s.generate(case.maker, bid, signed["revision"], signed["digest"])
