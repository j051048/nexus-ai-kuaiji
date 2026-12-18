import json
from datetime import date, timedelta
import pytest
from app.accounting.domain import AccountingError
from app.documents.service import DocumentService
from app.tax.variances import FeeVarianceService
from test_business import business
from test_plt02_report_modes import _prepared


def test_adjustment_only_when_policy_permits(business):
    from app.documents.month_end import MonthEnd, Adjustment

    c = business
    _prepared(c)
    b = c.book["id"]
    s = MonthEnd(DocumentService(c.db))
    FeeVarianceService(c.db).record(
        c.manager,
        b,
        kind="cross_period",
        expected_cents=10000,
        actual_cents=9000,
        evidence_ref="synthetic://variance/month",
        idempotency_key="month-end-advice",
    )
    p = Adjustment(
        revision=0,
        target="2027-02",
        due=(date.today() + timedelta(days=10)).isoformat(),
        reason="已核对跨月差额，待下期收款后逐笔核销",
    )
    user = c.actors["accountant"]
    with pytest.raises(AccountingError):
        s.propose(user, b, p)
    with c.db.transaction(write=True, actor=c.manager) as conn:
        conn.execute(
            "UPDATE accounting_policies SET fee_variance_reasons_json=? WHERE ledger_id=(SELECT ledger_id FROM ledger_periods WHERE book_id=?) AND status='active'",
            (json.dumps([{"code": "unresolved", "label": "待查", "blocks_close": False}]), b),
        )
    proposed = s.propose(user, b, p)
    assert proposed["rows"][0]["amount"] == 9000
    with pytest.raises(AccountingError):
        s.sign(user, b, "adjustment", 1)
    assert s.sign(c.manager, b, "adjustment", 1)["status"] == "signed"
    assert s.state(user, b)["adjustment"]["owner"] == user.user_id
    from test_stage12_workspace import workspace

    def reminder():
        task = dict(
            book_id=b,
            kind="fee_variance",
            ref=proposed["rows"][0]["id"],
            updated_at="v1",
            bucket="action",
            action_label="核对",
            responsible="核算",
            title="差异",
        )
        with c.db.transaction(actor=user) as conn:
            workspace(c)._decorate_task_envelopes(conn, [task])
        return task

    assert p.due.isoformat() in reminder()["title"]
    from app.documents import month_end
    from unittest.mock import patch

    class PastDeadline(date):
        @classmethod
        def today(cls):
            return p.due + timedelta(days=1)

    with patch.object(month_end, "date", PastDeadline):
        assert "已逾期" in reminder()["title"]
        with patch.object(month_end, "reviewer_active", return_value=False):
            assert p.due.isoformat() not in reminder()["title"]
    with c.db.transaction(write=True, actor=c.manager) as conn:
        conn.execute(
            "UPDATE accounting_policies SET fee_variance_reasons_json='[]' WHERE ledger_id=(SELECT ledger_id FROM ledger_periods WHERE book_id=?) AND status='active'",
            (b,),
        )
    assert s.state(user, b)["adjustment"]["status"] == "stale"
    assert p.due.isoformat() not in reminder()["title"]
