from app.documents.service import DocumentService
from app.accounting.domain import AccountingError
from test_p0_close_upload_postgres import p0_pg, p0_case, _lock
from test_opt05_close_publish_postgres import reviewed_close
from app.documents.month_end import MonthEnd, Upload
import pytest


def test_close_rechecks_upload(p0_case, reviewed_close):
    c = p0_case
    prepared = reviewed_close
    s = MonthEnd(DocumentService(c.db))
    b = c.book["id"]
    failed = s.submit(c.manager, b, Upload(kind="workbook", revision=0, data="YmFk"))
    assert failed["status"] == "blocked"
    with pytest.raises(AccountingError):
        s.sign(c.reviewer, b, "workbook", 1)
    with pytest.raises(AccountingError):
        s.state(c.foreign, b)
    assert s.state(c.manager, b)["workbook"]["digest"] == failed["digest"]
    assert not s.state(c.manager, c.other_book["id"])["workbook"]
    outcome = _lock(c, prepared)
    assert isinstance(outcome, AccountingError) and outcome.status == 409, outcome


def test_correct_sign_close_and_external_readback(p0_case, reviewed_close):
    import base64, json
    from month4_samples import sample
    from app.documents.month_end import HEAD, EXTERNAL, report_for
    from app.b04_close.models import ClosePreflight, CloseCommand

    c = p0_case
    b = c.book["id"]
    s = MonthEnd(DocumentService(c.db))
    close = reviewed_close.close
    s.submit(c.manager, b, sample(code="2202", error=True))
    good = s.submit(c.manager, b, sample(code="2202", revision=1))
    assert good["status"] == "ready", good
    s.sign(c.reviewer, b, "workbook", 2)
    run = close.preflight(
        c.manager,
        ClosePreflight(
            book_id=b,
            period="2026-10",
            report_id=reviewed_close.report_id,
            idempotency_key="month4-second-close",
            reason="底稿补齐后重新预检",
        ),
    )["close"]
    assert run["status"] == "preflight_passed"

    def step(fn, user, run):
        return fn(
            user,
            run["id"],
            CloseCommand(expected_version=run["version"], reason="合成底稿与报表核对"),
        )["close"]

    run = step(close.review, c.reviewer, run)
    run = step(close.lock, c.manager, run)
    assert run["status"] == "locked"
    with pytest.raises(AccountingError):
        s.submit(c.manager, b, sample(code="2202", revision=3))
    assert step(close.publish, c.manager, run)["status"] == "published"
    with c.db.transaction(actor=c.manager) as conn:
        content = json.loads(report_for(conn, b)["content_json"])
    company = s.state(c.manager, b)["company"]

    def external(diff, revision):
        lines = [",".join(HEAD)]
        for label, (tab, section, key) in EXTERNAL.items():
            v = content[section][key] + (diff if label == "营业收入" else 0)
            lines.append(f"{company},2026-10,{tab},{label},元,{v / 100:.2f}")
        return s.submit(
            c.manager,
            b,
            Upload(
                kind="external",
                revision=revision,
                data=base64.b64encode("\n".join(lines).encode()).decode(),
            ),
        )

    first = external(0, 0)
    assert first["status"] == "ready", first
    assert s.sign(c.reviewer, b, "external", 1)["status"] == "signed"
    assert external(1, 2)["status"] == "blocked"
    assert s.history(c.manager, b, "external", 2)["digest"] == first["digest"]
    with pytest.raises(AccountingError):
        s.sign(c.reviewer, b, "external", 1)


def test_cannot_insert_lock_after_document_change(p0_case, reviewed_close):
    from app.accounting.service import now
    from uuid import uuid4

    c = p0_case
    b = c.book["id"]
    MonthEnd(DocumentService(c.db)).submit(
        c.manager, b, Upload(kind="workbook", revision=0, data="YmFk")
    )
    with pytest.raises(c.psycopg.Error) as error:
        with c.db.transaction(
            actor=c.manager, write=True, company_id=c.book["company_id"], write_scope="company"
        ) as conn:
            conn.execute(
                "INSERT INTO internal_period_locks(id,firm_id,company_id,ledger_id,book_id,period,close_run_id,locked_by,locked_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    uuid4().hex,
                    c.manager.firm_id,
                    c.book["company_id"],
                    reviewed_close.ledger_id,
                    b,
                    "2026-10",
                    reviewed_close.run["id"],
                    c.manager.user_id,
                    now(),
                ),
            )
    assert error.value.sqlstate == "23514" and "month" in str(error.value)


def test_revoked_reviewer_cannot_be_used(p0_case, reviewed_close):
    c = p0_case
    with c.psycopg.connect(c.admin) as conn:
        conn.execute(
            "UPDATE accounting.memberships SET role='viewer' WHERE firm_id=%s AND user_id=%s",
            (c.manager.firm_id, c.reviewer.user_id),
        )
    outcome = _lock(c, reviewed_close)
    assert isinstance(outcome, AccountingError) and outcome.status == 409
