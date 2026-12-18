"""G1 行业模板包服务：模板版本、评审、脱敏验证、真实落地与试点核对。

所有落地动作调用现有正式服务：
- 期初政策/科目/期初包/冻结/绑定：OpeningService 与 PostingService.bind_opening
- 计提字典：AccrualLedgerService
- 岗位蓝图：DocumentVoucherRoleService / PaymentRoleService / DutyRoleService
- 单据试点：DocumentService 的草稿→提交→独立复核→生成凭证→复核入账
- 账务权威切换：TplusService.switch_authority（带显式确认与前置检查）

模板配置不自动审批、不自动过账、不写入税率，也不直接插入凭证或期初行。
"""

from __future__ import annotations

from hashlib import sha256
import json
from uuid import uuid4

from ..accounting.access import AccessControl
from ..accounting.database import Database
from ..accounting.domain import AccountingError, Actor
from ..accounting.duty_roles import DutyRoleService
from ..accounting.invariants import money_to_cents
from ..accounting.service import now
from ..documents.accrual_ledger import AccrualDictionaryCreate, AccrualLedgerService
from ..documents.models import (
    DocumentCreate,
    DocumentLineInput,
)
from ..documents.roles import DocumentVoucherRoleService
from ..documents.service import DocumentService
from ..opening.models import (
    AccountCreate,
    OpeningCommand,
    OpeningImport,
    OpeningLineInput,
    OpeningPackageCreate,
    PolicyCreate,
)
from ..opening.service import OpeningService
from ..posting.models import OpeningBind
from ..posting.service import PostingService
from ..tplus.models import AuthoritySwitchRequest
from ..tplus.service import TplusService
from ..treasury.roles import PaymentRoleService
from .models import (
    FORBIDDEN_KEYS,
    ApplicationAuthoritySwitch,
    ApplicationConfirm,
    ApplicationCreate,
    ApplicationPilotCheck,
    ApplicationPrepare,
    TemplatePackCreate,
    TemplatePackReview,
    TemplatePackSubmit,
)

PACK_STATUS_LABELS = {
    "draft": "草稿",
    "submitted": "待评审",
    "published": "已发布",
    "rejected": "已驳回",
    "superseded": "已替代",
}
APPLICATION_STATUS_LABELS = {
    "validated": "已脱敏验证（尚未写入账套）",
    "prepared": "已按模板准备（待另一名管理人确认）",
    "confirmed": "已确认落地",
    "pilot_passed": "合成并跑已通过",
    "completed": "已完成",
    "blocked": "已阻塞",
}


