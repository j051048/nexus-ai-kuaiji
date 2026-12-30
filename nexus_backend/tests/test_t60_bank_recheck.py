"""T60. A late counterpart must only refresh its own bank evidence, never post."""

import pytest

from app.connectors import business
from app.connectors.service import ConnectorService
from app.writeoff.models import WriteoffSuggestionQuery
from test_c2c4_connectors_business import BANK_RECEIPT_HEADER, BANK_STATEMENT_HEADER, _import
from test_opt07_writeoff import _import_receipt, _import_statement, case  # noqa: F401


def _receipt(c, code, amount="50.00"):
    return _import_receipt(
        c,
        "chengdu_bank",
        [
            f"{code},2026-10-17,收款,合成客户甲,622200001111,合成回单公司,622200009999,"
            f"{amount},规费,收款,HT-2026-01"
        ],
        key=f"t60-receipt-{code}-0001",
    )


def _statement(c, code, amount="50.00"):
    return _import_statement(
        c,
        "chengdu_bank",
        [
            f"{code},2026-10-17,合成回单公司,622200009999,合成客户甲,622200001111,"
            f"贷,{amount},1850.00,规费,收款,HT-2026-01,"
        ],
        key=f"t60-statement-{code}-0001",
    )


def check_late_ambiguity(c, extra):
    _receipt(c, "IGNORE", "12.00")
    _statement(c, "IGNORE-L", "12.00")
    if extra == "receipt":
        _statement(c, "LS-1")
        _receipt(c, "RC-1")
        last = _receipt(c, "RC-2")
    else:
        _receipt(c, "RC-1")
        _statement(c, "LS-1")
        last = _statement(c, "LS-2")
    assert last["file"]["exception_count"] == 1
    overview = c.writeoff.overview(c.manager, c.book["id"])
    assert len(overview["exceptions"]) == 1
    problem = overview["exceptions"][0]
    assert problem["kind"] == ("ambiguous_statement" if extra == "receipt" else "ambiguous_receipt")
    assert problem["pool_status"] == "open"
    for r in overview["receipts"]:
        if r["receipt_no"] == "IGNORE":
            assert r["state"] == "unmatched" and r["match_state"] == "unique"
        else:
            assert r["state"] == "ambiguous" and r["match_state"] == "ambiguous"
    proposals = c.writeoff.suggestions(c.manager, WriteoffSuggestionQuery(book_id=c.book["id"]))[
        "proposals"
    ]
    for p in proposals:
        if p["receipt_no"] != "IGNORE":
            assert p["match_state"] == "ambiguous" and p["voucher_draft"] is None
    return last


@pytest.mark.parametrize("extra", ["receipt", "statement"])
def test_late_counterpart_flags_both_orders_before_a_person_can_use_a_false_unique(case, extra):
    check_late_ambiguity(case, extra)


def mapped(c, channel, rows):
    return _import(
        ConnectorService(c.db),
        c.manager,
        company_id=c.book["company_id"],
        book_id=c.book["id"],
        channel=channel,
        filename=channel + ".csv",
        header=BANK_RECEIPT_HEADER if channel == "bank_receipt" else BANK_STATEMENT_HEADER,
        rows=rows,
    )


def test_statement_rechecks_only_receipts_with_the_affected_account_and_serial(case, monkeypatch):
    mapped(
        case,
        "bank_receipt",
        [
            "62220001,BS-001,2026-10-15,收入,500.00,合成客户甲,HD-001",
            "62220002,BS-001,2026-10-15,收入,500.00,合成客户甲,HD-002",
            "62220001,BS-003,2026-10-15,收入,500.00,合成客户甲,HD-003",
        ],
    )
    seen = []
    original = business.match_receipts

    def watch(receipts, lines):
        seen.extend((r.account, r.serial) for r in receipts)
        return original(receipts, lines)

    monkeypatch.setattr(business, "match_receipts", watch)
    mapped(
        case, "bank_statement", ["62220001,BS-001,2026-10-15,收入,500.00,1000.00,合成客户甲,货款"]
    )
    assert seen == [("62220001", "BS-001")]
    assert (
        ConnectorService(case.db).list_bank_matches(
            case.manager, case.book["company_id"], book_id=case.book["id"], status="manual"
        )["total"]
        == 2
    )


def _job(c, source_id):
    with c.db.transaction(actor=c.manager) as conn:
        jobs = conn.execute(
            "SELECT * FROM automation_followups WHERE book_id=? AND source_id=?",
            (c.book["id"], source_id),
        ).fetchall()
        assert len(jobs) == 1
        return dict(jobs[0])


def _recheck(c, job, actor=None, version=None):
    from app.writeoff.recheck import process_bank

    actor = actor or c.manager
    with c.db.transaction(
        write=True, actor=actor, company_id=c.book["company_id"], write_scope="company"
    ) as conn:
        book = c.writeoff.access.book(conn, actor, c.book["id"], "edit")
        return process_bank(
            conn, actor, book, job["kind"], job["source_id"], version or job["source_version"], c.db
        )


