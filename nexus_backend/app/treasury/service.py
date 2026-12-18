"""付款指令服务：把三权分立与状态机落在数据库写路径上。"""

from __future__ import annotations

from datetime import date, datetime, timezone
from uuid import uuid4

from ..accounting.access import AccessControl
from ..accounting.database import Database
from ..observability import metrics
from ..accounting.domain import AccountingError
from ..accounting.domain import Actor
from .funding import (
    active_funding_roles,
    apply_settlement_receipt,
    mask_payee_account,
    policy_mode,
    require_account,
    reserved_cents,
    source_approval_fingerprint,
    source_block_reason,
    source_view,
)
from .payments import PaymentRuleError, advance, check_separation, needs_escalation, same_payment

DEFAULT_SINGLE_LIMIT_CENTS = 2_000_000
DEFAULT_DAILY_LIMIT_CENTS = 10_000_000


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class PaymentService:
    def __init__(self, db: Database, access: AccessControl | None = None):
        self.db = db
        self.access = access or AccessControl()

    # -- helpers ---------------------------------------------------------
    def _book(self, conn, actor: Actor, book_id: str, *, write: bool) -> dict:
        # 制单/提交/推进走付钱能力（出纳或账套编辑者），不是账套编辑权本身。
        return self.access.book(conn, actor, book_id, "pay" if write else "read")

    def _order(self, conn, actor: Actor, order_id: str) -> dict:
        row = conn.execute("SELECT * FROM payment_orders WHERE id=?", (order_id,)).fetchone()
        if row is None:
            raise AccountingError("付款指令不存在或无权访问", status=404)
        order = dict(row)
        # 授权走访问层（SQLite/PG 同一条路径），不依赖 PG 专用函数。
        self.access.book(conn, actor, order["book_id"], "read")
        return order

    def _daily_used(self, conn, book_id: str) -> int:
        today = date.today().isoformat()
        row = conn.execute(
            "SELECT COALESCE(SUM(amount_cents),0) AS total FROM payment_orders "
            "WHERE book_id=? AND substr(created_at,1,10)=? AND status NOT IN ('draft','cancelled','rejected')",
            (book_id, today),
        ).fetchone()
        return int(row["total"] or 0)

    def _event(
        self, conn, order: dict, *, before: str, after: str, actor: Actor, reason: str
    ) -> None:
        conn.execute(
            "INSERT INTO payment_events(id,order_id,book_id,from_status,to_status,reason,"
            "actor_user_id,created_at) VALUES(?,?,?,?,?,?,?,?)",
            (
                f"pe-{uuid4().hex[:12]}",
                order["id"],
                order["book_id"],
                before,
                after,
                reason,
                actor.user_id,
                _now(),
            ),
        )

    def _check_source(
        self,
        conn,
        book: dict,
        funding_source_id: str | None,
        amount_cents: int,
        *,
        exclude_order_id: str = "",
        payee: str | None = None,
        payee_account: str | None = None,
        period: str | None = None,
        expected_approval: str | None = None,
    ):
        """付款来源闸门：显式账套必须有来源；任何账套都不得复用已付或超额来源。"""
        mode = policy_mode(conn, book["id"])
        if mode == "explicit" and not funding_source_id:
            raise AccountingError("显式资金授权账套必须指定付款来源并取得显式资金授权", status=409)
        if funding_source_id:
            source = conn.execute(
                "SELECT * FROM payment_sources WHERE id=? AND book_id=? AND firm_id=? "
                "AND company_id=?",
                (
                    funding_source_id,
                    book["id"],
                    book["firm_id"],
                    book["company_id"],
                ),
            ).fetchone()
            if source is None:
                raise AccountingError("付款来源不存在或不属于当前账套", status=404)
            if source["approval_status"] != "approved":
                raise AccountingError(
                    "付款来源尚未取得原审批核准或核准已撤回，禁止付款", status=409
                )
            if source["source_status"] == "already_paid":
                raise AccountingError(
                    "该来源已付款，不得重新发起付款，只能关联回单、核销或记账", status=409
                )
            if source["source_status"] == "manual_review":
                raise AccountingError("该来源处于人工核查状态，核实前禁止付款", status=409)
            if source["source_status"] != "payable":
                raise AccountingError("该来源当前不可付款", status=409)
            if source["settlement_status"] not in ("unpaid", "partial"):
                raise AccountingError("该来源结算状态不允许继续付款", status=409)
            if expected_approval and source_approval_fingerprint(source) != expected_approval:
                raise AccountingError("付款来源核准信息已变更，需重新核准后再付款", status=409)
            if payee is not None and (source["supplier_name"] or "").strip() != str(payee).strip():
                raise AccountingError(
                    "付款指令收款人与核准来源不一致，须按原核准信息付款或重新核准", status=409
                )
            if payee_account is not None:
                source_account = (source["payee_account"] or "").strip()
                if not source_account:
                    raise AccountingError(
                        "核准来源未登记收款账号，不得在付款指令中补入账号，请先重新核准来源",
                        status=409,
                    )
                if source_account != str(payee_account).strip():
                    raise AccountingError(
                        "付款指令收款账号与核准来源不一致，须按原核准信息付款或重新核准",
                        status=409,
                    )
            if (
                not (source["approved_period"] or "").strip()
                or source["approved_period"] != book["period"]
                or source["approved_period"] != period
            ):
                raise AccountingError("付款期间与核准来源业务期间不一致，需重新核准", status=409)
            unknown = conn.execute(
                "SELECT id FROM payment_orders WHERE funding_source_id=? AND status='bank_unknown' "
                "AND id<>? LIMIT 1",
                (funding_source_id, exclude_order_id),
            ).fetchone()
            if unknown is not None:
                raise AccountingError(
                    "该来源存在银行结果未知的付款指令，核实终态前禁止再次付款", status=409
                )
            reserved = reserved_cents(conn, funding_source_id, exclude_order_id)
            available = (
                int(source["approved_amount_cents"]) - int(source["paid_amount_cents"]) - reserved
            )
            if amount_cents > available:
                raise AccountingError(
                    f"付款金额超过来源尚可付余额（尚可付 {max(available, 0)} 分）", status=409
                )
            return source
        return None

    def _legacy_paid_duplicate(
        self, conn, book: dict, *, payee: str, payee_account: str, amount_cents: int
    ):
        return conn.execute(
            "SELECT source_key FROM payment_sources WHERE book_id=? AND firm_id=? "
            "AND company_id=? AND source_status IN ('already_paid','manual_review') "
            "AND supplier_name=? AND approved_amount_cents=? "
            "AND (payee_account='' OR ?='' OR payee_account=?) LIMIT 1",
            (
                book["id"],
                book["firm_id"],
                book["company_id"],
                payee,
                amount_cents,
                payee_account,
                payee_account,
            ),
        ).fetchone()

    # -- commands --------------------------------------------------------
    def _company(self, actor, book_id):
        with self.db.transaction(actor=actor) as conn:
            return self._book(conn, actor, book_id, write=False)["company_id"]

    def _company_for_order(self, actor, order_id):
        with self.db.transaction(actor=actor) as conn:
            return self._order(conn, actor, order_id)["company_id"]

    def create(
        self,
        actor: Actor,
        book_id: str,
        *,
        payee: str,
        payee_account: str,
        amount_cents: int,
        idempotency_key: str,
        period: str,
        single_limit_cents: int = DEFAULT_SINGLE_LIMIT_CENTS,
        daily_limit_cents: int = DEFAULT_DAILY_LIMIT_CENTS,
        funding_source_id: str | None = None,
    ) -> dict:
        if amount_cents <= 0:
            raise AccountingError("付款金额必须大于零", status=422)
        payee_account = require_account(payee_account)
        if not idempotency_key.strip():
            raise PaymentRuleError("付款指令必须有幂等键")
        company_id = self._company(actor, book_id)
        with self.db.transaction(
            actor=actor, company_id=company_id, write=True, write_scope="company"
        ) as conn:
            book = self._book(conn, actor, book_id, write=True)
            return self.create_in_tx(
                conn,
                actor,
                book,
                payee=payee,
                payee_account=payee_account,
                amount_cents=amount_cents,
                idempotency_key=idempotency_key,
                period=period,
                single_limit_cents=single_limit_cents,
                daily_limit_cents=daily_limit_cents,
                funding_source_id=funding_source_id,
            )

    def create_in_tx(
        self,
        conn,
        actor: Actor,
        book: dict,
        *,
        payee: str,
        payee_account: str,
        amount_cents: int,
        idempotency_key: str,
        period: str,
        single_limit_cents: int = DEFAULT_SINGLE_LIMIT_CENTS,
        daily_limit_cents: int = DEFAULT_DAILY_LIMIT_CENTS,
        funding_source_id: str | None = None,
    ) -> dict:
        """在调用方已打开的写事务内创建付款指令（台账制单同事务复用）。"""
        if amount_cents <= 0:
            raise AccountingError("付款金额必须大于零", status=422)
        payee_account = require_account(payee_account)
        if not idempotency_key.strip():
            raise PaymentRuleError("付款指令必须有幂等键")
        existing = conn.execute(
            "SELECT * FROM payment_orders WHERE book_id=? AND idempotency_key=?",
            (book["id"], idempotency_key),
        ).fetchone()
        if existing is not None:
            if not same_payment(idempotency_key, dict(existing)):
                raise AccountingError("幂等键已用于另一笔付款", status=409)
            existing_source = (
                existing["funding_source_id"] if existing["funding_source_id"] is not None else None
            )
            if (
                existing_source != (funding_source_id or None)
                or int(existing["amount_cents"]) != int(amount_cents)
                or (existing["payee"] or "") != payee
                or (existing["payee_account"] or "") != payee_account
                or (existing["period"] or "") != period
            ):
                raise AccountingError("幂等键已用于另一笔付款", status=409)
            if existing_source and existing["funding_source_approval"] is not None:
                current_source = conn.execute(
                    "SELECT * FROM payment_sources WHERE id=? AND book_id=?",
                    (existing_source, book["id"]),
                ).fetchone()
                if (
                    current_source is None
                    or source_approval_fingerprint(current_source)
                    != existing["funding_source_approval"]
                ):
                    raise AccountingError(
                        "幂等键对应的来源核准信息已变化，请重新发起付款", status=409
                    )
            return dict(existing)
        source = self._check_source(
            conn,
            book,
            funding_source_id,
            amount_cents,
            payee=payee,
            payee_account=payee_account,
            period=period,
        )
        approval_snapshot = source_approval_fingerprint(source) if source is not None else None
        if not funding_source_id:
            duplicate = self._legacy_paid_duplicate(
                conn,
                book,
                payee=payee,
                payee_account=payee_account,
                amount_cents=amount_cents,
            )
            if duplicate is not None:
                raise AccountingError(
                    "疑似重复付款：账套内已存在同收款方、同金额的已付款来源 "
                    f"{duplicate['source_key']}，请转人工核查后再处理",
                    status=409,
                )
        escalated = needs_escalation(
            amount_cents,
            single_limit_cents=single_limit_cents,
            daily_used_cents=self._daily_used(conn, book["id"]),
            daily_limit_cents=daily_limit_cents,
        )
        order_id = f"po-{uuid4().hex[:12]}"
        now = _now()
        conn.execute(
            "INSERT INTO payment_orders(id,firm_id,company_id,book_id,period,payee,payee_account,"
            "amount_cents,idempotency_key,status,maker_user_id,escalated,reason,created_at,"
            "updated_at,funding_source_id,funding_source_approval) "
            "VALUES(?,?,?,?,?,?,?,?,?,'draft',?,?,?,?,?,?,?)",
            (
                order_id,
                book["firm_id"],
                book["company_id"],
                book["id"],
                period,
                payee,
                payee_account,
                amount_cents,
                idempotency_key,
                actor.user_id,
                bool(escalated),
                "",
                now,
                now,
                funding_source_id or None,
                approval_snapshot,
            ),
        )
        order = dict(
            conn.execute("SELECT * FROM payment_orders WHERE id=?", (order_id,)).fetchone()
        )
        self._event(conn, order, before="", after="draft", actor=actor, reason="创建付款指令")
        return order

    def submit(self, actor: Actor, order_id: str) -> dict:
        return self._move(actor, order_id, "pending_approval", "")

    def submit_in_tx(self, conn, actor: Actor, order: dict) -> dict:
        """在调用方已打开的写事务内提交付款指令（台账制单同事务复用）。"""
        book = self._book(conn, actor, order["book_id"], write=True)
        self._recheck_order_source(conn, book, order)
        updated = self._apply(conn, actor, order, "pending_approval", "")
        return updated

    def approve(self, actor: Actor, order_id: str, *, voucher_reviewer: str = "") -> dict:
        company_id = self._company_for_order(actor, order_id)
        with self.db.transaction(
            actor=actor, company_id=company_id, write=True, write_scope="company"
        ) as conn:
            order = self._order(conn, actor, order_id)
            # 放款是独立岗位：只有资金审批人（或已有复核权的人）能批，
            # 而「谁能批」与「谁制单」由同一张表的 maker/approver 分开保证。
            book = self.access.book(conn, actor, order["book_id"], "approve_payment")
            try:
                check_separation(order["maker_user_id"], actor.user_id, voucher_reviewer)
            except PaymentRuleError as error:
                raise AccountingError(str(error), status=403) from error
            if order["status"] != "pending_approval":
                try:
                    advance(order["status"], "approved", reason="")
                except PaymentRuleError as error:
                    raise AccountingError(str(error), status=409) from error
            # 审批时复查来源：期间被关单、转人工、已付、超额或出现 unknown 在途均拒绝。
            if order["funding_source_id"]:
                self._check_source(
                    conn,
                    book,
                    order["funding_source_id"],
                    int(order["amount_cents"]),
                    exclude_order_id=order["id"],
                    payee=order["payee"],
                    payee_account=order["payee_account"],
                    period=order["period"],
                    expected_approval=order.get("funding_source_approval"),
                )
            elif policy_mode(conn, order["book_id"]) == "explicit":
                raise AccountingError("显式资金授权账套的付款必须关联付款来源", status=409)
            return self._apply(conn, actor, order, "approved", "")

    def advance_external(
        self,
        actor: Actor,
        order_id: str,
        target: str,
        *,
        reason: str = "",
        receipt_key: str | None = None,
    ) -> dict:
        if target not in {
            "queued_for_bank",
            "submitted",
            "succeeded",
            "failed",
            "bounced",
            "bank_unknown",
        }:
            raise AccountingError("请使用专用的付款提交或独立审批入口", status=409)
        return self._move(actor, order_id, target, reason, receipt_key=receipt_key)

    # -- internals -------------------------------------------------------
    def _recheck_order_source(self, conn, book: dict, order: dict) -> None:
        if order.get("funding_source_id"):
            self._check_source(
                conn,
                book,
                order["funding_source_id"],
                int(order["amount_cents"]),
                exclude_order_id=order["id"],
                payee=order["payee"],
                payee_account=order["payee_account"],
                period=order["period"],
                expected_approval=order.get("funding_source_approval"),
            )
        elif policy_mode(conn, order["book_id"]) == "explicit":
            raise AccountingError("显式资金授权账套的付款必须关联付款来源", status=409)

    def _move(
        self,
        actor: Actor,
        order_id: str,
        target: str,
        reason: str,
        *,
        receipt_key: str | None = None,
    ) -> dict:
        company_id = self._company_for_order(actor, order_id)
        with self.db.transaction(
            actor=actor, company_id=company_id, write=True, write_scope="company"
        ) as conn:
            order = self._order(conn, actor, order_id)
            # 推进状态同样是付钱动作（提交、送银行、记退回），必须走付钱能力；
            # 只校验 read 会让被撤销的出纳继续推进别人的付款。
            book = self.access.book(conn, actor, order["book_id"], "pay")
            if target in {"pending_approval", "queued_for_bank", "submitted"}:
                self._recheck_order_source(conn, book, order)
            view = self._apply(conn, actor, order, target, reason, receipt_key=receipt_key)
        metrics.payment_state(target)
        return view

    def _apply(
        self,
        conn,
        actor: Actor,
        order: dict,
        target: str,
        reason: str,
        *,
        receipt_key: str | None = None,
    ) -> dict:
        try:
            advance(order["status"], target, reason=reason)
        except PaymentRuleError as error:
            raise AccountingError(str(error), status=409) from error
        if target == "succeeded" and order.get("funding_source_id"):
            if receipt_key is not None and not receipt_key.strip():
                raise AccountingError("确认付款成功须填写银行回单号", 422)
            self._settle_source(conn, actor, order, receipt_key=receipt_key)
        sets = ["status=?", "updated_at=?"]
        params = [target, _now()]
        if target == "approved":
            sets.append("approver_user_id=?")
            params.append(actor.user_id)
        if reason:
            sets.append("reason=?")
            params.append(reason)
        params.append(order["id"])
        conn.execute(f"UPDATE payment_orders SET {', '.join(sets)} WHERE id=?", params)
        self._event(conn, order, before=order["status"], after=target, actor=actor, reason=reason)
        return dict(
            conn.execute("SELECT * FROM payment_orders WHERE id=?", (order["id"],)).fetchone()
        )

    @staticmethod
    def _settle_source(conn, actor: Actor, order: dict, *, receipt_key: str | None = None) -> None:
        source = conn.execute(
            "SELECT * FROM payment_sources WHERE id=? AND book_id=?",
            (order["funding_source_id"], order["book_id"]),
        ).fetchone()
        if source is None:
            raise AccountingError("付款来源不存在，无法回写结算", status=409)
        book = {
            "id": order["book_id"],
            "firm_id": order["firm_id"],
            "company_id": order["company_id"],
        }
        apply_settlement_receipt(
            conn,
            book,
            actor,
            source,
            kind="paid",
            amount_cents=int(order["amount_cents"]),
            request_key=f"order:{order['id']}:paid",
            receipt_key=receipt_key.strip() if receipt_key else f"order:{order['id']}",
            order_id=order["id"],
            note="付款指令成功自动回写",
            audit_action="funding.settlement_written_back",
        )

    def list_orders(self, actor: Actor, book_id: str, *, status: str | None = None) -> list[dict]:
        with self.db.transaction(actor=actor) as conn:
            self._book(conn, actor, book_id, write=False)
            sql = "SELECT * FROM payment_orders WHERE book_id=?"
            params: list = [book_id]
            if status:
                sql += " AND status=?"
                params.append(status)
            sql += " ORDER BY created_at DESC LIMIT 200"
            return [dict(row) for row in conn.execute(sql, params).fetchall()]

    def desk(self, actor: Actor, book_id: str) -> dict:
        """出纳台口径：本账套的付款岗位、我能不能制单/审批、以及指令清单。

        单独一个只读投影，而不是把 roles 塞进 list_orders 的返回——列表的契约
        已经是数组，改成对象会让既有调用方静默读错。
        """
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            roles = sorted(self.access.payment_roles(conn, actor, book_id))
            funding_mode = policy_mode(conn, book_id)
            funding_roles = sorted(active_funding_roles(conn, actor, book_id))
            source_rows = conn.execute(
                "SELECT * FROM payment_sources WHERE book_id=? AND firm_id=? AND company_id=? "
                "ORDER BY created_at DESC LIMIT 200",
                (book_id, book["firm_id"], book["company_id"]),
            ).fetchall()
            source_views = []
            source_by_id = {}
            for row in source_rows:
                view = source_view(conn, row)
                projected = {
                    "id": view["id"],
                    "source_key": view["source_key"],
                    "source_type": view["source_type"],
                    "source_ref": view["source_ref"],
                    "supplier_name": view["supplier_name"],
                    "payee_account_masked": mask_payee_account(view["payee_account"]),
                    "approval_status": view["approval_status"],
                    "source_status": view["source_status"],
                    "settlement_status": view["settlement_status"],
                    "approved_amount_cents": view["approved_amount_cents"],
                    "paid_amount_cents": view["paid_amount_cents"],
                    "reserved_cents": view["reserved_cents"],
                    "available_cents": view["available_cents"],
                    "review_reason": view["review_reason"],
                    "blocked_reason": source_block_reason(view),
                    "payable": view["payable"],
                }
                source_views.append(projected)
                source_by_id[view["id"]] = projected
            reviewer_ids = conn.execute(
                "SELECT u.id, u.name FROM users u "
                "LEFT JOIN memberships m ON m.user_id=u.id AND m.firm_id=? "
                "LEFT JOIN effective_book_access a ON a.book_id=? AND a.firm_id=? AND a.user_id=u.id "
                "LEFT JOIN company_memberships cm ON cm.company_id=? AND cm.user_id=u.id "
                "WHERE u.active=1 AND (m.role IS NOT NULL OR a.user_id IS NOT NULL "
                "OR cm.user_id IS NOT NULL) ORDER BY u.id",
                (book["firm_id"], book_id, book["firm_id"], book["company_id"]),
            ).fetchall()
            independent_reviewers = []
            for candidate in reviewer_ids:
                try:
                    candidate_book = self.access.book(
                        conn,
                        Actor(candidate["id"], book["firm_id"]),
                        book_id,
                        "read",
                    )
                except AccountingError:
                    continue
                if candidate_book["permissions"].get("review") and not candidate_book.get(
                    "effective_conflicts"
                ):
                    independent_reviewers.append(
                        {"user_id": candidate["id"], "name": candidate["name"]}
                    )
            orders = []
            for row in conn.execute(
                "SELECT * FROM payment_orders WHERE book_id=? ORDER BY created_at DESC LIMIT 200",
                (book_id,),
            ).fetchall():
                order = dict(row)
                order["payee_account"] = mask_payee_account(order.get("payee_account") or "")
                source = source_by_id.get(order.get("funding_source_id") or "")
                order["source"] = source
                orders.append(order)
        return {
            "book_id": book["id"],
            "period": book["period"],
            "roles": roles,
            "funding_mode": funding_mode,
            "funding_roles": funding_roles,
            "independent_reviewers": independent_reviewers,
            "reviewer_hint": (
                None
                if independent_reviewers
                else "当前账套没有合格复核员：请由事务所主管安排具备复核能力且无职责冲突的"
                "人员，并重新检查岗位授权与复核委托后再办理。"
            ),
            "permissions": {
                "pay": bool(book["permissions"].get("pay")),
                "approve_payment": bool(book["permissions"].get("approve_payment")),
            },
            "sources": source_views,
            "orders": orders,
            "separation": "制单人与资金审批人必须是不同的人；出纳与资金审批人都不能代替独立复核。",
        }
