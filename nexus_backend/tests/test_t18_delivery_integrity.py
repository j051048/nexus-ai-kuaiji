"""T18: same frozen voucher, six-sheet and external delivery boundaries."""

import base64
import csv
import io

import pytest

import test_v2_p0_01_caliber_contract as v
from app.accounting.domain import AccountingError
from app.delivery.monthly_models import ExternalEvidenceReview, MonthlyPackageAcknowledge
from app.documents.month_end import MonthEnd, Upload
from app.documents.service import DocumentService
from test_business import business  # noqa: F401
from test_monthly_delivery_package import freeze, ready_case  # noqa: F401
from test_p0_close_dependencies import close_case  # noqa: F401
from test_tax16_external_evidence import (
    enable_external,
    evidence_request,
    MonthlyExternalEvidenceService,
)


def primary(c):
    cid = v._company_id(c)
    service = v.TplusService(c.db)
    service.switch_authority(
        c.manager,
        v.AuthoritySwitchRequest(
            company_id=cid,
            authority="external",
            expected_version=0,
            reason="测试已确认外部主账",
            confirmed=True,
        ),
    )
    v._activate(
        v.FscCaliberService(c.db),
        c.manager,
        v._second_manager(c.db, c.manager),
        cid,
        v._external_report_rule(),
        doc_no="RPT-T18-001",
    )
    return service


def six(c, *, discrepancy=False, revision=0):
    b = c.book["id"]
    api = MonthEnd(DocumentService(c.db))
    rows = list(
        csv.reader(io.StringIO(api.readback_template(c.manager, b)["csv"].lstrip("\ufeff")))
    )

    def upload(rev):
        buf = io.StringIO()
        csv.writer(buf).writerows(rows)
        return api.submit(
            c.manager,
            b,
            Upload(
                kind="external",
                revision=rev,
                data=base64.b64encode(buf.getvalue().encode()).decode(),
            ),
        )

    for row in rows[1:]:
        row[-1] = "0.00"
    sample = upload(revision)
    for row, expected in zip(rows[1:], sample["rows"], strict=True):
        val = expected["internal"] + int(
            discrepancy and expected["sheet"] == "利润表" and expected["account"] == "净利润"
        )
        row[-1] = f"{val / 100:.2f}"
    check = upload(revision + 1)
    if discrepancy:
        assert check["status"] == "blocked"
        return check
    assert check["status"] == "ready"
    return api.sign(c.reviewer, b, "external", revision + 2)


def test_repeated_request_keeps_posted_receipt(ready_case):
    c = ready_case
    api = primary(c)
    first = v._matched_receipt(c)
    second = api.create_batch(
        c.reviewer,
        v.ExportBatchCreate(
            book_id=c.book["id"], dataset="vouchers", idempotency_key="new-key-same-voucher"
        ),
    )
    assert second["batch"]["id"] == first["batch_id"]
    assert second["idempotent_replay"] is True
    assert second["batch"]["status"] == "receipt_matched"


def mapped(c):
    from app.integrations.models import BridgeConfiguration
    from app.integrations.service import FinancialBridgeService

    return FinancialBridgeService(c.db).configure(
        c.manager,
        c.book["id"],
        BridgeConfiguration(
            expected_version=0,
            external_book_id="synthetic-18",
            accounts=[
                dict(local_code="1002", external_code="100201"),
                dict(local_code="2202", external_code="220201"),
            ],
            reason="完整映射",
            idempotency_key="test-spec-map18",
        ),
    )


def test_incomplete_mapping_does_not_leak_local_codes(ready_case):
    c = ready_case
    api = primary(c)
    enable_external(c)
    with pytest.raises(AccountingError, match="外部映射"):
        api.preview_batch(
            c.reviewer,
            v.ExportBatchCreate(
                book_id=c.book["id"], dataset="vouchers", idempotency_key="no-map-batch"
            ),
        )


def test_external_account_codes_in_standard_csv(ready_case):
    c = ready_case
    api = primary(c)
    mapped(c)
    result = api.create_batch(
        c.reviewer,
        v.ExportBatchCreate(
            book_id=c.book["id"], dataset="vouchers", idempotency_key="check-mapping"
        ),
    )
    codes = {
        r["科目编码"]
        for r in csv.DictReader(io.StringIO(result["content"]["content"].lstrip("\ufeff")))
    }
    assert "100201" in codes and "1002" not in codes


