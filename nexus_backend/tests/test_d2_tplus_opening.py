"""D2 T+ opening migration: templates, uploads, validation, build, freeze receipt.

Synthetic data only. Covers batch idempotency, file template validation, blocking
differences, version snapshots, freeze receipt immutability, role/tenant isolation,
and HTTP routes.
"""

import csv
import io
from datetime import date
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.accounting.access import AccessControl
from app.accounting.database import Database
from app.accounting.directory import DirectoryService
from app.accounting.domain import AccountingError, Actor
from app.accounting.models import BookMemberGrant, FirmCreate, FirmMemberGrant, CompanyCreate
from app.accounting.service import AccountingService
from app.business.storage import AttachmentStore
from app.documents.service import DocumentService
from app.main import create_app
from app.tplus_opening.models import (
    BatchCreate,
    BuildRequest,
    FreezeRequest,
    TEMPLATES,
)
from app.tplus_opening.service import TplusOpeningService

from test_p1_02_document_vouchers import docs  # noqa: F401


ACCOUNTS_HEADERS = TEMPLATES["accounts"]["headers"]
BALANCES_HEADERS = TEMPLATES["balances"]["headers"]
OPEN_ITEMS_HEADERS = TEMPLATES["open_items"]["headers"]
ASSETS_HEADERS = TEMPLATES["assets"]["headers"]
CONTRACTS_HEADERS = TEMPLATES["contracts_leases"]["headers"]


def _csv(headers, rows):
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(headers)
    for row in rows:
        writer.writerow(row)
    return buffer.getvalue().encode("utf-8-sig")


def _account_rows():
    return [
        ["1002", "银行存款", "资产", "借", "", "是", ""],
        ["1122", "应收账款", "资产", "借", "", "是", ""],
        ["6001", "主营业务收入", "损益", "贷", "", "是", ""],
        ["2221", "应交税费", "负债", "贷", "", "是", ""],
    ]


def _balance_rows(period="2026-10"):
    return [
        ["1002", period, "借", "520.00", "", "", "", "BAL-1002"],
        ["1122", period, "借", "160.00", "", "", "", "BAL-1122"],
        ["6001", period, "贷", "580.00", "", "", "", "BAL-6001"],
        ["2221", period, "贷", "100.00", "", "", "", "BAL-2221"],
    ]


def _open_item_rows(period="2026-10"):
    return [
        ["应收", "合成客户", "1122", period, "借", "160.00", "2026-12-31", "AR-001", "AR-001"],
    ]


def _asset_rows():
    return [
        [
            "FA-001",
            "合成设备",
            "运输设备",
            "300.00",
            "100.00",
            "0.00",
            "200.00",
            "2026-10-01",
            "运营部",
            "平均年限法",
            "3",
            "0%",
            "FA-001",
        ]
    ]


def _contract_rows():
    return [
        [
            "LEASE-001",
            "租赁",
            "合成出租方",
            "2026-10-01",
            "2026-12-31",
            "300.00",
            "100.00",
            "3",
            "1",
            "200.00",
            "300.00",
            "LEASE-001",
        ]
    ]


@pytest.fixture
def opening(docs, tmp_path):  # noqa: F811
    storage = AttachmentStore(tmp_path / "tplus-originals")
    service = TplusOpeningService(docs.db, storage)
    return SimpleNamespace(service=service, storage=storage)


def _add_viewer(docs):
    """只读成员：viewer 事务所角色 + viewer 账套角色（可读不可编辑/复核）。"""

    directory = DirectoryService(docs.db)
    identity = SimpleNamespace(
        user_id="viewer", display_name="viewer", email="viewer@example.test"
    )
    directory.register_identity(identity)
    directory.grant_firm_member(
        docs.manager, FirmMemberGrant(email=identity.email, role="viewer")
    )
    directory.grant_book_member(
        docs.manager, docs.book["id"], identity.user_id, BookMemberGrant(role="viewer")
    )
    return Actor(identity.user_id, docs.manager.firm_id)


