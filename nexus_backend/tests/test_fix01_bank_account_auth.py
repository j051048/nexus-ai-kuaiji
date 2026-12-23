"""FIX01: 银行账户确认、映射授权边界与流水防重反例验证（A、B）。"""

from __future__ import annotations

import json
from uuid import uuid4

import pytest

from app.accounting.directory import DirectoryService
from app.accounting.domain import AccountingError, Actor
from app.accounting.models import BookCreate, BookMemberGrant, CompanyCreate, FirmMemberGrant
from app.accounting.seed import LOCAL_ACTOR
from app.import_wizard.models import MappingSettings, PreviewRequest
from app.import_wizard.service import ImportWizardService
from test_accounting import service  # noqa: F401
from test_opt07_writeoff import _user
from test_stage12_import_wizard import wizard  # noqa: F401

SPLIT_HEADER = "交易编号,交易日期,摘要,交易对方,收入金额,支出金额\n"
SPLIT_MAPPING = MappingSettings(
    columns={
        "stable_transaction_id": 0,
        "date": 1,
        "description": 2,
        "counterparty": 3,
        "income": 4,
        "expense": 5,
    },
    date_format="ymd",
    amount_mode="split",
)


def _upload_and_confirm(
    wiz: ImportWizardService,
    actor: Actor,
    book_id: str,
    csv_text: str,
    account: str,
    *,
    namespace: str = "statement",
    remember: bool = True,
    profile_id: str | None = None,
):
    uploaded = wiz.upload(actor, book_id, "bank.csv", csv_text.encode("utf-8"))
    kwargs = {}
    if profile_id is not None:
        kwargs["profile_id"] = profile_id
    prev = wiz.preview(
        actor,
        book_id,
        PreviewRequest(
            file_id=uploaded["file_id"],
            namespace=namespace,
            bank_account=account,
            mapping=SPLIT_MAPPING,
            **kwargs,
        ),
    )
    res = wiz.confirm(actor, book_id, prev["id"], remember=remember)
    return uploaded, prev, res


