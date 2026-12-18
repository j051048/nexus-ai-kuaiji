from app.agent.service import AgentOrchestratorService
from test_opt07_writeoff import case  # noqa: F401
from test_opt11_investigation import _bank_receipt, _inv, _run


def test_only_my_exact_run_is_discoverable_during_submit(case):
    service = AgentOrchestratorService(case.db)
    key = "ui-await-run-0001"
    book = case.book["id"]
    result = _run(
        service,
        case.maker,
        book,
        "bank_match",
        {"investigation": _inv("bank_unmatched", _bank_receipt(case))},
        key=key,
    )
    assert service.list_runs(case.reviewer, book, request_key=key)["total"] == 0
    assert service.list_runs(case.maker, book, request_key=key + "x")["runs"] == []
    assert (
        service.list_runs(case.maker, book, request_key=key)["runs"][0]["id"] == result["run"]["id"]
    )