def _create_payload(book_id, **overrides):
    value = {
        "book_id": book_id,
        "cutover_period": "2026-10",
        "source_system_key": "tplus-synthetic",
        "external_book_id": "T+SYN-2026-10",
        "create_key": "create-key-0001",
        "reason": "合成 T+ 期初迁移批次",
    }
    value.update(overrides)
    return BatchCreate(**value)


def _upload(opening, actor, batch_id, version, category, data, key=None):
    key = key or f"upload-{category}-{version:04d}"
    filename = f"{category}.csv"
    return opening.service.upload(
        actor,
        batch_id,
        filename,
        data,
        category,
        version,
        key,
        "合成测试上传",
    )


def _build(opening, actor, batch, key="build-key-0001"):
    return opening.service.build(
        actor,
        batch["id"],
        BuildRequest(
            expected_version=batch["version"],
            reason="合成构建版本",
            build_key=key,
        ),
    )


def _freeze(opening, actor, batch, **overrides):
    value = {
        "expected_version": batch["version"],
        "reason": "独立复核核对无误",
        "note": "合成冻结回执",
        "confirmed": True,
    }
    value.update(overrides)
    return opening.service.freeze(actor, batch["id"], FreezeRequest(**value))


def test_templates_batch_create_idempotency_and_permissions(docs, opening):  # noqa: F811
    templates = opening.service.templates(docs.manager, docs.book["id"])
    assert templates["template_version"] == "tplus-opening-v1"
    categories = [item["category"] for item in templates["categories"]]
    assert categories == ["accounts", "balances", "open_items", "assets", "contracts_leases"]
    accounts_template = templates["categories"][0]
    assert accounts_template["required"] is True
    assert "科目编码" in accounts_template["headers"]
    assert "科目编码" in accounts_template["required_headers"]

    # 截止期间必须与账套当前期间一致
    with pytest.raises(AccountingError) as mismatch:
        opening.service.create_batch(
            docs.manager,
            _create_payload(docs.book["id"], cutover_period="2026-11"),
        )
    assert mismatch.value.status == 409

    # 只读成员不能创建迁移批次（需要 edit）
    viewer = _add_viewer(docs)
    with pytest.raises(AccountingError) as denied:
        opening.service.create_batch(viewer, _create_payload(docs.book["id"]))
    assert denied.value.status in (403, 404)

    created = opening.service.create_batch(docs.manager, _create_payload(docs.book["id"]))
    batch = created["batch"]
    assert created["idempotent_replay"] is False
    assert batch["status"] == "collecting"
    assert batch["status_label"] == "资料收集中"
    assert batch["latest_version"] == 0
    assert batch["version"] == 1
    assert batch["cutover_period"] == "2026-10"

    replay = opening.service.create_batch(docs.manager, _create_payload(docs.book["id"]))
    assert replay["idempotent_replay"] is True
    assert replay["batch"]["id"] == batch["id"]
    with pytest.raises(AccountingError) as conflict:
        opening.service.create_batch(
            docs.manager,
            _create_payload(docs.book["id"], external_book_id="T+SYN-OTHER"),
        )
    assert conflict.value.status == 409

    listed = opening.service.list_batches(docs.manager, docs.book["id"])
    assert [item["id"] for item in listed["batches"]] == [batch["id"]]
    detail = opening.service.get_batch(docs.manager, batch["id"])
    assert detail["permissions"]["edit"] is True
    assert detail["permissions"]["review"] is True
    assert detail["permissions"]["can_freeze"] is False
    categories_state = {item["category"]: item for item in detail["categories"]}
    assert categories_state["accounts"]["provided"] is False
    assert categories_state["balances"]["required"] is True

    with opening.service.db.transaction(actor=docs.manager) as conn:
        events = conn.execute(
            "SELECT action FROM tplus_opening_events WHERE batch_id=? ORDER BY created_at",
            (batch["id"],),
        ).fetchall()
        assert [row["action"] for row in events] == ["batch_created"]
        audits = conn.execute(
            "SELECT action FROM audit_events WHERE book_id=? AND action=?",
            (docs.book["id"], "tplus_opening.create"),
        ).fetchall()
        assert len(audits) == 1


