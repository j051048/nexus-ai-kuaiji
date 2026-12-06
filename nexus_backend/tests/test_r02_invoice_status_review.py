"""R02: an invoice without a trustworthy status must not become a blue invoice.

The same synthetic invoice is varied only by status.  A receipt is kept as a
control so the invoice-only rule does not leak to other documents.
"""

import io
import json

import pytest
from PIL import Image

from app.accounting.domain import AccountingError
from app.intelligence.requests import OCRRequest
from test_intelligence_workflow import (
    ai_case,
    create_event,
    extract,
    handoff,
    invoice_document,
    propose,
    draft,
)


def _status_issues(detail):
    return [item for item in detail["findings"] if item["code"].endswith("_invoice_status")]


def _extracted(case, document):
    case.provider.document = document
    event = create_event(case)
    run = extract(case, event)
    assert run["status"] == "succeeded", run
    return event


@pytest.mark.parametrize("status", [None, "unknown", "red", "void"])
def test_untrusted_status_is_blocking_and_cannot_be_adopted(ai_case, status):
    document = invoice_document()
    if status is None:
        document.pop("invoice_status")
    else:
        document["invoice_status"] = status
    event = _extracted(ai_case, document)
    detail = ai_case.intelligence.reconcile(ai_case.actors["finance"], event["id"])
    issue = next(item for item in _status_issues(detail))
    assert issue["severity"] == "blocking"
    assert issue["resolved"] is False
    assert issue["payload"]["invoice_status"] == status
    assert "原票" in issue["payload"]["message"]
    receipt = handoff(ai_case, event)
    with pytest.raises(AccountingError) as blocked:
        propose(ai_case, draft(ai_case, receipt["draft_id"])["id"], key=f"r02-{status}-blocked")
    assert blocked.value.status == 409
    assert "核对原票状态" in blocked.value.detail


def test_normal_invoice_and_receipt_are_not_blocked(ai_case):
    normal = _extracted(ai_case, invoice_document())
    detail = ai_case.intelligence.reconcile(ai_case.actors["finance"], normal["id"])
    assert _status_issues(detail) == []
    receipt = handoff(ai_case, normal)
    accepted = propose(ai_case, draft(ai_case, receipt["draft_id"])["id"], key="r02-normal-ok")
    assert accepted["status"] == "succeeded"

    receipt_document = {
        **invoice_document(net_amount=None, tax_amount=None),
        "document_type": "receipt",
    }
    receipt_document.pop("invoice_status", None)
    receipt_event = _extracted(ai_case, receipt_document)
    receipt_detail = ai_case.intelligence.reconcile(ai_case.actors["finance"], receipt_event["id"])
    assert _status_issues(receipt_detail) == []


def test_legacy_result_without_status_can_be_opened_and_needs_review(ai_case):
    event = _extracted(ai_case, invoice_document())
    # Simulate a result saved before the field existed: the stored document has
    # no status and the run carries the old prompt version.  History is not
    # rewritten as "normal", and no finding was ever stored for it.
    with ai_case.db.transaction(write=True) as conn:
        row = conn.execute(
            "SELECT * FROM ai_runs WHERE event_id=? AND status='succeeded'",
            (event["id"],),
        ).fetchone()
        result = json.loads(row["result_json"])
        for document in result["documents"]:
            document.pop("invoice_status", None)
        # Terminal runs are immutable, so history is represented by appending a
        # newer run that still carries the old prompt contract.  Nothing updates
        # or deletes the original row.
        conn.execute(
            "INSERT INTO ai_runs(id,firm_id,company_id,event_id,kind,attachment_id,book_id,draft_id,"
            "input_version,input_fingerprint,idempotency_key,status,result_json,provider,model,"
            "prompt_version,usage_json,error_code,error_detail,created_by,created_at,finished_at,cache_hit) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                "run-r02-legacy",
                row["firm_id"],
                row["company_id"],
                row["event_id"],
                row["kind"],
                row["attachment_id"],
                row["book_id"],
                row["draft_id"],
                row["input_version"],
                row["input_fingerprint"],
                "r02-legacy-historical",
                "succeeded",
                json.dumps(result, ensure_ascii=False),
                row["provider"],
                row["model"],
                "invoice-extraction-facts-v3",
                "{}",
                "",
                "",
                row["created_by"],
                "2099-01-01T00:00:00Z",
                "2099-01-01T00:00:01Z",
                0,
            ),
        )

    opened = ai_case.intelligence.detail(ai_case.actors["finance"], event["id"])
    assert _status_issues(opened), "opening an old result must not silently bless it"
    assert "税率" not in str(opened)

    reconciled = ai_case.intelligence.reconcile(ai_case.actors["finance"], event["id"])
    issue = next(item for item in _status_issues(reconciled) if item.get("id"))
    assert issue["payload"]["invoice_status"] is None

    receipt = handoff(ai_case, event)
    with pytest.raises(AccountingError) as blocked:
        propose(ai_case, draft(ai_case, receipt["draft_id"])["id"], key="r02-legacy-blocked")
    assert blocked.value.status == 409

    with pytest.raises(AccountingError) as denied:
        ai_case.intelligence.resolve(ai_case.actors["employee"], issue["id"], "员工不能确认")
    assert denied.value.status in {403, 404}

    resolved = ai_case.intelligence.resolve(
        ai_case.actors["accountant"],
        issue["id"],
        "已核对原票状态，确认按正常蓝票处理并留存原件",
    )
    assert resolved["resolved"] is True
    accepted = propose(
        ai_case,
        draft(ai_case, receipt["draft_id"])["id"],
        key="r02-legacy-accepted",
    )
    assert accepted["status"] == "succeeded"


