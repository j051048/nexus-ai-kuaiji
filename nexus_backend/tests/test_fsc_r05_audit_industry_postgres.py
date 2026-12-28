"""Use only the isolated AK05 PostgreSQL 16/17 application role."""

from types import SimpleNamespace

from app.accounting.directory import DirectoryService
from app.business.service import BusinessService
from test_business_postgres import business_case
from test_fsc04_imports_postgres import pg, pytestmark  # noqa: F401
from test_fsc_r05_audit_industry import check_archivist


def test_pg_archivist_inspection_only_for_posted_sheet(pg, tmp_path, monkeypatch):
    p = business_case.__wrapped__(pg)
    case = SimpleNamespace(
        db=p.db,
        manager=p.owner,
        directory=DirectoryService(p.db),
        ledger=p.service,
        service=BusinessService(p.db),
        book={"id": p.book, "company_id": p.company},
        company={"id": p.company},
        other_book={"id": p.other_book},
        actors={"finance": p.finance},
    )
    check_archivist(case, tmp_path, monkeypatch)
