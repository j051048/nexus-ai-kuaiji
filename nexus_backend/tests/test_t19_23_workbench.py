"""Independent checks for counted cards, mixed stock accounts and auxiliary books."""

import pytest
from test_p1_02_document_vouchers import docs  # noqa: F401
from app.accounting.domain import AccountingError
from app.periodic import register
from app.periodic.service import PeriodicService
from test_opt07_writeoff import case  # noqa: F401
from test_t12_t17_close import account, duty, stock, stock_rows
from test_business import business  # noqa: F401


def test_checklist_is_atomic_and_reviewed(case):
    c = case
    duty(c)
    b = c.book["id"]
    svc = register.Register(PeriodicService(c.db))
    cost = account(c, "1601", "固定资产")
    accum = account(c, "1602", "累计折旧", "credit")
    for n in ("A", "B"):
        cmd = register.Change(
            action="new",
            number=n,
            plate="川" + n,
            department="二队",
            evidence="购置单" + n,
            acceptance="验收单" + n,
            cost_account=cost,
            card=dict(
                book_id=b,
                name="车" + n,
                kind="fixed",
                cost="60000.00",
                residual="0.00",
                life_months=60,
                start_period="2026-10",
                reason="核定原值",
                expense_account_id=c.accounts["6602"]["id"],
                expense_account_version=1,
                accum_account_id=accum,
                accum_account_version=1,
            ),
        )
        svc.decide(c.reviewer, b, svc.propose(c.maker, b, cmd)["id"], True)

    def rows():
        return {r["number"]: r for r in svc.view(c.maker, b)["counts"]}

    assert {r["status"] for r in rows().values()} == {"unseen"}

    def submit(second="B", rev=2, actor=c.maker):
        return svc.count(
            actor,
            b,
            register.CountBatch(
                evidence="盘点表PD1002",
                items=[
                    dict(number="A", revision=2, action="count"),
                    dict(number=second, revision=rev, action="loss", reason="未见实物，车队核对中"),
                ],
            ),
        )

    for kw in [dict(second=" a "), dict(rev=1), dict(second="X"), dict(actor=c.viewer)]:
        with pytest.raises(AccountingError):
            submit(**kw)
        assert rows()["A"]["revision"] == 2
    a, bad = submit()["items"]
    with pytest.raises(AccountingError):
        submit()
    assert rows()["B"]["status"] == "pending" and rows()["A"]["evidence"] == "盘点表PD1002"
    with pytest.raises(AccountingError):
        svc.decide(c.maker, b, a["id"], True)
    svc.decide(c.reviewer, b, a["id"], True)
    svc.decide(c.reviewer, b, bad["id"], False)
    assert rows()["A"]["status"] == "counted" and rows()["B"]["status"] == "returned"
    with pytest.raises(AccountingError):
        svc.propose(
            c.maker,
            b,
            register.Change(number="A", revision=4, evidence="第二份盘点", action="count"),
        )
    req = register.CountBatch(
        evidence="车队复盘确认",
        items=[dict(number="B", revision=4, action="loss", reason="复盘仍缺失")],
    )
    change = svc.count(c.maker, b, req)["items"][0]
    svc.decide(c.reviewer, b, change["id"], True)
    assert rows()["B"]["status"] == "loss" and rows()["B"]["reason"] == "复盘仍缺失"
    assert all(r["period"] == "2026-10" for r in rows().values())


def test_stock_scope_summary(case):
    c = case
    first = account(c, "1403", "原材料")
    second = account(c, "1405", "库存商品")
    stock(c, first, stock_rows(), approve=False)
    other = stock_rows()
    for line in other:
        line[3] = "二库"
    stock(c, second, other, rev=2, approve=False)
    stock(c, first, stock_rows(), rev=4, approve=False)
    view = register.Register(PeriodicService(c.db)).view(c.reviewer, c.book["id"])
    lines = view["stock_accounts"]
    assert len(lines) == 2
    assert not any(row["eligible"] for row in lines)
    assert {(r["account_id"], r["step"], r["revision"]) for r in lines} == {
        (first, "reject", 6),
        (second, "reject", 4),
    }
    assert next(r for r in lines if r["account_id"] == first)["gaps"]["结存"] == 166667


def test_aux_choices_only_used_and_scoped(business):
    from test_t11_formal_controls import test_business_project
    from app.posting.service import PostingService

    test_business_project(business, None)
    svc = PostingService(business.db)
    b = business.book["id"]
    view = svc.aux_choices(business.manager, b)
    assert view["scope"]["book_id"] == b
    (project,) = [r for r in view["choices"] if r["kind"] == "project"]
    assert project["name"] == "项目甲" and project["code"] == "XM01"
    entry = svc.aux_ledger(business.manager, b, {"project": project["id"]})["vouchers"][0]
    voucher = svc.voucher_detail(business.manager, entry["voucher_id"])
    (file,) = voucher["originals"]
    assert file["kind"] == "business" and file["id"].startswith("attachment-")
    assert set(file) == {"kind", "id", "name", "owner_id"} and file["name"] == "办公发票.pdf"
    with pytest.raises(AccountingError):
        svc.voucher_detail(business.actors["employee"], entry["voucher_id"])
    with pytest.raises(AccountingError):
        svc.aux_choices(business.actors["employee"], b)


def test_document_original_matches_approved_voucher_bytes(docs, tmp_path):
    from app.documents.attachments import DocumentAttachmentService
    from app.documents.models import DocumentCreate, DocumentSubmit, DocumentApprove
    from app.business.storage import AttachmentStore, validate_attachment
    from app.posting.service import PostingService
    from test_p1_02_document_vouchers import _balanced_lines, _generate_and_post
    from test_plt04_source_originals import pdf

    b = docs.book["id"]
    d = docs.service.create(
        docs.creator,
        b,
        DocumentCreate(
            document_type="income_confirmation",
            document_date="2026-10-15",
            summary="实测追溯",
            counterparty="测试客户",
            lines=_balanced_lines(),
        ),
    )
    store = AttachmentStore(root=tmp_path / "voucher-evidence")
    blobs = DocumentAttachmentService(docs.service, store)
    raw = pdf()
    stored = store.put_original(*validate_attachment("客户合同.pdf", "application/pdf", raw), raw)
    bound = blobs.add(docs.creator, b, d["id"], d["version"], stored)
    submitted = docs.service.submit(
        docs.creator, b, d["id"], DocumentSubmit(expected_version=bound["version"])
    )
    approved = docs.service.approve(
        docs.reviewer,
        b,
        d["id"],
        DocumentApprove(expected_version=submitted["version"], note="已查原件"),
    )
    _, posted = _generate_and_post(docs, approved)
    voucher = posted["vouchers"]["generation"]["voucher"]["id"]
    (file,) = PostingService(docs.db).voucher_detail(docs.reviewer, voucher)["originals"]
    assert file == dict(
        kind="document", name="客户合同.pdf", owner_id=d["id"], id=bound["attachment"]["id"]
    )
    assert blobs.content(docs.reviewer, b, file["owner_id"], file["id"])[1] == raw
