"""V2-G0-2 写锁范围与并发边界复验（定向，本地 SQLite）。

对照 docs/FSC_SAAS_10_OPT_FIX_INTEGRATED_DEEPSEEK_20261217.md §1A G0：
- 集团合并、行业模板包与本地演示种子的写入为事务所全局写锁；
- T+ 期初迁移批次写入为账套所属企业写锁，预取企业范围后在写事务内重核主体、
  授权、来源版本与预取企业一致性；
- 全局写锁不放宽读取授权，也不作为读取授权修复。
"""

from __future__ import annotations

import ast
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.accounting.database import Database
from app.accounting.directory import DirectoryService
from app.accounting.domain import AccountingError, Actor
from app.accounting.formal_seed import (
    _books,
    _ensure_reviewer,
    _ledger_for_book,
)
from app.accounting.models import (
    CompanyCreate,
    FirmCreate,
    FirmMemberGrant,
)
from app.accounting.seed import bootstrap
from app.accounting.service import AccountingService
from app.business.storage import AttachmentStore
from app.group_consolidation.models import GroupCreate, ScopeCreate, ScopeEntityInput
from app.group_consolidation.service import GroupConsolidationService
from app.industry_templates.models import (
    TemplatePackCreate,
    TemplatePackReview,
    TemplatePackSubmit,
)
from app.tplus_opening.models import BuildRequest
from app.tplus_opening.service import TplusOpeningService

from test_d2_tplus_opening import (  # noqa: F401
    ACCOUNTS_HEADERS,
    ASSETS_HEADERS,
    BALANCES_HEADERS,
    CONTRACTS_HEADERS,
    OPEN_ITEMS_HEADERS,
    _account_rows,
    _asset_rows,
    _balance_rows,
    _build,
    _contract_rows,
    _create_payload,
    _csv,
    _freeze,
    _open_item_rows,
    _upload,
    docs,
    opening,
)
from test_g1_industry_templates import (
    TEMPLATE_FILES,
    _load,
    _publish_pack,
    _world as _template_world,
)

APP_DIR = Path(__file__).resolve().parents[1] / "app"
LOCK_MODULES = (
    "accounting/formal_seed.py",
    "group_consolidation/service.py",
    "industry_templates/service.py",
    "tplus_opening/service.py",
)


def tap(db):
    calls = []
    original = db.transaction

    def wrapper(*args, **kwargs):
        calls.append(dict(kwargs))
        return original(*args, **kwargs)

    db.transaction = wrapper
    return calls


def tap_before_first_write(db, hook):
    calls = []
    original = db.transaction
    state = {"fired": False}

    def wrapper(*args, **kwargs):
        call = dict(kwargs)
        calls.append(call)
        if call.get("write") and not state["fired"]:
            state["fired"] = True
            hook(call)
        return original(*args, **kwargs)

    db.transaction = wrapper
    return calls


def writes(calls):
    return [call for call in calls if call.get("write")]


def _register(directory, name):
    identity = SimpleNamespace(user_id=name, display_name=name, email=f"{name}@example.test")
    directory.register_identity(identity)
    return identity


def _upload_specs():
    return [
        ("accounts", ACCOUNTS_HEADERS, _account_rows(), "upload-accounts-0001"),
        ("balances", BALANCES_HEADERS, _balance_rows(), "upload-balances-0001"),
        ("open_items", OPEN_ITEMS_HEADERS, _open_item_rows(), "upload-open-0001"),
        ("assets", ASSETS_HEADERS, _asset_rows(), "upload-assets-0001"),
        ("contracts_leases", CONTRACTS_HEADERS, _contract_rows(), "upload-contracts-0001"),
    ]


