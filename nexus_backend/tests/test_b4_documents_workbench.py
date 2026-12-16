"""P2 B4 单据工作台 v1：我的待办、批量复核、异常原因与来源跳转。"""

from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.accounting.directory import DirectoryService
from app.accounting.domain import AccountingError, Actor
from app.accounting.models import (
    BookCreate,
    BookMemberGrant,
    CompanyCreate,
    FirmMemberGrant,
)
from app.accounting.service import AccountingService
from app.documents.models import (
    DocumentBatchApprove,
    DocumentBatchItem,
    DocumentBatchReject,
    DocumentCreate,
    DocumentExceptionCreate,
    DocumentReject,
    DocumentSubmit,
)
from app.main import create_app
from test_p1_01_document_chain import _http_auth, _http_client
from test_p1_02_document_vouchers import _balanced_lines, docs


def _create(docs, actor=None, *, summary="工作台合成单据", document_type="income_confirmation"):
    return docs.service.create(
        actor or docs.creator,
        docs.book["id"],
        DocumentCreate(
            document_type=document_type,
            document_date="2026-10-15",
            summary=summary,
            counterparty="合成客户",
            lines=_balanced_lines(),
        ),
    )


def _submit(docs, document, actor=None):
    return docs.service.submit(
        actor or docs.creator,
        docs.book["id"],
        document["id"],
        DocumentSubmit(expected_version=document["version"]),
    )


def _ids(response):
    return [item["id"] for item in response["items"]]


def test_todos_only_return_permitted_documents_and_filters(docs):
    draft = _create(docs, summary="草稿待完善")
    submitted = _submit(docs, _create(docs, summary="待复核单据"))
    rejected_seed = _create(docs, summary="将被驳回")
    submitted_for_reject = _submit(docs, rejected_seed)
    rejected = docs.service.reject(
        docs.reviewer,
        docs.book["id"],
        rejected_seed["id"],
        DocumentReject(expected_version=submitted_for_reject["version"], note="金额需核对"),
    )

    creator_todos = docs.service.todos(docs.creator)
    author_items = {
        item["id"]: item
        for item in creator_todos["items"]
        if item["todo_kind"] == "author"
    }
    assert set(author_items) == {draft["id"], rejected["id"]}
    assert all(item["can_edit"] is True for item in author_items.values())
    assert all(item["can_review"] is False for item in author_items.values())
    assert creator_todos["counts"]["author"] == 2
    assert creator_todos["counts"]["review"] == 0
    assert all(item["todo_kind"] != "review" for item in creator_todos["items"])

    reviewer_todos = docs.service.todos(docs.reviewer)
    review_items = {
        item["id"]: item
        for item in reviewer_todos["items"]
        if item["todo_kind"] == "review"
    }
    assert set(review_items) == {submitted["id"]}
    assert review_items[submitted["id"]]["can_review"] is True
    assert review_items[submitted["id"]]["company_name"] == "P1 凭证虚构企业"
    assert review_items[submitted["id"]]["book_name"] == "P1 凭证账套"
    assert reviewer_todos["counts"]["review"] == 1

    # 同一账套的另一位编辑看不到别人的草稿，也没有复核待办。
    editor_todos = docs.service.todos(docs.editor)
    assert editor_todos["items"] == []
    assert editor_todos["total"] == 0

    # 第二个公司/账套中由管理员创建的单据不会出现在无权成员的待办里。
    directory = DirectoryService(docs.db)
    accounting = AccountingService(docs.db)
    second_company = directory.create_company(
        docs.manager, CompanyCreate(name="第二合成企业")
    )
    second_book = accounting.create_book(
        docs.manager,
        BookCreate(
            name="第二合成账套",
            period="2026-10",
            company_id=second_company["id"],
        ),
    )
    second_doc = docs.service.create(
        docs.manager,
        second_book["id"],
        DocumentCreate(
            document_type="income_confirmation",
            document_date="2026-10-15",
            summary="第二账套收入",
            counterparty="合成客户二",
            lines=_balanced_lines(),
        ),
    )
    creator_after = docs.service.todos(docs.creator)
    assert second_doc["id"] not in _ids(creator_after)
    reviewer_after = docs.service.todos(docs.reviewer)
    assert second_doc["id"] not in _ids(reviewer_after)

    manager_todos = docs.service.todos(docs.manager, kind="author")
    assert second_doc["id"] in _ids(manager_todos)
    scoped = docs.service.todos(
        docs.manager, company_id=second_company["id"], kind="author"
    )
    assert _ids(scoped) == [second_doc["id"]]
    assert scoped["items"][0]["company_name"] == "第二合成企业"
    assert scoped["items"][0]["book_name"] == "第二合成账套"
    assert scoped["total"] == 1 and scoped["has_more"] is False

    # 状态与类型筛选、分页。
    assert _ids(docs.service.todos(docs.creator, status="rejected")) == [rejected["id"]]
    assert _ids(docs.service.todos(docs.creator, status="draft")) == [draft["id"]]
    assert docs.service.todos(docs.creator, kind="review")["total"] == 0
    paged = docs.service.todos(docs.creator, limit=1, offset=0)
    assert len(paged["items"]) == 1 and paged["total"] == 2 and paged["has_more"] is True
    second_page = docs.service.todos(docs.creator, limit=1, offset=1)
    assert len(second_page["items"]) == 1 and second_page["has_more"] is False
    assert docs.service.todos(docs.creator, period="2026-11")["total"] == 0
    assert docs.service.todos(docs.creator, company_id="missing-company")["total"] == 0