def test_upload_build_freeze_and_immutability(docs, opening):  # noqa: F811
    created = opening.service.create_batch(docs.manager, _create_payload(docs.book["id"]))
    batch = created["batch"]
    batch_id = batch["id"]

    # 缺必填列直接拒绝
    bad = _csv(["科目编码", "科目名称"], [["1002", "银行存款"]])
    with pytest.raises(AccountingError) as invalid:
        _upload(opening, docs.manager, batch_id, batch["version"], "accounts", bad)
    assert invalid.value.status == 422

    # 上传科目表（idempotent replay 不重复落库、不递增版本）
    accounts_data = _csv(ACCOUNTS_HEADERS, _account_rows())
    first = _upload(
        opening, docs.manager, batch_id, batch["version"], "accounts", accounts_data, "upload-accounts-0001"
    )
    assert first["idempotent_replay"] is False
    assert first["batch"]["version"] == 2
    upload_id = first["upload"]["id"]
    replay = _upload(
        opening, docs.manager, batch_id, batch["version"], "accounts", accounts_data, "upload-accounts-0001"
    )
    assert replay["idempotent_replay"] is True
    assert replay["upload"]["id"] == upload_id
    assert replay["batch"]["version"] == 2
    assert len(replay["uploads"]) == 1

    # 同上传编号用于不同数据 → 409
    with pytest.raises(AccountingError) as conflict:
        _upload(
            opening,
            docs.manager,
            batch_id,
            replay["batch"]["version"],
            "accounts",
            _csv(ACCOUNTS_HEADERS, _account_rows()[:2]),
            "upload-accounts-0001",
        )
    assert conflict.value.status == 409

    # 旧版本号上传 → 409
    with pytest.raises(AccountingError) as stale:
        _upload(
            opening,
            docs.manager,
            batch_id,
            1,
            "balances",
            _csv(BALANCES_HEADERS, _balance_rows()),
            "upload-balances-stale",
        )
    assert stale.value.status == 409

    version = replay["batch"]["version"]
    for category, headers, rows, key in [
        ("balances", BALANCES_HEADERS, _balance_rows(), "upload-balances-0001"),
        ("open_items", OPEN_ITEMS_HEADERS, _open_item_rows(), "upload-open-0001"),
        ("assets", ASSETS_HEADERS, _asset_rows(), "upload-assets-0001"),
        ("contracts_leases", CONTRACTS_HEADERS, _contract_rows(), "upload-contracts-0001"),
    ]:
        result = _upload(opening, docs.manager, batch_id, version, category, _csv(headers, rows), key)
        version = result["batch"]["version"]

    # 构建 v1（幂等重放）
    built = _build(opening, docs.manager, {"id": batch_id, "version": version})
    assert built["idempotent_replay"] is False
    latest = built["version"]
    assert latest["version"] == 1
    assert latest["result"] == "ready"
    assert latest["blocking_count"] == 0
    assert latest["warning_count"] == 0
    assert latest["record_count"] == 4 + 4 + 1 + 1 + 1
    assert len(latest["snapshot_sha256"]) == 64
    assert latest["report"]["categories"]["accounts"]["record_count"] == 4
    assert latest["report"]["totals"]["balances"]["debit_opening_cents"] == 68000
    assert latest["report"]["totals"]["balances"]["credit_opening_cents"] == 68000
    assert latest["report"]["totals"]["open_items"]["receivable_cents"] == 16000

    replay_build = _build(opening, docs.manager, {"id": batch_id, "version": version})
    assert replay_build["idempotent_replay"] is True
    assert replay_build["version"]["snapshot_sha256"] == latest["snapshot_sha256"]
    assert len(replay_build["versions"]) == 1
    # 构建后批次版本已递增，用旧版本号构建应 409
    with pytest.raises(AccountingError) as stale_build:
        _build(opening, docs.manager, {"id": batch_id, "version": version}, key="build-key-0002")
    assert stale_build.value.status == 409

    records = opening.service.get_records(docs.manager, batch_id, category="balances")
    assert records["version"] == 1
    assert records["total"] == 4
    balance_keys = {item["external_key"] for item in records["records"]}
    assert balance_keys == {"BAL-1002", "BAL-1122", "BAL-6001", "BAL-2221"}

    current = built["batch"]
    assert current["status"] == "ready"
    assert current["status_label"] == "最新版本核验通过"
    assert current["latest_version"] == 1
    # 复核人可见 can_freeze，创建人（manager）虽具 review 权限但非独立
    reviewer_detail = opening.service.get_batch(docs.reviewer, batch_id)
    assert reviewer_detail["permissions"]["can_freeze"] is True
    manager_detail = opening.service.get_batch(docs.manager, batch_id)
    assert manager_detail["permissions"]["can_freeze"] is False

    with pytest.raises(AccountingError) as no_confirm:
        _freeze(opening, docs.reviewer, current, confirmed=False)
    assert no_confirm.value.status == 422

    # 编辑岗位（无 review 权限）不能冻结
    with pytest.raises(AccountingError) as editor_denied:
        _freeze(opening, docs.editor, current)
    assert editor_denied.value.status in (403, 404)

    # 创建批次/版本的 manager 不能自行冻结
    with pytest.raises(AccountingError) as not_independent:
        _freeze(opening, docs.manager, current)
    assert not_independent.value.status in (403, 409)

    # 独立复核人冻结并出具回执
    frozen = _freeze(opening, docs.reviewer, current)
    receipt = frozen["receipt"]
    assert frozen["batch"]["status"] == "frozen"
    assert frozen["batch"]["frozen_version"] == 1
    assert frozen["batch"]["frozen_fingerprint"] == latest["snapshot_sha256"]
    assert receipt["version"] == 1
    assert receipt["snapshot_sha256"] == latest["snapshot_sha256"]
    assert len(receipt["receipt_sha256"]) == 64
    assert receipt["frozen_by"] == docs.reviewer.user_id
    assert frozen["permissions"]["edit"] is False
    assert frozen["permissions"]["review"] is False
    assert frozen["permissions"]["can_freeze"] is False
    assert opening.service.get_receipt(docs.reviewer, batch_id)["receipt"]["id"] == receipt["id"]

    # 冻结后不可继续上传/构建/重复冻结：需新建批次
    with pytest.raises(AccountingError) as frozen_upload:
        _upload(
            opening,
            docs.manager,
            batch_id,
            frozen["batch"]["version"],
            "accounts",
            accounts_data,
            "upload-after-freeze",
        )
    assert frozen_upload.value.status == 409
    with pytest.raises(AccountingError) as frozen_build:
        _build(opening, docs.manager, frozen["batch"], key="build-after-freeze")
    assert frozen_build.value.status == 409
    with pytest.raises(AccountingError) as frozen_again:
        _freeze(opening, docs.reviewer, frozen["batch"])
    assert frozen_again.value.status == 409

    with opening.service.db.transaction(actor=docs.manager) as conn:
        actions = [
            row["action"]
            for row in conn.execute(
                "SELECT action FROM tplus_opening_events WHERE batch_id=? ORDER BY created_at, id",
                (batch_id,),
            ).fetchall()
        ]
        assert actions[0] == "batch_created"
        assert "version_built" in actions
        assert actions[-1] == "batch_frozen"
        freeze_audit = conn.execute(
            "SELECT details FROM audit_events WHERE book_id=? AND action=? ORDER BY created_at DESC LIMIT 1",
            (docs.book["id"], "tplus_opening.freeze"),
        ).fetchone()
        assert freeze_audit is not None
        assert receipt["receipt_sha256"] in freeze_audit["details"]