def _prepare_batch(docs, opening, *, build=True, actor=None):
    """建立已上传全部必填资料（可选已构建）的 T+ 期初迁移批次。"""

    actor = actor or docs.manager
    created = opening.service.create_batch(docs.manager, _create_payload(docs.book["id"]))
    batch = created["batch"]
    version = batch["version"]
    for category, headers, rows, key in _upload_specs():
        result = _upload(opening, actor, batch["id"], version, category, _csv(headers, rows), key)
        version = result["batch"]["version"]
    current = {"id": batch["id"], "version": version}
    if build:
        built = _build(opening, actor, current)
        current = {"id": built["batch"]["id"], "version": built["batch"]["version"]}
    return current


def _storage_files(opening):
    root = Path(opening.storage.root)
    return [path for path in root.rglob("*") if path.is_file()] if root.exists() else []


def _group_world(tmp_path):
    db = Database(tmp_path / "v2-group-locks.db")
    directory = DirectoryService(db)
    owner_identity = _register(directory, "v2-owner")
    firm = directory.create_firm(owner_identity.user_id, FirmCreate(name="V2 写锁合成事务所"))
    owner = Actor(owner_identity.user_id, firm["id"])
    company_a = directory.create_company(owner, CompanyCreate(name="V2 写锁合成甲企业"))
    company_b = directory.create_company(owner, CompanyCreate(name="V2 写锁合成乙企业"))

    def member(name, firm_role):
        identity = _register(directory, name)
        directory.grant_firm_member(owner, FirmMemberGrant(email=identity.email, role=firm_role))
        return Actor(identity.user_id, firm["id"])

    operator = member("v2-operator", "operator")
    viewer = member("v2-viewer", "viewer")
    delegate_identity = _register(directory, "v2-delegate")
    directory.grant_firm_member(owner, FirmMemberGrant(email=delegate_identity.email, role="admin"))
    delegate = Actor(delegate_identity.user_id, firm["id"])
    outsider_identity = _register(directory, "v2-outsider")
    outsider_firm = directory.create_firm(
        outsider_identity.user_id, FirmCreate(name="V2 写锁合成外部事务所")
    )
    outsider = Actor(outsider_identity.user_id, outsider_firm["id"])
    return SimpleNamespace(
        db=db,
        directory=directory,
        service=GroupConsolidationService(db),
        owner=owner,
        operator=operator,
        viewer=viewer,
        delegate=delegate,
        outsider=outsider,
        company_a=company_a,
        company_b=company_b,
    )


def test_lock_modules_declare_write_scope_on_every_write_transaction():
    for relative in LOCK_MODULES:
        source = (APP_DIR / relative).read_text(encoding="utf-8")
        tree = ast.parse(source)
        found = 0
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                continue
            if node.func.attr != "transaction":
                continue
            kwargs = {item.arg: item.value for item in node.keywords if item.arg}
            write = kwargs.get("write")
            if not (isinstance(write, ast.Constant) and write.value is True):
                continue
            found += 1
            assert "write_scope" in kwargs, f"{relative}:{node.lineno} 写事务未声明 write_scope"
            scope = kwargs["write_scope"]
            assert isinstance(scope, ast.Constant) and scope.value in {"global", "company"}, (
                f"{relative}:{node.lineno} write_scope 必须为字面量 global 或 company"
            )
            if scope.value == "company":
                assert "company_id" in kwargs, f"{relative}:{node.lineno} 企业写事务缺少 company_id"
        assert found >= 1, relative


def test_tplus_opening_writes_are_company_scoped(docs, opening):  # noqa: F811
    calls = tap(docs.db)
    created = opening.service.create_batch(docs.manager, _create_payload(docs.book["id"]))
    batch = created["batch"]
    version = batch["version"]
    for category, headers, rows, key in _upload_specs():
        result = _upload(
            opening, docs.manager, batch["id"], version, category, _csv(headers, rows), key
        )
        version = result["batch"]["version"]
    built = _build(opening, docs.manager, {"id": batch["id"], "version": version})
    frozen = _freeze(opening, docs.reviewer, built["batch"])
    assert frozen["batch"]["status"] == "frozen"
    scoped = writes(calls)
    assert len(scoped) >= 8
    assert all(call.get("write_scope") == "company" for call in scoped), scoped
    assert all(call.get("company_id") == docs.book["company_id"] for call in scoped), scoped


