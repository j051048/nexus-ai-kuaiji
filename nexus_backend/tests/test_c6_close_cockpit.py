"""P2 C6 月结驾驶舱 v1：只读聚合真实单据链、逾期与异常，并受当前授权范围约束。

覆盖：9 个节点来自真实单据/凭证/归档/报表/税务记录；公司/期间/状态筛选；
逾期资料与异常工单；异常池；权限隔离；只读不写；HTTP 路由与校验。
"""

from types import SimpleNamespace

import pytest

from app.accounting.directory import DirectoryService
from app.accounting.domain import AccountingError, Actor
from app.accounting.models import CompanyMemberGrant, FirmMemberGrant
from app.accounting.service import AccountingService
from app.business.service import BusinessService
from app.cases.models import CaseCreate
from app.cases.service import CaseService
from app.documents.models import DocumentExceptionCreate
from app.exception_pool.service import ExceptionPoolService
from app.main import create_app
from app.monthly.workbench import MonthlyWorkbenchService
from app.service_plans.models import Generate, TemplateCreate, TemplateItem
from app.service_plans.service import ServicePlansService
from test_business import approved, business, handoff  # noqa: F401
from test_p1_01_document_chain import _http_auth, _http_client
from test_p1_02_document_vouchers import (  # noqa: F401
    _approved_document,
    _balanced_lines,
    _generate_and_post,
    docs,
)

NODE_KEYS = [
    "income",
    "receipt",
    "arrears",
    "payment",
    "accrual",
    "voucher",
    "archive",
    "report",
    "tax",
]


class _NoFindings:
    def exceptions(self, actor, company_id=None, limit=50, offset=0):
        return {"findings": [], "total": 0}


def _service(db):
    business_service = BusinessService(db)
    return MonthlyWorkbenchService(
        db, AccountingService(db), business_service, CaseService(db, business_service)
    )


def _cockpit(docs, actor=None, **kwargs):
    return _service(docs.db).cockpit(
        actor or docs.manager,
        kwargs.get("period", "2026-10"),
        kwargs.get("company_id"),
        kwargs.get("status", "all"),
    )


def _company_id(docs):
    with docs.db.transaction(actor=docs.manager) as conn:
        return conn.execute(
            "SELECT company_id FROM books WHERE id=?", (docs.book["id"],)
        ).fetchone()[0]


def _join_company(docs, actor, role):
    DirectoryService(docs.db).grant_company_member(
        docs.manager,
        _company_id(docs),
        CompanyMemberGrant(
            email=f"{actor.user_id}@example.test", role=role, department_id=None
        ),
    )


