"""Real-flow regressions for employee return_reason projection and assistant missing-period links."""

from app.accounting.review import ReviewService
from app.assistant.service import _build_quick_links
from app.business.models import BusinessEventUpdate, ReturnRequest
from app.cases.service import CaseService
from app.workspace.service import WorkspaceService
from test_business import business, submitted


def test_workspace_tasks_exposes_latest_return_reason_for_current_submitted_version(business):
    case = business
    ws = WorkspaceService(
        case.db,
        case.ledger,
        case.service,
        ReviewService(case.db, case.ledger),
        CaseService(case.db, case.service),
    )
    employee = case.actors["employee"]
    approver = case.actors["approver"]
    finance = case.actors["finance"]

    first_submitted = submitted(case, description="十一月车辆维修费用报销", amount="188.50")
    returned_v1 = case.service.return_event(
        approver,
        first_submitted["id"],
        ReturnRequest(expected_version=first_submitted["version"], reason="请补充行程单原件"),
    )

    first_tasks = ws.list(employee, bucket="action", use_projection=False)["tasks"]
    first_row = next(item for item in first_tasks if item["event_id"] == returned_v1["id"])
    assert first_row["title"] == "十一月车辆维修费用报销"
    assert first_row["state"] == "returned"
    assert first_row["return_reason"] == "请补充行程单原件"

    # 员工补件重提后再次被退回，必须只展示最新有效提交版本的退回原因
    updated = case.service.update(
        employee,
        returned_v1["id"],
        BusinessEventUpdate(
            expected_version=returned_v1["version"],
            payload={**returned_v1["payload"], "amount": "198.50"},
        ),
    )
    resubmitted = case.service.submit(employee, updated["id"], updated["version"])
    returned_v2 = case.service.return_event(
        approver,
        resubmitted["id"],
        ReturnRequest(
            expected_version=resubmitted["version"],
            reason="请补充本次差旅用途和行程原件",
        ),
    )

    second_tasks = ws.list(employee, bucket="action", use_projection=False)["tasks"]
    second_row = next(item for item in second_tasks if item["event_id"] == returned_v2["id"])
    assert second_row["title"] == "十一月车辆维修费用报销"
    assert second_row["return_reason"] == "请补充本次差旅用途和行程原件"

    # 仅本人退回件出现在员工待办，企业财务待办不会越权看到该退回草稿
    finance_tasks = ws.list(finance, bucket="action", use_projection=False)["tasks"]
    assert all(item.get("event_id") != returned_v2["id"] for item in finance_tasks)


def test_assistant_missing_period_quick_links_carry_independent_period_field():
    snapshot = {
        "focused_company": {
            "company_id": "comp-a",
            "company_name": "宁波澄光精密科技有限公司",
            "target_period": "2026-11",
            "missing_target_period": True,
            "books": [],
        },
        "group_overview": {
            "target_period": "2026-11",
            "companies": [
                {
                    "company_id": "comp-b",
                    "company_name": "杭州青屿空间设计有限公司",
                    "missing_target_period": True,
                    "latest_available_period": "2026-10",
                    "books": [],
                }
            ],
        },
    }
    links = _build_quick_links(snapshot, {"answer": "这两家公司 2026-11 尚未建账。"})
    by_company = {item["company_id"]: item for item in links if item["kind"] == "company_missing"}

    assert by_company["comp-a"]["period"] == "2026-11"
    assert by_company["comp-b"]["period"] == "2026-11"
