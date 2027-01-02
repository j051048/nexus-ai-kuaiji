"""账套级岗位职责与职责分离矩阵。

职责岗位（经办/复核/档案）与账套基础读写权限正交：
- 经办岗（核算/资金/税务）赋予账套编辑能力，但不得由具备复核权限的账号担任；
- 复核岗（复核主管/独立复核人）赋予独立复核能力，但必须与经办职责分离；
- 档案管理岗单独控制出档/导出，账套一旦设置档案管理岗，复核权限不再隐含导出权。
授予/撤销只由事务所或企业管理者执行，并要求目标账号已能访问该账套；撤销只改状态，
历史授权永不删除。所有变更写审计事件。
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..accounting.access import (
    COMPANY_LEDGER_ROLES,
    DUTY_MAKERS,
    DUTY_REVIEWERS,
    DUTY_ROLES,
    FIRM_EDITORS,
    FIRM_MANAGERS,
    FIRM_REVIEWERS,
    AccessControl,
    delegation_time,
)
from ..accounting.database import Database
from ..accounting.domain import AccountingError, Actor

ROLE_LABELS = {
    "accounting_operator": "核算经办",
    "funds_operator": "资金经办",
    "tax_operator": "税务经办",
    "review_supervisor": "复核主管",
    "independent_reviewer": "独立复核人",
    "archive_manager": "档案管理",
}
ROLE_DESCRIPTIONS = {
    "accounting_operator": "录入、编辑、提交会计单据并编制凭证草稿（不得复核）。",
    "funds_operator": (
        "维护付款台账、生成付款单据；历史兼容账套可制单付款，"
        "显式资金授权账套须另获 payment_maker 资金授权（不得复核或审批付款）。"
    ),
    "tax_operator": "维护计提摊销与税务相关台账单据（不得复核）。",
    "review_supervisor": (
        "独立复核会计单据与凭证（不得审批付款；付款审批须在显式资金授权账套"
        "另获 payment_approver 授权；仅事务所非管理复核员或企业财务岗可授予；"
        "管理复核分离开启时事务所管理者不得授予；须与经办岗分离）。"
    ),
    "independent_reviewer": (
        "在复核主管缺位时承担独立复核（仅事务所非管理复核员或企业财务岗可授予；"
        "管理复核分离开启时事务所管理者不得授予；须与经办岗分离）。"
    ),
    "archive_manager": (
        "账套出档与导出（仅具备出档资格的事务所复核员或企业财务岗可授予；"
        "不得兼任经办、复核、资金或凭证岗位）。"
    ),
}
ROLE_CAPABILITIES = {
    "accounting_operator": ["edit"],
    "funds_operator": ["edit"],
    "tax_operator": ["edit"],
    "review_supervisor": ["review"],
    "independent_reviewer": ["review"],
    "archive_manager": ["export"],
}
CAPABILITY_LABELS = {
    "read": "查看账套",
    "edit": "录入/编辑单据与台账",
    "review": "独立复核",
    "export": "导出/出档",
    "manage": "账套管理",
    "pay": "付款制单/提交",
    "approve_payment": "付款审批",
    "voucher_prepare": "生成凭证/申请红冲",
    "voucher_review": "复核凭证/复核红冲",
}
PAYMENT_LABELS = {"cashier": "出纳", "treasury_approver": "资金审批人"}
FUNDING_LABELS = {
    "payment_maker": "付款制单人（显式资金授权）",
    "payment_approver": "付款审批人（显式资金授权）",
}
VOUCHER_LABELS = {"voucher_maker": "单据凭证制单岗", "voucher_reviewer": "单据凭证复核岗"}

DOCUMENT_TYPES = [
    {
        "key": "document_chain",
        "label": "会计单据链",
        "description": "草稿、编辑、提交、独立复核、作废与证据附件。",
        "capabilities": ["edit", "review"],
    },
    {
        "key": "document_vouchers",
        "label": "单据生成凭证与红冲",
        "description": "单据生成凭证、复核入账、红冲申请与复核。",
        "capabilities": ["voucher_prepare", "voucher_review"],
    },
    {
        "key": "ledgers",
        "label": "欠费结算/付款台账/计提摊销台账",
        "description": "账龄与欠费结算单、付款台账与付款申请制单、计提摊销字典与计划。",
        "capabilities": ["edit"],
    },
    {
        "key": "payment_orders",
        "label": "付款指令与资金审批",
        "description": "按已复核单据制单付款，并由不同账号独立审批放款。",
        "capabilities": ["pay", "approve_payment"],
    },
    {
        "key": "archive_export",
        "label": "账套导出与出档",
        "description": "账簿导出、交付与归档出档；同一账套内导出与复核分离。",
        "capabilities": ["export", "manage"],
    },
]

SEPARATION_RULES = [
    "经办岗（核算/资金/税务）与复核岗（复核主管/独立复核人）不得由同一账号兼任。",
    "已具备基础复核权限的账号不得授予经办岗；已具备编辑权限的账号不得授予复核岗。",
    "复核职责岗仅授予事务所非管理复核员或企业财务岗；管理复核分离开启时，事务所管理者不得授予复核职责岗。",
    "档案管理岗仅授予具备出档资格的事务所复核员或企业财务岗（普通经办/查看账号不能授予）。",
    "出纳与资金审批人不得由同一账号兼任；资金审批人不得兼任经办岗。",
    "出纳不得由具备复核权限的账号担任（含基础复核、复核职责岗、管理者自动管理与临时复核委托）。",
    "账套编辑权、复核权与临时复核委托均不隐含付款制单或付款审批；显式资金授权账套须另行授予 payment_maker / payment_approver。",
    "档案管理岗不得兼任经办、复核、资金或凭证岗位。",
    "同一账套存在档案管理岗时，导出/出档仅由档案管理岗与管理者执行，复核权限不再隐含导出权。",
    "动作层分离：付款制单人与审批人必须不同；单据制单人与复核人必须不同；单据凭证生成人与复核人按复核政策分离（默认独立复核模式拒绝制单人复核本人凭证，单独办理模式为事务所显式配置的既有例外）。",
]


class DutyRoleGrant(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal[
        "accounting_operator",
        "funds_operator",
        "tax_operator",
        "review_supervisor",
        "independent_reviewer",
        "archive_manager",
    ]
    reason: str = Field(min_length=3, max_length=1000)

    @field_validator("reason")
    @classmethod
    def _trim(cls, value: str) -> str:
        return value.strip()


class DutyRoleRevoke(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=3, max_length=1000)

    @field_validator("reason")
    @classmethod
    def _trim(cls, value: str) -> str:
        return value.strip()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class DutyRoleService:
    def __init__(self, db: Database, access: AccessControl | None = None):
        self.db = db
        self.access = access or AccessControl()

    # ------------------------------------------------------------------ reads
    def list(self, actor: Actor, book_id: str) -> dict:
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            rows = conn.execute(
                "SELECT r.*,u.name AS user_name FROM book_duty_roles r "
                "JOIN users u ON u.id=r.user_id WHERE r.book_id=? "
                "ORDER BY r.role,r.user_id,r.granted_at",
                (book_id,),
            ).fetchall()
            archive_managed = self.access.archive_managed(conn, book_id)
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
            "can_grant": bool(book["permissions"].get("manage")),
            "archive_managed": archive_managed,
            "roles_supported": [
                {
                    "value": role,
                    "label": ROLE_LABELS[role],
                    "description": ROLE_DESCRIPTIONS[role],
                    "capabilities": list(ROLE_CAPABILITIES[role]),
                    "capability_labels": [CAPABILITY_LABELS[c] for c in ROLE_CAPABILITIES[role]],
                }
                for role in sorted(DUTY_ROLES)
            ],
        }

    def permission_matrix(self, actor: Actor, book_id: str) -> dict:
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            return self._matrix(conn, actor, book, book_id)

    def _matrix(self, conn, actor: Actor, book: dict, book_id: str) -> dict:
        firm_id = book["firm_id"]
        company_id = book["company_id"]
        separation = self.access.separation_required(conn, firm_id)
        archive_managed = self.access.archive_managed(conn, book_id)
        users = []
        now = delegation_time(conn, _now)
        policy_row = conn.execute(
            "SELECT mode FROM book_funding_policies WHERE book_id=? AND firm_id=?",
            (book_id, firm_id),
        ).fetchone()
        funding_mode = policy_row["mode"] if policy_row else "legacy"
        # Load one book in one snapshot. In particular a former holder of a duty
        # may still be named, but inactive users must never cover a position.
        rows = conn.execute(
            """
            WITH target AS (SELECT id,firm_id,company_id FROM books WHERE id=? AND firm_id=?),
            assignments AS (
              SELECT r.user_id,'duty' AS kind,r.role FROM book_duty_roles r JOIN target t ON t.id=r.book_id AND t.firm_id=r.firm_id WHERE r.state='active'
              UNION ALL SELECT r.user_id,'payment',r.role FROM book_payment_roles r JOIN target t ON t.id=r.book_id AND t.firm_id=r.firm_id WHERE r.state='active'
              UNION ALL SELECT r.user_id,'voucher',r.role FROM book_document_voucher_roles r JOIN target t ON t.id=r.book_id AND t.firm_id=r.firm_id WHERE r.state='active'
              UNION ALL SELECT r.user_id,'funding',r.auth_role FROM book_funding_authorizations r JOIN target t ON t.id=r.book_id AND t.firm_id=r.firm_id WHERE r.state='active'
            ), relief AS (
              SELECT d.to_user_id AS user_id,MIN(d.ends_at) AS ends_at FROM book_review_delegations d
              JOIN target t ON t.id=d.book_id AND t.firm_id=d.firm_id
              WHERE d.status='active' AND d.starts_at<=? AND d.ends_at>? GROUP BY d.to_user_id
            ), access_rows AS (
              SELECT a.user_id,a.role FROM effective_book_access a JOIN target t ON t.id=a.book_id AND t.firm_id=a.firm_id
            ), candidates AS (
              SELECT user_id FROM assignments UNION SELECT user_id FROM access_rows
              UNION SELECT user_id FROM relief
              UNION SELECT m.user_id FROM memberships m JOIN target t ON t.firm_id=m.firm_id WHERE m.role IN ('owner','admin')
            )
            SELECT u.id AS user_id,u.name AS user_name,fm.role AS firm_role,cm.role AS company_role,
                   a.role AS book_role,d.ends_at,r.kind,r.role
            FROM candidates c JOIN users u ON u.id=c.user_id AND u.active=1 CROSS JOIN target t
            LEFT JOIN memberships fm ON fm.user_id=u.id AND fm.firm_id=t.firm_id
            LEFT JOIN company_memberships cm ON cm.user_id=u.id AND cm.company_id=t.company_id
            LEFT JOIN access_rows a ON a.user_id=u.id LEFT JOIN relief d ON d.user_id=u.id
            LEFT JOIN assignments r ON r.user_id=u.id ORDER BY u.name,u.id
            """,
            (book_id, firm_id, now, now),
        ).fetchall()
        named = {}
        for row in rows:
            _, held = named.setdefault(row["user_id"], (row, {}))
            if row["kind"]:
                held.setdefault(row["kind"], set()).add(row["role"])
        for user_id, (info, held) in named.items():
            firm_role, company_role, book_role = (
                info["firm_role"],
                info["company_role"],
                info["book_role"],
            )
            duty_roles, payment_roles, voucher_roles, funding_roles = (
                held.get(k, frozenset()) for k in ("duty", "payment", "voucher", "funding")
            )
            active_relief = not separation and bool(info["ends_at"])
            delegated = self.access.valid_delegation(
                active_relief,
                archive_managed,
                firm_role,
                book_role,
                duty_roles,
                payment_roles,
                voucher_roles,
                funding_roles,
                company_role=company_role,
            )
            conflicts = self._conflicts(
                firm_role,
                book_role,
                company_role,
                separation,
                active_relief,
                duty_roles,
                payment_roles,
                voucher_roles,
            )
            permissions = self.access.permissions(
                firm_role,
                book_role,
                company_role,
                management_review_separation=separation,
                delegated_reviewer=delegated,
                payment_roles=payment_roles,
                voucher_roles=voucher_roles,
                duty_roles=duty_roles,
                archive_managed=archive_managed,
                funding_mode=funding_mode,
                funding_roles=funding_roles,
            )
            users.append(
                {
                    "user_id": user_id,
                    "user_name": info["user_name"],
                    "firm_role": firm_role,
                    "company_role": company_role,
                    "book_role": book_role,
                    "delegated_reviewer": delegated,
                    "duty_roles": [self._role_entry(role, "duty") for role in sorted(duty_roles)],
                    "payment_roles": [
                        {"role": role, "label": PAYMENT_LABELS.get(role, role)}
                        for role in sorted(payment_roles)
                    ],
                    "voucher_roles": [
                        {"role": role, "label": VOUCHER_LABELS.get(role, role)}
                        for role in sorted(voucher_roles)
                    ],
                    "funding_roles": [
                        {"role": role, "label": FUNDING_LABELS.get(role, role)}
                        for role in sorted(funding_roles)
                    ],
                    "capabilities": self.access.unlocked_permissions(permissions, conflicts),
                    "conflicts": conflicts,
                    "delegation_ends_at": info["ends_at"] if delegated else None,
                }
            )
        assigned = any(
            user["capabilities"]["export"]
            and any(role["role"] == "archive_manager" for role in user["duty_roles"])
            for user in users
        )
        return {
            "book_id": book_id,
            "firm_id": firm_id,
            "company": {"id": company_id, "name": book.get("company_name")},
            "archive": {
                "managed": archive_managed,
                "note": (
                    (
                        "已分岗，凭证复核后交有授权的档案员导出。"
                        if assigned
                        else "待安排档案员。复核人不能代为导出，请负责人安排替补。"
                    )
                    if archive_managed
                    else "本账套未设置档案管理岗：沿用既有规则，具备复核权限的账号可导出。"
                ),
            },
            "capability_labels": CAPABILITY_LABELS,
            "duty_roles": [
                {
                    "value": role,
                    "label": ROLE_LABELS[role],
                    "description": ROLE_DESCRIPTIONS[role],
                    "capabilities": list(ROLE_CAPABILITIES[role]),
                    "capability_labels": [CAPABILITY_LABELS[c] for c in ROLE_CAPABILITIES[role]],
                    "conflicts_with": sorted(
                        (DUTY_REVIEWERS if role in DUTY_MAKERS else DUTY_MAKERS)
                        if role != "archive_manager"
                        else (DUTY_ROLES - {"archive_manager"})
                    ),
                }
                for role in sorted(DUTY_ROLES)
            ],
            "document_types": DOCUMENT_TYPES,
            "separation_rules": SEPARATION_RULES,
            "funding": {
                "mode": funding_mode,
                "mode_label": "显式资金授权"
                if funding_mode == "explicit"
                else "历史兼容（legacy）",
                "explicit_requires_grant": True,
                "note": (
                    "本账套要求显式资金授权：付款制单与审批仅授予取得 payment_maker / "
                    "payment_approver 有效授权的账号，编辑、复核与临时委托不隐含资金权限。"
                    if funding_mode == "explicit"
                    else "本账套沿用历史兼容策略：按既有出纳/资金审批岗位与资金经办岗判定；"
                    "改为试点账套时须显式启用资金授权并逐人授予，不批量提权。"
                ),
            },
            "users": users,
            "can_grant": bool(book["permissions"].get("manage")),
            "generated_at": now,
        }

    @staticmethod
    def _role_entry(role: str, kind: str) -> dict:
        if kind == "duty":
            return {
                "role": role,
                "label": ROLE_LABELS.get(role, role),
                "capabilities": list(ROLE_CAPABILITIES.get(role, ())),
            }
        return {"role": role, "label": role}

    @staticmethod
    def _active_roles(conn, table: str, firm_id: str, book_id: str, user_id: str) -> frozenset:
        rows = conn.execute(
            f"SELECT role FROM {table} WHERE book_id=? AND firm_id=? AND user_id=? AND state='active'",
            (book_id, firm_id, user_id),
        ).fetchall()
        return frozenset(row["role"] for row in rows)

    @staticmethod
    def _conflicts(
        firm_role,
        book_role,
        company_role,
        separation,
        delegated,
        duty_roles,
        payment_roles,
        voucher_roles,
    ) -> list[str]:
        conflicts = []
        duty = set(duty_roles)
        maker = bool(duty & DUTY_MAKERS)
        review_duty = bool(duty & DUTY_REVIEWERS)
        archive = "archive_manager" in duty
        base_review = (
            book_role == "reviewer"
            and firm_role in FIRM_REVIEWERS
            and not (firm_role in {"owner", "admin"} and separation)
        ) or delegated
        maker_duty_names = "+".join(ROLE_LABELS[r] for r in sorted(duty & DUTY_MAKERS))
        review_names = "+".join(ROLE_LABELS[r] for r in sorted(duty & DUTY_REVIEWERS))
        if maker and review_duty:
            conflicts.append(f"经办岗（{maker_duty_names}）与复核岗（{review_names}）不得兼任。")
        if maker and base_review:
            conflicts.append("该账号已具备基础复核权限，不得兼任经办岗。")
        if review_duty and not base_review and book_role in {"editor", "reviewer"}:
            conflicts.append("该账号具备编辑权限，与复核岗要求分离。")
        if maker and "treasury_approver" in payment_roles:
            conflicts.append("资金审批人不得兼任经办岗。")
        if review_duty and "cashier" in payment_roles:
            conflicts.append("出纳不得兼任复核岗。")
        elif "cashier" in payment_roles:
            effective = AccessControl.permissions(
                firm_role,
                book_role,
                company_role,
                management_review_separation=separation,
                delegated_reviewer=delegated,
                payment_roles=payment_roles,
                voucher_roles=voucher_roles,
                duty_roles=duty_roles,
            )
            if effective.get("review"):
                conflicts.append("出纳不得由具备复核权限的账号担任（复核与出纳职责必须分离）。")
        if "cashier" in payment_roles and "treasury_approver" in payment_roles:
            conflicts.append("出纳与资金审批人不得由同一账号担任。")
        if archive and (
            duty - {"archive_manager"} or payment_roles or voucher_roles or base_review or delegated
        ):
            conflicts.append("档案管理岗不得兼任经办、复核、资金或凭证岗位。")
        if (
            archive
            and book_role in {"editor", "reviewer"}
            and firm_role in FIRM_EDITORS
            and (base_review or book_role == "reviewer")
        ):
            conflicts.append("档案管理岗不得与复核权限并存。")
        if review_duty and separation and firm_role in FIRM_MANAGERS:
            conflicts.append("管理复核分离已启用，事务所管理者不得担任复核职责岗。")
        company_ledger = not firm_role and company_role in COMPANY_LEDGER_ROLES
        if archive and not (firm_role in FIRM_REVIEWERS or company_ledger):
            conflicts.append("档案管理岗仅由具备出档资格的事务所复核员或企业财务岗担任。")
        return conflicts

    # ----------------------------------------------------------------- writes
    def grant(self, actor: Actor, book_id: str, user_id: str, *, role: str, reason: str) -> dict:
        if role not in DUTY_ROLES:
            raise AccountingError(f"未知的职责岗位：{role}", 422)
        reason = self._validate_reason(reason, "授予职责岗位必须写明理由")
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
                self.access.book(conn, Actor(user_id, actor.firm_id), book_id, "read")
            except AccountingError as denied:
                raise AccountingError(
                    "被授权人还没有这本账的访问授权，请先授予账套访问再加职责岗位", 409
                ) from denied
            existing = conn.execute(
                "SELECT * FROM book_duty_roles WHERE book_id=? AND user_id=? AND role=?",
                (book_id, user_id, role),
            ).fetchone()
            if existing is not None and existing["state"] == "active":
                return self._one(conn, existing["id"], replayed=True)
            self._check_eligibility(conn, actor, book, book_id, user_id, role)
            before_conflicts = set(
                effective_conflicts(
                    conn,
                    firm_id=book["firm_id"],
                    company_id=book["company_id"],
                    book_id=book_id,
                    user_id=user_id,
                    include_scheduled=True,
                )
            )
            if existing is not None:
                conn.execute(
                    "UPDATE book_duty_roles SET state='active',reason=?,granted_by=?,"
                    "granted_at=?,revoked_by=NULL,revoked_at=NULL WHERE id=?",
                    (reason, actor.user_id, _now(), existing["id"]),
                )
                _reject_new_conflicts(
                    conn,
                    firm_id=book["firm_id"],
                    company_id=book["company_id"],
                    book_id=book_id,
                    user_id=user_id,
                    before=before_conflicts,
                    subject="授予职责岗位",
                )
                self._audit(conn, actor, book, "duty_role.grant", existing["id"], role, reason)
                return self._one(conn, existing["id"], replayed=False)
            identifier = uuid4().hex
            conn.execute(
                "INSERT INTO book_duty_roles(id,firm_id,company_id,book_id,user_id,"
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
            _reject_new_conflicts(
                conn,
                firm_id=book["firm_id"],
                company_id=book["company_id"],
                book_id=book_id,
                user_id=user_id,
                before=before_conflicts,
                subject="授予职责岗位",
            )
            self._audit(conn, actor, book, "duty_role.grant", identifier, role, reason)
            return self._one(conn, identifier, replayed=False)

    def revoke(self, actor: Actor, book_id: str, role_id: str, *, reason: str) -> dict:
        reason = self._validate_reason(reason, "撤销职责岗位必须写明理由")
        company_id = self._company(actor, book_id)
        with self.db.transaction(
            actor=actor, company_id=company_id, write=True, write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            self._require_manager(conn, actor, book, company_id)
            row = conn.execute(
                "SELECT * FROM book_duty_roles WHERE id=? AND book_id=?",
                (role_id, book_id),
            ).fetchone()
            if row is None:
                raise AccountingError("职责岗位授权不存在或不属于当前账套", 404)
            if row["state"] != "active":
                return self._one(conn, role_id, replayed=True)
            conn.execute(
                "UPDATE book_duty_roles SET state='revoked',revoked_by=?,revoked_at=?,"
                "reason=? WHERE id=? AND state='active'",
                (actor.user_id, _now(), reason, role_id),
            )
            self._audit(conn, actor, book, "duty_role.revoke", role_id, row["role"], reason)
            return self._one(conn, role_id, replayed=False)

    def _check_eligibility(
        self, conn, actor: Actor, book: dict, book_id: str, user_id: str, role: str
    ) -> None:
        target = Actor(user_id, actor.firm_id)
        firm_row = conn.execute(
            "SELECT role FROM memberships WHERE firm_id=? AND user_id=?",
            (book["firm_id"], user_id),
        ).fetchone()
        company_row = conn.execute(
            "SELECT role FROM company_memberships WHERE company_id=? AND user_id=?",
            (book["company_id"], user_id),
        ).fetchone()
        role_row = conn.execute(
            "SELECT role FROM effective_book_access WHERE book_id=? AND firm_id=? AND user_id=?",
            (book_id, book["firm_id"], user_id),
        ).fetchone()
        firm_role = firm_row["role"] if firm_row else None
        company_role = company_row["role"] if company_row else None
        book_role = role_row["role"] if role_row else None
        company_ledger = not firm_role and company_role in COMPANY_LEDGER_ROLES
        reviewer_principal = firm_role in FIRM_REVIEWERS or company_ledger
        editor_principal = firm_role in FIRM_EDITORS or company_ledger
        separation = self.access.separation_required(conn, book["firm_id"])
        delegated = (
            self.access.active_review_delegation(
                conn, target, book_id, management_review_separation=separation
            )
            is not None
        )
        base = self.access.permissions(
            firm_role,
            book_role,
            company_role,
            management_review_separation=separation,
            delegated_reviewer=delegated,
            payment_roles=(),
            voucher_roles=(),
            duty_roles=(),
            archive_managed=False,
        )
        duties = self.access.duty_roles(conn, target, book_id)
        payments = self.access.payment_roles(conn, target, book_id)
        vouchers = self.access.voucher_roles(conn, target, book_id)
        if role in DUTY_MAKERS:
            if not editor_principal:
                raise AccountingError(
                    "被授权人不具备这本账的经办基础权限，不能授予经办职责岗位", 409
                )
            if base["review"] or duties & DUTY_REVIEWERS:
                raise AccountingError("经办职责岗位不得授予已具备复核权限或复核岗位的账号", 409)
            if "treasury_approver" in payments or "voucher_reviewer" in vouchers:
                raise AccountingError("该账号已承担复核或资金审批岗位，不能再授予经办职责岗位", 409)
            if "archive_manager" in duties:
                raise AccountingError("档案管理岗位必须与经办职责岗位分离，不能在同一账号兼任", 409)
        elif role in DUTY_REVIEWERS:
            if not reviewer_principal:
                raise AccountingError(
                    "被授权人不具备这本账的复核基础权限，不能授予复核职责岗位", 409
                )
            if separation and firm_role in FIRM_MANAGERS:
                raise AccountingError("管理复核分离已启用，事务所管理者不得授予复核职责岗位", 409)
            if base["edit"] or duties & DUTY_MAKERS:
                raise AccountingError(
                    "复核职责岗位必须与经办职责分离，不得授予已具备编辑权限或经办岗位的账号", 409
                )
            if "cashier" in payments or "voucher_maker" in vouchers:
                raise AccountingError("该账号已承担出纳或凭证制单岗位，不能再授予复核职责岗位", 409)
            if "archive_manager" in duties:
                raise AccountingError("档案管理岗位必须与复核职责岗位分离，不能在同一账号兼任", 409)
        else:  # archive_manager
            if not (firm_role in FIRM_REVIEWERS or company_ledger):
                raise AccountingError(
                    "档案管理岗位要求被授权人具备事务所复核员或企业财务岗的出档资格", 409
                )
            if base["review"] or base["edit"] or bool(duties) or bool(payments) or bool(vouchers):
                raise AccountingError("档案管理岗位必须与经办、复核、资金和凭证岗位分离", 409)

    # ---------------------------------------------------------------- helpers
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
            raise AccountingError("需要事务所企业管理者或企业管理员权限才能授予或撤销职责岗位", 403)

    def _one(self, conn, role_id: str, *, replayed: bool) -> dict:
        row = conn.execute(
            "SELECT r.*,u.name AS user_name FROM book_duty_roles r "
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


def effective_conflicts(
    conn,
    *,
    firm_id: str,
    company_id: str,
    book_id: str,
    user_id: str,
    force_delegated: bool = False,
    include_scheduled: bool = False,
) -> list[str]:
    """计算该账号在账套内当前的有效职责冲突（读取当前数据库有效授权）。"""
    firm_row = conn.execute(
        "SELECT role FROM memberships WHERE firm_id=? AND user_id=?", (firm_id, user_id)
    ).fetchone()
    company_row = conn.execute(
        "SELECT role FROM company_memberships WHERE company_id=? AND user_id=?",
        (company_id, user_id),
    ).fetchone()
    book_row = conn.execute(
        "SELECT role FROM effective_book_access WHERE book_id=? AND firm_id=? AND user_id=?",
        (book_id, firm_id, user_id),
    ).fetchone()
    sep_row = conn.execute(
        "SELECT management_review_separation FROM firm_review_controls WHERE firm_id=?",
        (firm_id,),
    ).fetchone()
    separation = bool(sep_row and sep_row[0])
    now = delegation_time(conn, _now)
    delegated = False
    if force_delegated:
        delegated = True
    elif not separation:
        if include_scheduled:
            # 授权/改权预检：已批准但尚未开始的定时复核替补也会在生效时取得复核权，
            # 因此授予其他互斥岗位时须提前按“替补将生效”计算。
            delegated = (
                conn.execute(
                    "SELECT 1 FROM book_review_delegations WHERE firm_id=? AND book_id=? "
                    "AND to_user_id=? AND status='active' AND ends_at>?",
                    (firm_id, book_id, user_id, now),
                ).fetchone()
                is not None
            )
        else:
            delegated = (
                conn.execute(
                    "SELECT 1 FROM book_review_delegations WHERE firm_id=? AND book_id=? "
                    "AND to_user_id=? AND status='active' AND starts_at<=? AND ends_at>?",
                    (firm_id, book_id, user_id, now, now),
                ).fetchone()
                is not None
            )

    def _active(table: str) -> frozenset:
        rows = conn.execute(
            f"SELECT role FROM {table} WHERE book_id=? AND firm_id=? AND user_id=? AND state='active'",
            (book_id, firm_id, user_id),
        ).fetchall()
        return frozenset(row["role"] for row in rows)

    return DutyRoleService._conflicts(
        firm_row["role"] if firm_row else None,
        book_row["role"] if book_row else None,
        company_row["role"] if company_row else None,
        separation,
        delegated,
        _active("book_duty_roles"),
        _active("book_payment_roles"),
        _active("book_document_voucher_roles"),
    )


def _reject_new_conflicts(
    conn,
    *,
    firm_id: str,
    company_id: str,
    book_id: str,
    user_id: str,
    before: set[str],
    subject: str,
) -> None:
    after = effective_conflicts(
        conn,
        firm_id=firm_id,
        company_id=company_id,
        book_id=book_id,
        user_id=user_id,
        include_scheduled=True,
    )
    added = [item for item in after if item not in before]
    if added:
        raise AccountingError(
            f"{subject}后该账号在账套内形成职责冲突（{'；'.join(added)}），请先撤销冲突岗位",
            409,
        )
