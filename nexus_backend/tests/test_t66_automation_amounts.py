"""T66. Exercise the actual classifier, approval path and prior source evidence."""

import pytest

from app.accounting.domain import AccountingError
from app.automation import rules
from app.automation.models import DocumentClassificationRequest, SuggestionConfirm
from app.automation.service import AutomationService
from test_t62_draft_control import (
    INCOME,
    _base_docs,
    _income_request,
    docs,
    enable,
    prime,
    trial,
    trial_id,
)

GROSS = "收入确认，客户：合成甲，2026-10-15 验收合格，价税合计：1130.00，税额：130.00"


def gross_request(b, **changes):
    return DocumentClassificationRequest(
        book_id=b, source_ref="gross-101", source_text=GROSS, **changes
    )


def check_amounts(db, manager, author, reviewer, b):
    service = AutomationService(db)
    request = gross_request(b, idempotency_key="gross-once")
    first = service.run_document_classification(author, request)
    item = first["suggestions"][0]
    assert not first["l3_auto_drafts"]
    assert item["status"] == "suggested"
    assert [r["amount"] for r in item["payload"]["document"]["lines"]] == [
        "1130.00",
        "1000.00",
        "130.00",
    ]
    assert item["payload"]["fields"]["total_cents"] == 113000
    assert service.run_document_classification(author, request)["idempotent_replay"]
    trial(service, author, reviewer, request)
    service.update_settings(
        manager, enable(b).model_copy(update={"trial_ids": trial_id(service, manager, b)})
    )
    for i, (text, amount) in enumerate(
        (
            ("不含税金额：2000.00，税额：130.00", "3000.00"),
            ("不含税金额：412.345，税额：130.00", None),
            ("退款冲销，原价税合计：1530.00，税额：130.00", None),
            ("价税合计：1580.00，税额：130.00", "1580.00"),
        )
    ):
        run = service.run_document_classification(
            author,
            _income_request(
                b,
                source_ref=f"unsafe-{i}",
                source_text="收入确认，" + text,
                amount=amount,
                tax_amount=None,
            ),
        )
        rejected = run["suggestions"][0]
        assert rejected["status"] == "manual_review" and rejected["exception_item_id"]
        assert not run["l3_auto_drafts"] and rejected["payload"]["document"] is None
        with pytest.raises(AccountingError) as err:
            service.confirm(author, rejected["id"], SuggestionConfirm(expected_version=1))
        assert err.value.status == 409
    clean = _income_request(
        b, source_text="收入确认，不含税金额：1800.00，税额：130.00", amount=None, tax_amount=None
    )
    run = service.run_document_classification(author, clean)
    assert len(run["l3_auto_drafts"]) == 1
    with db.transaction(actor=author) as conn:
        rows = conn.execute(
            "SELECT status,total_amount_cents FROM accounting_documents WHERE book_id=? ORDER BY total_amount_cents",
            (b,),
        ).fetchall()
        assert [(r["status"], r["total_amount_cents"]) for r in rows] == [
            ("approved", 113000),
            ("draft", 193000),
        ]


def test_income_source_from_l2_to_authorized_draft(docs):
    check_amounts(docs.db, docs.manager, docs.creator, docs.reviewer, docs.book["id"])


@pytest.mark.parametrize(
    ("description", "amount", "tax"),
    (
        ("金额：-100.00，税额：13", "100", "13"),
        ("红字发票，金额100，税额13", "100", "13"),
        ("含税金额 113，税额 -13.00", "100", "13"),
        ("不含税金额 100.00，税额 13.009", "100", None),
        ("不含税金额 1,22.00，税额13", None, "13"),
        ("不含税金额 100.00，税额 10.00", "100", "13"),
        ("不含税金额 100，税额13，价税合计 114", None, None),
        ("价税合计 100，税额 120", None, None),
        ("价税合计 100，价税合计101，税额13", "100", "13"),
        ("金额 113，税额 13", None, None),
        ("不含税金额 8万元，税额0", None, None),
        ("不含税金额 1，000.00，税额0", None, None),
        ("不含税金额 1, 000，税额0", None, None),
        ("不含税金额 1,,000，税额0", None, None),
        ("不含税金额 －100.00，税额13", "100", "13"),
        ("含税总价1130.00，税额130", "1130", "130"),
        ("不含税金额 1.00e3，税额0", None, None),
        ("价税合计 100，税额 100", None, None),
    ),
)
def test_conflicting_or_unsafe_sources_go_to_manual_review(description, amount, tax):
    request = _income_request(
        "b", source_text="收入确认，" + description, amount=amount, tax_amount=tax
    )
    item = rules.classify_document_request(request.model_dump())
    assert not item["auto_eligible"] and item["reasons"] and item["confidence_band"] == "low"


