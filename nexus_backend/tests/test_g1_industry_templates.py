"""G1 行业模板包（版本化配置与复制流程）金样测试。

同一套代码与同一份模板契约驱动多个业态：出租车客运、物业服务、广告服务、
医院集团。所有数据为合成虚构数据，只在临时 SQLite 上通过正式期初、岗位授权、
单据独立复核、凭证复核与账务权威切换流程运行。
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.accounting.database import Database
from app.accounting.directory import DirectoryService
from app.accounting.domain import AccountingError, Actor
from app.accounting.models import (
    BookCreate,
    BookMemberGrant,
    CompanyCreate,
    FirmCreate,
    FirmMemberGrant,
)
from app.accounting.service import AccountingService
from app.documents.models import (
    DocumentApprove,
    DocumentCreate,
    DocumentSubmit,
    DocumentVoucherRequest,
    DocumentVoucherReview,
)
from app.documents.service import DocumentService
from app.industry_templates.models import (
    ApplicationAuthoritySwitch,
    ApplicationConfirm,
    ApplicationCreate,
    ApplicationPilotCheck,
    ApplicationPrepare,
    TemplateConfig,
    TemplatePackCreate,
    TemplatePackReview,
    TemplatePackSubmit,
)
from app.industry_templates.service import IndustryTemplateService
from app.posting.service import PostingService
from app.tplus.models import AuthoritySwitchRequest
from app.tplus.service import TplusService

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE_DIR = ROOT / "deploy" / "industry-templates"
PERIOD = "2026-10"
TEMPLATE_FILES = sorted(TEMPLATE_DIR.glob("*.json"))


def _load(filename: str) -> dict:
    return json.loads((TEMPLATE_DIR / filename).read_text(encoding="utf-8"))


def _user(directory: DirectoryService, name: str) -> SimpleNamespace:
    identity = SimpleNamespace(
        user_id=name, display_name=name, email=f"{name}@example.test"
    )
    directory.register_identity(identity)
    return identity


def _status(action) -> int:
    try:
        action()
    except AccountingError as error:
        return int(error.status)
    raise AssertionError("期望被拒绝的操作竟然成功")


def _count(db: Database, table: str, where: str = "", params: tuple = ()) -> int:
    with db.transaction() as conn:
        return int(
            conn.execute(f"SELECT COUNT(*) FROM {table} {where}", params).fetchone()[0]
        )


def _world(tmp_path: Path) -> dict:
    db = Database(tmp_path / "g1-industry.db")
    directory = DirectoryService(db)
    accounting = AccountingService(db)
    service = IndustryTemplateService(db)

    owner_identity = _user(directory, "g1-owner")
    firm = directory.create_firm(owner_identity.user_id, FirmCreate(name="合成G1模板事务所"))
    owner = Actor(owner_identity.user_id, firm["id"])
    company = directory.create_company(owner, CompanyCreate(name="合成G1出租车公司"))
    book = accounting.create_book(
        owner,
        BookCreate(name="合成G1账套 2026-10", period=PERIOD, company_id=company["id"]),
    )

    def member(name: str, firm_role: str, book_role: str) -> Actor:
        identity = _user(directory, name)
        directory.grant_firm_member(
            owner, FirmMemberGrant(email=identity.email, role=firm_role)
        )
        directory.grant_book_member(
            owner, book["id"], identity.user_id, BookMemberGrant(role=book_role)
        )
        return Actor(identity.user_id, firm["id"])

    second_manager_identity = _user(directory, "g1-director")
    directory.grant_firm_member(
        owner,
        FirmMemberGrant(email=second_manager_identity.email, role="admin"),
    )
    second_manager = Actor(second_manager_identity.user_id, firm["id"])
    maker = member("g1-maker", "operator", "editor")
    reviewer = member("g1-reviewer", "reviewer", "reviewer")
    # 独立复核职责岗（duty independent_reviewer）要求账套基础角色为只读的
    # 事务所复核人员：先以只读身份进入账套，再由岗位授予复核能力。
    viewer = member("g1-duty-reviewer", "reviewer", "viewer")

    outsider_identity = _user(directory, "g1-outsider")
    outside_firm = directory.create_firm(
        outsider_identity.user_id, FirmCreate(name="合成G1外部事务所")
    )
    outsider = Actor(outsider_identity.user_id, outside_firm["id"])
    outsider_company = directory.create_company(
        outsider, CompanyCreate(name="合成G1外部企业")
    )
    accounting.create_book(
        outsider,
        BookCreate(
            name="外部合成G1账套",
            period=PERIOD,
            company_id=outsider_company["id"],
        ),
    )

    return {
        "db": db,
        "service": service,
        "owner": owner,
        "second_manager": second_manager,
        "maker": maker,
        "reviewer": reviewer,
        "viewer": viewer,
        "outsider": outsider,
        "company": company,
        "book": book,
    }


def _publish_pack(world: dict, filename: str, template_key: str | None = None) -> dict:
    """创建并发布一个模板包；创建人与评审人必须是两名不同的管理员。"""
    config = _load(filename)
    key = template_key or config["industry_code"]
    service = world["service"]
    pack = service.create_pack(
        world["owner"],
        TemplatePackCreate(
            template_key=key,
            title=f"{config['industry_name']}行业模板包",
            summary=f"{config['industry_name']}合成行业模板，覆盖科目、单据、计提、岗位与期初。",
            config=config,
            reason="G1 合成多业态模板发布",
        ),
    )
    submitted = service.submit_pack(
        world["owner"],
        pack["id"],
        TemplatePackSubmit(expected_version=pack["version"], reason="提交独立评审"),
    )
    assert submitted["status"] == "submitted"
    published = service.review_pack(
        world["second_manager"],
        pack["id"],
        TemplatePackReview(
            expected_version=pack["version"],
            decision="publish",
            note="G1 合成模板独立评审通过",
        ),
    )
    assert published["status"] == "published"
    return published


def _run_industry(tmp_path: Path, filename: str, target_authority: str) -> dict:
    world = _world(tmp_path)
    db = world["db"]
    service = world["service"]
    owner = world["owner"]
    book = world["book"]
    config = _load(filename)
    key = config["industry_code"]
    pack = _publish_pack(world, filename)

    application = service.create_application(
        owner,
        ApplicationCreate(
            template_key=key,
            book_id=book["id"],
            target_authority=target_authority,
            idempotency_key=f"g1-{key}-2026-10",
            reason="G1 合成脱敏验证",
        ),
    )
    assert application["status"] == "validated"
    assert application["validation"]["counts"]["accounts"] == len(config["accounts"])
    assert application["validation"]["checks"]["pack_published"] is True
    assert application["validation"]["checks"]["book_open"] is True

    # 脱敏验证阶段不得写入正式账套数据。
    assert _count(db, "accounting_policies") == 0
    assert _count(db, "ledger_accounts") == 0
    assert _count(db, "opening_bindings") == 0

    # 同一个账套只能应用一次模板；相同幂等键返回同一条记录。
    replay = service.create_application(
        owner,
        ApplicationCreate(
            template_key=key,
            book_id=book["id"],
            target_authority=target_authority,
            idempotency_key=f"g1-{key}-2026-10",
            reason="G1 合成脱敏验证重放",
        ),
    )
    assert replay["id"] == application["id"]
    assert replay["replayed"] is True
    assert (
        _status(
            lambda: service.create_application(
                owner,
                ApplicationCreate(
                    template_key=key,
                    book_id=book["id"],
                    target_authority=target_authority,
                    idempotency_key=f"g1-{key}-other-key",
                    reason="G1 重复应用应被拒绝",
                ),
            )
        )
        == 409
    )

    prepared = service.prepare_application(
        owner,
        application["id"],
        ApplicationPrepare(reason="G1 按已发布模板准备正式账套"),
    )
    assert prepared["status"] == "prepared"
    assert prepared["prepare"]["policy"]["id"]
    assert len(prepared["prepare"]["accounts"]) == len(config["accounts"])
    assert len(prepared["prepare"]["accrual_dictionaries"]) == len(
        config["accrual_dictionaries"]
    )
    # 岗位蓝图已通过真实岗位服务落地。
    granted = {(item["system"], item["base_role"], item["role"]) for item in config["role_grants"]}
    for grant in config["role_grants"]:
        assert any(
            row["role"] == grant["role"] for row in prepared["prepare"]["role_grants"]
        )
    assert granted == {
        ("document_voucher", "editor", "voucher_maker"),
        ("document_voucher", "reviewer", "voucher_reviewer"),
        ("payment", "editor", "cashier"),
        ("duty", "editor", "accounting_operator"),
        ("duty", "viewer", "independent_reviewer"),
    }

    # 创建人/准备人不能自己确认落地。
    assert (
        _status(
            lambda: service.confirm_application(
                owner,
                application["id"],
                ApplicationConfirm(reason="G1 自审应被拒绝"),
            )
        )
        == 409
    )

    confirmed = service.confirm_application(
        world["second_manager"],
        application["id"],
        ApplicationConfirm(reason="G1 第二管理员独立确认模板落地"),
    )
    assert confirmed["status"] == "confirmed"
    assert confirmed["confirmed_by"] == world["second_manager"].user_id
    assert confirmed["prepare"]["binding_id"]
    assert _count(db, "accounting_policies", "WHERE status='active'") == 1
    assert _count(db, "opening_bindings", "WHERE status='active'") == 1
    assert _count(db, "ledger_accounts") == len(config["accounts"])
    assert _count(db, "accrual_dictionaries", "WHERE status='active'") == len(
        config["accrual_dictionaries"]
    )

    plan = service.pilot_plan(owner, application["id"])
    assert plan["expected"]["document_count"] == len(config["document_templates"])
    documents = DocumentService(db)
    for entry in plan["documents"]:
        payload = DocumentCreate(**entry["document"])
        created = documents.create(world["maker"], book["id"], payload)
        submitted = documents.submit(
            world["maker"],
            book["id"],
            created["id"],
            DocumentSubmit(expected_version=created["version"]),
        )
        approved = documents.approve(
            world["reviewer"],
            book["id"],
            created["id"],
            DocumentApprove(
                expected_version=submitted["version"], note="G1 合成试点单据独立复核"
            ),
        )
        requested = documents.generate_voucher(
            world["maker"],
            book["id"],
            created["id"],
            DocumentVoucherRequest(expected_version=approved["version"]),
        )
        assert requested["vouchers"]["generation"]["status"] == "pending"
        posted = documents.review_voucher(
            world["reviewer"],
            book["id"],
            created["id"],
            DocumentVoucherReview(
                expected_version=requested["version"],
                reason="G1 合成试点凭证复核无误",
            ),
        )
        assert posted["vouchers"]["generation"]["status"] == "posted"
        assert posted["created_by"] != posted["reviewed_by"]

    # 合规模板试点核对：金额逐分、复核人分离、试算平衡。
    checked = service.verify_pilot(
        owner, application["id"], ApplicationPilotCheck(reason="G1 核对合成并跑结果")
    )
    assert checked["status"] == "pilot_passed"
    assert checked["pilot"]["document_count"] == len(config["document_templates"])
    total_cents = sum(
        int(round(float(item["sample_amount"]) * 100))
        for item in config["document_templates"]
    )
    assert checked["pilot"]["actual"]["debit_cents"] == total_cents
    assert checked["pilot"]["actual"]["credit_cents"] == total_cents
    assert checked["pilot"]["trial_balance"]["balanced"] is True
    assert all(checked["pilot"]["checks"].values())

    trial = PostingService(db).trial_balance(owner, book["id"])
    assert trial["totals"]["debit_cents"] == trial["totals"]["credit_cents"] == total_cents

    switched = service.switch_authority(
        owner,
        application["id"],
        ApplicationAuthoritySwitch(reason="G1 合成账务权威切换演练"),
    )
    assert switched["status"] == "completed"
    if target_authority == "external":
        assert switched["authority_switch"]["switched"] is True
        assert switched["authority_switch"]["to"] == "external"
        assert TplusService(db).get_authority(owner, world["company"]["id"])["authority"] == "external"
    else:
        assert switched["authority_switch"].get("already_current") is True

    # 跨事务所不可见。
    assert _status(lambda: service.get_pack(world["outsider"], pack["id"])) == 404
    assert _status(lambda: service.get_application(world["outsider"], application["id"])) == 404

    return {
        "world": world,
        "pack": pack,
        "application": application,
        "confirmed": confirmed,
        "checked": checked,
        "switched": switched,
        "total_cents": total_cents,
    }


def test_industry_template_directory_has_at_least_two_industries():
    keys = {path.stem for path in TEMPLATE_FILES}
    assert len(TEMPLATE_FILES) >= 2
    assert {"taxi_transport", "property_service"} <= keys
    assert len({_load(path.name)["industry_code"] for path in TEMPLATE_FILES}) == len(
        TEMPLATE_FILES
    )


@pytest.mark.parametrize("path", TEMPLATE_FILES, ids=lambda item: item.stem)
def test_every_industry_config_uses_the_same_template_contract(path):
    config = TemplateConfig.model_validate(_load(path.name))
    assert config.industry_code == path.stem
    assert len(config.accounts) >= 2
    assert len(config.document_templates) >= 1
    assert all("sql" not in key for key in config.model_dump())
    # 每个单据蓝图的借贷科目都在模板科目表中。
    known = {item.code for item in config.accounts}
    for blueprint in config.document_templates:
        assert {blueprint.debit_account_code, blueprint.credit_account_code} <= known


def test_template_config_rejects_unknown_reference_and_desensitized_without_authorization():
    config = _load("taxi_transport.json")
    broken = json.loads(json.dumps(config))
    broken["document_templates"][0]["debit_account_code"] = "9999"
    with pytest.raises(ValidationError):
        TemplateConfig.model_validate(broken)

    with pytest.raises(ValidationError):
        TemplatePackCreate(
            template_key="taxi_transport",
            title="脱敏模板",
            summary="缺少授权引用",
            data_classification="desensitized",
            authorization_ref="",
            config=config,
            reason="G1 校验",
        )


def test_pack_requires_independent_review_and_new_version_supersedes_old(tmp_path):
    world = _world(tmp_path)
    service = world["service"]
    config = _load("property_service.json")
    pack = service.create_pack(
        world["owner"],
        TemplatePackCreate(
            template_key="property_service",
            title="物业模板 v1",
            summary="G1 物业合成模板第一版",
            config=config,
            reason="G1 版本化测试",
        ),
    )
    assert pack["version"] == 1
    assert pack["status"] == "draft"
    assert pack["config_sha256"]
    # 非管理员不能创建模板包。
    assert (
        _status(
            lambda: service.create_pack(
                world["maker"],
                TemplatePackCreate(
                    template_key="property_service",
                    title="物业模板越权",
                    summary="G1 越权创建应被拒绝",
                    config=config,
                    reason="G1 权限测试",
                ),
            )
        )
        == 403
    )
    submitted = service.submit_pack(
        world["owner"],
        pack["id"],
        TemplatePackSubmit(expected_version=1, reason="提交评审"),
    )
    assert submitted["status"] == "submitted"
    # 创建人不能自己评审。
    assert (
        _status(
            lambda: service.review_pack(
                world["owner"],
                pack["id"],
                TemplatePackReview(
                    expected_version=1, decision="publish", note="自审应被拒绝"
                ),
            )
        )
        == 409
    )
    published = service.review_pack(
        world["second_manager"],
        pack["id"],
        TemplatePackReview(expected_version=1, decision="publish", note="独立评审通过"),
    )
    assert published["status"] == "published"

    # 已发布版本不可删除、不可改字段：直接改库会被触发器拒绝。
    with pytest.raises(Exception):
        with world["db"].transaction(write=True, actor=world["owner"]) as conn:
            conn.execute(
                "UPDATE industry_template_packs SET title='篡改' WHERE id=?", (pack["id"],)
            )
    with pytest.raises(Exception):
        with world["db"].transaction(write=True, actor=world["owner"]) as conn:
            conn.execute("DELETE FROM industry_template_packs WHERE id=?", (pack["id"],))

    # 新版本（同一模板编码）评审发布后，旧版本被标记 superseded。
    config2 = json.loads(json.dumps(config))
    config2["document_templates"][0]["sample_amount"] = "2600.00"
    v2 = service.create_pack(
        world["owner"],
        TemplatePackCreate(
            template_key="property_service",
            title="物业模板 v2",
            summary="G1 物业合成模板第二版",
            config=config2,
            reason="G1 版本升级",
        ),
    )
    assert v2["version"] == 2
    assert v2["supersedes_version"] == 1
    service.submit_pack(
        world["owner"],
        v2["id"],
        TemplatePackSubmit(expected_version=2, reason="提交第二版评审"),
    )
    v2_published = service.review_pack(
        world["second_manager"],
        v2["id"],
        TemplatePackReview(expected_version=2, decision="publish", note="第二版评审通过"),
    )
    assert v2_published["status"] == "published"
    old = service.get_pack(world["owner"], pack["id"])
    assert old["status"] == "superseded"
    listed = service.list_packs(world["owner"], template_key="property_service")
    assert {item["version"] for item in listed["items"]} == {1, 2}


def test_verified_application_and_roles_are_scoped(tmp_path):
    world = _world(tmp_path)
    service = world["service"]
    _publish_pack(world, "taxi_transport.json")

    # 非管理员不能创建或查看应用。
    assert (
        _status(
            lambda: service.create_application(
                world["maker"],
                ApplicationCreate(
                    template_key="taxi_transport",
                    book_id=world["book"]["id"],
                    idempotency_key="g1-maker-denied",
                    reason="G1 非管理员不能应用模板",
                ),
            )
        )
        == 403
    )
    # 外部事务所不能对别人的账套应用模板。
    assert (
        _status(
            lambda: service.create_application(
                world["outsider"],
                ApplicationCreate(
                    template_key="taxi_transport",
                    book_id=world["book"]["id"],
                    idempotency_key="g1-outsider-denied",
                    reason="G1 跨事务所不能应用模板",
                ),
            )
        )
        == 404
    )
    # 没有发布版本时应用模板被拒绝。
    assert (
        _status(
            lambda: service.create_application(
                world["owner"],
                ApplicationCreate(
                    template_key="hospital_group",
                    book_id=world["book"]["id"],
                    idempotency_key="g1-missing-pack",
                    reason="G1 未发布模板不能应用",
                ),
            )
        )
        == 409
    )


@pytest.mark.parametrize(
    ("filename", "target_authority"),
    [
        ("taxi_transport.json", "external"),
        ("property_service.json", "ours"),
        ("advertising_service.json", "external"),
        ("hospital_group.json", "ours"),
    ],
)
def test_industry_template_runs_same_code_path(tmp_path, filename, target_authority):
    result = _run_industry(tmp_path, filename, target_authority)
    assert result["checked"]["status"] == "pilot_passed"
    assert result["switched"]["status"] == "completed"


def test_switch_blocked_is_recorded_without_faking_success(tmp_path):
    """外部权威切回我们权威需要 D5 对账证据；未满足时必须 blocked，不能伪造切换成功。"""
    world = _world(tmp_path)
    service = world["service"]
    _publish_pack(world, "taxi_transport.json")
    application = service.create_application(
        world["owner"],
        ApplicationCreate(
            template_key="taxi_transport",
            book_id=world["book"]["id"],
            target_authority="ours",
            idempotency_key="g1-switch-blocked-2026-10",
            reason="G1 切换阻塞路径测试",
        ),
    )
    service.prepare_application(
        world["owner"], application["id"], ApplicationPrepare(reason="准备模板账套")
    )
    service.confirm_application(
        world["second_manager"],
        application["id"],
        ApplicationConfirm(reason="独立确认模板账套"),
    )
    plan = service.pilot_plan(world["owner"], application["id"])
    documents = DocumentService(world["db"])
    for entry in plan["documents"]:
        created = documents.create(
            world["maker"], world["book"]["id"], DocumentCreate(**entry["document"])
        )
        submitted = documents.submit(
            world["maker"],
            world["book"]["id"],
            created["id"],
            DocumentSubmit(expected_version=created["version"]),
        )
        approved = documents.approve(
            world["reviewer"],
            world["book"]["id"],
            created["id"],
            DocumentApprove(expected_version=submitted["version"], note="独立复核"),
        )
        requested = documents.generate_voucher(
            world["maker"],
            world["book"]["id"],
            created["id"],
            DocumentVoucherRequest(expected_version=approved["version"]),
        )
        documents.review_voucher(
            world["reviewer"],
            world["book"]["id"],
            created["id"],
            DocumentVoucherReview(expected_version=requested["version"], reason="凭证复核"),
        )
    passed = service.verify_pilot(
        world["owner"], application["id"], ApplicationPilotCheck(reason="核对试点")
    )
    assert passed["status"] == "pilot_passed"
    # 先把公司账务权威切到 external，再以 ours 为目标：缺 D5 月度对账签署时必须阻塞。
    TplusService(world["db"]).switch_authority(
        world["owner"],
        AuthoritySwitchRequest(
            company_id=world["company"]["id"],
            authority="external",
            expected_version=0,
            reason="先切到外部 T+",
            confirmed=True,
        ),
    )
    blocked_status = _status(
        lambda: service.switch_authority(
            world["owner"],
            application["id"],
            ApplicationAuthoritySwitch(reason="尝试切回我们权威"),
        )
    )
    assert blocked_status == 409
    current = service.get_application(world["owner"], application["id"])
    assert current["status"] == "blocked"
    assert current["blocked_reason"]
    assert current["authority_switch"]["switched"] is False
    assert TplusService(world["db"]).get_authority(
        world["owner"], world["company"]["id"]
    )["authority"] == "external"


def test_industry_template_http_routes_are_wired(tmp_path):
    """HTTP 层只做透传：模板包 JSON 契约、创建与查询在真实应用上可用。"""
    from app.main import create_app
    from test_business_api import local_client

    app = create_app(tmp_path / "g1-http.db", seed=True)
    with local_client(app, 45681) as client:
        token = client.get("/api/session").json()["token"]
        headers = {"Authorization": "Bearer " + token}
        listed = client.get("/api/industry-templates/packs", headers=headers)
        assert listed.status_code == 200
        assert listed.json()["items"] == []
        config = _load("taxi_transport.json")
        created = client.post(
            "/api/industry-templates/packs",
            headers=headers,
            json={
                "template_key": "taxi_transport",
                "title": "出租车客运行业模板包",
                "summary": "G1 HTTP 合成模板包",
                "config": config,
                "reason": "G1 HTTP 路由接线验证",
            },
        )
        assert created.status_code == 201, created.text
        pack = created.json()
        assert pack["status"] == "draft"
        assert pack["version"] == 1
        assert pack["config"]["industry_code"] == "taxi_transport"
        detail = client.get(
            f"/api/industry-templates/packs/{pack['id']}", headers=headers
        )
        assert detail.status_code == 200
        assert detail.json()["config_sha256"] == pack["config_sha256"]
        applications = client.get(
            "/api/industry-templates/applications", headers=headers
        )
        assert applications.status_code == 200
        assert applications.json()["items"] == []
