"""Internal month close. External delivery close remains a separate workflow."""

import hashlib
import json
from uuid import uuid4

from ..accounting.close_dependencies import close_dependencies
from ..accounting.domain import AccountingError
from ..accounting.database import PostgresConnection
from ..accounting.service import AccountingService, now
from ..posting.service import PostingService
from ..documents.month_end import month_check, reviewer_active
from ..reports.models import ReportCommand
from ..reports.service import ReportService
from ..subledger.service import SubledgerService
from .models import CloseCommand, ClosePreflight


def _fingerprint(value):
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def advisory_policy(conn, book_id, period):
    if isinstance(conn, PostgresConnection):
        policy = conn.execute(
            "SELECT fee_variance_reasons_json FROM accounting.book_active_policy(?) "
            "WHERE effective_from<=? AND (effective_to IS NULL OR effective_to>=?)",
            (book_id, period, period),
        ).fetchone()
    else:
        policy = conn.execute(
            "SELECT p.fee_variance_reasons_json FROM accounting_policies p "
            "JOIN ledger_periods lp ON lp.ledger_id=p.ledger_id "
            "WHERE lp.book_id=? AND p.status='active' "
            "AND p.effective_from<=? AND (p.effective_to IS NULL OR p.effective_to>=?) "
            "ORDER BY p.version DESC LIMIT 1",
            (book_id, period, period),
        ).fetchone()
    if not policy:
        return False
    raw = policy["fee_variance_reasons_json"] or []
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (TypeError, ValueError):
            return False
    if not isinstance(raw, list):
        return False
    for item in raw:
        if (
            isinstance(item, dict)
            and item.get("code") == "unresolved"
            and item.get("blocks_close") is False
        ):
            return True
    return False


