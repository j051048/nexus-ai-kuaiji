"""OPT02 FIX01 金样回归：OA 已付维修费/保险费不得重复付款，原件关联与记账正常。

复用 C5 合成出租车月金样例（全虚构数据、临时 SQLite）。金样运行后重开同一库，
只走服务层（无 HTTP/真实 OA/银行）验证：
- 已付维修 120.00、保险 80.00 两笔 OA 付款有稳定来源、已付金额与原件链接；
- 尝试为已付 OA 条目生成付款指令被拒绝，不新增付款指令、不占用来来源余额；
- 已付条目仍可生成记账单据并完成复核、凭证复核入账，且全程不产生付款指令。
"""

from __future__ import annotations

import hashlib
import json

import pytest

from app.accounting.database import Database
from app.accounting.domain import AccountingError, Actor
from app.connectors.service import ConnectorService
from app.documents.models import (
    DocumentApprove,
    DocumentSubmit,
    DocumentVoucherRequest,
    DocumentVoucherReview,
)
from app.documents.payment_ledger import (
    PaymentLedgerDocumentRequest,
    PaymentLedgerPaymentOrderRequest,
    PaymentLedgerService,
)
from app.documents.service import DocumentService
from app.treasury.service import PaymentService
from taxi_golden_sample import run_golden


def _golden_context(db_path):
    run_golden(db_path)
    db = Database(db_path)
    with db.transaction(actor=None) as conn:
        book = dict(
            conn.execute(
                "SELECT id, firm_id, company_id, period FROM books ORDER BY rowid LIMIT 1"
            ).fetchone()
        )
        firm_id = book["firm_id"]
        orders_before = [
            dict(row)
            for row in conn.execute(
                "SELECT id, status, maker_user_id, approver_user_id, funding_source_id, "
                "payee, amount_cents FROM payment_orders WHERE book_id=? ORDER BY id",
                (book["id"],),
            ).fetchall()
        ]
        paid_entries = [
            dict(row)
            for row in conn.execute(
                "SELECT * FROM payment_ledger_entries WHERE book_id=? "
                "AND source_ref LIKE 'weaver_oa_paid:%' ORDER BY source_ref",
                (book["id"],),
            ).fetchall()
        ]
        paid_sources = {
            row["id"]: dict(row)
            for row in conn.execute(
                "SELECT * FROM payment_sources WHERE book_id=? AND source_status='already_paid' "
                "ORDER BY source_key",
                (book["id"],),
            ).fetchall()
        }
    return {
        "db": db,
        "book": book,
        "firm_id": firm_id,
        "owner": Actor("taxi-owner", firm_id),
        "maker": Actor("taxi-maker", firm_id),
        "reviewer": Actor("taxi-reviewer", firm_id),
        "cashier": Actor("taxi-cashier", firm_id),
        "orders_before": orders_before,
        "paid_entries": paid_entries,
        "paid_sources": paid_sources,
    }


def _orders(db, book_id):
    with db.transaction(actor=None) as conn:
        return [
            dict(row)
            for row in conn.execute(
                "SELECT id, status, maker_user_id, approver_user_id, funding_source_id, "
                "payee, amount_cents FROM payment_orders WHERE book_id=? ORDER BY id",
                (book_id,),
            ).fetchall()
        ]


