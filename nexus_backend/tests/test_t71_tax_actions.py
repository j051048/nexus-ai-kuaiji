"""T71 · 跨渠道核对本期申报状态，登记与独立核验分开。"""

import pytest

from app.accounting.domain import AccountingError
from app.accounting.models import BookMemberGrant
from app.tax.filings import record
from test_opt08_tax_external_facts import (
    PERIOD,
    _generate_return,
    _prepare_template,
    _prepare_vat_confirmed,
    _register_receipt,
    _status,
    _verify_receipt,
    business,  # noqa: F401
    case,  # noqa: F401
    tax,  # noqa: F401
)


def _kinds(case):
    return case.workbench.get_facts(case.actor_accountant, case.book["id"])["kinds"]


def _record(case, actor=None, **changes):
    return record(
        case.tax,
        actor or case.manager,
        dict(
            {
                "book_id": case.book["id"],
                "kind": "vat",
                "status": "filed",
                "period": PERIOD,
                "external_ref": "R-001",
                "amount_cents": 3000,
                "occurred_at": "2026-11-05",
            },
            **changes,
        ),
    )


def test_empty_book_never_invents_tax_obligations(case):
    kinds = _kinds(case)
    assert set(kinds) == {"vat", "surtax", "cit", "stamp_duty"}
    assert {fact["handling"] for fact in kinds.values()} == {"unexamined"}
    assert kinds["cit"]["stages"]["manual_filing"].get("action") is None


def test_preparer_and_reviewer_have_different_next_steps(case):
    _prepare_vat_confirmed(case)
    _prepare_template(case, "surtax")
    _generate_return(case, "surtax")
    kinds = _kinds(case)
    assert kinds["vat"]["stages"]["manual_filing"]["action"]["permission"] == "review"
    assert kinds["vat"]["stages"]["external_receipt"]["action"]["permission"] == "edit"
    assert kinds["surtax"]["stages"]["local_return"]["action"]["permission"] == "review"
    assert kinds["vat"]["handling"] == "unregistered"
    case.directory.grant_book_member(
        case.manager, case.book["id"], case.actor_accountant.user_id, BookMemberGrant(role="editor")
    )
    assert _kinds(case)["vat"]["handling"] == "unregistered"
    with pytest.raises(AccountingError) as denied:
        _record(case, actor=case.actor_accountant)
    assert _status(denied) == 403
    with pytest.raises(AccountingError) as wrong_period:
        _record(case, period="2026-09")
    assert _status(wrong_period) == 422
    _record(case, status="paid")
    assert _kinds(case)["vat"]["stages"]["manual_filing"]["status"] == "pending"
    _record(case)
    assert _kinds(case)["vat"]["handling"] == "registered"
    with pytest.raises(AccountingError) as duplicate:
        _record(case)
    assert _status(duplicate) == 409


@pytest.mark.parametrize("operation", ["void", "correction"])
def test_old_receipt_cannot_turn_a_corrected_filing_green(case, operation):
    ret = _prepare_vat_confirmed(case)
    original = _record(case, actor=case.actor_accountant)
    receipt = _register_receipt(case, ret, "filing", "R-001", "30.00")
    vat = _kinds(case)["vat"]
    assert vat["handling"] == "registered"
    assert vat["stages"]["external_receipt"]["action"]["permission"] == "review"
    with pytest.raises(AccountingError):
        _verify_receipt(case, receipt, actor=case.actor_accountant)
    _verify_receipt(case, receipt)
    assert _kinds(case)["vat"]["handling"] == "verified"
    _record(
        case,
        external_ref="R-002",
        entry_kind=operation,
        supersedes_id=original["id"],
        correction_reason="本期重新办理",
    )
    vat = _kinds(case)["vat"]
    assert vat["handling"] == "corrected"
    assert not vat["external_verified"]
    assert vat["stages"]["external_receipt"]["status"] != "done"


def test_amount_difference_requires_investigation(case):
    ret = _prepare_vat_confirmed(case)
    receipt = _register_receipt(case, ret, "filing", "R-001", "30.00")
    _verify_receipt(case, receipt)
    _record(case, actor=case.actor_accountant, amount_cents=1)
    vat = _kinds(case)["vat"]
    assert vat["handling"] == "difference"
    assert not vat["external_verified"]


def test_manual_registrar_cannot_verify_other_users_copy(case):
    ret = _prepare_vat_confirmed(case)
    _record(case)
    receipt = _register_receipt(case, ret, "filing", "R-001", "30.00")
    with pytest.raises(AccountingError) as denied:
        _verify_receipt(case, receipt)
    assert _status(denied) == 403
    assert not _kinds(case)["vat"]["external_verified"]


def test_superseded_receipt_cannot_be_verified_after_correction(case):
    ret = _prepare_vat_confirmed(case)
    first = _record(case, actor=case.actor_accountant)
    old = _register_receipt(case, ret, "filing", "R-001", "30.00")
    _record(
        case,
        actor=case.actor_accountant,
        entry_kind="correction",
        external_ref="R-002",
        supersedes_id=first["id"],
        correction_reason="申报回执更正",
    )
    with pytest.raises(AccountingError) as denied:
        _verify_receipt(case, old)
    assert _status(denied) == 409
    new = _register_receipt(case, ret, "filing", "R-002", "30.00")
    assert _kinds(case)["vat"]["handling"] == "registered"
    _verify_receipt(case, new)
    assert _kinds(case)["vat"]["handling"] == "verified"