def test_cockpit_aggregates_real_document_chain_and_filters(docs):
    company_id = _company_id(docs)
    initial = _cockpit(docs)
    assert initial["period"] == "2026-10"
    assert initial["status"] == "all"
    assert initial["company_id"] is None
    assert [company["company_id"] for company in initial["companies"]] == [company_id]
    assert len(initial["items"]) == 1
    first = initial["items"][0]
    assert first["book_id"] == docs.book["id"]
    assert first["book_name"] == "P1 凭证账套"
    assert first["company_id"] == company_id
    assert first["period"] == "2026-10"
    assert first["status"] == "not_started"
    assert first["status_label"] == "未开始"
    assert [node["key"] for node in first["nodes"]] == NODE_KEYS
    assert all(node["status"] == "not_started" for node in first["nodes"])
    nodes = {node["key"]: node for node in first["nodes"]}
    assert nodes["income"]["destination"]["documentType"] == "income_confirmation"
    assert nodes["income"]["destination"]["bookId"] == docs.book["id"]
    assert nodes["voucher"]["destination"]["view"] == "accounting"
    assert nodes["archive"]["destination"]["view"] == "delivery"
    assert nodes["tax"]["destination"]["section"] == "tax"
    assert initial["summary"] == {
        "books": 1,
        "complete": 0,
        "in_progress": 0,
        "not_started": 1,
        "blocked": 0,
        "overdue": 0,
        "exceptions": 0,
        "document_exceptions": 0,
    }
    assert len(initial["notes"]) == 4

    # 已复核但未生成凭证的单据：收入节点完成，凭证节点进行中。
    document = _approved_document(docs, summary="C6 驾驶舱合成收入")
    after_document = _cockpit(docs)["items"][0]
    nodes = {node["key"]: node for node in after_document["nodes"]}
    assert nodes["income"]["status"] == "complete"
    assert nodes["income"]["counts"]["approved"] == 1
    assert nodes["voucher"]["status"] == "in_progress"
    assert nodes["voucher"]["counts"]["expected_generation"] == 1
    assert nodes["voucher"]["counts"]["posted_generation"] == 0
    assert nodes["voucher"]["counts"]["pending"] == 0
    assert after_document["status"] == "in_progress"
    assert after_document["status_label"] == "进行中"

    # 生成并复核入账后，凭证节点完成。
    _generate_and_post(docs, document)
    after_voucher = _cockpit(docs)["items"][0]
    nodes = {node["key"]: node for node in after_voucher["nodes"]}
    assert nodes["voucher"]["status"] == "complete"
    assert nodes["voucher"]["counts"]["posted_generation"] == 1
    assert nodes["voucher"]["counts"]["pending"] == 0

    # 单据异常登记计入本月异常记录；同步异常池后升级为有异常。
    docs.service.add_exception(
        docs.creator,
        docs.book["id"],
        document["id"],
        DocumentExceptionCreate(
            category="amount_mismatch", reason="合成发票金额与单据不一致"
        ),
    )
    after_record = _cockpit(docs)["items"][0]
    assert after_record["exceptions"] == {"open_pool": 0, "document_records": 1}
    assert after_record["status"] == "in_progress"
    synced = ExceptionPoolService(docs.db, intelligence=_NoFindings()).sync(
        docs.manager, company_id=company_id
    )
    assert synced["items_created"] >= 1
    after_pool = _cockpit(docs)
    item = after_pool["items"][0]
    assert item["exceptions"]["open_pool"] >= 1
    assert item["exceptions"]["document_records"] == 1
    assert item["status"] == "blocked"
    assert item["status_label"] == "有异常"
    assert after_pool["summary"]["blocked"] == 1
    assert after_pool["summary"]["exceptions"] == item["exceptions"]["open_pool"]

    # 状态筛选只保留匹配项；汇总与筛选后的列表一致，公司选项不受状态筛选影响。
    blocked = _cockpit(docs, status="blocked")
    assert [row["book_id"] for row in blocked["items"]] == [docs.book["id"]]
    assert blocked["summary"]["books"] == 1
    assert blocked["companies"] == initial["companies"]
    complete = _cockpit(docs, status="complete")
    assert complete["items"] == []
    assert complete["summary"]["books"] == 0
    assert complete["companies"] == initial["companies"]

    # 公司筛选：匹配返回，不存在时为空但公司选项仍列出当前授权范围。
    matched = _cockpit(docs, company_id=company_id)
    assert [row["book_id"] for row in matched["items"]] == [docs.book["id"]]
    assert matched["company_id"] == company_id
    missing = _cockpit(docs, company_id="not-a-company")
    assert missing["items"] == []
    assert missing["summary"]["books"] == 0
    assert missing["companies"] == initial["companies"]

    # 空月份不推断任何进度。
    other_period = _cockpit(docs, period="2026-09")
    assert other_period["items"] == []


def test_cockpit_counts_overdue_material_request_and_is_read_only(docs):
    _join_company(docs, docs.creator, "employee")
    plans = ServicePlansService(docs.db, AccountingService(docs.db), BusinessService(docs.db))
    template = plans.create_template(
        docs.manager,
        docs.book["id"],
        TemplateCreate(
            name="C6 月度资料",
            reason="明确本月必需资料与到期日",
            items=[
                TemplateItem(
                    key="bank",
                    title="银行流水",
                    required=True,
                    due_day=10,
                    due_month_offset=0,
                    assignee_user_id=docs.creator.user_id,
                )
            ],
        ),
    )
    generated = plans.generate(
        docs.manager, docs.book["id"], template["id"], Generate(expected_version=1, reason="生成本月资料请求")
    )
    assert generated["created"] == 1

    tables = [
        "accounting_documents",
        "vouchers",
        "monthly_delivery_packages",
        "tax_workpapers",
        "audit_events",
        "material_requests",
        "case_tasks",
        "exception_pool_items",
        "document_exception_records",
    ]

    def counts():
        with docs.db.transaction() as conn:
            return {
                table: conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
                for table in tables
            }

    before = counts()
    result = _cockpit(docs)
    after = counts()
    assert before == after

    item = result["items"][0]
    assert item["overdue"] == {"cases": 0, "materials": 1, "total": 1}
    assert item["status"] == "blocked"
    assert result["summary"]["overdue"] == 1
    assert result["summary"]["blocked"] == 1


