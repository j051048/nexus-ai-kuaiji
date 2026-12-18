from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest
from app.accounting.database import Database
from app.accounting.domain import AccountingError
from test_opt16_five_entity_replication import (
    _build_world,
    OnboardingService,
    AdminService,
    LedgersService,
    CatalogService,
    TemplateDefinition,
    TemplateLine,
    EntityCreate,
    CopyCatalogTemplates,
)


def exercise(db, race=False):
    world = _build_world(db, uuid4().hex[:8])
    owner = world["actors"]["E"]
    src, target = [world["books"][k]["2026-12"]["id"] for k in (0, 1)]
    a, b = [c["id"] for c in world["companies"][:2]]
    catalog = CatalogService(db)
    ledger = LedgersService(db)
    service = OnboardingService(db, AdminService(db), world["accounting"], ledger, None, catalog)
    ledger.create_entity(
        owner, src, EntityCreate(kind="bank_account", code="PRIVATE", name="不得迁移")
    )
    template = TemplateDefinition(
        name="禁止携带源单位名称与备注",
        business_type="reimbursement",
        direction="expense",
        lines=[
            TemplateLine(account_code="6602.03", side="debit"),
            TemplateLine(account_code="1002", side="credit"),
        ],
    )
    catalog.save_template(owner, src, template)
    body = dict(source_company_id=a, target_company_id=b, period="2026-12", reason="只复制结构")

    def preview():
        return service.preview(owner, b, "2026-12", a)["resources"]

    def request():
        return CopyCatalogTemplates(**body, preview_digest=preview()["preview_digest"])

    assert preview()["journal_templates"] == 1
    stale = request()
    catalog.save_template(owner, src, template.model_copy(update={"category": "travel"}))
    with pytest.raises(AccountingError) as error:
        service.copy_catalog_templates(owner, stale)
    assert error.value.status == 409
    req = request()
    with pytest.raises(AccountingError):
        service.copy_catalog_templates(world["actors"]["B"], req)
    with pytest.raises(AccountingError):
        service.copy_catalog_templates(
            owner, req.model_copy(update={"target_company_id": world["companies"][2]["id"]})
        )
    assert not catalog.get(owner, target)["templates"]
    if race:
        barrier = Barrier(2)

        def copy(_):
            barrier.wait(10)
            return service.copy_catalog_templates(owner, req)["copied"]

        with ThreadPoolExecutor(2) as pool:
            assert sorted(pool.map(copy, range(2))) == [0, 2]
    else:
        result = service.copy_catalog_templates(owner, req)
        assert result["copied"] == 2 and result["bank_accounts"] == 0 and not result["service_plan"]
    assert service.copy_catalog_templates(owner, req)["skipped"] == 2
    items = catalog.get(owner, target)["templates"]
    assert len(items) == 2 and all(
        not item["active"] and item["name"].startswith("待核对") for item in items
    )
    assert template.name not in str(items)
    with db.transaction(actor=owner) as conn:
        assert not catalog._templates(conn, target, active_only=True)
        assert not conn.execute(
            "SELECT 1 FROM company_master_entities WHERE company_id=? AND kind='bank_account'", (b,)
        ).fetchone()


def test_only_inactive_anonymous_candidates(tmp_path):
    db = Database(tmp_path / "t10.db")
    try:
        exercise(db)
    finally:
        db.close()
