"""Private, immutable scope conversations; deterministic evidence snapshots."""

from decimal import Decimal, ROUND_HALF_UP
import json
import re
from uuid import uuid4

from app.accounting.domain import AccountingError
from app.accounting.invariants import signed_cents_to_money
from app.accounting.models import cents_to_money, money_to_cents
from app.accounting.queries import inactive_source_sql, page_bounds
from app.accounting.service import fingerprint, now
from app.jobs import IMMEDIATE_AT
from app.jobs.visibility import event_scope
from .models import ConversationCreate, TurnCreate
from .scope import book_read_scope, conversation_scope
from .snapshot_reads import AssistantSnapshotReads
from .tax_status import tax_filing_projection


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


_COMPANY_DIRECTORY_HINTS = (
    "几家公司",
    "哪几家",
    "有哪些公司",
    "有哪些企业",
    "哪些子公司",
    "子公司列表",
    "子公司清单",
    "集团公司",
    "集团有",
    "集团一共",
    "旗下公司",
    "旗下企业",
    "公司名单",
    "公司列表",
    "企业名单",
    "企业列表",
    "所有公司",
    "全部公司",
    "授权范围",
)


def is_company_directory_question(question: str) -> bool:
    text = (question or "").strip()
    if not text:
        return False
    return any(keyword in text for keyword in _COMPANY_DIRECTORY_HINTS)


_GROUP_OVERVIEW_HINTS = (
    "子公司",
    "各家",
    "各公司",
    "各企业",
    "集团",
    "旗下",
    "全部公司",
    "所有公司",
    "哪家",
    "哪几家",
    "多公司",
    "跨公司",
    "公司对比",
    "企业对比",
    "公司排名",
    "企业排名",
    "所有账套",
    "全部账套",
)
_PERIOD_IN_QUESTION = re.compile(r"(20\d{2})\s*[-/年\.]\s*(1[0-2]|0?[1-9])(?!\d)\s*月?")


def is_group_overview_question(question: str) -> bool:
    text = (question or "").strip()
    if not text:
        return False
    return any(keyword in text for keyword in _GROUP_OVERVIEW_HINTS)


def extract_question_period(question: str) -> str | None:
    match = _PERIOD_IN_QUESTION.search((question or "").strip())
    if not match:
        return None
    return f"{match.group(1)}-{int(match.group(2)):02d}"


_FOLLOWUP_GROUP_HINTS = (
    "那家",
    "这家",
    "第一名",
    "排第一",
    "排名第一",
    "最高的",
    "最低的",
    "表现最好",
    "表现最差",
    "缺报",
    "另外几家",
    "其余",
    "剩下",
    "其他几家",
    "刚才说的",
    "上面那家",
    "再看看",
    "再对比",
    "环比",
)
_COMPANY_SUFFIX_PATTERN = re.compile(
    r"(?:股份)?(?:有限(?:责任)?公司|集团(?:有限公司)?|事务所|有限公司)$"
)


def _last_user_question(history) -> str:
    if not isinstance(history, list):
        return ""
    for row in reversed(history):
        if isinstance(row, dict) and row.get("role") == "user":
            content = row.get("content")
            if isinstance(content, dict) and isinstance(content.get("question"), str):
                return content["question"].strip()
    return ""


def _company_mention_keys(name: str) -> tuple[str, ...]:
    cleaned = (name or "").strip()
    if len(cleaned) < 2:
        return ()
    keys = [cleaned]
    short = _COMPANY_SUFFIX_PATTERN.sub("", cleaned).strip()
    if len(short) >= 4 and short not in keys:
        keys.append(short)
    # 针对“宁波澄光精密科技有限公司”这类 4 字地名+商号前缀提取核心简称
    if len(short) >= 6:
        prefix4 = short[:4]
        if prefix4 not in keys:
            keys.append(prefix4)
    return tuple(keys)


def _question_mentions_company(question: str, company_name: str) -> bool:
    q = (question or "").strip().lower()
    if not q:
        return False
    return any(key.lower() in q for key in _company_mention_keys(company_name))


def _format_pct_change(delta_cents: int, base_cents: int) -> str | None:
    if not base_cents:
        return None
    pct = (Decimal(delta_cents) * Decimal("100")) / Decimal(abs(base_cents))
    rounded = pct.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    sign = "+" if rounded > 0 else ""
    return f"{sign}{rounded}%"


def should_include_group_overview(question: str, prior_user_question: str = "") -> bool:
    if is_group_overview_question(question):
        return True
    if prior_user_question and is_group_overview_question(prior_user_question):
        text = (question or "").strip()
        return any(hint in text for hint in _FOLLOWUP_GROUP_HINTS)
    return False


def _build_scope_tags(snapshot: dict | None) -> list[str]:
    if not isinstance(snapshot, dict):
        return []
    tags: list[str] = []
    books = snapshot.get("books") if isinstance(snapshot.get("books"), list) else []
    if books:
        first_period = str(books[0].get("period") or "").strip()
        if len(books) == 1 and first_period:
            tags.append(f"{first_period} 有效流水")
        elif len(books) > 1:
            tags.append(f"{len(books)} 个账套流水")
        if any(isinstance(bk.get("previous_period"), dict) for bk in books):
            tags.append("上期环比")
        if any(bk.get("top_counterparties") for bk in books):
            tags.append("对方单位")
        if any((bk.get("account_summary") or {}).get("accounts") for bk in books):
            tags.append("已复核科目")
        if any(
            int((bk.get("unmatched_bank_summary") or {}).get("unmatched_count") or 0) > 0
            for bk in books
        ):
            tags.append("银企未匹配")
    overview = snapshot.get("group_overview")
    if isinstance(overview, dict) and overview.get("companies"):
        cnt = int(overview.get("authorized_company_count") or len(overview["companies"]))
        period = overview.get("target_period")
        tags.append(f"集团 {cnt} 家对比（{period}）" if period else f"集团 {cnt} 家对比")
    focused = snapshot.get("focused_company")
    if isinstance(focused, dict) and focused.get("company_name"):
        tags.append(f"聚焦：{str(focused['company_name'])[:12]}")
    return tags[:6]


def _build_quick_links(snapshot: dict | None, reply: dict | None) -> list[dict]:
    if not isinstance(snapshot, dict) or not isinstance(reply, dict):
        return []
    answer = str(reply.get("answer") or "")
    if not answer:
        return []
    links: list[dict] = []
    seen_ids: set[str] = set()

    def push(item: dict):
        key = item["id"]
        if key in seen_ids or len(links) >= 6:
            return
        seen_ids.add(key)
        links.append(item)

    def add_pending_from_books(comp_id: str, comp_name: str, book_list: list[dict], max_items: int):
        candidates = []
        for bk in book_list:
            bid = bk.get("id") or bk.get("book_id")
            period = str(bk.get("period") or "")
            if not bid:
                continue
            for draft in bk.get("pending_drafts") or []:
                did = draft.get("draft_id")
                if not did:
                    continue
                desc = str(draft.get("description") or "待复核凭证").strip()
                amt = str(draft.get("amount") or "")
                mentioned = (desc and desc[:8] in answer) or (amt and amt in answer)
                candidates.append(
                    (
                        0 if mentioned else 1,
                        {
                            "id": f"quick:draft:{did}",
                            "kind": "pending_draft",
                            "action_group": "review_draft",
                            "label": f"去复核：{desc[:14]} · ¥{amt}"
                            if amt
                            else f"去复核：{desc[:18]}",
                            "detail": f"{comp_name} · {period} · {draft.get('date') or ''} · {draft.get('counterparty') or '待核对对方'}",
                            "company_id": comp_id,
                            "book_id": bid,
                            "draft_id": did,
                        },
                    )
                )
        candidates.sort(key=lambda pair: pair[0])
        for _, item in candidates[:max_items]:
            push(item)

    focused = snapshot.get("focused_company")
    if isinstance(focused, dict) and focused.get("company_id"):
        f_id = str(focused["company_id"])
        f_name = str(focused.get("company_name") or "")
        f_books = focused.get("books") if isinstance(focused.get("books"), list) else []
        add_pending_from_books(f_id, f_name, f_books, 3)
        if f_books:
            bk = f_books[0]
            push(
                {
                    "id": f"quick:book:{bk['id']}",
                    "kind": "company_book",
                    "action_group": "open_company",
                    "label": f"打开：{f_name[:12]} · {bk.get('period') or ''}",
                    "detail": f"切换到 {f_name} 的 {bk.get('name') or bk.get('period') or ''} 账套核对明细",
                    "company_id": f_id,
                    "book_id": bk["id"],
                    "period": str(bk.get("period") or ""),
                }
            )
        elif focused.get("missing_target_period"):
            target_period = str(focused.get("target_period") or "")
            push(
                {
                    "id": f"quick:company:{f_id}:{target_period}"
                    if target_period
                    else f"quick:company:{f_id}",
                    "kind": "company_missing",
                    "action_group": "open_company",
                    "label": f"去处理：{f_name[:12]}（缺 {target_period} 账套）",
                    "detail": f"切换到 {f_name} 核对建账与报数进度",
                    "company_id": f_id,
                    "period": target_period,
                }
            )

    current_books = snapshot.get("books") if isinstance(snapshot.get("books"), list) else []
    comp_id = str(snapshot.get("company_id") or "")
    comp_name = str(snapshot.get("company_name") or "")
    if current_books and comp_id:
        add_pending_from_books(comp_id, comp_name, current_books, 3)
        if any(k in answer for k in ("未匹配", "挂账", "未关联", "银企")):
            added_um = 0
            for bk in current_books:
                um = bk.get("unmatched_bank_summary")
                if not isinstance(um, dict):
                    continue
                for entry in um.get("top_items") or []:
                    did = entry.get("draft_id")
                    if not did or added_um >= 2:
                        continue
                    desc = str(entry.get("description") or "未匹配银行流水").strip()
                    amt = str(entry.get("amount") or "")
                    push(
                        {
                            "id": f"quick:draft:{did}",
                            "kind": "unmatched_bank",
                            "action_group": "review_draft",
                            "label": f"核对挂账：{desc[:12]} · ¥{amt}"
                            if amt
                            else f"核对挂账：{desc[:16]}",
                            "detail": f"{comp_name} · {bk.get('period') or ''} · 未关联业务单据的银行流水",
                            "company_id": comp_id,
                            "book_id": bk["id"],
                            "draft_id": did,
                        }
                    )
                    added_um += 1

    overview = snapshot.get("group_overview")
    if isinstance(overview, dict) and isinstance(overview.get("companies"), list):
        target_p = overview.get("target_period") or ""
        ranked = []
        for comp in overview["companies"]:
            cid = comp.get("company_id")
            cname = str(comp.get("company_name") or "")
            if not cid or not cname:
                continue
            cbooks = comp.get("books") if isinstance(comp.get("books"), list) else []
            missing = bool(comp.get("missing_target_period"))
            mentioned = cname in answer or any(k in answer for k in _company_mention_keys(cname))
            priority = (0 if missing else 1, 0 if mentioned else 1, cname)
            if cbooks:
                bk = cbooks[0]
                item = {
                    "id": f"quick:book:{bk['book_id']}",
                    "kind": "company_book",
                    "action_group": "open_company",
                    "label": f"打开：{cname[:12]} · {bk.get('period') or ''}",
                    "detail": f"收入 {bk.get('income_total')} 元 · 支出 {bk.get('expense_total')} 元 · 净结余 {bk.get('net_cashflow')} 元",
                    "company_id": cid,
                    "book_id": bk["book_id"],
                    "period": str(bk.get("period") or ""),
                }
            else:
                suffix = f"（缺 {target_p}）" if missing and target_p else "（暂无账套）"
                item = {
                    "id": f"quick:company:{cid}:{target_p}"
                    if missing and target_p
                    else f"quick:company:{cid}",
                    "kind": "company_missing",
                    "action_group": "open_company",
                    "label": f"去建账：{cname[:10]}{suffix}",
                    "detail": (
                        f"最新账期：{comp.get('latest_available_period') or '无'}；点击切入该公司处理"
                    ),
                    "company_id": cid,
                    "period": str(target_p) if missing and target_p else "",
                }
            ranked.append((priority, item))
        ranked.sort(key=lambda pair: pair[0])
        for _, item in ranked:
            push(item)
    return links