def test_batch_review_checks_each_item_for_permission_version_and_separation(docs):
    first = _submit(docs, _create(docs, summary="批量批准一"))
    second = _submit(docs, _create(docs, summary="批量批准二"))
    third = _submit(docs, _create(docs, summary="批量驳回"))

    mixed = docs.service.batch_approve(
        docs.reviewer,
        docs.book["id"],
        DocumentBatchApprove(
            items=[
                DocumentBatchItem(
                    document_id=first["id"], expected_version=first["version"]
                ),
                # 旧版本：另一请求已更新，必须失败并回显当前状态
                DocumentBatchItem(
                    document_id=second["id"],
                    expected_version=second["version"] - 1,
                ),
                DocumentBatchItem(document_id="missing-doc", expected_version=1),
                DocumentBatchItem(
                    document_id=first["id"], expected_version=first["version"]
                ),
            ],
            note="批量核对无误",
        ),
    )
    assert mixed["action"] == "approve"
    assert mixed["total"] == 4 and mixed["succeeded"] == 1 and mixed["failed"] == 3
    results = mixed["results"]
    assert results[0]["success"] is True
    assert results[0]["status"] == "approved" and results[0]["status_label"] == "已批准"
    assert results[0]["version"] == first["version"] + 1
    assert results[0]["document_no"] == first["document_no"]
    assert results[1]["success"] is False and results[1]["status_code"] == 409
    assert "刷新" in results[1]["error"]
    assert results[1]["status"] == "submitted" and results[1]["version"] == second["version"]
    assert results[2]["success"] is False and results[2]["status_code"] == 404
    assert results[3]["success"] is False and results[3]["status_code"] == 409
    assert "重复" in results[3]["error"]

    stored_first = docs.service.detail(docs.reviewer, docs.book["id"], first["id"])
    assert stored_first["status"] == "approved"
    stored_second = docs.service.detail(docs.reviewer, docs.book["id"], second["id"])
    assert stored_second["status"] == "submitted"

    # 无复核权限的编辑整批都失败，不会因为请求由服务端发起而跳过权限。
    denied = docs.service.batch_approve(
        docs.editor,
        docs.book["id"],
        DocumentBatchApprove(
            items=[
                DocumentBatchItem(
                    document_id=third["id"], expected_version=third["version"]
                )
            ],
            note="越权批量",
        ),
    )
    assert denied["succeeded"] == 0 and denied["failed"] == 1
    assert denied["results"][0]["status_code"] == 403
    assert "权限" in denied["results"][0]["error"]

    # 管理员自建自提的单据：批量复核仍受制单/复核分离约束。
    self_doc = _create(docs, docs.manager, summary="管理员自建")
    self_doc = _submit(docs, self_doc, docs.manager)
    self_attempt = docs.service.batch_approve(
        docs.manager,
        docs.book["id"],
        DocumentBatchApprove(
            items=[
                DocumentBatchItem(
                    document_id=self_doc["id"], expected_version=self_doc["version"]
                )
            ],
            note="自审尝试",
        ),
    )
    assert self_attempt["succeeded"] == 0
    assert self_attempt["results"][0]["status_code"] == 403
    assert "制单人或提交人" in self_attempt["results"][0]["error"]

    rejected = docs.service.batch_reject(
        docs.reviewer,
        docs.book["id"],
        DocumentBatchReject(
            items=[
                DocumentBatchItem(
                    document_id=third["id"], expected_version=third["version"]
                ),
                DocumentBatchItem(
                    document_id=second["id"], expected_version=second["version"]
                ),
            ],
            note="摘要需补充依据",
        ),
    )
    assert rejected["action"] == "reject"
    assert rejected["succeeded"] == 2 and rejected["failed"] == 0
    assert all(item["status"] == "rejected" for item in rejected["results"])
    stored_third = docs.service.detail(docs.reviewer, docs.book["id"], third["id"])
    assert stored_third["status"] == "rejected"
    assert stored_third["review_note"] == "摘要需补充依据"

    with pytest.raises(ValidationError):
        DocumentBatchReject(
            items=[
                DocumentBatchItem(
                    document_id=third["id"], expected_version=third["version"]
                )
            ],
            note="",
        )
    with pytest.raises(ValidationError):
        DocumentBatchApprove(items=[])


