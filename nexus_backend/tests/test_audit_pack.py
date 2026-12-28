"""P2. A frozen delivery alone does not authorize a packet of private originals."""

import io
import json
from hashlib import sha256
from zipfile import ZipFile

import pytest
from app.accounting.domain import AccountingError
from app.business.storage import AttachmentStore
from app.service_plans.attachments import MaterialAttachmentService
from app.service_plans.models import (
    Generate,
    MaterialReview,
    MaterialSubmit,
    TemplateCreate,
    TemplateItem,
)
from test_business import business  # noqa: F401
from test_d4_voucher_archive import archive, service
from test_monthly_delivery_package import freeze, ready_case, request  # noqa: F401
from test_p0_close_dependencies import close_case  # noqa: F401


def audit(c, store=None):
    from app.archive.audit_pack import AuditPack

    return AuditPack(service(c), store)


def verify_bundle(data, book_id, record):
    with ZipFile(io.BytesIO(data)) as bundle:
        paths = bundle.namelist()
        assert len(paths) == len(set(paths))
        assert {
            "manifest.json",
            "report.xlsx",
            "README.txt",
            "archive/items.json",
            "archive/manifest.json",
            "source/formal_books.json",
            "source/formal_vouchers.json",
            "source/published_report.json",
            "source/account_balances.csv",
            "source/manifest.json",
            "missing.csv",
            "originals.csv",
            "vouchers.csv",
        } <= set(paths)
        manifest = json.loads(bundle.read("manifest.json"))
        assert manifest["book_id"] == book_id
        assert manifest["archive_id"] == record["id"]
        assert manifest["archive_sha256"] == record["manifest_sha256"]
        assert manifest["missing_count"] == record["missing_count"]
        assert manifest["period"] == record["period"]
        assert {row["path"] for row in manifest["files"]} == set(paths) - {"manifest.json"}
        for row in manifest["files"]:
            data = bundle.read(row["path"])
            assert len(data) == row["size_bytes"]
            assert sha256(data).hexdigest() == row["sha256"]
            assert b"storage_key" not in data
        assert "签章" in bundle.read("README.txt").decode()
        with ZipFile(io.BytesIO(bundle.read("report.xlsx"))) as spreadsheet:
            assert "xl/workbook.xml" in spreadsheet.namelist()
        return manifest


@pytest.mark.parametrize(
    "change",
    [
        {"status": "draft"},
        {"review_mode": "single_operator"},
        {"review_maker_id": "reviewer"},
        {"review_reviewer_id": None},
        {"id": "outside-snapshot"},
    ],
)
def test_independent_posted_receipt_required_for_every_voucher(change):
    from app.archive.audit_pack import _independent

    voucher = {
        "id": "inside-snapshot",
        "status": "posted",
        "review_mode": "independent",
        "review_maker_id": "maker",
        "review_reviewer_id": "reviewer",
    }
    with pytest.raises(AccountingError):
        _independent([{**voucher, **change}], [voucher])


def test_readable_voucher_and_original_indexes_preserve_cents_and_escape_formula():
    from app.archive.audit_pack import _original_csv, _voucher_csv

    vouchers = [
        {
            "voucher_date": "2026-10-01",
            "voucher_no": 1,
            "voucher_type": "记",
            "description": "  +危害",
            "id": "v1",
            "source_kind": "draft",
            "source_id": "@unsafe",
            "lines": [
                {
                    "line_no": 1,
                    "name_snapshot": "=cmd",
                    "code_snapshot": "1122",
                    "debit_cents": 1101,
                    "credit_cents": 0,
                }
            ],
        }
    ]
    raw = _voucher_csv(vouchers).decode("utf-8-sig")
    for needle in ("11.01,0.00", "'  +危害", "'@unsafe", "'=cmd"):
        assert needle in raw
    index = _original_csv(
        [{"path": "originals/0001.csv", "id": "\t=WARN", "kind": "material", "sha256": "a" * 64}]
    ).decode("utf-8-sig")
    assert "'\t=WARN" in index and "资料原件" in index


def test_foreign_formula_text_is_not_executed_by_missing_csv():
    from app.archive.audit_pack import _missing_csv

    raw = _missing_csv([{"ordinal": 1, "title": "  =2+1", "reason": "@test"}])
    assert "'  =2+1,'@test" in raw.decode("utf-8-sig")


def test_scope_missing_disclosure_and_audited_download(ready_case):
    c = ready_case
    package = freeze(c)
    record = archive(c)
    svc = audit(c)
    bid = c.book["id"]
    summary = svc.preview(c.manager, bid, record["id"])
    assert summary["voucher_count"] == 1 and summary["missing_count"] == 1
    assert summary["original_count"] == 0 and summary["missing"][0]["reason"]
    content = svc.download(c.manager, bid, record["id"], summary["fingerprint"])
    manifest = verify_bundle(content, bid, record)
    assert manifest["source_sha256"] == package["manifest_sha256"]
    assert manifest["missing_count"] == 1
    with ZipFile(io.BytesIO(content)) as bundle:
        assert "税务" in bundle.read("missing.csv").decode("utf-8-sig")
    with c.db.transaction(actor=c.manager) as conn:
        row = conn.execute(
            "SELECT details FROM audit_events WHERE object_id=? AND action='archive.audit_pack.download'",
            (record["id"],),
        ).fetchone()
        assert json.loads(row["details"])["sha256"] == sha256(content).hexdigest()


