import pytest
from app.accounting.domain import AccountingError
from app.opening.models import AccountRevision, MappingCreate
from app.opening.service import OpeningService
from app.posting.models import OpeningBind
from app.posting.service import PostingService
from policy_fixtures import independent_manager
from test_business import business  # noqa: F401
from test_opening_service import account, ledger_of
from test_posting_service import frozen_opening


def test_parent_cannot_be_relabelled_as_leaf(business):
    svc = OpeningService(business.db)
    ledger = ledger_of(business, business.book["id"])
    parent = account(svc, business.manager, ledger)
    account(svc, business.manager, ledger, "1002001", "基本户", parent_account_id=parent["id"])
    with pytest.raises(AccountingError, match="下级"):
        svc.revise_account(
            business.manager,
            parent["id"],
            AccountRevision(
                ledger_id=ledger,
                code="1002",
                name="银行存款",
                effective_from="2026-10",
                expected_version=2,
                is_leaf=True,
                reason="不应改成末级",
            ),
        )


def test_expired_parent_and_invalid_dates(business):
    svc = OpeningService(business.db)
    ledger = ledger_of(business, business.book["id"])
    parent = account(svc, business.manager, ledger)
    from app.opening.models import AccountCreate

    for start, end in [("2027-01", None), ("2026-09", "2026-05")]:
        with pytest.raises(AccountingError):
            svc.create_account(
                business.manager,
                AccountCreate(
                    ledger_id=ledger,
                    code="1002001",
                    name="一般户",
                    parent_account_id=parent["id"],
                    effective_from=start,
                    effective_to=end,
                    reason="校验有效期",
                ),
            )


def test_outdated_account_mapping_not_installed(business):
    svc = OpeningService(business.db)
    ledger = ledger_of(business, business.book["id"])
    row = account(svc, business.manager, ledger)
    svc.revise_account(
        business.manager,
        row["id"],
        AccountRevision(
            ledger_id=ledger,
            code="1002",
            name="银行存款新版",
            effective_from="2026-10",
            expected_version=1,
            reason="更新正式科目",
        ),
    )
    with pytest.raises(AccountingError, match="版本"):
        svc.create_mapping(
            business.manager,
            MappingCreate(
                book_id=business.book["id"],
                book_account_code="1002",
                account_id=row["id"],
                account_version=1,
                reason="旧版本不可选",
            ),
        )


def options(**overrides):
    from app.opening.foundation import SetupDraft

    return SetupDraft(
        **dict(
            dict(
                expected_version=0,
                source="local",
                reason="试点准备开户",
                words={"记": "记", "收": "记", "付": "记", "转": "转"},
            ),
            **overrides,
        )
    )


def test_incomplete_ledger_cannot_activate(business):
    from app.opening.foundation import Foundation, Decision

    s = Foundation(OpeningService(business.db))
    b = business.book["id"]
    other = independent_manager(business.db, business.manager)
    draft = s.save(business.manager, b, options())
    assert draft["status"] == "pending" and draft["blockers"]
    with pytest.raises(AccountingError, match="核算政策"):
        s.approve(other, b, Decision(expected_version=1, reason="仍有阻断项"))
    with pytest.raises(AccountingError, match="版本"):
        s.save(business.manager, b, options())


def check_external_id(case, second):
    from app.opening.foundation import Foundation

    svc = Foundation(OpeningService(case.db))
    svc.save(case.manager, case.book["id"], options(source="external", external_id="TPlus-001"))
    with pytest.raises(AccountingError, match="编号"):
        svc.save(case.manager, second["id"], options(source="external", external_id="tplus-001"))
    svc.save(case.manager, case.book["id"], options(expected_version=1))
    assert (
        svc.save(case.manager, second["id"], options(source="external", external_id="TPlus-001"))[
            "status"
        ]
        == "pending"
    )


def test_no_duplicate_external_id_even_when_pending(business):
    check_external_id(business, business.other_book)


def test_setup_rejects_invalid_formats():
    from pydantic import ValidationError

    for payload in [
        dict(source="external"),
        dict(words={"记": "付"}),
        dict(words={"记": "记", "收": "记", "付": "记", "转": "新"}),
        dict(levels="4-0-2"),
        dict(currency="USD"),
        dict(unit_decimals=11),
    ]:
        with pytest.raises(ValidationError):
            options(**payload)