class CloseService:
    def __init__(self, db):
        self.db = db
        self.accounting = AccountingService(db)
        self.reports = ReportService(db)
        self.subledger = SubledgerService(db)
        self.posting = PostingService(db)

    def _book(self, conn, actor, book_id, write=False):
        return self.accounting.access.book(conn, actor, book_id, "review" if write else "read")

    def _company_for_book(self, actor, book_id):
        # Discover the target with normal authorization, then authorize again
        # after entering the company's established shared-global/company gate.
        with self.db.transaction(actor=actor) as conn:
            return self.accounting.access.preparation_book(conn, actor, book_id)["company_id"]

    def _company_for_run(self, actor, run_id):
        with self.db.transaction(actor=actor) as conn:
            run = self._run(conn, actor, run_id, write=True)
            return self._book(conn, actor, run["book_id"], write=True)["company_id"]

    def _snapshot(self, conn, actor, book, period, report_id):
        if period != book["period"] or book["period_status"] != "open":
            raise AccountingError("月结期间与开放的账套期间不一致", 409)
        report = conn.execute(
            "SELECT * FROM report_runs WHERE id=? AND book_id=? AND period=?",
            (report_id, book["id"], period),
        ).fetchone()
        if not report:
            raise AccountingError("报表不存在或不属于当前账套/期间", 404)
        if report["status"] not in {"reviewed", "published"}:
            raise AccountingError("报表尚未复核，不能进行月结预检", 409)
        # Every input is read on this connection while the company gate is held;
        # no nested transaction can supply an older balance or reconciliation.
        trial = self.posting.trial_balance_in_transaction(conn, actor, book["id"])
        self.reports._current_in_transaction(conn, actor, report["id"], trial=trial)
        control = self.subledger.control_reconciliation_in_transaction(
            conn, actor, book["id"], trial=trial
        )
        bank = self.subledger.bank_reconciliation_in_transaction(
            conn, actor, book["id"], trial=trial
        )
        unposted = conn.execute(
            "SELECT COUNT(*) FROM periodic_drafts d JOIN periodic_runs r ON r.id=d.run_id "
            "WHERE d.book_id=? AND d.period=? AND d.status<>'posted' AND r.status<>'void'",
            (book["id"], period),
        ).fetchone()[0]
        from .period_end import period_end, review_queue
        from ..periodic.authority import closing_plan, closing_stage

        plan = closing_plan(conn, book)
        end = period_end(conn, book, trial, self.db, plan)
        stage = end.get("stage") if end else None
        unapproved = review_queue(conn, book["id"])
        manual_pending = conn.execute(
            "SELECT COUNT(*) FROM manual_review_requests m WHERE m.book_id=? "
            "AND NOT EXISTS(SELECT 1 FROM manual_review_withdrawals w WHERE w.request_id=m.id) "
            "AND NOT EXISTS(SELECT 1 FROM vouchers v WHERE v.review_request_id=m.id)",
            (book["id"],),
        ).fetchone()[0]

        report_content = json.loads(report["content_json"])
        checks = [
            {
                "code": "unposted_periodic",
                "closing_snapshot": {**plan, "stage": stage or closing_stage(conn, book, plan)},
                "status": "blocked" if unposted else "pass",
                "detail": f"{unposted} 张期末草稿未记账",
            },
            {
                "code": "unapproved_drafts",
                "status": "blocked" if unapproved["total"] else "pass",
                "detail": unapproved if unapproved["total"] else unapproved["reason"],
            },
            {
                "code": "unposted_manual",
                "status": "blocked" if manual_pending else "pass",
                "detail": f"{manual_pending} 张手工凭证尚未完成审核和记账；录错的未审版本须由制单人说明理由后撤回",
            },
            self._fee_variance_check(conn, book["id"], period),
            {
                "code": "subledger_control",
                "status": "pass" if control["passed"] else "blocked",
                "detail": control,
            },
            {
                "code": "bank_reconciliation",
                "status": "pass" if bank["passed"] else "blocked",
                "detail": bank,
            },
            {
                "code": "trial_balance",
                "status": "pass" if int(trial["totals"]["closing_cents"]) == 0 else "blocked",
                "detail": trial["totals"],
            },
            {
                "code": "report_checks",
                "status": "pass"
                if all(
                    report_content["checks"].get(key)
                    for key in (
                        "balance_sheet_passed",
                        "profit_statement_passed",
                        "cash_flow_passed",
                    )
                )
                and report_content["checks"].get("unclassified_cash_cents") == 0
                else "blocked",
                "detail": report_content["checks"],
            },
        ]
        from ..periodic.register import register_check

        evidence = month_check(conn, book)
        missing_month = bool(evidence and evidence["status"] == "blocked")
        records = register_check(conn, book, trial)
        if records:
            if not evidence:
                evidence = {"status": "pass", "detail": {"pending": [], "total": 0}}
            evidence["detail"]["register"] = records["fingerprint"]
            if records["pending"]:
                evidence["status"] = "blocked"
                evidence["detail"]["pending"].extend(records["pending"])
                evidence["detail"]["total"] += len(records["pending"])
        if end:
            if not evidence:
                evidence = {"status": "pass", "detail": {"pending": [], "total": 0}}
            evidence["detail"]["end"] = end
            evidence["detail"]["pending"].extend(end["pending"])
            evidence["detail"]["total"] += len(end["pending"])
            if end["pending"]:
                evidence["status"] = "blocked"
        if evidence:
            # The database requires exactly eight checks. This evidence belongs
            # to the existing period-end work, including its original blockers.
            periodic = next(c for c in checks if c["code"] == "unposted_periodic")
            periodic["detail"] = {**evidence["detail"], "periodic": periodic["detail"]}
            if evidence["status"] == "blocked":
                periodic["status"] = "blocked"
        guidance = {
            "month_evidence": (
                "核算与复核会计",
                "到付款与计提台账核对两份已付清单、修正底稿并独立签认。",
                "month_evidence",
            ),
            "unposted_periodic": ("复核会计", "复核期末草稿并完成记账，再重新预检。", "periodic"),
            "unapproved_drafts": (
                "复核会计",
                "逐项复核待审凭证，处理退回事项后重新预检。",
                "review",
            ),
            "unposted_manual": (
                "制单会计与复核会计",
                "核对待审手工凭证，独立复核并记账；录错的版本由制单人说明理由后撤回。",
                "manual_vouchers",
            ),
            "fee_variance_pending": (
                "规费经办会计",
                "逐笔核对差异原因与依据，完成差异处理并生成凭证；待查状态不能作为正式账务结论。",
                "tax",
            ),
            "subledger_control": (
                "账套会计",
                "确认本月控制科目配置，补齐往来事项及辅助维度，按科目核销并对平差额后重新预检。",
                "subledger",
            ),
            "bank_reconciliation": (
                "账套会计与独立核验人",
                "逐银行账户核对本月原件、期初期末和流水匹配，由另一位有复核权限的人员核验覆盖证据。",
                "bank_reconciliation",
            ),
            "trial_balance": (
                "账套会计",
                "核对正式期初和凭证借贷金额，处理余额差额后重新预检。",
                "formal_books",
            ),
            "report_checks": (
                "报表编制人与复核人",
                "核对报表勾稽和未分类现金流，重新生成、校验并独立复核报表。",
                "reports",
            ),
        }
        for check in checks:
            owner, next_action, target = guidance[
                "month_evidence"
                if check["code"] == "unposted_periodic" and missing_month
                else check["code"]
            ]
            if check["code"] == "unposted_periodic" and not missing_month:
                if end and end["tax"] and end["tax"]["pending"]:
                    owner, next_action, target = (
                        "税务会计与复核会计",
                        "核对最新税务底稿、差额及复核依据后重新预检。",
                        "tax",
                    )
                elif records and records["pending"]:
                    owner, next_action = (
                        "资产与存货核算会计",
                        "核对卡片、库存计价及总账，独立签认后重新预检。",
                    )
                elif end and end["pending"]:
                    owner, next_action = "核算会计与财务主管", end["pending"][0]
            # Guidance describes a responsible role, never confers authorization
            # or guesses an assigned person. Preserve the exact book/period.
            check.update(
                owner_role=owner,
                next_action=next_action,
                action_target={"kind": target, "book_id": book["id"], "period": period},
            )
        dependencies = close_dependencies(conn, book["id"], report["template_id"])
        fingerprint = _fingerprint(
            {
                "dependencies": dependencies,
                "report": {
                    "id": report["id"],
                    "version": int(report["version"]),
                    "inputs_fingerprint": report["inputs_fingerprint"],
                    "content_hash": report["content_hash"],
                    "template_version": int(report["template_version"]),
                },
                "checks": checks,
                "trial": trial,
            }
        )
        return checks, dependencies, fingerprint

    def _assert_current(self, conn, actor, run):
        book = self._book(conn, actor, run["book_id"], write=True)
        try:
            checks, dependencies, fingerprint = self._snapshot(
                conn, actor, book, run["period"], run["report_run_id"]
            )
        except AccountingError as error:
            if error.status != 409:
                raise
            raise AccountingError("月结预检已变化，请重新预检并复核", 409) from error
        if (
            json.loads(run["dependencies_json"]) != dependencies
            or run["inputs_fingerprint"] != fingerprint
            or any(check["status"] == "blocked" for check in checks)
        ):
            raise AccountingError("月结预检已变化，请重新预检并复核", 409)
        return book

    def preflight(self, actor, request: ClosePreflight):
        company_id = self._company_for_book(actor, request.book_id)
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            book = self.accounting.access.preparation_book(conn, actor, request.book_id)
            if request.period != book["period"]:
                raise AccountingError("月结期间与账套期间不一致", 422)
            if conn.execute(
                "SELECT 1 FROM internal_period_locks WHERE book_id=? AND period=?",
                (book["id"], request.period),
            ).fetchone():
                raise AccountingError("该期间已经内部锁期", 409)
            checks, dependencies, fingerprint = self._snapshot(
                conn, actor, book, request.period, request.report_id
            )
            status = (
                "preflight_failed"
                if any(check["status"] == "blocked" for check in checks)
                else "preflight_passed"
            )
            version = conn.execute(
                "SELECT COALESCE(MAX(version),0)+1 FROM internal_close_runs WHERE book_id=? AND period=?",
                (book["id"], request.period),
            ).fetchone()[0]
            run_id = uuid4().hex
            conn.execute(
                "INSERT INTO internal_close_runs(id,book_id,period,status,version,inputs_fingerprint,"
                "checks_json,dependencies_json,report_run_id,created_by,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (
                    run_id,
                    book["id"],
                    request.period,
                    status,
                    version,
                    fingerprint,
                    json.dumps(checks, ensure_ascii=False),
                    json.dumps(dependencies, ensure_ascii=False, sort_keys=True),
                    request.report_id,
                    actor.user_id,
                    now(),
                ),
            )
            self._audit(conn, actor, book["id"], "close.preflight", run_id, {"status": status})
            return self._view(conn, run_id)

    def _fee_variance_check(self, conn, book_id, period):
        pending = conn.execute(
            "SELECT COUNT(*) FROM fee_receivable_variances WHERE book_id=? AND period=? "
            "AND status='pending'",
            (book_id, period),
        ).fetchone()[0]
        advisory = pending > 0 and advisory_policy(conn, book_id, period)
        blocked = pending > 0 and not advisory
        if blocked:
            detail = f"{pending} 笔规费差异尚未核实原因；待查状态不能生成正式凭证"
        elif advisory:
            detail = f"{pending} 笔规费差异待查；已按客户政策提示，不阻断月结"
        else:
            detail = "本期无待查规费差异"
        return {
            "code": "fee_variance_pending",
            "status": "blocked" if blocked else "pass",
            "detail": detail,
            "pending_count": pending,
            "advisory": advisory,
        }

    def _assert_no_open_fee_variances(self, conn, book_id, period):
        check = self._fee_variance_check(conn, book_id, period)
        if check["status"] == "blocked":
            raise AccountingError(f"{check['detail']}，不能完成月结", 409)

    def review(self, actor, run_id, request: CloseCommand):
        company_id = self._company_for_run(actor, run_id)
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            run = self._run(conn, actor, run_id, write=True)
            if run["status"] != "preflight_passed":
                raise AccountingError("只有预检通过的月结才能复核", 409)
            if int(run["version"]) != request.expected_version:
                raise AccountingError("月结版本已变化", 409)
            if run["created_by"] == actor.user_id:
                raise AccountingError("月结预检人与复核人必须分离", 403)
            self._assert_current(conn, actor, run)
            self._assert_no_open_fee_variances(conn, run["book_id"], run["period"])
            conn.execute(
                "UPDATE internal_close_runs SET status='reviewed',reviewed_by=?,reviewed_at=? WHERE id=?",
                (actor.user_id, now(), run_id),
            )
            self._audit(conn, actor, run["book_id"], "close.review", run_id, {})
            return self._view(conn, run_id)

    def lock(self, actor, run_id, request: CloseCommand):
        company_id = self._company_for_run(actor, run_id)
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            run = self._run(conn, actor, run_id, write=True)
            if run["status"] != "reviewed":
                raise AccountingError("只有已复核的月结才能锁期", 409)
            if int(run["version"]) != request.expected_version:
                raise AccountingError("月结版本已变化", 409)
            if conn.execute(
                "SELECT 1 FROM internal_period_locks WHERE book_id=? AND period=?",
                (run["book_id"], run["period"]),
            ).fetchone():
                raise AccountingError("该期间已经内部锁期", 409)
            book = self._assert_current(conn, actor, run)
            self._assert_no_open_fee_variances(conn, book["id"], run["period"])
            if not reviewer_active(conn, book, run["reviewed_by"]):
                raise AccountingError("月结复核权限已变化，请重新预检并复核", 409)
            ledger = conn.execute(
                "SELECT ledger_id FROM ledger_periods WHERE book_id=?", (book["id"],)
            ).fetchone()
            lock_id = uuid4().hex
            conn.execute(
                "INSERT INTO internal_period_locks(id,firm_id,company_id,ledger_id,book_id,period,"
                "close_run_id,locked_by,locked_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    lock_id,
                    book["firm_id"],
                    book["company_id"],
                    ledger["ledger_id"],
                    run["book_id"],
                    run["period"],
                    run_id,
                    actor.user_id,
                    now(),
                ),
            )
            conn.execute(
                "UPDATE internal_close_runs SET status='locked',locked_by=?,locked_at=? WHERE id=?",
                (actor.user_id, now(), run_id),
            )
            self._audit(conn, actor, run["book_id"], "close.lock", run_id, {})
            return self._view(conn, run_id)

    def publish(self, actor, run_id, request: CloseCommand):
        with self.db.transaction(write=True, actor=actor) as conn:
            run = self._run(conn, actor, run_id, write=True)
            self.accounting.access.book(conn, actor, run["book_id"], "review")
            if run["status"] == "published":
                return self._view(conn, run_id)
            if run["status"] != "locked":
                raise AccountingError("只有已锁期的月结才能发布", 409)
            if int(run["version"]) != request.expected_version:
                raise AccountingError("月结版本已变化", 409)
            report_id = run["report_run_id"]
            report = conn.execute(
                "SELECT version FROM report_runs WHERE id=?", (report_id,)
            ).fetchone()
        self.reports.publish(
            actor,
            report_id,
            ReportCommand(expected_version=report["version"], reason=request.reason),
        )
        with self.db.transaction(write=True, actor=actor) as conn:
            self.accounting.access.book(conn, actor, run["book_id"], "review")
            changed = conn.execute(
                "UPDATE internal_close_runs SET status='published',published_by=?,published_at=? "
                "WHERE id=? AND status='locked'",
                (actor.user_id, now(), run_id),
            )
            if changed.rowcount != 1:
                raise AccountingError("月结状态已变化，未发布", 409)
            self._audit(
                conn, actor, run["book_id"], "close.publish", run_id, {"report_id": report_id}
            )
            return self._view(conn, run_id)

    def reopen(self, actor, run_id, request: CloseCommand):
        raise AccountingError("重开策略尚未批准，本批明确禁止重开已锁期", 409)

    def get(self, actor, run_id):
        with self.db.transaction(actor=actor) as conn:
            row = self._run(conn, actor, run_id)
            return {"close": dict(row), "checks": json.loads(row["checks_json"])}

    def list(self, actor, book_id, *, with_capabilities=False):
        with self.db.transaction(actor=actor) as conn:
            book = self._book(conn, actor, book_id)
            rows = conn.execute(
                "SELECT * FROM internal_close_runs WHERE book_id=? ORDER BY period DESC,version DESC",
                (book["id"],),
            ).fetchall()
            runs = [dict(row) for row in rows]
            if with_capabilities:
                return {
                    "runs": runs,
                    "can_prepare": self.accounting.access.can_prepare(conn, actor, book),
                }
            return runs

    def _run(self, conn, actor, run_id, write=False):
        row = conn.execute("SELECT * FROM internal_close_runs WHERE id=?", (run_id,)).fetchone()
        if not row:
            raise AccountingError("月结记录不存在", 404)
        self._book(conn, actor, row["book_id"], write=write)
        return row

    def _view(self, conn, run_id):
        row = conn.execute("SELECT * FROM internal_close_runs WHERE id=?", (run_id,)).fetchone()
        return {"close": dict(row), "checks": json.loads(row["checks_json"])}

    @staticmethod
    def _audit(conn, actor, book_id, action, object_id, details):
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