def test_fix01_a_ambiguous_masked_account_rejected_and_profile_id_deduplicates(service, wizard):
    """反例 A：同企业双 8888 尾号账户，掩码 ****8888 不得确认；选明确 profile_id 后再导完整卡号只留一条。"""
    directory = DirectoryService(service.db)
    company = directory.create_company(LOCAL_ACTOR, CompanyCreate(name="FIX01反例A公司"))
    book_oct = service.create_book(
        LOCAL_ACTOR, BookCreate(company_id=company["id"], name="10月主账", period="2026-10")
    )
    book_nov = service.create_book(
        LOCAL_ACTOR, BookCreate(company_id=company["id"], name="11月主账", period="2026-11")
    )

    # 10 月分别保存两张尾号同为 8888 的账户映射
    _upload_and_confirm(
        wizard,
        LOCAL_ACTOR,
        book_oct["id"],
        SPLIT_HEADER + "S0,2026-10-03,合成十月甲,测试甲,10.00,\n",
        "111111118888",
    )
    _upload_and_confirm(
        wizard,
        LOCAL_ACTOR,
        book_oct["id"],
        SPLIT_HEADER + "S1,2026-10-04,合成十月乙,测试乙,20.00,\n",
        "222222228888",
    )

    nov_csv = SPLIT_HEADER + "S2,2026-11-03,合成,测试,12.00,\n"
    up_amb = wizard.upload(LOCAL_ACTOR, book_nov["id"], "nov_amb.csv", nov_csv.encode("utf-8"))

    # 1) 歧义掩码 ****8888 必须在预览阶段即被拒绝，绝不能写入防重键或允许确认
    with pytest.raises(AccountingError) as amb_err:
        wizard.preview(
            LOCAL_ACTOR,
            book_nov["id"],
            PreviewRequest(
                file_id=up_amb["file_id"],
                namespace="statement",
                bank_account="****8888",
                mapping=SPLIT_MAPPING,
            ),
        )
    assert amb_err.value.status in (409, 422)

    # 未匹配到任何账户的未知掩码 ****9999 也必须拒绝
    with pytest.raises(AccountingError) as zero_err:
        wizard.preview(
            LOCAL_ACTOR,
            book_nov["id"],
            PreviewRequest(
                file_id=up_amb["file_id"],
                namespace="statement",
                bank_account="****9999",
                mapping=SPLIT_MAPPING,
            ),
        )
    assert zero_err.value.status in (409, 422)

    # 2) 从 profiles 中明确选取第一张卡的 profile_id（不向前端暴露原号）预览并确认
    profs = wizard.profiles(LOCAL_ACTOR, book_nov["id"])["profiles"]
    assert len(profs) == 2
    assert all("111111118888" not in p["bank_account"] for p in profs)
    assert all("222222228888" not in p["bank_account"] for p in profs)

    # 查出第一张卡对应的 profile_id（测试中按保存顺序或库记录定位）
    with service.db.transaction(actor=LOCAL_ACTOR) as conn:
        first_profile_id = conn.execute(
            "SELECT id FROM bank_import_profiles WHERE book_id=? AND bank_account=?",
            (book_oct["id"], "111111118888"),
        ).fetchone()[0]

    _, prev_chosen, res1 = _upload_and_confirm(
        wizard,
        LOCAL_ACTOR,
        book_nov["id"],
        nov_csv,
        "****8888",
        profile_id=first_profile_id,
        remember=False,
    )
    assert res1["imported"] == 1
    assert "111111118888" not in prev_chosen["bank_account"]

    # 3) 再用第一张卡完整号码重导同一份文件：必须全部判重，只保留 1 条来源
    up_full = wizard.upload(LOCAL_ACTOR, book_nov["id"], "nov_full.csv", nov_csv.encode("utf-8"))
    prev_full = wizard.preview(
        LOCAL_ACTOR,
        book_nov["id"],
        PreviewRequest(
            file_id=up_full["file_id"],
            namespace="statement",
            bank_account="111111118888",
            mapping=SPLIT_MAPPING,
        ),
    )
    assert prev_full["new_count"] == 0 and prev_full["duplicate_count"] == 1
    res2 = wizard.confirm(LOCAL_ACTOR, book_nov["id"], prev_full["id"])
    assert res2["imported"] == 0 and res2["duplicates"] == 1
    assert len(service.get_book(LOCAL_ACTOR, book_nov["id"])["sources"]) == 1

    # 4) 同卡同号内容变更（12.00 -> 13.00）必须判 conflict 报错，不吞掉更正
    conflict_csv = SPLIT_HEADER + "S2,2026-11-03,合成,测试,13.00,\n"
    up_conf = wizard.upload(
        LOCAL_ACTOR, book_nov["id"], "nov_conf.csv", conflict_csv.encode("utf-8")
    )
    prev_conf = wizard.preview(
        LOCAL_ACTOR,
        book_nov["id"],
        PreviewRequest(
            file_id=up_conf["file_id"],
            namespace="statement",
            bank_account="111111118888",
            mapping=SPLIT_MAPPING,
        ),
    )
    assert prev_conf["error_count"] == 1
    assert prev_conf["rows"][0]["status"] == "error"

    # 5) 第二张卡（222222228888）合法使用相同流水号 S2 可以正常导入，共 2 条来源
    _, _, res_card2 = _upload_and_confirm(
        wizard,
        LOCAL_ACTOR,
        book_nov["id"],
        nov_csv,
        "222222228888",
        remember=False,
    )
    assert res_card2["imported"] == 1
    assert len(service.get_book(LOCAL_ACTOR, book_nov["id"])["sources"]) == 2