def verify_banks(c):
    from app.accounting.domain import AccountingError

    receipt = _receipt(c, "A-1")
    rjob = _job(c, receipt["file"]["id"])
    assert rjob["kind"] == "bank_intake"
    assert _recheck(c, rjob, c.maker)["waiting"] == 1
    line = _statement(c, "L-1")
    job = _job(c, line["file"]["id"])
    assert _statement(c, "L-1")["replay"]
    assert _job(c, line["file"]["id"])["id"] == job["id"]
    with pytest.raises(AccountingError) as stale:
        _recheck(c, job, c.reviewer, "wrong")
    assert stale.value.status == 409
    with pytest.raises(AccountingError) as denied:
        _recheck(c, job, c.maker)
    assert denied.value.status == 403
    for outcome in [_recheck(c, job, c.reviewer), _recheck(c, rjob, c.maker)]:
        assert outcome["matched"] == outcome["total"] == 1
        assert outcome["manual"] == outcome["waiting"] == 0
        assert outcome["receipt_id"] == receipt["created"]["receipts"][0]
    _receipt(c, "A-2")
    assert _recheck(c, job, c.reviewer)["manual"] == 1
    assert _recheck(c, rjob, c.maker)["manual"] == 1
    view = c.writeoff.overview(c.manager, c.book["id"])
    assert len(view["exceptions"]) == 1
    assert all(r["state"] == "ambiguous" for r in view["receipts"])
    assert not view["orders"]
    assert all(r["status"] == "unmatched" for r in view["statement_lines"])


def verify_connector(c):
    first = mapped(
        c,
        "bank_receipt",
        [
            "62220001,BS-001,2026-10-15,收入,500.00,合成客户甲,HD-001",
            "62220002,BS-001,2026-10-15,收入,500.00,合成客户甲,HD-002",
        ],
    )
    receipt_job = _job(c, first["id"])
    assert receipt_job["kind"] == "bank_import"
    assert _recheck(c, receipt_job)["manual"] == 2
    lines = ["62220001,BS-001,2026-10-15,收入,500.00,1000.00,合成客户甲,货款"]
    second = mapped(c, "bank_statement", lines)
    job = _job(c, second["id"])
    result = _recheck(c, job)
    assert result["matched"] == result["total"] == 1
    assert result["manual"] == 0 and result["waiting"] == 0
    assert len(result["receipt_ids"]) == 1
    assert _recheck(c, receipt_job)["matched"] == 1
    assert _recheck(c, receipt_job)["manual"] == 1
    duplicate = mapped(c, "bank_statement", lines)
    assert duplicate["duplicate_rows"] == 1
    with c.db.transaction(actor=c.manager) as conn:
        assert (
            conn.execute(
                "SELECT count(*) FROM automation_followups WHERE book_id=? AND kind='bank_import'",
                (c.book["id"],),
            ).fetchone()[0]
            == 2
        )
        assert (
            conn.execute(
                "SELECT count(*) FROM connector_record_links WHERE book_id=? AND engine='bank_receipt_match' AND status='matched'",
                (c.book["id"],),
            ).fetchone()[0]
            == 1
        )
        assert (
            conn.execute(
                "SELECT status FROM bank_statement_lines WHERE book_id=? AND external_ref='62220001|BS-001'",
                (c.book["id"],),
            ).fetchone()["status"]
            == "unmatched"
        )


def test_bank_intake_rechecks_current_version_and_never_auto_writes_off(case):
    verify_banks(case)


def test_connector_replays_only_for_matching_rows(case):
    verify_connector(case)


def verify_corrected(c):
    from app.connectors.models import ErrorRetry

    service = ConnectorService(c.db)
    raw = mapped(
        c,
        "bank_receipt",
        [
            "62220001,BS-101,2026-10-15,收入,500.00,合成客户甲,HD-001",
            "62220001,BS-102,2026-10-15,收入,xxx,合成客户甲,HD-002",
        ],
    )
    error = service.get_import(c.manager, raw["id"])["errors"][0]
    result = service.retry_error(
        c.manager,
        error["id"],
        ErrorRetry(expected_version=error["version"], corrections={"amount": "510.00"}),
    )
    assert result["resolved"] and result["import"]["accepted_rows"] == 2
    with c.db.transaction(actor=c.manager) as conn:
        jobs = conn.execute(
            "SELECT * FROM automation_followups WHERE book_id=? AND source_id=?",
            (c.book["id"], raw["id"]),
        ).fetchall()
    assert len(jobs) == 2
    effects = [_recheck(c, j) for j in jobs]
    assert all(x["total"] == x["manual"] == 1 for x in effects)
    assert len({x["receipt_ids"][0] for x in effects}) == 2


