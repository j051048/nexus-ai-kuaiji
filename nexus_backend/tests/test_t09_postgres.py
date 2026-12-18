from test_fix03_tplus_postgres import (
    business_case,
    business_postgres,
    pytestmark,
    _posted,
    _create_batch,
)  # noqa: F401
from test_t09_handoff import handoff, TplusService


def test_posting_evidence(business_case):
    c = business_case
    _posted(c)
    s = TplusService(c.db)
    handoff(s, c.owner, _create_batch(s, c, c.owner, "T09"))


def test_pg_project_handoff(business_case):
    from types import SimpleNamespace
    from app.ledgers.service import LedgersService
    from app.ledgers.models import EntityCreate
    from app.posting.service import PostingService
    from test_tax02_closing import _account, _line, _post

    c = business_case
    accounts = _posted(c)
    ctx = SimpleNamespace(db=c.db, manager=c.owner, book={"id": c.book})
    project = LedgersService(c.db).create_entity(
        c.owner, c.book, EntityCreate(kind="project", code="XM09", name="营运车辆")
    )
    expense = _account(ctx, "6602.09", "项目费用", "expense", "debit", ("project",))
    _post(
        ctx,
        PostingService(c.db),
        [
            _line(expense, debit="5.99", aux={"project": project["id"]}),
            _line(dict(accounts["1002"], version=1), credit="5.99"),
        ],
        "t09-pg-project",
    )
    data = _create_batch(TplusService(c.db), c, c.owner, "T09-aux")
    assert "XM09" in data["content"]["content"]
    assert len(data["items"]) == 2
