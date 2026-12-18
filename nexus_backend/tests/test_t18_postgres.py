"""Real restricted-role controls. Use only the isolated PG16/17 runner."""

import pytest
from app.accounting.domain import AccountingError
from app.delivery.handoff import Handoff, Step
from test_monthly_delivery_postgres import p0_pg, p0_case, package_case  # noqa: F401
from test_t18_delivery_integrity import six, v
from test_fix03_tplus_postgres import business_case, business_postgres, _posted, _create_batch  # noqa: F401


def test_pg_external_delivery_requires_current_match(package_case):
    c = package_case
    b = c.book["id"]
    frozen = c.monthly.create(c.reviewer, b, c.request)
    assert c.monthly.download(c.manager, b, frozen["id"]).startswith(b"PK")
    s = v.TplusService(c.db)
    cid = c.book["company_id"]
    s.switch_authority(
        c.manager,
        v.AuthoritySwitchRequest(
            company_id=cid,
            authority="external",
            expected_version=0,
            reason="离线授权测试主账",
            confirmed=True,
        ),
    )
    v._activate(
        v.FscCaliberService(c.db),
        c.manager,
        c.reviewer,
        cid,
        v._external_report_rule(),
        doc_no="T18-EXTERNAL",
    )
    # This PG fixture is a genuinely inactive month. A six-sheet match
    # must not be mistaken for a receipt, nor release an old internal package.
    six(c)
    readiness = c.monthly.readiness(c.reviewer, b)
    assert "tplus_receipt_missing" in {x["code"] for x in readiness["blockers"]}
    assert "tplus_readback_missing" not in {x["code"] for x in readiness["blockers"]}
    six(c, revision=3, discrepancy=True)
    with pytest.raises(AccountingError, match="六表"):
        c.monthly.create(
            c.reviewer, b, c.request.model_copy(update={"idempotency_key": "after-switch"})
        )
    with pytest.raises(AccountingError, match="六表"):
        c.monthly.download(c.manager, b, frozen["id"])


def test_pg_external_handover_unknown(package_case):
    c = package_case
    b = c.book["id"]
    h = Handoff(c.monthly)
    fields = dict(
        report_id=c.request.report_id,
        report_version=c.request.expected_report_version,
        note="已核对外部资料",
    )
    state = h.apply(
        c.reviewer,
        b,
        Step(
            expected_revision=0,
            stage="archive",
            source="集团OA",
            recipient="合成单位",
            reference="PG18",
            **fields,
        ),
    )
    event = state["history"][0]["id"]
    assert h.download(c.manager, b, event).startswith(b"PK")
    h.apply(c.manager, b, Step(expected_revision=1, stage="unknown", **fields))
    with pytest.raises(AccountingError):
        h.download(c.manager, b, event)
    with c.db.transaction(actor=c.foreign) as conn:
        assert not conn.execute(
            "SELECT * FROM monthly_external_transfers WHERE book_id=?", (b,)
        ).fetchall()
        assert not conn.execute(
            "SELECT accounting.monthly_handoff_current(?,?)", (b, event)
        ).fetchone()[0]


def test_pg_tplus_duplicate_without_reissuing(business_case):
    c = business_case
    _posted(c)
    s = v.TplusService(c.db)
    first = _create_batch(s, c, c.owner, "t18-original")
    again = _create_batch(s, c, c.owner, "t18-repeat")
    assert again["idempotent_replay"] and again["batch"]["id"] == first["batch"]["id"]