def test_corrected_bank_row_is_its_own_scoped_task(case):
    verify_corrected(case)


def verify_many(c):
    _import_statement(
        c,
        "chengdu_bank",
        [
            f"{code},2026-10-17,合成回单公司,622200009999,合成客户甲,622200001111,"
            f"贷,{amount},1850.00,规费,收款,HT-2026-01,"
            for code, amount in [("T-1", "50.00"), ("T-2", "21.00")]
        ],
        key="t60-same-file-statements",
    )
    receipts = _import_receipt(
        c,
        "chengdu_bank",
        [
            f"{code},2026-10-17,收款,合成客户甲,622200001111,合成回单公司,622200009999,"
            f"{amount},规费,收款,HT-2026-01"
            for code, amount in [("A1", "50.00"), ("A2", "50.00"), ("B1", "21.00"), ("B2", "21.00")]
        ],
        key="t60-same-file-ambiguities",
    )
    assert receipts["file"]["exception_count"] == 2
    assert len({x["pool_item_id"] for x in receipts["exceptions"]}) == 2
    job = _job(c, receipts["file"]["id"])
    assert _recheck(c, job, c.maker)["manual"] == 4
    assert len(c.writeoff.overview(c.manager, c.book["id"])["exceptions"]) == 2


def test_separate_problems_from_one_file_have_distinct_sources(case):
    verify_many(case)


def verify_worker(case, worker_db):
    import json
    from app.automation.followups import process_one

    bid = case.book["id"]
    original = mapped(
        case,
        "bank_receipt",
        [
            "62220001,BS-501,2026-10-15,收入,500.00,合成客户甲,HD-001",
            "62220001,BS-502,2026-10-15,收入,520.00,合成客户甲,HD-002",
        ],
    )
    assert process_one(worker_db, job_id=_job(case, original["id"])["id"])
    assert _job(case, original["id"])["state"] == "done"
    late = mapped(
        case, "bank_statement", ["62220001,BS-501,2026-10-15,收入,500.00,1000.00,合成客户甲,货款"]
    )
    late_id = _job(case, late["id"])["id"]
    assert process_one(worker_db, job_id=late_id)
    assert not process_one(worker_db, job_id=late_id)
    job = _job(case, late["id"])
    assert job["state"] == "done"
    result = json.loads(job["summary_json"])
    assert result["total"] == result["matched"] == 1
    with case.db.transaction(actor=case.manager) as conn:
        dispatch = conn.execute(
            "SELECT result_json FROM automation_runs WHERE id=? AND book_id=?",
            (result["run_id"], bid),
        ).fetchone()
        summary = json.loads(dispatch["result_json"])["summary"]
        assert summary["receipts_total"] == summary["already_matched"] == 1
        assert not summary["write_off_performed"]
        assert (
            conn.execute(
                "SELECT count(*) FROM exception_pool_items WHERE book_id=?", (bid,)
            ).fetchone()[0]
            == 2
        )
        assert (
            conn.execute(
                "SELECT count(*) FROM automation_suggestions WHERE book_id=? AND task_type='bank_match'",
                (bid,),
            ).fetchone()[0]
            == 3
        )
        assert (
            conn.execute("SELECT count(*) FROM writeoff_orders WHERE book_id=?", (bid,)).fetchone()[
                0
            ]
            == 0
        )