def _canonical(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _digest(value) -> str:
    return sha256(_canonical(value).encode("utf-8")).hexdigest()


def _walk_keys(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield str(key)
            yield from _walk_keys(item)
    elif isinstance(value, list):
        for item in value:
            yield from _walk_keys(item)


def _add_months(period: str, months: int) -> str:
    year = int(period[:4])
    month = int(period[5:7])
    total = year * 12 + (month - 1) + int(months)
    return f"{total // 12:04d}-{total % 12 + 1:02d}"


def _reason(prefix: str, reason: str) -> str:
    return f"{prefix}：{reason}"[:1000]


class IndustryTemplateService:
    def __init__(self, db: Database, access: AccessControl | None = None):
        self.db = db
        self.access = access or AccessControl()

    # ------------------------------------------------------------- helpers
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
                json.dumps(details, ensure_ascii=False, sort_keys=True),
                now(),
            ),
        )

    @staticmethod
    def _pack_view(row, *, replayed: bool = False) -> dict:
        def _load(text):
            try:
                return json.loads(text or "{}")
            except (TypeError, ValueError):
                return {}

        return {
            "id": row["id"],
            "firm_id": row["firm_id"],
            "template_key": row["template_key"],
            "version": int(row["version"]),
            "status": row["status"],
            "status_label": PACK_STATUS_LABELS.get(row["status"], row["status"]),
            "title": row["title"],
            "summary": row["summary"],
            "data_classification": row["data_classification"],
            "authorization_ref": row["authorization_ref"],
            "note": row["note"],
            "config": _load(row["config_json"]),
            "config_sha256": row["config_sha256"],
            "supersedes_version": row["supersedes_version"],
            "created_by": row["created_by"],
            "created_at": row["created_at"],
            "submitted_by": row["submitted_by"],
            "submitted_at": row["submitted_at"],
            "reviewed_by": row["reviewed_by"],
            "reviewed_at": row["reviewed_at"],
            "review_note": row["review_note"],
            "replayed": bool(replayed),
        }

    @staticmethod
    def _application_view(row, *, replayed: bool = False) -> dict:
        def _load(text):
            try:
                return json.loads(text or "{}")
            except (TypeError, ValueError):
                return {}

        return {
            "id": row["id"],
            "firm_id": row["firm_id"],
            "company_id": row["company_id"],
            "book_id": row["book_id"],
            "pack_id": row["pack_id"],
            "template_key": row["template_key"],
            "pack_version": int(row["pack_version"]),
            "pack_sha256": row["pack_sha256"],
            "status": row["status"],
            "status_label": APPLICATION_STATUS_LABELS.get(row["status"], row["status"]),
            "target_authority": row["target_authority"],
            "idempotency_key": row["idempotency_key"],
            "validation": _load(row["validation_json"]),
            "prepare": _load(row["prepare_json"]),
            "pilot": _load(row["pilot_json"]),
            "authority_switch": _load(row["authority_switch_json"]),
            "blocked_reason": row["blocked_reason"],
            "note": row["note"],
            "created_by": row["created_by"],
            "created_at": row["created_at"],
            "prepared_by": row["prepared_by"],
            "prepared_at": row["prepared_at"],
            "confirmed_by": row["confirmed_by"],
            "confirmed_at": row["confirmed_at"],
            "updated_at": row["updated_at"],
            "replayed": bool(replayed),
        }

    @staticmethod
    def _marker(application_id: str) -> str:
        return f"G1-{application_id[:8]}"

    def _pack_row(self, conn, actor, pack_id):
        row = conn.execute(
            "SELECT * FROM industry_template_packs WHERE id=? AND firm_id=?",
            (pack_id, actor.firm_id),
        ).fetchone()
        if not row:
            raise AccountingError("行业模板包不存在或无权访问", 404)
        return row

    def _application_row(self, conn, actor, application_id):
        row = conn.execute(
            "SELECT * FROM industry_template_applications WHERE id=? AND firm_id=?",
            (application_id, actor.firm_id),
        ).fetchone()
        if not row:
            raise AccountingError("行业模板应用不存在或无权访问", 404)
        return row

    def _published_pack(self, conn, actor, template_key):
        row = conn.execute(
            "SELECT * FROM industry_template_packs WHERE firm_id=? AND template_key=? "
            "AND status='published' ORDER BY version DESC",
            (actor.firm_id, template_key),
        ).fetchone()
        if not row:
            raise AccountingError("该模板编码还没有已发布版本，不能应用于账套", 409)
        return row

    @staticmethod
    def _forbidden_in(config: dict) -> list[str]:
        return sorted(FORBIDDEN_KEYS.intersection(_walk_keys(config)))

    # --------------------------------------------------------- template packs
    def create_pack(self, actor: Actor, payload: TemplatePackCreate) -> dict:
        config = payload.config.model_dump()
        forbidden = self._forbidden_in(config)
        if forbidden:
            raise AccountingError("行业模板不能包含可执行字段：" + "、".join(forbidden), 422)
        with self.db.transaction(write=True, actor=actor, write_scope="global") as conn:
            self.access.require_user(conn, actor.user_id)
            self.access.require_manager(conn, actor)
            latest = conn.execute(
                "SELECT * FROM industry_template_packs WHERE firm_id=? AND template_key=? "
                "ORDER BY version DESC",
                (actor.firm_id, payload.template_key),
            ).fetchone()
            if latest is not None and latest["status"] in ("draft", "submitted"):
                raise AccountingError(
                    "该模板编码已有草稿或待评审版本，请先完成评审再创建新版本", 409
                )
            version = int(latest["version"]) + 1 if latest else 1
            supersedes = None
            if latest is not None:
                published = conn.execute(
                    "SELECT version FROM industry_template_packs WHERE firm_id=? AND template_key=? "
                    "AND status='published'",
                    (actor.firm_id, payload.template_key),
                ).fetchone()
                supersedes = int(published["version"]) if published else None
            stamp = now()
            pack_id = uuid4().hex
            conn.execute(
                "INSERT INTO industry_template_packs(id,firm_id,template_key,version,status,"
                "title,summary,data_classification,authorization_ref,note,config_json,"
                "config_sha256,supersedes_version,created_by,created_at) "
                "VALUES(?,?,?,?,'draft',?,?,?,?,?,?,?,?,?,?)",
                (
                    pack_id,
                    actor.firm_id,
                    payload.template_key,
                    version,
                    payload.title,
                    payload.summary,
                    payload.data_classification,
                    payload.authorization_ref.strip(),
                    payload.note,
                    _canonical(config),
                    _digest(config),
                    supersedes,
                    actor.user_id,
                    stamp,
                ),
            )
            self._audit(
                conn,
                actor,
                None,
                "industry_template.pack.create",
                pack_id,
                {
                    "template_key": payload.template_key,
                    "version": version,
                    "config_sha256": _digest(config),
                    "reason": payload.reason,
                },
            )
            row = conn.execute(
                "SELECT * FROM industry_template_packs WHERE id=?", (pack_id,)
            ).fetchone()
            return self._pack_view(row, replayed=False)

    def submit_pack(self, actor: Actor, pack_id: str, payload: TemplatePackSubmit) -> dict:
        with self.db.transaction(write=True, actor=actor, write_scope="global") as conn:
            self.access.require_user(conn, actor.user_id)
            self.access.require_manager(conn, actor)
            row = self._pack_row(conn, actor, pack_id)
            if row["status"] != "draft":
                raise AccountingError(
                    f"只有草稿状态的模板包可以提交评审，当前状态：{row['status']}", 409
                )
            if int(row["version"]) != payload.expected_version:
                raise AccountingError("模板包版本已变更，请刷新后重试", 409)
            stamp = now()
            conn.execute(
                "UPDATE industry_template_packs SET status='submitted',submitted_by=?,"
                "submitted_at=? WHERE id=?",
                (actor.user_id, stamp, pack_id),
            )
            self._audit(
                conn,
                actor,
                None,
                "industry_template.pack.submit",
                pack_id,
                {"version": int(row["version"]), "reason": payload.reason},
            )
            row = conn.execute(
                "SELECT * FROM industry_template_packs WHERE id=?", (pack_id,)
            ).fetchone()
            return self._pack_view(row)

    def review_pack(self, actor: Actor, pack_id: str, payload: TemplatePackReview) -> dict:
        with self.db.transaction(write=True, actor=actor, write_scope="global") as conn:
            self.access.require_user(conn, actor.user_id)
            self.access.require_manager(conn, actor)
            row = self._pack_row(conn, actor, pack_id)
            if row["status"] != "submitted":
                raise AccountingError(
                    f"只有待评审状态的模板包可以评审，当前状态：{row['status']}", 409
                )
            if int(row["version"]) != payload.expected_version:
                raise AccountingError("模板包版本已变更，请刷新后重试", 409)
            if actor.user_id == row["created_by"]:
                raise AccountingError("行业模板包评审必须由另一名事务所管理员完成", 409)
            stamp = now()
            if payload.decision == "publish":
                conn.execute(
                    "UPDATE industry_template_packs SET status='superseded' "
                    "WHERE firm_id=? AND template_key=? AND status='published'",
                    (actor.firm_id, row["template_key"]),
                )
                new_status = "published"
            else:
                new_status = "rejected"
            conn.execute(
                "UPDATE industry_template_packs SET status=?,reviewed_by=?,reviewed_at=?,"
                "review_note=? WHERE id=?",
                (new_status, actor.user_id, stamp, payload.note, pack_id),
            )
            self._audit(
                conn,
                actor,
                None,
                "industry_template.pack.review",
                pack_id,
                {
                    "version": int(row["version"]),
                    "decision": payload.decision,
                    "note": payload.note,
                },
            )
            row = conn.execute(
                "SELECT * FROM industry_template_packs WHERE id=?", (pack_id,)
            ).fetchone()
            return self._pack_view(row)

    def get_pack(self, actor: Actor, pack_id: str) -> dict:
        with self.db.transaction(actor=actor) as conn:
            self.access.require_user(conn, actor.user_id)
            row = self._pack_row(conn, actor, pack_id)
            return self._pack_view(row)

    def list_packs(
        self,
        actor: Actor,
        *,
        template_key: str | None = None,
        status: str | None = None,
    ) -> dict:
        with self.db.transaction(actor=actor) as conn:
            self.access.require_user(conn, actor.user_id)
            sql = "SELECT * FROM industry_template_packs WHERE firm_id=?"
            params: list = [actor.firm_id]
            if template_key:
                sql += " AND template_key=?"
                params.append(template_key)
            if status:
                sql += " AND status=?"
                params.append(status)
            sql += " ORDER BY template_key, version DESC"
            rows = conn.execute(sql, params).fetchall()
            return {"items": [self._pack_view(row) for row in rows], "total": len(rows)}

    # ------------------------------------------------------------ applications
    def _validation(self, conn, actor, book, pack) -> dict:
        config = json.loads(pack["config_json"])
        ledger = conn.execute(
            "SELECT ledger_id FROM ledger_periods WHERE book_id=? AND period=?",
            (book["id"], book["period"]),
        ).fetchone()
        if not ledger:
            raise AccountingError("账套尚未绑定长期账套期间，不能应用行业模板", 409)
        ledger_id = ledger["ledger_id"]

        if conn.execute(
            "SELECT 1 FROM accounting_policies WHERE ledger_id=? AND status='active'",
            (ledger_id,),
        ).fetchone():
            raise AccountingError(
                "该账套的长期账套已有生效政策，行业模板只能应用于尚未配置的新账套", 409
            )
        if conn.execute(
            "SELECT 1 FROM opening_packages WHERE ledger_id=? AND target_period=?",
            (ledger_id, book["period"]),
        ).fetchone():
            raise AccountingError("该账套期间已存在期初包，行业模板不能重复落地", 409)
        if conn.execute(
            "SELECT 1 FROM opening_bindings WHERE book_id=? AND status='active'",
            (book["id"],),
        ).fetchone():
            raise AccountingError("该账套已绑定正式期初，行业模板只应用于尚未绑定期初的新账套", 409)
        for account in config["accounts"]:
            if conn.execute(
                "SELECT 1 FROM ledger_accounts a JOIN ledger_account_versions v "
                "ON v.account_id=a.id AND v.version=a.current_version "
                "WHERE a.ledger_id=? AND v.code=?",
                (ledger_id, account["code"]),
            ).fetchone():
                raise AccountingError(f"模板科目已存在于账套：{account['code']}", 409)
        for dictionary in config["accrual_dictionaries"]:
            if conn.execute(
                "SELECT 1 FROM accrual_dictionaries WHERE book_id=? AND code=?",
                (book["id"], dictionary["code"]),
            ).fetchone():
                raise AccountingError(f"计提字典编码已存在：{dictionary['code']}", 409)

        role_members: dict[str, list[str]] = {}
        for grant in config["role_grants"]:
            base_role = grant["base_role"]
            members = [
                row["user_id"]
                for row in conn.execute(
                    "SELECT user_id FROM book_access WHERE book_id=? AND firm_id=? AND role=? "
                    "ORDER BY user_id",
                    (book["id"], actor.firm_id, base_role),
                ).fetchall()
            ]
            if not members:
                raise AccountingError(
                    f"岗位蓝图 {grant['role']} 需要至少一名账套基础角色为 {base_role} 的成员", 409
                )
            role_members.setdefault(base_role, sorted(set(members)))
        return {
            "ok": True,
            "template_key": pack["template_key"],
            "pack_id": pack["id"],
            "pack_version": int(pack["version"]),
            "pack_sha256": pack["config_sha256"],
            "industry": {
                "code": config["industry_code"],
                "name": config["industry_name"],
            },
            "data_classification": pack["data_classification"],
            "authorization_ref": pack["authorization_ref"],
            "book": {
                "id": book["id"],
                "period": book["period"],
                "period_status": book["period_status"],
            },
            "ledger_id": ledger_id,
            "counts": {
                "accounts": len(config["accounts"]),
                "document_templates": len(config["document_templates"]),
                "accrual_dictionaries": len(config["accrual_dictionaries"]),
                "tax_references": len(config["tax_basis"]),
                "role_grants": len(config["role_grants"]),
                "opening_lines": len(config["opening_migration"]),
                "reconciliation_rules": len(config["reconciliation_rules"]),
            },
            "role_members": role_members,
            "checks": {
                "pack_published": pack["status"] == "published",
                "book_open": book["period_status"] == "open",
                "policy_absent": True,
                "accounts_absent": True,
                "opening_absent": True,
            },
            "tax_policy_note": "仅登记税种口径引用，不写入税率，不计算税额",
            "reconciliation_note": "对账规则仅声明，执行沿用既有固定引擎与人工复核",
            "validated_at": now(),
        }

    def create_application(self, actor: Actor, payload: ApplicationCreate) -> dict:
        with self.db.transaction(actor=actor) as conn:
            self.access.require_user(conn, actor.user_id)
            book = self.access.book(conn, actor, payload.book_id, "manage")
        company_id = book["company_id"]
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            self.access.require_user(conn, actor.user_id)
            self.access.require_manager(conn, actor)
            book = self.access.book(conn, actor, payload.book_id, "manage")
            if book["period_status"] != "open":
                raise AccountingError("账套期间已关闭，不能应用行业模板", 409)
            existing = conn.execute(
                "SELECT * FROM industry_template_applications WHERE firm_id=? AND book_id=?",
                (actor.firm_id, payload.book_id),
            ).fetchone()
            if existing is not None:
                if (
                    existing["idempotency_key"] == payload.idempotency_key
                    and existing["template_key"] == payload.template_key
                ):
                    return self._application_view(existing, replayed=True)
                raise AccountingError(
                    "该账套已存在行业模板应用记录，同一个账套只能应用一个模板包一次", 409
                )
            pack = self._published_pack(conn, actor, payload.template_key)
            validation = self._validation(conn, actor, book, pack)
            if not all(validation["checks"].values()):
                raise AccountingError("脱敏验证检查未全部通过，不能创建模板应用", 409)
            stamp = now()
            app_id = uuid4().hex
            conn.execute(
                "INSERT INTO industry_template_applications(id,firm_id,company_id,book_id,"
                "pack_id,template_key,pack_version,pack_sha256,status,target_authority,"
                "idempotency_key,validation_json,note,created_by,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,'validated',?,?,?,?,?,?,?)",
                (
                    app_id,
                    actor.firm_id,
                    company_id,
                    book["id"],
                    pack["id"],
                    pack["template_key"],
                    int(pack["version"]),
                    pack["config_sha256"],
                    payload.target_authority,
                    payload.idempotency_key,
                    _canonical(validation),
                    payload.note,
                    actor.user_id,
                    stamp,
                    stamp,
                ),
            )
            self._audit(
                conn,
                actor,
                book["id"],
                "industry_template.application.create",
                app_id,
                {
                    "template_key": pack["template_key"],
                    "pack_version": int(pack["version"]),
                    "pack_sha256": pack["config_sha256"],
                    "reason": payload.reason,
                },
            )
            row = conn.execute(
                "SELECT * FROM industry_template_applications WHERE id=?", (app_id,)
            ).fetchone()
            return self._application_view(row, replayed=False)

    def get_application(self, actor: Actor, application_id: str) -> dict:
        with self.db.transaction(actor=actor) as conn:
            self.access.require_user(conn, actor.user_id)
            self.access.require_manager(conn, actor)
            return self._application_view(self._application_row(conn, actor, application_id))

    def list_applications(self, actor: Actor, *, book_id: str | None = None) -> dict:
        with self.db.transaction(actor=actor) as conn:
            self.access.require_user(conn, actor.user_id)
            self.access.require_manager(conn, actor)
            sql = "SELECT * FROM industry_template_applications WHERE firm_id=?"
            params: list = [actor.firm_id]
            if book_id:
                sql += " AND book_id=?"
                params.append(book_id)
            sql += " ORDER BY created_at DESC, id DESC"
            rows = conn.execute(sql, params).fetchall()
            return {"items": [self._application_view(row) for row in rows], "total": len(rows)}

    def prepare_application(
        self, actor: Actor, application_id: str, payload: ApplicationPrepare
    ) -> dict:
        with self.db.transaction(actor=actor) as conn:
            self.access.require_user(conn, actor.user_id)
            self.access.require_manager(conn, actor)
            app_row = self._application_row(conn, actor, application_id)
            book = self.access.book(conn, actor, app_row["book_id"], "manage")
            if book["period_status"] != "open":
                raise AccountingError("账套期间已关闭，不能按模板准备账套", 409)
            if app_row["status"] != "validated":
                raise AccountingError(
                    f"只有已验证状态的应用可以执行模板准备，当前状态：{app_row['status']}", 409
                )
            pack = self._pack_row(conn, actor, app_row["pack_id"])
            if pack["status"] != "published":
                raise AccountingError("模板包已不是发布状态，不能继续应用", 409)
        config = json.loads(pack["config_json"])
        validation = json.loads(app_row["validation_json"])
        ledger_id = validation["ledger_id"]
        book_id = book["id"]
        period = book["period"]
        year = period[:4]
        policy_cfg = config["policy"]
        start_month = int(policy_cfg.get("fiscal_year_start_month") or 1)
        effective_from = f"{year}-{start_month:02d}"
        effective_to = _add_months(effective_from, 11)
        template_prefix = f"G1 行业模板 {app_row['template_key']} v{app_row['pack_version']}"

        opening = OpeningService(self.db)
        policy = opening.create_policy(
            actor,
            PolicyCreate(
                ledger_id=ledger_id,
                standard_kind=policy_cfg["standard_kind"],
                taxpayer_kind=policy_cfg["taxpayer_kind"],
                formal_book_system=policy_cfg["formal_book_system"],
                formal_book_system_name=policy_cfg.get("formal_book_system_name", ""),
                industry=config["industry_name"][:120],
                fiscal_year_start_month=start_month,
                effective_from=effective_from,
                effective_to=effective_to,
                is_synthetic=pack["data_classification"] == "synthetic",
                reason=_reason(template_prefix + " 政策", payload.reason),
            ),
        )
        accounts = {}
        for entry in config["accounts"]:
            accounts[entry["code"]] = dict(
                opening.create_account(
                    actor,
                    AccountCreate(
                        ledger_id=ledger_id,
                        code=entry["code"],
                        name=entry["name"],
                        category=entry["category"],
                        normal_balance=entry["normal_balance"],
                        auxiliary_requirements=list(entry.get("auxiliary_requirements") or []),
                        effective_from=effective_from,
                        effective_to=effective_to,
                        reason=_reason(template_prefix + " 科目", payload.reason),
                    ),
                )
            )
        package = opening.create_package(
            actor,
            OpeningPackageCreate(
                ledger_id=ledger_id,
                target_period=period,
                policy_id=policy["id"],
            ),
        )
        provided = {line["account_code"]: line for line in config["opening_migration"]}
        lines = []
        for code, account in accounts.items():
            line = provided.get(code, {})
            lines.append(
                OpeningLineInput(
                    account_id=account["id"],
                    account_version=int(
                        account.get("version") or account.get("current_version") or 1
                    ),
                    year_opening=line.get("year_opening", "0.00"),
                    ytd_debit=line.get("ytd_debit", "0.00"),
                    ytd_credit=line.get("ytd_credit", "0.00"),
                    opening=line.get("opening", "0.00"),
                )
            )
        version_view = opening.import_version(
            actor,
            package["package"]["id"],
            OpeningImport(
                idempotency_key=f"g1-{application_id}",
                reason=_reason(template_prefix + " 期初", payload.reason),
                lines=lines,
            ),
        )
        version_id = version_view["version"]["id"]
        version_no = int(version_view["version"]["version"])
        opening.validate_version(actor, version_id)
        opening.submit_version(
            actor,
            version_id,
            OpeningCommand(
                expected_version=version_no,
                reason=_reason(template_prefix + " 提交期初", payload.reason),
            ),
        )

        accrual = AccrualLedgerService(self.db, DocumentService(self.db))
        dictionaries = []
        for entry in config["accrual_dictionaries"]:
            created = accrual.create_dictionary(
                actor,
                book_id,
                AccrualDictionaryCreate(
                    code=entry["code"],
                    name=entry["name"],
                    category=entry["category"],
                    description=entry.get("description", ""),
                    note=entry.get("note", ""),
                    method=entry["method"],
                    total_amount=entry["total_amount"],
                    period_count=int(entry["period_count"]),
                    effective_from=period,
                    effective_to=_add_months(period, int(entry["period_count"]) - 1),
                    debit_account_code=entry["debit_account_code"],
                    credit_account_code=entry["credit_account_code"],
                    mapping_template_code="",
                ),
            )
            dictionary_id = created["dictionary"]["id"]
            accrual.change_dictionary_status(actor, book_id, dictionary_id, "activate")
            dictionaries.append(
                {
                    "code": entry["code"],
                    "dictionary_id": dictionary_id,
                    "name": entry["name"],
                }
            )

        voucher_roles = DocumentVoucherRoleService(self.db)
        payment_roles = PaymentRoleService(self.db)
        duty_roles = DutyRoleService(self.db)
        role_grants = []
        for grant in config["role_grants"]:
            base_role = grant["base_role"]
            for user_id in validation.get("role_members", {}).get(base_role, []):
                kwargs = {
                    "role": grant["role"],
                    "reason": _reason(template_prefix + " 岗位", payload.reason),
                }
                if grant["system"] == "document_voucher":
                    voucher_roles.grant(actor, book_id, user_id, **kwargs)
                elif grant["system"] == "payment":
                    payment_roles.grant(actor, book_id, user_id, **kwargs)
                else:
                    duty_roles.grant(actor, book_id, user_id, **kwargs)
                role_grants.append(
                    {
                        "system": grant["system"],
                        "base_role": base_role,
                        "role": grant["role"],
                        "user_id": user_id,
                    }
                )

        prepare = {
            "template_key": app_row["template_key"],
            "pack_version": int(app_row["pack_version"]),
            "policy": {"id": policy["id"], "version": int(policy.get("version") or 1)},
            "accounts": {
                code: {
                    "id": account["id"],
                    "version": int(account.get("version") or account.get("current_version") or 1),
                }
                for code, account in accounts.items()
            },
            "opening": {
                "package_id": package["package"]["id"],
                "version_id": version_id,
                "version_no": version_no,
            },
            "accrual_dictionaries": dictionaries,
            "role_grants": role_grants,
            "tax_references": config["tax_basis"],
            "reconciliation_rules": config["reconciliation_rules"],
            "prepared_at": now(),
            "prepared_by": actor.user_id,
            "reason": payload.reason,
        }
        with self.db.transaction(
            write=True, actor=actor, company_id=book["company_id"], write_scope="company"
        ) as conn:
            current = self._application_row(conn, actor, application_id)
            if current["status"] != "validated":
                raise AccountingError(
                    f"应用状态已变更（{current['status']}），不能重复执行模板准备", 409
                )
            stamp = now()
            conn.execute(
                "UPDATE industry_template_applications SET status='prepared',prepared_by=?,"
                "prepared_at=?,prepare_json=?,updated_at=? WHERE id=?",
                (actor.user_id, stamp, _canonical(prepare), stamp, application_id),
            )
            self._audit(
                conn,
                actor,
                book_id,
                "industry_template.application.prepare",
                application_id,
                {
                    "policy_id": policy["id"],
                    "opening_version_id": version_id,
                    "accrual_dictionaries": [item["code"] for item in dictionaries],
                    "role_grants": len(role_grants),
                    "reason": payload.reason,
                },
            )
            row = conn.execute(
                "SELECT * FROM industry_template_applications WHERE id=?", (application_id,)
            ).fetchone()
            return self._application_view(row)

    def confirm_application(
        self, actor: Actor, application_id: str, payload: ApplicationConfirm
    ) -> dict:
        with self.db.transaction(actor=actor) as conn:
            self.access.require_user(conn, actor.user_id)
            self.access.require_manager(conn, actor)
            app_row = self._application_row(conn, actor, application_id)
            book = self.access.book(conn, actor, app_row["book_id"], "manage")
            if app_row["status"] != "prepared":
                raise AccountingError(
                    f"只有已准备状态的应用可以确认落地，当前状态：{app_row['status']}", 409
                )
            if actor.user_id in (app_row["created_by"], app_row["prepared_by"]):
                raise AccountingError(
                    "模板配置确认必须由另一名事务所管理员完成，创建人与准备人不能确认自己的落地",
                    409,
                )
        prepare = json.loads(app_row["prepare_json"])
        template_prefix = f"G1 行业模板 {app_row['template_key']} v{app_row['pack_version']}"
        opening = OpeningService(self.db)
        opening.approve_policy(actor, prepare["policy"]["id"])
        opening.approve_version(
            actor,
            prepare["opening"]["version_id"],
            OpeningCommand(
                expected_version=prepare["opening"]["version_no"],
                reason=_reason(template_prefix + " 确认期初", payload.reason),
            ),
        )
        opening.freeze_version(
            actor,
            prepare["opening"]["version_id"],
            OpeningCommand(
                expected_version=prepare["opening"]["version_no"],
                reason=_reason(template_prefix + " 冻结期初", payload.reason),
            ),
        )
        binding = PostingService(self.db).bind_opening(
            actor,
            OpeningBind(
                book_id=app_row["book_id"],
                package_version_id=prepare["opening"]["version_id"],
                reason=_reason(template_prefix + " 绑定期初", payload.reason),
            ),
        )
        with self.db.transaction(
            write=True, actor=actor, company_id=book["company_id"], write_scope="company"
        ) as conn:
            current = self._application_row(conn, actor, application_id)
            if current["status"] != "prepared":
                raise AccountingError("应用状态已变更，不能重复确认落地", 409)
            stamp = now()
            prepare["binding_id"] = (binding.get("binding") or {}).get("id")
            conn.execute(
                "UPDATE industry_template_applications SET status='confirmed',confirmed_by=?,"
                "confirmed_at=?,prepare_json=?,updated_at=? WHERE id=?",
                (actor.user_id, stamp, _canonical(prepare), stamp, application_id),
            )
            self._audit(
                conn,
                actor,
                app_row["book_id"],
                "industry_template.application.confirm",
                application_id,
                {
                    "policy_id": prepare["policy"]["id"],
                    "opening_version_id": prepare["opening"]["version_id"],
                    "reason": payload.reason,
                },
            )
            row = conn.execute(
                "SELECT * FROM industry_template_applications WHERE id=?", (application_id,)
            ).fetchone()
            return self._application_view(row)

    # ----------------------------------------------------------- pilot & switch
    @staticmethod
    def _build_pilot_plan(application_row, pack, book) -> dict:
        config = json.loads(pack["config_json"])
        marker = IndustryTemplateService._marker(application_row["id"])
        period = book["period"]
        documents = []
        total_cents = 0
        for item in config["document_templates"]:
            amount_cents = money_to_cents(item["sample_amount"])
            total_cents += amount_cents
            auxiliary = {"counterparty": item["counterparty"]} if item.get("counterparty") else {}
            payload = DocumentCreate(
                document_type=item["document_type"],
                document_date=f"{period}-{int(item['day']):02d}",
                summary=f"[业模试点 {marker}] {item['name']}"[:200],
                counterparty=item.get("counterparty", ""),
                lines=[
                    DocumentLineInput(
                        summary=item["summary"],
                        account_code=item["debit_account_code"],
                        direction="debit",
                        amount=item["sample_amount"],
                        payload=dict(auxiliary),
                    ),
                    DocumentLineInput(
                        summary=item["summary"],
                        account_code=item["credit_account_code"],
                        direction="credit",
                        amount=item["sample_amount"],
                        payload=dict(auxiliary),
                    ),
                ],
            )
            documents.append(
                {
                    "template_code": item["code"],
                    "name": item["name"],
                    "document": payload.model_dump(),
                }
            )
        return {
            "marker": marker,
            "period": period,
            "documents": documents,
            "expected": {
                "document_count": len(documents),
                "debit_cents": total_cents,
                "credit_cents": total_cents,
            },
        }

    def pilot_plan(self, actor: Actor, application_id: str) -> dict:
        with self.db.transaction(actor=actor) as conn:
            self.access.require_user(conn, actor.user_id)
            self.access.require_manager(conn, actor)
            app_row = self._application_row(conn, actor, application_id)
            if app_row["status"] != "confirmed":
                raise AccountingError(
                    f"只有已确认落地的应用可以生成试点计划，当前状态：{app_row['status']}", 409
                )
            book = self.access.book(conn, actor, app_row["book_id"], "manage")
            pack = self._pack_row(conn, actor, app_row["pack_id"])
            return self._build_pilot_plan(app_row, pack, book)

    def verify_pilot(
        self, actor: Actor, application_id: str, payload: ApplicationPilotCheck
    ) -> dict:
        with self.db.transaction(actor=actor) as conn:
            self.access.require_user(conn, actor.user_id)
            self.access.require_manager(conn, actor)
            app_row = self._application_row(conn, actor, application_id)
            if app_row["status"] != "confirmed":
                raise AccountingError(
                    f"只有已确认落地的应用可以核对试点，当前状态：{app_row['status']}", 409
                )
            book = self.access.book(conn, actor, app_row["book_id"], "manage")
            pack = self._pack_row(conn, actor, app_row["pack_id"])
            plan = self._build_pilot_plan(app_row, pack, book)
            book_id = app_row["book_id"]
        documents = DocumentService(self.db)
        failures: list[str] = []
        document_results = []
        actual_debit = 0
        actual_credit = 0
        for entry in plan["documents"]:
            blueprint = entry["document"]
            rows = None
            with self.db.transaction(actor=actor) as conn:
                rows = conn.execute(
                    "SELECT id FROM accounting_documents WHERE book_id=? AND summary=?",
                    (book_id, blueprint["summary"]),
                ).fetchall()
            if len(rows) != 1:
                failures.append(
                    f"{entry['template_code']} 在账套内应恰有 1 张试点单据，实际 {len(rows)} 张"
                )
                continue
            detail = documents.detail(actor, book_id, rows[0]["id"])
            expected_cents = money_to_cents(blueprint["lines"][0]["amount"])
            if detail["document_type"] != blueprint["document_type"]:
                failures.append(f"{entry['template_code']} 单据类型与蓝图不一致")
            if detail["status"] != "approved":
                failures.append(
                    f"{entry['template_code']} 单据未完成独立复核（{detail['status']}）"
                )
            if detail["created_by"] == detail["reviewed_by"]:
                failures.append(f"{entry['template_code']} 单据创建人与复核人相同")
            generation = (detail.get("vouchers") or {}).get("generation") or {}
            voucher = generation.get("voucher")
            if generation.get("status") != "posted" or not voucher:
                failures.append(f"{entry['template_code']} 尚未生成并复核入账的凭证")
                continue
            if generation.get("prepared_by") == generation.get("reviewed_by"):
                failures.append(f"{entry['template_code']} 凭证制单人与复核人相同")
            if int(voucher.get("amount_cents") or 0) != expected_cents:
                failures.append(
                    f"{entry['template_code']} 凭证金额 {voucher.get('amount_cents')} 与蓝图 {expected_cents} 不一致"
                )
            preview = generation.get("preview") or {}
            debit = sum(
                money_to_cents(str(line.get("debit") or "0.00"))
                for line in (preview.get("lines") or [])
            )
            credit = sum(
                money_to_cents(str(line.get("credit") or "0.00"))
                for line in (preview.get("lines") or [])
            )
            if debit != credit or debit != expected_cents:
                failures.append(f"{entry['template_code']} 凭证分录借贷或金额不平")
            actual_debit += int(voucher.get("amount_cents") or 0)
            actual_credit += int(voucher.get("amount_cents") or 0)
            document_results.append(
                {
                    "template_code": entry["template_code"],
                    "name": entry["name"],
                    "document_id": detail["id"],
                    "document_no": detail["document_no"],
                    "document_type": detail["document_type"],
                    "document_status": detail["status"],
                    "created_by": detail["created_by"],
                    "reviewed_by": detail["reviewed_by"],
                    "voucher_id": voucher.get("id"),
                    "voucher_no_label": voucher.get("voucher_no_label"),
                    "voucher_status": voucher.get("status"),
                    "voucher_amount_cents": int(voucher.get("amount_cents") or 0),
                    "prepared_by": generation.get("prepared_by"),
                    "voucher_reviewed_by": generation.get("reviewed_by"),
                }
            )
        expected = plan["expected"]
        if actual_debit != expected["debit_cents"] or actual_credit != expected["credit_cents"]:
            failures.append("试点凭证合计与蓝图预期金额不一致")
        trial = PostingService(self.db).trial_balance(actor, book_id)
        totals = trial.get("totals") or {}
        balanced = int(totals.get("debit_cents") or 0) == int(totals.get("credit_cents") or 0)
        if not balanced:
            failures.append("试算平衡表借贷合计不相等")
        if failures:
            raise AccountingError("合成并跑核对未通过：" + "；".join(failures), 409)
        stamp = now()
        pilot = {
            "marker": plan["marker"],
            "period": plan["period"],
            "document_count": len(document_results),
            "documents": document_results,
            "expected": expected,
            "actual": {
                "debit_cents": actual_debit,
                "credit_cents": actual_credit,
                "document_count": len(document_results),
            },
            "trial_balance": {
                "balanced": balanced,
                "debit_cents": int(totals.get("debit_cents") or 0),
                "credit_cents": int(totals.get("credit_cents") or 0),
            },
            "checks": {
                "document_count": len(document_results) == expected["document_count"],
                "all_documents_approved": True,
                "all_vouchers_posted": True,
                "amounts_match": True,
                "trial_balanced": balanced,
                "separation_kept": True,
            },
            "verified_by": actor.user_id,
            "verified_at": stamp,
            "reason": payload.reason,
        }
        with self.db.transaction(
            write=True, actor=actor, company_id=book["company_id"], write_scope="company"
        ) as conn:
            current = self._application_row(conn, actor, application_id)
            if current["status"] != "confirmed":
                raise AccountingError("应用状态已变更，不能重复核对试点", 409)
            conn.execute(
                "UPDATE industry_template_applications SET status='pilot_passed',pilot_json=?,"
                "updated_at=? WHERE id=?",
                (_canonical(pilot), stamp, application_id),
            )
            self._audit(
                conn,
                actor,
                book_id,
                "industry_template.application.pilot_verified",
                application_id,
                {"document_count": len(document_results), "reason": payload.reason},
            )
            row = conn.execute(
                "SELECT * FROM industry_template_applications WHERE id=?", (application_id,)
            ).fetchone()
            return self._application_view(row)

    def switch_authority(
        self, actor: Actor, application_id: str, payload: ApplicationAuthoritySwitch
    ) -> dict:
        with self.db.transaction(actor=actor) as conn:
            self.access.require_user(conn, actor.user_id)
            self.access.require_manager(conn, actor)
            app_row = self._application_row(conn, actor, application_id)
            if app_row["status"] not in ("pilot_passed", "blocked"):
                raise AccountingError(
                    f"只有合成并跑通过的应用可以切换账务权威，当前状态：{app_row['status']}", 409
                )
            book = self.access.book(conn, actor, app_row["book_id"], "manage")
        tplus = TplusService(self.db)
        company_id = app_row["company_id"]
        target = app_row["target_authority"]
        current = tplus.get_authority(actor, company_id)
        stamp = now()
        if current["authority"] == target:
            result = {
                "switched": False,
                "already_current": True,
                "authority": target,
                "version": int(current["version"]),
                "reason": payload.reason,
                "at": stamp,
            }
        else:
            try:
                after = tplus.switch_authority(
                    actor,
                    AuthoritySwitchRequest(
                        company_id=company_id,
                        authority=target,
                        expected_version=int(current["version"]),
                        reason=payload.reason,
                        confirmed=True,
                    ),
                )
            except AccountingError as exc:
                failure = {
                    "switched": False,
                    "from": current["authority"],
                    "to": target,
                    "error": str(exc.detail),
                    "http_status": int(exc.status),
                    "reason": payload.reason,
                    "at": stamp,
                }
                with self.db.transaction(
                    write=True, actor=actor, company_id=company_id, write_scope="company"
                ) as conn:
                    row = self._application_row(conn, actor, application_id)
                    if row["status"] != "blocked":
                        conn.execute(
                            "UPDATE industry_template_applications SET status='blocked',"
                            "blocked_reason=?,authority_switch_json=?,updated_at=? WHERE id=?",
                            (str(exc.detail)[:1000], _canonical(failure), stamp, application_id),
                        )
                        self._audit(
                            conn,
                            actor,
                            book["id"],
                            "industry_template.application.switch_blocked",
                            application_id,
                            failure,
                        )
                raise AccountingError(
                    "账务权威切换被前置检查阻塞：" + str(exc.detail), exc.status
                ) from exc
            result = {
                "switched": True,
                "from": current["authority"],
                "to": target,
                "before_version": int(current["version"]),
                "after_version": int(after.get("version") or 0),
                "authority_label": after.get("authority_label"),
                "reason": payload.reason,
                "at": stamp,
            }
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            row = self._application_row(conn, actor, application_id)
            if row["status"] not in ("pilot_passed", "blocked"):
                raise AccountingError("应用状态已变更，不能重复切换账务权威", 409)
            conn.execute(
                "UPDATE industry_template_applications SET status='completed',blocked_reason='',"
                "authority_switch_json=?,updated_at=? WHERE id=?",
                (_canonical(result), stamp, application_id),
            )
            self._audit(
                conn,
                actor,
                book["id"],
                "industry_template.application.completed",
                application_id,
                result,
            )
            row = conn.execute(
                "SELECT * FROM industry_template_applications WHERE id=?", (application_id,)
            ).fetchone()
            return self._application_view(row)