def test_fix01_b_mapping_authorization_and_purpose_isolation(service, wizard):
    """反例 B：仅有 11 月权限用户不可见 10 月映射；演练与正式隔离；跨企同尾号隔离；预览后撤权不可确认。"""
    directory = DirectoryService(service.db)
    comp_a = directory.create_company(LOCAL_ACTOR, CompanyCreate(name="FIX01授权公司A"))
    comp_b = directory.create_company(LOCAL_ACTOR, CompanyCreate(name="FIX01授权公司B"))

    book_a_oct = service.create_book(
        LOCAL_ACTOR, BookCreate(company_id=comp_a["id"], name="A-10月正式", period="2026-10")
    )
    book_a_nov = service.create_book(
        LOCAL_ACTOR, BookCreate(company_id=comp_a["id"], name="A-11月正式", period="2026-11")
    )
    book_a_practice = service.create_book(
        LOCAL_ACTOR,
        BookCreate(
            company_id=comp_a["id"], name="A-11月演练", period="2026-11", purpose="rehearsal"
        ),
    )
    book_b_oct = service.create_book(
        LOCAL_ACTOR, BookCreate(company_id=comp_b["id"], name="B-10月正式", period="2026-10")
    )

    _upload_and_confirm(
        wizard,
        LOCAL_ACTOR,
        book_a_oct["id"],
        SPLIT_HEADER + "A0,2026-10-05,甲收入,客户甲,100.00,\n",
        "111111118888",
    )
    _upload_and_confirm(
        wizard,
        LOCAL_ACTOR,
        book_a_oct["id"],
        SPLIT_HEADER + "A1,2026-10-06,乙收入,客户乙,200.00,\n",
        "222222228888",
    )
    _upload_and_confirm(
        wizard,
        LOCAL_ACTOR,
        book_b_oct["id"],
        SPLIT_HEADER + "B0,2026-10-05,他企同尾号,客户丙,300.00,\n",
        "333333338888",
    )

    # 1) 仅有 A-11月正式编辑权的用户，直接访问 10 月应被拒，且查 11 月 profiles 必须返回 0 条
    nov_user = _user(directory, f"fix01-nov-{uuid4().hex[:6]}")
    directory.grant_firm_member(LOCAL_ACTOR, FirmMemberGrant(email=nov_user.email, role="operator"))
    directory.grant_book_member(
        LOCAL_ACTOR, book_a_nov["id"], nov_user.user_id, BookMemberGrant(role="editor")
    )
    nov_actor = Actor(nov_user.user_id, LOCAL_ACTOR.firm_id)

    with pytest.raises(AccountingError) as oct_denied:
        wizard.profiles(nov_actor, book_a_oct["id"])
    assert oct_denied.value.status in (403, 404)

    nov_profiles = wizard.profiles(nov_actor, book_a_nov["id"])["profiles"]
    assert nov_profiles == []

    # 仅有 11 月权限用户即使知道 10 月 profile_id，也不得越权复用
    with service.db.transaction(actor=LOCAL_ACTOR) as conn:
        oct_prof_id = conn.execute(
            "SELECT id FROM bank_import_profiles WHERE book_id=? LIMIT 1", (book_a_oct["id"],)
        ).fetchone()[0]
    up_nov = wizard.upload(
        nov_actor,
        book_a_nov["id"],
        "nov.csv",
        (SPLIT_HEADER + "N1,2026-11-05,测试,客户,50.00,\n").encode("utf-8"),
    )
    with pytest.raises(AccountingError) as prof_denied:
        wizard.preview(
            nov_actor,
            book_a_nov["id"],
            PreviewRequest(
                file_id=up_nov["file_id"],
                namespace="statement",
                bank_account="****8888",
                mapping=SPLIT_MAPPING,
                profile_id=oct_prof_id,
            ),
        )
    assert prof_denied.value.status in (403, 404, 409)

    # 2) 演练账套不可见正式账套的映射
    practice_profiles = wizard.profiles(LOCAL_ACTOR, book_a_practice["id"])["profiles"]
    assert practice_profiles == []

    # 3) 预览后撤销 10 月账套权限再尝试确认复用 10 月 profile_id 的预览，必须拒绝
    both_user = _user(directory, f"fix01-both-{uuid4().hex[:6]}")
    directory.grant_firm_member(
        LOCAL_ACTOR, FirmMemberGrant(email=both_user.email, role="operator")
    )
    directory.grant_book_member(
        LOCAL_ACTOR, book_a_oct["id"], both_user.user_id, BookMemberGrant(role="viewer")
    )
    directory.grant_book_member(
        LOCAL_ACTOR, book_a_nov["id"], both_user.user_id, BookMemberGrant(role="editor")
    )
    both_actor = Actor(both_user.user_id, LOCAL_ACTOR.firm_id)
    assert len(wizard.profiles(both_actor, book_a_nov["id"])["profiles"]) == 2

    up_both = wizard.upload(
        both_actor,
        book_a_nov["id"],
        "both.csv",
        (SPLIT_HEADER + "N2,2026-11-06,撤权前预览,客户,60.00,\n").encode("utf-8"),
    )
    prev_both = wizard.preview(
        both_actor,
        book_a_nov["id"],
        PreviewRequest(
            file_id=up_both["file_id"],
            namespace="statement",
            bank_account="****8888",
            mapping=SPLIT_MAPPING,
            profile_id=oct_prof_id,
        ),
    )
    # 撤销 10 月权限后，confirm 时必须拒绝
    directory.revoke_book_member(LOCAL_ACTOR, book_a_oct["id"], both_user.user_id)
    with pytest.raises(AccountingError) as rev_err:
        wizard.confirm(both_actor, book_a_nov["id"], prev_both["id"])
    assert rev_err.value.status in (403, 404, 409)