@pytest.mark.parametrize("line_first", [False, True])
def test_proxy_purpose_requires_manual_attention_even_after_matching(case, line_first):
    if line_first:
        line = _statement(case, "LS-108")
    proof = _import_receipt(
        case,
        "chengdu_bank",
        [
            "PROXY-108,2026-10-17,收款,合成客户甲,622200001111,合成回单公司,622200009999,"
            "50.00,代付规费,收款,HT-2026-01"
        ],
        key="t60-receipt-proxy-108",
    )
    if not line_first:
        _statement(case, "LS-108")
    result = _recheck(case, _job(case, proof["file"]["id"]), case.maker)
    assert result["manual"] == 1 and not result["matched"]
    review = case.writeoff.overview(case.manager, case.book["id"])
    assert len(review["exceptions"]) == 1
    assert review["exceptions"][0]["detail"]["receipt_id"] == proof["created"]["receipts"][0]
    assert not review["orders"]
    assert review["receipts"][0]["match_state"] != "unique"
    from app.exception_pool.service import ExceptionPoolService

    with case.db.transaction(actor=case.manager) as conn:
        issue = conn.execute(
            "SELECT pool_item_id FROM writeoff_exceptions WHERE book_id=? AND kind='proxy_review'",
            (case.book["id"],),
        ).fetchone()
    trace = ExceptionPoolService(case.db).get(case.manager, issue["pool_item_id"])["traces"][0]
    assert trace["issue_kind"] == "proxy_review"
    focused = case.writeoff.overview(case.manager, case.book["id"], exception_id=trace["exception_id"])
    assert focused["exceptions"][0]["pool_version"] == trace["pool_version"] == 1
    assert focused["exceptions"][0]["id"] == trace["exception_id"]
    assert trace["receipt_id"] == proof["created"]["receipts"][0]
    assert trace["line_id"] == (line["created"]["statement_lines"][0] if line_first else None)
    from app.accounting.domain import AccountingError
    from app.exception_pool.models import PoolAssign
    from app.writeoff.proxy import Check, Checks

    # A modal opened before a handoff must not authorize a new action.
    ExceptionPoolService(case.db).assign(
        case.manager, issue["pool_item_id"], PoolAssign(expected_version=1, assignee_id=case.maker.user_id)
    )
    payload = Check(
        receipt_id=trace["receipt_id"], item_id="not-submitted", attachment_id="not-submitted",
        document_id="not-submitted", version=1, reason="已改派的代付核对",
        pool_origin={"exception_id":trace["exception_id"], "version":trace["pool_version"]},
    )
    with pytest.raises(AccountingError, match="待办已变化") as stopped:
        Checks(case.writeoff).link(case.reviewer, case.book["id"], payload)
    assert stopped.value.status == 409
    assert not case.writeoff.overview(case.manager, case.book["id"])["orders"]


def test_incomplete_counterparty_registration_stays_manual(case):
    line = _import_statement(
        case,
        "chengdu_bank",
        [
            "LS-111,2026-10-17,合成回单公司,622200009999,合成客户甲,,贷,50.00,1000.00,规费,收款,HT-2026-01,"
        ],
        key="t60-missing-account",
    )
    job = _job(case, line["file"]["id"])
    result = _recheck(case, job, case.reviewer)
    assert result["manual"] == 1 and not result["matched"]
    assert len(case.writeoff.overview(case.manager, case.book["id"])["exceptions"]) == 1
    _receipt(case, "RC-111")
    assert _recheck(case, job, case.reviewer)["manual"] == 1
    review = case.writeoff.overview(case.manager, case.book["id"])
    assert len(review["exceptions"]) == 1
    assert review["receipts"][0]["match_state"] != "unique"


def test_worker_reuses_manual_exception_and_late_match_does_not_repeat_other_row(case):
    verify_worker(case, case.db)


def verify_conflict(c):
    from app.connectors.models import ErrorRetry

    old = "62220001,BS-451,2026-10-15,收入,500.00,合成客户甲,HD-001"
    original = mapped(c, "bank_receipt", [old])
    conflict = mapped(c, "bank_receipt", [old, old.replace("500.00", "503.00")])
    assert conflict["duplicate_rows"] == conflict["rejected_rows"] == 1
    assert not conflict["accepted_rows"]
    service = ConnectorService(c.db)
    error = service.get_import(c.manager, conflict["id"])["errors"][0]
    assert error["exception_item_id"] and "内容变化" in error["message"]
    retry = service.retry_error(
        c.manager,
        error["id"],
        ErrorRetry(expected_version=error["version"], corrections={"amount": "520.00"}),
    )
    assert not retry["resolved"]
    assert _recheck(c, _job(c, original["id"]))["manual"] == 1
    with c.db.transaction(actor=c.manager) as conn:
        assert (
            conn.execute(
                "SELECT count(*) FROM automation_followups WHERE book_id=? AND source_id=?",
                (c.book["id"], conflict["id"]),
            ).fetchone()[0]
            == 0
        )


def test_bank_receipt_conflict_is_not_silently_discarded_as_duplicate(case):
    verify_conflict(case)


def verify_mapped_proxy(c):
    for order in ("first", "late"):
        key = "BS-" + order
        receipt = f"62220001,{key},2026-10-15,收入,500.00,合成客户甲,HD-002"
        line = f"62220001,{key},2026-10-15,收入,500.00,1000.00,合成客户甲,代付规费"
        if order == "first":
            statement = mapped(c, "bank_statement", [line])
            assert _recheck(c, _job(c, statement["id"]))["manual"] == 1
            receipt_row = mapped(c, "bank_receipt", [receipt])
        else:
            receipt_row = mapped(c, "bank_receipt", [receipt])
            statement = mapped(c, "bank_statement", [line])
        assert _recheck(c, _job(c, receipt_row["id"]))["manual"] == 1
        assert _recheck(c, _job(c, statement["id"]))["manual"] == 1
        assert "代付" in statement["rows"][0]["message"]
    with c.db.transaction(actor=c.manager) as conn:
        assert not business._candidate_lines(conn, c.book["id"])


def test_bank_connector_proxy_requires_human_confirmation_in_both_orders(case):
    verify_mapped_proxy(case)
