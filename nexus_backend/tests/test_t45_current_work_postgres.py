"""T45 projections on PostgreSQL under the restricted runtime role."""

from types import SimpleNamespace

from app.operations.efficiency import EfficiencyService
from app.tax.workpaper import TaxWorkpaperService
from test_business_postgres import business_case, business_postgres  # noqa: F401
from test_intelligence_workflow_postgres import pg_ai, pytestmark  # noqa: F401
from test_n02_tax_concurrency_postgres import _invoice
from test_t45_current_work import MONTH, exercise_revision
from test_tax_workpaper import profile


def test_pg_revision_active_only_and_independent_approval(pg_ai):
    exercise_revision(pg_ai)


def test_pg_profile_change_reopens_only_the_affected_company(business_case):
    c = business_case
    service = TaxWorkpaperService(c.db)
    service.set_profile(c.owner, c.book, profile())
    with c.db.transaction(write=True, actor=c.owner) as conn:
        _invoice(conn, SimpleNamespace(book={"id": c.book, "company_id": c.company}, maker=c.owner))
    paper = service.generate(c.reviewer, c.book, MONTH)
    service.review(c.owner, c.book, paper["id"], "核对来源和生成期间", 1)

    def read():
        workload = EfficiencyService(c.db).workload(c.owner, MONTH)
        return {item["company_id"]: item["roles"]["tax"] for item in workload["items"]}

    before = read()
    assert before[c.company] == {"volume": 1, "pending": 0}
    assert before[c.other_company] == {"volume": 0, "pending": 0}
    service.set_profile(c.owner, c.book, profile(effective_from=MONTH))
    after = read()
    assert after[c.company] == {"volume": 1, "pending": 1}
    assert after[c.other_company] == before[c.other_company]