def test_blocking_differences_rebuild_then_freeze(docs, opening):  # noqa: F811
    created = opening.service.create_batch(docs.manager, _create_payload(docs.book["id"]))
    batch_id = created["batch"]["id"]
    version = created["batch"]["version"]

    up = _upload(
        opening,
        docs.manager,
        batch_id,
        version,
        "accounts",
        _csv(ACCOUNTS_HEADERS, _account_rows()),
        "blocked-accounts-0001",
    )
    version = up["batch"]["version"]
    # 只有科目表，缺少必填的期初余额 → blocking
    built = _build(opening, docs.manager, {"id": batch_id, "version": version}, key="build-blocked-0001")
    assert built["version"]["result"] == "blocked"
    assert built["version"]["blocking_count"] >= 1
    codes = {item["check_code"] for item in built["version"]["differences"]}
    assert "CATEGORY_MISSING" in codes
    assert built["batch"]["status"] == "blocked"
    with pytest.raises(AccountingError) as cannot_freeze:
        _freeze(opening, docs.reviewer, built["batch"])
    assert cannot_freeze.value.status == 409

    differences = opening.service.get_differences(docs.manager, batch_id)
    assert differences["result"] == "blocked"
    assert differences["blocking_count"] == built["version"]["blocking_count"]
    download = opening.service.differences_csv(docs.manager, batch_id)
    assert "校验代码" in download["content"].decode("utf-8-sig")

    # 补齐期初余额但借贷不平 → 仍阻断
    version = built["batch"]["version"]
    unbalanced = [
        ["1002", "2026-10", "借", "520.00", "", "", "", "BAL-1002"],
        ["6001", "2026-10", "贷", "100.00", "", "", "", "BAL-6001"],
    ]
    up = _upload(
        opening,
        docs.manager,
        batch_id,
        version,
        "balances",
        _csv(BALANCES_HEADERS, unbalanced),
        "blocked-balances-0001",
    )
    version = up["batch"]["version"]
    built2 = _build(opening, docs.manager, {"id": batch_id, "version": version}, key="build-blocked-0002")
    codes2 = {item["check_code"] for item in built2["version"]["differences"]}
    assert "OPENING_NOT_BALANCED" in codes2
    assert built2["version"]["result"] == "blocked"
    assert built2["version"]["version"] == 2
    # 旧版本保留
    old = opening.service.get_version(docs.manager, batch_id, 1)
    assert old["version"]["snapshot_sha256"] == built["version"]["snapshot_sha256"]
    assert len(built2["versions"]) == 2

    # 更正期初余额（新上传替换当前文件并产生 v3）
    version = built2["batch"]["version"]
    up = _upload(
        opening,
        docs.manager,
        batch_id,
        version,
        "balances",
        _csv(BALANCES_HEADERS, _balance_rows()),
        "fixed-balances-0001",
    )
    version = up["batch"]["version"]
    built3 = _build(opening, docs.manager, {"id": batch_id, "version": version}, key="build-fixed-0003")
    # 未提供可选分类只产生 warning（非阻断）
    assert built3["version"]["result"] == "ready"
    assert built3["version"]["blocking_count"] == 0
    assert built3["version"]["warning_count"] == 3
    assert built3["version"]["snapshot_sha256"] != built["version"]["snapshot_sha256"]
    assert built3["batch"]["status"] == "ready"

    frozen = _freeze(opening, docs.reviewer, built3["batch"])
    assert frozen["batch"]["status"] == "frozen"
    assert frozen["receipt"]["version"] == 3
    assert frozen["receipt"]["snapshot_sha256"] == built3["version"]["snapshot_sha256"]


