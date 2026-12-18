from types import SimpleNamespace
from uuid import uuid4
import pytest
from app.accounting.domain import AccountingError
from app.documents.arrears import ArrearsCreate, ArrearsService
from app.documents.attachments import DocumentAttachmentService
from app.documents.models import DocumentSubmit
from app.documents.service import DocumentService
from app.subledger.service import SubledgerService
from app.exception_pool.service import ExceptionPoolService
from test_tax06_fees import business, _masters, _source, _bank, TaxFeeService, POLICY, ROWS  # noqa: F401


def setup_case(c):
    b = c.book["id"]
    _masters(c)
    f = TaxFeeService(c.db)
    batch = f.generate(
        c.manager, b, period="2026-10", source_file_ids=[_source(c, ROWS[:3])["id"]], policy=POLICY
    )
    reviewer = c.actors["accountant"]
    f.review(reviewer, b, batch["id"], expected_version=1, reason="独立复核规费依据")
    fee = next(r for r in f.list_receivables(reviewer, b)["items"] if r["driver_name"] == "张师傅")
    documents = DocumentService(c.db)
    service = ArrearsService(c.db, documents, SubledgerService(c.db), f)
    maker = c.actors["finance"]
    data = ArrearsCreate(
        as_of_date="2026-10-31",
        customer_name="张师傅",
        fee_receivable_ids=[fee["receivable_id"]],
        debit_account_code="1122",
        credit_account_code="2241",
        contract_ref="C1",
    )
    doc = service.create(maker, b, data)
    attachments = DocumentAttachmentService(documents, SimpleNamespace(retain=lambda x: None))

    def attach(key, version):
        aid = uuid4().hex
        attachments.add(
            maker,
            b,
            doc["id"],
            version,
            dict(
                id=aid,
                storage_key=aid,
                filename=key + ".pdf",
                sha256=key * 64,
                media_type="application/pdf",
                size_bytes=100,
            ),
        )
        return aid

    def act(user, action, rev, v=2, **kw):
        from app.documents.fleet import FleetAction

        payload = FleetAction(
            action=action,
            expected_revision=rev,
            expected_version=v,
            note="核对合成车队资料及原件",
            **kw,
        )
        return service.fleet_action(user, b, doc["id"], payload)

    return SimpleNamespace(**locals())


def args(evidence, **over):
    return dict(
        dict(
            kind="termination",
            effective="2026-10-30",
            due="2026-11-05",
            evidence=evidence,
            waiver="10.00",
            deposit="100.00",
            offset="80.00",
            deposit_ref="BZ-001",
            policy_ref="制度第八条",
        ),
        **over,
    )


def policy(x, allow=True):
    from app.fsc.caliber import FscCaliberService
    from test_v2_p0_01_caliber_contract import _activate, _rule_payload, _second_manager

    return _activate(
        FscCaliberService(x.c.db),
        x.c.manager,
        _second_manager(x.c.db, x.c.manager),
        x.c.book["company_id"],
        _rule_payload(
            subject="arrears_settlement",
            authority_source="fleet",
            evidence_required=["original"],
            pending_allowed=["review", "deferred_signature"] if allow else ["review"],
            pending_forbidden=["handoff"] if allow else ["deferred_signature"],
        ),
    )


@pytest.mark.parametrize("forbidden", [False, True])
def test_unsigned_requires_active_permission(business, forbidden):
    x = setup_case(business)
    if forbidden:
        policy(x, False)
    with pytest.raises(AccountingError, match="口径"):
        x.act(x.maker, "request", 0, **args(x.attach("a", 1)))
    assert x.service.detail(x.maker, x.b, x.doc["id"])["fleet"]["revision"] == 0


def run_flow(c):
    x = setup_case(c)
    policy(x)
    m = x.maker
    r = x.reviewer
    first = x.attach("a", 1)
    action = x.act
    with pytest.raises(AccountingError):
        action(m, "request", 0, **args(first, offset="81.00"))
    initial = action(m, "request", 0, **args(first))
    assert initial["state"] == "review" and initial["refund"] == 2000 and initial["due_amount"] == 0
    with pytest.raises(AccountingError):
        action(m, "review", 1)
    with pytest.raises(AccountingError):
        action(r, "review", 0)
    returned = action(r, "return", 1)
    pool = ExceptionPoolService(c.db)
    issue = pool.get(c.manager, returned["issue"])
    assert issue["status"] == "open" and issue["due_at"]
    from app.exception_pool.models import PoolResolve

    with pytest.raises(AccountingError, match="车队"):
        pool.resolve(
            c.manager,
            returned["issue"],
            PoolResolve(
                expected_version=issue["version"],
                resolution_code="fixed",
                resolution_note="仅备注解决",
            ),
        )
    with pytest.raises(AccountingError):
        action(m, "request", 2, **args(first))
    second = x.attach("b", 2)
    assert action(m, "request", 2, 3, **args(second))["revision"] == 3
    assert action(r, "review", 3, 3)["state"] == "leader"
    with pytest.raises(AccountingError):
        action(r, "authorize", 4, 3, allow_deferred=True)
    with pytest.raises(AccountingError):
        action(c.manager, "authorize", 4, 3)
    pending = action(c.manager, "authorize", 4, 3, allow_deferred=True)
    assert pending["state"] == "pending_signature" and pending["overdue"]
    with pytest.raises(AccountingError):
        action(m, "handoff", 5, 3)
    with pytest.raises(AccountingError):
        x.documents.submit(m, x.b, x.doc["id"], DocumentSubmit(expected_version=3))
    sig = x.attach("c", 3)
    with pytest.raises(AccountingError):
        action(m, "sign", 5, 4, evidence=sig, signer="李师傅")
    assert action(m, "sign", 5, 4, evidence=sig, signer="张师傅")["state"] == "recheck"
    assert action(r, "recheck", 6, 4)["state"] == "ready"
    handed = action(m, "handoff", 7, 4)
    assert handed["handoff_id"] and handed["state"] == "handed"
    with pytest.raises(AccountingError):
        action(m, "handoff", 7, 4)
    assert action(m, "receive", 8, 4, receipt="回执-001")["state"] == "received"
    assert pool.get(c.manager, returned["issue"])["status"] == "resolved"
    detail = x.service.detail(m, x.b, x.doc["id"])
    assert (
        detail["fleet"]["revision"] == 9 and detail["status"] == "draft" and not detail["vouchers"]
    )
    with pytest.raises(AccountingError, match="调整"):
        x.documents.submit(m, x.b, x.doc["id"], DocumentSubmit(expected_version=4))
    with pytest.raises(AccountingError):
        x.service.detail(c.actors["employee"], x.b, x.doc["id"])
    with pytest.raises(AccountingError):
        x.service.detail(c.manager, c.other_book["id"], x.doc["id"])
    return x


