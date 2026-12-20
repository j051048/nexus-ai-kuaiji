"""Readiness, resumable onboarding runs and governed template copying."""

import json
from uuid import uuid4

from ..accounting.catalog import CatalogService
from ..accounting.template_reuse import compare_templates, register_copy
from ..accounting.catalog_models import TemplateDefinition
from ..accounting.domain import AccountingError
from ..accounting.service import fingerprint, now
from ..accounting.purpose import book_purpose


class OnboardingService:
    def __init__(self, db, admin, accounting, ledgers, plans, catalog=None):
        self.db = db
        self.admin = admin
        self.accounting = accounting
        self.ledgers = ledgers
        self.plans = plans
        self.catalog = catalog or CatalogService(db)

    def _book(self, conn, actor, company_id, period, book_id=""):
        self.admin.access.company(conn, actor, company_id, manage=True)
        rows = conn.execute(
            "SELECT b.id,b.name,b.company_id,b.period,b.purpose,p.status AS period_status FROM books b LEFT JOIN periods p "
            "ON p.book_id=b.id AND p.period=b.period WHERE b.firm_id=? AND b.company_id=? AND b.period=? ORDER BY b.name,b.id",
            (actor.firm_id, company_id, period),
        ).fetchall()
        selected = (
            next((r for r in rows if r["id"] == book_id), None)
            if book_id
            else (rows[0] if len(rows) == 1 else None)
        )
        if book_id and selected is None:
            raise AccountingError("账套已不可用，请核对单位和月份", 404)
        return selected, [
            dict(id=row["id"], name=row["name"], purpose=book_purpose(row)) for row in rows
        ]

    def setup(self, actor, company_id, book_id, period):
        """Accounting setup wizard; see setup.py for the fact sources."""
        from .setup import setup_checklist

        return setup_checklist(self, actor, company_id, book_id, period)

    def _readiness(
        self, actor, company_id, period, source_company_id="", source_book_id="", target_book_id=""
    ):
        checklist = self.admin.onboarding(actor, company_id, period)
        with self.db.transaction(actor=actor) as conn:
            self.admin.access.require_manager(conn, actor)
            target, targets = self._book(conn, actor, company_id, period, target_book_id)
            source, sources = (
                self._book(conn, actor, source_company_id, period, source_book_id)
                if source_company_id and source_company_id != company_id
                else (None, [])
            )
            company = conn.execute(
                "SELECT id,name,tax_id FROM companies WHERE id=?", (company_id,)
            ).fetchone()
            source_ledger = (
                conn.execute(
                    "SELECT ledger_id FROM ledger_periods WHERE book_id=?", (source["id"],)
                ).fetchone()
                if source
                else None
            )
            target_ledger = (
                conn.execute(
                    "SELECT ledger_id FROM ledger_periods WHERE book_id=?", (target["id"],)
                ).fetchone()
                if target
                else None
            )
            plan = (
                conn.execute(
                    "SELECT * FROM service_plan_versions WHERE book_id=? "
                    "ORDER BY version DESC LIMIT 1",
                    (source["id"],),
                ).fetchone()
                if source
                else None
            )
            target_plan = (
                conn.execute(
                    "SELECT 1 FROM service_plan_versions WHERE book_id=? LIMIT 1",
                    (target["id"],),
                ).fetchone()
                if target
                else None
            )
            material_count = (
                conn.execute(
                    "SELECT COUNT(*) FROM material_templates WHERE ledger_id=?",
                    (source_ledger["ledger_id"],),
                ).fetchone()[0]
                if source_ledger
                else 0
            )
            bank_count = (
                conn.execute(
                    "SELECT COUNT(*) FROM company_master_entities WHERE firm_id=? "
                    "AND company_id=? AND kind='bank_account' AND active=1",
                    (actor.firm_id, source_company_id),
                ).fetchone()[0]
                if source
                else 0
            )
            mixed_purpose = bool(source and target and book_purpose(source) != book_purpose(target))
            rows, digest, differences, incoming = (
                self._copy_preview(conn, actor, source, target)
                if source and target and not mixed_purpose and target["period_status"] == "open"
                else ([], None, [], [])
            )
            opening = (
                conn.execute(
                    "SELECT 1 FROM monthly_baselines b JOIN monthly_baseline_confirmations c "
                    "ON c.baseline_id=b.id WHERE b.book_id=? AND b.kind='opening' LIMIT 1",
                    (target["id"],),
                ).fetchone()
                if target
                else None
            )
        required = [step for step in checklist["steps"] if step["required"]]
        missing = [step["id"] for step in required if not step["complete"]]
        blockers = []
        if not company:
            blockers.append("目标企业不存在")
        if company and not company["tax_id"]:
            blockers.append("尚未填写企业税号")
        if not target:
            blockers.append("请选择目标账套" if targets else "当前期间尚未建立账套")
        if target and target["period_status"] != "open":
            blockers.append("当前账套不是开放期间")
        if source_company_id and not source:
            blockers.append("请选择来源账套" if sources else "来源企业当前期间没有可复制账套")
        if mixed_purpose:
            blockers.append("演练账套和正式账套之间不能复制模板")
        return {
            "company_id": company_id,
            "period": period,
            "source_company_id": source_company_id or None,
            "ready": not blockers and not missing,
            "checklist": checklist,
            "missing_steps": missing,
            "blockers": blockers,
            "target_book_id": target["id"] if target else None,
            "source_book_id": source["id"] if source else None,
            "resources": {
                "target_books": targets,
                "source_books": sources,
                "purpose_issue": "演练账套和正式账套之间不能复制模板" if mixed_purpose else None,
                "journal_templates": len(rows),
                "differences": differences,
                "can_copy": bool(incoming)
                and not any(d["status"] == "blocked" for d in differences),
                "preview_digest": digest,
                "service_plan": bool(plan and not target_plan),
                "material_templates": material_count,
                "bank_accounts": bank_count,
                "opening_balance_ready": bool(opening),
                "target_ledger_ready": bool(target_ledger),
            },
        }

    def preview(
        self, actor, company_id, period, source_company_id="", source_book_id="", target_book_id=""
    ):
        return self._readiness(
            actor, company_id, period, source_company_id, source_book_id, target_book_id
        )

    def start(self, actor, request):
        preview = self._readiness(
            actor,
            request.company_id,
            request.period,
            request.source_company_id,
            request.source_book_id,
            request.target_book_id,
        )
        status = "ready" if preview["ready"] else "blocked"
        run_id, stamp = uuid4().hex, now()
        with self.db.transaction(write=True, actor=actor) as conn:
            self.admin.access.require_manager(conn, actor)
            conn.execute(
                "INSERT INTO onboarding_runs(id,firm_id,company_id,period,source_company_id,status,"
                "steps_json,result_json,created_by,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (
                    run_id,
                    actor.firm_id,
                    request.company_id,
                    request.period,
                    request.source_company_id or None,
                    status,
                    json.dumps(preview, ensure_ascii=False),
                    "{}",
                    actor.user_id,
                    stamp,
                    stamp,
                ),
            )
            conn.execute(
                "INSERT INTO audit_events(firm_id,user_id,action,object_id,details,created_at) "
                "VALUES(?,?,'onboarding.start',?,?,?)",
                (
                    actor.firm_id,
                    actor.user_id,
                    run_id,
                    json.dumps(
                        {
                            "company_id": request.company_id,
                            "period": request.period,
                            "source_company_id": request.source_company_id,
                            "reason": request.reason,
                        },
                        ensure_ascii=False,
                    ),
                    stamp,
                ),
            )
            row = conn.execute("SELECT * FROM onboarding_runs WHERE id=?", (run_id,)).fetchone()
            return self._json(row)

    def refresh(self, actor, run_id):
        with self.db.transaction(actor=actor) as conn:
            self.admin.access.require_manager(conn, actor)
            row = conn.execute(
                "SELECT * FROM onboarding_runs WHERE id=? AND firm_id=?",
                (run_id, actor.firm_id),
            ).fetchone()
            if not row:
                raise AccountingError("开通记录不存在或无权访问", 404)
        preview = self._readiness(
            actor,
            row["company_id"],
            row["period"],
            row["source_company_id"] or "",
            json.loads(row["steps_json"]).get("source_book_id") or "",
            json.loads(row["steps_json"]).get("target_book_id") or "",
        )
        status = "completed" if preview["ready"] else "blocked"
        with self.db.transaction(write=True, actor=actor) as conn:
            self.admin.access.require_manager(conn, actor)
            conn.execute(
                "UPDATE onboarding_runs SET status=?,steps_json=?,updated_at=? WHERE id=?",
                (
                    status,
                    json.dumps(preview, ensure_ascii=False),
                    now(),
                    run_id,
                ),
            )
            row = conn.execute("SELECT * FROM onboarding_runs WHERE id=?", (run_id,)).fetchone()
            return self._json(row)

    def list(self, actor, limit=20, offset=0):
        with self.db.transaction(actor=actor) as conn:
            self.admin.access.require_manager(conn, actor)
            rows = conn.execute(
                "SELECT r.*,c.name AS company_name FROM onboarding_runs r "
                "JOIN companies c ON c.id=r.company_id WHERE r.firm_id=? "
                "ORDER BY r.created_at DESC,r.id DESC LIMIT ? OFFSET ?",
                (actor.firm_id, limit, offset),
            ).fetchall()
            total = conn.execute(
                "SELECT COUNT(*) FROM onboarding_runs WHERE firm_id=?", (actor.firm_id,)
            ).fetchone()[0]
            return {"runs": [self._json(row) for row in rows], "total": total}

    def get(self, actor, run_id):
        with self.db.transaction(actor=actor) as conn:
            self.admin.access.require_manager(conn, actor)
            row = conn.execute(
                "SELECT r.*,c.name AS company_name FROM onboarding_runs r "
                "JOIN companies c ON c.id=r.company_id WHERE r.id=? AND r.firm_id=?",
                (run_id, actor.firm_id),
            ).fetchone()
            if not row:
                raise AccountingError("开通记录不存在或无权访问", 404)
            return self._json(row)

    def _copy_preview(self, conn, actor, source, target):
        self.catalog._book(conn, actor, source["id"])
        self.catalog._book(conn, actor, target["id"])
        rows = self.catalog._templates(conn, source["id"], active_only=True)
        differences, incoming, basis = compare_templates(self.catalog, conn, source, target, rows)
        digest = fingerprint(
            {
                "basis": basis,
                "scope": [
                    actor.firm_id,
                    actor.user_id,
                    source["company_id"],
                    source["id"],
                    target["company_id"],
                    target["id"],
                    target["period"],
                ],
                "versions": [
                    (row["id"], row["current_version"], fingerprint(json.loads(row["definition"])))
                    for row in rows
                ],
            }
        )
        return rows, digest, differences, incoming

    def copy_catalog_templates(self, actor, request):
        if request.source_company_id == request.target_company_id:
            raise AccountingError("来源企业和目标企业不能相同", 422)
        with self.db.transaction(
            write=True, actor=actor, company_id=request.target_company_id, write_scope="company"
        ) as conn:
            self.admin.access.require_manager(conn, actor)
            source, _ = self._book(
                conn, actor, request.source_company_id, request.period, request.source_book_id
            )
            target, _ = self._book(
                conn, actor, request.target_company_id, request.period, request.target_book_id
            )
            if (
                not source
                or not target
                or target["period_status"] != "open"
                or book_purpose(source) != book_purpose(target)
            ):
                raise AccountingError("请核对来源账套和目标账套的开放期间", 409)
            rows, digest, differences, incoming = self._copy_preview(conn, actor, source, target)
            if digest != request.preview_digest:
                raise AccountingError("参考模板或账套已变化，请刷新后重新核对", 409)
            self.catalog._book(conn, actor, target["id"], True)
            for diff in differences:
                if diff["status"] == "blocked":
                    raise AccountingError("；".join(diff["issues"]), 409)
            copied = 0
            for rule, signature, stamp in incoming:
                definition = TemplateDefinition(
                    **rule, name="待核对 · " + signature[:10], active=False
                )
                created = self.catalog.save_template_in_transaction(
                    conn, actor, target["id"], definition
                )
                register_copy(conn, actor, target, created["id"], stamp)
                copied += 1
            counts = dict(
                copied=copied,
                skipped=len(rows) - copied,
                service_plan=False,
                material_templates=0,
                material_templates_skipped=0,
                bank_accounts=0,
                bank_accounts_skipped=0,
            )
            conn.execute(
                "INSERT INTO audit_events(firm_id,user_id,action,object_id,details,created_at) "
                "VALUES(?,?,'onboarding.templates.copy',?,?,?)",
                (
                    actor.firm_id,
                    actor.user_id,
                    target["company_id"],
                    json.dumps(
                        {
                            **counts,
                            "source_company_id": request.source_company_id,
                            "target_book_id": target["id"],
                            "period": request.period,
                            "preview_digest": digest,
                            "reason": request.reason,
                            "candidates_only": True,
                        },
                        ensure_ascii=False,
                    ),
                    now(),
                ),
            )
            return {**counts, "target_book_id": target["id"]}

    @staticmethod
    def _json(row):
        data = dict(row)
        value = {
            key: data[key]
            for key in (
                "id",
                "company_id",
                "period",
                "source_company_id",
                "status",
                "created_by",
                "created_at",
                "updated_at",
            )
        }
        value["steps"] = json.loads(data["steps_json"])
        value["company_name"] = data.get("company_name", "")
        return value
