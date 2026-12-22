from test_business_postgres import business_case, business_postgres  # noqa: F401
from test_desk_todo_reads import check_desk_branches, check_reads
from test_stage12_workspace_postgres import workspace


def test_desk_reads_with_restricted_role(business_case, monkeypatch):
    c = business_case
    check_reads(c.db, c.owner, [c.book, c.other_book], monkeypatch)


def test_restricted_desk_plans_only_relevant_sources(business_case, monkeypatch):
    check_desk_branches(workspace(business_case), business_case.owner, monkeypatch)
