"""OPT16 五法人参数化复制、双期混合办理与集团合并真实性本地合成演练。

本测试只使用虚构法人、虚构人员与脱敏模板结构，不代表真实客户授权、真实原件、
真实签收或真实外部通道。所有标记为 synthetic 的样本仅用于验证产品复制与隔离规则。
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import time
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.accounting.catalog import CatalogService
from app.accounting.catalog_models import TemplateDefinition, TemplateLine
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
from app.accounting.admin_service import AdminService
from app.business.service import BusinessService
from app.reports.consolidation import ConsolidationService
from app.documents.models import (
    DocumentApprove,
    DocumentCreate,
    DocumentLineInput,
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
    TemplatePackCreate,
    TemplatePackReview,
    TemplatePackSubmit,
)
from app.industry_templates.service import IndustryTemplateService
from app.ledgers.models import EntityCreate
from app.ledgers.service import LedgersService
from app.main import create_app
from app.onboarding.models import CopyCatalogTemplates
from app.onboarding.service import OnboardingService
from app.posting.service import PostingService
from app.service_plans.service import ServicePlansService
from app.tplus.service import TplusService
from app.treasury.roles import PaymentRoleService

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE_DIR = ROOT / "deploy" / "industry-templates"
PERIODS = ("2026-12", "2027-01")
PLACEHOLDER_KEY = "opt16_unconfirmed_placeholder"
TEMPLATE_KEYS = (
    "advertising_service",
    "property_service",
    "hospital_group",
    "taxi_transport",
    PLACEHOLDER_KEY,
)
TARGET_AUTHORITIES = ("external", "external", "ours", "ours", "external")
COMPANY_NAMES = (
    "合成甲广告有限公司（OPT16 虚构）",
    "合成乙物业有限公司（OPT16 虚构）",
    "合成丙医院有限公司（OPT16 虚构）",
    "合成丁出租车有限公司（OPT16 虚构）",
    "合成戊未确认业态有限公司（OPT16 虚构）",
)


def _user(directory: DirectoryService, user_id: str, display_name: str) -> SimpleNamespace:
    identity = SimpleNamespace(
        user_id=user_id,
        display_name=display_name,
        email=f"{user_id}@example.test",
    )
    directory.register_identity(identity)
    return identity


def _status(action) -> int:
    try:
        action()
    except AccountingError as error:
        return int(error.status)
    raise AssertionError("预期抛出 AccountingError，但操作成功")


def _load_template(key: str) -> dict:
    if key == PLACEHOLDER_KEY:
        config = json.loads((TEMPLATE_DIR / "taxi_transport.json").read_text(encoding="utf-8"))
        config["industry_code"] = PLACEHOLDER_KEY
        config["industry_name"] = "未确认业态占位合成模板（OPT16 虚构）"
        return config
    return json.loads((TEMPLATE_DIR / f"{key}.json").read_text(encoding="utf-8"))


def _maybe_evidence(name: str, data: dict) -> None:
    directory = os.environ.get("OPT16_EVIDENCE_DIR")
    if not directory:
        return
    target = Path(directory)
    target.mkdir(parents=True, exist_ok=True)
    (target / name).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _timed(
    events: list[dict],
    actor_key: str,
    actors: dict,
    company_index: int,
    company: dict,
    period: str,
    book: dict,
    action: str,
    fn,
):
    started = time.perf_counter()
    result = fn()
    elapsed_ms = round((time.perf_counter() - started) * 1000, 3)
    actor = actors[actor_key]
    events.append(
        {
            "actor": actor_key,
            "user_id": actor.user_id,
            "role_bundle": {
                "A": "事务所复核人员+账套只读+独立复核职责岗",
                "B": "经办+账套编辑（单据/出纳/会计操作）",
                "C": "经办+账套编辑（单据/出纳/会计操作）",
                "D": "经办+账套编辑（单据/出纳/会计操作）",
                "E": "事务所所有者+账套复核（模板创建/准备/凭证复核/权威切换）",
                "F": "事务所第二管理员（模板评审/落地确认，无账套操作）",
            }[actor_key],
            "company_index": company_index,
            "company_id": company["id"],
            "company_name": company["name"],
            "period": period,
            "book_id": book["id"],
            "action": action,
            "elapsed_ms": elapsed_ms,
        }
    )
    return result


def _build_world(db, suffix: str) -> dict:
    directory = DirectoryService(db)
    accounting = AccountingService(db)
    service = IndustryTemplateService(db)

    a_identity = _user(directory, f"opt16-a-{suffix}", "合成甲员工A（管理/独立复核）")
    b_identity = _user(directory, f"opt16-b-{suffix}", "合成乙员工B（经办）")
    c_identity = _user(directory, f"opt16-c-{suffix}", "合成丙员工C（经办）")
    d_identity = _user(directory, f"opt16-d-{suffix}", "合成丁员工D（经办）")
    e_identity = _user(directory, f"opt16-e-{suffix}", "合成戊员工E（所有者/独立确认/凭证复核）")
    f_identity = _user(directory, f"opt16-f-{suffix}", "合成己管理员F（独立评审/落地确认）")

    firm = directory.create_firm(
        e_identity.user_id, FirmCreate(name=f"合成OPT16五法人试点事务所（{suffix}）")
    )
    actors = {
        "A": Actor(a_identity.user_id, firm["id"]),
        "B": Actor(b_identity.user_id, firm["id"]),
        "C": Actor(c_identity.user_id, firm["id"]),
        "D": Actor(d_identity.user_id, firm["id"]),
        "E": Actor(e_identity.user_id, firm["id"]),
        "F": Actor(f_identity.user_id, firm["id"]),
    }
    owner = actors["E"]
    # 五名岗位人员 A–E + 必需的独立第二管理员 F：
    # E 为事务所所有者但持账套复核角色，A 为只读复核人员（满足独立复核职责岗
    # 对基础编辑权限为零的要求），B/C/D 为经办。模板评审/落地确认必须由
    # 与创建者不同的管理员 F 完成（产品强制双人控制），五人无法覆盖该独立确认。
    directory.grant_firm_member(owner, FirmMemberGrant(email=a_identity.email, role="reviewer"))
    for key in ("B", "C", "D"):
        identity = {"B": b_identity, "C": c_identity, "D": d_identity}[key]
        directory.grant_firm_member(owner, FirmMemberGrant(email=identity.email, role="operator"))
    directory.grant_firm_member(owner, FirmMemberGrant(email=f_identity.email, role="admin"))

    companies, books = [], []
    for index, name in enumerate(COMPANY_NAMES):
        company = directory.create_company(
            owner, CompanyCreate(name=name, tax_id=f"SYN-OPT16-{suffix[:6]}-{index + 1}")
        )
        companies.append(company)
        row = {}
        for period in PERIODS:
            book = accounting.create_book(
                owner,
                BookCreate(
                    name=f"合成账套-法人{index + 1}-{period}-{suffix}",
                    period=period,
                    company_id=company["id"],
                ),
            )
            # A 作为创建人默认是账套复核角色；显式调整为只读，让模板按基础角色
            # 自动授予独立复核职责岗 independent_reviewer（仍具备复核能力）。
            directory.grant_book_member(
                owner, book["id"], actors["A"].user_id, BookMemberGrant(role="viewer")
            )
            for key in ("B", "C", "D"):
                directory.grant_book_member(
                    owner, book["id"], actors[key].user_id, BookMemberGrant(role="editor")
                )
            directory.grant_book_member(
                owner, book["id"], actors["E"].user_id, BookMemberGrant(role="reviewer")
            )
            row[period] = book
        books.append(row)

    outsider_identity = _user(directory, f"opt16-outsider-{suffix}", "合成外部人员（隔离对照）")
    outside_firm = directory.create_firm(
        outsider_identity.user_id, FirmCreate(name=f"合成OPT16外部事务所（{suffix}）")
    )
    outsider = Actor(outsider_identity.user_id, outside_firm["id"])
    outsider_company = directory.create_company(
        outsider, CompanyCreate(name="合成外部参照有限公司（OPT16 虚构）")
    )
    outsider_book = accounting.create_book(
        outsider,
        BookCreate(
            name=f"外部参照账套-2026-12-{suffix}",
            period="2026-12",
            company_id=outsider_company["id"],
        ),
    )
    return {
        "db": db,
        "directory": directory,
        "accounting": accounting,
        "service": service,
        "firm": firm,
        "actors": actors,
        "identities": {
            "A": a_identity,
            "B": b_identity,
            "C": c_identity,
            "D": d_identity,
            "E": e_identity,
            "F": f_identity,
        },
        "companies": companies,
        "books": books,
        "outsider": outsider,
        "outsider_company": outsider_company,
        "outsider_book": outsider_book,
    }


def _publish(
    service: IndustryTemplateService,
    actors: dict,
    key: str,
    config: dict,
    suffix: str,
    reason: str = "OPT16 本地合成五法人演练模板发布（虚构）",
    events: list[dict] | None = None,
) -> dict:
    owner, reviewer = actors["E"], actors["F"]
    create = lambda: service.create_pack(
        owner,
        TemplatePackCreate(
            template_key=key,
            title=f"{config['industry_name']}行业套版",
            summary="OPT16 虚构合成演练：仅复用模板结构、科目与岗位规则，不含真实客户资料。",
            data_classification="synthetic",
            note="合成测试模板，非真实授权样本",
            config=config,
            reason=reason,
        ),
    )
    if events is None:
        pack = create()
    else:
        pack = _timed(
            events,
            "E",
            actors,
            0,
            {"id": "template-pack", "name": "模板发布"},
            "模板发布",
            {"id": key},
            "template_pack.create",
            create,
        )
    assert pack["status"] == "draft" and pack["data_classification"] == "synthetic"
    submit = lambda: service.submit_pack(
        owner,
        pack["id"],
        TemplatePackSubmit(expected_version=pack["version"], reason="提交独立评审"),
    )
    if events is None:
        submitted = submit()
    else:
        submitted = _timed(
            events,
            "E",
            actors,
            0,
            {"id": "template-pack", "name": "模板发布"},
            "模板发布",
            {"id": key},
            "template_pack.submit",
            submit,
        )
    assert submitted["status"] == "submitted"
    review = lambda: service.review_pack(
        reviewer,
        pack["id"],
        TemplatePackReview(
            expected_version=pack["version"],
            decision="publish",
            note="OPT16 合成演练独立评审通过（虚构评审意见）",
        ),
    )
    if events is None:
        published = review()
    else:
        published = _timed(
            events,
            "F",
            actors,
            0,
            {"id": "template-pack", "name": "模板发布"},
            "模板发布",
            {"id": key},
            "template_pack.review",
            review,
        )
    assert published["status"] == "published"
    return published


def _run_replication(db, suffix: str) -> dict:
    world = _build_world(db, suffix)
    service = world["service"]
    actors = world["actors"]
    owner = actors["E"]
    second_manager = actors["F"]
    documents = DocumentService(db)
    payment_roles = PaymentRoleService(db)
    events: list[dict] = []
    configs = {key: _load_template(key) for key in TEMPLATE_KEYS}
    packs = {}
    for key, config in configs.items():
        packs[key] = _publish(service, actors, key, config, suffix, events=events)
    applications: dict[tuple[int, int], dict] = {}
    totals: dict[str, int] = {}
    original_property_pack = packs["property_service"]
    old_property_config = copy.deepcopy(configs["property_service"])
    v2_pack = None
    v2_config = copy.deepcopy(old_property_config)
    v2_config["document_templates"][0]["sample_amount"] = "2600.00"

    def apply_flow(company_index: int, period_index: int, config: dict) -> dict:
        nonlocal v2_pack
        company = world["companies"][company_index]
        period = PERIODS[period_index]
        book = world["books"][company_index][period]
        key = TEMPLATE_KEYS[company_index]
        target_authority = TARGET_AUTHORITIES[company_index]
        idem = f"opt16-{suffix}-{company_index}-{period_index}"
        app = _timed(
            events,
            "E",
            actors,
            company_index,
            company,
            period,
            book,
            "application.create",
            lambda: service.create_application(
                owner,
                ApplicationCreate(
                    template_key=key,
                    book_id=book["id"],
                    target_authority=target_authority,
                    idempotency_key=idem,
                    reason="OPT16 本地合成模板应用演练",
                ),
            ),
        )
        assert app["status"] == "validated"
        assert app["validation"]["checks"]["pack_published"] is True
        assert app["validation"]["checks"]["book_open"] is True
        assert app["validation"]["counts"]["accounts"] == len(config["accounts"])
        replay = service.create_application(
            owner,
            ApplicationCreate(
                template_key=key,
                book_id=book["id"],
                target_authority=target_authority,
                idempotency_key=idem,
                reason="OPT16 幂等重放演练",
            ),
        )
        assert replay["id"] == app["id"] and replay["replayed"] is True
        assert (
            _status(
                lambda: service.create_application(
                    owner,
                    ApplicationCreate(
                        template_key=key,
                        book_id=book["id"],
                        target_authority=target_authority,
                        idempotency_key=idem + "-other",
                        reason="OPT16 重复应用应被拒绝",
                    ),
                )
            )
            == 409
        )
        # 验证阶段不写入正式账套政策/科目/期初。
        with db.transaction(actor=owner) as conn:
            ledger_row = conn.execute(
                "SELECT ledger_id FROM ledger_periods WHERE book_id=?", (book["id"],)
            ).fetchone()
            assert ledger_row is not None
            ledger_id = ledger_row["ledger_id"]
            for table in ("accounting_policies", "ledger_accounts", "opening_bindings"):
                count = conn.execute(
                    f"SELECT COUNT(*) FROM {table} WHERE ledger_id=?", (ledger_id,)
                ).fetchone()[0]
                assert count == 0, (table, count)

        prepared = _timed(
            events,
            "E",
            actors,
            company_index,
            company,
            period,
            book,
            "application.prepare",
            lambda: service.prepare_application(
                owner, app["id"], ApplicationPrepare(reason="OPT16 本地合成模板准备")
            ),
        )
        assert prepared["status"] == "prepared"
        roles = payment_roles.list(owner, book["id"])["roles"]
        active_cashiers = {
            row["user_id"] for row in roles if row["role"] == "cashier" and row["state"] == "active"
        }
        assert active_cashiers == {actors["B"].user_id, actors["C"].user_id, actors["D"].user_id}
        assert active_cashiers.isdisjoint({actors["A"].user_id, actors["E"].user_id})
        if company_index == 0 and period_index == 0:
            # 显式尝试把出纳授予具备复核权限的 A/E，均应被 409 拒绝。
            for key_actor in ("A", "E"):
                error_status = _status(
                    lambda k=key_actor: payment_roles.grant(
                        owner,
                        book["id"],
                        actors[k].user_id,
                        role="cashier",
                        reason="OPT16 越权冲突验证",
                    )
                )
                assert error_status == 409, key_actor
        assert (
            _status(
                lambda: service.confirm_application(
                    owner, app["id"], ApplicationConfirm(reason="自确认应被拒绝")
                )
            )
            == 409
        )
        confirmed = _timed(
            events,
            "F",
            actors,
            company_index,
            company,
            period,
            book,
            "application.confirm",
            lambda: service.confirm_application(
                second_manager, app["id"], ApplicationConfirm(reason="OPT16 第二管理员独立确认")
            ),
        )
        assert confirmed["status"] == "confirmed"
        assert confirmed["confirmed_by"] == second_manager.user_id
        plan = _timed(
            events,
            "E",
            actors,
            company_index,
            company,
            period,
            book,
            "pilot_plan.read",
            lambda: service.pilot_plan(owner, app["id"]),
        )
        assert plan["expected"]["document_count"] == len(config["document_templates"])
        created_docs = []
        for doc_index, entry in enumerate(plan["documents"]):
            maker_key = ("B", "C", "D")[(company_index + period_index + doc_index) % 3]
            maker = actors[maker_key]
            payload = DocumentCreate(**entry["document"])
            created = _timed(
                events,
                maker_key,
                actors,
                company_index,
                company,
                period,
                book,
                "document.create",
                lambda p=payload, m=maker: documents.create(m, book["id"], p),
            )
            created_docs.append(created["id"])
            submitted = _timed(
                events,
                maker_key,
                actors,
                company_index,
                company,
                period,
                book,
                "document.submit",
                lambda d=created, m=maker: documents.submit(
                    m, book["id"], d["id"], DocumentSubmit(expected_version=d["version"])
                ),
            )
            if doc_index == 0:
                # 经办/出纳岗位无复核权限，不得审批单据。
                assert (
                    _status(
                        lambda m=maker, s=submitted: documents.approve(
                            m,
                            book["id"],
                            created_docs[-1],
                            DocumentApprove(expected_version=s["version"], note="越权审批应被拒绝"),
                        )
                    )
                    == 403
                )
            approved = _timed(
                events,
                "A",
                actors,
                company_index,
                company,
                period,
                book,
                "document.approve",
                lambda s=submitted: documents.approve(
                    actors["A"],
                    book["id"],
                    created_docs[-1],
                    DocumentApprove(expected_version=s["version"], note="OPT16 合成演练独立复核"),
                ),
            )
            requested = _timed(
                events,
                maker_key,
                actors,
                company_index,
                company,
                period,
                book,
                "voucher.generate",
                lambda a=approved, m=maker: documents.generate_voucher(
                    m,
                    book["id"],
                    created_docs[-1],
                    DocumentVoucherRequest(expected_version=a["version"]),
                ),
            )
            assert requested["vouchers"]["generation"]["status"] == "pending"
            posted = _timed(
                events,
                "E",
                actors,
                company_index,
                company,
                period,
                book,
                "voucher.review",
                lambda r=requested: documents.review_voucher(
                    owner,
                    book["id"],
                    created_docs[-1],
                    DocumentVoucherReview(
                        expected_version=r["version"],
                        reason="OPT16 合成演练凭证复核无误",
                    ),
                ),
            )
            assert posted["vouchers"]["generation"]["status"] == "posted"
            assert posted["created_by"] != posted["reviewed_by"]
        checked = _timed(
            events,
            "E",
            actors,
            company_index,
            company,
            period,
            book,
            "pilot.verify",
            lambda: service.verify_pilot(
                owner, app["id"], ApplicationPilotCheck(reason="OPT16 合成试点并跑核对")
            ),
        )
        assert checked["status"] == "pilot_passed"
        assert checked["pilot"]["document_count"] == len(config["document_templates"])
        expected_cents = sum(
            int(round(float(item["sample_amount"]) * 100)) for item in config["document_templates"]
        )
        assert checked["pilot"]["actual"]["debit_cents"] == expected_cents
        assert checked["pilot"]["actual"]["credit_cents"] == expected_cents
        assert checked["pilot"]["trial_balance"]["balanced"] is True
        assert all(checked["pilot"]["checks"].values())
        switched = _timed(
            events,
            "E",
            actors,
            company_index,
            company,
            period,
            book,
            "authority.switch",
            lambda: service.switch_authority(
                owner,
                app["id"],
                ApplicationAuthoritySwitch(reason="OPT16 合成账务权威切换演练"),
            ),
        )
        assert switched["status"] == "completed"
        switch_info = switched["authority_switch"]
        if target_authority == "external" and period_index == 0:
            assert switch_info["switched"] is True and switch_info["to"] == "external"
        else:
            assert switch_info.get("already_current") is True
        assert TplusService(db).get_authority(owner, company["id"])["authority"] == target_authority
        totals[book["id"]] = expected_cents
        return {
            "application": app,
            "switched": switched,
            "checked": checked,
            "expected_cents": expected_cents,
            "active_cashiers": sorted(active_cashiers),
        }

    # 第一期：五法人分别应用 v1 模板（property 先落历史 v1）。
    for company_index in range(5):
        config = configs[TEMPLATE_KEYS[company_index]]
        applications[(company_index, 0)] = apply_flow(company_index, 0, config)

    # 对物业模板发布 v2（只修改第一张单据样本金额），验证历史版本与差异预览。
    v2_pack = _publish(
        service,
        actors,
        "property_service",
        v2_config,
        suffix,
        reason="OPT16 合成物业模板 v2 差异版本发布",
        events=events,
    )
    assert v2_pack["version"] == 2 and v2_pack["supersedes_version"] == 1
    old_pack = service.get_pack(owner, original_property_pack["id"])
    assert old_pack["status"] == "superseded"
    assert old_pack["config"]["document_templates"][0]["sample_amount"] == "2400.00"
    assert v2_pack["config"]["document_templates"][0]["sample_amount"] == "2600.00"
    listed = service.list_packs(owner, template_key="property_service")["items"]
    assert [(item["version"], item["status"]) for item in listed] == [
        (2, "published"),
        (1, "superseded"),
    ]
    old_application = service.get_application(owner, applications[(1, 0)]["application"]["id"])
    assert old_application["pack_version"] == 1
    assert old_application["status"] == "completed"

    # 第二期：property 使用 v2，其余沿用各自 v1；五法人各两期均由同五名人员办理。
    for company_index in range(5):
        config = v2_config if company_index == 1 else configs[TEMPLATE_KEYS[company_index]]
        applications[(company_index, 1)] = apply_flow(company_index, 1, config)
        if company_index == 1:
            assert applications[(company_index, 1)]["application"]["pack_version"] == 2
        else:
            assert applications[(company_index, 1)]["application"]["pack_version"] == 1

    # 全部十套账试点并跑与长期科目总额一致；跨法人无权限人员不可读取申请/账套。
    posting = PostingService(db)
    for company_index, row in enumerate(world["books"]):
        for period_index, period in enumerate(PERIODS):
            book = row[period]
            with db.transaction(actor=owner) as conn:
                latest = conn.execute(
                    "SELECT status FROM industry_template_applications WHERE book_id=? ORDER BY created_at DESC LIMIT 1",
                    (book["id"],),
                ).fetchone()
                assert latest["status"] == "completed"
            trial = posting.trial_balance(owner, book["id"])
            expected_cents = applications[(company_index, period_index)]["expected_cents"]
            assert trial["totals"]["debit_cents"] == expected_cents
            assert trial["totals"]["credit_cents"] == expected_cents
            assert (
                TplusService(db).get_authority(owner, world["companies"][company_index]["id"])[
                    "authority"
                ]
                == TARGET_AUTHORITIES[company_index]
            )
    assert (
        _status(
            lambda: service.get_application(
                world["outsider"], applications[(0, 0)]["application"]["id"]
            )
        )
        == 404
    )
    assert _status(
        lambda: documents.detail(world["outsider"], world["books"][0]["2026-12"]["id"], "any")
    ) in (403, 404)

    # 每个法人连续两期内，A–E 五人都实际承担了工作。
    for company_index in range(5):
        seen = {event["actor"] for event in events if event["company_index"] == company_index}
        assert seen == {"A", "B", "C", "D", "E", "F"}, (company_index, seen)
    assert len(events) >= 5 * 2 * (10 + 6)  # 每账套至少应用/审批/凭证核心动作
    assert all(event["elapsed_ms"] >= 0 for event in events)

    return {
        "classification": "synthetic_fictional",
        "real_authorization": False,
        "real_originals": False,
        "periods": list(PERIODS),
        "companies": [
            {"index": index, "id": company["id"], "name": company["name"]}
            for index, company in enumerate(world["companies"])
        ],
        "template_keys": list(TEMPLATE_KEYS),
        "placeholder_disclosure": "第五个法人为未确认业态占位合成模板，不含真实客户数据或真实授权。",
        "staff": [
            {
                "key": key,
                "user_id": actors[key].user_id,
                "display_name": world["identities"][key].display_name,
            }
            for key in ("A", "B", "C", "D", "E")
        ],
        "governance_admin": {
            "key": "F",
            "user_id": actors["F"].user_id,
            "display_name": world["identities"]["F"].display_name,
            "role": "事务所第二管理员：仅模板独立评审与落地确认，无账套操作权限",
        },
        "five_staff_sufficient": False,
        "staff_required_accounts": 6,
        "staffing_conclusion": (
            "五名岗位人员 A–E 可承担全部账套操作与模板准备，但产品强制要求"
            "模板评审和落地确认由与创建者不同的独立管理员完成，且所有者/管理员"
            "的自动管理权限不能兼任独立复核职责岗；因此本演练另设第六个账号 F"
            "（事务所第二管理员）完成 6 次模板评审与 10 次落地确认。"
        ),
        "v1_packs": [
            {
                "template_key": key,
                "pack_id": pack["id"],
                "version": pack["version"],
                "status": "superseded" if key == "property_service" else "published",
                "config_sha256": pack["config_sha256"],
            }
            for key, pack in packs.items()
        ],
        "v2_pack": {
            "template_key": "property_service",
            "pack_id": v2_pack["id"],
            "version": v2_pack["version"],
            "supersedes_version": v2_pack["supersedes_version"],
            "config_sha256": v2_pack["config_sha256"],
        },
        "old_application_pack_version": old_application["pack_version"],
        "new_application_pack_version": applications[(1, 1)]["application"]["pack_version"],
        "applications": [
            {
                "company_index": ci,
                "period_index": pi,
                "book_id": world["books"][ci][PERIODS[pi]]["id"],
                "application_id": applications[(ci, pi)]["application"]["id"],
                "pack_version": applications[(ci, pi)]["application"]["pack_version"],
                "target_authority": TARGET_AUTHORITIES[ci],
                "switched": applications[(ci, pi)]["switched"]["authority_switch"],
                "expected_cents": applications[(ci, pi)]["expected_cents"],
                "active_cashiers": applications[(ci, pi)]["active_cashiers"],
            }
            for ci in range(5)
            for pi in range(2)
        ],
        "events": events,
    }


def _snapshot_target(db, owner, firm_id: str, target_company_id: str, target_book_id: str) -> dict:
    with db.transaction(actor=owner) as conn:
        return {
            "accounts": conn.execute(
                "SELECT COUNT(*) FROM accounts WHERE book_id=?", (target_book_id,)
            ).fetchone()[0],
            "book_access": [
                tuple(row)
                for row in conn.execute(
                    "SELECT user_id,role FROM book_access WHERE book_id=? ORDER BY user_id",
                    (target_book_id,),
                ).fetchall()
            ],
            "company_memberships": conn.execute(
                "SELECT COUNT(*) FROM company_memberships m JOIN firm_clients f "
                "ON f.company_id=m.company_id WHERE f.firm_id=?",
                (firm_id,),
            ).fetchone()[0],
            "payment_roles": conn.execute(
                "SELECT COUNT(*) FROM book_payment_roles WHERE book_id=?", (target_book_id,)
            ).fetchone()[0],
            "documents": conn.execute(
                "SELECT COUNT(*) FROM accounting_documents WHERE book_id=?", (target_book_id,)
            ).fetchone()[0],
            "policies": conn.execute(
                "SELECT COUNT(*) FROM accounting_policies WHERE ledger_id IN "
                "(SELECT ledger_id FROM ledger_periods WHERE book_id=?)",
                (target_book_id,),
            ).fetchone()[0],
        }


def _run_copy_scenario(db, suffix: str, monkeypatch) -> dict:
    world = _build_world(db, suffix)
    directory = world["directory"]
    accounting = world["accounting"]
    owner = world["actors"]["E"]
    ledgers = LedgersService(db)
    business = BusinessService(db)
    plans = ServicePlansService(db, accounting, business)
    onboarding = OnboardingService(
        db, AdminService(db), accounting, ledgers, plans, CatalogService(db)
    )
    catalog = CatalogService(db)
    source_company = world["companies"][0]
    target_company = world["companies"][4]
    source_book = world["books"][0]["2026-12"]
    target_book = world["books"][4]["2026-12"]

    template = catalog.save_template(
        owner,
        source_book["id"],
        TemplateDefinition(
            name="合成差旅报销模板（OPT16 虚构）",
            business_type="reimbursement",
            direction="expense",
            category="travel",
            payment_status="paid",
            lines=[
                TemplateLine(account_code="6602.03", side="debit", amount_field="gross"),
                TemplateLine(account_code="1002", side="credit", amount_field="gross"),
            ],
        ),
    )
    assert template["id"]
    bank = ledgers.create_entity(
        owner,
        source_book["id"],
        EntityCreate(kind="bank_account", code="BANK-OPT16", name="合成银行账户（虚构）"),
    )
    assert bank["id"]
    before = _snapshot_target(db, owner, owner.firm_id, target_company["id"], target_book["id"])
    source_templates_before = catalog.get(owner, source_book["id"])["templates"]
    assert len(source_templates_before) == 1
    assert catalog.get(owner, target_book["id"])["templates"] == []

    preview = onboarding.preview(
        owner, target_company["id"], "2026-12", source_company_id=source_company["id"]
    )
    assert preview["source_book_id"] == source_book["id"]
    assert preview["target_book_id"] == target_book["id"]
    assert preview["resources"]["bank_accounts"] == 1
    assert preview["resources"]["material_templates"] == 0
    assert preview["resources"]["service_plan"] is False
    # 预览只是差异读数，不写入目标模板或银行主数据。
    assert catalog.get(owner, target_book["id"])["templates"] == []
    with db.transaction(actor=owner) as conn:
        target_banks = conn.execute(
            "SELECT COUNT(*) FROM company_master_entities WHERE company_id=? AND kind='bank_account'",
            (target_company["id"],),
        ).fetchone()[0]
    assert target_banks == 0

    request = CopyCatalogTemplates(
        source_company_id=source_company["id"],
        target_company_id=target_company["id"],
        period="2026-12",
        preview_digest=preview["resources"]["preview_digest"],
        reason="OPT16 本地合规模板复制演练",
    )
    original_save = onboarding.catalog.save_template_in_transaction

    def interrupted_save(*args, **kwargs):
        original_save(*args, **kwargs)
        raise RuntimeError("模拟复制中断（OPT16 合成故障注入）")

    monkeypatch.setattr(onboarding.catalog,"save_template_in_transaction",interrupted_save)
    with pytest.raises(RuntimeError, match="模拟复制中断"):
        onboarding.copy_catalog_templates(owner, request)
    # 故障发生在插入之后，整个批次必须回滚。
    copied_after_failure = catalog.get(owner, target_book["id"])["templates"]
    assert copied_after_failure == []
    with db.transaction(actor=owner) as conn:
        banks_after_failure = conn.execute(
            "SELECT COUNT(*) FROM company_master_entities WHERE company_id=? AND kind='bank_account'",
            (target_company["id"],),
        ).fetchone()[0]
    assert banks_after_failure == 0
    # 目标企业所有业务与权限保持不变。
    after_failure = _snapshot_target(
        db, owner, owner.firm_id, target_company["id"], target_book["id"]
    )
    assert after_failure == before

    monkeypatch.setattr(onboarding.catalog,"save_template_in_transaction",original_save)
    resumed = onboarding.copy_catalog_templates(owner, request)
    assert resumed["copied"] == 1
    assert resumed["skipped"] == 0
    assert resumed["service_plan"] is False
    assert resumed["material_templates"] == 0
    assert resumed["bank_accounts"] == 0
    assert resumed["bank_accounts_skipped"] == 0
    assert resumed["target_book_id"] == target_book["id"]
    assert len(catalog.get(owner, target_book["id"])["templates"]) == 1
    with db.transaction(actor=owner) as conn:
        target_banks = conn.execute(
            "SELECT COUNT(*) FROM company_master_entities WHERE company_id=? AND kind='bank_account'",
            (target_company["id"],),
        ).fetchone()[0]
    assert target_banks == 0
    assert catalog.get(owner, target_book["id"])["templates"][0]["active"] is False
    after_resume = _snapshot_target(
        db, owner, owner.firm_id, target_company["id"], target_book["id"]
    )
    assert after_resume == before

    repeated = onboarding.copy_catalog_templates(owner, request)
    assert repeated["copied"] == 0 and repeated["skipped"] == 1
    assert repeated["bank_accounts"] == 0 and repeated["bank_accounts_skipped"] == 0
    assert (
        _snapshot_target(db, owner, owner.firm_id, target_company["id"], target_book["id"])
        == before
    )

    same_company = CopyCatalogTemplates(
        source_company_id=source_company["id"],
        target_company_id=source_company["id"],
        period="2026-12",
        preview_digest=request.preview_digest,
        reason="同公司复制应被拒绝",
    )
    assert _status(lambda: onboarding.copy_catalog_templates(owner, same_company)) == 422
    missing_source = CopyCatalogTemplates(
        source_company_id=f"missing-{suffix}",
        target_company_id=target_company["id"],
        period="2026-12",
        preview_digest=request.preview_digest,
        reason="来源公司不存在应被拒绝",
    )
    # 来源企业不存在/不可见时由公司权限检查返回 404，不泄露其他事务所数据。
    assert _status(lambda: onboarding.copy_catalog_templates(owner, missing_source)) == 404

    return {
        "classification": "synthetic_fictional",
        "source_company": source_company["id"],
        "target_company": target_company["id"],
        "source_book": source_book["id"],
        "target_book": target_book["id"],
        "preview": {
            "resources": preview["resources"],
            "blockers": preview["blockers"],
            "ready": preview["ready"],
        },
        "failure_injection": {
            "exception": "RuntimeError: 模拟复制中断（OPT16 合成故障注入）",
            "copied_templates_persisted": False,
            "banks_after_failure": banks_after_failure,
        },
        "resume": resumed,
        "repeat": repeated,
        "isolation_snapshot": before,
        "same_company_status": 422,
        "missing_source_status": 404,
        "copied_template_names": [
            item["name"] for item in catalog.get(owner, target_book["id"])["templates"]
        ],
    }


def _run_worksheet_scenario(db, suffix: str) -> dict:
    world = _build_world(db, suffix)
    owner = world["actors"]["E"]
    service = ConsolidationService(db)
    all_ids = [company["id"] for company in world["companies"]]
    sheet = service.worksheet(owner, "2026-12", all_ids)
    summary = sheet["scope_summary"]
    assert len(sheet["included_companies"]) == 5
    assert summary["requested_companies"] == 5
    assert summary["accessible_companies"] == 5
    assert summary["denied_companies"] == 0
    assert summary["opened_companies"] == 5
    assert summary["reported_companies"] == 0
    assert summary["partial_companies"] == 0
    assert len(summary["unopened_companies"]) == 0
    assert len(summary["unreported_companies"]) == 5
    assert sheet["denied_companies"] == []
    for item in sheet["included_companies"]:
        assert item["opened"] is True
        assert item["book_count"] == 1
        assert item["reviewed_book_count"] == 0
        assert item["reporting_status"] == "not_reported"
    with db.transaction(actor=owner) as conn:
        assert conn.execute("SELECT COUNT(*) FROM report_runs").fetchone()[0] == 0

    outsider_id = world["outsider_company"]["id"]
    mixed = service.worksheet(owner, "2026-12", all_ids + [outsider_id])
    mixed_summary = mixed["scope_summary"]
    assert mixed_summary["requested_companies"] == 6
    assert mixed_summary["accessible_companies"] == 5
    assert mixed_summary["denied_companies"] == 1
    assert mixed["denied_companies"] == [outsider_id]
    assert len(mixed["included_companies"]) == 5
    assert all(item["company_id"] != outsider_id for item in mixed["included_companies"])
    # 无任何可访问法人时返回 404（不泄露其他事务所法人是否存在）。
    assert _status(lambda: service.worksheet(world["outsider"], "2026-12", all_ids)) == 404
    return {
        "classification": "synthetic_fictional",
        "period": "2026-12",
        "five_visible_scope": {
            "requested": summary["requested_companies"],
            "accessible": summary["accessible_companies"],
            "denied": summary["denied_companies"],
            "opened": summary["opened_companies"],
            "reported": summary["reported_companies"],
            "partial": summary["partial_companies"],
            "unopened": len(summary["unopened_companies"]),
            "unreported": len(summary["unreported_companies"]),
            "reporting_statuses": [
                item["reporting_status"] for item in sheet["included_companies"]
            ],
        },
        "mixed_scope_with_outsider": {
            "requested": mixed_summary["requested_companies"],
            "accessible": mixed_summary["accessible_companies"],
            "denied": mixed_summary["denied_companies"],
            "denied_companies": mixed["denied_companies"],
            "included_company_count": len(mixed["included_companies"]),
        },
        "report_runs_count": 0,
        "no_fabricated_consolidated_totals": True,
    }


def test_five_synthetic_entities_two_periods_five_staff_replication(tmp_path):
    from app.accounting.database import Database

    db = Database(tmp_path / "opt16-replication.db")
    try:
        summary = _run_replication(db, uuid4().hex[:8])
    finally:
        db.close()
    assert summary["old_application_pack_version"] == 1
    assert summary["new_application_pack_version"] == 2
    _maybe_evidence("five-entity-replication.json", summary)


def test_catalog_copy_preview_partial_failure_resume_and_isolation(tmp_path, monkeypatch):
    from app.accounting.database import Database

    db = Database(tmp_path / "opt16-copy.db")
    try:
        summary = _run_copy_scenario(db, uuid4().hex[:8], monkeypatch)
    finally:
        db.close()
    _maybe_evidence("catalog-copy.json", summary)


def test_group_consolidation_worksheet_honest_scope_and_denied_company(tmp_path):
    from app.accounting.database import Database

    db = Database(tmp_path / "opt16-consolidation.db")
    try:
        summary = _run_worksheet_scenario(db, uuid4().hex[:8])
    finally:
        db.close()
    _maybe_evidence("consolidation.json", summary)


def test_formal_attachment_entry_rejects_fabricated_or_mismatched_originals(tmp_path):
    originals = tmp_path / "opt16-originals"
    app = create_app(tmp_path / "opt16-http.db", seed=True, attachment_root=originals)

    @app.middleware("http")
    async def _loopback(request, call_next):
        request.scope["client"] = ("127.0.0.1", 5678)
        return await call_next(request)

    valid_pdf = (
        b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%EOF\n"
    )
    with TestClient(app, base_url="http://127.0.0.1") as client:
        session = client.get("/api/session", params={"persona": "accountant"})
        assert session.status_code == 200, session.text
        token = session.json()["token"]
        headers = {"Authorization": "Bearer " + token}
        workbench = client.get("/api/workbench", headers=headers)
        assert workbench.status_code == 200, workbench.text
        books = workbench.json()["books"]
        book = next((item for item in books if item.get("period") == "2026-10"), None)
        if book is None:
            # 某些工作台视图不返回 period，则用账套详情选择 2026-10 账套。
            book = next(
                item
                for item in books
                if client.get(f"/api/books/{item['id']}", headers=headers).json().get("period")
                == "2026-10"
            )
        book_id = book["id"]
        created = client.post(
            f"/api/books/{book_id}/documents",
            headers=headers,
            json={
                "document_type": "income_confirmation",
                "document_date": "2026-10-15",
                "summary": "合成OPT16原件入口校验单据（虚构）",
                "counterparty": "合成虚构对手方",
                "lines": [
                    {
                        "summary": "合成收款",
                        "account_code": "1002",
                        "direction": "debit",
                        "amount": "1000.00",
                    },
                    {
                        "summary": "合成收入",
                        "account_code": "6001",
                        "direction": "credit",
                        "amount": "1000.00",
                    },
                ],
            },
        )
        assert created.status_code == 201, created.text
        document = created.json()
        document_id = document["id"]
        version = document["version"]
        assert version == 1
        upload_url = f"/api/books/{book_id}/documents/{document_id}/attachments"

        cases = [
            (
                "伪造发票.pdf",
                b"NOT A REAL PDF; synthetic rejected content",
                "application/pdf",
                "内容无法识别",
            ),
            (
                "恶意程序.pdf",
                b"MZ\x90\x00fake executable; synthetic",
                "application/pdf",
                "内容无法识别",
            ),
            ("发票.exe", valid_pdf, "application/pdf", "扩展名与实际内容不符"),
            ("发票.pdf", valid_pdf, "image/png", "声明格式与实际内容不符"),
        ]
        for filename, payload, content_type, keyword in cases:
            response = client.post(
                f"{upload_url}?expected_version={version}",
                headers=headers,
                files={"file": (filename, payload, content_type)},
            )
            assert response.status_code == 422, (filename, response.status_code, response.text)
            detail = str(response.json().get("detail", ""))
            assert keyword in detail, (filename, detail)
            detail_response = client.get(
                f"/api/books/{book_id}/documents/{document_id}", headers=headers
            )
            assert detail_response.status_code == 200, detail_response.text
            assert detail_response.json().get("attachments") == []
            if originals.exists():
                assert [path for path in originals.rglob("*") if path.is_file()] == []

        uploaded = client.post(
            f"{upload_url}?expected_version={version}",
            headers=headers,
            files={"file": ("合成发票-合法PDF.pdf", valid_pdf, "application/pdf")},
        )
        assert uploaded.status_code == 201, uploaded.text
        detail = client.get(f"/api/books/{book_id}/documents/{document_id}", headers=headers)
        assert detail.status_code == 200, detail.text
        detail_json = detail.json()
        attachments = detail_json.get("attachments", [])
        assert len(attachments) == 1
        assert attachments[0].get("sha256") == hashlib.sha256(valid_pdf).hexdigest()
        assert detail_json["version"] == version + 1
        stored = [path for path in originals.rglob("*") if path.is_file()]
        assert len(stored) == 1 and stored[0].read_bytes() == valid_pdf
        # 下载仍受权限保护：无令牌 401，有令牌返回原始字节。
        download_path = f"{upload_url}/{attachments[0]['id']}/content"
        assert client.get(download_path).status_code == 401
        download = client.get(download_path, headers=headers)
        assert download.status_code == 200 and download.content == valid_pdf

    _maybe_evidence(
        "formal-original-rejection.json",
        {
            "classification": "synthetic_fictional",
            "storage_backend": "local_directory_not_object_storage",
            "rejected_cases": [
                {
                    "filename": name,
                    "declared_type": content_type,
                    "expected_status": 422,
                    "keyword": keyword,
                }
                for name, _payload, content_type, keyword in cases
            ],
            "accepted_case": {
                "filename": "合成发票-合法PDF.pdf",
                "status": 201,
                "sha256": hashlib.sha256(valid_pdf).hexdigest(),
                "stored_files": 1,
            },
            "note": "仅验证本地正式入口的扩展名/内容/声明类型校验与原件落盘；不代表真实客户原件、真实授权或对象存储验收。",
        },
    )


def _pg_config_paths():
    return (
        ("pg16", os.environ.get("OPT16_PG16_CONFIG")),
        ("pg17", os.environ.get("OPT16_PG17_CONFIG")),
    )


@pytest.mark.parametrize("label,config", _pg_config_paths())
def test_opt16_pg_core_scenarios(label, config, monkeypatch):
    if not config:
        pytest.skip("OPT16_PG*_CONFIG 未设置")
    import importlib.util

    from app.accounting.database import Database

    config_path = Path(config)
    if not config_path.exists():
        pytest.skip(f"PG 配置不存在：{config_path}")
    cfg = json.loads(config_path.read_text(encoding="utf-8"))
    migrate_path = ROOT / "scripts" / "migrate_accounting.py"
    spec = importlib.util.spec_from_file_location("opt16_migrate_accounting", migrate_path)
    assert spec is not None and spec.loader is not None
    migrate_module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migrate_module)
    migrate_module.migrate(cfg["admin"])
    db = Database(cfg["app"])
    suffix = uuid4().hex[:8]
    try:
        # 同一隔离 PG 库中三个场景共享连接：用不同前缀的短后缀，避免公司税号/用户/模板键冲突。
        replication = _run_replication(db, f"r{suffix[:7]}")
        copied = _run_copy_scenario(db, f"c{suffix[:7]}", monkeypatch)
        consolidation = _run_worksheet_scenario(db, f"w{suffix[:7]}")
    finally:
        db.close()
    assert replication["old_application_pack_version"] == 1
    assert replication["new_application_pack_version"] == 2
    assert copied["resume"]["copied"] == 1 and copied["resume"]["skipped"] == 0
    assert consolidation["five_visible_scope"]["unreported"] == 5
    _maybe_evidence(
        f"{label}-core-scenarios.json",
        {
            "label": label,
            "replication": replication,
            "catalog_copy": copied,
            "consolidation": consolidation,
        },
    )