def test_fix01_legacy_ambiguous_preview_cannot_be_confirmed(service, wizard):
    """历史已保存的含掩码星号旧歧义预览不得绕过确认拦截。"""
    directory = DirectoryService(service.db)
    company = directory.create_company(LOCAL_ACTOR, CompanyCreate(name="FIX01旧预览测试"))
    book = service.create_book(
        LOCAL_ACTOR, BookCreate(company_id=company["id"], name="11月", period="2026-11")
    )
    up = wizard.upload(
        LOCAL_ACTOR,
        book["id"],
        "legacy.csv",
        (SPLIT_HEADER + "L1,2026-11-08,旧预览,客户,88.00,\n").encode("utf-8"),
    )
    prev = wizard.preview(
        LOCAL_ACTOR,
        book["id"],
        PreviewRequest(
            file_id=up["file_id"],
            namespace="statement",
            bank_account="111111118888",
            mapping=SPLIT_MAPPING,
        ),
    )
    # 模拟旧代码曾保存的含掩码 bank_account='****8888' 预览记录（遵守 previews 不可变约束，插入新记录）
    legacy_id = uuid4().hex
    with service.db.transaction(
        write=True, actor=LOCAL_ACTOR, company_id=company["id"], write_scope="company"
    ) as conn:
        row = conn.execute(
            "SELECT * FROM bank_import_previews WHERE id=?", (prev["id"],)
        ).fetchone()
        payload = json.loads(row["payload_json"])
        payload["request"]["bank_account"] = "****8888"
        from app.accounting.service import fingerprint as fp
        from app.import_wizard.service import dumped

        conn.execute(
            "INSERT INTO bank_import_previews(id,book_id,firm_id,company_id,file_id,payload_json,fingerprint,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (
                legacy_id,
                row["book_id"],
                row["firm_id"],
                row["company_id"],
                row["file_id"],
                dumped(payload),
                fp(payload),
                row["created_by"],
                row["created_at"],
            ),
        )
    with pytest.raises(AccountingError) as err:
        wizard.confirm(LOCAL_ACTOR, book["id"], legacy_id)
    assert err.value.status in (409, 422)