def check_activation(case):
    from app.opening.foundation import Foundation, Decision, active_config

    b = case.book["id"]
    ctx = frozen_opening(case)
    PostingService(case.db).bind_opening(
        case.manager,
        OpeningBind(book_id=b, package_version_id=ctx["version_id"], reason="绑定开账期初"),
    )
    s = Foundation(OpeningService(case.db))
    other = independent_manager(case.db, case.manager)
    draft = s.save(case.manager, b, options())
    assert not draft["blockers"], draft["blockers"]
    decision = Decision(expected_version=1, reason="复核申请与映射")
    with pytest.raises(AccountingError, match="本人|独立"):
        s.approve(case.manager, b, decision)
    with case.db.transaction(actor=case.manager) as conn:
        with pytest.raises(AccountingError, match="核准"):
            active_config(conn, case.book)
    result = s.approve(other, b, decision)
    assert result["status"] == "active" and result["approved_by"] == other.user_id
    with case.db.transaction(actor=case.manager) as conn:
        assert active_config(conn, case.book)["words"]["收"] == "记"
    with pytest.raises(AccountingError):
        s.approve(other, b, decision)
    return s, ctx


def test_independent_activation(business):
    svc, ctx = check_activation(business)
    from test_posting_service import approved_draft
    from app.posting.models import PostDraft
    from app.tplus.service import TplusService

    d = approved_draft(business)
    b = business.book["id"]
    posting = PostingService(business.db)
    req = PostDraft(
        command_key="t123-activated",
        expected_version=d["version"],
        voucher_date="2026-10-15",
        voucher_type="收",
    )
    first = posting.post_draft(business.manager, b, d["id"], req)
    assert first["voucher"]["voucher_type"] == "收"
    with business.db.transaction(actor=business.manager) as conn:
        generated = TplusService._generate_vouchers(
            conn, posting.accounting.access.book(conn, business.manager, b)
        )
        assert generated["items"][0]["payload"]["external_word"] == "记"
        assert ",记,1," in generated["content_text"]
    impact = svc.overview(business.manager, b)["impact"][ctx["bank"]["id"]]
    assert impact == {"opening_cents": 1000000, "drafts": 1, "vouchers": 1}


def test_mapping_blocks_summary_accounts_after_setup_started(business):
    from app.opening.foundation import Foundation

    svc = OpeningService(business.db)
    ledger = ledger_of(business, business.book["id"])
    parent = account(svc, business.manager, ledger)
    account(svc, business.manager, ledger, "100201", "基本户", parent_account_id=parent["id"])
    Foundation(svc).save(business.manager, business.book["id"], options())
    with pytest.raises(AccountingError, match="末级"):
        svc.create_mapping(
            business.manager,
            MappingCreate(
                book_id=business.book["id"],
                book_account_code="1002",
                account_id=parent["id"],
                account_version=2,
                reason="汇总科目不能选",
            ),
        )


def test_bound_invalid_auxiliary_blocks_approval(business):
    from app.opening.foundation import Foundation, Decision
    from app.opening.models import OpeningLineInput
    from unittest.mock import patch

    original = OpeningLineInput.__init__

    def add_aux(self, **kw):
        original(self, **kw)
        self.auxiliary_values = {"project": "invalid-archive"}

    with patch.object(OpeningLineInput, "__init__", add_aux):
        ctx = frozen_opening(business)
    b = business.book["id"]
    PostingService(business.db).bind_opening(
        business.manager,
        OpeningBind(book_id=b, package_version_id=ctx["version_id"], reason="绑定历史期初"),
    )
    svc = Foundation(OpeningService(business.db))
    svc.save(business.manager, b, options())
    with pytest.raises(AccountingError, match="辅助"):
        svc.approve(
            independent_manager(business.db, business.manager),
            b,
            Decision(expected_version=1, reason="期初档案缺失"),
        )


def test_mapping_change_before_approval_fails(business):
    from app.opening.foundation import Foundation, Decision

    b = business.book["id"]
    svc = OpeningService(business.db)
    s = Foundation(svc)
    ctx = frozen_opening(business)
    PostingService(business.db).bind_opening(
        business.manager,
        OpeningBind(book_id=b, package_version_id=ctx["version_id"], reason="绑定开账期初"),
    )
    other = independent_manager(business.db, business.manager)
    s.save(business.manager, b, options())
    svc.create_mapping(
        business.manager,
        MappingCreate(
            book_id=b,
            book_account_code="1002",
            account_id=ctx["payable"]["id"],
            account_version=1,
            reason="更换正式映射",
        ),
    )
    with pytest.raises(AccountingError, match="变化"):
        s.approve(other, b, Decision(expected_version=1, reason="过时映射不可通过"))


def test_unauthorized_archive_and_posting(business):
    from app.opening.foundation import check_aux, Foundation
    from app.ledgers.service import LedgersService
    from app.ledgers.models import EntityCreate

    ledgers = LedgersService(business.db)
    key = ledgers.create_entity(
        business.manager,
        business.other_book["id"],
        EntityCreate(kind="project", code="P01", name="同名项目"),
    )
    data = Foundation(OpeningService(business.db)).overview(business.manager, business.book["id"])
    assert key["id"] not in {r["id"] for r in data["archives"]}
    with business.db.transaction(actor=business.manager) as conn:
        with pytest.raises(AccountingError, match="辅助"):
            check_aux(
                conn, {**business.book, "firm_id": business.manager.firm_id}, {"project": key["id"]}
            )