def test_golden_paid_oa_entries_have_stable_sources_and_original_links(tmp_path):
    case = _golden_context(tmp_path / "golden-paid.db")
    entries = case["paid_entries"]
    assert len(entries) == 2
    by_ref = {entry["source_ref"]: entry for entry in entries}
    assert set(by_ref) == {
        "weaver_oa_paid:FK-202610-001",
        "weaver_oa_paid:FK-202610-002",
    }
    maintenance = by_ref["weaver_oa_paid:FK-202610-001"]
    insurance = by_ref["weaver_oa_paid:FK-202610-002"]
    assert (maintenance["supplier_name"], int(maintenance["amount_cents"])) == (
        "合成历史维修商",
        12000,
    )
    assert (insurance["supplier_name"], int(insurance["amount_cents"])) == (
        "合成历史保险商",
        8000,
    )
    # 原 OA 链接与事件标识保持，未关联任何付款指令。
    assert maintenance["source_url"] == "https://oa.example.test/paid/001"
    assert insurance["source_url"] == "https://oa.example.test/paid/002"
    assert maintenance["payment_order_id"] is None
    assert insurance["payment_order_id"] is None
    assert maintenance["status"] == "imported"
    assert insurance["status"] == "imported"

    # 稳定来源键覆盖 OA 已付两笔，结算状态为已付且已付金额等于核准金额。
    sources = case["paid_sources"]
    assert len(sources) == 2
    by_key = {row["source_key"]: row for row in sources.values()}
    assert set(by_key) == {"oa_approval:SP-202610-001", "oa_approval:SP-202610-002"}
    for key, entry, amount in (
        ("oa_approval:SP-202610-001", maintenance, 12000),
        ("oa_approval:SP-202610-002", insurance, 8000),
    ):
        source = by_key[key]
        assert source["id"] == entry["funding_source_id"]
        assert source["source_type"] == "oa_paid_list"
        assert source["approval_status"] == "approved"
        assert source["source_status"] == "already_paid"
        assert source["settlement_status"] == "paid"
        assert int(source["approved_amount_cents"]) == amount
        assert int(source["paid_amount_cents"]) == amount

    # 金样既有两笔付款指令只对应两份可付的 payment_request 来源。
    assert len(case["orders_before"]) == 2
    payable_ids = {row["id"] for row in _payable_sources(case)}
    assert len(payable_ids) == 2
    assert payable_ids.isdisjoint({row["id"] for row in sources.values()})
    assert {order["funding_source_id"] for order in case["orders_before"]} == payable_ids

    # 原始 connector 链接仍指向这两条台账记录。
    connector = ConnectorService(case["db"])
    records = connector.list_records(
        case["owner"],
        case["book"]["company_id"],
        channel="weaver_oa_paid",
        book_id=case["book"]["id"],
    )["records"]
    linked = {record["external_key"]: record["links"][0]["entity_id"] for record in records}
    assert linked == {
        "FK-202610-001": maintenance["id"],
        "FK-202610-002": insurance["id"],
    }


def _payable_sources(case):
    with case["db"].transaction(actor=None) as conn:
        return [
            dict(row)
            for row in conn.execute(
                "SELECT id FROM payment_sources WHERE book_id=? AND source_status='payable'",
                (case["book"]["id"],),
            ).fetchall()
        ]


@pytest.mark.parametrize("paid_index", [0, 1])
def test_golden_paid_oa_entry_cannot_create_payment_order(tmp_path, paid_index):
    case = _golden_context(tmp_path / f"golden-paid-order-{paid_index}.db")
    entry = case["paid_entries"][paid_index]
    ledger = PaymentLedgerService(
        case["db"],
        DocumentService(case["db"]),
        None,
        PaymentService(case["db"]),
    )
    with pytest.raises(AccountingError) as blocked:
        ledger.create_payment_order(
            case["cashier"],
            case["book"]["id"],
            entry["id"],
            PaymentLedgerPaymentOrderRequest(expected_version=int(entry["version"])),
        )
    assert "已付款" in blocked.value.detail or "不允许生成付款指令" in blocked.value.detail
    assert _orders(case["db"], case["book"]["id"]) == case["orders_before"]
    with case["db"].transaction(actor=None) as conn:
        after = dict(
            conn.execute(
                "SELECT * FROM payment_ledger_entries WHERE id=?", (entry["id"],)
            ).fetchone()
        )
        source = dict(
            conn.execute(
                "SELECT * FROM payment_sources WHERE id=?", (entry["funding_source_id"],)
            ).fetchone()
        )
    assert after["status"] == "imported"
    assert after["payment_order_id"] is None
    assert int(after["version"]) == int(entry["version"])
    assert int(source["paid_amount_cents"]) == int(entry["amount_cents"])
    assert int(source["paid_amount_cents"]) == int(source["approved_amount_cents"])
    assert source["settlement_status"] == "paid"
    assert source["source_status"] == "already_paid"


