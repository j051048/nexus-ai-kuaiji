"""Convert one confirmed monthly original into accounting drafts, never approvals."""

import json
import re
from uuid import uuid4

from pydantic import Field, StrictStr

from ..accounting.domain import AccountingError
from ..accounting.models import InputModel
from ..accounting.review_policy import ReviewPolicyService
from ..accounting.service import fingerprint, now
from ..security.quotas import QuotaService
from ..documents.accrual_ledger import _month_end
from .industry_period import SCHEDULES, account_side, check_accounts, posting_basis
from .original_sheet import check_sheet

ORIGIN = re.compile(r"fsc-original:([0-9a-f]{32}):(0|[1-9][0-9]{0,3})")
LABELS = {
    "property_prepaid": "物业预收摊销",
    "media_schedule": "传媒排期收入",
    "utilities": "代收水电核对",
    "taxi_ledger": "单车收支与欠费",
    "taxi": "出租车收款",
    "management": "管理费用",
    "media": "传媒项目",
    "property": "物业收费",
}


def verify_source(conn, source, draft_id):
    """Check the server-side issuance event, never a client-provided external ID."""
    if source["source_kind"] != "business":
        return None
    match = ORIGIN.fullmatch(source["external_id"])
    if not match:
        return None
    row, detail = _issuance(conn, source)
    _check_binding(source, draft_id, detail)
    return row


def _issuance(conn, source):
    match = ORIGIN.fullmatch(source["external_id"])
    row = conn.execute(
        "SELECT e.*,v.actor_id,v.detail_json FROM fsc_import_envelopes e "
        "JOIN books b ON b.company_id=e.company_id AND b.firm_id=e.firm_id AND b.id=e.book_id AND b.period=e.period "
        "JOIN fsc_import_envelope_events v ON v.envelope_id=e.id AND v.event='sheet.drafts' "
        "WHERE e.id=? AND e.book_id=? AND e.status='confirmed' AND e.source_system='industry_original'",
        (match[1], source["book_id"]),
    ).fetchone()
    if row:
        detail = row["detail_json"]
        detail = detail if isinstance(detail, dict) else json.loads(detail)
        if (
            row["confirmed_by"]
            and row["confirmed_by"] not in (row["actor_id"], row["created_by"])
            and _file(conn, row)
        ):
            return row, detail
    raise AccountingError("汇总凭证缺少原表或独立确认记录", 409)


def _check_binding(source, draft_id, detail):
    index = int(ORIGIN.fullmatch(source["external_id"])[2])
    if (
        index >= len(detail["ids"])
        or detail["ids"][index] != draft_id
        or fingerprint([detail["fingerprint"], index]) != source["fingerprint"]
    ):
        raise AccountingError("汇总凭证缺少原表或独立确认记录", 409)
    return index


def original_groups(conn, actor, book, imports):
    """Read each confirmed batch once. Never infer a group from a voucher's free text."""
    if not (book["permissions"]["review"] or book["permissions"]["edit"]):
        raise AccountingError("当前账号不能查看原表分组", 403)
    batches, labels = {}, {}
    for source in conn.execute(
        "SELECT v.id AS voucher_id,d.id AS draft_id,s.external_id,s.fingerprint,s.amount_cents,s.book_id "
        "FROM vouchers v JOIN drafts d ON d.book_id=v.book_id AND d.id=v.source_id "
        "JOIN sources s ON s.book_id=d.book_id AND s.id=d.source_id "
        "WHERE v.firm_id=? AND v.company_id=? AND v.book_id=? AND v.period=? "
        "AND v.source_kind='draft' AND s.source_kind='business' AND s.external_id LIKE ?",
        (actor.firm_id, book["company_id"], book["id"], book["period"], "fsc-original:%"),
    ).fetchall():
        match = ORIGIN.fullmatch(source["external_id"])
        if not match:
            continue
        batch = match[1]
        if batch not in batches:
            row, detail = _issuance(conn, source)
            sheet = posting_basis(imports._sheet_view(conn, actor, book, row))
            batches[batch] = (sheet, detail)
        sheet, detail = batches[batch]
        index = _check_binding(source, source["draft_id"], detail)
        if (
            index >= len(sheet["groups"])
            or sheet["groups"][index]["total_cents"] != source["amount_cents"]
        ):
            raise AccountingError("原表分组与制单依据不一致，请核查", 409)
        group = sheet["groups"][index]
        labels[source["voucher_id"]] = (
            source["external_id"],
            LABELS[sheet["recipe"]] + " · " + " / ".join(group["keys"]),
        )
    return labels