def test_tplus_opening_revocation_between_prefetch_and_write_rolls_back(
    docs,
    opening,  # noqa: F811
):
    directory = DirectoryService(docs.db)

    # create_batch：预取读取通过后在写事务前被撤权 → 404，且无批次残留
    calls = tap_before_first_write(
        docs.db,
        lambda _call: directory.revoke_book_member(
            docs.manager, docs.book["id"], docs.editor.user_id
        ),
    )
    with pytest.raises(AccountingError) as revoked_create:
        opening.service.create_batch(docs.editor, _create_payload(docs.book["id"]))
    assert revoked_create.value.status == 404
    assert opening.service.list_batches(docs.manager, docs.book["id"])["batches"] == []
    del docs.db.transaction
    assert calls

    # 恢复授权后继续验证 upload / build / freeze 在写事务前被撤权均回滚
    directory.grant_book_member(
        docs.manager, docs.book["id"], docs.editor.user_id, _book_editor_grant()
    )
    directory.grant_book_member(
        docs.manager, docs.book["id"], docs.reviewer.user_id, _book_reviewer_grant()
    )
    created = opening.service.create_batch(docs.manager, _create_payload(docs.book["id"]))
    batch = created["batch"]

    def revoke_editor(_call):
        directory.revoke_book_member(docs.manager, docs.book["id"], docs.editor.user_id)

    before_files = len(_storage_files(opening))
    tap_before_first_write(docs.db, revoke_editor)
    with pytest.raises(AccountingError) as revoked_upload:
        _upload(
            opening,
            docs.editor,
            batch["id"],
            batch["version"],
            "accounts",
            _csv(ACCOUNTS_HEADERS, _account_rows()),
            "upload-accounts-revoked",
        )
    assert revoked_upload.value.status == 404
    assert len(_storage_files(opening)) == before_files
    detail = opening.service.get_batch(docs.manager, batch["id"])
    assert detail["batch"]["version"] == batch["version"]
    assert detail["uploads"] == []
    del docs.db.transaction

    # 重新授权编辑并在写事务前撤权：build 不产生版本
    directory.grant_book_member(
        docs.manager, docs.book["id"], docs.editor.user_id, _book_editor_grant()
    )
    for category, headers, rows, key in _upload_specs()[:1]:
        result = _upload(
            opening,
            docs.manager,
            batch["id"],
            batch["version"],
            category,
            _csv(headers, rows),
            key,
        )
    version = result["batch"]["version"]
    tap_before_first_write(docs.db, revoke_editor)
    with pytest.raises(AccountingError) as revoked_build:
        _build(opening, docs.editor, {"id": batch["id"], "version": version})
    assert revoked_build.value.status == 404
    detail = opening.service.get_batch(docs.manager, batch["id"])
    assert detail["versions"] == []
    del docs.db.transaction

    # 其余资料与构建补齐后，在 freeze 写事务前撤销复核人授权：不冻结、不出回执
    version = result["batch"]["version"]
    for category, headers, rows, key in _upload_specs()[1:]:
        uploaded = _upload(
            opening,
            docs.manager,
            batch["id"],
            version,
            category,
            _csv(headers, rows),
            key,
        )
        version = uploaded["batch"]["version"]
    built = _build(opening, docs.manager, {"id": batch["id"], "version": version})
    tap_before_first_write(
        docs.db,
        lambda _call: directory.revoke_book_member(
            docs.manager, docs.book["id"], docs.reviewer.user_id
        ),
    )
    with pytest.raises(AccountingError) as revoked_freeze:
        _freeze(opening, docs.reviewer, built["batch"])
    assert revoked_freeze.value.status == 404
    del docs.db.transaction
    after = opening.service.get_batch(docs.manager, batch["id"])
    assert after["batch"]["status"] == "ready"
    assert after["receipt"] is None
    assert after["batch"]["frozen_version"] is None