def test_no_export_cross_book_and_unchecked_snapshot(ready_case):
    c = ready_case
    freeze(c)
    record = archive(c)
    svc = audit(c)
    bid = c.book["id"]
    summary = svc.preview(c.manager, bid, record["id"])
    for who, book in (
        (c.actors["finance"], bid),
        (c.actors["employee"], bid),
        (c.manager, c.other_book["id"]),
    ):
        with pytest.raises(AccountingError):
            svc.preview(who, book, record["id"])
        with pytest.raises(AccountingError):
            svc.download(who, book, record["id"], summary["fingerprint"])
    with pytest.raises(AccountingError) as exc:
        svc.download(c.manager, bid, record["id"], "0" * 64)
    assert exc.value.status == 409


@pytest.mark.parametrize("change", ["archive", "package"])
def test_archive_or_source_superseded_after_preview(ready_case, change):
    c = ready_case
    freeze(c)
    record = archive(c)
    svc = audit(c)
    bid = c.book["id"]
    preview = svc.preview(c.manager, bid, record["id"])
    if change == "archive":
        archive(c, idempotency_key="next-archive")
    else:
        c.packages.create(c.reviewer, bid, request(c, idempotency_key="next-delivery"))
    with pytest.raises(AccountingError) as exc:
        svc.download(c.manager, bid, record["id"], preview["fingerprint"])
    assert exc.value.status == 409


def with_material(c, tmp_path):
    plans = c.packages.plans
    store = AttachmentStore(tmp_path / "proofs")
    plans.attachments = MaterialAttachmentService(plans, store)
    bid = c.book["id"]
    template = plans.create_template(
        c.manager,
        bid,
        TemplateCreate(
            name="银行材料",
            reason="核对私有原件",
            items=[
                TemplateItem(
                    key="bank", title="银行资料", required=True, assignee_user_id="finance"
                )
            ],
        ),
    )
    plans.generate(
        c.manager, bid, template["id"], Generate(expected_version=1, reason="生成资料请求")
    )
    with c.db.transaction() as conn:
        material = conn.execute(
            "SELECT id FROM material_requests WHERE book_id=?", (bid,)
        ).fetchone()[0]
    original = b"date,income,expense\n2026-10-01,0,100\n"
    saved = store.put_original("statement.csv", "text/csv", original)
    who = c.actors["finance"]
    ref = plans.attachments.add(who, material, 1, saved)["attachment"]["id"]
    plans.submit(
        who,
        material,
        MaterialSubmit(
            expected_version=1, mode="provided", note="交付银行原件", attachment_ids=[ref]
        ),
    )
    plans.review(
        c.reviewer,
        material,
        MaterialReview(expected_version=2, action="accept", reason="独立核实资料"),
    )
    freeze(c)
    return archive(c), store, original


def test_original_preserved_without_storage_paths(ready_case, tmp_path):
    c = ready_case
    record, store, original = with_material(c, tmp_path)
    bid = c.book["id"]
    svc = audit(c, store)
    preview = svc.preview(c.manager, bid, record["id"])
    assert preview["original_count"] == 1 and "storage_key" not in str(preview)
    data = svc.download(c.manager, bid, record["id"], preview["fingerprint"])
    manifest = verify_bundle(data, bid, record)
    with ZipFile(io.BytesIO(data)) as bundle:
        (evidence,) = [i for i in manifest["files"] if i["path"].startswith("originals/")]
        assert bundle.read(evidence["path"]) == original
        assert evidence["kind"] == "material" and evidence["id"]
        index = bundle.read("originals.csv").decode("utf-8-sig")
        assert evidence["id"] in index and evidence["sha256"] in index and evidence["path"] in index


def test_bad_original_or_concurrent_new_version_never_returns_partial_package(
    ready_case, tmp_path, monkeypatch
):
    c = ready_case
    record, store, original = with_material(c, tmp_path)
    bid = c.book["id"]
    svc = audit(c, store)
    preview = svc.preview(c.manager, bid, record["id"])
    monkeypatch.setattr(store, "read", lambda meta: original[:-1] + b"!")
    with pytest.raises(AccountingError) as exc:
        svc.download(c.manager, bid, record["id"], preview["fingerprint"])
    assert exc.value.status == 409

    def changed(meta):
        archive(c, idempotency_key="changed-during-read")
        return original

    monkeypatch.setattr(store, "read", changed)
    with pytest.raises(AccountingError) as exc:
        svc.download(c.manager, bid, record["id"], preview["fingerprint"])
    assert exc.value.status == 409
    with c.db.transaction(actor=c.manager) as conn:
        assert not conn.execute(
            "SELECT 1 FROM audit_events WHERE action='archive.audit_pack.download'"
        ).fetchone()
