import pytest
from test_business import business  # noqa: F401

from app.accounting.admin_service import AdminService
from app.accounting.domain import AccountingError
from app.accounting.models import FirmMemberGrant


def exercise_sources(db, owner, cid, denied):
    from app.accounting.admin_settings import sources, update_source, SourceChange
    from app.connectors.service import ConnectorService

    service = AdminService(db)

    def read(actor=owner):
        return {item["source"]: item for item in sources(service, actor, cid)["items"]}

    assert set(read()) == {"bank", "business", "oa", "invoice", "workbook"}
    initial = read()["bank"]
    assert initial["position"] == "D" and initial["version"] == 0
    bank = initial["templates"][0]
    mapping = bank["mapping"].copy()
    key = next(iter(mapping))
    mapping[key] = "银行表头"
    cmd = dict(
        mode="mixed",
        frequency="daily",
        position="D",
        template="bank_statement",
        expected_version=0,
        expected_template_version=bank["version"],
        mapping=mapping,
        options={"date_format": "ymd"},
        reason="本月调整银行对账表头",
    )

    def save(actor=owner, source="bank", **changes):
        return update_source(service, actor, cid, source, SourceChange(**{**cmd, **changes}))

    for actor in denied:
        with pytest.raises(AccountingError):
            read(actor)
        with pytest.raises(AccountingError):
            save(actor)
    with pytest.raises(AccountingError):
        save(source="invoice")
    with pytest.raises(AccountingError):
        save(source="workbook", template="workbook")
    with pytest.raises(AccountingError):
        save(mapping={key: "缺少其余字段"})
    assert read()["bank"] == initial
    save()
    current = read()["bank"]
    assert current["mode"] == "mixed" and current["version"] == 1
    assert current["templates"][0]["mapping"] == mapping
    assert current["templates"][0]["version"] == bank["version"] + 1
    assert (
        ConnectorService(db).list_templates(owner, cid, "bank_statement")["templates"][-1][
            "mapping"
        ]
        == mapping
    )
    with pytest.raises(AccountingError):
        save(mode="file")
    with pytest.raises(AccountingError):
        save(expected_version=1, mode="file")
    assert read()["bank"] == current


def exercise_presets(db, owner, cid, second, denied):
    from app.accounting.admin_settings import presets, make_rule, PresetChange
    from app.fsc.caliber import FscCaliberService, CaliberTrialRequest, CaliberDecision

    service = AdminService(db)

    def preview(actor=owner, industry="taxi"):
        return presets(service, actor, cid, "2026-10", industry)

    initial = preview()
    assert len(initial["choices"]) == 5 and len(initial["diff"]) == 7
    assert initial["pending"] >= 0 and initial["current"] is None

    def make(actor=owner, industry="taxi", snapshot=initial["snapshot"]):
        return make_rule(
            service,
            actor,
            cid,
            PresetChange(
                industry=industry,
                period="2026-10",
                snapshot=snapshot,
                reason="按本单位收入业务确定核算口径",
            ),
        )

    for actor in denied:
        with pytest.raises(AccountingError):
            preview(actor)
        with pytest.raises(AccountingError):
            make(actor)
    with pytest.raises(AccountingError):
        make(industry="property")
    result = make()
    rid = result["id"]
    rules = FscCaliberService(db)
    assert preview()["current"] is None and result["status"] == "draft"
    with pytest.raises(AccountingError):
        make()
    with pytest.raises(AccountingError):
        rules.activate(second, rid)
    sample = dict(
        business_key={"单据号": "BH-1"},
        authority_source=result["authority_source"],
        amount_cents=100,
        preparer="甲",
        reviewer="乙",
        evidence=result["evidence_required"],
    )
    with pytest.raises(AccountingError):
        rules.trial(denied[0], rid, CaliberTrialRequest(samples=[sample]))
    rules.trial(owner, rid, CaliberTrialRequest(samples=[{}]))
    with pytest.raises(AccountingError):
        rules.confirm(second, rid)
    rules.trial(owner, rid, CaliberTrialRequest(samples=[sample]))
    with pytest.raises(AccountingError):
        rules.confirm(owner, rid)

    def decision(actor=second, kind="taxi"):
        return CaliberDecision(expected_snapshot=preview(actor, kind)["snapshot"])

    stale = decision()
    rules.trial(owner, rid, CaliberTrialRequest(samples=[dict(sample, amount_cents=101)]))
    with pytest.raises(AccountingError, match="影响范围"):
        rules.confirm(second, rid, stale)
    with pytest.raises(AccountingError):
        rules.confirm(second, rid)
    with pytest.raises(AccountingError, match="自审"):
        rules.confirm(owner, rid, decision(owner))
    rules.confirm(second, rid, decision())
    rules.activate(second, rid, decision())
    assert preview()["current"]["id"] == rid
    assert preview()["diff"] == []
    assert preview(industry="property")["diff"]
    with pytest.raises(AccountingError):
        rules.deactivate(owner, rid)
    stop = make(industry="stop", snapshot=preview(industry="stop")["snapshot"])
    rules.trial(
        owner,
        stop["id"],
        CaliberTrialRequest(
            samples=[
                dict(
                    sample,
                    authority_source=stop["authority_source"],
                    evidence=stop["evidence_required"],
                )
            ]
        ),
    )
    rules.confirm(second, stop["id"], decision(kind="stop"))
    rules.activate(second, stop["id"], decision(kind="stop"))
    assert preview()["current"] is None
    assert rules.get(owner, rid)["rule"]["status"] == "inactive"


def test_template_versions_do_not_cross_companies(business):
    c = business
    exercise_sources(
        c.db, c.manager, c.company["id"], [c.actors["company_admin"], c.actors["employee"]]
    )
    from app.accounting.admin_settings import sources

    assert all(
        s["version"] == 0 for s in sources(AdminService(c.db), c.manager, c.other["id"])["items"]
    )


def test_apply_only_after_trial_and_independent_approval(business):
    c = business
    c.directory.grant_firm_member(
        c.manager, FirmMemberGrant(email="accountant@example.test", role="admin")
    )
    exercise_presets(
        c.db, c.manager, c.company["id"], c.actors["accountant"], [c.actors["company_admin"]]
    )