def _add_attachment(ai_case, event, filename):
    output = io.BytesIO()
    color = "red" if "红" in filename else "blue" if "补传" in filename else "white"
    Image.new("RGB", (40, 20), color).save(output, "PNG")
    metadata = ai_case.storage.put(filename, "image/png", output.getvalue())
    return ai_case.business.add_attachment(
        ai_case.actors["employee"], event["id"], event["version"], metadata
    )


def _insert_legacy_run(ai_case, run_id, attachment_id):
    with ai_case.db.transaction(write=True) as conn:
        row = conn.execute("SELECT * FROM ai_runs WHERE id=?", (run_id,)).fetchone()
        result = json.loads(row["result_json"])
        for document in result["documents"]:
            document.pop("invoice_status", None)
        conn.execute(
            "INSERT INTO ai_runs(id,firm_id,company_id,event_id,kind,attachment_id,book_id,draft_id,"
            "input_version,input_fingerprint,idempotency_key,status,result_json,provider,model,"
            "prompt_version,usage_json,error_code,error_detail,created_by,created_at,finished_at,cache_hit) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                "run-r02-dual-legacy",
                row["firm_id"],
                row["company_id"],
                row["event_id"],
                row["kind"],
                attachment_id,
                row["book_id"],
                row["draft_id"],
                row["input_version"],
                row["input_fingerprint"],
                "r02-dual-legacy-historical",
                "succeeded",
                json.dumps(result, ensure_ascii=False),
                row["provider"],
                row["model"],
                "invoice-extraction-facts-v3",
                "{}",
                "",
                "",
                row["created_by"],
                "2099-01-01T00:00:00Z",
                "2099-01-01T00:00:01Z",
                0,
            ),
        )


def test_two_attachments_keep_their_own_invoice_status(ai_case):
    second_name = "红字发票.png"
    event = create_event(ai_case)
    first_name = event["attachments"][0]["filename"]
    first_attachment = event["attachments"][0]["id"]
    first_run = extract(ai_case, event)
    _insert_legacy_run(ai_case, first_run["id"], first_attachment)

    event = _add_attachment(ai_case, event, second_name)
    second_attachment = event["attachments"][1]["id"]
    ai_case.provider.document = invoice_document(
        invoice_number="MVP-2026-002", invoice_status="red"
    )
    red_run = ai_case.intelligence.extract(
        ai_case.actors["employee"],
        event["id"],
        OCRRequest(
            attachment_id=second_attachment,
            expected_version=event["version"],
            idempotency_key="r02-dual-red",
        ),
    )
    assert red_run["status"] == "succeeded", red_run

    detail = ai_case.intelligence.reconcile(ai_case.actors["finance"], event["id"])
    issues = _status_issues(detail)
    assert len(issues) == 2
    assert {
        (issue["payload"].get("attachment_filename"), issue["payload"]["invoice_status"])
        for issue in issues
    } == {(first_name, None), (second_name, "red")}
    assert all(issue["id"] for issue in issues)

    receipt = handoff(ai_case, event)
    draft_id = draft(ai_case, receipt["draft_id"])["id"]
    with pytest.raises(AccountingError) as blocked:
        propose(ai_case, draft_id, key="r02-dual-blocks-both")
    assert blocked.value.status == 409

    old_issue = next(
        issue for issue in issues if issue["payload"]["attachment_filename"] == first_name
    )
    red_issue = next(
        issue for issue in issues if issue["payload"]["attachment_filename"] == second_name
    )
    ai_case.intelligence.resolve(
        ai_case.actors["accountant"],
        old_issue["id"],
        "已核对旧票原件，确认发票状态后按流程处理",
    )
    remaining = _status_issues(ai_case.intelligence.reconcile(ai_case.actors["finance"], event["id"]))
    unresolved = [
        issue
        for issue in remaining
        if not issue["resolved"] and issue["payload"]["attachment_filename"] == second_name
    ]
    assert unresolved, "resolving one attachment must not resolve the other"
    with pytest.raises(AccountingError) as still_blocked:
        propose(ai_case, draft_id, key="r02-dual-one-left")
    assert still_blocked.value.status == 409

    ai_case.intelligence.resolve(
        ai_case.actors["accountant"],
        red_issue["id"],
        "已核对红字发票原票并按冲销流程处理",
    )
    resolved = _status_issues(ai_case.intelligence.reconcile(ai_case.actors["finance"], event["id"]))
    assert resolved and all(issue["resolved"] for issue in resolved)


def test_dual_attachment_status_survives_swapped_attachment_roles(ai_case):
    event = create_event(ai_case)
    normal_attachment = event["attachments"][0]["id"]
    ai_case.provider.document = invoice_document(
        invoice_number="MVP-2026-011", invoice_status="red"
    )
    red_run = extract(ai_case, event)
    assert red_run["status"] == "succeeded", red_run

    legacy_name = "补传的旧发票.png"
    event = _add_attachment(ai_case, event, legacy_name)
    legacy_attachment = event["attachments"][1]["id"]
    ai_case.provider.document = invoice_document(invoice_number="MVP-2026-012")
    legacy_run = ai_case.intelligence.extract(
        ai_case.actors["employee"],
        event["id"],
        OCRRequest(
            attachment_id=legacy_attachment,
            expected_version=event["version"],
            idempotency_key="r02-swapped-legacy",
        ),
    )
    assert legacy_run["status"] == "succeeded", legacy_run
    _insert_legacy_run(ai_case, legacy_run["id"], legacy_attachment)

    detail = ai_case.intelligence.reconcile(ai_case.actors["finance"], event["id"])
    issues = _status_issues(detail)
    assert {
        (issue["payload"].get("attachment_filename"), issue["payload"]["invoice_status"])
        for issue in issues
    } == {(event["attachments"][0]["filename"], "red"), (legacy_name, None)}