def test_exception_records_are_audited_and_append_only(docs):
    document = _create(docs, summary="异常登记单据")
    initial = docs.service.detail(docs.creator, docs.book["id"], document["id"])
    assert initial["exceptions"] == []
    assert initial["source"]["kind"] == "manual"
    assert initial["source"]["kind_label"] == "工作台手工制单"
    assert initial["source"]["ledger_section"] is None
    assert initial["source"]["source_ref"] == document["document_no"]

    recorded = docs.service.add_exception(
        docs.creator,
        docs.book["id"],
        document["id"],
        DocumentExceptionCreate(
            category="amount_mismatch",
            reason="  金额与原始单据相差 0.01 元  ",
        ),
    )
    assert recorded["version"] == initial["version"]
    assert recorded["status"] == initial["status"]
    assert len(recorded["exceptions"]) == 1
    exception = recorded["exceptions"][0]
    assert exception["category"] == "amount_mismatch"
    assert exception["category_label"] == "金额或科目不一致"
    assert exception["reason"] == "金额与原始单据相差 0.01 元"
    assert exception["registered_by"] == docs.creator.user_id
    assert recorded["events"][-1]["action"] == "exception_recorded"
    assert recorded["events"][-1]["action_label"] == "登记异常"
    assert "[金额或科目不一致]" in recorded["events"][-1]["note"]

    second = docs.service.add_exception(
        docs.reviewer,
        docs.book["id"],
        document["id"],
        DocumentExceptionCreate(category="source_missing", reason="缺少合同原件"),
    )
    assert len(second["exceptions"]) == 2
    assert [item["category"] for item in second["exceptions"]] == [
        "amount_mismatch",
        "source_missing",
    ]

    # 只读成员可以读单据但不能登记异常。
    directory = DirectoryService(docs.db)
    identity = SimpleNamespace(
        user_id="viewer_b4",
        display_name="viewer_b4",
        email="viewer_b4@example.test",
    )
    directory.register_identity(identity)
    directory.grant_firm_member(
        docs.manager, FirmMemberGrant(email=identity.email, role="viewer")
    )
    directory.grant_book_member(
        docs.manager,
        docs.book["id"],
        identity.user_id,
        BookMemberGrant(role="viewer"),
    )
    viewer = Actor(identity.user_id, docs.manager.firm_id)
    readable = docs.service.detail(viewer, docs.book["id"], document["id"])
    assert len(readable["exceptions"]) == 2
    with pytest.raises(AccountingError) as denied:
        docs.service.add_exception(
            viewer,
            docs.book["id"],
            document["id"],
            DocumentExceptionCreate(category="other", reason="越权登记"),
        )
    assert denied.value.status == 403

    # 原因校验：非法类别与过短原因被模型拒绝。
    with pytest.raises(ValidationError):
        DocumentExceptionCreate(category="unknown", reason="原因")
    with pytest.raises(ValidationError):
        DocumentExceptionCreate(category="other", reason=" a ")

    # 数据库层不可改、不可删、不可跨账套挂接：即使绕过服务也被触发器拒绝。
    import sqlite3

    with pytest.raises(sqlite3.IntegrityError):
        with docs.db.transaction(
            write=True,
            actor=docs.creator,
            company_id=docs.book["company_id"],
            write_scope="company",
        ) as conn:
            conn.execute(
                "UPDATE document_exception_records SET reason='篡改' WHERE id=?",
                (exception["id"],),
            )
    with pytest.raises(sqlite3.IntegrityError):
        with docs.db.transaction(
            write=True,
            actor=docs.creator,
            company_id=docs.book["company_id"],
            write_scope="company",
        ) as conn:
            conn.execute(
                "DELETE FROM document_exception_records WHERE id=?",
                (exception["id"],),
            )
    with pytest.raises(sqlite3.IntegrityError):
        with docs.db.transaction(
            write=True,
            actor=docs.manager,
            company_id=docs.book["company_id"],
            write_scope="company",
        ) as conn:
            conn.execute(
                "INSERT INTO document_exception_records "
                "(id, firm_id, company_id, book_id, document_id, category, reason, "
                "registered_by, registered_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    "dex_bad",
                    docs.manager.firm_id,
                    "other-company",
                    "other-book",
                    "missing-document",
                    "other",
                    "跨字段伪装",
                    docs.creator.user_id,
                    "2026-10-16T00:00:00Z",
                ),
            )


