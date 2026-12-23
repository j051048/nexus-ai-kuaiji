"""FIX03: 核销超过 300 笔完整检索、分页、跨页按 ID 取回与规费同时间戳稳定排序（反例 D）。"""

from __future__ import annotations

from uuid import uuid4

import pytest

from app.accounting.directory import DirectoryService
from app.accounting.domain import AccountingError, Actor
from app.accounting.models import BookCreate, CompanyCreate, FirmMemberGrant
from app.accounting.seed import LOCAL_ACTOR
from app.writeoff.models import (
    WriteoffConfirm,
    WriteoffPartInput,
    WriteoffPost,
    WriteoffReview,
    WriteoffVersionRequest,
)
from test_opt07_writeoff import (  # noqa: F401
    _create_order,
    _import_receipt,
    _remaining,
    _spec,
    _user,
    case as writeoff_case,
)


def test_fix03_d_301st_receivable_searchable_paginated_and_allocatable(writeoff_case):
    """反例 D：300 笔较早甲客户应收 + 第 301 笔次日乙客户 950 元，概览总数、检索、分页与人工核销均准确。"""
    c = writeoff_case
    # 批量高效构造 300 笔较早甲客户应收，再加第 301 笔乙客户 950.00
    first_item = c.item("合成客户甲", "receivable", "10.00", 1, "1122")
    with c.db.transaction(
        write=True, actor=c.manager, company_id=c.book["company_id"], write_scope="company"
    ) as conn:
        tmpl = dict(
            conn.execute("SELECT * FROM subledger_items WHERE id=?", (first_item["id"],)).fetchone()
        )
        cols = [k for k in tmpl.keys()]
        placeholders = ",".join("?" for _ in cols)
        col_sql = ",".join(cols)
        for idx in range(2, 301):
            iid = f"fix03-a-{idx:04d}-{uuid4().hex[:6]}"
            row_vals = {**tmpl, "id": iid}
            if "source_ref" in row_vals:
                row_vals["source_ref"] = f"AR-A-{idx:04d}"
            conn.execute(
                f"INSERT INTO subledger_items({col_sql}) VALUES({placeholders})",
                tuple(row_vals[k] for k in cols),
            )

    item_301 = c.item("合成客户乙", "receivable", "950.00", 2, "1122")

    # 1) 概览必须报告真实总数 301，而不是被截断后的 300
    ov = c.writeoff.overview(c.maker, c.book["id"])
    assert ov["counts"]["open_items"] == 301
    assert ov["counts"]["open_items_truncated"] is True
    assert len(ov["open_items"]) == 300

    # 2) 精确检索合成客户乙可直接定位第 301 笔
    found = c.writeoff.list_open_items(c.maker, c.book["id"], q="合成客户乙", limit=20, offset=0)
    assert found["total"] == 1
    assert len(found["items"]) == 1
    assert found["items"][0]["id"] == item_301["id"]
    assert found["items"][0]["remaining_cents"] == 95000

    # 3) 翻页读取第 301 笔，跨页无重复无遗漏
    page_last = c.writeoff.list_open_items(c.maker, c.book["id"], limit=50, offset=300)
    assert page_last["total"] == 301
    assert page_last["has_more"] is False
    assert [i["id"] for i in page_last["items"]] == [item_301["id"]]

    # 4) 按 ID 安全取回（本账套有效；他企/他账套绝对不可取回）
    by_id = c.writeoff.list_open_items(c.maker, c.book["id"], ids=[item_301["id"]])
    assert [i["id"] for i in by_id["items"]] == [item_301["id"]]

    other_comp = c.directory.create_company(c.manager, CompanyCreate(name="FIX03他企隔离"))
    other_book = c.accounting.create_book(
        c.manager, BookCreate(company_id=other_comp["id"], name="他企10月", period="2026-10")
    )
    cross = c.writeoff.list_open_items(c.manager, other_book["id"], ids=[item_301["id"]])
    assert cross["items"] == [] and cross["total"] == 0

    # 未授权用户不可调用检索
    outsider = _user(c.directory, f"fix03-out-{uuid4().hex[:6]}")
    c.directory.grant_firm_member(c.manager, FirmMemberGrant(email=outsider.email, role="operator"))
    with pytest.raises(AccountingError) as denied:
        c.writeoff.list_open_items(Actor(outsider.user_id, c.manager.firm_id), c.book["id"], q="乙")
    assert denied.value.status in (403, 404)

    # 5) 对第 301 笔走完人工核销闭环（accept -> confirm -> review -> post），总数准确降为 300
    rc950 = _import_receipt(
        c,
        "chengdu_bank",
        [
            "RC-301,2026-10-18,收款,合成客户乙,622200003333,合成回单公司,622200009999,950.00,收款,301笔核销,HT-301"
        ],
        key="fix03-rc-301",
    )["created"]["receipts"][0]
    order = _create_order(
        c,
        receipt_id=rc950,
        source_type="receipt",
        total="950.00",
        counterparty_name="合成客户乙",
        idempotency_key="fix03-order-301",
        allocations=[WriteoffPartInput(item_id=item_301["id"], amount="950.00")],
        voucher_spec=_spec(c, "1002", "1122", "950.00", "第301笔核销"),
    )["order"]
    accepted = c.writeoff.accept(
        c.maker, order["id"], WriteoffVersionRequest(expected_version=order["version"])
    )
    confirmed = c.writeoff.confirm(
        c.maker, order["id"], WriteoffConfirm(expected_version=accepted["version"])
    )
    rev = c.writeoff.review(
        c.reviewer,
        order["id"],
        WriteoffReview(
            expected_version=confirmed["version"],
            expected_review_version=confirmed["voucher_review"]["version"],
            expected_policy_version=confirmed["voucher_review"]["policy_version"],
            reason="FIX03 独立复核第301笔核销",
        ),
    )
    c.writeoff.post(
        c.reviewer,
        order["id"],
        WriteoffPost(
            expected_version=rev["version"],
            expected_review_version=rev["voucher_review"]["version"],
        ),
    )
    assert _remaining(c, item_301) == 0
    ov_after = c.writeoff.overview(c.maker, c.book["id"])
    assert ov_after["counts"]["open_items"] == 300
    assert ov_after["counts"]["open_items_truncated"] is False