def _book_editor_grant():
    from app.accounting.models import BookMemberGrant

    return BookMemberGrant(role="editor")


def _book_reviewer_grant():
    from app.accounting.models import BookMemberGrant

    return BookMemberGrant(role="reviewer")


def test_tplus_opening_conflicting_source_version_rolls_back(docs, opening):  # noqa: F811
    # upload：预取 v1 后在写事务前出现竞争上传（批次 v2）→ 旧 v1 写入 409 且文件丢弃
    created = opening.service.create_batch(docs.manager, _create_payload(docs.book["id"]))
    batch = created["batch"]

    def competing_upload(_call):
        _upload(
            opening,
            docs.manager,
            batch["id"],
            batch["version"],
            "balances",
            _csv(BALANCES_HEADERS, _balance_rows()),
            "upload-balances-race",
        )

    tap_before_first_write(docs.db, competing_upload)
    with pytest.raises(AccountingError) as stale_upload:
        _upload(
            opening,
            docs.manager,
            batch["id"],
            batch["version"],
            "accounts",
            _csv(ACCOUNTS_HEADERS, _account_rows()),
            "upload-accounts-outer",
        )
    assert stale_upload.value.status == 409
    assert "已更新" in stale_upload.value.detail
    detail = opening.service.get_batch(docs.manager, batch["id"])
    assert detail["batch"]["version"] == batch["version"] + 1
    assert [item["category"] for item in detail["uploads"]] == ["balances"]
    assert len(_storage_files(opening)) == 1
    del docs.db.transaction

    # 补齐资料；build：写事务前竞争构建使批次版本前进 → 外层旧版本构建 409
    version = detail["batch"]["version"]
    for category, headers, rows, key in _upload_specs()[:1] + _upload_specs()[2:]:
        uploaded = _upload(
            opening,
            docs.manager,
            batch["id"],
            version,
            category,
            _csv(headers, rows),
            key,
        )
        version = uploaded["batch"]["version"]
    tap_before_first_write(
        docs.db,
        lambda _call: opening.service.build(
            docs.manager,
            batch["id"],
            BuildRequest(
                expected_version=version,
                reason="竞争构建版本",
                build_key="build-key-race",
            ),
        ),
    )
    with pytest.raises(AccountingError) as stale_build:
        _build(opening, docs.manager, {"id": batch["id"], "version": version})
    assert stale_build.value.status == 409
    del docs.db.transaction
    detail = opening.service.get_batch(docs.manager, batch["id"])
    assert len(detail["versions"]) == 1
    assert detail["batch"]["status"] == "ready"

    # freeze：写事务前竞争上传使批次版本前进 → 外层旧版本冻结 409，不产生回执
    ready = detail["batch"]
    tap_before_first_write(
        docs.db,
        lambda _call: _upload(
            opening,
            docs.manager,
            batch["id"],
            ready["version"],
            "accounts",
            _csv(ACCOUNTS_HEADERS, _account_rows()),
            "upload-accounts-race-freeze",
        ),
    )
    with pytest.raises(AccountingError) as stale_freeze:
        _freeze(opening, docs.reviewer, {"id": batch["id"], "version": ready["version"]})
    assert stale_freeze.value.status == 409
    assert "已更新" in stale_freeze.value.detail
    del docs.db.transaction
    after = opening.service.get_batch(docs.manager, batch["id"])
    assert after["batch"]["status"] == "collecting"
    assert after["batch"]["frozen_version"] is None
    assert after["receipt"] is None


