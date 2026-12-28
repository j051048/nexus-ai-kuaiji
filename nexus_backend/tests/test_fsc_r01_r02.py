"""FSC-R01/02: repeat the original-sheet checks beyond the preview endpoint."""

from types import SimpleNamespace

import pytest

from app.accounting.domain import AccountingError
from app.accounting.models import DraftUpdate, ExportRequest
from app.accounting.review import ReviewService
from app.accounting.review_models import ReviewConfirmRequest, ReviewPreviewRequest
from app.business.storage import AttachmentStore
from app.fsc.imports import FscImportService
from app.fsc.sheet_vouchers import SheetSelection, SheetVouchers, _file
from app.posting.models import PostDraft
from test_b04_pilot import setup_b03
from test_business import business  # noqa: F401
from test_industry_period import MEDIA
from test_sheet_voucher_flow import SHEET, team


def fixture(c, tmp_path, recipe="taxi"):
    bid = c.book["id"]
    roles = team(c.db, c.manager, bid)
    c.ledger.sheet_storage = store = AttachmentStore(tmp_path / "originals")
    imports = FscImportService(c.db, storage=store)
    flow = SheetVouchers(imports, c.ledger)
    csv = {
        "taxi": SHEET,
        "media_schedule": MEDIA,
        "management": "日期,部门,关联方,金额\n2026-10-04,财务部,乙单位,12.04\n合计,,,12.04",
    }[recipe]
    args = roles["D"], bid, recipe, "test.csv", "text/csv", csv.encode()
    reg = imports.original_sheet(*args, imports.original_sheet(*args)["fingerprint"])[
        "registration"
    ]
    imports.confirm(roles["E"], reg["id"], 1, expected_fingerprint=reg["fingerprint"])
    with c.db.transaction(actor=roles["E"]) as conn:
        meta = _file(conn, imports._row(conn, roles["E"], reg["id"]))
    choice = (
        SheetSelection(debit="1122", credit="6001")
        if recipe == "media_schedule"
        else SheetSelection(debit="1002", credit="1122")
    )
    if recipe == "management":
        choice = SheetSelection(debit="6602.02", credit="1002")
    make = roles["B"], bid, reg["id"], choice
    return SimpleNamespace(
        **roles,
        db=c.db,
        bid=bid,
        ledger=c.ledger,
        flow=flow,
        make=make,
        original=store._path(meta["storage_key"]),
        review=ReviewService(c.db, c.ledger),
    )


def issue(f):
    token = f.flow.prepare(*f.make)["fingerprint"]
    return f.flow.prepare(*f.make, token)["items"][0]["draft_id"]


def update(f, actor, draft, debit="1002", credit="1122", amount="12.04", *, version=1):
    return f.ledger.update_draft(
        actor,
        f.bid,
        draft,
        DraftUpdate(
            expected_version=version,
            description="按原表核对收款分录",
            correction_reason="修正单据对应科目",
            lines=[
                dict(account_code=debit, debit=amount, credit="0.00"),
                dict(account_code=credit, debit="0.00", credit=amount),
            ],
        ),
    )


def preview(f, draft, version):
    return f.review.preview(
        f.E,
        ReviewPreviewRequest(items=[dict(book_id=f.bid, draft_id=draft, expected_version=version)]),
    )


def approve(f, draft, version=1):
    pre = preview(f, draft, version)
    assert pre["items"][0]["ready"], pre
    result = f.review.confirm(
        f.E, pre["id"], ReviewConfirmRequest(idempotency_key="review-" + draft)
    )
    assert result["approved_count"] == 1
    return ExportRequest(draft_ids=[draft], idempotency_key="freeze-" + draft)


def exercise_roles(f):
    draft = issue(f)
    for actor in (f.C, f.D):
        with f.db.transaction(actor=actor) as conn:
            book = f.ledger.access.book(conn, actor, f.bid)
            assert book["permissions"]["edit"] and not book["permissions"]["voucher_prepare"]
        with pytest.raises(AccountingError) as rejection:
            update(f, actor, draft)
        assert rejection.value.status == 403
        assert f.ledger.get_draft(f.B, f.bid, draft)["version"] == 1
    first = preview(f, draft, 1)
    edit = update(f, f.B, draft, "1002", "6001")
    assert edit["review_responsibility"]["maker_user_id"] == f.B.user_id
    assert not edit["issues"]
    result = f.review.confirm(
        f.E, first["id"], ReviewConfirmRequest(idempotency_key="old-" + draft)
    )
    assert not result["approved_count"]
    request = approve(f, draft, edit["version"])
    frozen = f.ledger.export(f.E, f.bid, request, freeze_only=True)
    assert "6001" in f.ledger.get_export(f.A, f.bid, frozen["id"])["csv"]


