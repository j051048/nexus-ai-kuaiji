"""Cross-company candidates are inert until reviewed by another accountant."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from app.accounting.admin_service import AdminService
from app.accounting.catalog import CatalogService
from app.accounting.catalog_models import AccountUpdate, TemplateDefinition, TemplateUpdate
from app.accounting.domain import AccountingError
from app.onboarding.models import CopyCatalogTemplates
from app.onboarding.service import OnboardingService
from test_business import business  # noqa: F401


def setup(db, owner, source, target, src, dst):
    catalog = CatalogService(db)
    service = OnboardingService(db, AdminService(db), None, None, None, catalog)
    template = TemplateDefinition(
        name="秘密客户名称和结算说明",
        business_type="reimbursement",
        direction="expense",
        category="travel",
        payment_status="paid",
        lines=[
            dict(account_code="6602.03", side="debit"),
            dict(account_code="1002", side="credit"),
        ],
    )
    catalog.save_template(owner, src, template)

    def preview():
        return service.preview(owner, target, "2026-10", source)["resources"]

    def copy(snapshot):
        return service.copy_catalog_templates(
            owner,
            CopyCatalogTemplates(
                source_company_id=source,
                target_company_id=target,
                period="2026-10",
                preview_digest=snapshot["preview_digest"],
                reason="跨单位复用规则",
            ),
        )

    return catalog, template, preview, copy


def change(catalog, owner, dst, **updates):
    account = next(x for x in catalog.get(owner, dst)["accounts"] if x["code"] == "6602.03")
    version = account.pop("version")
    catalog.update_account(
        owner,
        dst,
        account["code"],
        AccountUpdate(**{**account, **updates}, expected_version=version),
    )


def fixture(c):
    return setup(c.db, c.manager, c.other["id"], c.company["id"], c.other_book["id"], c.book["id"])


def test_preview_and_apply_reject_auxiliary_mismatch(business):
    c = business
    catalog, template, preview, copy = fixture(c)
    before = preview()
    change(catalog, c.manager, c.book["id"], auxiliary_requirements=["project"])
    with pytest.raises(AccountingError) as stale:
        copy(before)
    assert stale.value.status == 409
    current = preview()
    assert template.name not in str(current)
    assert "辅助核算" in str(current["differences"])
    assert not current["can_copy"]
    with pytest.raises(AccountingError, match="辅助核算"):
        copy(current)
    assert not catalog.get(c.manager, c.book["id"])["templates"]


def test_pending_copy_cannot_be_enabled_as_another_template(business):
    c = business
    catalog, template, preview, copy = fixture(c)
    copy(preview())
    with pytest.raises(AccountingError, match="独立审核"):
        catalog.save_template(c.manager, c.book["id"], template)


def test_old_retry_does_not_revive_a_returned_candidate(business):
    c = business
    catalog, _, preview, copy = fixture(c)
    stamp = preview()
    copy(stamp)
    candidate = catalog.get(c.manager, c.book["id"])["templates"][0]
    decide(catalog, c.actors["accountant"], c.book["id"], candidate, False)
    with pytest.raises(AccountingError, match="变化"):
        copy(stamp)
    assert copy(preview())["copied"] == 1


def test_stops_overlapping_rule_even_on_same_priority_other_predicate(business):
    c = business
    catalog, template, preview, copy = fixture(c)
    catalog.save_template(
        c.manager,
        c.other_book["id"],
        template.model_copy(update={"category": "office", "payment_status": None}),
    )
    catalog.save_template(
        c.manager,
        c.book["id"],
        template.model_copy(update={"category": None, "payment_status": "unpaid"}),
    )
    with pytest.raises(AccountingError, match="同优先级"):
        copy(preview())
    assert len(catalog.get(c.manager, c.book["id"])["templates"]) == 1


def test_no_bypass_by_editing_or_renaming_candidate(business):
    c = business
    catalog, template, preview, copy = fixture(c)
    copy(preview())
    dst = c.book["id"]
    candidate = catalog.get(c.manager, dst)["templates"][0]
    with pytest.raises(AccountingError, match="独立审核"):
        catalog.save_template(
            c.manager,
            dst,
            TemplateUpdate(**template.model_dump(), expected_version=1),
            candidate["id"],
        )
    assert not catalog.get(c.manager, dst)["templates"][0]["active"]


def decide(catalog, actor, dst, candidate, approve=True):
    from app.accounting.template_reuse import decide_copy, CopyDecision

    return decide_copy(
        catalog,
        actor,
        dst,
        candidate["id"],
        CopyDecision(
            approve=approve,
            expected_version=candidate["version"],
            reason="逐项核对目标账套的科目和辅助要求",
        ),
    )


def exercise(db, owner, reviewer, denied, source, target, src, dst, *, race=False):
    catalog, template, preview, copy = setup(db, owner, source, target, src, dst)
    before = preview()
    assert template.name not in str(before)
    assert copy(before)["copied"] == 1
    assert copy(before)["skipped"] == 1
    own = catalog.get(owner, dst)["templates"][0]
    assert not own["copy_review"]["can_review"]
    copied = catalog.get(reviewer, dst)["templates"][0]
    assert copied["copy_review"]["can_review"]
    assert copied["copy_review"]["status"] == "pending"
    assert not copied["active"]
    assert template.name not in str(copied) and src not in str(copied)
    for actor in (owner, denied):
        with pytest.raises(AccountingError) as error:
            decide(catalog, actor, dst, copied)
        assert error.value.status in (403, 404)
    if race:
        barrier = Barrier(2)

        def review(_):
            barrier.wait(10)
            try:
                decide(catalog, reviewer, dst, copied)
                return 200
            except AccountingError as exc:
                return exc.status

        with ThreadPoolExecutor(2) as pool:
            assert sorted(pool.map(review, range(2))) == [200, 409]
    else:
        decide(catalog, reviewer, dst, copied)
    with pytest.raises(AccountingError) as repeat:
        decide(catalog, reviewer, dst, copied)
    assert repeat.value.status == 409
    activated = catalog.get(owner, dst)["templates"]
    assert len(activated) == 1 and activated[0]["active"] and activated[0]["version"] == 2
    assert activated[0]["lines"] == template.model_dump()["lines"]
    assert not catalog.get(owner, src)["templates"][0].get("copy_review")
    with db.transaction(actor=reviewer) as conn:
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM audit_events WHERE book_id=? AND action='catalog.copy.approve' AND user_id=?",
                (dst, reviewer.user_id),
            ).fetchone()[0]
            == 1
        )
    assert not preview()["can_copy"]


def test_other_reviewer_may_activate_target_only(business):
    c = business
    exercise(
        c.db,
        c.manager,
        c.actors["accountant"],
        c.actors["finance"],
        c.other["id"],
        c.company["id"],
        c.other_book["id"],
        c.book["id"],
    )


def test_stale_candidate_is_returned_then_replaced(business):
    c = business
    catalog, template, preview, copy = fixture(c)
    copy(preview())
    dst = c.book["id"]
    candidate = catalog.get(c.manager, dst)["templates"][0]
    change(catalog, c.manager, dst, auxiliary_requirements=["project"])
    with pytest.raises(AccountingError, match="科目"):
        decide(catalog, c.actors["accountant"], dst, candidate)
    decide(catalog, c.actors["accountant"], dst, candidate, False)
    returned = catalog.get(c.manager, dst)["templates"][0]
    assert not returned["active"] and returned["copy_review"]["status"] == "rejected"
    change(catalog, c.manager, dst, auxiliary_requirements=[])
    assert copy(preview())["copied"] == 1


def test_explicit_choice_for_multiple_books_and_no_rehearsal_mix(business):
    from app.accounting.models import BookCreate

    c = business
    catalog, template, preview, copy = fixture(c)
    original = preview()
    alt = c.ledger.create_book(
        c.manager, BookCreate(company_id=c.company["id"], period="2026-10", name="另一套财务账")
    )
    with pytest.raises(AccountingError):
        copy(original)
    service = OnboardingService(c.db, AdminService(c.db), None, None, None, catalog)
    options = preview()
    assert not options["can_copy"] and len(options["target_books"]) == 2

    def choose(book_id):
        return service.preview(
            c.manager, c.company["id"], "2026-10", c.other["id"], target_book_id=book_id
        )["resources"]

    rehearsal = c.ledger.create_book(
        c.manager,
        BookCreate(
            company_id=c.company["id"], period="2026-10", name="演练账", purpose="rehearsal"
        ),
    )
    mismatch = choose(rehearsal["id"])
    assert not mismatch["can_copy"]
    assert "演练" in str(mismatch)
    with pytest.raises(AccountingError):
        choose(c.other_book["id"])
    selected = choose(alt["id"])
    assert selected["can_copy"]
    service.copy_catalog_templates(
        c.manager,
        CopyCatalogTemplates(
            source_company_id=c.other["id"],
            target_company_id=c.company["id"],
            period="2026-10",
            target_book_id=alt["id"],
            preview_digest=selected["preview_digest"],
            reason="只复制指定账套",
        ),
    )
    assert len(catalog.get(c.manager, alt["id"])["templates"]) == 1
    assert catalog.get(c.manager, c.book["id"])["templates"] == []


def test_formal_non_leaf_mapping_blocks_template_copy(business):
    from test_t02_formal_picker import verify_formal_picker

    catalog, template, preview, copy = fixture(business)
    verify_formal_picker(business)
    with pytest.raises(AccountingError, match="末级"):
        copy(preview())