def test_duplicate_settlement_and_wrong_contract(business):
    x = setup_case(business)
    with pytest.raises(AccountingError, match="合同"):
        x.service.create(x.maker, x.b, x.data.model_copy(update={"contract_ref": "wrong"}))
    with pytest.raises(AccountingError, match="重复"):
        x.service.create(x.maker, x.b, x.data)


def test_fleet_return_and_receipt(business):
    run_flow(business)


def test_stale_and_bad_vehicle(business):
    x = setup_case(business)
    a = x.attach("a", 1)
    with pytest.raises(AccountingError):
        x.act(x.maker, "request", 0, **args(a, kind="swap", replacement="V1"))
    with pytest.raises(AccountingError):
        x.act(x.maker, "request", 0, **args(a, kind="renew", replacement="C1"))
    x.act(x.maker, "request", 0, **args(a, kind="departure", signer="张师傅"))
    x.f.allocate_receivable(
        x.reviewer,
        x.b,
        x.fee["receivable_id"],
        bank_source_id=_bank(business, "income", 100, "fleetpay-001", counterparty="张师傅"),
        amount_cents=100,
        idempotency_key="fleetpay-001",
    )
    with pytest.raises(AccountingError, match="余额"):
        x.act(x.reviewer, "review", 1)


@pytest.mark.parametrize(
    "kind,vehicle,ref,target", [("swap", "V2", "C2", "V2"), ("renew", "V1", "C2", "C2")]
)
def test_replacement_assignment(business, kind, vehicle, ref, target):
    from app.ledgers.models import TransportAssignmentCreate
    from app.ledgers.service import LedgersService

    x = setup_case(business)
    with x.c.db.transaction(actor=x.maker) as conn:
        vid = conn.execute(
            "SELECT id FROM transport_subjects WHERE company_id=? AND external_id=?",
            (x.c.book["company_id"], vehicle),
        ).fetchone()[0]
    LedgersService(x.c.db).create_transport_assignment(
        x.c.manager,
        x.b,
        TransportAssignmentCreate(
            vehicle_id=vid,
            driver_id=x.fee["driver_id"],
            shift="full",
            contract_external_id=ref,
            valid_from="2026-10-04",
            valid_to="2026-10-31",
        ),
    )
    x.act(
        x.maker,
        "request",
        0,
        **args(x.attach("a", 1), kind=kind, replacement=target, signer="张师傅"),
    )
    assert x.act(x.reviewer, "review", 1)["state"] == "leader"
    assert x.act(x.c.manager, "authorize", 2)["state"] == "ready"
    x.act(x.maker, "handoff", 3)
    with pytest.raises(AccountingError):
        x.attach("b", 2)
    assert x.act(x.maker, "receive", 4, receipt="签认003")["state"] == "received"


def test_cancel_returned_case_closes_issue(business):
    from app.documents.models import DocumentCancel

    x = setup_case(business)
    x.act(x.maker, "request", 0, **args(x.attach("a", 1), signer="张师傅"))
    issue = x.act(x.reviewer, "return", 1)["issue"]
    x.documents.cancel(
        x.maker, x.b, x.doc["id"], DocumentCancel(expected_version=2, reason="作业凭证需要更正")
    )
    assert ExceptionPoolService(x.c.db).get(x.maker, issue)["status"] == "resolved"
    assert x.service.detail(x.maker, x.b, x.doc["id"])["fleet"]["state"] == "cancelled"
    # A cancelled, unexecuted proposal must not reserve the deposit forever.
    x.doc.update(x.service.create(x.maker, x.b, x.data))
    assert (
        x.act(x.maker, "request", 0, **args(x.attach("c", 1), signer="张师傅"))["state"] == "review"
    )


def test_normal_signed_submission(business):
    x = setup_case(business)
    x.act(
        x.maker,
        "request",
        0,
        **args(
            x.attach("a", 1),
            kind="regular",
            signer="张师傅",
            waiver="0",
            deposit="0",
            offset="0",
            deposit_ref="",
            policy_ref="",
        ),
    )
    assert x.act(x.reviewer, "review", 1)["state"] == "ready"
    x.act(x.maker, "handoff", 2)
    x.act(x.maker, "receive", 3, receipt="车队-0001")
    submitted = x.documents.submit(x.maker, x.b, x.doc["id"], DocumentSubmit(expected_version=2))
    assert submitted["status"] == "submitted" and not submitted["vouchers"]