def test_source_link_points_back_to_payment_ledger_row(docs):
    document = _create(
        docs,
        summary="付款台账生成单据",
        document_type="payment_ledger",
    )
    with docs.db.transaction(
        write=True,
        actor=docs.creator,
        company_id=docs.book["company_id"],
        write_scope="company",
    ) as conn:
        conn.execute(
            "INSERT INTO payment_ledger_entries (id, firm_id, company_id, book_id, "
            "period, source_type, source_ref, supplier_name, amount_cents, "
            "payment_date, budget_code, account_code, counter_account_code, "
            "dedupe_key, document_id, source_url, created_by, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                "ple_b4_link",
                docs.manager.firm_id,
                docs.book["company_id"],
                docs.book["id"],
                "2026-10",
                "manual",
                "OA-PAY-0001",
                "合成供应商",
                11357,
                "2026-10-15",
                "BUD-01",
                "1122",
                "6001",
                "a" * 64,
                document["id"],
                "https://oa.example.test/paid/OA-PAY-0001",
                docs.creator.user_id,
                "2026-10-15T00:00:00Z",
                "2026-10-15T00:00:00Z",
            ),
        )
    detail = docs.service.detail(docs.creator, docs.book["id"], document["id"])
    source = detail["source"]
    assert source["kind"] == "payment_ledger"
    assert source["kind_label"] == "付款台账行"
    assert source["record_id"] == "ple_b4_link"
    assert source["source_ref"] == "OA-PAY-0001"
    assert source["source_url"] == "https://oa.example.test/paid/OA-PAY-0001"
    assert source["ledger_section"] == "payment"
    assert "合成供应商" in source["detail"]