class SheetSelection(InputModel):
    debit: StrictStr = Field(min_length=1, max_length=30)
    credit: StrictStr = Field(min_length=1, max_length=30)


class SheetCommand(InputModel):
    accounts: SheetSelection
    confirm_fingerprint: StrictStr = Field(default="", pattern=r"^(?:[0-9a-f]{64})?$")


def _file(conn, row):
    record = conn.execute(
        "SELECT detail_json FROM fsc_import_envelope_events WHERE envelope_id=? AND actor_id=? AND event='sheet.original'",
        (row["id"], row["created_by"]),
    ).fetchall()
    if len(record) != 1:
        return None
    detail = record[0]["detail_json"]
    detail = detail if isinstance(detail, dict) else json.loads(detail)
    return {key: row[key] for key in ("filename", "media_type", "size_bytes", "sha256")} | {
        "storage_key": detail["storage_key"]
    }


def read_original(conn, storage, row):
    meta = _file(conn, row)
    if not meta or not storage:
        raise AccountingError("缺少登记时留存的原表，不能制单", 409)
    return storage.read(meta)


def _drafts(conn, bid, envelope):
    rows = conn.execute(
        "SELECT s.external_id,d.id AS draft_id,d.status,d.version FROM sources s "
        "JOIN drafts d ON d.source_id=s.id AND d.book_id=s.book_id "
        "WHERE s.book_id=? AND s.source_kind='business' AND s.external_id LIKE ?",
        (bid, "fsc-original:" + envelope + ":%"),
    )
    return sorted(
        [dict(r, group_index=int(m[2])) for r in rows if (m := ORIGIN.fullmatch(r["external_id"]))],
        key=lambda r: r["group_index"],
    )


def _accounts(conn, bid):
    return [
        dict(r)
        for r in conn.execute(
            "SELECT code,name,version,category,auxiliary_requirements FROM accounts WHERE book_id=? AND active=1 ORDER BY code",
            (bid,),
        )
        if not json.loads(r["auxiliary_requirements"])
    ]


def sheet_actions(conn, actor, book, row, access):
    rights = book["permissions"]
    current = book["period_status"] == "open"
    original = bool(_file(conn, row))
    vouchers = _drafts(conn, book["id"], row["id"])
    can_prepare = bool(
        current
        and original
        and row["status"] == "confirmed"
        and rights["edit"]
        and rights["voucher_prepare"]
        and access.can_prepare(conn, actor, book)
        and row["confirmed_by"] != actor.user_id
    )
    accounts = _accounts(conn, book["id"]) if can_prepare and not vouchers else []
    if row["source_object"] in SCHEDULES:
        accounts = [
            {**entry, "side": side}
            for entry in accounts
            if (side := account_side(row["source_object"], entry))
        ]
    return {
        "can_confirm": bool(
            current
            and original
            and rights["review"]
            and row["status"] == "draft"
            and row["created_by"] != actor.user_id
        ),
        "can_prepare": can_prepare and not vouchers,
        "accounts": accounts,
        "can_review": rights["review"],
        "can_freeze": bool(
            current
            and rights["review"]
            and not rights["export"]
            and access.archive_managed(conn, book["id"])
        ),
        "can_export": rights["export"],
        "has_original": original,
        "vouchers": vouchers,
    }