def test_cross_firm_isolation_and_read_permissions(docs, opening):  # noqa: F811
    created = opening.service.create_batch(docs.manager, _create_payload(docs.book["id"]))
    batch_id = created["batch"]["id"]

    directory = DirectoryService(docs.db)
    outsider_identity = SimpleNamespace(
        user_id="outsider", display_name="outsider", email="outsider@example.test"
    )
    directory.register_identity(outsider_identity)
    other_firm = directory.create_firm("outsider", FirmCreate(name="另一合成事务所"))
    outsider = Actor("outsider", other_firm["id"])

    with pytest.raises(AccountingError) as denied:
        opening.service.get_batch(outsider, batch_id)
    assert denied.value.status in (403, 404)
    with pytest.raises(AccountingError) as denied_list:
        opening.service.list_batches(outsider, docs.book["id"])
    assert denied_list.value.status in (403, 404)
    with pytest.raises(AccountingError) as denied_templates:
        opening.service.templates(outsider, docs.book["id"])
    assert denied_templates.value.status in (403, 404)

    # 复核岗位可读可编辑（历史口径），只读成员可读但不可上传/冻结
    detail = opening.service.get_batch(docs.reviewer, batch_id)
    assert detail["permissions"]["review"] is True
    viewer = _add_viewer(docs)
    viewer_detail = opening.service.get_batch(viewer, batch_id)
    assert viewer_detail["permissions"]["edit"] is False
    assert viewer_detail["permissions"]["review"] is False
    with pytest.raises(AccountingError) as viewer_upload:
        _upload(
            opening,
            viewer,
            batch_id,
            detail["batch"]["version"],
            "accounts",
            _csv(ACCOUNTS_HEADERS, _account_rows()),
            "reviewer-upload-0001",
        )
    assert viewer_upload.value.status in (403, 404)
    with pytest.raises(AccountingError) as viewer_freeze:
        _freeze(opening, viewer, detail["batch"])
    assert viewer_freeze.value.status in (403, 404)

    # 库内批次 firm_id 固定为当前事务所，且无法跨事务所读取
    with opening.service.db.transaction(actor=docs.manager) as conn:
        row = conn.execute(
            "SELECT firm_id, company_id FROM tplus_opening_batches WHERE id=?", (batch_id,)
        ).fetchone()
        assert row["firm_id"] == docs.manager.firm_id
        access = AccessControl()
        assert access.book(conn, docs.manager, docs.book["id"])["id"] == docs.book["id"]


