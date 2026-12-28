"""The reserved business source must never qualify as a low-risk bank draft."""

from uuid import uuid4

from app.accounting.models import BookCreate
from app.accounting.seed import LOCAL_ACTOR
from test_batch_review import case, draft, preparer, preview  # noqa: F401


def test_original_sheet_review_projection_keeps_group_identity_and_bank_id_is_not_proof(case):
    accounting, review = case
    book = accounting.create_book(LOCAL_ACTOR, BookCreate(name="原表分类", period="2026-10"))
    bid = book["id"]
    envelope_id = uuid4().hex
    prefix = f"fsc-original:{envelope_id}:"
    bank = draft(case, book=bid, external_id=prefix + "2")
    source_id, draft_id = uuid4().hex, uuid4().hex
    maker = preparer(case, bid)
    with accounting.db.transaction(
        write=True, actor=maker, company_id=book["company_id"], write_scope="company"
    ) as conn:
        conn.execute(
            "INSERT INTO sources(id,book_id,external_id,source_name,date,description,counterparty,"
            "amount_cents,direction,evidence_ref,fingerprint,source_kind) "
            "VALUES(?,?,?,'原表','2026-10-15','分组汇总','',100,'expense','待核对',?,'business')",
            (source_id, bid, prefix + "0", "a" * 64),
        )
        conn.execute(
            "INSERT INTO drafts(id,book_id,source_id,description,explanation) "
            "VALUES(?,?,?,'分组汇总','测试原表来源')",
            (draft_id, bid, source_id),
        )
        conn.executemany(
            "INSERT INTO draft_lines VALUES(?,?,?,?,?,?)",
            [(draft_id, bid, 0, "6602.02", 100, 0), (draft_id, bid, 1, "1002", 0, 100)],
        )
    assert [r["draft_id"] for r in review.list_drafts(LOCAL_ACTOR, risk="low")["items"]] == [
        bank["draft_id"]
    ]
    items = review.list_drafts(LOCAL_ACTOR, template="original_sheet")["items"]
    assert len(items) == 1 and items[0]["risk"] != "low"
    snapshot = preview(case, [{"book_id": bid, "draft_id": draft_id, "expected_version": 1}])[
        "items"
    ][0]
    for item in (items[0], snapshot):
        assert item["template"] == "original_sheet"
        assert item["original_sheet"] == {"envelope_id": envelope_id, "group_index": 0}
    assert "original_sheet" not in preview(case, [bank])["items"][0]


def test_sheet_freeze_needs_fresh_separation_and_same_approved_batch():
    from app.accounting.review import _sheet_freeze_ready

    book = {"id": "b", "period_status": "open", "permissions": {"review": True, "export": False}}
    item = {
        "template": "original_sheet",
        "book_id": "b",
        "draft_id": "d",
        "original_sheet": {"envelope_id": "a" * 32, "group_index": 0},
        "review_responsibility": {"mode": "independent"},
    }
    result = {"book_id": "b", "status": "succeeded", "approved_ids": ["d"]}
    assert _sheet_freeze_ready(book, True, [item], result)
    assert not _sheet_freeze_ready(book, False, [item], result)
    for change in (
        {"period_status": "closed"},
        {"permissions": {"review": False, "export": False}},
        {"permissions": {"review": True, "export": True}},
    ):
        assert not _sheet_freeze_ready(book | change, True, [item], result)
    for change in (
        {"template": "bank"},
        {"book_id": "other"},
        {"draft_id": "other"},
        {"review_responsibility": {"mode": "single_operator"}},
    ):
        assert not _sheet_freeze_ready(book, True, [item | change], result)
    assert not _sheet_freeze_ready(book, True, [item], result | {"status": "failed"})
    assert not _sheet_freeze_ready(book, True, [item], result | {"approved_ids": ["d", "d"]})
    other = item | {"draft_id": "d2", "original_sheet": {"envelope_id": "b" * 32, "group_index": 1}}
    assert not _sheet_freeze_ready(
        book, True, [item, other], result | {"approved_ids": ["d", "d2"]}
    )