def test_golden_paid_oa_entry_can_be_bookkept_without_new_payment(tmp_path):
    """已付 OA 维修/保险条目仍能生成记账单据、独立复核并过账凭证，且不新增付款指令。"""
    case = _golden_context(tmp_path / "golden-paid-bookkeep.db")
    db = case["db"]
    book_id = case["book"]["id"]
    documents = DocumentService(db)
    ledger = PaymentLedgerService(db, documents, None, PaymentService(db))

    # 金样只构造支付台账；先登记独立复核签认的已付清单证据，覆盖本月已付建单前置条件。
    from uuid import uuid4

    review = {
        "slips": ["golden-paid-slip"],
        "entries": {entry["id"]: int(entry["version"]) for entry in case["paid_entries"]},
        "amount": sum(int(entry["amount_cents"]) for entry in case["paid_entries"]),
        "rows": [],
        "originator": "taxi-maker",
    }
    with db.transaction(write=True, actor=None) as conn:
        conn.execute(
            "INSERT INTO month_end_evidence(id,firm_id,company_id,book_id,period,kind,revision,step,actor_id,created_at,digest,source_b64,result_json) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                uuid4().hex,
                case["book"]["firm_id"],
                case["book"]["company_id"],
                book_id,
                case["book"]["period"],
                "paid",
                1,
                "sign",
                case["reviewer"].user_id,
                "2026-10-31T00:00:00+00:00",
                hashlib.sha256(b"golden-paid-signoff").hexdigest(),
                "",
                json.dumps(review, ensure_ascii=False),
            ),
        )

    for entry in case["paid_entries"]:
        created = ledger.create_document(
            case["maker"],
            book_id,
            entry["id"],
            PaymentLedgerDocumentRequest(
                expected_version=int(entry["version"]),
                summary=f"历史 OA 已付记账 {entry['source_ref']}",
            ),
        )
        assert created["entry"]["status"] == "document_created"
        document = created["document"]
        assert document["document_type"] == "payment_ledger"
        assert document["status"] == "draft"
        assert int(document["total_amount_cents"]) == int(entry["amount_cents"])

        submitted = documents.submit(
            case["maker"],
            book_id,
            document["id"],
            DocumentSubmit(expected_version=int(document["version"])),
        )
        assert submitted["status"] == "submitted"
        approved = documents.approve(
            case["reviewer"],
            book_id,
            document["id"],
            DocumentApprove(
                expected_version=int(submitted["version"]),
                note="已付 OA 原始凭据与金额一致，独立复核通过",
            ),
        )
        assert approved["status"] == "approved"
        requested = documents.generate_voucher(
            case["maker"],
            book_id,
            document["id"],
            DocumentVoucherRequest(expected_version=int(approved["version"])),
        )
        assert requested["vouchers"]["generation"]["status"] == "pending"
        posted = documents.review_voucher(
            case["reviewer"],
            book_id,
            document["id"],
            DocumentVoucherReview(
                expected_version=int(requested["version"]),
                reason="已付 OA 记账凭证复核无误",
            ),
        )
        assert posted["vouchers"]["generation"]["status"] == "posted"
        assert posted["vouchers"]["generation"]["voucher"]["status"] == "posted"

    # 全程没有因已付条目新增付款指令，来源与台账状态仍保持已付、无指令关联。
    assert _orders(db, book_id) == case["orders_before"]
    with db.transaction(actor=None) as conn:
        for entry in case["paid_entries"]:
            after = dict(
                conn.execute(
                    "SELECT * FROM payment_ledger_entries WHERE id=?", (entry["id"],)
                ).fetchone()
            )
            assert after["document_id"]
            assert after["payment_order_id"] is None
            source = dict(
                conn.execute(
                    "SELECT * FROM payment_sources WHERE id=?", (entry["funding_source_id"],)
                ).fetchone()
            )
            assert source["source_status"] == "already_paid"
            assert source["settlement_status"] == "paid"
            assert int(source["paid_amount_cents"]) == int(entry["amount_cents"])
            linked_orders = conn.execute(
                "SELECT COUNT(*) FROM payment_orders WHERE funding_source_id=?",
                (entry["funding_source_id"],),
            ).fetchone()[0]
            assert linked_orders == 0