def test_only_preparer_may_edit_and_revision_requires_fresh_review(business, tmp_path):
    exercise_roles(fixture(business, tmp_path))


def exercise_accounts(f, debit, credit, amount):
    draft = issue(f)
    with pytest.raises(AccountingError) as mismatch:
        update(f, f.B, draft, debit, credit, amount)
    assert mismatch.value.status == 409
    assert f.ledger.get_draft(f.E, f.bid, draft)["version"] == 1


@pytest.mark.parametrize(
    "recipe,debit,credit,amount",
    [
        ("taxi", "1122", "1002", "12.04"),
        ("media_schedule", "1002", "6001", "33.34"),
        ("media_schedule", "1122", "2202", "33.34"),
        ("taxi", "1122", "1122", "12.04"),
        ("taxi", "1002", "1122", "11.00"),
    ],
)
def test_final_legs_must_obey_same_recipe_as_issuance(
    business, tmp_path, recipe, debit, credit, amount
):
    exercise_accounts(fixture(business, tmp_path, recipe), debit, credit, amount)


def exercise_damaged(f):
    draft = issue(f)
    request = approve(f, draft)
    frozen = f.ledger.export(f.E, f.bid, request, freeze_only=True)
    intact = f.original.read_bytes()
    f.original.write_bytes(b"damaged after freeze")
    with pytest.raises(AccountingError):
        f.ledger.get_export(f.A, f.bid, frozen["id"])
    with pytest.raises(AccountingError):
        f.ledger.export(f.E, f.bid, request, freeze_only=True)
    f.original.write_bytes(intact)
    assert f.ledger.get_export(f.A, f.bid, frozen["id"])["count"] == 1


def test_archivist_download_and_replay_verify_frozen_origin(business, tmp_path):
    exercise_damaged(fixture(business, tmp_path))


def test_original_damage_after_review_stops_formal_post(business, tmp_path):
    _, posting = setup_b03(business)
    f = fixture(business, tmp_path, "management")
    posting.accounting.sheet_storage = f.ledger.sheet_storage
    draft = issue(f)
    approve(f, draft)
    command = PostDraft(
        command_key="post-" + draft,
        expected_version=f.ledger.get_draft(f.E, f.bid, draft)["version"],
        voucher_date="2026-10-04",
    )
    intact = f.original.read_bytes()
    f.original.write_bytes(b"damaged after review")
    with pytest.raises(AccountingError):
        posting.post_draft(f.E, f.bid, draft, command)
    f.original.write_bytes(intact)
    assert posting.post_draft(f.E, f.bid, draft, command)["voucher"]["source_id"] == draft


def test_prior_wrong_direction_not_reviewable(business, tmp_path):
    f = fixture(business, tmp_path)
    draft = issue(f)
    with f.db.transaction(write=True, actor=f.B) as conn:
        # Reconstruct a pending edit accepted by the former generic update endpoint.
        conn.execute("UPDATE drafts SET version=version+1 WHERE id=? AND book_id=?", (draft, f.bid))
        conn.execute(
            "UPDATE draft_lines SET account_code=CASE ordinal WHEN 0 THEN '1122' ELSE '1002' END WHERE draft_id=? AND book_id=?",
            (draft, f.bid),
        )
    row = f.ledger.get_draft(f.E, f.bid, draft)
    receipt = preview(f, draft, row["version"])
    assert not receipt["items"][0]["ready"]
    assert "方向" in str(row["issues"])
    edit = update(f, f.B, draft, version=row["version"])
    approve(f, draft, edit["version"])


def test_lock_during_original_read_stops_issuance(business, tmp_path, monkeypatch):
    from app.fsc import sheet_close

    f = fixture(business, tmp_path)
    token = f.flow.prepare(*f.make)["fingerprint"]
    store = f.ledger.sheet_storage
    read = store.read

    def lock_after_read(meta):
        data = read(meta)
        # Reproduce the interval between the preflight and the company transaction.
        monkeypatch.setattr(sheet_close, "sheet_is_open", lambda conn, book: False)
        return data

    monkeypatch.setattr(store, "read", lock_after_read)
    with pytest.raises(AccountingError, match="内部锁期"):
        f.flow.prepare(*f.make, token)
    state = f.flow.imports.registered_sheet(f.B, f.bid, "taxi")
    assert not state["can_prepare"] and not state["vouchers"]
