"""OPT07 银行回单、流水、合同与往来核销。

四种独立事实分别落库，互不合并：
1. 回单与流水匹配：writeoff_receipts.state / matched_line_id 与订单 match_status；
2. 银行分录关联：vendor line 由 subledger.match_bank_line 建立
   bank_statement_lines.matched_voucher_line_id 与 writeoff_orders.bank_link_voucher_line_id；
3. 应收应付核销：writeoff_allocations → subledger_allocations（往来余额在确认/过账时变化）；
4. 正式记账：手工凭证草稿、复核、过账（voucher_status / voucher_review_request_id / voucher_id）。

所有写入在单个数据库写事务内完成；不新增任何记账实现，凭证一律复用既有
PostingService / ManualReviewService，核销复用 SubledgerService。
"""

from __future__ import annotations

from datetime import date
import hashlib
import json
from uuid import uuid4

from ..accounting.domain import AccountingError
from ..accounting.invariants import money_to_cents
from ..accounting.review_policy_models import ManualReviewApproval, ManualReviewPost
from ..accounting.service import AccountingService, now
from ..connectors.business import ensure_pool_item
from ..posting.manual_review import ManualReviewService
from ..posting.models import ManualLine, ManualVoucher
from ..subledger.models import (
    AllocationCreate,
    AllocationPart,
    AllocationReverse,
    BankMatch,
)
from ..subledger.service import SubledgerService
from .bank_formats import parse_bank_file, file_bytes
from .models import (
    WriteoffConfirm,
    WriteoffImportCreate,
    WriteoffOrderCreate,
    WriteoffPost,
    WriteoffReject,
    WriteoffReview,
    WriteoffReverse,
    WriteoffSuggestionQuery,
    WriteoffVersionRequest,
)


def _money(cents: int) -> str:
    cents = int(cents)
    sign = "-" if cents < 0 else ""
    return f"{sign}{abs(cents) // 100}.{abs(cents) % 100:02d}"


def _fp(value) -> str:
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _new_id(prefix: str) -> str:
    return prefix + uuid4().hex[:24]


FACT_LABELS = {
    "receipt_statement_match": "回单与流水匹配",
    "bank_entry_link": "银行分录关联",
    "subledger_allocation": "应收应付核销",
    "voucher_posting": "正式记账",
}


