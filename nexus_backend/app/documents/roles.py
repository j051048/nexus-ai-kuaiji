"""单据生成凭证岗位授权：制单岗与复核岗。

岗位与账套权限正交：grant 只增加单据凭证链上的动作资格，不会扩大总账编辑范围。
撤销只改状态、不删记录；授予/撤销要求账套管理者身份，并留下审计事件。
"""

import json
from datetime import datetime, timezone
from uuid import uuid4

from ..accounting.access import DUTY_MAKERS, DUTY_REVIEWERS, AccessControl
from ..accounting.database import Database
from ..accounting.domain import AccountingError, Actor

VOUCHER_ROLES = ("voucher_maker", "voucher_reviewer")
ROLE_LABELS = {"voucher_maker": "单据凭证制单岗", "voucher_reviewer": "单据凭证复核岗"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class DocumentVoucherRoleService:
    def __init__(self, db: Database, access: AccessControl | None = None):
        self.db = db
        self.access = access or AccessControl()

    def _validate_role(self, role: str) -> str:
        if role not in VOUCHER_ROLES:
            raise AccountingError(f"未知的单据凭证岗位：{role}", 422)
        return role

    def list(self, actor: Actor, book_id: str) -> dict:
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            rows = conn.execute(
                "SELECT r.*,u.name AS user_name FROM book_document_voucher_roles r "
                "JOIN users u ON u.id=r.user_id WHERE r.book_id=? "
                "ORDER BY r.role,r.user_id,r.granted_at",
                (book_id,),
            ).fetchall()
            can_grant = bool(book["permissions"].get("manage"))
        return {
            "book_id": book["id"],
            "roles": [
                {
                    "id": row["id"],
                    "user_id": row["user_id"],
                    "user_name": row["user_name"],
                    "role": row["role"],
                    "role_label": ROLE_LABELS.get(row["role"], row["role"]),
                    "state": row["state"],
                    "reason": row["reason"],
                    "granted_by": row["granted_by"],
                    "granted_at": row["granted_at"],
                    "revoked_by": row["revoked_by"],
                    "revoked_at": row["revoked_at"],
                }
                for row in rows
            ],
            "can_grant": can_grant,
            "roles_supported": [{"value": key, "label": ROLE_LABELS[key]} for key in VOUCHER_ROLES],
        }

    def grant(self, actor: Actor, book_id: str, user_id: str, *, role: str, reason: str) -> dict:
        role = self._validate_role(role)
        reason = self._validate_reason(reason, "授予单据凭证岗位必须写明理由")
        company_id = self._company(actor, book_id)
        with self.db.transaction(
            actor=actor, company_id=company_id, write=True, write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            self._require_manager(conn, actor, book, company_id)
            target = conn.execute("SELECT id,active FROM users WHERE id=?", (user_id,)).fetchone()
            if not target or not int(target["active"]):
                raise AccountingError("被授权账号不存在或已停用", 404)
            try:
                target_book = self.access.book(conn, Actor(user_id, actor.firm_id), book_id, "read")
            except AccountingError as denied:
                raise AccountingError(
                    "被授权人还没有这本账的访问授权，请先授予账套访问再加单据凭证岗位",
                    409,
                ) from denied
            needed = "edit" if role == "voucher_maker" else "review"
            if not target_book["permissions"].get(needed):
                label = "编辑/制单" if role == "voucher_maker" else "复核"
                raise AccountingError(f"被授权人不具备这本账的{label}基础权限，不能授予该岗位", 409)
            existing = conn.execute(
                "SELECT * FROM book_document_voucher_roles WHERE book_id=? AND user_id=? AND role=?",
                (book_id, user_id, role),
            ).fetchone()
            if existing is not None and existing["state"] == "active":
                return self._one(conn, existing["id"], replayed=True)
            self._check_duty_conflicts(conn, actor, book_id, user_id, role)
            if existing is not None:
                conn.execute(
                    "UPDATE book_document_voucher_roles SET state='active',reason=?,granted_by=?,"
                    "granted_at=?,revoked_by=NULL,revoked_at=NULL WHERE id=?",
                    (reason, actor.user_id, _now(), existing["id"]),
                )
                self._audit(
                    conn, actor, book, "document_voucher_role.grant", existing["id"], role, reason
                )
                return self._one(conn, existing["id"], replayed=False)
            identifier = uuid4().hex
            conn.execute(
                "INSERT INTO book_document_voucher_roles(id,firm_id,company_id,book_id,user_id,"
                "role,state,reason,granted_by,granted_at) VALUES(?,?,?,?,?,?,'active',?,?,?)",
                (
                    identifier,
                    book["firm_id"],
                    book["company_id"],
                    book_id,
                    user_id,
                    role,
                    reason,
                    actor.user_id,
                    _now(),
                ),
            )
            self._audit(conn, actor, book, "document_voucher_role.grant", identifier, role, reason)
            return self._one(conn, identifier, replayed=False)

    def _check_duty_conflicts(self, conn, actor: Actor, book_id: str, user_id: str, role: str):
        duties = self.access.duty_roles(conn, Actor(user_id, actor.firm_id), book_id)
        if role == "voucher_reviewer":
            if duties & DUTY_MAKERS:
                raise AccountingError("单据凭证复核岗不得授予承担经办职责的账号", 409)
            if "archive_manager" in duties:
                raise AccountingError("单据凭证复核岗不得授予档案管理岗", 409)
        elif role == "voucher_maker":
            if duties & (DUTY_REVIEWERS | {"archive_manager"}):
                raise AccountingError("单据凭证制单岗不得授予承担复核或档案职责的账号", 409)

    def revoke(self, actor: Actor, book_id: str, role_id: str, *, reason: str) -> dict:
        reason = self._validate_reason(reason, "撤销单据凭证岗位必须写明理由")
        company_id = self._company(actor, book_id)
        with self.db.transaction(
            actor=actor, company_id=company_id, write=True, write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            self._require_manager(conn, actor, book, company_id)
            row = conn.execute(
                "SELECT * FROM book_document_voucher_roles WHERE id=? AND book_id=?",
                (role_id, book_id),
            ).fetchone()
            if row is None:
                raise AccountingError("单据凭证岗位授权不存在或不属于当前账套", 404)
            if row["state"] != "active":
                return self._one(conn, role_id, replayed=True)
            conn.execute(
                "UPDATE book_document_voucher_roles SET state='revoked',revoked_by=?,revoked_at=?,"
                "reason=? WHERE id=? AND state='active'",
                (actor.user_id, _now(), reason, role_id),
            )
            self._audit(
                conn, actor, book, "document_voucher_role.revoke", role_id, row["role"], reason
            )
            return self._one(conn, role_id, replayed=False)

    def _company(self, actor: Actor, book_id: str):
        with self.db.transaction(actor=actor) as conn:
            return self.access.book(conn, actor, book_id, "read")["company_id"]

    @staticmethod
    def _validate_reason(reason: str, message: str) -> str:
        text = str(reason or "").strip()
        if not 3 <= len(text) <= 1000:
            raise AccountingError(f"{message}（3-1000 字）", 422)
        return text

    @staticmethod
    def _require_manager(conn, actor: Actor, book: dict, company_id: str) -> None:
        row = conn.execute(
            "SELECT EXISTS(SELECT 1 FROM memberships WHERE firm_id=? AND user_id=? "
            "AND role IN ('owner','admin')) AS firm_manager,"
            "EXISTS(SELECT 1 FROM company_memberships WHERE company_id=? AND user_id=? "
            "AND role IN ('owner','admin')) AS company_manager",
            (book["firm_id"], actor.user_id, company_id, actor.user_id),
        ).fetchone()
        if not row or not (row["firm_manager"] or row["company_manager"]):
            raise AccountingError(
                "需要事务所企业管理者或企业管理员权限才能授予或撤销单据凭证岗位", 403
            )

    def _one(self, conn, role_id: str, *, replayed: bool) -> dict:
        row = conn.execute(
            "SELECT r.*,u.name AS user_name FROM book_document_voucher_roles r "
            "JOIN users u ON u.id=r.user_id WHERE r.id=?",
            (role_id,),
        ).fetchone()
        return {
            "id": row["id"],
            "book_id": row["book_id"],
            "user_id": row["user_id"],
            "user_name": row["user_name"],
            "role": row["role"],
            "role_label": ROLE_LABELS.get(row["role"], row["role"]),
            "state": row["state"],
            "reason": row["reason"],
            "granted_by": row["granted_by"],
            "granted_at": row["granted_at"],
            "revoked_by": row["revoked_by"],
            "revoked_at": row["revoked_at"],
            "replayed": replayed,
        }

    @staticmethod
    def _audit(conn, actor: Actor, book: dict, action: str, object_id: str, role: str, reason: str):
        conn.execute(
            "INSERT INTO audit_events(firm_id,book_id,user_id,action,object_id,details,created_at) "
            "VALUES(?,?,?,?,?,?,?)",
            (
                actor.firm_id,
                book["id"],
                actor.user_id,
                action,
                object_id,
                json.dumps({"role": role, "reason": reason}, ensure_ascii=False),
                _now(),
            ),
        )