TURN_PUBLIC = "id,conversation_id,firm_id,company_id,created_by,question,status,provider,model,expected_scope_version,input_fingerprint,model_fingerprint,snapshot_json,attempt_count,available_at,sent_at,error_code,error_detail,reply_json,created_at,updated_at,finished_at"


class AssistantService:
    def __init__(
        self, db, accounting, business, agent_workspace=None, provider=None, intelligence=None
    ):
        self.db, self.accounting, self.business = db, accounting, business
        self.access, self.agent_workspace, self.provider = (
            accounting.access,
            agent_workspace,
            provider,
        )
        self.intelligence = intelligence or getattr(accounting, "intelligence", None)
        from .routing import AIRoutingService

        self.routing = AIRoutingService(db, self.access)

    def _timestamp(self, conn):
        # Dispatch and leases use PostgreSQL's clock, not a possibly different
        # Windows API host clock (important with hosted databases and workers).
        return (
            conn.execute(
                "SELECT to_char(clock_timestamp() AT TIME ZONE 'UTC','YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"')"
            ).fetchone()[0]
            if self.db.is_postgres
            else now()
        )

    def _model_info(self):
        settings = getattr(self.provider, "settings", None)
        available = bool(getattr(self.provider, "available", False))
        provider = "openai_compatible"
        model = getattr(settings, "chat_model", "") if settings else ""
        method = getattr(self.provider, "configuration_fingerprint", None)
        digest = (
            method()
            if method
            else fingerprint({"provider": provider, "model": model, "available": available})
        )
        return {
            "model_available": available,
            "provider": provider,
            "model": model or "unconfigured",
            "model_fingerprint": digest,
            "notice": "仅发送明确范围的已保存摘要；任务执行需要单独预览确认，审核与导出仍由会计完成。"
            if available
            else "尚未配置会计对话模型；保存的资料与原流程仍可使用。",
        }

    def _availability(self, conn, actor, company_id):
        info = self._model_info()
        row = conn.execute(
            "SELECT enabled FROM ai_company_settings WHERE firm_id=? AND company_id=?",
            (actor.firm_id, company_id),
        ).fetchone()
        info["supplier_configured"] = info["model_available"]
        info["company_enabled"] = bool(row and row["enabled"])
        info["model_available"] = info["supplier_configured"] and info["company_enabled"]
        if info["supplier_configured"] and not info["company_enabled"]:
            info["notice"] = (
                "管理员已暂停该企业AI处理；不会向模型发送资料。请联系企业或事务所管理员核对用量后恢复。"
            )
        return info

    @staticmethod
    def _conversation_json(row):
        return {
            key: row[key]
            for key in (
                "id",
                "firm_id",
                "company_id",
                "created_by",
                "title",
                "scope_version",
                "draft_id",
                "created_at",
                "updated_at",
            )
        } | {
            "book_ids": json.loads(row["book_ids_json"]),
            "event_ids": json.loads(row["event_ids_json"]),
        }

    def _conversation(self, conn, actor, conversation_id):
        self.access.require_user(conn, actor.user_id)
        scope, args = conversation_scope(self.db, actor)
        row = conn.execute(
            "SELECT c.* FROM assistant_conversations c WHERE c.id=? AND " + scope,
            [conversation_id, *args],
        ).fetchone()
        if not row:
            raise AccountingError("对话不存在或当前范围已失去授权", 404)
        # The predicate checks the owner and *every* current scope reference,
        # including revoked memberships. Do not repeat the same per-reference
        # authorization queries just to read immutable history or a plan list.
        # Snapshot reads independently load and authorize the current records.
        return self._conversation_json(row)

    def _check_refs(self, conn, actor, conversation):
        company = self.access.company(conn, actor, conversation["company_id"])
        books = {}
        if conversation["book_ids"]:
            scope, params = book_read_scope(actor)
            rows = conn.execute(
                "SELECT b.*,p.status AS period_status FROM books b "
                "JOIN periods p ON p.book_id=b.id AND p.period=b.period "
                "WHERE b.company_id=? AND b.id IN ("
                + ",".join("?" for _ in conversation["book_ids"])
                + ") AND "
                + scope,
                [conversation["company_id"], *conversation["book_ids"], *params],
            ).fetchall()
            books = {row["id"]: row for row in rows}
            if set(books) != set(conversation["book_ids"]):
                raise AccountingError("对话账套不存在或无权访问", 404)
        events = {}
        if conversation["event_ids"]:
            rows = conn.execute(
                "SELECT e.* FROM business_events e JOIN firm_clients fc ON "
                "fc.firm_id=e.firm_id AND fc.company_id=e.company_id AND fc.status='active' "
                "WHERE e.firm_id=? AND e.company_id=? AND e.id IN ("
                + ",".join("?" for _ in conversation["event_ids"])
                + ")",
                [actor.firm_id, conversation["company_id"], *conversation["event_ids"]],
            ).fetchall()
            events = {event["id"]: event for event in rows}
            # Keep the exact business visibility predicate, including direct
            # intake before handoff. Bulk IDs alone never establish access.
            if set(events) != set(conversation["event_ids"]) or any(
                not self.business._visible(conn, actor, event) for event in rows
            ):
                raise AccountingError("对话事项不存在或无权访问", 404)
        draft = None
        if conversation.get("draft_id"):
            draft = conn.execute(
                "SELECT * FROM drafts WHERE id=? AND book_id=?",
                (conversation["draft_id"], conversation["book_ids"][0]),
            ).fetchone()
            if not draft:
                raise AccountingError("对话凭证不存在或无权访问", 404)
        # These rows are reused only by this immediate snapshot construction,
        # never stored on the service/actor or reused after a write or request.
        return company, books, events, draft

    def choices(self, actor, company_id, event_q="", limit=20, offset=0):
        page_bounds(limit, offset)
        if len(event_q) > 200:
            raise AccountingError("事项搜索文字过长")
        with self.db.transaction(actor=actor) as conn:
            company = self.access.company(conn, actor, company_id)
            books, params = book_read_scope(actor)
            rows = conn.execute(
                "SELECT b.id,b.name,b.period,p.status AS period_status FROM books b JOIN periods p ON p.book_id=b.id AND p.period=b.period WHERE b.company_id=? AND "
                + books
                + " ORDER BY b.period DESC,b.id LIMIT 100",
                [company_id, *params],
            ).fetchall()
            events, params = event_scope(actor)
            predicate = " FROM business_events e WHERE e.company_id=? AND " + events
            args = [company_id, *params]
            if event_q.strip():
                text = event_q.strip().replace("!", "!!").replace("%", "!%").replace("_", "!_")
                predicate += " AND e.payload LIKE ? ESCAPE '!'"
                args.append("%" + text + "%")
            total = conn.execute("SELECT COUNT(*)" + predicate, args).fetchone()[0]
            items = conn.execute(
                "SELECT e.id,e.payload,e.status"
                + predicate
                + " ORDER BY e.updated_at DESC,e.id LIMIT ? OFFSET ?",
                [*args, limit, offset],
            ).fetchall()
            return {
                "company_id": company_id,
                "company_name": company["name"],
                "books": [dict(r) for r in rows],
                "events": [
                    {
                        "id": r["id"],
                        "title": json.loads(r["payload"]).get("description", "业务事项"),
                        "amount": cents_to_money(
                            money_to_cents(json.loads(r["payload"])["amount"])
                        ),
                        "status": r["status"],
                    }
                    for r in items
                ],
                "pagination": self._pagination(total, limit, offset, len(items)),
                **self._availability(conn, actor, company_id),
            }

    @staticmethod
    def _pagination(total, limit, offset, size):
        return {"total": total, "limit": limit, "offset": offset, "has_more": offset + size < total}

    def create(self, actor, body: ConversationCreate):
        command = body.model_dump()
        digest = fingerprint(command)
        with self.db.transaction(write=True, actor=actor) as conn:
            scope = {
                "company_id": body.company_id,
                "book_ids": body.book_ids,
                "event_ids": body.event_ids,
                "draft_id": body.draft_id,
            }
            self._check_refs(conn, actor, scope)
            old = conn.execute(
                "SELECT id,create_fingerprint FROM assistant_conversations WHERE firm_id=? AND created_by=? AND create_key=?",
                (actor.firm_id, actor.user_id, body.idempotency_key),
            ).fetchone()
            if old:
                if old["create_fingerprint"] != digest:
                    raise AccountingError("同一创建请求对应不同范围", 409)
                return {
                    "conversation": self._conversation(conn, actor, old["id"]),
                    **self._availability(conn, actor, body.company_id),
                }
            identifier, stamp = uuid4().hex, self._timestamp(conn)
            conn.execute(
                "INSERT INTO assistant_conversations(id,firm_id,company_id,created_by,scope_version,book_ids_json,event_ids_json,draft_id,title,create_key,create_fingerprint,created_at,updated_at) VALUES(?,?,?,?,1,?,?,?,?,?,?,?,?)",
                (
                    identifier,
                    actor.firm_id,
                    body.company_id,
                    actor.user_id,
                    encode(body.book_ids),
                    encode(body.event_ids),
                    body.draft_id,
                    body.title,
                    body.idempotency_key,
                    digest,
                    stamp,
                    stamp,
                ),
            )
            return {
                "conversation": self._conversation(conn, actor, identifier),
                **self._availability(conn, actor, body.company_id),
            }

    def list(self, actor, company_id, limit=20, offset=0):
        page_bounds(limit, offset)
        with self.db.transaction(actor=actor) as conn:
            self.access.company(conn, actor, company_id)
            scope, params = conversation_scope(self.db, actor)
            where = " FROM assistant_conversations c WHERE c.company_id=? AND " + scope
            args = [company_id, *params]
            total = conn.execute("SELECT COUNT(*)" + where, args).fetchone()[0]
            rows = conn.execute(
                "SELECT c.*" + where + " ORDER BY c.created_at DESC,c.id LIMIT ? OFFSET ?",
                [*args, limit, offset],
            ).fetchall()
            return {
                "conversations": [self._conversation_json(r) for r in rows],
                "pagination": self._pagination(total, limit, offset, len(rows)),
                **self._availability(conn, actor, company_id),
            }

    def _group_overview_snapshot(self, conn, actor, *, target_period=None):
        rows = conn.execute(
            "SELECT DISTINCT c.id,c.name FROM companies c "
            "JOIN firm_clients fc ON fc.company_id=c.id "
            "WHERE fc.firm_id=? AND fc.status='active' ORDER BY c.name,c.id LIMIT 30",
            (actor.firm_id,),
        ).fetchall()
        authorized = []
        for row in rows:
            try:
                self.access.company(conn, actor, row["id"])
            except AccountingError as denied:
                if denied.status in {403, 404}:
                    continue
                raise
            authorized.append({"id": row["id"], "name": row["name"]})
        if not authorized:
            return {
                "target_period": target_period,
                "period_mode": "specified" if target_period else "latest_per_company",
                "authorized_company_count": 0,
                "companies": [],
                "period_totals": [],
            }
        company_ids = [item["id"] for item in authorized]
        b_scope, b_params = book_read_scope(actor, "b")
        c_marks = ",".join("?" for _ in company_ids)
        book_rows = conn.execute(
            "SELECT b.id,b.company_id,b.name,b.period,p.status AS period_status "
            "FROM books b JOIN periods p ON p.book_id=b.id AND p.period=b.period "
            f"WHERE b.company_id IN ({c_marks}) AND {b_scope} "
            "ORDER BY b.company_id,b.period DESC,b.id",
            [*company_ids, *b_params],
        ).fetchall()
        books_by_company = {}
        for row in book_rows:
            books_by_company.setdefault(row["company_id"], []).append(dict(row))
        selected_by_company = {}
        selected_ids = []
        for item in authorized:
            company_books = books_by_company.get(item["id"], [])
            latest = company_books[0]["period"] if company_books else None
            if target_period:
                chosen = [row for row in company_books if row["period"] == target_period]
            elif latest:
                chosen = [row for row in company_books if row["period"] == latest]
            else:
                chosen = []
            bounded = []
            for row in chosen:
                if len(selected_ids) >= 30:
                    break
                selected_ids.append(row["id"])
                bounded.append(row)
            selected_by_company[item["id"]] = (latest, bounded)
        draft_counts, source_totals = {}, {}
        if selected_ids:
            marks = ",".join("?" for _ in selected_ids)
            inactive = inactive_source_sql(self.db.dialect, "s")
            for row in conn.execute(
                "SELECT book_id,status,COUNT(*) AS total FROM drafts WHERE book_id IN ("
                + marks
                + ") GROUP BY book_id,status ORDER BY book_id,status",
                selected_ids,
            ):
                draft_counts.setdefault(row["book_id"], {})[row["status"]] = int(row["total"])
            source_totals = {
                row["book_id"]: row
                for row in conn.execute(
                    "SELECT s.book_id,COUNT(*) AS total,COALESCE(SUM(s.amount_cents),0) AS amount,"
                    f"COALESCE(SUM(CASE WHEN NOT ({inactive}) THEN 1 ELSE 0 END),0) AS active_count,"
                    f"COALESCE(SUM(CASE WHEN NOT ({inactive}) AND s.direction='income' THEN s.amount_cents ELSE 0 END),0) AS income_cents,"
                    f"COALESCE(SUM(CASE WHEN NOT ({inactive}) AND s.direction='expense' THEN s.amount_cents ELSE 0 END),0) AS expense_cents "
                    "FROM sources s WHERE s.book_id IN (" + marks + ") GROUP BY s.book_id",
                    selected_ids,
                )
            }
        companies_out = []
        period_acc = {}
        for item in authorized:
            latest, chosen = selected_by_company[item["id"]]
            book_entries = []
            for book in chosen:
                src = source_totals.get(book["id"])
                total_count = int(src["total"]) if src else 0
                gross_cents = int(src["amount"]) if src else 0
                active_count = int(src["active_count"] or 0) if src else 0
                income_cents = int(src["income_cents"] or 0) if src else 0
                expense_cents = int(src["expense_cents"] or 0) if src else 0
                d_counts = draft_counts.get(book["id"], {})
                tax_filing = (
                    tax_filing_projection(
                        conn,
                        {
                            "id": book["id"],
                            "company_id": book["company_id"],
                            "period": book["period"],
                        },
                        book["period"],
                    )
                    if book["period"]
                    else None
                )
                book_entries.append(
                    {
                        "book_id": book["id"],
                        "book_name": book["name"],
                        "period": book["period"],
                        "period_status": book["period_status"],
                        "source_count": total_count,
                        "active_source_count": active_count,
                        "source_gross_total": cents_to_money(gross_cents),
                        "income_total": cents_to_money(income_cents),
                        "expense_total": cents_to_money(expense_cents),
                        "net_cashflow": signed_cents_to_money(income_cents - expense_cents),
                        "draft_counts": d_counts,
                        "tax_filing": tax_filing,
                    }
                )
                acc = period_acc.setdefault(
                    book["period"],
                    {
                        "company_ids": set(),
                        "book_count": 0,
                        "active_source_count": 0,
                        "income_cents": 0,
                        "expense_cents": 0,
                        "draft_counts": {},
                    },
                )
                acc["company_ids"].add(item["id"])
                acc["book_count"] += 1
                acc["active_source_count"] += active_count
                acc["income_cents"] += income_cents
                acc["expense_cents"] += expense_cents
                for status_key, count_val in d_counts.items():
                    acc["draft_counts"][status_key] = (
                        acc["draft_counts"].get(status_key, 0) + count_val
                    )
            companies_out.append(
                {
                    "company_id": item["id"],
                    "company_name": item["name"],
                    "latest_available_period": latest,
                    "missing_target_period": bool(target_period and not book_entries),
                    "books": book_entries,
                }
            )
        period_totals = [
            {
                "period": period,
                "company_count": len(acc["company_ids"]),
                "book_count": acc["book_count"],
                "active_source_count": acc["active_source_count"],
                "income_total": cents_to_money(acc["income_cents"]),
                "expense_total": cents_to_money(acc["expense_cents"]),
                "net_cashflow": signed_cents_to_money(acc["income_cents"] - acc["expense_cents"]),
                "draft_counts": dict(sorted(acc["draft_counts"].items())),
            }
            for period, acc in sorted(period_acc.items(), key=lambda pair: pair[0], reverse=True)
        ]
        return {
            "target_period": target_period,
            "period_mode": "specified" if target_period else "latest_per_company",
            "authorized_company_count": len(authorized),
            "companies": companies_out,
            "period_totals": period_totals,
        }

    def _book_analytics_in_transaction(self, conn, actor, books_map, source_totals, inactive):
        """Load deterministic MoM, counterparty, reviewed-account and unmatched-bank summaries."""
        if not books_map:
            return {}
        book_ids = list(books_map)
        book_count = len(book_ids)
        placeholders = ",".join("?" for _ in book_ids)
        max_exp_cp = max(2, min(5, 10 // book_count))
        max_inc_cp = max(1, min(3, 6 // book_count))
        max_accounts = max(4, min(10, 20 // book_count))
        max_unmatched = max(2, min(5, 10 // book_count))

        # Scope both periods to the same ledger, purpose and authorised legal entity.
        from ..monthly.service import previous_period

        b_scope, b_params = book_read_scope(actor, "b")
        prev_book_for = {}
        for row in conn.execute(
            "SELECT cur.id AS anchor_id,cur.period AS anchor_period,b.id,b.name,b.period "
            "FROM books cur JOIN ledger_periods a ON a.book_id=cur.id AND a.period=cur.period "
            "AND a.company_id=cur.company_id AND a.firm_id=cur.firm_id "
            "JOIN ledger_periods p ON p.ledger_id=a.ledger_id AND p.firm_id=a.firm_id "
            "AND p.company_id=a.company_id AND p.period<cur.period "
            "JOIN books b ON b.id=p.book_id AND b.period=p.period AND b.company_id=p.company_id "
            "AND b.firm_id=p.firm_id AND b.purpose=cur.purpose "
            f"WHERE cur.id IN ({placeholders}) AND {b_scope}",
            [*book_ids, *b_params],
        ):
            if row["period"] == previous_period(row["anchor_period"]):
                prev_book_for[row["anchor_id"]] = row
        prev_ids = {row["id"] for row in prev_book_for.values()}
        prev_totals = {}
        if prev_ids:
            p_list = sorted(prev_ids)
            p_marks = ",".join("?" for _ in p_list)
            prev_totals = {
                row["book_id"]: row
                for row in conn.execute(
                    "SELECT s.book_id,"
                    f"COALESCE(SUM(CASE WHEN NOT ({inactive}) THEN 1 ELSE 0 END),0) AS active_count,"
                    f"COALESCE(SUM(CASE WHEN NOT ({inactive}) AND s.direction='income' THEN s.amount_cents ELSE 0 END),0) AS income_cents,"
                    f"COALESCE(SUM(CASE WHEN NOT ({inactive}) AND s.direction='expense' THEN s.amount_cents ELSE 0 END),0) AS expense_cents "
                    f"FROM sources s WHERE s.book_id IN ({p_marks}) GROUP BY s.book_id",
                    p_list,
                )
            }

        # 2. 对方单位维度聚合（按收支方向取前 N 大）
        cp_exp, cp_inc = {}, {}
        for row in conn.execute(
            "SELECT s.book_id,s.direction,s.counterparty,COUNT(*) AS tx_count,"
            "COALESCE(SUM(s.amount_cents),0) AS total_cents "
            f"FROM sources s WHERE s.book_id IN ({placeholders}) AND NOT ({inactive}) "
            "AND trim(COALESCE(s.counterparty,''))<>'' "
            "GROUP BY s.book_id,s.direction,s.counterparty "
            "ORDER BY s.book_id,total_cents DESC,tx_count DESC,s.counterparty",
            book_ids,
        ):
            is_income = row["direction"] == "income"
            target = cp_inc if is_income else cp_exp
            limit = max_inc_cp if is_income else max_exp_cp
            bucket = target.setdefault(row["book_id"], [])
            if len(bucket) >= limit:
                continue
            bucket.append(
                {
                    "counterparty": (row["counterparty"] or "")[:40],
                    "direction": row["direction"],
                    "tx_count": int(row["tx_count"] or 0),
                    "total_amount": cents_to_money(int(row["total_cents"] or 0)),
                }
            )

        # 3. 已复核及已导出凭证的一级科目汇总
        accounts_by_book = {}
        for row in conn.execute(
            "SELECT dl.book_id,dl.account_code,COALESCE(a.name,dl.account_code) AS account_name,"
            "COUNT(DISTINCT dl.draft_id) AS draft_count,"
            "COALESCE(SUM(dl.debit_cents),0) AS debit_cents,"
            "COALESCE(SUM(dl.credit_cents),0) AS credit_cents "
            "FROM draft_lines dl "
            "JOIN drafts d ON d.id=dl.draft_id AND d.book_id=dl.book_id "
            "JOIN sources s ON s.id=d.source_id AND s.book_id=d.book_id "
            "LEFT JOIN accounts a ON a.book_id=dl.book_id AND a.code=dl.account_code "
            f"WHERE dl.book_id IN ({placeholders}) AND d.status IN ('approved','exported') "
            f"AND NOT ({inactive}) "
            "GROUP BY dl.book_id,dl.account_code,a.name "
            "ORDER BY dl.book_id,(COALESCE(SUM(dl.debit_cents),0)+COALESCE(SUM(dl.credit_cents),0)) DESC,dl.account_code",
            book_ids,
        ):
            bucket = accounts_by_book.setdefault(row["book_id"], [])
            if len(bucket) >= max_accounts:
                continue
            debit_cents = int(row["debit_cents"] or 0)
            credit_cents = int(row["credit_cents"] or 0)
            bucket.append(
                {
                    "account_code": row["account_code"],
                    "account_name": (row["account_name"] or row["account_code"])[:40],
                    "draft_count": int(row["draft_count"] or 0),
                    "debit_total": cents_to_money(debit_cents),
                    "credit_total": cents_to_money(credit_cents),
                    "net_amount": signed_cents_to_money(debit_cents - credit_cents),
                }
            )

        # 4. 银企未匹配挂账摘要（复用月结官方口径：有效银行流水、未关联 ai_bank_links、凭证未导出）
        unmatched_by_book = {}
        for row in conn.execute(
            "SELECT s.book_id,s.id,s.date,s.direction,s.amount_cents,s.description,s.counterparty,"
            "s.evidence_ref,COALESCE(d.status,'none') AS draft_status,d.id AS draft_id "
            "FROM sources s LEFT JOIN drafts d ON d.source_id=s.id AND d.book_id=s.book_id "
            f"WHERE s.book_id IN ({placeholders}) AND s.source_kind='bank' AND NOT ({inactive}) "
            "AND NOT EXISTS(SELECT 1 FROM ai_bank_links l WHERE l.bank_source_id=s.id AND l.book_id=s.book_id) "
            "AND COALESCE(d.status,'none')<>'exported' "
            "ORDER BY s.book_id,s.amount_cents DESC,s.date DESC,s.id",
            book_ids,
        ):
            acc = unmatched_by_book.setdefault(
                row["book_id"],
                {"count": 0, "income_cents": 0, "expense_cents": 0, "items": []},
            )
            amt = int(row["amount_cents"] or 0)
            acc["count"] += 1
            if row["direction"] == "income":
                acc["income_cents"] += amt
            else:
                acc["expense_cents"] += amt
            if len(acc["items"]) < max_unmatched:
                acc["items"].append(
                    {
                        "date": row["date"],
                        "direction": row["direction"],
                        "amount": cents_to_money(amt),
                        "description": (row["description"] or "")[:60],
                        "counterparty": (row["counterparty"] or "")[:40],
                        "draft_status": row["draft_status"],
                        "draft_id": row["draft_id"],
                    }
                )

        result = {}
        for bid in book_ids:
            cur_src = source_totals.get(bid, {"income_cents": 0, "expense_cents": 0})
            cur_inc = int(cur_src["income_cents"] or 0)
            cur_exp = int(cur_src["expense_cents"] or 0)
            cur_net = cur_inc - cur_exp
            prev_payload = None
            if (
                bid in prev_book_for
                and bid in source_totals
                and cur_src["active_count"]
                and prev_book_for[bid]["id"] in prev_totals
                and prev_totals[prev_book_for[bid]["id"]]["active_count"]
            ):
                prev_meta = prev_book_for[bid]
                p_src = prev_totals[prev_meta["id"]]
                p_active = int(p_src["active_count"] or 0)
                p_inc = int(p_src["income_cents"] or 0)
                p_exp = int(p_src["expense_cents"] or 0)
                p_net = p_inc - p_exp
                prev_payload = {
                    "book_id": prev_meta["id"],
                    "book_name": prev_meta["name"],
                    "period": prev_meta["period"],
                    "active_source_count": p_active,
                    "income_total": cents_to_money(p_inc),
                    "expense_total": cents_to_money(p_exp),
                    "net_cashflow": signed_cents_to_money(p_net),
                    "income_change": signed_cents_to_money(cur_inc - p_inc),
                    "expense_change": signed_cents_to_money(cur_exp - p_exp),
                    "net_cashflow_change": signed_cents_to_money(cur_net - p_net),
                    "income_change_pct": _format_pct_change(cur_inc - p_inc, p_inc),
                    "expense_change_pct": _format_pct_change(cur_exp - p_exp, p_exp),
                    "net_cashflow_change_pct": _format_pct_change(cur_net - p_net, p_net),
                }
            um = unmatched_by_book.get(bid)
            unmatched_payload = {
                "unmatched_count": um["count"] if um else 0,
                "unmatched_income_total": cents_to_money(um["income_cents"] if um else 0),
                "unmatched_expense_total": cents_to_money(um["expense_cents"] if um else 0),
                "unmatched_total": cents_to_money(
                    (um["income_cents"] + um["expense_cents"]) if um else 0
                ),
                "top_items": um["items"] if um else [],
            }
            result[bid] = {
                "previous_period": prev_payload,
                **(
                    {"comparison_note": "不可比：缺少同账套相邻月份可核对的收支资料，不按零计算"}
                    if prev_payload is None
                    else {}
                ),
                "top_counterparties": cp_exp.get(bid, []) + cp_inc.get(bid, []),
                "account_summary": {
                    "scope": "approved_and_exported_only",
                    "accounts": accounts_by_book.get(bid, []),
                },
                "unmatched_bank_summary": unmatched_payload,
            }
        return result

    def _focused_company_snapshot(
        self,
        conn,
        actor,
        current_company_id,
        question_text,
        *,
        target_period=None,
        group_overview_data=None,
    ):
        """Resolve an explicitly mentioned or group-followup authorized company safely."""
        text = (question_text or "").strip()
        if not text:
            return None
        rows = conn.execute(
            "SELECT DISTINCT c.id,c.name FROM companies c "
            "JOIN firm_clients fc ON fc.company_id=c.id "
            "WHERE fc.firm_id=? AND fc.status='active' ORDER BY c.name,c.id LIMIT 30",
            (actor.firm_id,),
        ).fetchall()
        matched_company = None
        best_len = 0
        for row in rows:
            if row["id"] == current_company_id:
                continue
            keys = _company_mention_keys(row["name"])
            hit = max((len(k) for k in keys if k.lower() in text.lower()), default=0)
            if hit <= best_len:
                continue
            try:
                self.access.company(conn, actor, row["id"])
            except AccountingError as denied:
                if denied.status in {403, 404}:
                    continue
                raise
            matched_company = {"id": row["id"], "name": row["name"]}
            best_len = hit

        # 若未直接点名具体公司名，但在集团追问语境下指向“排名第一/最高/最低的那家”，从当前已授权集团概览中确定性锁定目标企业
        if matched_company is None and isinstance(group_overview_data, dict):
            want_high = any(
                k in text
                for k in (
                    "第一名",
                    "排第一",
                    "排名第一",
                    "最高的",
                    "最高的那家",
                    "表现最好",
                    "首位",
                )
            )
            want_low = any(
                k in text
                for k in ("最后一名", "排最后", "最低的", "最低的那家", "表现最差", "垫底")
            )
            if want_high or want_low:
                metric_key = (
                    "income_total"
                    if "收入" in text
                    else "expense_total"
                    if "支出" in text
                    else "net_cashflow"
                )
                scored = []
                for comp in group_overview_data.get("companies") or []:
                    comp_books = comp.get("books") or []
                    if not comp_books:
                        continue
                    total_val = sum(
                        (Decimal(str(bk.get(metric_key) or "0")) for bk in comp_books), Decimal("0")
                    )
                    scored.append((total_val, comp["company_id"], comp["company_name"]))
                if scored:
                    scored.sort(key=lambda item: (item[0], item[1]), reverse=want_high)
                    chosen_id, chosen_name = scored[0][1], scored[0][2]
                    if chosen_id != current_company_id:
                        try:
                            self.access.company(conn, actor, chosen_id)
                            matched_company = {"id": chosen_id, "name": chosen_name}
                        except AccountingError as denied:
                            if denied.status not in {403, 404}:
                                raise

        if not matched_company:
            return None

        b_scope, b_params = book_read_scope(actor, "b")
        book_rows = conn.execute(
            "SELECT b.*,p.status AS period_status FROM books b "
            "JOIN periods p ON p.book_id=b.id AND p.period=b.period "
            f"WHERE b.company_id=? AND {b_scope} ORDER BY b.period DESC,b.id",
            [matched_company["id"], *b_params],
        ).fetchall()
        latest = book_rows[0]["period"] if book_rows else None
        if target_period:
            chosen_rows = [row for row in book_rows if row["period"] == target_period][:2]
        elif latest:
            chosen_rows = [row for row in book_rows if row["period"] == latest][:2]
        else:
            chosen_rows = []
        if not chosen_rows:
            return {
                "company_id": matched_company["id"],
                "company_name": matched_company["name"],
                "target_period": target_period,
                "latest_available_period": latest,
                "missing_target_period": bool(target_period),
                "books": [],
            }

        chosen_map = {row["id"]: row for row in chosen_rows}
        chosen_ids = list(chosen_map)
        marks = ",".join("?" for _ in chosen_ids)
        inactive = inactive_source_sql(self.db.dialect, "s")
        draft_counts = {}
        for row in conn.execute(
            f"SELECT book_id,status,COUNT(*) AS total FROM drafts WHERE book_id IN ({marks}) "
            "GROUP BY book_id,status ORDER BY book_id,status",
            chosen_ids,
        ):
            draft_counts.setdefault(row["book_id"], {})[row["status"]] = int(row["total"])
        source_totals = {
            row["book_id"]: row
            for row in conn.execute(
                "SELECT s.book_id,COUNT(*) AS total,COALESCE(SUM(s.amount_cents),0) AS amount,"
                f"COALESCE(SUM(CASE WHEN NOT ({inactive}) THEN 1 ELSE 0 END),0) AS active_count,"
                f"COALESCE(SUM(CASE WHEN NOT ({inactive}) AND s.direction='income' THEN s.amount_cents ELSE 0 END),0) AS income_cents,"
                f"COALESCE(SUM(CASE WHEN NOT ({inactive}) AND s.direction='expense' THEN s.amount_cents ELSE 0 END),0) AS expense_cents "
                f"FROM sources s WHERE s.book_id IN ({marks}) GROUP BY s.book_id",
                chosen_ids,
            )
        }
        pending_by_book, top_income_by_book, top_expense_by_book = {}, {}, {}
        for row in conn.execute(
            "SELECT d.book_id,d.id AS draft_id,d.description AS draft_description,d.explanation,"
            "s.date,s.direction,s.amount_cents,s.description AS source_description,s.counterparty,s.evidence_ref "
            "FROM drafts d JOIN sources s ON s.id=d.source_id AND s.book_id=d.book_id "
            f"WHERE d.book_id IN ({marks}) AND d.status='draft' AND NOT ({inactive}) "
            "ORDER BY d.book_id,s.amount_cents DESC,s.date DESC,d.id",
            chosen_ids,
        ):
            bucket = pending_by_book.setdefault(row["book_id"], [])
            if len(bucket) >= 8:
                continue
            bucket.append(
                {
                    "draft_id": row["draft_id"],
                    "date": row["date"],
                    "direction": row["direction"],
                    "amount": cents_to_money(int(row["amount_cents"])),
                    "description": (row["draft_description"] or row["source_description"] or "")[
                        :60
                    ],
                    "counterparty": (row["counterparty"] or "")[:40],
                    "evidence_ref": (row["evidence_ref"] or "")[:40],
                    "explanation": (row["explanation"] or "")[:80],
                }
            )
        for row in conn.execute(
            "SELECT s.book_id,s.id,s.date,s.direction,s.amount_cents,s.description,s.counterparty,s.evidence_ref,"
            "COALESCE(d.status,'none') AS draft_status "
            "FROM sources s LEFT JOIN drafts d ON d.source_id=s.id AND d.book_id=s.book_id "
            f"WHERE s.book_id IN ({marks}) AND NOT ({inactive}) "
            "ORDER BY s.book_id,s.amount_cents DESC,s.date DESC,s.id",
            chosen_ids,
        ):
            is_income = row["direction"] == "income"
            target = top_income_by_book if is_income else top_expense_by_book
            limit = 4 if is_income else 6
            bucket = target.setdefault(row["book_id"], [])
            if len(bucket) >= limit:
                continue
            bucket.append(
                {
                    "date": row["date"],
                    "direction": row["direction"],
                    "amount": cents_to_money(int(row["amount_cents"])),
                    "description": (row["description"] or "")[:60],
                    "counterparty": (row["counterparty"] or "")[:40],
                    "draft_status": row["draft_status"],
                    "evidence_ref": (row["evidence_ref"] or "")[:40],
                }
            )
        analytics_by_book = self._book_analytics_in_transaction(
            conn, actor, chosen_map, source_totals, inactive
        )
        books_out = []
        for bid in chosen_ids:
            bk = chosen_map[bid]
            src = source_totals.get(
                bid,
                {"total": 0, "amount": 0, "active_count": 0, "income_cents": 0, "expense_cents": 0},
            )
            inc = int(src["income_cents"] or 0)
            exp = int(src["expense_cents"] or 0)
            tax_filing = (
                tax_filing_projection(
                    conn,
                    {"id": bid, "company_id": bk["company_id"], "period": bk["period"]},
                    bk["period"],
                )
                if bk["period"]
                else None
            )
            books_out.append(
                {
                    "id": bid,
                    "name": bk["name"],
                    "period": bk["period"],
                    "period_status": bk["period_status"],
                    "draft_counts": draft_counts.get(bid, {}),
                    "source_count": int(src["total"]),
                    "active_source_count": int(src["active_count"] or 0),
                    "source_gross_total": cents_to_money(int(src["amount"])),
                    "income_total": cents_to_money(inc),
                    "expense_total": cents_to_money(exp),
                    "net_cashflow": signed_cents_to_money(inc - exp),
                    "pending_drafts": pending_by_book.get(bid, []),
                    "top_sources": top_expense_by_book.get(bid, [])
                    + top_income_by_book.get(bid, []),
                    "tax_filing": tax_filing,
                    **analytics_by_book.get(bid, {}),
                }
            )
        return {
            "company_id": matched_company["id"],
            "company_name": matched_company["name"],
            "target_period": target_period,
            "latest_available_period": latest,
            "missing_target_period": False,
            "books": books_out,
        }

    def snapshot_in_transaction(
        self,
        conn,
        actor,
        conversation,
        *,
        delivery_task=False,
        company_directory=False,
        financial_details=False,
        group_overview=False,
        question_period=None,
        question_text="",
    ):
        company, books, events, draft_row = self._check_refs(conn, actor, conversation)
        context = {
            "company_id": company["id"],
            "company_name": company["name"],
            "scope_version": 1,
            "books": [],
            "events": [],
            "draft": None,
            "evidence": [],
            "notice": "资料是当前已保存事实的摘要，附带状态和版本。未提供的数据不得推断，金额计算由后台确定性程序完成。",
        }
        basis = {"books": [], "events": [], "draft": None}
        draft_counts, source_totals = {}, {}
        pending_by_book, pending_truncated = {}, set()
        top_income_by_book, top_expense_by_book, top_truncated = {}, {}, set()
        analytics_by_book = {}
        attachments_by_event, runs_by_event = {}, {}
        if events:
            marks = ",".join("?" for _ in events)
            for row in conn.execute(
                "SELECT event_id,id,filename,media_type,sha256,size_bytes,created_at,created_by "
                "FROM business_attachments WHERE event_id IN ("
                + marks
                + ") ORDER BY created_at,id",
                list(events),
            ):
                attachment = dict(row)
                event_id = attachment.pop("event_id")
                attachments_by_event.setdefault(event_id, []).append(attachment)
            if self.intelligence:
                for row in conn.execute(
                    "SELECT r.* FROM ai_runs r WHERE r.event_id IN (" + marks + ") "
                    "AND r.kind='ocr' AND NOT EXISTS(SELECT 1 FROM ai_runs newer "
                    "WHERE newer.event_id=r.event_id AND newer.kind='ocr' "
                    "AND newer.attachment_id=r.attachment_id AND (newer.created_at>r.created_at "
                    "OR (newer.created_at=r.created_at AND newer.id>r.id))) ORDER BY r.event_id,r.attachment_id",
                    list(events),
                ):
                    runs_by_event.setdefault(row["event_id"], {})[row["attachment_id"]] = row
        if books:
            placeholders = ",".join("?" for _ in books)
            inactive = inactive_source_sql(self.db.dialect, "s")
            for row in conn.execute(
                "SELECT book_id,status,COUNT(*) AS total FROM drafts WHERE book_id IN ("
                + placeholders
                + ") GROUP BY book_id,status ORDER BY book_id,status",
                list(books),
            ):
                draft_counts.setdefault(row["book_id"], {})[row["status"]] = row["total"]
            source_totals = {
                row["book_id"]: row
                for row in conn.execute(
                    "SELECT s.book_id,COUNT(*) AS total,COALESCE(SUM(s.amount_cents),0) AS amount,"
                    f"COALESCE(SUM(CASE WHEN NOT ({inactive}) THEN 1 ELSE 0 END),0) AS active_count,"
                    f"COALESCE(SUM(CASE WHEN NOT ({inactive}) AND s.direction='income' THEN s.amount_cents ELSE 0 END),0) AS income_cents,"
                    f"COALESCE(SUM(CASE WHEN NOT ({inactive}) AND s.direction='expense' THEN s.amount_cents ELSE 0 END),0) AS expense_cents "
                    "FROM sources s WHERE s.book_id IN (" + placeholders + ") GROUP BY s.book_id",
                    list(books),
                )
            }
            if financial_details:
                book_count = len(books)
                per_book_pending = max(3, min(10, 20 // book_count))
                per_book_top_income = max(2, min(5, 10 // book_count))
                per_book_top_expense = max(3, min(8, 16 // book_count))
                for row in conn.execute(
                    "SELECT d.book_id,d.id AS draft_id,d.description AS draft_description,d.explanation,"
                    "s.date,s.direction,s.amount_cents,s.description AS source_description,s.counterparty,s.evidence_ref "
                    "FROM drafts d JOIN sources s ON s.id=d.source_id AND s.book_id=d.book_id "
                    f"WHERE d.book_id IN ({placeholders}) AND d.status='draft' AND NOT ({inactive}) "
                    "ORDER BY d.book_id,s.amount_cents DESC,s.date DESC,d.id",
                    list(books),
                ):
                    bucket = pending_by_book.setdefault(row["book_id"], [])
                    if len(bucket) >= per_book_pending:
                        pending_truncated.add(row["book_id"])
                        continue
                    bucket.append(
                        {
                            "draft_id": row["draft_id"],
                            "date": row["date"],
                            "direction": row["direction"],
                            "amount": cents_to_money(int(row["amount_cents"])),
                            "description": (
                                row["draft_description"] or row["source_description"] or ""
                            )[:60],
                            "counterparty": (row["counterparty"] or "")[:40],
                            "evidence_ref": (row["evidence_ref"] or "")[:40],
                            "explanation": (row["explanation"] or "")[:80],
                        }
                    )
                for row in conn.execute(
                    "SELECT s.book_id,s.id,s.date,s.direction,s.amount_cents,s.description,s.counterparty,s.evidence_ref,"
                    "COALESCE(d.status,'none') AS draft_status "
                    "FROM sources s LEFT JOIN drafts d ON d.source_id=s.id AND d.book_id=s.book_id "
                    f"WHERE s.book_id IN ({placeholders}) AND NOT ({inactive}) "
                    "ORDER BY s.book_id,s.amount_cents DESC,s.date DESC,s.id",
                    list(books),
                ):
                    is_income = row["direction"] == "income"
                    target = top_income_by_book if is_income else top_expense_by_book
                    limit = per_book_top_income if is_income else per_book_top_expense
                    bucket = target.setdefault(row["book_id"], [])
                    if len(bucket) >= limit:
                        top_truncated.add(row["book_id"])
                        continue
                    bucket.append(
                        {
                            "date": row["date"],
                            "direction": row["direction"],
                            "amount": cents_to_money(int(row["amount_cents"])),
                            "description": (row["description"] or "")[:60],
                            "counterparty": (row["counterparty"] or "")[:40],
                            "draft_status": row["draft_status"],
                            "evidence_ref": (row["evidence_ref"] or "")[:40],
                        }
                    )
                analytics_by_book = self._book_analytics_in_transaction(
                    conn, actor, books, source_totals, inactive
                )
        for book_id in conversation["book_ids"]:
            book = books[book_id]
            sources = source_totals.get(
                book_id,
                {"total": 0, "amount": 0, "active_count": 0, "income_cents": 0, "expense_cents": 0},
            )
            active_count = int(sources["active_count"] or 0)
            income_cents = int(sources["income_cents"] or 0)
            expense_cents = int(sources["expense_cents"] or 0)
            item = {
                "id": book_id,
                "name": book["name"],
                "period": book["period"],
                "period_status": book["period_status"],
                "draft_counts": draft_counts.get(book_id, {}),
                "source_count": sources["total"],
                "source_gross_total": cents_to_money(sources["amount"]),
                "active_source_count": active_count,
                "income_total": cents_to_money(income_cents),
                "expense_total": cents_to_money(expense_cents),
                "net_cashflow": signed_cents_to_money(income_cents - expense_cents),
            }
            if financial_details:
                item["pending_drafts"] = pending_by_book.get(book_id, [])
                item["pending_drafts_truncated"] = book_id in pending_truncated
                item["top_sources"] = top_expense_by_book.get(book_id, []) + top_income_by_book.get(
                    book_id, []
                )
                item["top_sources_truncated"] = book_id in top_truncated
                item.update(analytics_by_book.get(book_id, {}))
            context["books"].append(item)
            basis["books"].append(item)
            context["evidence"].append(
                {
                    "id": "book:" + book_id,
                    "kind": "book",
                    "label": book["name"] + " · " + book["period"],
                    "detail": (
                        f"当前账套已入库有效流水 {active_count} 条（收入 {item['income_total']} 元，"
                        f"支出 {item['expense_total']} 元，净结余 {item['net_cashflow']} 元）；"
                        "未结账期间不代表审计利润，仍须会计复核。"
                    ),
                    "book_id": book_id,
                }
            )
        for event_id in conversation["event_ids"]:
            event = events[event_id]
            payload = json.loads(event["payload"])
            item = {
                "id": event_id,
                "status": event["status"],
                "version": event["version"],
                "fact_version": event["fact_version"],
                "amount": cents_to_money(money_to_cents(payload["amount"])),
                "description": payload.get("description", ""),
                "occurred_on": payload.get("occurred_on", payload.get("date")),
                "counterparty": payload.get("counterparty", ""),
                "template_code": event["template_id"],
            }
            context["events"].append(item)
            evidence_id = f"event:{event_id}:v{event['fact_version']}"
            context["evidence"].append(
                {
                    "id": evidence_id,
                    "kind": "event",
                    "label": item["description"] or "业务事项",
                    "detail": f"当前保存金额 {item['amount']} 元；流程状态 {event['status']}",
                    "event_id": event_id,
                }
            )
            from app.intelligence.current_evidence import superseded_ids

            superseded = superseded_ids(self.db, conn, event)
            attachments = [
                r for r in attachments_by_event.get(event_id, []) if r["id"] not in superseded
            ]
            # Only identifiers and hashes of current files, never full raw text,
            # paths, bytes, employee bank details or unrelated event histories.
            for attachment in attachments[:20]:
                context["evidence"].append(
                    {
                        "id": "attachment:" + attachment["id"],
                        "kind": "attachment",
                        "label": attachment["filename"],
                        "detail": "当前上传原件，模型没有收到文件内容；须经授权识别后核验。",
                        "event_id": event_id,
                        "attachment_id": attachment["id"],
                    }
                )
            assessment_fingerprint = None
            if self.intelligence:
                latest = {
                    key: row
                    for key, row in runs_by_event.get(event_id, {}).items()
                    if key not in superseded
                }
                documents = []
                for attachment in attachments[:20]:
                    run = latest.get(attachment["id"])
                    if not run or run["status"] != "succeeded" or not run["result_json"]:
                        continue
                    for index, document in enumerate(json.loads(run["result_json"])["documents"]):
                        # Extracted labels and exact money strings are evidence,
                        # not verified tax eligibility or approved accounting.
                        documents.append(
                            {
                                "attachment_id": attachment["id"],
                                "extraction_id": run["id"],
                                "document_index": index,
                                **{
                                    key: document.get(key)
                                    for key in (
                                        "document_type",
                                        "invoice_number",
                                        "issued_on",
                                        "seller_name",
                                        "buyer_name",
                                        "gross_amount",
                                        "net_amount",
                                        "tax_amount",
                                        "currency",
                                    )
                                },
                            }
                        )
                item["documents"] = documents[:20]
                item["documents_truncated"] = len(documents) > 20 or len(attachments) > 20
                assessment = self.intelligence._assessment(
                    conn, actor, event, persist=False, latest=latest, attachments=attachments
                )
                assessment_fingerprint = assessment["fingerprint"]
                item["checks"] = [
                    {
                        "code": finding["code"],
                        "severity": finding["severity"],
                        "message": finding["payload"].get("message", "当前资料仍需人工核对"),
                        "resolved": bool(finding.get("resolved", False)),
                    }
                    for finding in assessment["findings"]
                    if finding["severity"] == "blocking"
                ][:30]
                by_attachment = {row["attachment_id"]: row for row in documents}
                for evidence in context["evidence"]:
                    if (
                        evidence.get("event_id") == event_id
                        and evidence.get("attachment_id") in by_attachment
                    ):
                        row = by_attachment[evidence["attachment_id"]]
                        evidence["detail"] = (
                            "已保存的 OCR 结构摘要（需人工核验）：价税合计 "
                            + str(row["gross_amount"])
                            + " 元，税额 "
                            + str(row["tax_amount"])
                            + " 元；未发送原件或识别全文。"
                        )
            basis["events"].append(
                {
                    "id": event_id,
                    "payload": payload,
                    "status": event["status"],
                    "version": event["version"],
                    "fact_version": event["fact_version"],
                    "attachments": [{"id": a["id"], "sha256": a["sha256"]} for a in attachments],
                    "assessment": assessment_fingerprint,
                }
            )
        if conversation["draft_id"]:
            book_id, draft_id = conversation["book_ids"][0], conversation["draft_id"]
            draft = self.accounting._draft_json(conn, draft_row, actor)
            context["draft"] = {
                key: draft[key]
                for key in (
                    "id",
                    "description",
                    "status",
                    "version",
                    "explanation",
                    "issues",
                    "lines",
                    "source_amount",
                )
            }
            context["evidence"].append(
                {
                    "id": f"draft:{draft_id}:v{draft['version']}",
                    "kind": "draft",
                    "label": "当前凭证分录",
                    "detail": draft["explanation"] or "未保存生成依据",
                    "book_id": book_id,
                    "draft_id": draft_id,
                }
            )
            basis["draft"] = context["draft"]
        if delivery_task:
            from .delivery_context import project_delivery

            context["delivery_task"] = project_delivery(self.db, conn, actor, context)
            basis["delivery_task"] = context["delivery_task"]
            from .delivery_details import delivery_target

            target = delivery_target(context["delivery_task"])
            if target:
                for evidence in context["evidence"]:
                    if evidence["id"] == "book:" + target["book_id"]:
                        evidence["delivery_target"] = target
                        evidence["label"] = "查看本月对账与月结"
                        evidence["detail"] = (
                            "打开本月当前资料；历史诊断需重新核对，不执行复核、记账或导出"
                        )
        if company_directory:
            rows = conn.execute(
                "SELECT DISTINCT c.id,c.name,c.tax_id FROM companies c "
                "JOIN firm_clients fc ON fc.company_id=c.id "
                "WHERE fc.firm_id=? AND fc.status='active' ORDER BY c.name,c.id LIMIT 60",
                (actor.firm_id,),
            ).fetchall()
            authorized = []
            for row in rows:
                try:
                    self.access.company(conn, actor, row["id"])
                except AccountingError as denied:
                    if denied.status in {403, 404}:
                        continue
                    raise
                authorized.append(
                    {
                        "id": row["id"],
                        "name": row["name"],
                        "tax_id": row["tax_id"] or "",
                    }
                )
            context["authorized_companies"] = authorized
            basis["authorized_companies"] = authorized
        if group_overview:
            overview = self._group_overview_snapshot(conn, actor, target_period=question_period)
            context["group_overview"] = overview
            basis["group_overview"] = overview
        if question_text:
            focused = self._focused_company_snapshot(
                conn,
                actor,
                company["id"],
                question_text,
                target_period=question_period or extract_question_period(question_text),
                group_overview_data=context.get("group_overview"),
            )
            if focused is not None:
                context["focused_company"] = focused
                basis["focused_company"] = focused
        context["input_fingerprint"] = (
            conn.execute(
                "SELECT accounting.assistant_input_basis(?)", (conversation["id"],)
            ).fetchone()[0]
            if self.db.is_postgres
            else fingerprint(basis)
        )
        if len(encode(context).encode()) > 65536:
            raise AccountingError("资料摘要超出单次对话上限，请减少事项范围", 422)
        return context

    def detail(self, actor, conversation_id):
        with self.db.transaction(actor=actor) as conn:
            conversation = self._conversation(conn, actor, conversation_id)
            return self._detail_in_transaction(conn, actor, conversation)

    def _detail_in_transaction(self, conn, actor, conversation):
        conversation_id = conversation["id"]
        context = self.snapshot_in_transaction(AssistantSnapshotReads(conn), actor, conversation)
        turns = conn.execute(
            "SELECT "
            + TURN_PUBLIC
            + " FROM assistant_turns WHERE conversation_id=? ORDER BY created_at DESC,id LIMIT 20",
            (conversation_id,),
        ).fetchall()
        return {
            "conversation": conversation,
            "context": context,
            "turns": [self._turn_json(r) for r in turns],
            **self._availability(conn, actor, conversation["company_id"]),
        }

    @staticmethod
    def _turn_json(row, execution=None):
        from app.execution.records import execution_record

        execution = execution if execution is not None else execution_record("chat", dict(row))
        data = {
            key: row[key]
            for key in (
                "id",
                "conversation_id",
                "question",
                "status",
                "provider",
                "model",
                "expected_scope_version",
                "input_fingerprint",
                "sent_at",
                "error_code",
                "error_detail",
                "created_at",
                "updated_at",
                "finished_at",
            )
        }
        data["reply"] = json.loads(row["reply_json"]) if row["reply_json"] else None
        data["mode"] = "model" if data["reply"] else None
        # Completion codes retain fact validation without changing the legacy
        # error contract of a successful three-field reply. Failure text is a
        # server-owned projection, never an arbitrary persisted supplier string.
        failure = execution["failure"]
        data["error_code"] = failure["code"] if failure else ""
        data["error_detail"] = failure["message"] if failure else ""
        data["execution"] = execution
        data["events_available"] = True
        snapshot_raw = row["snapshot_json"] if "snapshot_json" in row.keys() else None
        if snapshot_raw:
            try:
                data["scope_tags"] = _build_scope_tags(json.loads(snapshot_raw))
            except (TypeError, ValueError):
                data["scope_tags"] = []
        else:
            data["scope_tags"] = []
        return data

    def _history(self, conn, conversation_id, exclude_turn_id=None):
        rows = conn.execute(
            "SELECT role,content_json FROM assistant_messages WHERE conversation_id=? AND (CAST(? AS TEXT) IS NULL OR turn_id<>?) ORDER BY created_at DESC,id DESC LIMIT 12",
            (conversation_id, exclude_turn_id, exclude_turn_id),
        ).fetchall()
        history = [
            {"role": r["role"], "content": json.loads(r["content_json"])} for r in reversed(rows)
        ]
        # PostgreSQL's JSONB text includes separator spaces. Use the same
        # conservative size when trimming, so native history proof agrees.
        while (
            history
            and len(json.dumps(history, ensure_ascii=False, sort_keys=True).encode()) > 49152
        ):
            history.pop(0)
        return history

    def messages(self, actor, conversation_id, limit=50, offset=0):
        page_bounds(limit, offset)
        with self.db.transaction(actor=actor) as conn:
            self._conversation(conn, actor, conversation_id)
            return self._messages_in_transaction(conn, conversation_id, limit, offset)

    def _messages_in_transaction(self, conn, conversation_id, limit, offset):
        total = conn.execute(
            "SELECT COUNT(*) FROM assistant_messages WHERE conversation_id=?",
            (conversation_id,),
        ).fetchone()[0]
        rows = conn.execute(
            "SELECT m.id,m.turn_id,m.role,m.content_json,m.created_at,t.input_fingerprint,t.snapshot_json FROM assistant_messages m JOIN assistant_turns t ON t.id=m.turn_id AND t.conversation_id=m.conversation_id WHERE m.conversation_id=? ORDER BY m.created_at DESC,m.id DESC LIMIT ? OFFSET ?",
            (conversation_id, limit, offset),
        ).fetchall()
        messages = []
        for r in reversed(rows):
            content = json.loads(r["content_json"])
            snapshot = json.loads(r["snapshot_json"]) if r["snapshot_json"] else {}
            references = set(content.get("citation_ids", []))
            citations = [item for item in snapshot.get("evidence", []) if item["id"] in references]
            extra = {"content": content, "citations": citations}
            if r["role"] == "assistant":
                extra["quick_links"] = _build_quick_links(snapshot, content)
                extra["scope_tags"] = _build_scope_tags(snapshot)
            messages.append(
                {
                    key: r[key]
                    for key in ("id", "turn_id", "role", "created_at", "input_fingerprint")
                }
                | extra
            )
        return {
            "messages": messages,
            "pagination": self._pagination(total, limit, offset, len(rows)),
        }

    def workspace(
        self,
        actor,
        conversation_id,
        actions,
        *,
        message_limit=100,
        message_offset=0,
        action_limit=20,
        action_offset=0,
    ):
        """One live authorization and read snapshot for the visible conversation.

        The authorized conversation is request-local. It is never retained on
        the service or reused after this transaction, a write, or a scope change.
        Existing individual endpoints continue to authorize independently.
        """
        page_bounds(message_limit, message_offset)
        actions.validate_page(action_limit, action_offset)
        with self.db.transaction(actor=actor) as conn:
            conversation = self._conversation(conn, actor, conversation_id)
            return {
                "detail": self._detail_in_transaction(conn, actor, conversation),
                "messages": self._messages_in_transaction(
                    conn, conversation_id, message_limit, message_offset
                ),
                "actions": actions.list_in_transaction(
                    conn, actor, conversation, action_limit, action_offset
                ),
            }

    def progress(self, actor, conversation_id, *, action_offset=0):
        """A private change cursor, never an accounting input fingerprint.

        Each poll reauthorizes every conversation reference. No OCR documents,
        questions, answers, storage paths or lease/worker data are returned.
        The client reads the full workspace after a change and periodically for
        unrelated facts; enqueue and task confirmation always revalidate facts.
        """
        page_bounds(20, action_offset)
        if action_offset > 100000:
            raise AccountingError("操作历史分页范围无效", 422)
        with self.db.transaction(actor=actor) as conn:
            conversation = self._conversation(conn, actor, conversation_id)
            turns = [
                dict(row)
                for row in conn.execute(
                    "SELECT id,status,updated_at FROM assistant_turns WHERE conversation_id=? "
                    "ORDER BY created_at DESC,id LIMIT 20",
                    (conversation_id,),
                )
            ]
            messages = dict(
                conn.execute(
                    "SELECT COUNT(*) AS total,MAX(created_at) AS newest,MAX(id) AS newest_id "
                    "FROM assistant_messages WHERE conversation_id=?",
                    (conversation_id,),
                ).fetchone()
            )
            rows = conn.execute(
                "SELECT p.id,p.kind,p.expires_at,r.result_json FROM assistant_action_plans p "
                "LEFT JOIN assistant_action_receipts r ON r.plan_id=p.id "
                "WHERE p.conversation_id=? AND p.firm_id=? AND p.created_by=? "
                "ORDER BY p.created_at DESC,p.id DESC LIMIT 20 OFFSET ?",
                (conversation_id, actor.firm_id, actor.user_id, action_offset),
            ).fetchall()
            plans, identifiers = [], {"ocr": set(), "proposal": set()}
            for row in rows:
                result = json.loads(row["result_json"]) if row["result_json"] else None
                plans.append(
                    {"id": row["id"], "expires_at": row["expires_at"], "receipt": bool(result)}
                )
                kind = {"ocr_batch": "ocr", "proposal_batch": "proposal"}.get(row["kind"])
                if kind and result:
                    identifiers[kind].update(item["id"] for item in result.get("jobs", []))
            jobs = []
            for kind, ids in identifiers.items():
                if not ids:
                    continue
                visibility, params = event_scope(actor)
                # Direct-intake accountants can receive submitted/returned
                # records before the first ledger mapping exists.
                from app.jobs.visibility import book_edit_scope

                books, book_params = book_edit_scope(actor)
                period = self.business.submission.period_sql("e")
                visibility = (
                    "("
                    + visibility
                    + ") OR (e.submission_mode='direct' "
                    + (
                        "AND e.status IN ('submitted','returned') AND e.applicant_id<>? "
                        "AND EXISTS(SELECT 1 FROM books b WHERE b.company_id=e.company_id "
                        "AND b.period=" + period + " AND " + books + "))"
                    )
                )
                jobs.extend(
                    {"kind": kind, **dict(row)}
                    for row in conn.execute(
                        f"SELECT j.id,j.status,j.updated_at FROM {kind}_jobs j "
                        "JOIN business_events e ON e.id=j.event_id AND e.firm_id=j.firm_id "
                        "WHERE j.firm_id=? AND j.company_id=? AND j.id IN ("
                        + ",".join("?" for _ in ids)
                        + ") AND ("
                        + visibility
                        + ") ORDER BY j.id",
                        [
                            actor.firm_id,
                            conversation["company_id"],
                            *sorted(ids),
                            *params,
                            actor.user_id,
                            *book_params,
                        ],
                    )
                )
            availability = self._availability(conn, actor, conversation["company_id"])
            basis = {
                "turns": turns,
                "messages": messages,
                "plans": plans,
                "jobs": jobs,
                "availability": availability,
                "scope_version": conversation["scope_version"],
            }
            return {
                "conversation_id": conversation_id,
                "company_id": conversation["company_id"],
                "scope_version": conversation["scope_version"],
                "revision": fingerprint(basis),
                "active": any(
                    row["status"] in {"queued", "running", "retry_wait"} for row in turns + jobs
                ),
                **availability,
            }

    def enqueue(self, actor, conversation_id, body: TurnCreate):
        request_fp = fingerprint(body.model_dump())
        with self.db.transaction(actor=actor) as look:
            preview = self._conversation(look, actor, conversation_id)
            has_context = bool(
                look.execute(
                    "SELECT 1 FROM assistant_turns WHERE conversation_id=? LIMIT 1",
                    (conversation_id,),
                ).fetchone()
            )
        from ..agent_runtime.store import allowed_books

        books = preview["book_ids"]
        level, matched_rule, route_reason = self.routing.classify(
            body.question,
            has_context=has_context,
            delivery_enabled=len(books) == 1 and books[0] in allowed_books(),
        )
        if level in {"blocked", "deterministic"}:
            # Commit the audit row before refusing: raising inside the turn
            # transaction would roll the evidence back too.
            with self.db.transaction(write=True, actor=actor) as audit:
                conversation = self._conversation(audit, actor, conversation_id)
                if matched_rule == "delivery_inquiry":
                    book = self.access.book(audit, actor, books[0])
                    if not book["permissions"]["review"]:
                        route_reason = (
                            "交付调查需要复核权限，请联系本单位复核人员。未提交模型请求。"
                        )
                self.routing.record(
                    audit,
                    actor,
                    company_id=conversation["company_id"],
                    question=body.question,
                    level=level,
                    matched_rule=matched_rule,
                    reason=route_reason,
                    conversation_id=conversation_id,
                )
            raise AccountingError(route_reason, 409)
        with self.db.transaction(write=True, actor=actor) as conn:
            conversation = self._conversation(conn, actor, conversation_id)
            prior = conn.execute(
                "SELECT "
                + TURN_PUBLIC
                + ",request_fingerprint FROM assistant_turns WHERE conversation_id=? AND request_key=?",
                (conversation_id, body.idempotency_key),
            ).fetchone()
            if prior:
                if prior["request_fingerprint"] != request_fp:
                    raise AccountingError("同一消息请求对应不同内容", 409)
                return {"turn": self._turn_json(prior)}
            if conn.execute(
                "SELECT 1 FROM assistant_turns WHERE conversation_id=? AND status IN ('queued','running')",
                (conversation_id,),
            ).fetchone():
                raise AccountingError("当前对话仍在处理上一条消息", 409)
            from .delivery_context import is_delivery_question

            history = self._history(conn, conversation_id)
            prior_q = _last_user_question(history)
            group_requested = should_include_group_overview(body.question, prior_q)
            period_hint = extract_question_period(body.question) or (
                extract_question_period(prior_q) if group_requested else None
            )
            context = self.snapshot_in_transaction(
                conn,
                actor,
                conversation,
                delivery_task=is_delivery_question(body.question),
                company_directory=is_company_directory_question(body.question),
                financial_details=bool(conversation["book_ids"]),
                group_overview=group_requested,
                question_period=period_hint if group_requested else None,
                question_text=body.question,
            )
            info = self._availability(conn, actor, conversation["company_id"])
            if not info["model_available"]:
                raise AccountingError(info["notice"], 409)
            identifier, stamp = uuid4().hex, self._timestamp(conn)
            conn.execute(
                "INSERT INTO assistant_turns(id,conversation_id,firm_id,company_id,created_by,provider,model,expected_scope_version,question,input_fingerprint,model_fingerprint,snapshot_json,history_json,status,available_at,request_key,request_fingerprint,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,'queued',?,?,?,?,?)",
                (
                    identifier,
                    conversation_id,
                    actor.firm_id,
                    conversation["company_id"],
                    actor.user_id,
                    info["provider"],
                    info["model"],
                    body.expected_scope_version,
                    body.question,
                    context["input_fingerprint"],
                    info["model_fingerprint"],
                    encode(context),
                    encode(history),
                    IMMEDIATE_AT,
                    body.idempotency_key,
                    request_fp,
                    stamp,
                    stamp,
                ),
            )
            self.routing.record(
                conn,
                actor,
                company_id=conversation["company_id"],
                question=body.question,
                level=level,
                matched_rule=matched_rule,
                reason=route_reason,
                conversation_id=conversation_id,
                turn_id=identifier,
                budget_state="model_call_pending",
            )
            conn.execute(
                "INSERT INTO assistant_messages(id,conversation_id,turn_id,role,content_json,created_at) VALUES(?,?,?,'user',?,?)",
                (
                    uuid4().hex,
                    conversation_id,
                    identifier,
                    encode({"question": body.question}),
                    stamp,
                ),
            )
            return {
                "turn": self._turn_json(
                    conn.execute(
                        "SELECT " + TURN_PUBLIC + " FROM assistant_turns WHERE id=?", (identifier,)
                    ).fetchone()
                )
            }

    def turn(self, actor, conversation_id, turn_id):
        with self.db.transaction(actor=actor) as conn:
            self._conversation(conn, actor, conversation_id)
            row = conn.execute(
                "SELECT " + TURN_PUBLIC + " FROM assistant_turns WHERE id=? AND conversation_id=?",
                (turn_id, conversation_id),
            ).fetchone()
            if not row:
                raise AccountingError("对话任务不存在", 404)
            execution = self._execution_in_transaction(conn, actor, row)
            return {"turn": self._turn_json(row, execution)}

    def delivery_details(
        self, actor, conversation_id, turn_id, *, kind="bank", after=None, limit=10
    ):
        from .delivery_pages import read_page

        return read_page(self, actor, conversation_id, turn_id, kind=kind, after=after, limit=limit)

    def events(self, actor, conversation_id, turn_id, *, after=None, limit=3):
        from .events import turn_events

        with self.db.transaction(actor=actor) as conn:
            conversation = self._conversation(conn, actor, conversation_id)
            # No history, original document, reply or cost data on this hot path.
            row = conn.execute(
                "SELECT id,conversation_id,firm_id,company_id,created_by,status,"
                "created_at,sent_at,finished_at,error_code FROM assistant_turns "
                "WHERE id=? AND conversation_id=?",
                (turn_id, conversation_id),
            ).fetchone()
            if not row:
                raise AccountingError("对话任务不存在", 404)
            return turn_events(row, conversation, after=after, limit=limit)

    @staticmethod
    def _execution_in_transaction(conn, actor, row):
        from hashlib import sha256
        from app.execution.records import can_diagnose, execution_record

        diagnostics = can_diagnose(conn, actor)
        snapshot = row["snapshot_json"] if "snapshot_json" in row.keys() else None
        context_pack_hash = sha256(snapshot.encode("utf-8")).hexdigest() if snapshot else None
        costs = []
        if diagnostics:
            # Conversation authorization is required by the caller before this
            # query. Even administrators can diagnose only their own thread.
            costs = [
                dict(cost)
                for cost in conn.execute(
                    "SELECT id,chat_turn_id,firm_id,company_id,kind,state,provider,model,period,reserved_micro,estimated_micro,confirmed_micro,"
                    "input_tokens,output_tokens,overrun,created_at,sent_at,finished_at "
                    "FROM model_costs WHERE chat_turn_id=? AND firm_id=? AND company_id=?",
                    (row["id"], actor.firm_id, row["company_id"]),
                ).fetchall()
            ]
        return execution_record(
            "chat",
            dict(row),
            costs=costs,
            diagnostics=diagnostics,
            context={
                "input_fingerprint": row["input_fingerprint"],
                "model_fingerprint": row["model_fingerprint"],
                "context_pack_hash": context_pack_hash,
            },
        )

    def execution(self, actor, conversation_id, turn_id):
        with self.db.transaction(actor=actor) as conn:
            # Recheck the owner and every current reference before any record,
            # diagnostic role or cost lookup; immutable inputs grant no access.
            self._conversation(conn, actor, conversation_id)
            row = conn.execute(
                "SELECT " + TURN_PUBLIC + " FROM assistant_turns WHERE id=? AND conversation_id=?",
                (turn_id, conversation_id),
            ).fetchone()
            if not row:
                raise AccountingError("对话任务不存在", 404)
            return {"execution": self._execution_in_transaction(conn, actor, row)}

    def cancel(self, actor, conversation_id, turn_id, body):
        with self.db.transaction(write=True, actor=actor) as conn:
            self._conversation(conn, actor, conversation_id)
            row = conn.execute(
                "SELECT " + TURN_PUBLIC + " FROM assistant_turns WHERE id=? AND conversation_id=?",
                (turn_id, conversation_id),
            ).fetchone()
            if not row:
                raise AccountingError("对话任务不存在", 404)
            if row["status"] in {"queued", "running"}:
                if self.db.is_postgres:
                    conn.execute("SELECT accounting.assistant_cancel(?,?)", (turn_id, body.reason))
                else:
                    stamp = now()
                    conn.execute(
                        "UPDATE assistant_turns SET status='cancelled',lease_token=NULL,lease_until=NULL,worker_id=NULL,error_code='user_cancelled',error_detail=?,updated_at=?,finished_at=? WHERE id=?",
                        (body.reason, stamp, stamp, turn_id),
                    )
            return {
                "turn": self._turn_json(
                    conn.execute(
                        "SELECT " + TURN_PUBLIC + " FROM assistant_turns WHERE id=?", (turn_id,)
                    ).fetchone()
                )
            }
