"""OPT06-C: time-bounded review delegation.

A delegation is a separate authorization object, not a role grant: the delegate
gets read/review only for the named book, and only while the database clock is
inside the requested interval. It never grants edit, export or management.
"""

import json
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from pydantic import Field, StrictStr

from .access import AccessControl, delegation_time
from .domain import Actor, AccountingError
from .models import InputModel
from .service import now


class ReviewDelegationWrite(InputModel):
    to_user_id: StrictStr = Field(min_length=1, max_length=120)
    starts_at: StrictStr
    ends_at: StrictStr
    reason: StrictStr = Field(min_length=5, max_length=500)


class ReviewDelegationRevoke(InputModel):
    reason: StrictStr = Field(min_length=5, max_length=500)


def _parse(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise AccountingError("替补起止时间格式不正确", 422) from error
    if parsed.tzinfo is None:
        raise AccountingError("替补起止时间必须带时区", 422)
    return parsed.astimezone(timezone.utc)


class ReviewDelegationService:
    def _company_for_book(self, actor: Actor, book_id: str, capability: str = "review") -> str:
        with self.db.transaction(actor=actor) as conn:
            return self.access.book(conn, actor, book_id, capability)["company_id"]

    def __init__(self, db):
        self.db = db
        self.access = AccessControl()

    def _audit(self, conn, actor, book_id, action, object_id, details):
        conn.execute(
            "INSERT INTO audit_events(firm_id,book_id,user_id,action,object_id,details,created_at) "
            "VALUES(?,?,?,?,?,?,?)",
            (
                actor.firm_id,
                book_id,
                actor.user_id,
                action,
                object_id,
                json.dumps(details, ensure_ascii=False),
                now(),
            ),
        )

    def create(self, actor: Actor, book_id: str, request: ReviewDelegationWrite):
        company_id = self._company_for_book(actor, book_id, "review")
        starts, ends = _parse(request.starts_at), _parse(request.ends_at)
        if ends <= starts:
            raise AccountingError("替补结束时间必须晚于开始时间", 422)
        if ends - starts > timedelta(days=31):
            raise AccountingError("替补有效期不能超过 31 天", 422)
        if request.to_user_id == actor.user_id:
            raise AccountingError("不能把复核职责替补给自己", 422)
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, book_id, "review")
            if ends <= _parse(delegation_time(conn, now)):
                raise AccountingError("替补结束时间必须晚于当前时间", 422)
            if self.access.separation_required(conn, actor.firm_id):
                raise AccountingError("当前复核政策不允许替补，请核对岗位安排", 409)
            target = conn.execute(
                "SELECT u.id,u.active,m.role AS firm_role,cm.role AS company_role "
                "FROM users u LEFT JOIN memberships m ON m.user_id=u.id AND m.firm_id=? "
                "LEFT JOIN company_memberships cm ON cm.company_id=? AND cm.user_id=u.id "
                "WHERE u.id=?",
                (actor.firm_id, book["company_id"], request.to_user_id),
            ).fetchone()
            if self.access.archive_managed(conn, book_id):
                if request.to_user_id not in {
                    r["user_id"] for r in self._candidates(conn, actor, book)
                }:
                    raise AccountingError("分岗账套仅可指定本账套无冲突的只读复核后备人员", 409)
                # The scoped PostgreSQL projection is authoritative; RLS intentionally hides other members.
                target = {"active": True, "firm_role": "reviewer", "company_role": None}
            if not target or not target["active"]:
                raise AccountingError("替补账号不存在或未激活", 422)
            if target["firm_role"] in {"owner", "admin"} or (
                target["firm_role"] is None and target["company_role"] in {"owner", "admin"}
            ):
                raise AccountingError("管理员不能作为复核替补", 422)
            if target["firm_role"] is None and target["company_role"] is None:
                raise AccountingError("替补账号不属于当前事务所或企业", 422)
            if self.access.active_review_delegation(conn, actor, book_id):
                raise AccountingError("临时替补不能再次转授复核职责", 403)
            if conn.execute(
                "SELECT 1 FROM book_review_delegations WHERE firm_id=? AND book_id=? "
                "AND status IN ('active','pending') AND (from_user_id=? OR to_user_id=?) "
                "AND starts_at<? AND ends_at>?",
                (
                    actor.firm_id,
                    book_id,
                    actor.user_id,
                    request.to_user_id,
                    ends.isoformat(),
                    starts.isoformat(),
                ),
            ).fetchone():
                raise AccountingError("此时段已有替补或待批申请，请先核对或撤销", 409)
            delegation_id = uuid4().hex
            try:
                conn.execute(
                    "INSERT INTO book_review_delegations("
                    "id,firm_id,company_id,book_id,duty,from_user_id,to_user_id,starts_at,ends_at,"
                    "status,reason,requested_by,created_at) VALUES(?,?,?,?,'reviewer',?,?,?,?,?,?,?,?)",
                    (
                        delegation_id,
                        actor.firm_id,
                        book["company_id"],
                        book_id,
                        actor.user_id,
                        request.to_user_id,
                        starts.isoformat(),
                        ends.isoformat(),
                        "pending",
                        request.reason,
                        actor.user_id,
                        now(),
                    ),
                )
            except Exception as error:
                if "UNIQUE" in str(error):
                    raise AccountingError("同一替补在该开始时间已有授权", 409) from error
                raise
            self._audit(
                conn,
                actor,
                book_id,
                "review.delegation.request",
                delegation_id,
                {
                    "to_user_id": request.to_user_id,
                    "starts_at": starts.isoformat(),
                    "ends_at": ends.isoformat(),
                    "reason": request.reason,
                },
            )
            return self._view(
                conn.execute(
                    "SELECT * FROM book_review_delegations WHERE id=?", (delegation_id,)
                ).fetchone()
            )

    @staticmethod
    def _eligible_member(conn, firm_id, company_id, user_id):
        return (
            conn.execute(
                "SELECT 1 FROM users u LEFT JOIN memberships m ON m.user_id=u.id AND m.firm_id=? "
                "LEFT JOIN company_memberships cm ON cm.user_id=u.id AND cm.company_id=? "
                "WHERE u.id=? AND u.active=1 AND (m.role IN ('reviewer','operator','viewer') "
                "OR (m.role IS NULL AND cm.role IN ('employee','finance')))",
                (firm_id, company_id, user_id),
            ).fetchone()
            is not None
        )

    def _check_pending(self, conn, actor, book, row):
        # Recheck the original grant only before approval. A properly approved
        # reserve must still be able to work when the requester goes on leave.
        book_id, company_id = book["id"], book["company_id"]
        if self.access.separation_required(conn, actor.firm_id):
            raise AccountingError("当前复核政策不允许替补，请核对岗位安排", 409)
        requester = Actor(row["requested_by"], actor.firm_id)
        if row["from_user_id"] != requester.user_id or book_id not in self.access.review_books(
            conn, requester, [book_id], allow_delegation=False
        ):
            raise AccountingError("发起人已无本账套独立复核权限，请重新安排", 409)
        if not self._eligible_member(conn, actor.firm_id, company_id, row["to_user_id"]):
            raise AccountingError("替补人身份已变化，请重新核对", 409)
        from .duty_roles import effective_conflicts

        before_conflicts = set(
            effective_conflicts(
                conn,
                firm_id=row["firm_id"],
                company_id=row["company_id"],
                book_id=book_id,
                user_id=row["to_user_id"],
            )
        )
        after_conflicts = effective_conflicts(
            conn,
            firm_id=row["firm_id"],
            company_id=row["company_id"],
            book_id=book_id,
            user_id=row["to_user_id"],
            force_delegated=True,
        )
        added = [item for item in after_conflicts if item not in before_conflicts]
        if added:
            raise AccountingError(
                "复核替补生效后该账号在账套内形成职责冲突（" + "；".join(added) + "），不能批准",
                409,
            )
        if self.access.archive_managed(conn, book_id):
            if row["to_user_id"] not in {r["user_id"] for r in self._candidates(conn, actor, book)}:
                raise AccountingError("替补候选人的岗位已变化，不能批准", 409)

    def approve(self, actor: Actor, book_id: str, delegation_id: str):
        company_id = self._company_for_book(actor, book_id, "review")
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            self.access.require_manager(conn, actor)
            row = conn.execute(
                "SELECT * FROM book_review_delegations WHERE id=? AND book_id=? AND firm_id=?",
                (delegation_id, book_id, actor.firm_id),
            ).fetchone()
            if not row:
                raise AccountingError("替补授权不存在", 404)
            if row["requested_by"] == actor.user_id:
                raise AccountingError("发起人不能批准自己的替补授权", 403)
            if row["status"] != "pending":
                raise AccountingError("替补授权不在待批准状态", 409)
            book = self.access.book(conn, actor, book_id, "review")
            self._check_pending(conn, actor, book, row)
            stamp = delegation_time(conn, now)
            if _parse(row["ends_at"]) <= _parse(stamp):
                raise AccountingError("替补授权已过期", 409)
            changed = conn.execute(
                "UPDATE book_review_delegations SET status='active',approved_by=?,approved_at=? "
                "WHERE id=? AND book_id=? AND firm_id=? AND status='pending' AND ends_at>?",
                (actor.user_id, stamp, delegation_id, book_id, actor.firm_id, stamp),
            )
            if changed.rowcount != 1:
                raise AccountingError("替补申请状态已变化，请重新读取", 409)
            self._audit(
                conn,
                actor,
                book_id,
                "review.delegation.approve",
                delegation_id,
                {"requested_by": row["requested_by"], "to_user_id": row["to_user_id"]},
            )
            return self._view(
                conn.execute(
                    "SELECT * FROM book_review_delegations WHERE id=?", (delegation_id,)
                ).fetchone()
            )

    def revoke(
        self, actor: Actor, book_id: str, delegation_id: str, request: ReviewDelegationRevoke
    ):
        company_id = self._company_for_book(actor, book_id, "review")
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            row = conn.execute(
                "SELECT * FROM book_review_delegations WHERE id=? AND book_id=? AND firm_id=?",
                (delegation_id, book_id, actor.firm_id),
            ).fetchone()
            if not row:
                raise AccountingError("替补授权不存在", 404)
            if row["requested_by"] != actor.user_id:
                self.access.require_manager(conn, actor)
            if row["status"] not in {"pending", "active"}:
                raise AccountingError("替补授权已结束，不能撤销", 409)
            conn.execute(
                "UPDATE book_review_delegations SET status='revoked',revoked_by=?,revoked_at=?,revoke_reason=? WHERE id=?",
                (actor.user_id, now(), request.reason, delegation_id),
            )
            self._audit(
                conn,
                actor,
                book_id,
                "review.delegation.revoke",
                delegation_id,
                {"reason": request.reason},
            )
            return self._view(
                conn.execute(
                    "SELECT * FROM book_review_delegations WHERE id=?", (delegation_id,)
                ).fetchone()
            )

    def expire_due(self, actor: Actor, *, at: str | None = None):
        """Mark due rows expired and leave one audit event per row."""
        with self.db.transaction(write=True, actor=actor, write_scope="global") as conn:
            stamp = at or delegation_time(conn, now)
            rows = conn.execute(
                "SELECT * FROM book_review_delegations WHERE status IN ('pending','active') AND ends_at<=?",
                (stamp,),
            ).fetchall()
            for row in rows:
                conn.execute(
                    "UPDATE book_review_delegations SET status='expired' WHERE id=? AND status IN ('pending','active')",
                    (row["id"],),
                )
                self._audit(
                    conn,
                    actor,
                    row["book_id"],
                    "review.delegation.expire",
                    row["id"],
                    {"to_user_id": row["to_user_id"], "ends_at": row["ends_at"]},
                )
            return {"expired": len(rows)}

    def _candidates(self, conn, actor, book):
        book_id = book["id"]
        if self.access.active_review_delegation(
            conn, actor, book_id
        ) or self.access.separation_required(conn, actor.firm_id):
            return []
        return [
            r for r in self.eligible_reserves(conn, actor, book_id) if r["user_id"] != actor.user_id
        ]

    def eligible_reserves(self, conn, actor, book_id):
        if self.db.is_postgres:
            return [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM accounting.review_reserves(?)", (book_id,)
                ).fetchall()
            ]
        return [
            dict(r)
            for r in conn.execute(
                "SELECT a.user_id,u.name FROM effective_book_access a JOIN users u ON u.id=a.user_id AND u.active=1 "
                "JOIN memberships m ON m.firm_id=a.firm_id AND m.user_id=a.user_id AND m.role='reviewer' "
                "WHERE a.firm_id=? AND a.book_id=? AND a.role='viewer' "
                "AND NOT EXISTS (SELECT 1 FROM book_duty_roles d WHERE d.book_id=a.book_id AND d.user_id=a.user_id AND d.state='active') "
                "AND NOT EXISTS (SELECT 1 FROM book_payment_roles p WHERE p.book_id=a.book_id AND p.user_id=a.user_id AND p.state='active') "
                "AND NOT EXISTS (SELECT 1 FROM book_document_voucher_roles v WHERE v.book_id=a.book_id AND v.user_id=a.user_id AND v.state='active') "
                "AND NOT EXISTS (SELECT 1 FROM book_funding_authorizations f WHERE f.book_id=a.book_id AND f.user_id=a.user_id AND f.state='active') "
                "ORDER BY u.name,a.user_id",
                (actor.firm_id, book_id),
            ).fetchall()
        ]

    def list(self, actor, book_id):
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "review")
            candidates = self._candidates(conn, actor, book)
            rows = conn.execute(
                "SELECT * FROM book_review_delegations WHERE firm_id=? AND book_id=? ORDER BY created_at DESC",
                (actor.firm_id, book_id),
            ).fetchall()
            manager = self.access.firm_role(conn, actor) in {"admin", "owner"}
            current = _parse(delegation_time(conn, now))
            separated = self.access.separation_required(conn, actor.firm_id)
            managed = self.access.archive_managed(conn, book_id)
            reserves = {r["user_id"] for r in candidates}
            if (
                managed
                and not separated
                and self.access.active_review_delegation(conn, actor, book_id)
            ):
                reserves = {r["user_id"] for r in self.eligible_reserves(conn, actor, book_id)}
            items = []
            for row in rows:
                pending = row["status"] == "pending"
                live = (pending or row["status"] == "active") and current < _parse(row["ends_at"])
                reason = ""
                if live:
                    if separated:
                        reason = "复核政策已变化，请重新安排"
                    elif managed and row["to_user_id"] not in reserves:
                        reason = "替补岗位或账套权限已变化，请重新安排"
                    elif pending:
                        if row["requested_by"] == actor.user_id:
                            reason = "须由另一名有权限的管理员批准，未批准前不能替补"
                        elif manager:
                            try:
                                self._check_pending(conn, actor, book, row)
                            except AccountingError as error:
                                reason = error.detail
                    elif not managed and manager:
                        target = Actor(row["to_user_id"], actor.firm_id)
                        if not self._eligible_member(
                            conn, actor.firm_id, book["company_id"], target.user_id
                        ) or book_id not in self.access.review_books(conn, target, [book_id]):
                            reason = "替补资格已变化，请重新安排"
                items.append(
                    dict(
                        self._view(row),
                        effective=live
                        and not pending
                        and not reason
                        and _parse(row["starts_at"]) <= current,
                        can_approve=manager and pending and live and not reason,
                        approval_blocker=reason,
                    )
                )
            return {
                "book_id": book_id,
                "candidates": candidates,
                "can_approve": manager,
                "as_of": current.isoformat(),
                "items": items,
            }

    @staticmethod
    def _view(row):
        return {
            key: row[key]
            for key in (
                "id",
                "book_id",
                "from_user_id",
                "to_user_id",
                "starts_at",
                "ends_at",
                "status",
                "reason",
                "requested_by",
                "approved_by",
                "approved_at",
                "revoked_by",
                "revoked_at",
                "revoke_reason",
            )
        }
