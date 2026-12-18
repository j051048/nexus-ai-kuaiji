import pytest
from app.accounting.domain import AccountingError
from app.periodic.authority import ClosingAuthorityService
from test_p0_close_upload_postgres import p0_pg, p0_case, _lock  # noqa: F401
from test_opt05_close_publish_postgres import reviewed_close  # noqa: F401
from test_fsc13_closing_authority import _confirm, _evidence


def test_internal_preflight_to_publication_without_tplus(p0_case):
    from app.b04_close.models import CloseCommand
    from test_p0_close_upload_postgres import _reviewed_close
    from test_tax01_pilot import TP_CONFIG

    c = p0_case
    c.company = {"id": c.book["company_id"]}
    _confirm(c, "internal")
    ready = _reviewed_close(c)
    result = _lock(c, ready)
    assert result["close"]["status"] == "locked"
    end = next(x["detail"]["end"] for x in result["checks"] if x["code"] == "unposted_periodic")
    assert end["mode"] == "internal" and not end["pending"]
    published = ready.close.publish(
        c.reviewer,
        ready.run["id"],
        CloseCommand(expected_version=ready.run["version"], reason="本期内部核算报表发布"),
    )
    assert published["close"]["status"] == "published"
    _confirm(c, "tplus_voucher", TP_CONFIG, expected_version=1)
    locked = ClosingAuthorityService(c.db).summary(c.manager, c.book["id"])
    assert locked["locked"] and locked["closing_mode"] == "internal"
    assert not locked["can_bind"]
    assert end["stage"] == locked["closing_stage"] == "无待结转损益余额"


def test_changed_basis_before_lock(p0_case, reviewed_close):
    c = p0_case
    c.company = {"id": c.book["company_id"]}
    _confirm(c, "internal")
    result = _lock(c, reviewed_close)
    assert isinstance(result, AccountingError) and result.status == 409


def test_locked_book_prohibits_external_evidence(p0_case, reviewed_close):
    c = p0_case
    assert _lock(c, reviewed_close)["close"]["status"] == "locked"
    c.company = {"id": c.book["company_id"]}
    _confirm(c, "internal")
    a = ClosingAuthorityService(c.db)
    view = a.summary(c.manager, c.book["id"])
    assert not view["can_bind"]
    with pytest.raises(AccountingError, match="锁定"):
        a.bind(c.manager, _evidence(c))


def test_generated_drafts_still_pending_review(p0_case, reviewed_close):
    from app.accounting.models import ImportRequest, SourceRow
    from app.b04_close.models import ClosePreflight

    c = p0_case
    b = c.book["id"]
    c.accounting.import_sources(
        c.manager,
        b,
        ImportRequest(
            source_name="记字对照",
            rows=[
                SourceRow(
                    external_id=code,
                    date="2026-10-05",
                    description="办公用品采购",
                    counterparty="办公供应商",
                    amount=money,
                    direction="expense",
                    evidence_ref="发票原件" + code,
                )
                for code, money in [("记-0038", "0.30"), ("记-0039", "0.40")]
            ],
        ),
    )
    c.accounting.suggestions(c.manager, b)
    out = reviewed_close.close.preflight(
        c.manager,
        ClosePreflight(
            book_id=b,
            period="2026-10",
            report_id=reviewed_close.report_id,
            idempotency_key="t08-next-check",
            reason="检查两张尚未审核的凭证",
        ),
    )
    assert len(out["checks"]) == 8
    check = next(x for x in out["checks"] if x["code"] == "unapproved_drafts")
    assert check["status"] == "blocked"
    assert {x["reference"] for x in check["detail"]["items"]} == {"记-0038", "记-0039"}
    assert check["detail"]["total"] == 2
    assert _lock(c, reviewed_close).status == 409


def test_locked_view_keeps_preflight_mode(p0_case, reviewed_close):
    c = p0_case
    c.company = {"id": c.book["company_id"]}
    assert _lock(c, reviewed_close)["close"]["status"] == "locked"
    _confirm(c, "internal")
    view = ClosingAuthorityService(c.db).summary(c.manager, c.book["id"])
    assert view["closing_mode"] == "unconfirmed"
    assert not view["can_bind"]
