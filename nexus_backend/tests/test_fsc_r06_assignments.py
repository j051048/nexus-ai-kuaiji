"""Only live operators may accept an inspection. Its source drives resolution."""

from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.accounting.directory import DirectoryService
from app.accounting.domain import AccountingError, Actor
from app.accounting.models import CompanyMemberGrant
from app.accounting.service import AccountingService
from app.business.service import BusinessService
from app.business.storage import AttachmentStore
from app.exception_pool.inspections import inspect_one, inspections
from app.exception_pool.models import PoolAssign, PoolClaim, PoolResolve, PoolStart
from app.exception_pool.service import ExceptionPoolService
from app.fsc.imports import FscImportService
from test_business import business  # noqa: F401
from test_sheet_voucher_flow import team
from test_soe_auto_inspection import MEDIA, check, freeze, register, workspace


def example(db, worker, owner, bid, tmp_path, monkeypatch):
    freeze(monkeypatch)
    ledger = AccountingService(db)
    people = team(db, owner, bid)
    with db.transaction(actor=owner) as conn:
        cid = ledger.access.book(conn, owner, bid)["company_id"]
    directory = DirectoryService(db)
    uid = uuid4().hex
    email = uid + "@example.test"
    directory.register_identity(
        SimpleNamespace(user_id=uid, display_name="模拟企业员工", email=email)
    )
    directory.grant_company_member(owner, cid, CompanyMemberGrant(email=email, role="employee"))
    service = FscImportService(db, storage=AttachmentStore(tmp_path))
    saved = register(
        service, people["D"], bid, "media_schedule", MEDIA.replace("100.00,10.00", "100.00,40.00")
    )
    assert inspect_one(worker, book_id=bid)
    report = inspections(db, people["B"], bid)
    (issue,) = check(report)["pool_ids"]
    (pending,) = check(report, "sheetconfirm")["pool_ids"]
    return SimpleNamespace(
        db=db,
        worker=worker,
        owner=owner,
        directory=directory,
        bid=bid,
        cid=cid,
        service=service,
        saved=saved,
        pool=ExceptionPoolService(db),
        issue=issue,
        pending=pending,
        employee=Actor(uid, owner.firm_id),
        desk=workspace(SimpleNamespace(db=db, ledger=ledger, service=BusinessService(db))),
        **people,
    )


def scoped(x):
    with pytest.raises(AccountingError):
        x.pool.get(x.employee, x.issue)
    for wrong in (x.employee, x.D, x.A, x.C):
        with pytest.raises(AccountingError) as error:
            x.pool.assign(x.E, x.issue, PoolAssign(expected_version=1, assignee_id=wrong.user_id))
        assert error.value.status == 422
    with pytest.raises(AccountingError):
        x.pool.claim(x.D, x.issue, PoolClaim(expected_version=1))
    with pytest.raises(AccountingError):
        x.pool.start(x.C, x.issue, PoolStart(expected_version=1))
    assert x.pool.get(x.E, x.issue)["version"] == 1
    for item, yes, no in ((x.issue, x.B, x.E), (x.pending, x.E, x.B)):
        people = x.pool.assignees(x.E, x.cid, item_id=item)["assignees"]
        ids = {p["user_id"] for p in people}
        assert yes.user_id in ids
        assert not ids.intersection(
            [no.user_id, x.D.user_id, x.C.user_id, x.A.user_id, x.employee.user_id]
        )
    with pytest.raises(AccountingError):
        x.pool.assignees(x.employee, x.cid, item_id=x.issue)


