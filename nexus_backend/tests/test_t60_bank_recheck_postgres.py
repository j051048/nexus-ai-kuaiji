"""T60 bank rechecks on a restricted PostgreSQL connection."""

import pytest

from test_postgres_integration import postgres, pytestmark  # noqa: F401
from test_t44_sources_postgres import bank_case  # noqa: F401
from test_t60_bank_recheck import (
    check_late_ambiguity,
    verify_banks,
    verify_connector,
    verify_many,
    verify_corrected,
)


@pytest.mark.parametrize("extra", ["receipt", "statement"])
def test_late_counterpart_ambiguity(bank_case, extra):
    check_late_ambiguity(bank_case, extra)


def test_specialized_recheck_with_restricted_role(bank_case):
    verify_banks(bank_case)


def test_mapped_recheck_with_restricted_role(bank_case):
    verify_connector(bank_case)


def test_corrected_row(bank_case):
    verify_corrected(bank_case)


def test_many_problems_keep_original_rows(bank_case):
    verify_many(bank_case)


def test_worker_reuses_manual_problems(bank_case):
    from app.accounting.database import Database
    from test_queue_worker_postgres import WORKER_URL
    from test_t60_bank_recheck import verify_worker

    db = Database(WORKER_URL)
    try:
        verify_worker(bank_case, db)
    finally:
        db.close()


def test_same_serial_conflict(bank_case):
    from test_t60_bank_recheck import verify_conflict

    verify_conflict(bank_case)


def test_mapped_proxy(bank_case):
    from test_t60_bank_recheck import verify_mapped_proxy

    verify_mapped_proxy(bank_case)


@pytest.mark.parametrize("line_first", [False, True])
def test_r27a_focus_requires_current_assignment(bank_case, line_first):
    from test_t60_bank_recheck import test_proxy_purpose_requires_manual_attention_even_after_matching as check

    check(bank_case, line_first)