class SheetVouchers:
    def __init__(self, imports, ledger):
        self.imports = imports
        self.db = imports.db
        self.access = imports.access
        self.ledger = ledger

    def _scope(self, conn, actor, bid, envelope, *, maker=False):
        book = self.access.book(conn, actor, bid, "voucher_prepare" if maker else "read")
        if not book["permissions"]["edit"]:
            self.access.book(conn, actor, bid, "review")
        if maker and not self.access.can_prepare(conn, actor, book):
            raise AccountingError("须由有制单权限的核算会计办理", 403)
        row = self.imports._row(conn, actor, envelope)
        if (
            row["source_system"] != "industry_original"
            or row["source_object"] not in LABELS
            or row["status"] not in {"draft", "confirmed"}
            or row["company_id"] != book["company_id"]
            or row["book_id"] != bid
            or row["period"] != book["period"]
        ):
            raise AccountingError("原表不在当前账套或期间", 404)
        return book, row

    def original(self, actor, bid, envelope):
        with self.db.transaction(actor=actor) as conn:
            _, row = self._scope(conn, actor, bid, envelope)
            return self.imports._view(row), read_original(conn, self.imports.storage, row)

    def evidence(self, actor, bid, draft_id):
        with self.db.transaction(actor=actor) as conn:
            self.access.book(conn, actor, bid, "review")
            source = conn.execute(
                "SELECT s.* FROM sources s JOIN drafts d ON d.book_id=s.book_id AND d.source_id=s.id "
                "WHERE s.book_id=? AND d.id=? AND s.source_kind='business'",
                (bid, draft_id),
            ).fetchone()
            match = source and ORIGIN.fullmatch(source["external_id"])
            if not match:
                raise AccountingError("未找到原表汇总依据", 404)
            book, row = self._scope(conn, actor, bid, match[1])
            verify_source(conn, source, draft_id)
            sheet = self.imports._registered(conn, actor, book, row["source_object"])
            sheet = posting_basis(sheet)
            index = int(match[2])
            if (
                row["status"] != "confirmed"
                or sheet["registration"]["id"] != row["id"]
                or index >= len(sheet["groups"])
                or source["amount_cents"] != sheet["groups"][index]["total_cents"]
            ):
                raise AccountingError("原表关联已变化，请核查", 409)
            group = sheet["groups"][index]
            selected = set(group["lines"])
            return {
                "book_id": bid,
                "draft_id": draft_id,
                "envelope_id": row["id"],
                "group_index": index,
                "group": group,
                "details": [d for d in sheet["details"] if d["line"] in selected],
                "sha256": row["sha256"],
                "sheet": sheet["sheet"],
            }

    def prepare(self, actor, bid, envelope, accounts, token=""):
        # Read the immutable file before acquiring the enterprise write lock.
        with self.db.transaction(actor=actor) as conn:
            book, row = self._scope(conn, actor, bid, envelope, maker=True)
            if row["status"] != "confirmed":
                raise AccountingError("请先由另一人核对确认原表", 409)
            meta = _file(conn, row)
            if not meta or not self.imports.storage:
                raise AccountingError("原表缺少留存原件，不能制单", 409)
        data = self.imports.storage.read(meta)
        verified = check_sheet(
            row["source_object"],
            book["period"],
            book["company_name"],
            meta["filename"],
            meta["media_type"],
            data,
        )
        if verified.get("voucher_blocker"):
            raise AccountingError(verified["voucher_blocker"] + "，不可汇总制单", 409)
        txn = (
            {"write": True, "company_id": book["company_id"], "write_scope": "company"}
            if token
            else {}
        )
        with self.db.transaction(actor=actor, **txn) as conn:
            current, record = self._scope(conn, actor, bid, envelope, maker=True)
            self.ledger._open(current)
            if (
                record["confirmed_by"] == actor.user_id
                or record["confirmed_by"] == record["created_by"]
            ):
                raise AccountingError("原表确认人与登记人、制单人须分开", 403)
            recipe = record["source_object"]
            sheet = self.imports._registered(conn, actor, current, recipe)
            if (
                record["status"] != "confirmed"
                or not record["confirmed_by"]
                or meta != _file(conn, record)
                or current["company_name"] != book["company_name"]
                or sheet["registration"]["id"] != envelope
                or any(sheet[k] != v for k, v in verified.items())
            ):
                raise AccountingError("原件和核对记录不一致，请复查", 409)
            policy = ReviewPolicyService(self.db).policy_in_transaction(conn, bid)
            if policy["mode"] != "independent":
                raise AccountingError("原表汇总须启用独立复核", 409)
            sheet = posting_basis(sheet)
            plan = self._plan(conn, current, sheet, accounts)
            signature = fingerprint(
                [
                    actor.firm_id,
                    actor.user_id,
                    bid,
                    envelope,
                    record["fingerprint"],
                    record["confirmed_by"],
                    policy["version"],
                    plan,
                ]
            )
            if token and token != signature:
                raise AccountingError("预览后科目、原表或权限已变化，请重新预览", 409)
            output = {
                "book_id": bid,
                "envelope_id": envelope,
                "fingerprint": signature,
                "items": plan["items"],
                "total_cents": sheet["total_cents"],
                "state": "preview",
            }
            event = conn.execute(
                "SELECT detail_json,actor_id FROM fsc_import_envelope_events WHERE envelope_id=? AND event='sheet.drafts'",
                (envelope,),
            ).fetchone()
            if event or sheet["vouchers"]:
                if event and token and event["actor_id"] == actor.user_id:
                    details = event["detail_json"]
                    details = details if isinstance(details, dict) else json.loads(details)
                    if details["fingerprint"] == signature and details["ids"] == [
                        r["draft_id"] for r in sheet["vouchers"]
                    ]:
                        return output | {"state": "replayed", "items": sheet["vouchers"]}
                raise AccountingError("本批已生成草稿，请查看办理进度，未重复制单", 409)
            self._check_other_recipe(conn, record, sheet)
            if not token:
                return output
            QuotaService(self.db, self.access).ensure_import_rows(
                conn, actor, len(sheet["details"])
            )
            for i, item in enumerate(plan["items"]):
                item["draft_id"] = self._insert(
                    conn, actor, current, record, i, item, plan, signature
                )
            self.imports._event(
                conn,
                envelope,
                "sheet.drafts",
                actor,
                {
                    "fingerprint": signature,
                    "ids": [x["draft_id"] for x in plan["items"]],
                    "debit": accounts.debit,
                    "credit": accounts.credit,
                },
            )
            from ..exception_pool.inspections import schedule

            schedule(conn, actor, current)
            return output | {"state": "created"}

    def _check_other_recipe(self, conn, record, sheet):
        # Re-check inside the company write lock. A second file can arrive
        # between preview and issuance, even from a different operating role.
        other = {
            "media": "media_schedule",
            "media_schedule": "media",
            "property": "property_prepaid",
            "property_prepaid": "property",
        }.get(sheet["recipe"])
        if not other:
            return
        previous = conn.execute(
            "SELECT e.rows_json FROM fsc_import_envelopes e WHERE e.book_id=? AND e.firm_id=? "
            "AND e.company_id=? AND e.period=? AND e.source_system='industry_original' AND e.source_object=? "
            "AND EXISTS (SELECT 1 FROM fsc_import_envelope_events v WHERE v.envelope_id=e.id AND v.event='sheet.drafts')",
            (record["book_id"], record["firm_id"], record["company_id"], record["period"], other),
        ).fetchall()
        projects = (
            {g["keys"][0].casefold() for g in sheet["groups"]}
            if other.startswith("media")
            else set()
        )
        numbers = {r["external_id"].casefold() for r in sheet["details"]}
        for source in previous:
            for row in self.imports._rows(source):
                if (
                    row["external_id"].casefold() in numbers
                    or row["raw"]["group"][0].casefold() in projects
                ):
                    raise AccountingError(
                        "同月其他原表已按该单号或项目制单，存在重复风险，请核对归属", 409
                    )

    @staticmethod
    def _plan(conn, book, sheet, choice):
        chart = {r["code"]: r for r in _accounts(conn, book["id"])}
        if choice.debit == choice.credit or choice.debit not in chart or choice.credit not in chart:
            raise AccountingError("请选择两个不同且有效的科目，需要辅助核算的科目请分开制单", 409)
        rows = {d["line"]: d for d in sheet["details"]}
        groups = sheet["groups"]
        if not groups or len(groups) > 1000:
            raise AccountingError("每批支持 1 至 1,000 组，请核对汇总维度", 422)
        recipe = sheet["recipe"]
        check_accounts(recipe, chart[choice.debit], chart[choice.credit])
        bank_side = choice.debit if recipe == "management" else choice.credit
        if bank_side.startswith(("1001", "1002")):
            raise AccountingError("现金或银行科目与原表收支方向不符，请核对借贷方向", 409)
        if any(d["amount_cents"] <= 0 for d in rows.values()):
            raise AccountingError("含退费、冲销或零金额，不可按净额汇总制单，请单独核算", 409)
        if recipe == "property" and len({tuple(g["keys"][1:]) for g in groups}) > 1:
            raise AccountingError("收费项目或收款方式不同，请分开核算，不能套用同一组科目", 409)
        items = []
        for i, g in enumerate(groups):
            items.append(
                {
                    **g,
                    "date": _month_end(book["period"])
                    if recipe in SCHEDULES
                    else max(rows[k]["date"] for k in g["lines"]),
                    "description": LABELS[recipe]
                    + " · "
                    + " / ".join(g["keys"])
                    + f" · 汇总{g['count']}笔",
                }
            )
        return {"debit": chart[choice.debit], "credit": chart[choice.credit], "items": items}

    def _insert(self, conn, actor, book, record, index, item, plan, signature):
        bid = book["id"]
        debit, credit = plan["debit"]["code"], plan["credit"]["code"]
        amount = item["total_cents"]
        source, draft = uuid4().hex, uuid4().hex
        ref = f"原表 {record['id']} 第{index + 1}组 · {item['count']}笔 · SHA256 {record['sha256']}"
        external = f"fsc-original:{record['id']}:{index}"
        conn.execute(
            "INSERT INTO sources(id,book_id,external_id,source_name,date,description,counterparty,amount_cents,direction,evidence_ref,fingerprint,source_kind) VALUES(?,?,?,?,?,?,?,?,?,?,?,'business')",
            (
                source,
                bid,
                external,
                "原表汇总",
                item["date"],
                item["description"],
                "",
                amount,
                "expense" if record["source_object"] == "management" else "income",
                ref,
                fingerprint([signature, index]),
            ),
        )
        conn.execute(
            "INSERT INTO source_evidence(source_id,book_id,evidence_ref,created_at,created_by) VALUES(?,?,?,?,?)",
            (source, bid, ref, now(), actor.user_id),
        )
        conn.execute(
            "INSERT INTO drafts(id,book_id,source_id,description,explanation) VALUES(?,?,?,?,?)",
            (
                draft,
                bid,
                source,
                item["description"],
                "按月分摊不含税合同额，尾差计入末月，仅确认本月收入。请独立核对履约期间、已入账金额和科目。"
                if record["source_object"] in SCHEDULES
                else "原表明细逐分汇总，取组内最后业务日。科目由制单人指定，未推定税额，须独立复核。",
            ),
        )
        conn.executemany(
            "INSERT INTO draft_lines(draft_id,book_id,ordinal,account_code,debit_cents,credit_cents) VALUES(?,?,?,?,?,?)",
            [(draft, bid, 0, debit, amount, 0), (draft, bid, 1, credit, 0, amount)],
        )
        self.ledger._audit(
            conn,
            actor,
            bid,
            "draft.sheet",
            draft,
            {
                "source_id": source,
                "envelope_id": record["id"],
                "group_index": index,
                "fingerprint": signature,
                "lines": item["lines"],
            },
        )
        return draft