@pytest.mark.parametrize("bridge", [False, True])
def test_different_report_cannot_bypass_cent(ready_case, bridge):
    c = ready_case
    primary(c)
    if bridge:
        mapped(c)
        es = MonthlyExternalEvidenceService(c.db)
        record = es.create(c.manager, c.book["id"], evidence_request(c))
        es.review(
            c.reviewer,
            c.book["id"],
            record["id"],
            ExternalEvidenceReview(decision="verified", note="独立核验合成记录"),
        )
    v._matched_receipt(c)
    six(c, discrepancy=True)
    blockers = c.packages.readiness(c.manager, c.book["id"])["blockers"]
    assert {item["code"] for item in blockers} == {"tplus_readback_missing"}
    with pytest.raises(AccountingError, match="六表"):
        freeze(c)


def test_replaced_readback_prevents_after_freeze_release(ready_case):
    c = ready_case
    from app.observability.group_snapshot import GroupSnapshot
    def snapshot():
        board = GroupSnapshot(c.db).read(c.manager, c.book["period"], detail=True)
        return next(r for r in board["units"] if r["company_id"] == c.book["company_id"])
    assert snapshot()["official"] is None
    primary(c)
    v._matched_receipt(c)
    assert snapshot()["official"] is None
    with pytest.raises(AccountingError, match="六表"):
        freeze(c)
    six(c)
    row = snapshot()
    assert row["official"] and row["official"] == row["posted"]
    assert row["reports"][0]["report_id"] == c.report["report"]["id"]
    p = freeze(c)
    target = c.actors["finance"]
    b = c.book["id"]
    assert c.packages.download(target, b, p["id"])
    six(c, discrepancy=True, revision=3)
    assert snapshot()["official"] is None
    with pytest.raises(AccountingError, match="六表"):
        c.packages.download(target, b, p["id"])
    with pytest.raises(AccountingError, match="六表"):
        c.packages.acknowledge(
            target,
            b,
            p["id"],
            MonthlyPackageAcknowledge(manifest_sha256=p["manifest_sha256"], reason="实际收到"),
        )


def test_offline_receipt_never_signs_for_an_online_contact(close_case):
    from app.delivery.monthly_package import MonthlyPackageService
    from app.delivery.handoff import Handoff, Step
    from test_p0_close_dependencies import command
    from app.reports.service import ReportService
    from test_monthly_delivery_package import ReportCommand

    c = close_case
    c.close.review(c.reviewer, c.run["close"]["id"], command())
    c.close.lock(c.reviewer, c.run["close"]["id"], command())
    report = c.report["report"]
    ReportService(c.db).publish(
        c.reviewer,
        report["id"],
        ReportCommand(expected_version=report["version"], reason="发布已复核报表"),
    )
    b = c.book["id"]
    h = Handoff(MonthlyPackageService(c.db))

    def apply(actor, revision, stage, **kwargs):
        return h.apply(
            actor,
            b,
            Step(
                report_id=report["id"],
                report_version=report["version"],
                expected_revision=revision,
                stage=stage,
                note="已核对本期报表",
                **kwargs,
            ),
        )

    fields = dict(
        source="集团OA", recipient="测试单位", reference="OA-20261118", requires_receipt=True
    )
    with pytest.raises(AccountingError):
        apply(c.actors["finance"], 0, "archive", **fields)
    a = apply(c.reviewer, 0, "archive", **fields)
    assert a["stage"] == "archive" and not a["complete"]
    event = a["history"][0]["id"]
    assert h.download(c.manager, b, event).startswith(b"PK")
    with pytest.raises(AccountingError):
        h.download(c.reviewer, b, event)
    with pytest.raises(AccountingError):
        apply(c.reviewer, 1, "unknown")
    assert apply(c.manager, 1, "unknown")["stage"] == "unknown"
    with pytest.raises(AccountingError):
        h.download(c.manager, b, event)
    with pytest.raises(AccountingError):
        apply(c.manager, 2, "unknown")
    with pytest.raises(AccountingError):
        apply(c.manager, 2, "receipt")
    proof = dict(
        filename="原件.csv",
        event_time="2025-11-21T11:50:00+08:00",
        external_number="TX-18",
        original=base64.b64encode("来源,接收单位\n集团OA,测试单位".encode()).decode(),
    )
    assert not apply(c.manager, 2, "handover", **proof)["complete"]
    proof.update(
        external_number="RECEIPT-18",
        original=base64.b64encode("业务编号,结果\nOA-20261118,收到".encode()).decode(),
    )
    assert not apply(c.manager, 3, "receipt", **proof)["complete"]
    with pytest.raises(AccountingError):
        apply(c.manager, 4, "verify")
    assert apply(c.reviewer, 4, "verify")["complete"]
    with c.db.transaction(actor=c.manager) as conn:
        for name in ("monthly_delivery_packages", "monthly_delivery_acknowledgements"):
            assert (
                conn.execute(f"SELECT count(*) FROM {name} WHERE book_id=?", (b,)).fetchone()[0]
                == 0
            )
