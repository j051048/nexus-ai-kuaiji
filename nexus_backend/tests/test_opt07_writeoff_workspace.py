"""OPT07：核销单进入统一待办（实时、投影、权限收口、办结消失）。"""

from app.accounting.review import ReviewService
from app.business.service import BusinessService
from app.cases.service import CaseService
from app.workspace.projection import projection_clean, refresh_company
from app.workspace.service import WorkspaceService
from app.writeoff.models import (
    WriteoffConfirm,
    WriteoffPartInput,
    WriteoffPost,
    WriteoffReview,
    WriteoffVersionRequest,
)
from test_opt07_writeoff import (  # noqa: F401
    _create_order,
    _spec,
    case,
)


def _workspace(case):
    business = BusinessService(case.db)
    return WorkspaceService(
        case.db,
        case.accounting,
        business,
        ReviewService(case.db, case.accounting),
        CaseService(case.db, business),
    )


def _company(case):
    with case.db.transaction() as conn:
        row = conn.execute(
            "SELECT firm_id,company_id FROM books WHERE id=?", (case.book["id"],)
        ).fetchone()
    return row["firm_id"], row["company_id"]


def test_writeoff_order_is_workspace_action_and_disappears_when_confirmed(case):
    item = case.item("合成客户甲", "receivable", "100.00", 5, "1122")
    order = _create_order(
        case,
        allocations=[WriteoffPartInput(item_id=item["id"], amount="80.00")],
        voucher_spec=_spec(case, "1002", "1122", "80.00", "合成客户甲十月规费收款"),
        idempotency_key="opt07-ws-order-0001",
    )["order"]
    order_id = order["id"]
    workspace = _workspace(case)

    tasks = workspace.list(case.maker, bucket="all", kind="writeoff")["tasks"]
    assert [task["ref"] for task in tasks] == [order_id]
    task = tasks[0]
    assert task["object_id"] == order_id
    assert task["book_id"] == case.book["id"]
    assert task["state"] == "open"
    assert task["title"].startswith("回单核销 ")
    assert "合成客户甲" in task["title"]
    assert task["action_label"] == "办理回单核销"
    assert task["bucket"] == "action"
    assert task["available_action"] == "can_act"
    assert task["business_action"] == "办理回单核销"
    assert task["amount"] == "80.00"
    assert task["key"] == f"writeoff:{order_id}"
    assert workspace.get(case.maker, "writeoff", order_id)["object_id"] == order_id
    # 复核人也可在待办看到并办理；只读查看者不在编辑范围，看不到该任务。
    assert [
        t["ref"] for t in workspace.list(case.reviewer, bucket="all", kind="writeoff")["tasks"]
    ] == [order_id]
    assert workspace.list(case.viewer, bucket="all", kind="writeoff")["tasks"] == []

    # 创建核销单即触发投影置脏；显式刷新后投影与实时结果一致。
    firm_id, company_id = _company(case)
    with case.db.transaction() as conn:
        assert not projection_clean(conn, case.maker)
    with case.db.transaction(write=True, system=True) as conn:
        refresh_company(conn, case.db, firm_id, company_id)
    with case.db.transaction() as conn:
        assert projection_clean(conn, case.maker)
    live = workspace.list(case.maker, bucket="all", kind="writeoff", use_projection=False)
    projected = workspace.list(case.maker, bucket="all", kind="writeoff")
    assert projected == live
    assert [t["object_id"] for t in projected["tasks"]] == [order_id]

    # 接受建议不改变核销状态，任务仍在待办。
    accepted = case.writeoff.accept(
        case.maker, order_id, WriteoffVersionRequest(expected_version=1)
    )
    assert accepted["writeoff_status"] == "open"
    assert [
        t["ref"] for t in workspace.list(case.maker, bucket="all", kind="writeoff")["tasks"]
    ] == [order_id]

    pending = case.writeoff.confirm(
        case.maker,
        order_id,
        WriteoffConfirm(expected_version=2, reason="OPT07 待办确认核销"),
    )
    assert pending["writeoff_status"] == "open"
    review_request = pending["voucher_review"]
    case.writeoff.review(
        case.reviewer,
        order_id,
        WriteoffReview(
            expected_version=3,
            expected_review_version=review_request["version"],
            expected_policy_version=review_request["policy_version"],
            reason="OPT07 待办独立复核合成凭证",
        ),
    )
    posted = case.writeoff.post(
        case.reviewer,
        order_id,
        WriteoffPost(expected_version=4, expected_review_version=review_request["version"] + 1),
    )
    assert posted["writeoff_status"] == "confirmed"

    # 核销完成即离开待办；投影脏时回退实时查询，刷新后两者同样为空。
    assert workspace.list(case.maker, bucket="all", kind="writeoff")["tasks"] == []
    assert (
        workspace.list(case.maker, bucket="all", kind="writeoff", use_projection=False)["tasks"]
        == []
    )
    with case.db.transaction() as conn:
        assert not projection_clean(conn, case.maker)
    with case.db.transaction(write=True, system=True) as conn:
        refresh_company(conn, case.db, firm_id, company_id)
    with case.db.transaction() as conn:
        assert projection_clean(conn, case.maker)
    assert workspace.list(case.maker, bucket="all", kind="writeoff")["tasks"] == []
