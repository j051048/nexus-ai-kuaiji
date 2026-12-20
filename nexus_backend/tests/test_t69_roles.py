from test_p1_02_document_vouchers import docs
from app.connectors.income import Income
from app.accounting.duty_roles import DutyRoleService
from app.accounting.admin_staffing import _positions
from test_p1_02_document_vouchers import (
    DirectoryService,
    BookMemberGrant,
    DocumentVoucherRoleService,
)
from app.accounting.access import AccessControl
from app.writeoff.intake import _may_register
from app.accounting.domain import AccountingError


def test_role_checks(docs):
    c = docs
    b = c.book["id"]
    duty = DutyRoleService(c.db)
    actor = c.editor
    directory = DirectoryService(c.db)
    report = {}
    for role in ("viewer", "editor"):
        directory.grant_book_member(c.manager, b, actor.user_id, BookMemberGrant(role=role))
        if role == "viewer":
            duty.grant(
                c.manager, b, actor.user_id, role="accounting_operator", reason="合成核算经办"
            )
            DocumentVoucherRoleService(c.db).grant(
                c.manager, b, actor.user_id, role="voucher_maker", reason="合成核算制单"
            )
        person = next(
            u
            for u in duty.permission_matrix(c.manager, b)["users"]
            if u["user_id"] == actor.user_id
        )
        with c.db.transaction(actor=actor) as conn:
            book = AccessControl().book(conn, actor, b)
            r = dict(
                positions=list(_positions(person)),
                can_prepare=AccessControl.can_prepare(conn, actor, book),
                can_register=_may_register(conn, actor, book),
            )
        try:
            Income(c.db).pending(actor, b)
            r["income"] = "allowed"
        except AccountingError as err:
            r["income"] = str(err)
        report[role] = r
    assert report["viewer"]["positions"] == []
    assert not report["viewer"]["can_prepare"] and not report["viewer"]["can_register"]
    assert report["viewer"]["income"] != "allowed"
    assert report["editor"] == dict(
        positions=["B"], can_prepare=True, can_register=True, income="allowed"
    )
