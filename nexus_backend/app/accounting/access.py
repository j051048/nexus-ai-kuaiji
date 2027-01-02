"""Authorization derives from current database membership, never JWT metadata."""

from datetime import datetime, timezone

from .domain import AccountingError, Actor
from .database import PostgresConnection
from .telemetry import tag_authorized_company


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _uses_postgres_clock(conn):
    return isinstance(conn, PostgresConnection) or getattr(conn, "postgres_clock", False) is True


def delegation_window(conn, prefix=""):
    """Use a single time authority in the permission read, without an extra round trip."""
    if _uses_postgres_clock(conn):
        return (
            f"{prefix}starts_at::timestamptz <= statement_timestamp() AND "
            f"{prefix}ends_at::timestamptz > statement_timestamp()",
            (),
        )
    stamp = _now()
    return f"{prefix}starts_at<=? AND {prefix}ends_at>?", (stamp, stamp)


def delegation_time(conn, fallback):
    if _uses_postgres_clock(conn):
        return (
            conn.execute("SELECT clock_timestamp()")
            .fetchone()[0]
            .astimezone(timezone.utc)
            .isoformat()
        )
    return fallback()


FIRM_MANAGERS = {"owner", "admin"}
FIRM_EDITORS = {"owner", "admin", "operator", "reviewer"}
FIRM_REVIEWERS = {"owner", "admin", "reviewer"}
COMPANY_LEDGER_ROLES = {"owner", "admin", "finance"}

# Book-scoped duty roles separate preparation, review and archive work on the
# same ledger. They never replace the base book grant: a duty still requires
# the holder to be able to read the book.
DUTY_MAKERS = {"accounting_operator", "funds_operator", "tax_operator"}
DUTY_REVIEWERS = {"review_supervisor", "independent_reviewer"}
DUTY_ROLES = DUTY_MAKERS | DUTY_REVIEWERS | {"archive_manager"}