def test_cockpit_counts_overdue_case_task_through_business_handoff(business):
    case = business
    event = approved(case)
    handoff(case, event)
    task = CaseService(case.db, case.service).create(
        case.actors["finance"],
        CaseCreate(
            event_id=event["id"],
            kind="exception",
            title="C6 合成逾期异常工单",
            reason="超过约定期限仍未补齐资料",
            priority="urgent",
            due_on="2020-01-01",
            idempotency_key="c6-overdue-case-0001",
        ),
    )
    assert task["event_id"] == event["id"]

    service = _service(case.db)
    whole = service.cockpit(case.manager, "2026-10")
    assert len(whole["items"]) == 2
    by_book = {item["book_id"]: item for item in whole["items"]}
    first = by_book[case.book["id"]]
    assert first["overdue"] == {"cases": 1, "materials": 0, "total": 1}
    assert first["status"] == "blocked"
    other = by_book[case.other_book["id"]]
    assert other["overdue"]["total"] == 0
    assert whole["summary"]["overdue"] == 1
    assert whole["summary"]["blocked"] == 1

    filtered = service.cockpit(case.manager, "2026-10", company_id=case.company["id"])
    assert [item["book_id"] for item in filtered["items"]] == [case.book["id"]]
    assert {company["company_id"] for company in filtered["companies"]} == {
        case.company["id"],
        case.other["id"],
    }
    assert filtered["summary"]["books"] == 1
    assert filtered["summary"]["overdue"] == 1


def test_cockpit_scope_hides_unrelated_books_and_rejects_invalid_input(docs):
    directory = DirectoryService(docs.db)
    identity = SimpleNamespace(
        user_id="outsider", display_name="outsider", email="outsider@example.test"
    )
    directory.register_identity(identity)
    directory.grant_firm_member(
        docs.manager, FirmMemberGrant(email=identity.email, role="operator")
    )
    outsider = Actor(identity.user_id, docs.manager.firm_id)
    hidden = _cockpit(docs, outsider)
    assert hidden["items"] == []
    assert hidden["companies"] == []
    assert hidden["summary"]["books"] == 0

    # 未登记身份无法查看驾驶舱。
    with pytest.raises(AccountingError) as error:
        _cockpit(docs, Actor("stranger", docs.manager.firm_id))
    assert error.value.status == 403

    # 日期与状态参数由服务端校验，不静默回退。
    with pytest.raises(AccountingError):
        _cockpit(docs, period="2026-13")
    with pytest.raises(AccountingError):
        _cockpit(docs, period="2026-10-01")
    with pytest.raises(AccountingError):
        _cockpit(docs, status="done")


def test_cockpit_http_route_and_validation(tmp_path):
    app = create_app(
        tmp_path / "c6-cockpit-http.db",
        seed=True,
        attachment_root=tmp_path / "originals",
    )
    with _http_client(app) as client:
        headers = _http_auth(client, "accountant")
        response = client.get(
            "/api/monthly/cockpit", params={"period": "2026-10"}, headers=headers
        )
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["period"] == "2026-10"
        assert payload["items"], "演示账套应出现在驾驶舱中"
        assert all(len(item["nodes"]) == 9 for item in payload["items"])
        assert payload["summary"]["books"] == len(payload["items"])
        assert payload["companies"]

        blocked = client.get(
            "/api/monthly/cockpit",
            params={"period": "2026-10", "status": "blocked"},
            headers=headers,
        )
        assert blocked.status_code == 200, blocked.text
        blocked_payload = blocked.json()
        assert all(item["status"] == "blocked" for item in blocked_payload["items"])
        assert blocked_payload["summary"]["books"] == len(blocked_payload["items"])
        assert blocked_payload["companies"] == payload["companies"]

        assert (
            client.get(
                "/api/monthly/cockpit", params={"period": "2026-13"}, headers=headers
            ).status_code
            == 422
        )
        assert (
            client.get(
                "/api/monthly/cockpit",
                params={"period": "2026-10", "status": "done"},
                headers=headers,
            ).status_code
            == 422
        )
        assert (
            client.get("/api/monthly/cockpit", params={"period": "2026-10"}).status_code
            == 401
        )
        assert (
            client.post(
                "/api/monthly/cockpit", params={"period": "2026-10"}, headers=headers
            ).status_code
            == 405
        )