def test_tplus_opening_write_rechecks_prefetched_company_scope(
    docs,
    opening,
    monkeypatch,  # noqa: F811
):
    # create_batch：写事务内重取主体企业与预取企业不一致 → 409，不落批次
    original_scope = opening.service._scope
    scope_calls = {"n": 0}

    def shifted_scope(conn, actor, book_id, capability="read"):
        target = original_scope(conn, actor, book_id, capability)
        scope_calls["n"] += 1
        if scope_calls["n"] == 2:
            return {**target, "company_id": "foreign-company"}
        return target

    with monkeypatch.context() as patch:
        patch.setattr(opening.service, "_scope", shifted_scope)
        with pytest.raises(AccountingError) as scope_mismatch:
            opening.service.create_batch(docs.manager, _create_payload(docs.book["id"]))
    assert scope_mismatch.value.status == 409
    assert "企业已变化" in scope_mismatch.value.detail
    assert opening.service.list_batches(docs.manager, docs.book["id"])["batches"] == []

    # upload / build / freeze：写事务内复取批次主体企业与预取企业不一致 → 409 且回滚
    created = opening.service.create_batch(docs.manager, _create_payload(docs.book["id"]))
    batch = created["batch"]
    original_batch_row = opening.service._batch_row

    def shifted_batch_row(conn, actor, batch_id, capability="read"):
        row, target = original_batch_row(conn, actor, batch_id, capability)
        calls["n"] += 1
        if calls["n"] == 2:
            return row, {**target, "company_id": "foreign-company"}
        return row, target

    calls = {"n": 0}
    with monkeypatch.context() as patch:
        patch.setattr(opening.service, "_batch_row", shifted_batch_row)
        with pytest.raises(AccountingError) as upload_mismatch:
            _upload(
                opening,
                docs.manager,
                batch["id"],
                batch["version"],
                "accounts",
                _csv(ACCOUNTS_HEADERS, _account_rows()),
                "upload-accounts-scope-mismatch",
            )
    assert upload_mismatch.value.status == 409
    assert _storage_files(opening) == []
    detail = opening.service.get_batch(docs.manager, batch["id"])
    assert detail["uploads"] == []
    assert detail["batch"]["version"] == batch["version"]

    for category, headers, rows, key in _upload_specs()[:1]:
        result = _upload(
            opening,
            docs.manager,
            batch["id"],
            batch["version"],
            category,
            _csv(headers, rows),
            key,
        )
    # build 写事务内第二次取批次时主体企业漂移
    calls["n"] = 0
    with monkeypatch.context() as patch:
        patch.setattr(opening.service, "_batch_row", shifted_batch_row)
        with pytest.raises(AccountingError) as build_mismatch:
            _build(
                opening,
                docs.manager,
                {"id": batch["id"], "version": result["batch"]["version"]},
            )
    assert build_mismatch.value.status == 409
    detail = opening.service.get_batch(docs.manager, batch["id"])
    assert detail["versions"] == []

    version = result["batch"]["version"]
    for category, headers, rows, key in _upload_specs()[1:]:
        uploaded = _upload(
            opening,
            docs.manager,
            batch["id"],
            version,
            category,
            _csv(headers, rows),
            key,
        )
        version = uploaded["batch"]["version"]
    built = _build(opening, docs.manager, {"id": batch["id"], "version": version})
    calls["n"] = 0
    with monkeypatch.context() as patch:
        patch.setattr(opening.service, "_batch_row", shifted_batch_row)
        with pytest.raises(AccountingError) as freeze_mismatch:
            _freeze(opening, docs.reviewer, built["batch"])
    assert freeze_mismatch.value.status == 409
    after = opening.service.get_batch(docs.manager, batch["id"])
    assert after["batch"]["status"] == "ready"
    assert after["batch"]["frozen_version"] is None
    assert after["receipt"] is None