class WriteoffService:
    def __init__(self, db):
        self.db = db
        self.accounting = AccountingService(db)
        self.access = self.accounting.access
        self.subledger = SubledgerService(db)
        self.reviews = ManualReviewService(db)

    # ------------------------------------------------------------------ helpers
    def _read_book(self, actor, book_id):
        with self.db.transaction(actor=actor) as conn:
            return self.access.book(conn, actor, book_id, "read")

    @staticmethod
    def _period_problem(conn, book):
        if book["period_status"] != "open":
            return "当前期间已关闭，不能办理核销"
        if conn.execute(
            "SELECT 1 FROM internal_period_locks WHERE book_id=?", (book["id"],)
        ).fetchone():
            return "当前期间已锁定，不能办理核销"
        return None

    def _require_open_period(self, conn, book):
        problem = self._period_problem(conn, book)
        if problem:
            raise AccountingError(problem, 403)

    @staticmethod
    def _ledger_id(conn, book_id):
        row = conn.execute(
            "SELECT ledger_id FROM ledger_periods WHERE book_id=?", (book_id,)
        ).fetchone()
        if not row:
            raise AccountingError("账套未关联长期账套", 409)
        return row["ledger_id"]

    def _lock_items(self, conn, book_id, item_ids):
        if not self.db.is_postgres or not item_ids:
            return
        # subledger_items 对运行角色仅授予 SELECT/INSERT（append-only，无 UPDATE），
        # 不能使用 SELECT ... FOR UPDATE；改用按账套+事项固定排序的事务级咨询锁，
        # 保证并发核销在同一事项上串行计算剩余可核销金额。
        for item_id in sorted(set(item_ids)):
            conn.execute(
                "SELECT pg_advisory_xact_lock(hashtext(?), hashtext(?))",
                (f"writeoff:{book_id}", f"item:{item_id}"),
            ).fetchall()

    def _event(self, conn, actor, book, kind, *, order_id=None, file_id=None, detail=None):
        at = now()
        conn.execute(
            "INSERT INTO writeoff_events(id,firm_id,company_id,book_id,order_id,file_id,kind,"
            "detail_json,actor_id,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                _new_id("woev_"),
                actor.firm_id,
                book["company_id"],
                book["id"],
                order_id,
                file_id,
                kind,
                json.dumps(detail or {}, ensure_ascii=False),
                actor.user_id,
                at,
            ),
        )

    def _ensure_exception(
        self,
        conn,
        actor,
        book,
        *,
        kind,
        dedup_key,
        title,
        category,
        source_id,
        source_ref,
        detail,
        at,
    ):
        existing = conn.execute(
            "SELECT * FROM writeoff_exceptions WHERE firm_id=? AND company_id=? AND dedup_key=?",
            (actor.firm_id, book["company_id"], dedup_key),
        ).fetchone()
        if existing:
            return existing["id"], existing["pool_item_id"], False
        # Several independent problems can refer to one file. Keep the file
        # reference on the write-off issue and link the pool to the issue.
        exception_id = _new_id("woe_")
        pool_id, _created = ensure_pool_item(
            conn,
            actor,
            company_id=book["company_id"],
            book_id=book["id"],
            dedup_key=dedup_key,
            title=title,
            category=category,
            source_id=exception_id,
            source_ref=source_ref,
            detail=json.dumps(detail, ensure_ascii=False),
            at=at,
        )
        conn.execute(
            "INSERT INTO writeoff_exceptions(id,firm_id,company_id,book_id,kind,dedup_key,"
            "pool_item_id,source_type,source_id,detail_json,created_by,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                exception_id,
                actor.firm_id,
                book["company_id"],
                book["id"],
                kind,
                dedup_key,
                pool_id,
                "bank_file",
                source_id,
                json.dumps(detail, ensure_ascii=False),
                actor.user_id,
                at,
            ),
        )
        return exception_id, pool_id, True

    # -------------------------------------------------------- receipt matching
    @staticmethod
    def _normalize_name(value):
        return (value or "").strip().lower()

    def _line_meta(self, conn, line_id):
        return conn.execute(
            "SELECT * FROM writeoff_statement_meta WHERE line_id=?", (line_id,)
        ).fetchone()

    def _statement_line(self, conn, book_id, line_id):
        row = conn.execute(
            "SELECT * FROM bank_statement_lines WHERE id=? AND book_id=?", (line_id, book_id)
        ).fetchone()
        if not row:
            raise AccountingError("银行流水不存在或不属于当前账套", 404)
        return row

    def _receipt(self, conn, book_id, receipt_id):
        row = conn.execute(
            "SELECT * FROM writeoff_receipts WHERE id=? AND book_id=?", (receipt_id, book_id)
        ).fetchone()
        if not row:
            raise AccountingError("银行回单不存在或不属于当前账套", 404)
        return row

    def _receipt_candidates(self, conn, book_id, receipt):
        from .recheck import proxy_hint

        if proxy_hint(receipt):
            return []
        ambiguous_lines = self._ambiguous_statement_lines(conn, book_id)
        target = (
            receipt["amount_cents"] if receipt["direction"] == "in" else -receipt["amount_cents"]
        )
        lines = conn.execute(
            "SELECT l.id AS line_id, l.line_date, l.amount_cents, m.bank, m.purpose, m.summary, "
            "m.counterparty_name AS meta_name, m.counterparty_account AS meta_account, "
            "m.serial_no AS meta_serial, m.receipt_ref AS meta_receipt_ref, "
            "m.contract_no AS meta_contract, m.source_file_id AS meta_file_id "
            "FROM bank_statement_lines l JOIN writeoff_statement_meta m ON m.line_id=l.id "
            "AND m.book_id=l.book_id AND m.trade_date=l.line_date AND m.signed_cents=l.amount_cents "
            "WHERE l.book_id=? AND l.status='unmatched' AND l.matched_voucher_line_id IS NULL "
            "AND l.line_date=? AND l.amount_cents=? AND m.bank=? AND m.our_account=? "
            "AND m.counterparty_account=? AND m.counterparty_name<>'' ORDER BY l.id",
            (
                book_id,
                receipt["trade_date"],
                target,
                receipt["bank"],
                receipt["our_account"],
                receipt["counterparty_account"],
            ),
        ).fetchall()
        candidates = []
        for line in lines:
            if line["line_id"] in ambiguous_lines:
                # 已被判定为歧义的流水不能作为任何一张回单的唯一候选。
                continue
            if (
                proxy_hint(line)
                or (line["meta_receipt_ref"] and line["meta_receipt_ref"] != receipt["receipt_no"])
                or self._normalize_name(line["meta_name"])
                != self._normalize_name(receipt["counterparty_name"])
                or (
                    line["meta_contract"]
                    and receipt["contract_no"]
                    and line["meta_contract"] != receipt["contract_no"]
                )
            ):
                continue
            reasons = []
            score = 0
            if self._normalize_name(line["meta_name"]) and self._normalize_name(
                line["meta_name"]
            ) == self._normalize_name(receipt["counterparty_name"]):
                reasons.append("对方名称一致")
                score += 2
            if line["meta_account"] and line["meta_account"] == receipt["counterparty_account"]:
                reasons.append("对方账号一致")
                score += 3
            if receipt["contract_no"] and line["meta_contract"] == receipt["contract_no"]:
                reasons.append("合同号一致")
                score += 1
            if line["meta_receipt_ref"] and line["meta_receipt_ref"] == receipt["receipt_no"]:
                reasons.append("流水引用回单号一致")
                score += 4
            if not reasons:
                continue
            candidates.append(
                {
                    "line_id": line["line_id"],
                    "line_date": line["line_date"],
                    "amount_cents": int(line["amount_cents"]),
                    "amount": _money(line["amount_cents"]),
                    "counterparty_name": line["meta_name"] or "",
                    "counterparty_account": line["meta_account"] or "",
                    "serial_no": line["meta_serial"] or "",
                    "receipt_ref": line["meta_receipt_ref"] or "",
                    "contract_no": line["meta_contract"] or "",
                    "bank": line["bank"] or "",
                    "source_file_id": line["meta_file_id"],
                    "score": score,
                    "reasons": reasons,
                }
            )
        candidates.sort(key=lambda c: (-c["score"], c["line_date"] or "", c["line_id"]))
        return candidates

    def _ambiguous_statement_lines(self, conn, book_id):
        rows = conn.execute(
            "SELECT detail_json FROM writeoff_exceptions WHERE book_id=? "
            "AND kind='ambiguous_statement'",
            (book_id,),
        ).fetchall()
        lines = set()
        for row in rows:
            try:
                detail = json.loads(row["detail_json"] or "{}")
            except (TypeError, ValueError):
                continue
            line_id = detail.get("line_id") if isinstance(detail, dict) else None
            if line_id:
                lines.add(line_id)
        return lines

    def _pair_problem(self, receipt, line_row, meta):
        if int(receipt["amount_cents"]) != abs(int(line_row["amount_cents"])):
            return "回单金额与银行流水金额不一致"
        if receipt["direction"] == "in" and int(line_row["amount_cents"]) <= 0:
            return "回单收款方向与流水贷方方向不一致"
        if receipt["direction"] == "out" and int(line_row["amount_cents"]) >= 0:
            return "回单付款方向与流水借方方向不一致"
        if meta is None:
            return None
        if meta["our_account"] != receipt["our_account"] or meta["bank"] != receipt["bank"]:
            return "回单银行或本方账号与流水不一致"
        if meta["trade_date"] != receipt["trade_date"]:
            return "回单交易日期与流水不一致"
        receipt_name = self._normalize_name(receipt["counterparty_name"])
        meta_name = self._normalize_name(meta["counterparty_name"])
        if receipt_name and meta_name and receipt_name != meta_name:
            return "回单交易对象与流水对方户名不一致"
        if (
            receipt["counterparty_account"]
            and meta["counterparty_account"]
            and receipt["counterparty_account"] != meta["counterparty_account"]
        ):
            return "回单对方账号与流水对方账号不一致"
        if (
            receipt["contract_no"]
            and meta["contract_no"]
            and receipt["contract_no"] != meta["contract_no"]
        ):
            return "回单合同号与流水合同号不一致"
        if meta["receipt_ref"] and meta["receipt_ref"] != receipt["receipt_no"]:
            return "流水关联回单号与回单编号不一致"
        return None

    # ------------------------------------------------------------------ import
    def _file_view(self, row):
        item = dict(row)
        item["bank_label"] = "成都银行" if row["bank"] == "chengdu_bank" else "工商银行"
        item["kind_label"] = "银行回单" if row["kind"] == "bank_receipt" else "银行流水"
        return item

    def import_file(self, actor, payload: WriteoffImportCreate, *, intake=None):
        raw = file_bytes(payload.content)
        sha = hashlib.sha256(raw).hexdigest()
        rows = parse_bank_file(payload.bank, payload.kind, payload.filename, raw)
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, payload.book_id, "edit")
            company_id = book["company_id"]
            if payload.bank_account_id:
                account = conn.execute(
                    "SELECT id FROM bank_accounts WHERE id=? AND firm_id=? "
                    "AND book_id=? AND active=?",
                    (payload.bank_account_id, actor.firm_id, payload.book_id, True),
                ).fetchone()
                if not account:
                    raise AccountingError("银行账户不存在、已停用或不属于当前账套", 422)
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, payload.book_id, "edit")
            from .bank_overlap import mapped_statements, specific_conflict
            from .intake import _may_register, validate_registration

            if not _may_register(conn, actor, book, payload.kind):
                if payload.kind == "bank_statement":
                    raise AccountingError("银行流水导入需要复核权限，请交有权复核人办理", 403)
                raise AccountingError("请从导入资料交有账套编辑授权的核算岗登记", 403)
            self._require_open_period(conn, book)
            prior = conn.execute(
                "SELECT * FROM writeoff_bank_files WHERE firm_id=? AND company_id=? "
                "AND idempotency_key=?",
                (actor.firm_id, company_id, payload.idempotency_key),
            ).fetchone()
            if prior:
                if (
                    prior["sha256"] == sha
                    and prior["book_id"] == book["id"]
                    and prior["kind"] == payload.kind
                    and prior["bank"] == payload.bank
                ):
                    return {"file": self._file_view(prior), "replay": True}
                raise AccountingError("幂等键已用于不同内容的导入文件", 409)
            if (
                intake is None
                and conn.execute(
                    "SELECT 1 FROM writeoff_intakes WHERE book_id=? AND kind=? AND sha256=?",
                    (book["id"], payload.kind, sha),
                ).fetchone()
            ):
                raise AccountingError(
                    "该资料已有交接任务，请从导入资料打开原任务，由另一位经办人核对登记", 409
                )
            if intake is not None:
                validate_registration(conn, book, *intake)
            elif payload.kind == "bank_statement":
                other_route = mapped_statements(conn, book, payload.kind)
                for item in rows:
                    if conflict := specific_conflict(item, other_route):
                        raise AccountingError(conflict, 409)
            same_file = conn.execute(
                "SELECT * FROM writeoff_bank_files WHERE firm_id=? AND company_id=? "
                "AND book_id=? AND kind=? AND sha256=?",
                (actor.firm_id, company_id, book["id"], payload.kind, sha),
            ).fetchone()
            if same_file:
                raise AccountingError("该文件内容已导入，请勿重复提交", 409)
            at = now()
            # The ledger enforces book-wide reference uniqueness, but two banks
            # can issue the same receipt or serial. Keep original document
            # references in statement metadata; disambiguate only known accounts.
            refs = {}
            if payload.kind == "bank_statement":
                refs = {
                    r["external_ref"]: (r["bank"], r["our_account"])
                    for r in conn.execute(
                        "SELECT l.external_ref,m.bank,m.our_account FROM bank_statement_lines l "
                        "LEFT JOIN writeoff_statement_meta m ON m.line_id=l.id AND m.book_id=l.book_id "
                        "WHERE l.book_id=? AND l.external_ref IS NOT NULL",
                        (book["id"],),
                    ).fetchall()
                }
            file_id = _new_id("wof_")
            conn.execute(
                "INSERT INTO writeoff_bank_files(id,firm_id,company_id,book_id,bank,kind,"
                "filename,sha256,idempotency_key,total_rows,imported_rows,duplicate_rows,"
                "rejected_rows,exception_count,reason,created_by,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    file_id,
                    actor.firm_id,
                    company_id,
                    book["id"],
                    payload.bank,
                    payload.kind,
                    payload.filename[:200],
                    sha,
                    payload.idempotency_key,
                    0,
                    0,
                    0,
                    0,
                    0,
                    payload.reason,
                    actor.user_id,
                    at,
                ),
            )
            imported = duplicates = rejected = exceptions = 0
            created_receipts = []
            created_lines = []
            exception_rows = []
            for row_no, row in enumerate(rows, start=1):
                if payload.kind == "bank_receipt":
                    existing = conn.execute(
                        "SELECT * FROM writeoff_receipts WHERE firm_id=? AND company_id=? "
                        "AND bank=? AND external_key=?",
                        (
                            actor.firm_id,
                            company_id,
                            payload.bank,
                            row["external_key"],
                        ),
                    ).fetchone()
                    if existing is None:
                        existing = conn.execute(
                            "SELECT * FROM writeoff_receipts WHERE firm_id=? AND company_id=? "
                            "AND book_id=? AND bank=? AND receipt_no=?",
                            (
                                actor.firm_id,
                                company_id,
                                book["id"],
                                payload.bank,
                                row["receipt_no"],
                            ),
                        ).fetchone()
                    if existing is not None:
                        duplicates += 1
                        dedup = f"writeoff:duplicate_receipt:{payload.bank}:{row['external_key']}"
                        exc_id, pool_id, created = self._ensure_exception(
                            conn,
                            actor,
                            book,
                            kind="duplicate_receipt",
                            dedup_key=dedup,
                            title=f"重复回单 {row['receipt_no']} 未再次入账",
                            category="other",
                            source_id=file_id,
                            source_ref=row["external_key"],
                            detail={
                                "existing_receipt_id": existing["id"],
                                "existing_book_id": existing["book_id"],
                                "file_id": file_id,
                                "row": row_no,
                                "receipt_no": row["receipt_no"],
                                "amount": _money(row["amount_cents"]),
                            },
                            at=at,
                        )
                        if created:
                            exceptions += 1
                            exception_rows.append({"exception_id": exc_id, "pool_item_id": pool_id})
                        continue
                    if row["trade_date"][:7] != book["period"]:
                        rejected += 1
                        dedup = f"writeoff:cross_period:{payload.bank}:{row['external_key']}"
                        exc_id, pool_id, created = self._ensure_exception(
                            conn,
                            actor,
                            book,
                            kind="cross_period",
                            dedup_key=dedup,
                            title=f"跨期回单 {row['receipt_no']}（{row['trade_date']}）",
                            category="other",
                            source_id=file_id,
                            source_ref=row["external_key"],
                            detail={
                                "book_period": book["period"],
                                "trade_date": row["trade_date"],
                                "receipt_no": row["receipt_no"],
                                "file_id": file_id,
                                "row": row_no,
                            },
                            at=at,
                        )
                        if created:
                            exceptions += 1
                            exception_rows.append({"exception_id": exc_id, "pool_item_id": pool_id})
                        continue
                    receipt_id = _new_id("wor_")
                    conn.execute(
                        "INSERT INTO writeoff_receipts(id,firm_id,company_id,book_id,bank,"
                        "external_key,receipt_no,trade_date,direction,our_name,our_account,"
                        "counterparty_name,counterparty_account,amount_cents,purpose,summary,"
                        "contract_no,source_file_id,source_row,state,created_by,created_at) "
                        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            receipt_id,
                            actor.firm_id,
                            company_id,
                            book["id"],
                            payload.bank,
                            row["external_key"],
                            row["receipt_no"],
                            row["trade_date"],
                            row["direction"],
                            row["our_name"],
                            row["our_account"],
                            row["counterparty_name"],
                            row["counterparty_account"],
                            row["amount_cents"],
                            row["purpose"],
                            row["summary"],
                            row["contract_no"],
                            file_id,
                            row_no,
                            "unmatched",
                            actor.user_id,
                            at,
                        ),
                    )
                    imported += 1
                    created_receipts.append(receipt_id)
                else:
                    existing_meta = conn.execute(
                        "SELECT * FROM writeoff_statement_meta WHERE firm_id=? AND company_id=? "
                        "AND book_id=? AND bank=? AND external_key=?",
                        (actor.firm_id, company_id, book["id"], payload.bank, row["external_key"]),
                    ).fetchone()
                    if existing_meta is not None:
                        duplicates += 1
                        dedup = f"writeoff:duplicate_statement:{payload.bank}:{row['external_key']}"
                        exc_id, pool_id, created = self._ensure_exception(
                            conn,
                            actor,
                            book,
                            kind="duplicate_statement",
                            dedup_key=dedup,
                            title=f"重复流水 {row['serial_no']} 未再次入账",
                            category="other",
                            source_id=file_id,
                            source_ref=row["external_key"],
                            detail={
                                "existing_line_id": existing_meta["line_id"],
                                "file_id": file_id,
                                "row": row_no,
                                "serial_no": row["serial_no"],
                            },
                            at=at,
                        )
                        if created:
                            exceptions += 1
                            exception_rows.append({"exception_id": exc_id, "pool_item_id": pool_id})
                        continue
                    if row["trade_date"][:7] != book["period"]:
                        rejected += 1
                        dedup = f"writeoff:cross_period:{payload.bank}:{row['external_key']}"
                        exc_id, pool_id, created = self._ensure_exception(
                            conn,
                            actor,
                            book,
                            kind="cross_period",
                            dedup_key=dedup,
                            title=f"跨期流水 {row['serial_no']}（{row['trade_date']}）",
                            category="other",
                            source_id=file_id,
                            source_ref=row["external_key"],
                            detail={
                                "book_period": book["period"],
                                "trade_date": row["trade_date"],
                                "serial_no": row["serial_no"],
                                "file_id": file_id,
                                "row": row_no,
                            },
                            at=at,
                        )
                        if created:
                            exceptions += 1
                            exception_rows.append({"exception_id": exc_id, "pool_item_id": pool_id})
                        continue
                    reference = row["external_ref"][:200]
                    owner = (payload.bank, row["our_account"])
                    if reference in refs:
                        known = refs[reference]
                        if not known[0] or known == owner:
                            raise AccountingError("本账套的银行引用编号重复，请核对原件与账号", 409)
                        reference = "wo:" + _fp(row["external_key"])
                        if reference in refs:
                            raise AccountingError("本账套的银行流水标识重复，请核对原件", 409)
                    refs[reference] = owner
                    line_id = _new_id("bsl_")
                    description = (
                        f"{row['counterparty_name']} {row['summary'] or row['purpose']}".strip()
                        or "银行流水"
                    )[:500]
                    conn.execute(
                        "INSERT INTO bank_statement_lines(id,book_id,period,line_date,description,"
                        "amount_cents,status,created_by,created_at,bank_account_id,source_id,"
                        "external_ref) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            line_id,
                            book["id"],
                            book["period"],
                            row["trade_date"],
                            description,
                            row["signed_cents"],
                            "unmatched",
                            actor.user_id,
                            at,
                            payload.bank_account_id,
                            None,
                            reference,
                        ),
                    )
                    conn.execute(
                        "INSERT INTO writeoff_statement_meta(line_id,firm_id,company_id,book_id,"
                        "bank,our_name,our_account,serial_no,trade_date,direction,amount_cents,"
                        "signed_cents,balance_cents,counterparty_name,counterparty_account,"
                        "summary,purpose,contract_no,receipt_ref,external_key,source_file_id,"
                        "source_row,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            line_id,
                            actor.firm_id,
                            company_id,
                            book["id"],
                            payload.bank,
                            row["our_name"],
                            row["our_account"],
                            row["serial_no"],
                            row["trade_date"],
                            row["direction"],
                            row["amount_cents"],
                            row["signed_cents"],
                            row["balance_cents"],
                            row["counterparty_name"],
                            row["counterparty_account"],
                            row["summary"],
                            row["purpose"],
                            row["contract_no"],
                            row["receipt_ref"],
                            row["external_key"],
                            file_id,
                            row_no,
                            actor.user_id,
                            at,
                        ),
                    )
                    imported += 1
                    created_lines.append(line_id)
            if imported:
                from ..automation.followups import enqueue
                from .recheck import check_intake

                new_problems, _ = check_intake(self, conn, actor, book, file_id, payload.kind, at)
                exceptions += len(new_problems)
                exception_rows.extend(new_problems)
                enqueue(conn, actor, book, "bank_intake", file_id, sha)
            conn.execute(
                "UPDATE writeoff_bank_files SET total_rows=?,imported_rows=?,duplicate_rows=?,"
                "rejected_rows=?,exception_count=? WHERE id=?",
                (len(rows), imported, duplicates, rejected, exceptions, file_id),
            )
            self._event(
                conn,
                actor,
                book,
                "file_imported",
                file_id=file_id,
                detail={
                    "bank": payload.bank,
                    "kind": payload.kind,
                    "filename": payload.filename,
                    "total_rows": len(rows),
                    "imported_rows": imported,
                    "duplicate_rows": duplicates,
                    "rejected_rows": rejected,
                    "exception_count": exceptions,
                },
            )
            final = conn.execute(
                "SELECT * FROM writeoff_bank_files WHERE id=?", (file_id,)
            ).fetchone()
            return {
                "file": self._file_view(final),
                "replay": False,
                "created": {"receipts": created_receipts, "statement_lines": created_lines},
                "exceptions": exception_rows,
            }

    # ---------------------------------------------------------------- overview
    @staticmethod
    def _origin(conn, item):
        if item["original_date"][:7] == item["period"]:
            return {}
        if item["source_kind"] != "opening" or not item["source_id"]:
            return None
        trace = conn.execute(
            "SELECT s.source_item_id, b.id AS bridge_id, b.source_lock_id "
            "FROM subledger_bridge_items s JOIN subledger_period_bridges b ON b.id=s.bridge_id "
            "JOIN internal_period_locks l ON l.id=b.source_lock_id AND l.book_id=b.source_book_id "
            "JOIN ledger_periods src ON src.book_id=b.source_book_id AND src.ledger_id=b.ledger_id "
            "JOIN ledger_periods dst ON dst.book_id=b.book_id AND dst.ledger_id=b.ledger_id "
            "WHERE s.target_item_id=? AND s.book_id=? AND b.book_id=s.book_id AND b.id=? "
            "AND s.remaining_cents=? AND s.company_id=b.company_id AND s.firm_id=b.firm_id",
            (item["id"], item["book_id"], item["source_id"], item["amount_cents"]),
        ).fetchone()
        return dict(trace) if trace else None

    @staticmethod
    def _open_items(conn, book_id, *, preview=False):
        # Select actionable rows before pagination. The immutable item can
        # still say "open" after collection or a full source reversal.
        query = (
            "SELECT i.*, e.name AS counterparty_name,r.cents AS live_cents FROM subledger_items i "
            "JOIN c01_item_residuals r ON r.id=i.id AND r.book_id=i.book_id "
            "LEFT JOIN company_master_entities e ON e.id=i.counterparty_id AND e.kind='counterparty' "
            "WHERE i.book_id=? AND i.status IN('open','partial') AND r.cents>0 "
            "ORDER BY i.original_date,i.created_at,i.id"
        )
        return conn.execute(query + (" LIMIT 300" if preview else ""), (book_id,)).fetchall()

    @staticmethod
    def _receivable_rollforward(conn, book_id):
        # Sum current-book residuals only. A reversed income document isn't a receipt.
        totals = dict(
            carried_cents=0, added_cents=0, cancelled_cents=0, settled_cents=0, remaining_cents=0
        )
        for row in conn.execute(
            "SELECT i.source_kind,i.amount_cents,r.cents,ar.reversed_on "
            "FROM subledger_items i JOIN c01_item_residuals r ON r.book_id=i.book_id AND r.id=i.id "
            "LEFT JOIN c01_income_receivables ar ON ar.book_id=i.book_id AND ar.item_id=i.id "
            "WHERE i.book_id=? AND i.kind='receivable'",
            (book_id,),
        ):
            amount, remaining = int(row["amount_cents"]), int(row["cents"])
            totals["carried_cents" if row["source_kind"] == "opening" else "added_cents"] += amount
            totals["remaining_cents"] += remaining
            if row["reversed_on"]:
                totals["cancelled_cents"] += amount
            else:
                totals["settled_cents"] += amount - remaining
        return totals

    @staticmethod
    def _open_items_count(conn, book_id):
        row = conn.execute(
            "SELECT COUNT(*) FROM subledger_items i "
            "JOIN c01_item_residuals r ON r.id=i.id AND r.book_id=i.book_id "
            "WHERE i.book_id=? AND i.status IN('open','partial') AND r.cents>0",
            (book_id,),
        ).fetchone()
        return int(row[0]) if row else 0

    def list_open_items(
        self,
        actor,
        book_id,
        *,
        q: str | None = None,
        kind: str | None = None,
        limit: int = 50,
        offset: int = 0,
        ids: list[str] | None = None,
    ):
        if (
            type(limit) is not int
            or not 1 <= limit <= 100
            or type(offset) is not int
            or not 0 <= offset <= 1_000_000
        ):
            raise AccountingError("分页参数无效：单页须为 1–100 条且偏移不得为负", 422)
        if kind is not None and kind not in {"receivable", "payable"}:
            raise AccountingError("往来类型须为 receivable 或 payable", 422)
        clean_ids: list[str] | None = None
        if ids is not None:
            clean_ids = [item.strip() for item in ids if isinstance(item, str) and item.strip()]
            if len(clean_ids) > 100:
                raise AccountingError("单次最多按 ID 取回 100 条往来事项", 422)
        with self.db.transaction(actor=actor) as conn:
            self.access.book(conn, actor, book_id, "read")
            if clean_ids is not None and not clean_ids:
                return {
                    "items": [],
                    "total": 0,
                    "limit": limit,
                    "offset": offset,
                    "has_more": False,
                }
            where = ["i.book_id=?", "i.status IN('open','partial')", "r.cents>0"]
            params: list = [book_id]
            if kind:
                where.append("i.kind=?")
                params.append(kind)
            if clean_ids is not None:
                placeholders = ",".join("?" for _ in clean_ids)
                where.append(f"i.id IN ({placeholders})")
                params.extend(clean_ids)
            if q and q.strip():
                needle = f"%{q.strip().lower()}%"
                where.append(
                    "(LOWER(COALESCE(e.name,'')) LIKE ? OR LOWER(i.id) LIKE ? OR LOWER(COALESCE(i.source_id,'')) LIKE ?)"
                )
                params.extend([needle, needle, needle])
            where_sql = " AND ".join(where)
            base_from = (
                "FROM subledger_items i "
                "JOIN c01_item_residuals r ON r.id=i.id AND r.book_id=i.book_id "
                "LEFT JOIN company_master_entities e ON e.id=i.counterparty_id AND e.kind='counterparty' "
                f"WHERE {where_sql}"
            )
            total = int(conn.execute(f"SELECT COUNT(*) {base_from}", tuple(params)).fetchone()[0])
            rows = conn.execute(
                f"SELECT i.*, e.name AS counterparty_name, r.cents AS live_cents {base_from} "
                "ORDER BY i.original_date, i.created_at, i.id LIMIT ? OFFSET ?",
                (*params, limit, offset),
            ).fetchall()
            items = [self._item_view(conn, row) for row in rows]
            return {
                "items": items,
                "total": total,
                "limit": limit,
                "offset": offset,
                "has_more": offset + len(items) < total,
            }

    def _item_view(self, conn, item):
        if "live_cents" in item.keys():
            remaining = int(item["live_cents"])
            allocated = int(item["amount_cents"]) - remaining
        else:
            allocated = self.subledger._remaining(conn, item["id"])
            remaining = int(item["amount_cents"]) - int(allocated)
        return {
            "id": item["id"],
            "kind": item["kind"],
            "status": item["status"],
            "counterparty_id": item["counterparty_id"],
            "counterparty_name": item["counterparty_name"]
            if "counterparty_name" in item.keys()
            else "",
            "control_account_id": item["control_account_id"],
            "control_account_version": item["control_account_version"],
            "original_date": item["original_date"],
            "due_date": item["due_date"],
            "period": item["period"],
            "amount_cents": int(item["amount_cents"]),
            "amount": _money(item["amount_cents"]),
            "allocated_cents": int(allocated),
            "remaining_cents": remaining,
            "remaining": _money(remaining),
        }

    def _statement_view(self, conn, line, meta):
        matched_line = (
            conn.execute(
                "SELECT COUNT(*) FROM writeoff_receipts WHERE matched_line_id=?", (line["id"],)
            ).fetchone()[0]
            if line["status"] == "matched"
            else 0
        )
        receipts = conn.execute(
            "SELECT id FROM writeoff_receipts WHERE matched_line_id=?", (line["id"],)
        ).fetchall()
        return {
            "line_id": line["id"],
            "id": line["id"],
            "book_id": line["book_id"],
            "period": line["period"],
            "line_date": line["line_date"],
            "description": line["description"],
            "amount_cents": int(line["amount_cents"]),
            "amount": _money(line["amount_cents"]),
            "status": line["status"],
            "matched_voucher_line_id": line["matched_voucher_line_id"],
            "bank_account_id": line["bank_account_id"],
            "external_ref": (meta["receipt_ref"] or meta["serial_no"])
            if meta
            else line["external_ref"],
            "source": "writeoff_import" if meta else "existing",
            "bank": meta["bank"] if meta else "",
            "serial_no": meta["serial_no"] if meta else "",
            "trade_date": meta["trade_date"] if meta else line["line_date"],
            "direction": meta["direction"]
            if meta
            else ("in" if line["amount_cents"] > 0 else "out"),
            "counterparty_name": meta["counterparty_name"] if meta else "",
            "counterparty_account": meta["counterparty_account"] if meta else "",
            "summary": meta["summary"] if meta else "",
            "purpose": meta["purpose"] if meta else "",
            "contract_no": meta["contract_no"] if meta else "",
            "receipt_ref": meta["receipt_ref"] if meta else "",
            "source_file_id": meta["source_file_id"] if meta else None,
            "linked_receipt_ids": [r["id"] for r in receipts],
            "matched_receipt_count": matched_line,
        }

    def _receipt_view(self, conn, receipt, *, candidates=None):
        candidates = (
            candidates
            if candidates is not None
            else self._receipt_candidates(conn, receipt["book_id"], receipt)
        )
        item = dict(receipt)
        item["amount"] = _money(receipt["amount_cents"])
        item["candidates"] = candidates
        item["candidate_count"] = len(candidates)
        if receipt["state"] == "matched" and not candidates:
            item["match_state"] = "matched"
        elif receipt["state"] == "ambiguous" or len(candidates) > 1:
            item["match_state"] = "ambiguous"
        elif len(candidates) == 1:
            item["match_state"] = "unique"
        else:
            item["match_state"] = "none"
        return item

    def _order_summary(self, row):
        return {
            "id": row["id"],
            "order_no": row["order_no"],
            "book_id": row["book_id"],
            "scenario": row["scenario"],
            "counterparty_name": row["counterparty_name"],
            "counterparty_id": row["counterparty_id"],
            "contract_no": row["contract_no"],
            "source_type": row["source_type"],
            "receipt_id": row["receipt_id"],
            "bank_line_id": row["bank_line_id"],
            "existing_voucher_id": row["existing_voucher_id"],
            "voucher_id": row["voucher_id"],
            "total_cents": int(row["total_cents"]),
            "total": _money(row["total_cents"]),
            "allocated_cents": int(row["allocated_cents"]),
            "allocated": _money(row["allocated_cents"]),
            "unallocated_cents": int(row["unallocated_cents"]),
            "unallocated": _money(row["unallocated_cents"]),
            "suggestion_status": row["suggestion_status"],
            "writeoff_status": row["writeoff_status"],
            "voucher_status": row["voucher_status"],
            "match_status": row["match_status"],
            "bank_link_voucher_line_id": row["bank_link_voucher_line_id"],
            "version": row["version"],
            "created_by": row["created_by"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def overview(self, actor, book_id, *, exception_id=None):
        from .intake import _may_register

        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            period_problem = self._period_problem(conn, book)
            receipts = conn.execute(
                "SELECT * FROM writeoff_receipts WHERE book_id=? ORDER BY trade_date, created_at, id",
                (book_id,),
            ).fetchall()
            receipt_views = [self._receipt_view(conn, r) for r in receipts]
            lines = conn.execute(
                "SELECT * FROM bank_statement_lines WHERE book_id=? ORDER BY line_date, id",
                (book_id,),
            ).fetchall()
            statement_views = [
                self._statement_view(conn, line, self._line_meta(conn, line["id"]))
                for line in lines
            ]
            open_total = self._open_items_count(conn, book_id)
            item_rows = self._open_items(conn, book_id, preview=True)
            item_views = [self._item_view(conn, item) for item in item_rows]
            order_rows = conn.execute(
                "SELECT * FROM writeoff_orders WHERE book_id=? ORDER BY created_at DESC, id DESC LIMIT 100",
                (book_id,),
            ).fetchall()
            exception_rows = conn.execute(
                "SELECT x.*, p.title, p.status AS pool_status, p.version AS pool_version, p.category, p.severity, "
                "p.source_ref, p.assignee_id "
                "FROM writeoff_exceptions x JOIN exception_pool_items p ON p.id=x.pool_item_id "
                "AND p.book_id=x.book_id AND p.company_id=x.company_id AND p.firm_id=x.firm_id "
                "WHERE x.book_id=? ORDER BY CASE WHEN x.id=? THEN 0 ELSE 1 END, "
                "x.created_at DESC, x.id DESC LIMIT 100",
                (book_id, exception_id or ""),
            ).fetchall()
            exceptions = []
            for row in exception_rows:
                detail = dict(row)
                detail["detail"] = json.loads(row["detail_json"] or "{}")
                exceptions.append(detail)
            file_rows = conn.execute(
                "SELECT * FROM writeoff_bank_files WHERE book_id=? ORDER BY created_at DESC, id DESC LIMIT 50",
                (book_id,),
            ).fetchall()
            posted_vouchers = []
            voucher_rows = conn.execute(
                "SELECT * FROM vouchers WHERE book_id=? AND reversal_of IS NULL "
                "ORDER BY voucher_date DESC, voucher_no DESC LIMIT 50",
                (book_id,),
            ).fetchall()
            for voucher in voucher_rows:
                if conn.execute(
                    "SELECT 1 FROM vouchers WHERE reversal_of=?", (voucher["id"],)
                ).fetchone():
                    continue
                bank_lines = conn.execute(
                    "SELECT id, line_no, code_snapshot, name_snapshot, debit_cents, credit_cents "
                    "FROM voucher_lines WHERE voucher_id=? AND "
                    "(substr(code_snapshot,1,4) IN ('1001','1002')) ORDER BY line_no",
                    (voucher["id"],),
                ).fetchall()
                if not bank_lines:
                    continue
                posted_vouchers.append(
                    {
                        "id": voucher["id"],
                        "voucher_no": voucher["voucher_no"],
                        "voucher_type": voucher["voucher_type"],
                        "voucher_date": voucher["voucher_date"],
                        "description": voucher["description"],
                        "bank_lines": [
                            {
                                "id": line["id"],
                                "line_no": line["line_no"],
                                "code": line["code_snapshot"],
                                "name": line["name_snapshot"],
                                "debit_cents": int(line["debit_cents"]),
                                "credit_cents": int(line["credit_cents"]),
                                "amount_cents": abs(
                                    int(line["debit_cents"]) - int(line["credit_cents"])
                                ),
                                "amount": _money(
                                    abs(int(line["debit_cents"]) - int(line["credit_cents"]))
                                ),
                            }
                            for line in bank_lines
                        ],
                    }
                )
            return {
                "book_id": book_id,
                "period": book["period"],
                "permissions": {
                    **book["permissions"],
                    "register_bank": _may_register(conn, actor, book),
                    "import_statement": _may_register(conn, actor, book, "bank_statement"),
                },
                "period_status": book["period_status"],
                "period_locked": period_problem is not None,
                "receipts": receipt_views,
                "statement_lines": statement_views,
                "open_items": item_views,
                "receivable_rollforward": self._receivable_rollforward(conn, book_id),
                "orders": [self._order_summary(r) for r in order_rows],
                "exceptions": exceptions,
                "files": [self._file_view(r) for r in file_rows],
                "posted_vouchers": posted_vouchers,
                "counts": {
                    "receipts_total": len(receipt_views),
                    "receipts_unmatched": sum(
                        1 for r in receipt_views if r["state"] == "unmatched"
                    ),
                    "receipts_ambiguous": sum(
                        1 for r in receipt_views if r["state"] == "ambiguous"
                    ),
                    "receipts_matched": sum(1 for r in receipt_views if r["state"] == "matched"),
                    "statements_total": len(statement_views),
                    "statements_unmatched": sum(
                        1 for s in statement_views if s["status"] == "unmatched"
                    ),
                    "statements_matched": sum(
                        1 for s in statement_views if s["status"] == "matched"
                    ),
                    "open_items": open_total,
                    "open_items_truncated": open_total > len(item_views),
                    "orders": len(order_rows),
                    "exceptions": len(exceptions),
                    "exceptions_open": sum(
                        1
                        for e in exceptions
                        if e["pool_status"] in ("open", "acknowledged", "in_progress")
                    ),
                },
                "notes": {
                    "four_facts": [
                        {
                            "key": "receipt_statement_match",
                            "label": FACT_LABELS["receipt_statement_match"],
                            "description": "只证明回单与流水指向同一笔收付，不改变往来余额。",
                        },
                        {
                            "key": "bank_entry_link",
                            "label": FACT_LABELS["bank_entry_link"],
                            "description": "把银行流水关联到已过账凭证的现金/银行分录。",
                        },
                        {
                            "key": "subledger_allocation",
                            "label": FACT_LABELS["subledger_allocation"],
                            "description": "占用应收/应付/预收/预付未结事项，逐分核减余额并保留余额前后值。",
                        },
                        {
                            "key": "voucher_posting",
                            "label": FACT_LABELS["voucher_posting"],
                            "description": "没有既有凭证时，草稿→复核→过账后才生成正式凭证并完成核销。",
                        },
                    ],
                    "existing_voucher": "已存在凭证时只做关联与核销，不重复生成凭证、不重复确认收入。",
                    "pending_verification": "银行文件格式为虚构样例适配，真实列名、日期与借贷/金额符号规则待取得银行样本后核对。",
                },
            }

    @staticmethod
    def _local_contracts(conn, book_id):
        # Only authoritative connector links for this book. Never infer a contract from a name.
        rows = conn.execute(
            "SELECT l.entity_id,r.record_json FROM connector_record_links l "
            "JOIN connector_records r ON r.id=l.record_id AND r.firm_id=l.firm_id "
            "AND r.company_id=l.company_id AND r.channel=l.channel "
            "WHERE l.book_id=? AND l.channel='chuguan_receivable' AND l.engine='subledger' "
            "AND l.entity_type='subledger_item' AND l.status='linked'",
            (book_id,),
        ).fetchall()
        contracts = {}
        for row in rows:
            key = row["entity_id"]
            value = json.loads(row["record_json"]).get("contract_no") or None
            contracts[key] = value if contracts.get(key, value) == value else None
        return contracts

    def _source_contracts(self, conn, actor, book_id, items):
        """Follow only confirmed, readable monthly bridges. None blocks a broken chain."""
        from ..monthly.service import previous_period

        contracts = self._local_contracts(conn, book_id)
        pending = {
            item["id"]: item["id"] for item in items if item["original_date"][:7] != item["period"]
        }
        # A bridge is shared by all carried items. Read each period once.
        while pending:
            bridge = conn.execute(
                "SELECT b.id,b.source_book_id,src.period AS prior,dst.period AS current_period_text "
                "FROM subledger_period_bridges b "
                "JOIN subledger_bridge_completions done ON done.bridge_id=b.id AND done.book_id=b.book_id "
                "JOIN internal_period_locks l ON l.id=b.source_lock_id AND l.book_id=b.source_book_id "
                "JOIN ledger_periods src ON src.book_id=b.source_book_id AND src.ledger_id=b.ledger_id "
                "JOIN ledger_periods dst ON dst.book_id=b.book_id AND dst.ledger_id=b.ledger_id "
                "WHERE b.book_id=? AND b.firm_id=? AND src.company_id=b.company_id "
                "AND dst.company_id=b.company_id AND src.firm_id=b.firm_id AND dst.firm_id=b.firm_id",
                (book_id, actor.firm_id),
            ).fetchone()
            if (
                not bridge
                or previous_period(bridge["current_period_text"]) != bridge["prior"]
                or not self.access.readable_books(
                    conn, actor, [bridge["source_book_id"]], tag=False
                )
            ):
                contracts.update(dict.fromkeys(pending.values()))
                break
            book_id = bridge["source_book_id"]
            prior_contracts = self._local_contracts(conn, book_id)
            origins = {}
            for row in conn.execute(
                "SELECT m.target_item_id,i.id,i.original_date,i.period FROM subledger_bridge_items m "
                "JOIN subledger_items t ON t.id=m.target_item_id AND t.book_id=m.book_id "
                "AND t.source_kind='opening' AND t.source_id=m.bridge_id AND t.amount_cents=m.remaining_cents "
                "JOIN subledger_items i ON i.id=m.source_item_id AND i.book_id=? "
                "AND i.company_id=t.company_id AND i.firm_id=t.firm_id AND i.kind=t.kind "
                "AND i.counterparty_id=t.counterparty_id AND i.control_account_id=t.control_account_id "
                "AND i.original_date=t.original_date AND COALESCE(i.due_date,'')=COALESCE(t.due_date,'') "
                "JOIN c01_item_residuals r ON r.id=i.id AND r.book_id=i.book_id AND r.cents=m.remaining_cents "
                "WHERE m.bridge_id=? AND m.firm_id=t.firm_id AND m.company_id=t.company_id",
                (book_id, bridge["id"]),
            ):
                current = row["target_item_id"]
                if current not in pending:
                    continue
                root = pending.pop(current)
                if row["id"] in prior_contracts:
                    code = prior_contracts[row["id"]]
                    contracts[root] = code if contracts.get(root, code) == code else None
                if row["original_date"][:7] != row["period"]:
                    origins[row["id"]] = root
            contracts.update(dict.fromkeys(pending.values()))
            pending = origins
        return contracts

    def suggestions(self, actor, query: WriteoffSuggestionQuery):
        from .recheck import proxy_hint

        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, query.book_id, "read")
            receipts = conn.execute(
                "SELECT * FROM writeoff_receipts WHERE book_id=? AND state IN('unmatched','ambiguous') "
                "ORDER BY trade_date, id",
                (query.book_id,),
            ).fetchall()
            if query.receipt_id:
                receipts = [r for r in receipts if r["id"] == query.receipt_id]
            receipts = [r for r in receipts if r["id"]]
            item_rows = self._open_items(conn, query.book_id)
            proposals = []
            item_by_id = {item["id"]: item for item in item_rows}
            contracts = self._source_contracts(conn, actor, query.book_id, item_rows)
            for receipt in receipts:
                if query.contract_no and receipt["contract_no"] != query.contract_no.strip():
                    continue
                candidates = self._receipt_candidates(conn, query.book_id, receipt)
                contract = receipt["contract_no"] or (
                    candidates[0]["contract_no"] if len(candidates) == 1 else ""
                )
                proxy = proxy_hint(receipt)
                target_name = query.counterparty_name or receipt["counterparty_name"]
                relevant = [
                    item
                    for item in item_rows
                    if self._normalize_name(item["counterparty_name"])
                    == self._normalize_name(target_name)
                    and self._normalize_name(target_name)
                    == self._normalize_name(receipt["counterparty_name"])
                    and item["kind"]
                    == ("receivable" if receipt["direction"] == "in" else "payable")
                ]
                if len({(i["counterparty_id"], i["control_account_id"]) for i in relevant}) > 1:
                    relevant = []
                contract_problem = False
                if proxy:
                    relevant = []
                elif any(item["id"] in contracts for item in relevant):
                    # Don't silently substitute an unlinked manual balance for another contract.
                    relevant = [
                        item
                        for item in relevant
                        if contract and contracts.get(item["id"]) == contract
                    ]
                    contract_problem = not relevant
                running = int(receipt["amount_cents"])
                allocations = []
                for item in relevant:
                    if running <= 0:
                        break
                    trace = self._origin(conn, item)
                    if trace is None:
                        break
                    view = self._item_view(conn, item)
                    take = min(running, view["remaining_cents"])
                    if take <= 0:
                        continue
                    allocations.append(
                        {
                            "item_id": item["id"],
                            "item_kind": item["kind"],
                            "counterparty_id": item["counterparty_id"],
                            "counterparty_name": item["counterparty_name"],
                            "original_date": item["original_date"],
                            "origin_period": item["original_date"][:7],
                            **trace,
                            "due_date": item["due_date"],
                            "overdue_days": max(
                                0,
                                (
                                    date.fromisoformat(receipt["trade_date"])
                                    - date.fromisoformat(item["due_date"])
                                ).days,
                            )
                            if item["due_date"]
                            else None,
                            "source_contract": contracts.get(item["id"]),
                            "remaining_before_cents": view["remaining_cents"],
                            "remaining_before": view["remaining"],
                            "amount_cents": take,
                            "amount": _money(take),
                            "remaining_after_cents": view["remaining_cents"] - take,
                            "remaining_after": _money(view["remaining_cents"] - take),
                        }
                    )
                    running -= take
                match_state = (
                    "ambiguous"
                    if receipt["state"] == "ambiguous"
                    else "unique"
                    if len(candidates) == 1
                    else "ambiguous"
                    if len(candidates) > 1
                    else "none"
                )
                outstanding = sum(x["remaining_after_cents"] for x in allocations)
                hint = (
                    "回单标有代付，请核实付款人和代付证明，不能按同名直接分摊。"
                    if proxy
                    else "需先核对唯一流水和分配差额，再由核算岗制单。"
                    if running or match_state != "unique"
                    else "回单已分配，核对后可生成凭证草稿。"
                )
                if contract_problem:
                    hint = "合同不匹配或结转依据不可核实，请先核对原应收与合同。"
                if outstanding:
                    hint += f" 本次分摊后所选往来尚欠 {_money(outstanding)} 元。"
                proposals.append(
                    {
                        "receipt_id": receipt["id"],
                        "receipt_no": receipt["receipt_no"],
                        "trade_date": receipt["trade_date"],
                        "direction": receipt["direction"],
                        "amount_cents": int(receipt["amount_cents"]),
                        "amount": _money(receipt["amount_cents"]),
                        "counterparty_name": receipt["counterparty_name"],
                        "counterparty_id": relevant[0]["counterparty_id"] if relevant else None,
                        "contract_no": receipt["contract_no"],
                        "source": {
                            "type": "receipt",
                            "receipt_id": receipt["id"],
                            "source_file_id": receipt["source_file_id"],
                            "source_row": receipt["source_row"],
                        },
                        "match_state": match_state,
                        "candidates": candidates,
                        "candidate_allocations": allocations,
                        "unallocated_cents": running,
                        "unallocated": _money(running),
                        "voucher_draft": self._voucher_draft(
                            conn, book, receipt, item_by_id, allocations, candidates[0]["line_id"]
                        )
                        if running == 0 and match_state == "unique"
                        else None,
                        "voucher_draft_hint": hint,
                    }
                )
            return {
                "book_id": query.book_id,
                "period": book["period"],
                "proposals": proposals,
                "note": "候选分摊为建议，逐分守恒；接受建议不改账，确认核销才占用余额。",
            }

    def _voucher_draft(self, conn, book, receipt, item_by_id, allocations, line_id):
        if not allocations:
            return None
        ledger_id = self._ledger_id(conn, book["id"])
        if not ledger_id:
            return None
        bank = conn.execute(
            "SELECT a.id, a.current_version, v.code, v.name FROM ledger_accounts a "
            "JOIN ledger_account_versions v ON v.account_id=a.id AND v.version=a.current_version "
            "JOIN bank_accounts ba ON ba.ledger_account_id=a.id AND ba.ledger_account_version=a.current_version "
            "JOIN bank_statement_lines l ON l.bank_account_id=ba.id AND l.book_id=ba.book_id "
            "WHERE a.ledger_id=? AND a.status='active' AND v.status='active' AND v.is_leaf=1 "
            "AND substr(v.code,1,4) IN ('1002','1001') AND l.id=? AND l.book_id=? AND ba.active IS TRUE",
            (ledger_id, line_id, book["id"]),
        ).fetchone()
        if not bank:
            return None
        groups = {}
        for allocation in allocations:
            item = item_by_id.get(allocation["item_id"])
            if not item:
                return None
            key = (item["control_account_id"], int(item["control_account_version"]))
            groups[key] = groups.get(key, 0) + int(allocation["amount_cents"])
        total = sum(int(allocation["amount_cents"]) for allocation in allocations)
        if total <= 0:
            return None
        ref = receipt["receipt_no"]
        lines = []
        if receipt["direction"] == "in":
            lines.append(
                {
                    "account_id": bank["id"],
                    "account_version": int(bank["current_version"]),
                    "debit": _money(total),
                    "credit": "0.00",
                    "source_ref": ref,
                }
            )
            for (account_id, version), cents in groups.items():
                lines.append(
                    {
                        "account_id": account_id,
                        "account_version": version,
                        "debit": "0.00",
                        "credit": _money(cents),
                        "source_ref": ref,
                    }
                )
        else:
            for (account_id, version), cents in groups.items():
                lines.append(
                    {
                        "account_id": account_id,
                        "account_version": version,
                        "debit": _money(cents),
                        "credit": "0.00",
                        "source_ref": ref,
                    }
                )
            lines.append(
                {
                    "account_id": bank["id"],
                    "account_version": int(bank["current_version"]),
                    "debit": "0.00",
                    "credit": _money(total),
                    "source_ref": ref,
                }
            )
        trade_date = receipt["trade_date"]
        voucher_date = (
            trade_date if str(trade_date)[:7] == book["period"] else f"{book['period']}-01"
        )
        label = "收款" if receipt["direction"] == "in" else "付款"
        description = (
            f"{label}回单 {receipt['receipt_no']} {receipt['counterparty_name'] or ''} 核销"
        )
        return {
            "voucher_date": voucher_date,
            "voucher_type": "记",
            "description": description[:200],
            "lines": lines,
        }

    def _spec_lines(self, spec):
        return [
            ManualLine(
                account_id=line["account_id"],
                account_version=line["account_version"],
                debit=line["debit"],
                credit=line["credit"],
                auxiliary_values=line.get("auxiliary_values") or {},
                source_ref=line.get("source_ref") or "",
            )
            for line in spec["lines"]
        ]

    def _spec_line_codes(self, conn, ledger_id, spec):
        codes = []
        for line in spec["lines"]:
            row = conn.execute(
                "SELECT v.code, a.ledger_id FROM ledger_account_versions v "
                "LEFT JOIN ledger_accounts a ON a.id=v.account_id "
                "WHERE v.account_id=? AND v.version=?",
                (line["account_id"], line["account_version"]),
            ).fetchone()
            if not row:
                raise AccountingError("凭证草稿中的科目或版本不存在", 422)
            if row["ledger_id"] and row["ledger_id"] != ledger_id:
                raise AccountingError("凭证草稿科目不属于当前账套的长期账套", 422)
            codes.append(row["code"])
        return codes

    def _spec_bank_matches(self, conn, ledger_id, spec, bank_line):
        codes = self._spec_line_codes(conn, ledger_id, spec)
        matches = []
        for idx, line in enumerate(spec["lines"]):
            code = codes[idx]
            if not str(code).startswith(("1001", "1002")):
                continue
            debit = money_to_cents(line["debit"])
            credit = money_to_cents(line["credit"])
            if debit - credit == int(bank_line["amount_cents"]):
                matches.append(idx)
        return matches

    def _voucher_current(self, conn, voucher_id):
        voucher = conn.execute("SELECT * FROM vouchers WHERE id=?", (voucher_id,)).fetchone()
        if not voucher:
            raise AccountingError("凭证不存在", 404)
        if self.db.is_postgres:
            current = conn.execute(
                "SELECT accounting.subledger_payment_current(?)", (voucher["id"],)
            ).fetchone()[0]
        else:
            current = (
                not voucher["reversal_of"]
                and not conn.execute(
                    "SELECT 1 FROM vouchers WHERE reversal_of=?", (voucher["id"],)
                ).fetchone()
            )
        if not current:
            raise AccountingError("凭证已冲销或调整，不能用于核销", 409)
        return voucher

    def _bank_voucher_line(self, conn, voucher_id, line_row):
        rows = conn.execute(
            "SELECT * FROM voucher_lines WHERE voucher_id=? "
            "AND (substr(code_snapshot,1,4) IN ('1001','1002')) ORDER BY line_no",
            (voucher_id,),
        ).fetchall()
        candidates = [
            r
            for r in rows
            if int(r["debit_cents"]) - int(r["credit_cents"]) == int(line_row["amount_cents"])
        ]
        if not candidates:
            raise AccountingError("凭证没有与银行流水金额一致的现金/银行分录", 409)
        available = [
            r
            for r in candidates
            if not conn.execute(
                "SELECT 1 FROM bank_statement_lines WHERE matched_voucher_line_id=? AND id<>?",
                (r["id"], line_row["id"]),
            ).fetchone()
        ]
        if not available:
            raise AccountingError("凭证的现金/银行分录已被其他银行流水关联", 409)
        if len(available) > 1:
            raise AccountingError("凭证存在多条金额相同的现金/银行分录，无法唯一关联银行流水", 409)
        return available[0]

    def require_pool_origin(self, conn, actor, book, origin, receipt_id):
        if origin is None:
            return
        from ..exception_pool.service import ExceptionPoolService

        issue = conn.execute(
            "SELECT pool_item_id,detail_json FROM writeoff_exceptions "
            "WHERE id=? AND book_id=? AND firm_id=? AND company_id=?",
            (origin.exception_id, book["id"], actor.firm_id, book["company_id"]),
        ).fetchone()
        if (
            not issue
            or not receipt_id
            or json.loads(issue["detail_json"]).get("receipt_id") != receipt_id
        ):
            raise AccountingError("待办与回单不一致，请重新打开", 409)
        current = ExceptionPoolService(self.db)._require_visible_item(
            conn, actor, issue["pool_item_id"], for_update=True
        )
        if (
            current["book_id"] != book["id"]
            or current["merged_into"]
            or current["version"] != origin.version
            or current["status"] not in {"open", "acknowledged", "in_progress"}
        ):
            raise AccountingError("待办已变化，请返回待办列表刷新后重新打开", 409)

    def create_order(self, actor, payload: WriteoffOrderCreate):
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, payload.book_id, "edit")
            company_id = book["company_id"]
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, payload.book_id, "edit")
            self._require_open_period(conn, book)
            self._ledger_id(conn, book["id"])
            # Queue navigation is not a business field. Preserve existing replay keys.
            fingerprint = _fp(payload.model_dump(exclude={"idempotency_key", "pool_origin"}))
            prior = conn.execute(
                "SELECT * FROM writeoff_orders WHERE firm_id=? AND idempotency_key=?",
                (actor.firm_id, payload.idempotency_key),
            ).fetchone()
            if prior:
                if prior["request_fingerprint"] != fingerprint:
                    raise AccountingError("核销单幂等键已用于不同内容", 409)
                return {
                    "order": self._order_view(
                        conn,
                        actor,
                        self.access.book(conn, actor, prior["book_id"], "read"),
                        prior,
                        include_events=True,
                    ),
                    "replay": True,
                }
            self.require_pool_origin(conn, actor, book, payload.pool_origin, payload.receipt_id)
            total = money_to_cents(payload.total)
            receipt = None
            line_row = None
            line_meta = None
            if payload.receipt_id:
                receipt = self._receipt(conn, book["id"], payload.receipt_id)
                if receipt["state"] not in ("unmatched", "ambiguous"):
                    raise AccountingError("银行回单已被匹配或处理，不能重复核销", 409)
                if int(receipt["amount_cents"]) != total:
                    raise AccountingError("核销金额必须与回单金额一致，差额请另行处理", 422)
            if payload.bank_line_id:
                line_row = self._statement_line(conn, book["id"], payload.bank_line_id)
                if line_row["status"] != "unmatched":
                    raise AccountingError("银行流水已被匹配或排除，不能重复核销", 409)
                if abs(int(line_row["amount_cents"])) != total:
                    raise AccountingError("核销金额必须与银行流水金额一致", 422)
                line_meta = self._line_meta(conn, line_row["id"])
            if receipt is not None and line_row is not None:
                problem = self._pair_problem(receipt, line_row, line_meta)
                if problem:
                    raise AccountingError(problem, 409)
            if payload.receipt_id:
                active = conn.execute(
                    "SELECT order_no FROM writeoff_orders WHERE book_id=? AND receipt_id=? "
                    "AND writeoff_status='open' LIMIT 1",
                    (book["id"], payload.receipt_id),
                ).fetchone()
                if active:
                    raise AccountingError(
                        f"该银行回单已有未完成的核销单 {active['order_no']}，请先处理原单", 409
                    )
            if payload.bank_line_id:
                active = conn.execute(
                    "SELECT order_no FROM writeoff_orders WHERE book_id=? AND bank_line_id=? "
                    "AND writeoff_status='open' LIMIT 1",
                    (book["id"], payload.bank_line_id),
                ).fetchone()
                if active:
                    raise AccountingError(
                        f"该银行流水已有未完成的核销单 {active['order_no']}，请先处理原单", 409
                    )
            if payload.existing_voucher_id:
                voucher = conn.execute(
                    "SELECT * FROM vouchers WHERE id=? AND book_id=?",
                    (payload.existing_voucher_id, book["id"]),
                ).fetchone()
                if not voucher:
                    raise AccountingError("既有凭证不存在或不属于当前账套", 404)
                self._voucher_current(conn, voucher["id"])
                if line_row is not None:
                    self._bank_voucher_line(conn, voucher["id"], line_row)
            else:
                spec = payload.voucher_spec.model_dump()
                if spec["voucher_date"][:7] != book["period"]:
                    raise AccountingError(
                        "凭证日期必须属于当前会计期间，跨期业务请通过调整/更正处理", 422
                    )
                if line_row is not None:
                    ledger_id = self._ledger_id(conn, book["id"])
                    matches = self._spec_bank_matches(conn, ledger_id, spec, line_row)
                    if not matches:
                        raise AccountingError("凭证草稿缺少与银行流水金额一致的现金/银行分录", 422)
                    if len(matches) > 1:
                        raise AccountingError(
                            "凭证草稿含多条金额相同的现金/银行分录，无法唯一关联银行流水", 409
                        )
            allocations_input = []
            item_rows = []
            item_ids = [part.item_id for part in payload.allocations]
            self._lock_items(conn, book["id"], item_ids)
            seen = set()
            for part in payload.allocations:
                if part.item_id in seen:
                    raise AccountingError("同一未结事项不能重复分配", 422)
                seen.add(part.item_id)
                item = conn.execute(
                    "SELECT * FROM subledger_items WHERE id=? AND book_id=?",
                    (part.item_id, book["id"]),
                ).fetchone()
                if not item:
                    raise AccountingError("未结事项不存在或不属于当前账套", 404)
                if item["status"] not in ("open", "partial"):
                    raise AccountingError("未结事项已结清或已取消，不能继续核销", 409)
                if self._origin(conn, item) is None:
                    raise AccountingError("历史未清余额缺少锁期结转依据，请先复核跨期衔接", 409)
                item_rows.append(item)
            if item_rows:
                kinds = {item["kind"] for item in item_rows}
                counterparties = {item["counterparty_id"] for item in item_rows}
                accounts = {item["control_account_id"] for item in item_rows}
                if len(kinds) != 1:
                    raise AccountingError("同一核销单只能核销同一类往来事项", 422)
                if len(counterparties) != 1:
                    raise AccountingError("同一核销单只能核销同一交易对象的往来", 422)
                if len(accounts) != 1:
                    raise AccountingError("同一核销单只能核销同一控制科目的往来", 422)
                if payload.counterparty_id and payload.counterparty_id != next(
                    iter(counterparties)
                ):
                    raise AccountingError("核销单交易对象与未结事项交易对象不一致", 422)
                self._check_contract(
                    conn, actor, book["id"], item_rows, receipt, line_meta, payload.contract_no
                )
            allocated_total = 0
            for part, item in zip(payload.allocations, item_rows):
                amount = money_to_cents(part.amount)
                live_remaining = int(item["amount_cents"]) - self.subledger._remaining(
                    conn, item["id"]
                )
                if amount > live_remaining:
                    raise AccountingError("核销金额超过未结事项当前余额", 409)
                allocated_total += amount
                item_view = self._item_view(conn, item)
                allocations_input.append(
                    {
                        "item": item,
                        "item_view": item_view,
                        "amount_cents": amount,
                        "remaining_before_cents": live_remaining,
                        "remaining_after_cents": live_remaining - amount,
                    }
                )
            if not allocations_input:
                raise AccountingError("核销单至少需要一项候选分摊", 422)
            if allocated_total > total:
                raise AccountingError("分摊合计不能超过核销金额", 422)
            unallocated = total - allocated_total
            if unallocated < 0:
                raise AccountingError("分摊合计不能超过核销金额", 422)
            if (receipt is not None or line_row is not None) and unallocated != 0:
                raise AccountingError(
                    "有银行回单或流水来源的核销单必须全额分配，未分配金额需后续处理", 422
                )
            proxy_check = self._validate_collection(
                conn,
                receipt or line_meta,
                item_rows,
                total,
                payload.voucher_spec.model_dump() if payload.voucher_spec else None,
                payload.existing_voucher_id,
                actor.user_id,
                statement=line_meta,
            )
            if receipt is not None and payload.source_type != "receipt":
                raise AccountingError("回单来源核销单必须声明 source_type=receipt", 422)
            if line_row is not None and payload.source_type not in ("statement_line", "receipt"):
                raise AccountingError(
                    "流水来源核销单必须声明 source_type=statement_line 或 receipt", 422
                )
            match_status = (
                "suggested" if receipt is not None and line_row is not None else "not_applicable"
            )
            order_id = _new_id("wo_")
            order_no = None
            seq = (
                conn.execute(
                    "SELECT COUNT(*) FROM writeoff_orders WHERE book_id=?", (book["id"],)
                ).fetchone()[0]
                + 1
            )
            while order_no is None:
                candidate = f"WO-{book['period'].replace('-', '')}-{seq:04d}"
                if not conn.execute(
                    "SELECT 1 FROM writeoff_orders WHERE book_id=? AND order_no=?",
                    (book["id"], candidate),
                ).fetchone():
                    order_no = candidate
                else:
                    seq += 1
            item_remaining_total_before = sum(
                a["item_view"]["remaining_cents"] for a in allocations_input
            )
            item_remaining_total_after = sum(a["remaining_after_cents"] for a in allocations_input)
            suggestion = {
                "proxy_check": proxy_check,
                "scenario": payload.scenario,
                "counterparty": {"id": payload.counterparty_id, "name": payload.counterparty_name},
                "contract_no": payload.contract_no,
                "source": {
                    "type": payload.source_type,
                    "receipt_id": payload.receipt_id,
                    "receipt_no": receipt["receipt_no"] if receipt else None,
                    "bank_line_id": payload.bank_line_id,
                    "existing_voucher_id": payload.existing_voucher_id,
                },
                "receipt_statement_match": {
                    "status": match_status,
                    "candidates_before": len(self._receipt_candidates(conn, book["id"], receipt))
                    if receipt is not None
                    else None,
                    "selected_line_id": payload.bank_line_id,
                },
                "candidate_allocations": [
                    {
                        "item_id": a["item"]["id"],
                        "item_kind": a["item"]["kind"],
                        "item_status": a["item"]["status"],
                        **(self._origin(conn, a["item"]) or {}),
                        "original_date": a["item"]["original_date"],
                        "due_date": a["item"]["due_date"],
                        "original_amount_cents": int(a["item"]["amount_cents"]),
                        "original_amount": _money(a["item"]["amount_cents"]),
                        "remaining_before_cents": a["remaining_before_cents"],
                        "remaining_before": _money(a["remaining_before_cents"]),
                        "amount_cents": a["amount_cents"],
                        "amount": _money(a["amount_cents"]),
                        "remaining_after_cents": a["remaining_after_cents"],
                        "remaining_after": _money(a["remaining_after_cents"]),
                    }
                    for a in allocations_input
                ],
                "before": {
                    "unallocated_cents": total,
                    "unallocated": _money(total),
                    "items_remaining_total_cents": item_remaining_total_before,
                    "items_remaining_total": _money(item_remaining_total_before),
                },
                "after": {
                    "allocated_cents": allocated_total,
                    "allocated": _money(allocated_total),
                    "unallocated_cents": unallocated,
                    "unallocated": _money(unallocated),
                    "items_remaining_total_cents": item_remaining_total_after,
                    "items_remaining_total": _money(item_remaining_total_after),
                },
                "notes": [
                    "接受建议不改变任何账务；确认核销才占用往来余额。",
                    "回单与流水匹配、银行分录关联、往来核销、凭证过账是四种独立事实。",
                ],
            }
            at = now()
            conn.execute(
                "INSERT INTO writeoff_orders(id,firm_id,company_id,book_id,order_no,scenario,"
                "counterparty_name,counterparty_id,contract_no,source_type,receipt_id,bank_line_id,"
                "existing_voucher_id,total_cents,allocated_cents,unallocated_cents,"
                "suggestion_status,writeoff_status,voucher_status,match_status,"
                "voucher_spec_json,suggestion_json,description,reason,version,idempotency_key,"
                "request_fingerprint,created_by,created_at,updated_by,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    order_id,
                    actor.firm_id,
                    company_id,
                    book["id"],
                    order_no,
                    payload.scenario,
                    payload.counterparty_name,
                    payload.counterparty_id,
                    payload.contract_no,
                    payload.source_type,
                    payload.receipt_id,
                    payload.bank_line_id,
                    payload.existing_voucher_id,
                    total,
                    allocated_total,
                    unallocated,
                    "pending",
                    "open",
                    "posted" if payload.existing_voucher_id else "none",
                    match_status,
                    json.dumps(payload.voucher_spec.model_dump(), ensure_ascii=False)
                    if payload.voucher_spec is not None
                    else None,
                    json.dumps(suggestion, ensure_ascii=False),
                    payload.voucher_spec.description
                    if payload.voucher_spec is not None
                    else f"核销单 {order_no}：{payload.counterparty_name}",
                    payload.reason,
                    1,
                    payload.idempotency_key,
                    fingerprint,
                    actor.user_id,
                    at,
                    actor.user_id,
                    at,
                ),
            )
            for a in allocations_input:
                conn.execute(
                    "INSERT INTO writeoff_allocations(id,firm_id,company_id,book_id,order_id,"
                    "item_id,amount_cents,remaining_before_cents,remaining_after_cents,status,"
                    "created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        _new_id("woa_"),
                        actor.firm_id,
                        company_id,
                        book["id"],
                        order_id,
                        a["item"]["id"],
                        a["amount_cents"],
                        a["remaining_before_cents"],
                        a["remaining_after_cents"],
                        "planned",
                        actor.user_id,
                        at,
                    ),
                )
            self._event(
                conn,
                actor,
                book,
                "created",
                order_id=order_id,
                detail={
                    "scenario": payload.scenario,
                    "total": _money(total),
                    "allocated": _money(allocated_total),
                    "unallocated": _money(unallocated),
                    "source_type": payload.source_type,
                    "existing_voucher_id": payload.existing_voucher_id,
                },
            )
            row = conn.execute("SELECT * FROM writeoff_orders WHERE id=?", (order_id,)).fetchone()
            return {
                "order": self._order_view(conn, actor, book, row, include_events=True),
                "replay": False,
            }

    # ------------------------------------------------------------ order views
    def _order_view(self, conn, actor, book, row, include_events=True):
        at = now()
        allocation_rows = conn.execute(
            "SELECT a.*, i.kind AS item_kind, i.status AS item_status, i.counterparty_id, "
            "i.control_account_id, i.original_date, i.due_date, i.amount_cents AS item_amount_cents, "
            "e.name AS item_counterparty_name "
            "FROM writeoff_allocations a JOIN subledger_items i ON i.id=a.item_id "
            "LEFT JOIN company_master_entities e ON e.id=i.counterparty_id AND e.kind='counterparty' "
            "WHERE a.order_id=? ORDER BY a.created_at, a.id",
            (row["id"],),
        ).fetchall()
        allocations = []
        for a in allocation_rows:
            live_allocated = self.subledger._remaining(conn, a["item_id"])
            live_remaining = int(a["item_amount_cents"]) - int(live_allocated)
            allocations.append(
                {
                    "id": a["id"],
                    "item_id": a["item_id"],
                    "item_kind": a["item_kind"],
                    "item_status": a["item_status"],
                    "counterparty_id": a["counterparty_id"],
                    "counterparty_name": a["item_counterparty_name"] or "",
                    "control_account_id": a["control_account_id"],
                    "original_date": a["original_date"],
                    "due_date": a["due_date"],
                    "item_amount_cents": int(a["item_amount_cents"]),
                    "item_amount": _money(a["item_amount_cents"]),
                    "amount_cents": int(a["amount_cents"]),
                    "amount": _money(a["amount_cents"]),
                    "remaining_before_cents": int(a["remaining_before_cents"]),
                    "remaining_before": _money(a["remaining_before_cents"]),
                    "remaining_after_cents": int(a["remaining_after_cents"]),
                    "remaining_after": _money(a["remaining_after_cents"]),
                    "live_remaining_cents": live_remaining,
                    "live_remaining": _money(live_remaining),
                    "subledger_allocation_id": a["subledger_allocation_id"],
                    "status": a["status"],
                    "reversal_id": a["reversal_id"],
                    "reversed_at": a["reversed_at"],
                }
            )
        receipt = None
        if row["receipt_id"]:
            r = conn.execute(
                "SELECT * FROM writeoff_receipts WHERE id=?", (row["receipt_id"],)
            ).fetchone()
            if r:
                receipt = self._receipt_view(conn, r)
        bank_line = None
        if row["bank_line_id"]:
            line = conn.execute(
                "SELECT * FROM bank_statement_lines WHERE id=?", (row["bank_line_id"],)
            ).fetchone()
            if line:
                bank_line = self._statement_view(conn, line, self._line_meta(conn, line["id"]))
        bank_link = None
        if row["bank_link_voucher_line_id"]:
            vl = conn.execute(
                "SELECT id, voucher_id, line_no, code_snapshot, name_snapshot, debit_cents, "
                "credit_cents, voucher_id AS aid FROM voucher_lines WHERE id=?",
                (row["bank_link_voucher_line_id"],),
            ).fetchone()
            if vl:
                bank_link = {
                    "voucher_line_id": vl["id"],
                    "voucher_id": vl["voucher_id"],
                    "line_no": vl["line_no"],
                    "code": vl["code_snapshot"],
                    "name": vl["name_snapshot"],
                    "debit_cents": int(vl["debit_cents"]),
                    "credit_cents": int(vl["credit_cents"]),
                }
        voucher = None
        voucher_ref = row["voucher_id"] or row["existing_voucher_id"]
        if voucher_ref:
            v = conn.execute("SELECT * FROM vouchers WHERE id=?", (voucher_ref,)).fetchone()
            if v:
                voucher = {
                    "id": v["id"],
                    "voucher_no": v["voucher_no"],
                    "voucher_type": v["voucher_type"],
                    "voucher_date": v["voucher_date"],
                    "period": v["period"],
                    "description": v["description"],
                    "status": v["status"],
                    "posted_by": v["posted_by"],
                    "posted_at": v["posted_at"],
                }
        review = None
        if row["voucher_review_request_id"]:
            req = conn.execute(
                "SELECT * FROM manual_review_requests WHERE id=?",
                (row["voucher_review_request_id"],),
            ).fetchone()
            if req:
                review = {
                    "id": req["id"],
                    "version": req["version"],
                    "status": req["status"],
                    "policy_version": req["policy_version"],
                    "prepared_by": req["prepared_by"],
                    "prepared_at": req["created_at"],
                    "reviewed_by": req["reviewed_by"],
                    "reviewed_at": req["reviewed_at"],
                    "command_key": req["command_key"],
                }
        suggestion = json.loads(row["suggestion_json"] or "{}")
        events = []
        if include_events:
            for ev in conn.execute(
                "SELECT * FROM writeoff_events WHERE order_id=? ORDER BY created_at, id",
                (row["id"],),
            ).fetchall():
                events.append(
                    {
                        "id": ev["id"],
                        "kind": ev["kind"],
                        "detail": json.loads(ev["detail_json"] or "{}"),
                        "actor_id": ev["actor_id"],
                        "created_at": ev["created_at"],
                    }
                )
        permissions = book["permissions"]
        can_edit = bool(permissions.get("edit"))
        can_review = bool(permissions.get("review"))
        period_problem = self._period_problem(conn, book)
        open_period = period_problem is None
        existing = row["existing_voucher_id"] is not None
        suggestion_status = row["suggestion_status"]
        writeoff_status = row["writeoff_status"]
        voucher_status = row["voucher_status"]
        can_accept = (
            can_edit
            and open_period
            and suggestion_status == "pending"
            and writeoff_status == "open"
        )
        can_reject = can_accept
        if existing:
            can_confirm = (
                can_review
                and open_period
                and suggestion_status == "accepted"
                and writeoff_status == "open"
                and voucher_status == "posted"
            )
        else:
            can_confirm = (
                can_edit
                and open_period
                and suggestion_status == "accepted"
                and writeoff_status == "open"
                and voucher_status == "none"
            )
        can_review_voucher = can_review and open_period and voucher_status == "pending_review"
        can_post = can_review and open_period and voucher_status == "approved"
        can_reverse = can_review and open_period and writeoff_status == "confirmed"
        allocations_total = int(row["allocated_cents"])
        item_remaining_after_total = sum(a["remaining_after_cents"] for a in allocations)
        facts = {
            "receipt_statement_match": {
                "key": "receipt_statement_match",
                "label": FACT_LABELS["receipt_statement_match"],
                "status": row["match_status"],
                "detail": {
                    "not_applicable": "无需回单与流水配对",
                    "suggested": "已选候选，待确认核销时固化配对",
                    "confirmed": "回单与流水配对已确认",
                    "exception": "存在歧义，已转异常池",
                }.get(row["match_status"], row["match_status"]),
            },
            "bank_entry_link": {
                "key": "bank_entry_link",
                "label": FACT_LABELS["bank_entry_link"],
                "status": "linked" if row["bank_link_voucher_line_id"] else "unlinked",
                "voucher_line_id": row["bank_link_voucher_line_id"],
                "detail": "已关联到凭证分录"
                if row["bank_link_voucher_line_id"]
                else "尚未关联凭证分录",
            },
            "subledger_allocation": {
                "key": "subledger_allocation",
                "label": FACT_LABELS["subledger_allocation"],
                "status": writeoff_status,
                "detail": {
                    "open": "尚未占用往来余额",
                    "confirmed": "已核销并占用往来余额",
                    "reversed": "核销已撤销，往来余额已恢复",
                }.get(writeoff_status, writeoff_status),
            },
            "voucher_posting": {
                "key": "voucher_posting",
                "label": FACT_LABELS["voucher_posting"],
                "status": voucher_status,
                "voucher_id": row["voucher_id"],
                "detail": {
                    "none": "未生成凭证",
                    "pending_review": "凭证草稿待复核",
                    "approved": "凭证已复核待过账",
                    "posted": "凭证已过账",
                }.get(voucher_status, voucher_status),
            },
        }
        item = dict(row)
        item.update(
            {
                "total": _money(row["total_cents"]),
                "allocated": _money(row["allocated_cents"]),
                "unallocated": _money(row["unallocated_cents"]),
                "allocations": allocations,
                "source_remaining_total_after_cents": item_remaining_after_total,
                "source_remaining_total_after": _money(item_remaining_after_total),
                "suggestion": suggestion,
                "proxy_check": suggestion.get("proxy_check"),
                "receipt": receipt,
                "bank_line": bank_line,
                "bank_link": bank_link,
                "voucher": voucher,
                "voucher_review": review,
                "events": events,
                "facts": facts,
                "existing_voucher": existing,
                "period_locked": not open_period,
                "period_problem": period_problem,
                "permissions": permissions,
                "can_accept": can_accept,
                "can_reject": can_reject,
                "can_confirm": can_confirm,
                "can_review_voucher": can_review_voucher,
                "can_post": can_post,
                "can_reverse": can_reverse,
                "actions": [
                    {
                        "key": "accept",
                        "label": "接受建议",
                        "enabled": can_accept,
                        "effect": "固化候选分摊与来源，不改变账务和余额。",
                    },
                    {
                        "key": "confirm",
                        "label": "确认核销",
                        "enabled": can_confirm,
                        "effect": "已有凭证：只关联银行分录并核销往来；无凭证：生成待复核凭证草稿。",
                    },
                    {
                        "key": "review",
                        "label": "凭证复核",
                        "enabled": can_review_voucher,
                        "effect": "独立复核手工凭证草稿，不改变往来余额。",
                    },
                    {
                        "key": "post",
                        "label": "过账",
                        "enabled": can_post,
                        "effect": "过账凭证、关联银行分录并逐分核销往来余额。",
                    },
                    {
                        "key": "reverse",
                        "label": "撤销核销",
                        "enabled": can_reverse,
                        "effect": "只反向恢复往来余额，保留已过账凭证与银行分录关联及反向记录。",
                    },
                ],
            }
        )
        return item

    def get_order(self, actor, order_id):
        with self.db.transaction(actor=actor) as conn:
            row = conn.execute("SELECT * FROM writeoff_orders WHERE id=?", (order_id,)).fetchone()
            if not row:
                raise AccountingError("核销单不存在", 404)
            book = self.access.book(conn, actor, row["book_id"], "read")
            return self._order_view(conn, actor, book, row, include_events=True)

    def list_orders(self, actor, book_id):
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            rows = conn.execute(
                "SELECT * FROM writeoff_orders WHERE book_id=? ORDER BY created_at DESC, id DESC LIMIT 100",
                (book_id,),
            ).fetchall()
            return {
                "book_id": book_id,
                "period": book["period"],
                "orders": [self._order_summary(r) for r in rows],
            }

    # ------------------------------------------------------------------ actions
    def _order_for_write(self, conn, actor, order_id, capability):
        row = conn.execute("SELECT * FROM writeoff_orders WHERE id=?", (order_id,)).fetchone()
        if not row:
            raise AccountingError("核销单不存在", 404)
        book = self.access.book(conn, actor, row["book_id"], capability)
        return row, book

    def accept(self, actor, order_id, request: WriteoffVersionRequest):
        with self.db.transaction(actor=actor) as conn:
            probe, _ = self._order_for_write(conn, actor, order_id, "edit")
            company_id = probe["company_id"]
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            row, book = self._order_for_write(conn, actor, order_id, "edit")
            self._require_open_period(conn, book)
            if row["version"] != request.expected_version:
                raise AccountingError("核销单已被更新，请刷新后重试", 409)
            if row["suggestion_status"] != "pending" or row["writeoff_status"] != "open":
                raise AccountingError("核销建议已处理或核销单已开始办理", 409)
            if json.loads(row["suggestion_json"] or "{}").get("proxy_check"):
                self._live_parts(conn, row, actor=actor)
            at = now()
            cur = conn.execute(
                "UPDATE writeoff_orders SET suggestion_status='accepted',accepted_by=?,"
                "accepted_at=?,version=version+1,updated_by=?,updated_at=? "
                "WHERE id=? AND version=? AND suggestion_status='pending' AND writeoff_status='open'",
                (actor.user_id, at, actor.user_id, at, order_id, request.expected_version),
            )
            if cur.rowcount != 1:
                raise AccountingError("核销单已被更新，请刷新后重试", 409)
            self._event(
                conn,
                actor,
                book,
                "suggestion_accepted",
                order_id=order_id,
                detail={
                    "version": request.expected_version + 1,
                    "note": "接受建议不改变账务与往来余额",
                },
            )
            fresh = conn.execute("SELECT * FROM writeoff_orders WHERE id=?", (order_id,)).fetchone()
            return self._order_view(conn, actor, book, fresh)

    def reject(self, actor, order_id, request: WriteoffReject):
        with self.db.transaction(actor=actor) as conn:
            probe, _ = self._order_for_write(conn, actor, order_id, "edit")
            company_id = probe["company_id"]
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            row, book = self._order_for_write(conn, actor, order_id, "edit")
            if row["version"] != request.expected_version:
                raise AccountingError("核销单已被更新，请刷新后重试", 409)
            if row["suggestion_status"] != "pending" or row["writeoff_status"] != "open":
                raise AccountingError("核销建议已处理或核销单已开始办理", 409)
            at = now()
            cur = conn.execute(
                "UPDATE writeoff_orders SET suggestion_status='rejected',version=version+1,"
                "updated_by=?,updated_at=? WHERE id=? AND version=? "
                "AND suggestion_status='pending' AND writeoff_status='open'",
                (actor.user_id, at, order_id, request.expected_version),
            )
            if cur.rowcount != 1:
                raise AccountingError("核销单已被更新，请刷新后重试", 409)
            self._event(
                conn,
                actor,
                book,
                "suggestion_rejected",
                order_id=order_id,
                detail={"version": request.expected_version + 1, "reason": request.reason},
            )
            fresh = conn.execute("SELECT * FROM writeoff_orders WHERE id=?", (order_id,)).fetchone()
            return self._order_view(conn, actor, book, fresh)

    def _check_contract(self, conn, actor, book_id, items, receipt, line, declared):
        contracts = self._source_contracts(conn, actor, book_id, items)
        bank = {r["contract_no"] for r in (receipt, line) if r and r["contract_no"]}
        if declared:
            bank.add(declared.strip())
        if len(bank) > 1 or any(
            i["id"] in contracts and contracts[i["id"]] not in bank for i in items
        ):
            raise AccountingError("请核对出管应收、回单和流水的合同编号，不能跨合同分摊", 409)

    def _validate_collection(
        self, conn, source, items, total, spec, voucher_id, actor_id, *, statement=None
    ):
        from .recheck import proxy_hint

        if source is None:
            return
        party = conn.execute(
            "SELECT name FROM company_master_entities WHERE id=? AND kind='counterparty'",
            (items[0]["counterparty_id"],),
        ).fetchone()
        checked = None
        if (
            proxy_hint(source)
            or (statement and proxy_hint(statement))
            or not party
            or self._normalize_name(party["name"])
            != self._normalize_name(source["counterparty_name"])
        ):
            from .proxy import require_proxy

            checked = require_proxy(conn, source, items, total, actor_id)
        incoming = source["direction"] == "in"
        expected = "receivable" if incoming else "payable"
        if any(i["kind"] != expected for i in items):
            raise AccountingError("收付款方向与往来类别不一致，请核对分配", 409)
        control = items[0]["control_account_id"]
        if voucher_id:
            lines = conn.execute(
                "SELECT account_id,debit_cents,credit_cents FROM voucher_lines WHERE voucher_id=?",
                (voucher_id,),
            ).fetchall()
        else:
            lines = [
                dict(
                    account_id=line["account_id"],
                    debit_cents=money_to_cents(line["debit"]),
                    credit_cents=money_to_cents(line["credit"]),
                )
                for line in spec["lines"]
            ]
        amount = sum(
            int(l["credit_cents"]) - int(l["debit_cents"])
            for l in lines
            if l["account_id"] == control
        )
        if amount != (total if incoming else -total):
            raise AccountingError(
                "核销凭证须按实收实付金额冲减往来控制科目，不能重复确认收入或费用", 409
            )

        return checked

    def _live_parts(self, conn, order, *, actor, lock=True):
        allocation_rows = conn.execute(
            "SELECT * FROM writeoff_allocations WHERE order_id=? AND status='planned' ORDER BY created_at, id",
            (order["id"],),
        ).fetchall()
        if not allocation_rows:
            raise AccountingError("核销单没有待办理的分摊明细", 409)
        if lock:
            self._lock_items(conn, order["book_id"], [a["item_id"] for a in allocation_rows])
        parts = []
        for a in allocation_rows:
            item = conn.execute(
                "SELECT * FROM subledger_items WHERE id=? AND book_id=?",
                (a["item_id"], order["book_id"]),
            ).fetchone()
            if not item:
                raise AccountingError("未结事项不存在", 404)
            if self._origin(conn, item) is None:
                raise AccountingError("历史未清余额的锁期结转依据已失效", 409)
            remaining = int(item["amount_cents"]) - self.subledger._remaining(conn, item["id"])
            if (order["receipt_id"] or order["bank_line_id"]) and int(
                a["remaining_before_cents"]
            ) != remaining:
                raise AccountingError("本次分配所依据的应收应付余额已变化，请重新核对", 409)
            if a["amount_cents"] > remaining:
                raise AccountingError(
                    "未结事项当前余额不足（可能已被其他核销占用），请刷新后重新确认", 409
                )
            parts.append(
                {
                    "allocation_row": a,
                    "item": item,
                    "amount_cents": int(a["amount_cents"]),
                    "remaining_before_cents": remaining,
                    "remaining_after_cents": remaining - int(a["amount_cents"]),
                }
            )
        source = None
        if order["receipt_id"]:
            source = self._receipt(conn, order["book_id"], order["receipt_id"])
        elif order["bank_line_id"]:
            source = self._line_meta(conn, order["bank_line_id"])
        statement = self._line_meta(conn, order["bank_line_id"]) if order["bank_line_id"] else None
        self._check_contract(
            conn,
            actor,
            order["book_id"],
            [p["item"] for p in parts],
            source,
            statement,
            order["contract_no"],
        )
        checked = self._validate_collection(
            conn,
            source,
            [p["item"] for p in parts],
            order["allocated_cents"],
            json.loads(order["voucher_spec_json"] or "{}"),
            order["existing_voucher_id"],
            order["created_by"],
            statement=statement,
        )
        if checked != json.loads(order["suggestion_json"] or "{}").get("proxy_check") or (
            checked and checked["confirmed_by"] == actor.user_id
        ):
            raise AccountingError("代付依据已变更或核实人不能兼办核销，请重新核对", 409)
        if sum(p["amount_cents"] for p in parts) != int(order["allocated_cents"]):
            raise AccountingError("核销分摊金额与核销单不一致", 409)
        return parts

    def _refresh_planned_balances(self, conn, order_id, parts, at):
        for p in parts:
            conn.execute(
                "UPDATE writeoff_allocations SET remaining_before_cents=?,remaining_after_cents=? "
                "WHERE id=?",
                (
                    p["remaining_before_cents"],
                    p["remaining_after_cents"],
                    p["allocation_row"]["id"],
                ),
            )

    def _refresh_suggestion_snapshot(self, conn, order, parts, at):
        suggestion = json.loads(order["suggestion_json"] or "{}")
        before_total = sum(p["remaining_before_cents"] for p in parts)
        after_total = sum(p["remaining_after_cents"] for p in parts)
        by_item = {p["item"]["id"]: p for p in parts}
        for entry in suggestion.get("candidate_allocations", []):
            p = by_item.get(entry.get("item_id"))
            if p is not None:
                entry["remaining_before_cents"] = p["remaining_before_cents"]
                entry["remaining_before"] = _money(p["remaining_before_cents"])
                entry["remaining_after_cents"] = p["remaining_after_cents"]
                entry["remaining_after"] = _money(p["remaining_after_cents"])
        suggestion.setdefault("before", {})["items_remaining_total_cents"] = before_total
        suggestion["before"]["items_remaining_total"] = _money(before_total)
        suggestion.setdefault("after", {})["items_remaining_total_cents"] = after_total
        suggestion["after"]["items_remaining_total"] = _money(after_total)
        conn.execute(
            "UPDATE writeoff_orders SET suggestion_json=? WHERE id=?",
            (json.dumps(suggestion, ensure_ascii=False), order["id"]),
        )

    def _mark_planned_allocated(self, conn, order, parts, allocation_result):
        by_item = {row["item_id"]: row for row in allocation_result["allocations"]}
        for p in parts:
            sub = by_item.get(p["item"]["id"])
            if not sub or int(sub["amount_cents"]) != p["amount_cents"]:
                raise AccountingError("核销分配结果与确认内容不一致", 409)
            cur = conn.execute(
                "UPDATE writeoff_allocations SET subledger_allocation_id=?,status='confirmed',"
                "remaining_before_cents=?,remaining_after_cents=? "
                "WHERE id=? AND status='planned'",
                (
                    sub["id"],
                    p["remaining_before_cents"],
                    p["remaining_after_cents"],
                    p["allocation_row"]["id"],
                ),
            )
            if cur.rowcount != 1:
                raise AccountingError("核销分摊明细状态已变化", 409)

    def _pair_receipt(self, conn, actor, book, order, at):
        if not order["receipt_id"]:
            return
        receipt = conn.execute(
            "SELECT * FROM writeoff_receipts WHERE id=?", (order["receipt_id"],)
        ).fetchone()
        if receipt is None:
            raise AccountingError("银行回单不存在", 404)
        line_id = None
        if order["bank_line_id"]:
            line = conn.execute(
                "SELECT * FROM bank_statement_lines WHERE id=?", (order["bank_line_id"],)
            ).fetchone()
            if line is None:
                raise AccountingError("银行流水不存在", 404)
            problem = self._pair_problem(receipt, line, self._line_meta(conn, line["id"]))
            if problem:
                raise AccountingError(problem, 409)
            line_id = line["id"]
        cur = conn.execute(
            "UPDATE writeoff_receipts SET state='matched',matched_line_id=COALESCE(?,matched_line_id),"
            "matched_by=?,matched_at=? WHERE id=? AND state IN('unmatched','ambiguous')",
            (line_id, actor.user_id, at, receipt["id"]),
        )
        if cur.rowcount != 1:
            raise AccountingError("银行回单已被其他核销单匹配", 409)

    def confirm(self, actor, order_id, request: WriteoffConfirm):
        with self.db.transaction(actor=actor) as conn:
            probe, _ = self._order_for_write(conn, actor, order_id, "read")
            company_id = probe["company_id"]
            existing_mode = probe["existing_voucher_id"] is not None
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            row, book = self._order_for_write(
                conn, actor, order_id, "review" if existing_mode else "edit"
            )
            self._require_open_period(conn, book)
            if row["version"] != request.expected_version:
                raise AccountingError("核销单已更新，请刷新后重试", 409)
            if row["suggestion_status"] != "accepted":
                raise AccountingError("请先接受核销建议再确认核销", 409)
            if row["writeoff_status"] != "open":
                raise AccountingError("核销单已确认或已撤销，不能重复确认", 409)
            if existing_mode:
                if row["voucher_status"] != "posted":
                    raise AccountingError("既有凭证状态异常，不能关联", 409)
            elif row["voucher_status"] != "none":
                raise AccountingError("核销单已生成凭证草稿，不能重复确认", 409)
            if row["receipt_id"]:
                receipt = self._receipt(conn, row["book_id"], row["receipt_id"])
                if receipt["state"] not in ("unmatched", "ambiguous"):
                    raise AccountingError("银行回单已被匹配或处理", 409)
            if row["bank_line_id"]:
                line = self._statement_line(conn, row["book_id"], row["bank_line_id"])
                if line["status"] != "unmatched":
                    raise AccountingError("银行流水已被匹配或排除，不能重复核销", 409)
            if row["receipt_id"] and row["bank_line_id"]:
                receipt = self._receipt(conn, row["book_id"], row["receipt_id"])
                line = self._statement_line(conn, row["book_id"], row["bank_line_id"])
                problem = self._pair_problem(receipt, line, self._line_meta(conn, line["id"]))
                if problem:
                    raise AccountingError(problem, 409)
            parts = self._live_parts(conn, row, actor=actor)
            self._refresh_planned_balances(conn, row["id"], parts, now())
            self._refresh_suggestion_snapshot(conn, row, parts, now())
            at = now()
            if existing_mode:
                voucher_id = row["existing_voucher_id"]
                self._voucher_current(conn, voucher_id)
                bank_link_line_id = None
                if row["bank_line_id"]:
                    line = self._statement_line(conn, row["book_id"], row["bank_line_id"])
                    voucher_line = self._bank_voucher_line(conn, voucher_id, line)
                    self.subledger._match_bank_line_in_transaction(
                        conn, actor, line["id"], BankMatch(voucher_line_id=voucher_line["id"])
                    )
                    bank_link_line_id = voucher_line["id"]
                allocation_request = AllocationCreate(
                    book_id=row["book_id"],
                    voucher_id=voucher_id,
                    parts=[
                        AllocationPart(item_id=p["item"]["id"], amount=_money(p["amount_cents"]))
                        for p in parts
                    ],
                    idempotency_key=f"writeoff:{row['id']}:alloc",
                    reason=f"OPT07 核销单 {row['order_no']}：{row['reason']}",
                )
                allocation_result = self.subledger._allocate_in_transaction(
                    conn, actor, allocation_request
                )
                self._mark_planned_allocated(conn, row, parts, allocation_result)
                self._pair_receipt(conn, actor, book, row, at)
                match_status = (
                    "confirmed"
                    if row["receipt_id"] and row["bank_line_id"]
                    else row["match_status"]
                )
                cur = conn.execute(
                    "UPDATE writeoff_orders SET writeoff_status='confirmed',voucher_status='posted',"
                    "match_status=?,voucher_id=?,bank_link_voucher_line_id=?,confirmed_by=?,"
                    "confirmed_at=?,version=version+1,updated_by=?,updated_at=? "
                    "WHERE id=? AND version=? AND writeoff_status='open'",
                    (
                        match_status,
                        voucher_id,
                        bank_link_line_id,
                        actor.user_id,
                        at,
                        actor.user_id,
                        at,
                        row["id"],
                        request.expected_version,
                    ),
                )
                if cur.rowcount != 1:
                    raise AccountingError("核销单已更新，请刷新后重试", 409)
                self._event(
                    conn,
                    actor,
                    book,
                    "confirmed_existing_voucher",
                    order_id=row["id"],
                    detail={
                        "mode": "existing_voucher",
                        "voucher_id": voucher_id,
                        "bank_link_voucher_line_id": bank_link_line_id,
                        "allocations": [
                            {
                                "item_id": p["item"]["id"],
                                "amount_cents": p["amount_cents"],
                                "remaining_before_cents": p["remaining_before_cents"],
                                "remaining_after_cents": p["remaining_after_cents"],
                            }
                            for p in parts
                        ],
                        "note": "已有凭证只关联银行分录并核销往来，不重复生成凭证。",
                    },
                )
            else:
                spec = json.loads(row["voucher_spec_json"] or "{}")
                if not spec:
                    raise AccountingError("核销单缺少凭证草稿内容", 409)
                if spec["voucher_date"][:7] != book["period"]:
                    raise AccountingError("凭证日期必须属于当前会计期间", 422)
                manual = ManualVoucher(
                    command_key=f"writeoff:{row['id']}",
                    book_id=row["book_id"],
                    voucher_date=spec["voucher_date"],
                    voucher_type=spec["voucher_type"],
                    description=spec["description"],
                    lines=self._spec_lines(spec),
                    reason=row["reason"],
                )
                prepared = self.reviews.prepare_in_transaction(conn, actor, manual)
                request_id = prepared["request"]["id"]
                req = conn.execute(
                    "SELECT * FROM manual_review_requests WHERE id=?", (request_id,)
                ).fetchone()
                self._pair_receipt(conn, actor, book, row, at)
                match_status = (
                    "confirmed"
                    if row["receipt_id"] and row["bank_line_id"]
                    else row["match_status"]
                )
                cur = conn.execute(
                    "UPDATE writeoff_orders SET voucher_status='pending_review',"
                    "voucher_review_request_id=?,match_status=?,version=version+1,"
                    "updated_by=?,updated_at=? WHERE id=? AND version=? "
                    "AND writeoff_status='open' AND voucher_status='none'",
                    (
                        request_id,
                        match_status,
                        actor.user_id,
                        at,
                        row["id"],
                        request.expected_version,
                    ),
                )
                if cur.rowcount != 1:
                    raise AccountingError("核销单已更新，请刷新后重试", 409)
                self._event(
                    conn,
                    actor,
                    book,
                    "confirmed_pending_review",
                    order_id=row["id"],
                    detail={
                        "mode": "new_voucher",
                        "review_request_id": request_id,
                        "request_version": req["version"],
                        "note": "已生成待复核凭证草稿；往来余额在过账时核减。",
                    },
                )
            fresh = conn.execute(
                "SELECT * FROM writeoff_orders WHERE id=?", (row["id"],)
            ).fetchone()
            return self._order_view(conn, actor, book, fresh)

    def review(self, actor, order_id, request: WriteoffReview):
        with self.db.transaction(actor=actor) as conn:
            probe, _ = self._order_for_write(conn, actor, order_id, "read")
            company_id = probe["company_id"]
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            row, book = self._order_for_write(conn, actor, order_id, "review")
            self._require_open_period(conn, book)
            if row["version"] != request.expected_version:
                raise AccountingError("核销单已更新，请刷新后重试", 409)
            if row["voucher_status"] != "pending_review" or not row["voucher_review_request_id"]:
                raise AccountingError("当前凭证状态不能复核", 409)
            if row["receipt_id"] or row["bank_line_id"]:
                self._live_parts(conn, row, actor=actor)
            req = conn.execute(
                "SELECT * FROM manual_review_requests WHERE id=?",
                (row["voucher_review_request_id"],),
            ).fetchone()
            if not req:
                raise AccountingError("凭证草稿不存在", 404)
            if req["version"] != request.expected_review_version:
                raise AccountingError("凭证草稿版本已变化，请刷新后重试", 409)
            self.reviews.approve_in_transaction(
                conn,
                actor,
                req["id"],
                ManualReviewApproval(
                    expected_version=request.expected_review_version,
                    expected_policy_version=request.expected_policy_version,
                    reason=request.reason,
                ),
            )
            at = now()
            cur = conn.execute(
                "UPDATE writeoff_orders SET voucher_status='approved',version=version+1,"
                "updated_by=?,updated_at=? WHERE id=? AND version=? AND voucher_status='pending_review'",
                (actor.user_id, at, row["id"], request.expected_version),
            )
            if cur.rowcount != 1:
                raise AccountingError("核销单已更新，请刷新后重试", 409)
            self._event(
                conn,
                actor,
                book,
                "voucher_reviewed",
                order_id=row["id"],
                detail={
                    "review_request_id": req["id"],
                    "review_version": request.expected_review_version,
                    "policy_version": request.expected_policy_version,
                },
            )
            fresh = conn.execute(
                "SELECT * FROM writeoff_orders WHERE id=?", (row["id"],)
            ).fetchone()
            return self._order_view(conn, actor, book, fresh)

    def post(self, actor, order_id, request: WriteoffPost):
        with self.db.transaction(actor=actor) as conn:
            probe, _ = self._order_for_write(conn, actor, order_id, "read")
            company_id = probe["company_id"]
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            row, book = self._order_for_write(conn, actor, order_id, "review")
            self._require_open_period(conn, book)
            if row["version"] != request.expected_version:
                raise AccountingError("核销单已更新，请刷新后重试", 409)
            if row["voucher_status"] != "approved" or not row["voucher_review_request_id"]:
                raise AccountingError("凭证尚未复核或已过账，不能过账", 409)
            req = conn.execute(
                "SELECT * FROM manual_review_requests WHERE id=?",
                (row["voucher_review_request_id"],),
            ).fetchone()
            if not req:
                raise AccountingError("凭证草稿不存在", 404)
            if req["version"] != request.expected_review_version:
                raise AccountingError("凭证草稿版本已变化，请刷新后重试", 409)
            if req["status"] != "approved":
                raise AccountingError("凭证尚未复核或已过账，不能过账", 409)
            if row["bank_line_id"]:
                line = self._statement_line(conn, row["book_id"], row["bank_line_id"])
                if line["status"] != "unmatched":
                    raise AccountingError("银行流水已被匹配或排除，不能重复核销", 409)
            parts = self._live_parts(conn, row, actor=actor)
            at = now()
            result = self.reviews.post_in_transaction(
                conn,
                actor,
                req["id"],
                ManualReviewPost(
                    expected_version=request.expected_review_version,
                    command_key=req["command_key"],
                ),
            )
            voucher = result["voucher"]
            voucher_id = voucher["id"]
            bank_link_line_id = None
            if row["bank_line_id"]:
                line = self._statement_line(conn, row["book_id"], row["bank_line_id"])
                voucher_line = self._bank_voucher_line(conn, voucher_id, line)
                self.subledger._match_bank_line_in_transaction(
                    conn, actor, line["id"], BankMatch(voucher_line_id=voucher_line["id"])
                )
                bank_link_line_id = voucher_line["id"]
            allocation_request = AllocationCreate(
                book_id=row["book_id"],
                voucher_id=voucher_id,
                parts=[
                    AllocationPart(item_id=p["item"]["id"], amount=_money(p["amount_cents"]))
                    for p in parts
                ],
                idempotency_key=f"writeoff:{row['id']}:alloc",
                reason=f"OPT07 核销单 {row['order_no']}：{row['reason']}",
            )
            allocation_result = self.subledger._allocate_in_transaction(
                conn, actor, allocation_request
            )
            self._mark_planned_allocated(conn, row, parts, allocation_result)
            cur = conn.execute(
                "UPDATE writeoff_orders SET writeoff_status='confirmed',voucher_status='posted',"
                "voucher_id=?,bank_link_voucher_line_id=?,confirmed_by=?,confirmed_at=?,"
                "version=version+1,updated_by=?,updated_at=? "
                "WHERE id=? AND version=? AND voucher_status='approved' AND writeoff_status='open'",
                (
                    voucher_id,
                    bank_link_line_id,
                    actor.user_id,
                    at,
                    actor.user_id,
                    at,
                    row["id"],
                    request.expected_version,
                ),
            )
            if cur.rowcount != 1:
                raise AccountingError("核销单已更新，请刷新后重试", 409)
            self._event(
                conn,
                actor,
                book,
                "posted",
                order_id=row["id"],
                detail={
                    "voucher_id": voucher_id,
                    "voucher_no": voucher.get("voucher_no"),
                    "bank_link_voucher_line_id": bank_link_line_id,
                    "review_request_id": req["id"],
                    "allocations": [
                        {
                            "item_id": p["item"]["id"],
                            "amount_cents": p["amount_cents"],
                            "remaining_before_cents": p["remaining_before_cents"],
                            "remaining_after_cents": p["remaining_after_cents"],
                        }
                        for p in parts
                    ],
                },
            )
            fresh = conn.execute(
                "SELECT * FROM writeoff_orders WHERE id=?", (row["id"],)
            ).fetchone()
            return self._order_view(conn, actor, book, fresh)

    def reverse(self, actor, order_id, request: WriteoffReverse):
        with self.db.transaction(actor=actor) as conn:
            probe, _ = self._order_for_write(conn, actor, order_id, "read")
            company_id = probe["company_id"]
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            row, book = self._order_for_write(conn, actor, order_id, "review")
            self._require_open_period(conn, book)
            fingerprint = _fp(
                {
                    "order_id": order_id,
                    "reason": request.reason,
                    "expected_version": request.expected_version,
                }
            )
            prior = conn.execute(
                "SELECT * FROM writeoff_reversals WHERE firm_id=? AND idempotency_key=?",
                (actor.firm_id, request.idempotency_key),
            ).fetchone()
            if prior:
                if prior["request_fingerprint"] != fingerprint:
                    raise AccountingError("撤销幂等键已用于不同内容", 409)
                fresh = conn.execute(
                    "SELECT * FROM writeoff_orders WHERE id=?", (order_id,)
                ).fetchone()
                return self._order_view(conn, actor, book, fresh)
            if row["version"] != request.expected_version:
                raise AccountingError("核销单已更新，请刷新后重试", 409)
            if row["writeoff_status"] == "reversed":
                raise AccountingError("核销单已撤销，不能重复冲销", 409)
            if row["writeoff_status"] != "confirmed":
                raise AccountingError("仅已确认核销的核销单可以撤销", 409)
            allocation_rows = conn.execute(
                "SELECT * FROM writeoff_allocations WHERE order_id=? AND status='confirmed' "
                "ORDER BY created_at, id",
                (order_id,),
            ).fetchall()
            if not allocation_rows:
                raise AccountingError("核销单没有已确认的往来核销记录", 409)
            at = now()
            reversal_records = []
            for index, a in enumerate(allocation_rows, start=1):
                if not a["subledger_allocation_id"]:
                    raise AccountingError("核销分摊缺少对应的往来核销记录", 409)
                reverse_result = self.subledger._reverse_allocation_in_transaction(
                    conn,
                    actor,
                    a["subledger_allocation_id"],
                    AllocationReverse(
                        idempotency_key=f"writeoff:{order_id}:rev:{index}",
                        reason=f"OPT07 撤销核销单 {row['order_no']}：{request.reason}",
                    ),
                )
                sub_reversal_id = (
                    reverse_result.get("reversal_id")
                    or conn.execute(
                        "SELECT id FROM subledger_allocation_reversals WHERE allocation_id=?",
                        (a["subledger_allocation_id"],),
                    ).fetchone()["id"]
                )
                reversal_records.append(
                    {
                        "allocation_row_id": a["id"],
                        "subledger_allocation_id": a["subledger_allocation_id"],
                        "reversal_id": sub_reversal_id,
                        "item_id": a["item_id"],
                        "amount_cents": int(a["amount_cents"]),
                    }
                )
            reversal_id = _new_id("wrv_")
            conn.execute(
                "INSERT INTO writeoff_reversals(id,firm_id,company_id,book_id,order_id,reason,"
                "idempotency_key,request_fingerprint,reversed_allocations_json,created_by,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (
                    reversal_id,
                    actor.firm_id,
                    company_id,
                    book["id"],
                    order_id,
                    request.reason,
                    request.idempotency_key,
                    fingerprint,
                    json.dumps(reversal_records, ensure_ascii=False),
                    actor.user_id,
                    at,
                ),
            )
            for a in allocation_rows:
                conn.execute(
                    "UPDATE writeoff_allocations SET status='reversed',reversal_id=?,reversed_at=? "
                    "WHERE id=? AND status='confirmed'",
                    (reversal_id, at, a["id"]),
                )
            cur = conn.execute(
                "UPDATE writeoff_orders SET writeoff_status='reversed',reversed_by=?,reversed_at=?,"
                "reversal_reason=?,reversal_id=?,version=version+1,updated_by=?,updated_at=? "
                "WHERE id=? AND version=? AND writeoff_status='confirmed'",
                (
                    actor.user_id,
                    at,
                    request.reason,
                    reversal_id,
                    actor.user_id,
                    at,
                    order_id,
                    request.expected_version,
                ),
            )
            if cur.rowcount != 1:
                raise AccountingError("核销单已更新，请刷新后重试", 409)
            self._event(
                conn,
                actor,
                book,
                "reversed",
                order_id=order_id,
                detail={
                    "reversal_id": reversal_id,
                    "reason": request.reason,
                    "reversed_allocations": reversal_records,
                    "note": "仅反向恢复往来余额；已过账凭证、银行分录关联与回单流水配对保持为独立事实。",
                },
            )
            fresh = conn.execute("SELECT * FROM writeoff_orders WHERE id=?", (order_id,)).fetchone()
            return self._order_view(conn, actor, book, fresh)
