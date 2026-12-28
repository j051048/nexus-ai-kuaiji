"""Run only on an isolated AK05 PostgreSQL 16/17 target with a restricted application role."""

import pytest

from app.accounting.domain import AccountingError
from test_audit_pack import audit, verify_bundle
from test_d4_voucher_archive import archive
from test_monthly_delivery_postgres import package_case, p0_case, p0_pg  # noqa: F401


def test_audit_pack_scoped_to_frozen_book_on_postgres(package_case):
    c = package_case
    bid = c.book["id"]
    c.monthly.create(c.reviewer, bid, c.request)
    record = archive(c)
    svc = audit(c)
    preview = svc.preview(c.manager, bid, record["id"])
    raw = svc.download(c.manager, bid, record["id"], preview["fingerprint"])
    verify_bundle(raw, bid, record)
    with pytest.raises(AccountingError):
        svc.download(c.foreign, bid, record["id"], preview["fingerprint"])
    archive(c, idempotency_key="new-pg-archive")
    with pytest.raises(AccountingError) as stale:
        svc.download(c.manager, bid, record["id"], preview["fingerprint"])
    assert stale.value.status == 409
