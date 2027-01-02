"""Convert one confirmed monthly original into accounting drafts, never approvals."""

import json
import re
from uuid import uuid4

from pydantic import Field, StrictStr

from ..accounting.domain import AccountingError
from ..accounting.decision_history import policy_basis
from ..accounting.models import InputModel, money_to_cents
from ..accounting.review_policy import ReviewPolicyService
from ..accounting.service import fingerprint, now
from ..security.quotas import QuotaService
from ..documents.accrual_ledger import _month_end
from .industry_period import SCHEDULES, account_side, check_accounts, posting_basis
from .original_sheet import check_sheet
from . import sheet_auxiliary, sheet_close

ORIGIN = re.compile(r"fsc-original:([0-9a-f]{32}):(0|[1-9][0-9]{0,3})")
LABELS = {
    "property_prepaid": "物业预收摊销",
    "media_schedule": "传媒排期收入",
    "media_followup": "传媒结项补票与回款",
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
    index = _check_binding(source, draft_id, detail)
    bindings, revision = sheet_auxiliary.latest(
        conn, row["id"], draft_id, detail.get("auxiliaries", {}).get(str(index), {})
    )
    return dict(row, sheet_aux=bindings, aux_revision=revision)


def _issuance(conn, source):
    match = ORIGIN.fullmatch(source["external_id"])
    row = conn.execute(
        "SELECT e.*,v.actor_id,v.detail_json,c.name AS company_name FROM fsc_import_envelopes e "
        "JOIN books b ON b.company_id=e.company_id AND b.firm_id=e.firm_id AND b.id=e.book_id AND b.period=e.period "
        "JOIN companies c ON c.id=b.company_id "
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
    debit_sources: dict[StrictStr, StrictStr] = Field(default_factory=dict, max_length=4)
    credit_sources: dict[StrictStr, StrictStr] = Field(default_factory=dict, max_length=4)


class AuxiliaryRecheck(InputModel):
    confirm_fingerprint: StrictStr = Field(default="", pattern=r"^(?:[0-9a-f]{64})?$")


class SheetCommand(AuxiliaryRecheck):
    accounts: SheetSelection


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


def verify_accounting_original(conn, storage, origin):
    """Reapply current source rules even to an old, already-issued draft."""
    result = check_sheet(
        origin["source_object"],
        origin["period"],
        origin["company_name"],
        origin["filename"],
        origin["media_type"],
        read_original(conn, storage, origin),
    )
    if result.get("voucher_blocker"):
        raise AccountingError(result["voucher_blocker"], 409)
    if not result["verified"] or result["total_cents"] != origin["total_cents"]:
        raise AccountingError("原表合计无法核实，请重新核对", 409)


def verify_frozen_sheets(conn, storage, book, record):
    """A replay and a fresh download must still have the approved original.

    Use the audited export set, never a user-provided list or the CSV's text.
    The archive operator needs no direct read capability on the raw source.
    """
    bid = book["id"]
    if not conn.execute(
        "SELECT 1 FROM sources WHERE book_id=? AND source_kind='business' AND external_id LIKE ? LIMIT 1",
        (bid, "fsc-original:%"),
    ).fetchone():
        return
    event = conn.execute(
        "SELECT details FROM audit_events WHERE book_id=? AND action='draft.export' AND object_id=?",
        (bid, record["id"]),
    ).fetchone()
    if not event:
        raise AccountingError("冻结凭证缺少导出依据，请核查", 409)
    details = event["details"]
    ids = (details if isinstance(details, dict) else json.loads(details))["draft_ids"]
    if len(set(ids)) != record["count"] or not ids:
        raise AccountingError("冻结凭证与导出依据不一致", 409)
    checked = set()
    for draft in conn.execute(
        "SELECT d.* FROM drafts d JOIN sources s ON s.book_id=d.book_id AND s.id=d.source_id "
        "WHERE s.book_id=? AND s.source_kind='business' AND s.external_id LIKE ? "
        "AND d.id IN (" + ",".join("?" for _ in ids) + ")",
        (bid, "fsc-original:%", *ids),
    ).fetchall():
        source = conn.execute(
            "SELECT * FROM sources WHERE book_id=? AND id=?", (bid, draft["source_id"])
        ).fetchone()
        origin = verify_source(conn, source, draft["id"])
        receipt = ReviewPolicyService.approved_receipt(conn, draft)
        if (
            not origin
            or draft["status"] != "exported"
            or not receipt["independent"]
            or receipt["mode"] != "independent"
            or receipt["maker_user_id"] == origin["confirmed_by"]
            or receipt["reviewer_user_id"]
            in (origin["actor_id"], origin["created_by"], receipt["maker_user_id"])
        ):
            raise AccountingError("冻结原表凭证缺少独立复核依据，请核查", 409)
        lines = conn.execute(
            "SELECT * FROM draft_lines WHERE book_id=? AND draft_id=?", (bid, draft["id"])
        ).fetchall()
        from ..accounting.catalog import CatalogService

        auxiliary = CatalogService.load_auxiliaries_in_transaction(conn, bid, draft["id"])
        validate_sheet_lines(conn, origin, source, lines, auxiliary)
        if origin["id"] not in checked:
            verify_accounting_original(conn, storage, origin)
            checked.add(origin["id"])


def _drafts(conn, bid, envelope):
    rows = conn.execute(
        "SELECT s.external_id,s.date AS voucher_date,s.amount_cents,d.id AS draft_id,d.status,d.version,"
        "v.id AS posted_id,v.voucher_type,v.voucher_no,r.id AS reversal_id FROM sources s "
        "JOIN drafts d ON d.source_id=s.id AND d.book_id=s.book_id "
        "LEFT JOIN vouchers v ON v.book_id=d.book_id AND v.source_kind='draft' AND v.source_id=d.id "
        "LEFT JOIN vouchers r ON r.book_id=v.book_id AND r.reversal_of=v.id "
        "WHERE s.book_id=? AND s.source_kind='business' AND s.external_id LIKE ?",
        (bid, "fsc-original:" + envelope + ":%"),
    )
    return sorted(
        [dict(r, group_index=int(m[2])) for r in rows if (m := ORIGIN.fullmatch(r["external_id"]))],
        key=lambda r: r["group_index"],
    )


def _accounts(conn, bid, pair=None):
    return [
        dict(r)
        for r in conn.execute(
            "SELECT code,name,version,category,auxiliary_requirements FROM accounts WHERE book_id=? AND active=1"
            + (" AND code IN (?,?)" if pair else "")
            + " ORDER BY code",
            (bid, *pair) if pair else (bid,),
        )
    ]


def _account_pair(conn, bid, recipe, debit, credit):
    chart = {r["code"]: r for r in _accounts(conn, bid, (debit, credit))}
    if debit == credit or debit not in chart or credit not in chart:
        raise AccountingError("请选择两个不同且有效的科目", 409)
    check_accounts(recipe, chart[debit], chart[credit])
    bank_side = debit if recipe == "management" else credit
    if bank_side.startswith(("1001", "1002")):
        raise AccountingError("现金或银行科目与原表收支方向不符，请核对借贷方向", 409)
    return chart


def validate_sheet_lines(conn, origin, source, lines, auxiliary, *, refresh=False):
    """Both an edited plan and a historic pending draft must obey issuance rules."""
    amount = source["amount_cents"]
    debit = [line for line in lines if line["debit_cents"] == amount and not line["credit_cents"]]
    credit = [line for line in lines if line["credit_cents"] == amount and not line["debit_cents"]]
    if amount <= 0 or len(lines) != 2 or len(debit) != 1 or len(credit) != 1:
        raise AccountingError("原表汇总分录须各有一借一贷且金额等于本组制单金额", 409)
    chart = _account_pair(
        conn,
        origin["book_id"],
        origin["source_object"],
        debit[0]["account_code"],
        credit[0]["account_code"],
    )
    return {
        side: sheet_auxiliary.validate_binding(
            conn,
            origin,
            chart[line["account_code"]],
            auxiliary.get(line["ordinal"], {}),
            side,
            refresh=refresh,
        )
        for side, line in (("debit", debit[0]), ("credit", credit[0]))
    }


def validate_sheet_edit(conn, access, actor, book, draft, request):
    """Generic draft editing cannot stand in for the book's voucher maker."""
    source = conn.execute(
        "SELECT * FROM sources WHERE book_id=? AND id=? AND source_kind='business' AND external_id LIKE ?",
        (book["id"], draft["source_id"], "fsc-original:%"),
    ).fetchone()
    if not source:
        return
    sheet_close.assert_sheet_open(conn, book)
    if request is None:
        raise AccountingError("原表汇总凭证不可套用通用模板，请交核算会计核对", 409)
    if not book["permissions"]["voucher_prepare"] or not access.can_prepare(conn, actor, book):
        raise AccountingError("须由有制单权限的核算会计修改原表凭证", 403)
    origin = verify_source(conn, source, draft["id"])
    if not origin:
        raise AccountingError("缺少原表制单依据，不能修改", 409)
    if origin["confirmed_by"] == actor.user_id:
        raise AccountingError("原表确认人不能修改本批分录", 403)
    validate_sheet_lines(
        conn,
        origin,
        source,
        [
            {
                "ordinal": ordinal,
                "account_code": line.account_code,
                "debit_cents": money_to_cents(line.debit),
                "credit_cents": money_to_cents(line.credit),
            }
            for ordinal, line in enumerate(request.lines)
        ],
        {i: line.auxiliary_values for i, line in enumerate(request.lines)},
    )


def sheet_actions(conn, actor, book, row, access):
    rights = book["permissions"]
    current = sheet_close.sheet_is_open(conn, book)
    original = bool(_file(conn, row))
    vouchers = _drafts(conn, book["id"], row["id"])
    pending_post = any(
        not v["posted_id"] and v["status"] in {"approved", "exported"} for v in vouchers
    )
    ready = bool(
        pending_post
        and conn.execute(
            "SELECT 1 FROM opening_bindings b JOIN opening_package_versions o ON o.id=b.package_version_id "
            "WHERE b.book_id=? AND b.status='active' AND o.status='frozen'",
            (book["id"],),
        ).fetchone()
    )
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
    if can_prepare and vouchers:
        issuance = conn.execute(
            "SELECT detail_json FROM fsc_import_envelope_events WHERE envelope_id=? AND event='sheet.drafts'",
            (row["id"],),
        ).fetchone()
        if issuance:
            data = issuance["detail_json"]
            details = data if isinstance(data, dict) else json.loads(data)
            for voucher in vouchers:
                if (
                    not voucher["posted_id"]
                    and voucher["status"] in ("draft", "approved")
                    and str(voucher["group_index"]) in details.get("auxiliaries", {})
                ):
                    voucher["can_recheck_aux"] = True
    if accounts:
        from .original_sheet import DIMENSIONS

        for entry in accounts:
            entry["auxiliary_sources"] = sheet_auxiliary.choices(
                entry, DIMENSIONS[row["source_object"]]
            )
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
        "can_post": bool(current and rights["review"] and ready),
        "needs_opening": pending_post and not ready,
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
        if maker:
            sheet_close.assert_sheet_open(conn, book)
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
            sheet = self.imports._registered(conn, actor, book, row["source_object"], row["id"])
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
                "basis": _issuance(conn, source)[1].get("decision_basis"),
                "sha256": row["sha256"],
                "sheet": sheet["sheet"],
            }

    def recheck_aux(self, actor, bid, envelope, draft_id, token=""):
        """Refresh metadata on exactly the same accounts and archive IDs. Never approve."""
        from ..accounting.models import DraftUpdate
        from ..accounting.posting_review import RECHECK

        txn = {}
        if token:
            txn = {
                "write": True,
                "company_id": self.ledger._company_of_book(actor, bid),
                "write_scope": "company",
            }
        with self.db.transaction(actor=actor, **txn) as conn:
            book, record = self._scope(conn, actor, bid, envelope, maker=True)
            self.ledger._open(book)
            if record["confirmed_by"] == actor.user_id or not book["permissions"]["edit"]:
                raise AccountingError("请交由独立制单人核对档案", 403)
            draft = conn.execute(
                "SELECT d.* FROM drafts d JOIN sources s ON s.id=d.source_id AND s.book_id=d.book_id "
                "WHERE d.id=? AND d.book_id=? AND s.source_kind='business' AND s.external_id LIKE ? "
                "AND d.status IN ('draft','approved') AND NOT EXISTS (SELECT 1 FROM vouchers v "
                "WHERE v.book_id=d.book_id AND v.source_kind='draft' AND v.source_id=d.id)",
                (draft_id, bid, "fsc-original:" + envelope + ":%"),
            ).fetchone()
            if not draft:
                raise AccountingError("未找到本批可核对的未记账凭证", 409)
            source = conn.execute(
                "SELECT * FROM sources WHERE book_id=? AND id=?", (bid, draft["source_id"])
            ).fetchone()
            origin = verify_source(conn, source, draft_id)
            if not origin or origin["id"] != envelope or not origin["sheet_aux"]:
                raise AccountingError("未找到本批辅助核算依据", 409)
            verify_accounting_original(conn, self.imports.storage, origin)
            value = self.ledger._draft_json(conn, draft, actor)
            policy = ReviewPolicyService(self.db).policy_in_transaction(conn, bid)
            if value["source_inactive"] or policy["mode"] != "independent":
                raise AccountingError("请核实原表状态和独立复核政策", 409)
            lines = conn.execute(
                "SELECT * FROM draft_lines WHERE book_id=? AND draft_id=?", (bid, draft_id)
            ).fetchall()
            current = validate_sheet_lines(
                conn,
                origin,
                source,
                lines,
                {i: x["auxiliary_values"] for i, x in enumerate(value["lines"])},
                refresh=True,
            )
            changes = [
                {
                    "side": side,
                    "kind": kind,
                    "previous": origin["sheet_aux"][side][kind],
                    "current": entry,
                }
                for side, entries in current.items()
                for kind, entry in entries.items()
                if origin["sheet_aux"][side][kind] != entry
            ]
            result = dict(
                book_id=bid,
                envelope_id=envelope,
                draft_id=draft_id,
                version=draft["version"],
                changes=changes,
            )
            if not changes:
                if token:
                    raise AccountingError("本次变更已处理，请刷新", 409)
                return result
            if draft["status"] == "approved" and (
                actor.user_id != value["review_responsibility"]["maker_user_id"]
                or not (value["posting_preview"] or {}).get("needs_review")
            ):
                raise AccountingError("已审核凭证须由原制单人核对后重新独立复核正式分录", 409)
            result["fingerprint"] = fingerprint(
                [
                    actor.firm_id,
                    actor.user_id,
                    record["fingerprint"],
                    origin["aux_revision"],
                    draft["status"],
                    value["lines"],
                    policy["version"],
                    result,
                    current,
                ]
            )
            if not token:
                return result
            if token != result["fingerprint"]:
                raise AccountingError("凭证或辅助档案已变化，请重新核对", 409)
            self.imports._event(
                conn,
                envelope,
                "sheet.aux." + draft_id,
                actor,
                dict(result, bindings=current, revision=origin["aux_revision"] + 1),
            )
            if draft["status"] == "draft":
                updated = self.ledger.update_draft_in_transaction(
                    conn,
                    actor,
                    bid,
                    draft_id,
                    DraftUpdate(
                        expected_version=draft["version"],
                        description=value["description"],
                        lines=value["lines"],
                        correction_reason="核对原表辅助档案版本，原科目、档案及金额不变",
                    ),
                )
                result["version"] = updated["version"]
            elif self.ledger._draft_json(conn, draft, actor)["issues"] != [RECHECK]:
                raise AccountingError("请核实正式分录的独立复核依据", 409)
            return dict(result, confirmed=True)

    def continue_authorized(self, actor, bid, envelope, authorization):
        from .intake import continuation, guard

        with self.db.transaction(actor=actor) as conn:
            book, row = self._scope(conn, actor, bid, envelope, maker=True)
            rule = continuation(conn, book, row)
            if not rule or authorization != guard(actor, row, rule):
                raise AccountingError("本批无一致的已复核科目与有效政策，请人工核对", 409)
            choice = SheetSelection(debit=rule["debit"], credit=rule["credit"])
        preview = self.prepare(actor, bid, envelope, choice)
        return self.prepare(
            actor, bid, envelope, choice, preview["fingerprint"], authorization=authorization
        )

    def prepare(self, actor, bid, envelope, accounts, token="", *, authorization=None):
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
            sheet = self.imports._registered(conn, actor, current, recipe, envelope)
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
            from .industry_ledger import validate

            validate(self.imports, conn, actor, current, recipe, self.imports._rows(record))
            sheet = posting_basis(sheet)
            plan = self._plan(conn, current, sheet, accounts)
            topics = ("出租车收入",) if recipe == "taxi" else (LABELS[recipe],)
            basis = sheet.get("decision_basis") or policy_basis(conn, current, topics)
            if authorization is not None:
                from .intake import continuation, guard

                rule = continuation(conn, current, record)
                if (
                    not token
                    or not rule
                    or authorization != guard(actor, record, rule)
                    or rule["basis"] != basis
                    or (rule["debit"], rule["credit"]) != (accounts.debit, accounts.credit)
                    or any(i["debit_aux"] or i["credit_aux"] for i in plan["items"])
                ):
                    raise AccountingError("规则、科目或辅助核算需重新核对", 409)
            signature = fingerprint(
                [
                    actor.firm_id,
                    actor.user_id,
                    bid,
                    envelope,
                    record["fingerprint"],
                    record["confirmed_by"],
                    policy["version"],
                    basis,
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
                    "decision_basis": basis,
                    **({"confirmed_rule": authorization} if authorization else {}),
                    "source_lines": {str(i): item["lines"] for i, item in enumerate(plan["items"])},
                    "debit": accounts.debit,
                    "credit": accounts.credit,
                    "auxiliaries": {
                        str(i): {side: item[side + "_aux"] for side in ("debit", "credit")}
                        for i, item in enumerate(plan["items"])
                        if item["debit_aux"] or item["credit_aux"]
                    },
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
        recipe = sheet["recipe"]
        chart = _account_pair(conn, book["id"], recipe, choice.debit, choice.credit)
        rows = {d["line"]: d for d in sheet["details"]}
        groups = sheet["groups"]
        if not groups or len(groups) > 1000:
            raise AccountingError("每批支持 1 至 1,000 组，请核对汇总维度", 422)
        if any(d["amount_cents"] <= 0 for d in rows.values()):
            raise AccountingError("含退费、冲销或零金额，不可按净额汇总制单，请单独核算", 409)
        if recipe == "property" and len({tuple(g["keys"][1:]) for g in groups}) > 1:
            raise AccountingError("收费项目或收款方式不同，请分开核算，不能套用同一组科目", 409)
        items, cache = [], {}
        for i, g in enumerate(groups):
            columns = dict(zip(sheet["dimensions"], g["keys"], strict=True))
            items.append(
                {
                    **g,
                    "debit_aux": sheet_auxiliary.resolve_group(
                        conn, book, chart[choice.debit], columns, choice.debit_sources, cache
                    ),
                    "credit_aux": sheet_auxiliary.resolve_group(
                        conn, book, chart[choice.credit], columns, choice.credit_sources, cache
                    ),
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
        if item["debit_aux"] or item["credit_aux"]:
            from ..accounting.catalog import CatalogService

            CatalogService(self.db).save_auxiliaries_in_transaction(
                conn,
                actor,
                bid,
                draft,
                [sheet_auxiliary.values(item[side + "_aux"]) for side in ("debit", "credit")],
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