def test_two_connections_same_batch_conflict_only_one_wins(docs, opening):  # noqa: F811
    created = opening.service.create_batch(docs.manager, _create_payload(docs.book["id"]))
    batch = created["batch"]
    version = batch["version"]
    second_db = Database(docs.db.path)
    second = TplusOpeningService(second_db, AttachmentStore(opening.storage.root))
    barrier = threading.Barrier(2, timeout=20)
    services = (opening.service, second)

    for service in services:
        original_validate = service._validate_upload_headers

        def synced(filename, data, category, _validate=original_validate):
            _validate(filename, data, category)
            barrier.wait()

        service._validate_upload_headers = synced

    def worker(index, category, headers, rows, key):
        service = services[index]
        try:
            result = service.upload(
                docs.manager,
                batch["id"],
                f"{category}.csv",
                _csv(headers, rows),
                category,
                version,
                key,
                "并发上传竞争同一批次版本",
            )
            return ("ok", result)
        except AccountingError as error:
            return ("err", error)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [
            pool.submit(
                worker,
                0,
                "accounts",
                ACCOUNTS_HEADERS,
                _account_rows(),
                "upload-accounts-concurrent",
            ),
            pool.submit(
                worker,
                1,
                "balances",
                BALANCES_HEADERS,
                _balance_rows(),
                "upload-balances-concurrent",
            ),
        ]
        outcomes = [future.result(timeout=60) for future in futures]
    successes = [value for kind, value in outcomes if kind == "ok"]
    failures = [value for kind, value in outcomes if kind == "err"]
    assert len(successes) == 1, outcomes
    assert len(failures) == 1, outcomes
    assert failures[0].status == 409
    assert "已更新" in failures[0].detail
    detail = opening.service.get_batch(docs.manager, batch["id"])
    assert detail["batch"]["version"] == version + 1
    assert len(detail["uploads"]) == 1
    assert len(_storage_files(opening)) == 1
    second_db.close()


def test_group_writes_are_firm_global_and_keep_read_authority(tmp_path):
    world = _group_world(tmp_path)
    calls = tap(world.db)
    group = world.service.create_group(
        world.owner,
        GroupCreate(name="V2 写锁合成合并主体", target_standard="small_enterprise"),
    )
    world.service.create_scope(
        world.owner,
        group["id"],
        ScopeCreate(
            entities=[ScopeEntityInput(company_id=world.company_a["id"], ownership_bp=10000)],
            note="V2 写锁合成范围",
        ),
    )
    scoped = writes(calls)
    assert len(scoped) >= 2
    assert all(call.get("write_scope") == "global" for call in scoped), scoped
    assert all(call.get("company_id") is None for call in scoped), scoped

    # 全局写锁不放宽授权：编辑与只读成员不能写集团合并
    with pytest.raises(AccountingError) as operator_denied:
        world.service.create_group(
            world.operator,
            GroupCreate(name="越权合并主体", target_standard="small_enterprise"),
        )
    assert operator_denied.value.status == 403
    with pytest.raises(AccountingError) as viewer_denied:
        world.service.create_scope(
            world.viewer,
            group["id"],
            ScopeCreate(
                entities=[ScopeEntityInput(company_id=world.company_a["id"], ownership_bp=10000)]
            ),
        )
    assert viewer_denied.value.status == 403
    readable = world.service.get_group(world.viewer, group["id"])
    assert readable["group"]["id"] == group["id"]
    with pytest.raises(AccountingError) as outsider_denied:
        world.service.get_group(world.outsider, group["id"])
    assert outsider_denied.value.status == 404

    # 管理员在写事务前被撤销事务所成员身份：创建范围 403 且不落新版本
    tap_before_first_write(
        world.db,
        lambda _call: world.directory.revoke_firm_member(world.owner, world.delegate.user_id),
    )
    with pytest.raises(AccountingError) as revoked_admin:
        world.service.create_scope(
            world.delegate,
            group["id"],
            ScopeCreate(
                entities=[ScopeEntityInput(company_id=world.company_b["id"], ownership_bp=6000)],
                note="撤销授权后不应落库",
            ),
        )
    assert revoked_admin.value.status == 403
    del world.db.transaction
    after = world.service.get_group(world.owner, group["id"])
    assert len(after["scope_versions"]) == 1