def test_http_tplus_opening_routes(tmp_path):
    app = create_app(
        tmp_path / "tplus-opening-http.db",
        seed=True,
        attachment_root=tmp_path / "originals",
    )
    client = TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 5678))
    with client:
        def auth(persona):
            response = client.get("/api/session", params={"persona": persona})
            assert response.status_code == 200, response.text
            return {"Authorization": "Bearer " + response.json()["token"]}

        accountant = auth("accountant")
        reviewer = auth("reviewer")
        employee = auth("employee")

        books = client.get("/api/workbench", headers=accountant).json()["books"]
        book_id = books[0]["id"]
        templates = client.get(
            "/api/tplus-opening/templates", params={"book_id": book_id}, headers=accountant
        )
        assert templates.status_code == 200, templates.text
        payload = templates.json()
        assert payload["template_version"] == "tplus-opening-v1"
        period = payload["period"]
        assert len(payload["categories"]) == 5

        created = client.post(
            "/api/tplus-opening/batches",
            headers=accountant,
            json={
                "book_id": book_id,
                "cutover_period": period,
                "source_system_key": "tplus-http-synthetic",
                "external_book_id": "T+HTTP-001",
                "create_key": "http-create-key-0001",
                "reason": "HTTP 合成期初迁移",
            },
        )
        assert created.status_code == 201, created.text
        batch = created.json()["batch"]
        batch_id = batch["id"]
        version = batch["version"]

        listed = client.get(
            "/api/tplus-opening/batches", params={"book_id": book_id}, headers=accountant
        )
        assert listed.status_code == 200, listed.text
        assert any(item["id"] == batch_id for item in listed.json()["batches"])

        # 跨角色访问拒绝
        denied = client.get(
            "/api/tplus-opening/batches", params={"book_id": book_id}, headers=employee
        )
        assert denied.status_code in (403, 404), denied.text

        def upload(category, data, key):
            nonlocal version
            response = client.post(
                f"/api/tplus-opening/batches/{batch_id}/uploads",
                headers=accountant,
                data={
                    "category": category,
                    "expected_version": str(version),
                    "upload_key": key,
                    "reason": "HTTP 合成上传",
                },
                files={"file": (f"{category}.csv", data, "text/csv")},
            )
            assert response.status_code == 201, response.text
            version = response.json()["batch"]["version"]
            return response.json()

        upload("accounts", _csv(ACCOUNTS_HEADERS, _account_rows()), "http-upload-accounts-01")
        upload("balances", _csv(BALANCES_HEADERS, _balance_rows(period)), "http-upload-balances-01")

        bad_upload = client.post(
            f"/api/tplus-opening/batches/{batch_id}/uploads",
            headers=accountant,
            data={
                "category": "accounts",
                "expected_version": str(version),
                "upload_key": "http-upload-bad-0001",
                "reason": "错误列格式",
            },
            files={"file": ("accounts.csv", b"a,b\n1,2\n", "text/csv")},
        )
        assert bad_upload.status_code == 422, bad_upload.text

        built = client.post(
            f"/api/tplus-opening/batches/{batch_id}/builds",
            headers=accountant,
            json={
                "expected_version": version,
                "reason": "HTTP 合成构建",
                "build_key": "http-build-key-0001",
            },
        )
        assert built.status_code == 201, built.text
        detail = built.json()
        assert detail["version"]["result"] == "ready", detail
        # accountant 是批次/版本创建人，即使有复核权限也须由独立复核人冻结
        assert detail["permissions"]["can_freeze"] is False

        detail_resp = client.get(f"/api/tplus-opening/batches/{batch_id}", headers=reviewer)
        assert detail_resp.status_code == 200, detail_resp.text
        assert detail_resp.json()["batch"]["status"] == "ready"
        assert detail_resp.json()["permissions"]["can_freeze"] is True

        records = client.get(
            f"/api/tplus-opening/batches/{batch_id}/records",
            params={"category": "accounts"},
            headers=reviewer,
        )
        assert records.status_code == 200, records.text
        assert records.json()["total"] == 4

        diff = client.get(f"/api/tplus-opening/batches/{batch_id}/differences", headers=reviewer)
        assert diff.status_code == 200, diff.text
        assert diff.json()["blocking_count"] == 0

        # 创建人（accountant）不能自行冻结，独立复核人可以
        self_freeze = client.post(
            f"/api/tplus-opening/batches/{batch_id}/freeze",
            headers=accountant,
            json={
                "expected_version": detail["batch"]["version"],
                "reason": "自审尝试",
                "note": "",
                "confirmed": True,
            },
        )
        assert self_freeze.status_code in (403, 409), self_freeze.text
        frozen = client.post(
            f"/api/tplus-opening/batches/{batch_id}/freeze",
            headers=reviewer,
            json={
                "expected_version": detail["batch"]["version"],
                "reason": "独立复核确认期初余额与科目表一致",
                "note": "HTTP 合成回执",
                "confirmed": True,
            },
        )
        assert frozen.status_code == 201, frozen.text
        receipt = frozen.json()["receipt"]
        assert frozen.json()["batch"]["status"] == "frozen"
        assert len(receipt["receipt_sha256"]) == 64
        assert receipt["snapshot_sha256"] == detail["version"]["snapshot_sha256"]

        got_receipt = client.get(
            f"/api/tplus-opening/batches/{batch_id}/receipt", headers=reviewer
        )
        assert got_receipt.status_code == 200, got_receipt.text
        assert got_receipt.json()["receipt"]["id"] == receipt["id"]

        csv_resp = client.get(
            f"/api/tplus-opening/batches/{batch_id}/differences/download", headers=reviewer
        )
        assert csv_resp.status_code == 200, csv_resp.text
        assert "校验代码" in csv_resp.text
