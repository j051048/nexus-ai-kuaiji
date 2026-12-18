"""V2-FIX02 红绿回归：对象级合并底稿权限与账套级记忆范围。

覆盖：
- R04：合并底稿摘要、清单、成员明细、报表/凭证原件、事件与合并范围按成员企业账套读取权限逐对象裁剪；
  无权企业名称、金额、凭证与来源清单不得返回；单家受限时隐藏可反推的汇总数。
- R05：账套级规则解析、治理概览、规则列表、评价/提案、回答历史在有权/无权/不传/跨企业/撤权组合下
  不泄露无权账套的探针规则；不传账套不自动扩大范围。
"""

import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.accounting.domain import AccountingError, Actor
from app.accounting.models import (
    BookCreate,
    BookMemberGrant,
    CompanyMemberGrant,
    FirmMemberGrant,
)
from app.assistant import answer_store, memory
from app.group_consolidation.models import PublishRequest, ReviewRequest, WorkpaperCreate
from test_business import business  # noqa: F401
from test_h4_group_consolidation import (  # noqa: F401
    _first_voucher,
    _group_with_scope,
    h4,
)
from test_opt12_memory_governance import NOW, _approved_rule, _resolve

PROBE = "SCOPE_PROBE_FIX02_ONLY_SECOND_BOOK"


def _dump(value):
    return json.dumps(value, ensure_ascii=False, default=str, sort_keys=True)


def _book_reader(h4, name, book_ids, *, firm_role="viewer", book_role="viewer"):
    token = uuid4().hex[:10]
    identity = SimpleNamespace(
        user_id=f"{name}-{token}",
        display_name=name,
        email=f"{name}-{token}@example.test",
    )
    h4.directory.register_identity(identity)
    h4.directory.grant_firm_member(
        h4.manager, FirmMemberGrant(email=identity.email, role=firm_role)
    )
    for book_id in book_ids:
        h4.directory.grant_book_member(
            h4.manager, book_id, identity.user_id, BookMemberGrant(role=book_role)
        )
    return Actor(identity.user_id, h4.manager.firm_id)