def test_industry_template_writes_are_firm_global_and_keep_read_authority(tmp_path):
    world = _template_world(tmp_path)
    calls = tap(world["db"])
    pack = _publish_pack(world, TEMPLATE_FILES[0].name)
    scoped = writes(calls)
    assert len(scoped) >= 3
    assert all(call.get("write_scope") == "global" for call in scoped), scoped
    assert all(call.get("company_id") is None for call in scoped), scoped

    service = world["service"]
    with pytest.raises(AccountingError) as maker_denied:
        service.create_pack(
            world["maker"],
            TemplatePackCreate(
                template_key="property_service",
                title="越权模板包",
                summary="非管理员创建模板包应被拒绝",
                config=_load(TEMPLATE_FILES[0].name),
                reason="V2 写锁授权测试",
            ),
        )
    assert maker_denied.value.status == 403
    readable = service.get_pack(world["viewer"], pack["id"])
    assert readable["id"] == pack["id"]
    with pytest.raises(AccountingError) as outsider_denied:
        service.get_pack(world["outsider"], pack["id"])
    assert outsider_denied.value.status in (403, 404)

    # 管理员在提交模板包写事务前被撤销成员身份：403 且状态保持 submitted
    config = _load(TEMPLATE_FILES[1].name)
    draft_pack = service.create_pack(
        world["owner"],
        TemplatePackCreate(
            template_key=config["industry_code"],
            title=f"{config['industry_name']}行业模板包",
            summary="V2 写锁撤权回滚验证用草稿模板包",
            config=config,
            reason="V2 写锁授权测试",
        ),
    )
    submitted = service.submit_pack(
        world["owner"],
        draft_pack["id"],
        TemplatePackSubmit(expected_version=draft_pack["version"], reason="准备提交评审"),
    )
    assert submitted["status"] == "submitted"
    tap_before_first_write(
        world["db"],
        lambda _call: DirectoryService(world["db"]).revoke_firm_member(
            world["owner"], world["second_manager"].user_id
        ),
    )
    with pytest.raises(AccountingError) as revoked_reviewer:
        service.review_pack(
            world["second_manager"],
            draft_pack["id"],
            TemplatePackReview(
                expected_version=submitted["version"],
                decision="publish",
                note="撤权后不应发布",
            ),
        )
    assert revoked_reviewer.value.status == 403
    del world["db"].transaction
    after = service.get_pack(world["owner"], draft_pack["id"])
    assert after["status"] == "submitted"


def test_formal_seed_reviewer_is_global_and_ledger_is_company_scoped(tmp_path):
    accounting = AccountingService(Database(tmp_path / "formal-seed-locks.db"))
    bootstrap(accounting, seed_examples=True)
    books = _books(accounting.db)
    assert books
    calls = tap(accounting.db)
    _ensure_reviewer(accounting.db)
    reviewer_writes = writes(calls)
    assert reviewer_writes
    assert all(call.get("write_scope") == "global" for call in reviewer_writes)
    assert all(call.get("company_id") is None for call in reviewer_writes)
    for book in books:
        calls.clear()
        # 去掉已预取的 ledger_id，验证账套未绑定长期账套时的企业写事务路径
        ledger_id = _ledger_for_book(
            accounting.db, {key: value for key, value in book.items() if key != "ledger_id"}
        )
        assert ledger_id
        scoped = writes(calls)
        assert scoped, f"账套 {book['id']} 应通过企业写事务建立长期账套"
        assert all(call.get("write_scope") == "company" for call in scoped), scoped
        assert all(call.get("company_id") == book["company_id"] for call in scoped), scoped