def takeover(x):
    alt = team(x.db, x.owner, x.bid)["B"]

    def tasks(actor, projection):
        return {
            task["ref"]
            for task in x.desk.list(
                actor,
                perspective="accountant",
                book_id=x.bid,
                period="2026-10",
                use_projection=projection,
            )["tasks"]
            if task["kind"] == "inspection"
        }

    x.pool.assign(x.E, x.issue, PoolAssign(expected_version=1, assignee_id=x.B.user_id))
    x.pool.claim(x.B, x.issue, PoolClaim(expected_version=2))
    x.pool.start(x.B, x.issue, PoolStart(expected_version=3))
    assert x.issue not in tasks(alt, True)
    assert not x.pool.get(alt, x.issue)["permissions"]["can_claim"]
    x.directory.revoke_book_member(x.owner, x.bid, x.B.user_id)
    with pytest.raises(AccountingError):
        x.pool.get(x.B, x.issue)
    for projection in (True, False):
        assert x.issue in tasks(alt, projection)
    assert x.pool.get(alt, x.issue)["permissions"]["can_claim"]
    taken = x.pool.claim(alt, x.issue, PoolClaim(expected_version=4))
    assert taken["assignee_id"] == alt.user_id and taken["version"] == 5
    assert taken["events"][-1]["action"] == "claimed"
    assert taken["events"][-1]["payload"]["previous_assignee_id"] == x.B.user_id
    assert x.issue in tasks(alt, True)


def source_driven(x):
    def resolve(item, version=1):
        return x.pool.resolve(
            x.E,
            item,
            PoolResolve(
                expected_version=version, resolution_code="fixed", resolution_note="人工已核对"
            ),
        )

    def assert_pending(item, code):
        with pytest.raises(AccountingError, match="原表") as error:
            resolve(item)
        assert error.value.status == 409
        detail = x.pool.get(x.E, item)
        assert not detail["permissions"]["can_resolve"]
        assert not detail["permissions"]["can_merge"]
        refresh = inspections(x.db, x.B, x.bid, refresh=True)
        assert item in check(refresh, code)["pool_ids"]

    assert_pending(x.pending, "sheetconfirm")
    x.service.confirm(x.E, x.saved["id"], 1)
    assert inspect_one(x.worker, book_id=x.bid)
    assert x.pool.get(x.E, x.pending)["status"] == "resolved"
    (prepare,) = check(inspections(x.db, x.B, x.bid), "sheetprepare")["pool_ids"]
    assert_pending(prepare, "sheetprepare")
    assert x.B.user_id in {
        a["user_id"] for a in x.pool.assignees(x.E, x.cid, item_id=prepare)["assignees"]
    }
    current = x.pool.get(x.E, x.issue)["version"]
    if current != 1:
        assert current == 5
        with pytest.raises(AccountingError, match="刷新"):
            resolve(x.issue)
    assert resolve(x.issue, current)["status"] == "resolved"


def revision(x):
    args = x.D, x.bid, "media_schedule", "更正.csv", "text/csv", MEDIA.encode()
    opts = dict(replace_id=x.saved["id"], reason="更正成本归属")
    token = x.service.original_sheet(*args, **opts)["fingerprint"]
    corrected = x.service.original_sheet(*args, token, **opts)["registration"]
    assert inspect_one(x.worker, book_id=x.bid)
    (current,) = check(inspections(x.db, x.B, x.bid), "sheetconfirm")["pool_ids"]
    assert current != x.pending
    assert x.pool.get(x.E, current)["traces"][0]["sheet"]["id"] == corrected["id"]
    old = x.pool.get(x.E, x.pending)
    assert old["status"] == "resolved" and "更正" in old["resolution_note"]
    assert x.pool.get(x.E, current)["status"] == "open"
    with pytest.raises(AccountingError, match="原表"):
        x.pool.resolve(
            x.E,
            current,
            PoolResolve(expected_version=1, resolution_code="fixed", resolution_note="仍未核对"),
        )


@pytest.mark.parametrize("exercise", [scoped, takeover, source_driven, revision])
def test_inspection_permissions(business, tmp_path, monkeypatch, exercise):
    x = example(
        business.db, business.db, business.manager, business.book["id"], tmp_path, monkeypatch
    )
    exercise(x)