def _assert_r04(h4, *, rls_strict=False):
    service = h4.service
    group, _scope = _group_with_scope(h4)
    creator = getattr(h4, "creator", h4.preparer)
    workpaper = service.create_workpaper(
        creator,
        group["id"],
        WorkpaperCreate(period="2026-10", idempotency_key="v2fix02-r04-wp-0001"),
    )
    service.review_workpaper(
        h4.manager,
        workpaper["id"],
        ReviewRequest(expected_version=1, decision="approve", note="核对底稿来源"),
    )
    service.publish_workpaper(
        h4.manager,
        workpaper["id"],
        PublishRequest(expected_version=1, note="发布底稿"),
    )
    full = service.get_workpaper(h4.manager, workpaper["id"])
    full_text = _dump(full)
    for name in ("H4 合成母公司", "H4 合成子公司A", "H4 合成子公司B"):
        assert name in full_text
    report_ids = {item["company_id"]: item["report_id"] for item in full["content"]["entities"]}
    voucher_a = _first_voucher(h4, h4.sub_a.company["id"])
    voucher_b = _first_voucher(h4, h4.sub_b.company["id"])
    parent_id = h4.parent.company["id"]
    a_id = h4.sub_a.company["id"]
    b_id = h4.sub_b.company["id"]

    only_a = _book_reader(h4, "fix02-only-a", [h4.sub_a.book["id"]])
    ab = _book_reader(h4, "fix02-a-b", [h4.sub_a.book["id"], h4.sub_b.book["id"]])

    # 仅 A 账套：只能看到 A 的实体、来源清单与原件。
    view_a = service.get_workpaper(only_a, workpaper["id"])
    text_a = _dump(view_a)
    assert "H4 合成子公司A" in text_a
    assert "H4 合成母公司" not in text_a
    assert "H4 合成子公司B" not in text_a
    assert view_a["redaction"]["applied"] is True
    assert view_a["redaction"]["readable_entity_count"] == 1
    assert view_a["redaction"]["restricted_entity_count"] == 2
    assert [item["company_id"] for item in view_a["content"]["entities"]] == [a_id]
    assert [item["company_id"] for item in view_a["manifest"]["reports"]] == [a_id]
    assert [item["company_id"] for item in view_a["manifest"]["ledger_books"]] == [a_id]
    assert [item["company_id"] for item in view_a["content"]["scope"]["entities"]] == [a_id]
    assert view_a["summary"]["assets_cents"] == full["summary"]["assets_cents"]
    summary_a = service.get_workpaper_summary(only_a, workpaper["id"])
    assert summary_a["redaction"]["applied"] is True
    assert "H4 合成子公司B" not in _dump(summary_a)
    assert "H4 合成母公司" not in _dump(summary_a)
    listed = service.list_workpapers(only_a, group["id"], "2026-10")
    assert "H4 合成子公司B" not in _dump(listed)
    assert "H4 合成母公司" not in _dump(listed)

    entity = service.get_workpaper_entity(only_a, workpaper["id"], a_id)
    assert entity["company_id"] == a_id
    with pytest.raises(AccountingError) as denied_entity:
        service.get_workpaper_entity(only_a, workpaper["id"], b_id)
    assert denied_entity.value.status == 403
    report = service.get_workpaper_report_original(only_a, workpaper["id"], report_ids[a_id])
    assert report["company_id"] == a_id
    with pytest.raises(AccountingError) as denied_report:
        service.get_workpaper_report_original(only_a, workpaper["id"], report_ids[b_id])
    assert denied_report.value.status == 403
    assert (
        service.get_workpaper_voucher_original(only_a, workpaper["id"], voucher_a)["voucher"][
            "company_id"
        ]
        == a_id
    )
    with pytest.raises(AccountingError) as denied_voucher:
        service.get_workpaper_voucher_original(only_a, workpaper["id"], voucher_b)
    assert denied_voucher.value.status == 403
    assert denied_voucher.value.detail == "当前账号无权下载该成员企业的凭证原件"

    # 合并范围与事件不泄露无权企业名称/ID。
    group_view = service.get_group(only_a, group["id"])
    group_text = _dump(group_view)
    assert group_text.count(a_id) >= 1
    assert "H4 合成母公司" not in group_text
    assert "H4 合成子公司B" not in group_text
    assert b_id not in group_text
    assert parent_id not in group_text
    assert [item["company_id"] for item in group_view["active_scope"]["entities"]] == [a_id]
    scope_versions = service.list_scopes(only_a, group["id"])["scopes"]
    assert scope_versions[0]["entities_restricted"] is True
    assert [item["company_id"] for item in scope_versions[0]["entities"]] == [a_id]

    # 导出：无账套权限的 operator 导出也必须裁剪，来源清单不列受限企业。
    try:
        exported = service.export_workpaper(h4.preparer, workpaper["id"])
    except AccountingError as exc:
        # 真实 PostgreSQL RLS 下，无任何成员账套权限的导出人无法验证来源是否
        # 仍新鲜，必须明确拒绝（不泄露成员信息），不得伪装成功。
        assert rls_strict, exc.detail
        assert exc.status == 409
        assert "H4 合成" not in exc.detail
    else:
        exported_text = _dump(exported)
        for name in ("H4 合成母公司", "H4 合成子公司A", "H4 合成子公司B"):
            assert name not in exported_text
        assert exported["manifest"]["reports"] == []
        assert exported["redaction"]["applied"] is True
        assert exported["redaction"]["readable_entity_count"] == 0

    events = service.list_events(only_a, group["id"], limit=100)
    events_text = _dump(events)
    assert "H4 合成母公司" not in events_text
    assert "H4 合成子公司B" not in events_text
    assert b_id not in events_text
    assert parent_id not in events_text

    # 仅 A+B：母公司受限（单家受限），可反推汇总数必须隐藏。
    view_ab = service.get_workpaper(ab, workpaper["id"])
    text_ab = _dump(view_ab)
    assert "H4 合成母公司" not in text_ab
    assert "H4 合成子公司A" in text_ab and "H4 合成子公司B" in text_ab
    assert view_ab["summary"]["available"] is False
    assert view_ab["summary"]["redacted"] is True
    assert view_ab["content"]["statements"]["available"] is False
    assert view_ab["content"]["minority_totals"]["available"] is False
    assert view_ab["content"]["checks"]["available"] is False
    assert view_ab["redaction"]["aggregate_available"] is False
    assert view_ab["redaction"]["restricted_entity_count"] == 1
    assert {item["company_id"] for item in view_ab["content"]["entities"]} == {a_id, b_id}
    assert {item["company_id"] for item in view_ab["manifest"]["reports"]} == {a_id, b_id}
    summary_ab = service.get_workpaper_summary(ab, workpaper["id"])
    assert summary_ab["summary"]["available"] is False

    # 无任何成员企业账套权限的所见视图：无实体、无来源、无汇总数。
    view_none = service.get_workpaper(h4.viewer, workpaper["id"])
    text_none = _dump(view_none)
    for name in ("H4 合成母公司", "H4 合成子公司A", "H4 合成子公司B"):
        assert name not in text_none
    assert view_none["content"]["entities"] == []
    assert view_none["manifest"]["reports"] == []
    assert view_none["redaction"]["readable_entity_count"] == 0
    # 无任何成员企业账套权限时不存在“单家受限可反推”的汇总数，继续沿用既有
    # OPT06 合同范围（summary 仍可返回集团汇总），但不得给出任何成员名称/明细/来源。
    assert view_none["summary"]["assets_cents"] == full["summary"]["assets_cents"]

    # 撤权后立即拒绝下钻，不因缓存/旧清单放行。
    h4.directory.revoke_book_member(h4.manager, h4.sub_a.book["id"], only_a.user_id)
    with pytest.raises(AccountingError) as revoked_entity:
        service.get_workpaper_entity(only_a, workpaper["id"], a_id)
    assert revoked_entity.value.status == 403
    with pytest.raises(AccountingError) as revoked_report:
        service.get_workpaper_report_original(only_a, workpaper["id"], report_ids[a_id])
    assert revoked_report.value.status == 403
    with pytest.raises(AccountingError) as revoked_voucher:
        service.get_workpaper_voucher_original(only_a, workpaper["id"], voucher_a)
    assert revoked_voucher.value.status == 403
    view_revoked = service.get_workpaper(only_a, workpaper["id"])
    assert view_revoked["content"]["entities"] == []
    assert "H4 合成子公司A" not in _dump(view_revoked)

    # 管理者仍保有完整视图，既有业务不受影响。
    manager_view = service.get_workpaper(h4.manager, workpaper["id"])
    assert len(manager_view["content"]["entities"]) == 3
    assert "redaction" not in manager_view