@pytest.mark.parametrize(
    ("description", "amount", "tax"),
    (
        ("价税合计 ￥1,130.00 元，税额130", None, None),
        ("含税金额为1130，税额130", "1000", "130"),
        ("不含税金额1000，税额130，价税合计1130", None, None),
        ("不含税金额1000，税额130", "1000", None),
        ("金额 1000，税额130", "1000", "130"),
        ("价税合计1130,税额130", None, None),
        ("金额（不含税）1000元，税额130", None, None),
    ),
)
def test_reconciled_amounts_use_integer_cents(description, amount, tax):
    request = _income_request(
        "b", source_text="收入确认，" + description, amount=amount, tax_amount=tax
    )
    item = rules.classify_document_request(request.model_dump())
    assert item["auto_eligible"] and not item["reasons"]
    fields = item["fields"]
    assert (fields["amount_cents"], fields["tax_cents"], fields["total_cents"]) == (
        100000,
        13000,
        113000,
    )


def legacy_classifier(patch):
    # Seed a real old result using the old gross-as-net interpretation.
    # Both the original request and the immutable accounting trail stay intact.
    current = rules.classify_document_request

    def old(data):
        return current(
            {**data, "source_text": data["source_text"].replace("价税合计", "不含税金额")}
        )

    patch.setattr(rules, "classify_document_request", old)


def test_wrong_historical_suggestion_not_reused_or_accepted(docs, monkeypatch):
    service, b = AutomationService(docs.db), docs.book["id"]
    request = gross_request(b, idempotency_key="prior-request")
    with monkeypatch.context() as patch:
        legacy_classifier(patch)
        run = service.run_document_classification(docs.creator, request)
    item = run["suggestions"][0]
    assert item["payload"]["fields"]["total_cents"] == 126000
    detail = service.get_suggestion(docs.creator, item["id"])
    listed = service.list_suggestions(docs.creator, b)["items"][0]
    for shown in (detail, listed):
        assert shown["status"] == "suggested" and not shown["confirmable"]
        assert "金额口径" in shown["last_error"]
        assert "request_json" not in shown
    assert detail["allowed_actions"] == ["reject"]
    with pytest.raises(AccountingError) as err:
        service.confirm(docs.creator, item["id"], SuggestionConfirm(expected_version=1))
    assert err.value.status == 409
    with pytest.raises(AccountingError) as replay:
        service.run_document_classification(docs.creator, request)
    assert replay.value.status == 409
    fresh = service.run_document_classification(docs.creator, gross_request(b))
    assert fresh["suggestions"][0]["payload"]["fields"]["total_cents"] == 113000


def test_original_request_rechecked_before_trial_approval(docs, monkeypatch):
    service, b = AutomationService(docs.db), docs.book["id"]
    with monkeypatch.context() as patch:
        legacy_classifier(patch)
        approved = trial(service, docs.creator, docs.reviewer, gross_request(b))
        command = enable(b).model_copy(update={"trial_ids": trial_id(service, docs.manager, b)})
    legacy = service.list_suggestions(docs.manager, b)["items"][0]
    assert legacy["status"] == "confirmed" and "更正" in legacy["last_error"]
    path = service.settings(docs.manager, b)["draft_paths"][INCOME]
    assert path["state"] == "stopped" and not path["can_enable"]
    with pytest.raises(AccountingError) as stale:
        service.update_settings(docs.manager, command)
    assert stale.value.status == 409
    with docs.db.transaction(actor=docs.manager) as conn:
        row = conn.execute(
            "SELECT status,total_amount_cents FROM accounting_documents WHERE id=?",
            (approved["id"],),
        ).fetchone()
        assert row["status"] == "approved" and row["total_amount_cents"] == 126000


def test_previously_enabled_incorrect_trial_no_longer_creates_drafts(docs, monkeypatch):
    service, b = AutomationService(docs.db), docs.book["id"]
    with monkeypatch.context() as patch:
        legacy_classifier(patch)
        trial(service, docs.creator, docs.reviewer, gross_request(b))
        service.update_settings(
            docs.manager,
            enable(b).model_copy(update={"trial_ids": trial_id(service, docs.manager, b)}),
        )
    assert not service.settings(docs.manager, b)["l3_enabled"]
    run = service.run_document_classification(docs.creator, _income_request(b))
    assert not run["l3_auto_drafts"]