def test_http_todos_batch_and_exception_routes(tmp_path):
    app = create_app(
        tmp_path / "b4-workbench.db",
        seed=True,
        attachment_root=tmp_path / "originals",
    )
    payload = {
        "document_type": "income_confirmation",
        "document_date": "2026-10-15",
        "summary": "HTTP 工作台单据",
        "counterparty": "合成客户",
        "lines": [
            {"summary": "应收账款", "account_code": "1122", "amount": "100.00"},
            {"summary": "主营收入", "account_code": "6001", "amount": "100.00"},
        ],
    }
    with _http_client(app) as client:
        accountant = _http_auth(client, "accountant")
        reviewer = _http_auth(client, "reviewer")
        books = client.get("/api/workbench", headers=accountant).json()["books"]
        book_id = books[0]["id"]
        first = client.post(
            f"/api/books/{book_id}/documents", headers=accountant, json=payload
        ).json()
        second = client.post(
            f"/api/books/{book_id}/documents", headers=accountant, json=payload
        ).json()
        draft = client.post(
            f"/api/books/{book_id}/documents", headers=accountant, json=payload
        ).json()
        for doc in (first, second):
            submitted = client.post(
                f"/api/books/{book_id}/documents/{doc['id']}/submit",
                headers=accountant,
                json={"expected_version": doc["version"]},
            )
            assert submitted.status_code == 200, submitted.text

        author_todos = client.get(
            "/api/documents/todos",
            headers=accountant,
            params={"kind": "author", "period": "2026-10"},
        )
        assert author_todos.status_code == 200, author_todos.text
        assert draft["id"] in [
            item["id"] for item in author_todos.json()["items"]
            if item["todo_kind"] == "author"
        ]
        review_todos = client.get(
            "/api/documents/todos",
            headers=reviewer,
            params={"kind": "review", "status": "submitted", "limit": 50},
        )
        assert review_todos.status_code == 200, review_todos.text
        review_ids = [item["id"] for item in review_todos.json()["items"]]
        assert first["id"] in review_ids and second["id"] in review_ids
        assert all(item["can_review"] for item in review_todos.json()["items"])

        submitted_first = client.get(
            f"/api/books/{book_id}/documents/{first['id']}", headers=reviewer
        ).json()
        submitted_second = client.get(
            f"/api/books/{book_id}/documents/{second['id']}", headers=reviewer
        ).json()
        batch = client.post(
            f"/api/books/{book_id}/documents/batch/approve",
            headers=reviewer,
            json={
                "items": [
                    {
                        "document_id": first["id"],
                        "expected_version": submitted_first["version"],
                    },
                    {
                        "document_id": second["id"],
                        "expected_version": submitted_second["version"] - 1,
                    },
                ],
                "note": "HTTP 批量批准",
            },
        )
        assert batch.status_code == 200, batch.text
        body = batch.json()
        assert body["succeeded"] == 1 and body["failed"] == 1
        assert body["results"][0]["success"] is True
        assert body["results"][1]["status_code"] == 409
        assert body["results"][1]["version"] == submitted_second["version"]

        short_note = client.post(
            f"/api/books/{book_id}/documents/batch/reject",
            headers=reviewer,
            json={
                "items": [
                    {
                        "document_id": second["id"],
                        "expected_version": submitted_second["version"],
                    }
                ],
                "note": "",
            },
        )
        assert short_note.status_code == 422

        exception = client.post(
            f"/api/books/{book_id}/documents/{draft['id']}/exceptions",
            headers=accountant,
            json={"category": "incomplete", "reason": "缺少发票复印件"},
        )
        assert exception.status_code == 201, exception.text
        exception_body = exception.json()
        assert exception_body["exceptions"][-1]["category"] == "incomplete"
        assert exception_body["exceptions"][-1]["reason"] == "缺少发票复印件"
        assert exception_body["source"]["kind"] == "manual"
        bad_category = client.post(
            f"/api/books/{book_id}/documents/{draft['id']}/exceptions",
            headers=accountant,
            json={"category": "bogus", "reason": "非法类别"},
        )
        assert bad_category.status_code == 422
        forbidden = client.post(
            f"/api/books/{book_id}/documents/{first['id']}/exceptions",
            headers={"Authorization": "Bearer invalid-token"},
            json={"category": "other", "reason": "未登录"},
        )
        assert forbidden.status_code == 401