def _setup_memory_scope(case):
    second_book = case.ledger.create_book(
        case.manager,
        BookCreate(
            name="第一客户第二账套",
            period="2026-10",
            company_id=case.company["id"],
        ),
    )
    token = uuid4().hex[:10]
    name = f"fix02-finance-a-{token}"
    identity = SimpleNamespace(
        user_id=name,
        display_name=name,
        email=f"{name}@example.test",
    )
    case.directory.register_identity(identity)
    case.directory.grant_company_member(
        case.manager,
        case.company["id"],
        CompanyMemberGrant(email=identity.email, role="finance"),
    )
    case.directory.grant_book_member(
        case.manager,
        case.book["id"],
        identity.user_id,
        BookMemberGrant(role="editor"),
    )
    company_admin = case.actors.get("company_admin")
    if company_admin is not None:
        case.directory.grant_book_member(
            case.manager,
            case.book["id"],
            company_admin.user_id,
            BookMemberGrant(role="viewer"),
        )
        case.directory.grant_book_member(
            case.manager,
            second_book["id"],
            company_admin.user_id,
            BookMemberGrant(role="viewer"),
        )
    finance_a = Actor(identity.user_id, case.manager.firm_id)
    return second_book, finance_a


def _assert_r05(case):
    second_book, finance_a = _setup_memory_scope(case)
    _approved_rule(
        case,
        "probe_rule",
        title=f"{PROBE} 第二账套规则",
        payload={"priority": 99, "note": PROBE},
        book_id=second_book["id"],
    )
    visible_rule = _approved_rule(
        case,
        "visible_rule",
        title="第一账套可见提示",
        payload={"priority": 5},
        book_id=case.book["id"],
    )

    employee = case.actors["employee"]
    for actor in (finance_a, employee):
        # 无权账套的显式解析必须拒绝，且异常文本不带探针。
        with pytest.raises(AccountingError) as denied:
            _resolve(case, actor, case.company["id"], book_id=second_book["id"])
        assert denied.value.status in (403, 404)
        assert PROBE not in str(denied.value.detail)

        # 有权账套解析只含有权规则（仅 finance_a 能看到第一账套的规则）；
        # 无账套员工对第一账套的解析也必须拒绝而不是返回任何规则/探针。
        if actor is finance_a:
            with case.db.transaction(actor=actor) as conn:
                resolved = memory.resolve_rules(
                    conn,
                    actor,
                    case.company["id"],
                    book_id=case.book["id"],
                    period="2026-10",
                    now=NOW,
                )
            assert PROBE not in _dump(resolved)
            assert visible_rule["id"] in [item["id"] for item in resolved["rules"]]
        else:
            with pytest.raises(AccountingError) as denied_book1:
                _resolve(case, actor, case.company["id"], book_id=case.book["id"])
            assert denied_book1.value.status in (403, 404)
            assert PROBE not in str(denied_book1.value.detail)

        # 不传账套不得自动扩大范围，不返回任何账套绑定规则探针。
        with case.db.transaction(actor=actor) as conn:
            resolved_none = memory.resolve_rules(
                conn, actor, case.company["id"], period="2026-10", now=NOW
            )
        assert PROBE not in _dump(resolved_none)
        assert resolved_none["rules"] == []
        assert resolved_none["excluded"] == []

        # 治理概览：传无权账套、传有权账套、不传账套均不泄露探针。
        for book_id in (second_book["id"], case.book["id"], None):
            overview = memory.governance_overview(
                actor,
                case.company["id"],
                db=case.db,
                book_id=book_id,
                period="2026-10",
                now=NOW,
            )
            assert PROBE not in _dump(overview)
            assert overview.get("book_scope_notice")
            if book_id is None:
                assert overview["book_id"] is None
                assert overview["requested_book_accessible"] is None
                assert "未指定账套" in overview["book_scope_notice"]
            elif book_id == second_book["id"]:
                assert overview["book_id"] is None
                assert overview["requested_book_accessible"] is False
                assert "权限" in overview["book_scope_notice"]
            else:
                accessible = actor is finance_a
                assert overview["requested_book_accessible"] is accessible
                assert overview["book_id"] == (case.book["id"] if accessible else None)
            rule_ids = [item["id"] for item in overview["categories"]["company_rules"]["items"]]
            assert all(item_id != "probe_rule" for item_id in rule_ids)

        # 规则列表不得返回无权账套绑定规则。
        listed = memory.list_rules(actor, case.company["id"], db=case.db)
        list_text = _dump(listed)
        assert PROBE not in list_text
        assert all(
            item.get("book_id") != second_book["id"]
            for item in (listed.get("rules") if isinstance(listed, dict) else listed)
        )

        # 回答历史只能读有权账套，绝不返回第二账套内容。
        store = answer_store.AnswerStore(case.db)
        with pytest.raises(AccountingError) as history_denied:
            store.list_answers(actor, second_book["id"], "2026-10")
        assert history_denied.value.status in (403, 404)
        payload_b = {
            "kind": "why_not_delivered",
            "book_id": second_book["id"],
            "period": "2026-10",
            "now": NOW,
        }
        with pytest.raises(AccountingError) as preview_denied:
            store.preview(actor, payload_b)
        assert preview_denied.value.status in (403, 404)

    # 有权账套的回答历史与预览不包含第二账套探针。
    store = answer_store.AnswerStore(case.db)
    payload_a = {
        "kind": "why_not_delivered",
        "book_id": case.book["id"],
        "period": "2026-10",
        "now": NOW,
    }
    preview = store.preview(finance_a, payload_a)
    assert PROBE not in _dump(preview)
    created = store.investigate(finance_a, payload_a)
    history = store.list_answers(finance_a, case.book["id"], "2026-10")
    assert any(item["id"] == created["answer_id"] for item in history)
    assert PROBE not in _dump(history)
    read = store.read(finance_a, created["answer_id"])
    assert PROBE not in _dump(read)

    # 普通员工无公司管理权限，不能提案/审批/评价无权或有权账套规则。
    for call in (
        lambda: memory.propose_rule(
            employee,
            case.company["id"],
            "employee_probe",
            "员工尝试写规则",
            {"priority": 1},
            db=case.db,
            now=NOW,
            book_id=second_book["id"],
        ),
    ):
        with pytest.raises(AccountingError) as denied_write:
            call()
        assert denied_write.value.status == 403
        assert PROBE not in str(denied_write.value.detail)

    # 跨企业：同一用户访问另一企业的规则/治理/回答均应拒绝。
    for call in (
        lambda: _resolve(case, finance_a, case.other["id"], book_id=case.other_book["id"]),
        lambda: memory.governance_overview(
            finance_a,
            case.other["id"],
            db=case.db,
            book_id=case.other_book["id"],
            period="2026-10",
            now=NOW,
        ),
        lambda: memory.list_rules(finance_a, case.other["id"], db=case.db),
    ):
        with pytest.raises(AccountingError) as cross_denied:
            call()
        assert cross_denied.value.status in (403, 404)

    # 撤权后，原有权账套的解析/规则列表/回答历史也立即不再泄露探针。
    case.directory.revoke_book_member(case.manager, case.book["id"], finance_a.user_id)
    with pytest.raises(AccountingError) as revoked_resolve:
        _resolve(case, finance_a, case.company["id"], book_id=case.book["id"])
    assert revoked_resolve.value.status in (403, 404)
    revoked_overview = memory.governance_overview(
        finance_a,
        case.company["id"],
        db=case.db,
        book_id=case.book["id"],
        period="2026-10",
        now=NOW,
    )
    assert PROBE not in _dump(revoked_overview)
    assert revoked_overview["categories"]["company_rules"]["items"] == []
    revoked_list = memory.list_rules(finance_a, case.company["id"], db=case.db)
    assert PROBE not in _dump(revoked_list)
    if isinstance(revoked_list, dict):
        assert revoked_list.get("rules") == []
    else:
        assert revoked_list == []
    with pytest.raises(AccountingError) as revoked_history:
        store.list_answers(finance_a, case.book["id"], "2026-10")
    assert revoked_history.value.status in (403, 404)
    with pytest.raises(AccountingError) as revoked_read:
        store.read(finance_a, created["answer_id"])
    assert revoked_read.value.status in (403, 404)

    # 管理者与公司管理员（公司管理权限）仍可维护规则；新账套探针只对有权者可读。
    manager_rules = memory.list_rules(case.manager, case.company["id"], db=case.db)
    manager_rows = manager_rules.get("rules") if isinstance(manager_rules, dict) else manager_rules
    assert any(item.get("rule_key") == "probe_rule" for item in manager_rows)


def test_r04_workpaper_object_level_permissions_and_redaction(h4):
    _assert_r04(h4)


def test_r05_memory_book_scope_probe_never_leaks(business):
    _assert_r05(business)