class AccessControl:
    @staticmethod
    def require_user(conn, user_id):
        user = conn.execute("SELECT * FROM users WHERE id=? AND active=1", (user_id,)).fetchone()
        if not user:
            raise AccountingError("账号未激活或已停用", 403)
        return user

    def firm_role(self, conn, actor: Actor):
        row = conn.execute(
            "SELECT m.role FROM users u LEFT JOIN memberships m ON m.user_id=u.id AND m.firm_id=? "
            "WHERE u.id=? AND u.active=1",
            (actor.firm_id, actor.user_id),
        ).fetchone()
        if not row:
            raise AccountingError("账号未激活或已停用", 403)
        return row["role"]

    def require_manager(self, conn, actor: Actor):
        if self.firm_role(conn, actor) not in FIRM_MANAGERS:
            raise AccountingError("需要事务所所有者或管理员权限", 403)

    def company_role(self, conn, actor: Actor, company_id):
        row = conn.execute(
            "SELECT m.role FROM company_memberships m JOIN firm_clients fc ON fc.company_id=m.company_id "
            "WHERE m.company_id=? AND m.user_id=? AND fc.firm_id=? AND fc.status='active'",
            (company_id, actor.user_id, actor.firm_id),
        ).fetchone()
        return row["role"] if row else None

    def company(self, conn, actor: Actor, company_id, manage=False):
        # One statement reads current grants and the resource under the same
        # RLS snapshot. There is no process/request authorization cache.
        row = conn.execute(
            "SELECT c.*,m.role AS _access_firm_role,cm.role AS _access_company_role,"
            "EXISTS(SELECT 1 FROM effective_book_access a JOIN books b ON b.id=a.book_id AND b.firm_id=a.firm_id "
            "WHERE b.firm_id=? AND b.company_id=c.id AND a.user_id=u.id) AS _access_assigned "
            "FROM users u LEFT JOIN memberships m ON m.user_id=u.id AND m.firm_id=? "
            "LEFT JOIN firm_clients fc ON fc.company_id=? AND fc.firm_id=? AND fc.status='active' "
            "LEFT JOIN companies c ON c.id=fc.company_id AND c.status='active' "
            "LEFT JOIN company_memberships cm ON cm.company_id=c.id AND cm.user_id=u.id "
            "WHERE u.id=? AND u.active=1",
            (actor.firm_id, actor.firm_id, company_id, actor.firm_id, actor.user_id),
        ).fetchone()
        if not row:
            raise AccountingError("账号未激活或已停用", 403)
        if not row["id"]:
            raise AccountingError("客户企业不存在或无权访问", 404)
        role = row["_access_firm_role"]
        if role not in FIRM_MANAGERS:
            own_role, assigned = row["_access_company_role"], row["_access_assigned"]
            if manage and own_role not in {"owner", "admin"}:
                raise AccountingError("需要企业管理员或事务所管理员权限", 403)
            if not manage and not own_role and not (role and assigned):
                raise AccountingError("客户企业不存在或无权访问", 404)
        tag_authorized_company(company_id)
        return {key: row[key] for key in row.keys() if not key.startswith("_access_")}

    def book(self, conn, actor: Actor, book_id, capability="read", *, allow_delegation=True):
        book = self._access_rows(conn, actor, [book_id]).fetchone()
        return self._evaluate_book(book, capability, allow_delegation)

    def review_books(self, conn, actor, ids=None, *, allow_delegation=True):
        books = self.readable_books(conn, actor, ids, allow_delegation=allow_delegation, tag=False)
        return {key: item for key, item in books.items() if item["permissions"]["review"]}

    def readable_books(self, conn, actor, ids, *, allow_delegation=True, tag=True):
        """Evaluate live grants together before pagination without per-row round trips."""
        if ids is not None and not ids:
            return {}
        result = {}
        for row in self._access_rows(conn, actor, ids).fetchall():
            if not row["id"]:
                continue
            try:
                item = self._evaluate_book(row, "read", allow_delegation, tag=tag)
            except AccountingError as denied:
                if denied.status != 404:
                    raise
                continue
            result[item["id"]] = item
        return result

    def _access_rows(self, conn, actor, ids):
        window, times = delegation_window(conn, "rd.")
        predicate = "b.id IN (" + ",".join("?" for _ in ids) + ") AND " if ids else ""
        return conn.execute(
            "SELECT b.*,m.role AS _access_firm_role,a.role AS _access_book_role,"
            "cm.role AS _access_company_role,"
            "frc.management_review_separation AS _access_separation,"
            "rd.id AS _access_delegation_id,"
            "EXISTS(SELECT 1 FROM book_payment_roles bpr WHERE bpr.book_id=b.id "
            "AND bpr.firm_id=b.firm_id AND bpr.user_id=u.id AND bpr.role='cashier' "
            "AND bpr.state='active') AS _access_pay_cashier,"
            "EXISTS(SELECT 1 FROM book_payment_roles bpr WHERE bpr.book_id=b.id "
            "AND bpr.firm_id=b.firm_id AND bpr.user_id=u.id AND bpr.role='treasury_approver' "
            "AND bpr.state='active') AS _access_pay_approver,"
            "COALESCE((SELECT fp.mode FROM book_funding_policies fp "
            "WHERE fp.book_id=b.id AND fp.firm_id=b.firm_id), 'legacy') AS _access_funding_mode,"
            "EXISTS(SELECT 1 FROM book_funding_authorizations fa WHERE fa.book_id=b.id "
            "AND fa.firm_id=b.firm_id AND fa.user_id=u.id AND fa.auth_role='payment_maker' "
            "AND fa.state='active') AS _access_funding_maker,"
            "EXISTS(SELECT 1 FROM book_funding_authorizations fa WHERE fa.book_id=b.id "
            "AND fa.firm_id=b.firm_id AND fa.user_id=u.id AND fa.auth_role='payment_approver' "
            "AND fa.state='active') AS _access_funding_approver,"
            "EXISTS(SELECT 1 FROM book_document_voucher_roles bvr WHERE bvr.book_id=b.id "
            "AND bvr.firm_id=b.firm_id AND bvr.user_id=u.id AND bvr.role='voucher_maker' "
            "AND bvr.state='active') AS _access_voucher_maker,"
            "EXISTS(SELECT 1 FROM book_document_voucher_roles bvr WHERE bvr.book_id=b.id "
            "AND bvr.firm_id=b.firm_id AND bvr.user_id=u.id AND bvr.role='voucher_reviewer' "
            "AND bvr.state='active') AS _access_voucher_reviewer,"
            "EXISTS(SELECT 1 FROM book_duty_roles bdr WHERE bdr.book_id=b.id "
            "AND bdr.firm_id=b.firm_id AND bdr.user_id=u.id "
            "AND bdr.role='accounting_operator' AND bdr.state='active') AS _access_duty_accounting_operator,"
            "EXISTS(SELECT 1 FROM book_duty_roles bdr WHERE bdr.book_id=b.id "
            "AND bdr.firm_id=b.firm_id AND bdr.user_id=u.id "
            "AND bdr.role='funds_operator' AND bdr.state='active') AS _access_duty_funds_operator,"
            "EXISTS(SELECT 1 FROM book_duty_roles bdr WHERE bdr.book_id=b.id "
            "AND bdr.firm_id=b.firm_id AND bdr.user_id=u.id "
            "AND bdr.role='tax_operator' AND bdr.state='active') AS _access_duty_tax_operator,"
            "EXISTS(SELECT 1 FROM book_duty_roles bdr WHERE bdr.book_id=b.id "
            "AND bdr.firm_id=b.firm_id AND bdr.user_id=u.id "
            "AND bdr.role='review_supervisor' AND bdr.state='active') AS _access_duty_review_supervisor,"
            "EXISTS(SELECT 1 FROM book_duty_roles bdr WHERE bdr.book_id=b.id "
            "AND bdr.firm_id=b.firm_id AND bdr.user_id=u.id "
            "AND bdr.role='independent_reviewer' AND bdr.state='active') AS _access_duty_independent_reviewer,"
            "EXISTS(SELECT 1 FROM book_duty_roles bdr WHERE bdr.book_id=b.id "
            "AND bdr.firm_id=b.firm_id AND bdr.user_id=u.id "
            "AND bdr.role='archive_manager' AND bdr.state='active') AS _access_duty_archive_manager,"
            "EXISTS(SELECT 1 FROM book_duty_roles bdr WHERE bdr.book_id=b.id "
            "AND bdr.firm_id=b.firm_id AND bdr.role='archive_manager') AS _access_archive_managed "
            "FROM users u "
            "LEFT JOIN memberships m ON m.user_id=u.id AND m.firm_id=? "
            "LEFT JOIN firm_review_controls frc ON frc.firm_id=? "
            "LEFT JOIN (SELECT b.*,c.name AS company_name,p.status AS period_status FROM books b "
            "JOIN companies c ON c.id=b.company_id JOIN firm_clients fc ON fc.company_id=b.company_id AND fc.firm_id=b.firm_id "
            "JOIN periods p ON p.book_id=b.id AND p.period=b.period "
            f"WHERE {predicate}b.firm_id=? AND fc.status='active' AND c.status='active') b ON 1=1 "
            "LEFT JOIN effective_book_access a ON a.book_id=b.id AND a.firm_id=b.firm_id AND a.user_id=u.id "
            "LEFT JOIN company_memberships cm ON cm.company_id=b.company_id AND cm.user_id=u.id "
            "LEFT JOIN book_review_delegations rd ON rd.firm_id=b.firm_id AND rd.book_id=b.id "
            f"AND rd.to_user_id=u.id AND rd.status='active' AND {window} "
            "AND COALESCE(frc.management_review_separation,FALSE)=FALSE "
            "WHERE u.id=? AND u.active=1",
            (actor.firm_id, actor.firm_id, *(ids or []), actor.firm_id, *times, actor.user_id),
        )

    def _evaluate_book(self, book, capability, allow_delegation, *, tag=True):
        if not book:
            raise AccountingError("账号未激活或已停用", 403)
        if not book["id"]:
            raise AccountingError("账套不存在或无权访问", 404)
        delegated = bool(book["_access_delegation_id"])
        payment_roles = tuple(
            role
            for role, flag in (
                ("cashier", book["_access_pay_cashier"]),
                ("treasury_approver", book["_access_pay_approver"]),
            )
            if flag
        )
        voucher_roles = tuple(
            role
            for role, flag in (
                ("voucher_maker", book["_access_voucher_maker"]),
                ("voucher_reviewer", book["_access_voucher_reviewer"]),
            )
            if flag
        )
        duty_roles = tuple(role for role in sorted(DUTY_ROLES) if book[f"_access_duty_{role}"])
        funding_roles = tuple(
            role
            for role, flag in (
                ("payment_maker", book["_access_funding_maker"]),
                ("payment_approver", book["_access_funding_approver"]),
            )
            if flag
        )
        # A tax evidence decision needs the actor's own review authority. Keep
        # the actual delegation for conflict checks even when it grants nothing.
        delegated = allow_delegation and self.valid_delegation(
            delegated,
            book["_access_archive_managed"],
            book["_access_firm_role"],
            book["_access_book_role"],
            duty_roles,
            payment_roles,
            voucher_roles,
            funding_roles,
            company_role=book["_access_company_role"],
        )
        permissions = self.permissions(
            book["_access_firm_role"],
            book["_access_book_role"],
            book["_access_company_role"],
            management_review_separation=bool(book["_access_separation"]),
            delegated_reviewer=delegated,
            payment_roles=payment_roles,
            voucher_roles=voucher_roles,
            duty_roles=duty_roles,
            archive_managed=bool(book["_access_archive_managed"]),
            funding_mode=book["_access_funding_mode"] or "legacy",
            funding_roles=funding_roles,
        )
        # 统一计算当前有效能力下的职责冲突：历史遗留冲突保留可读与纠错通道，
        # 但一切敏感写/审/付能力先锁定，且必须脱敏披露。撤销冲突岗位后即时恢复。
        from .duty_roles import DutyRoleService

        # Use this statement's live grants, including an active delegation
        # even when valid_delegation disallows using it. Grant changes still
        # re-read effective_conflicts with scheduled assignments included.
        conflicts = DutyRoleService._conflicts(
            book["_access_firm_role"],
            book["_access_book_role"],
            book["_access_company_role"],
            bool(book["_access_separation"]),
            bool(book["_access_delegation_id"]),
            duty_roles,
            payment_roles,
            voucher_roles,
        )
        conflict_sensitive = {
            "edit",
            "review",
            "export",
            "pay",
            "approve_payment",
            "voucher_prepare",
            "voucher_review",
            "manage",
        }
        if conflicts and capability in conflict_sensitive:
            raise AccountingError(
                "当前账号在账套内存在职责冲突（"
                + "；".join(conflicts)
                + "），相关操作已锁定，请先由管理员纠正岗位或改由无冲突人员办理",
                409,
            )
        permissions = self.unlocked_permissions(permissions, conflicts)
        if not permissions[capability]:
            if not permissions["read"] and capability != "manage":
                raise AccountingError("账套不存在或无权访问", 404)
            if capability == "pay":
                raise AccountingError(
                    "当前账号没有该账套的付款制单权限，请先取得资金岗位或显式资金授权", 403
                )
            if capability == "approve_payment":
                raise AccountingError(
                    "当前账号没有该账套的付款审批权限，请先取得资金岗位或显式资金授权", 403
                )
            raise AccountingError("当前账号没有该账套的编辑、复核或管理权限", 403)
        if tag:
            tag_authorized_company(book["company_id"])
        return {
            **{key: book[key] for key in book.keys() if not key.startswith("_access_")},
            "permissions": {k: v for k, v in permissions.items() if k != "read"},
            "effective_conflicts": conflicts,
        }

    @staticmethod
    def can_prepare(conn, actor, book):
        return book["permissions"]["review"] or (
            book["permissions"]["edit"]
            and bool(
                conn.execute(
                    "SELECT 1 FROM book_duty_roles d JOIN memberships m ON m.firm_id=d.firm_id AND m.user_id=d.user_id "
                    "JOIN book_access ba ON ba.firm_id=d.firm_id AND ba.book_id=d.book_id AND ba.user_id=d.user_id "
                    "WHERE d.book_id=? AND d.firm_id=? AND d.user_id=? AND d.state='active' AND d.role='accounting_operator' "
                    "AND m.role='operator' AND ba.role='editor'",
                    (book["id"], actor.firm_id, actor.user_id),
                ).fetchone()
            )
        )

    def preparation_book(self, conn, actor, book_id):
        """Only prepare evidence. Review, lock and publication still require review."""
        book = self.book(conn, actor, book_id)
        if not self.can_prepare(conn, actor, book):
            return self.book(conn, actor, book_id, "review")
        return book

    @staticmethod
    def separation_required(conn, firm_id):
        row = conn.execute(
            "SELECT management_review_separation FROM firm_review_controls WHERE firm_id=?",
            (firm_id,),
        ).fetchone()
        return bool(row and row[0])

    @staticmethod
    def active_review_delegation(
        conn, actor: Actor, book_id, *, management_review_separation=False
    ):
        """Return the current delegated-review row, if any.

        Expiry is decided from the database clock on every access read. The
        status column is not trusted for expiry; it only records the lifecycle.
        Managers under separation can never re-enter review through a
        delegation, even if a stale row exists.
        """
        if management_review_separation:
            return None
        window, times = delegation_window(conn)
        return conn.execute(
            "SELECT * FROM book_review_delegations WHERE firm_id=? AND book_id=? "
            "AND to_user_id=? AND status='active' "
            f"AND {window}",
            (actor.firm_id, book_id, actor.user_id, *times),
        ).fetchone()

    @staticmethod
    def payment_roles(conn, actor: Actor, book_id):
        """Active payment duties for this actor on this book.

        Kept apart from ledger access on purpose: a cashier may read the book and
        initiate payments while holding no ledger editing right, and a treasury
        approver may release funds without ever posting a voucher. Both duties
        still require *some* book grant, so this never becomes a back door.
        """
        rows = conn.execute(
            "SELECT role FROM book_payment_roles WHERE book_id=? AND firm_id=? "
            "AND user_id=? AND state='active'",
            (book_id, actor.firm_id, actor.user_id),
        ).fetchall()
        return frozenset(row["role"] for row in rows)

    @staticmethod
    def valid_delegation(
        delegated, archive_managed, firm_role, book_role, *roles, company_role=None
    ):
        return bool(
            delegated
            and (
                firm_role in {"reviewer", "operator", "viewer"}
                or (firm_role is None and company_role in {"employee", "finance"})
            )
            and (
                not archive_managed
                or (firm_role == "reviewer" and book_role == "viewer" and not any(roles))
            )
        )

    @staticmethod
    def unlocked_permissions(permissions, conflicts):
        if not conflicts:
            return permissions
        return {key: (value if key == "read" else False) for key, value in permissions.items()}

    @staticmethod
    def permissions(
        firm_role,
        book_role,
        company_role,
        *,
        management_review_separation=False,
        delegated_reviewer=False,
        payment_roles=(),
        voucher_roles=(),
        duty_roles=(),
        archive_managed=False,
        funding_mode="legacy",
        funding_roles=(),
    ):
        manager = firm_role in FIRM_MANAGERS
        auto_manage = manager and not management_review_separation
        principal = bool(firm_role) or company_role in COMPANY_LEDGER_ROLES
        read = manager or (principal and book_role is not None) or bool(delegated_reviewer)
        company_ledger = not firm_role and company_role in COMPANY_LEDGER_ROLES
        editor_principal = firm_role in FIRM_EDITORS or company_ledger
        duty = set(duty_roles or ())
        maker_duty = bool(duty & DUTY_MAKERS)
        review_duty = bool(duty & DUTY_REVIEWERS)
        archive_role = "archive_manager" in duty
        base_edit = auto_manage or (
            read and book_role in {"editor", "reviewer"} and editor_principal
        )
        edit = base_edit or (read and maker_duty and editor_principal)
        separated = manager and management_review_separation
        review = auto_manage or (
            read
            and (
                (book_role == "reviewer" and firm_role in FIRM_REVIEWERS and not separated)
                or (
                    review_duty
                    and (firm_role in FIRM_REVIEWERS or company_ledger)
                    and not separated
                )
            )
        )
        if delegated_reviewer:
            review = True
        legacy_export = auto_manage or (
            principal
            and book_role == "reviewer"
            and firm_role in FIRM_REVIEWERS
            and not (manager and management_review_separation)
        )
        # Once a book appoints an archive manager, ledger export is gated to that
        # duty (and auto-managed managers); it is no longer a side effect of
        # book-wide review access. Books that never appoint one keep the legacy
        # rule so existing engagements are unaffected.
        export = auto_manage or (
            read and archive_role and (firm_role in FIRM_REVIEWERS or company_ledger)
        )
        if not archive_managed:
            export = export or legacy_export
        # Payment duties are their own axis: an explicit grant is required, and it
        # never widens ledger rights. Ledger edit, review and temporary review
        # delegation never imply payment initiation or approval: only the funding
        # roles on the book's policy grant those capabilities.
        cashier = "cashier" in set(payment_roles or ())
        treasury = "treasury_approver" in set(payment_roles or ())
        funding = set(funding_roles or ())
        eligible_principal = firm_role in FIRM_EDITORS or company_ledger
        separated_approver = manager and management_review_separation
        if funding_mode == "explicit":
            pay = read and "payment_maker" in funding and eligible_principal
            approve_payment = (
                read
                and "payment_approver" in funding
                and (firm_role in FIRM_REVIEWERS or company_ledger)
                and not separated_approver
            )
        else:
            pay = read and (cashier or "funds_operator" in duty) and eligible_principal
            approve_payment = (
                read
                and treasury
                and (firm_role in FIRM_REVIEWERS or company_ledger)
                and not separated_approver
            )
        # Document voucher duties are another explicit axis. The document chain
        # itself keeps maker-reviewer independence; these capabilities only
        # gate who may prepare and who may review document-generated vouchers.
        voucher_maker = "voucher_maker" in set(voucher_roles or ())
        voucher_reviewer = "voucher_reviewer" in set(voucher_roles or ())
        voucher_prepare = auto_manage or (edit and voucher_maker)
        voucher_review = auto_manage or (review and voucher_reviewer)
        return {
            "read": read,
            "edit": edit,
            "review": review,
            "export": export,
            "manage": manager or company_role in {"owner", "admin"},
            "pay": pay,
            "approve_payment": approve_payment,
            "voucher_prepare": voucher_prepare,
            "voucher_review": voucher_review,
        }

    @staticmethod
    def voucher_roles(conn, actor: Actor, book_id):
        rows = conn.execute(
            "SELECT role FROM book_document_voucher_roles WHERE book_id=? AND firm_id=? "
            "AND user_id=? AND state='active'",
            (book_id, actor.firm_id, actor.user_id),
        ).fetchall()
        return frozenset(row["role"] for row in rows)

    @staticmethod
    def duty_roles(conn, actor: Actor, book_id):
        rows = conn.execute(
            "SELECT role FROM book_duty_roles WHERE book_id=? AND firm_id=? "
            "AND user_id=? AND state='active'",
            (book_id, actor.firm_id, actor.user_id),
        ).fetchall()
        return frozenset(row["role"] for row in rows)

    @staticmethod
    def archive_managed(conn, book_id):
        row = conn.execute(
            "SELECT 1 FROM book_duty_roles WHERE book_id=? AND role='archive_manager' LIMIT 1",
            (book_id,),
        ).fetchone()
        return row is not None
