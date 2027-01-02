"""Shared, non-executable import envelopes for industry domains."""

from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
import re
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field

from ..accounting.access import AccessControl
from ..accounting.domain import AccountingError
from ..import_wizard.parser import XLSX
from .industry_period import HOSPITAL_KINDS, period_summary
from .original_sheet import DIMENSIONS, VERSION, add_contribution, check_sheet
from .privacy import assert_no_patient_privacy
from .sheet_close import assert_sheet_open, sheet_is_open

DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
HEX = re.compile(r"^[0-9a-f]{64}$")
FORBIDDEN = {"sql", "formula", "script", "command", "eval", "exec"}
ROW_STATUS = {"adopted", "excluded", "needs_review"}


def _digest(value) -> str:
    return sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _forbidden(value, path="") -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if str(key).strip().lower() in FORBIDDEN:
                raise AccountingError(f"导入契约不允许可执行配置：{path}{key}", 422)
            _forbidden(item, f"{path}{key}.")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _forbidden(item, f"{path}[{index}].")


class ImportEnvelopeWrite(BaseModel):
    source_system: str
    source_object: str
    external_id: str
    source_version: int
    filename: str
    media_type: str
    sha256: str
    size_bytes: int
    mapping_version: str
    rule_version: str
    unit: str
    currency: str
    rows: list[dict[str, Any]] = Field(default_factory=list)


class ImportConfirm(BaseModel):
    expected_version: int
    expected_fingerprint: str | None = Field(default=None, pattern="^[0-9a-f]{64}$")


class FscImportService:
    def __init__(self, db, access=None, *, storage=None):
        self.db = db
        self.access = access or AccessControl()
        self.storage = storage

    def _may_register(self, conn, actor, book):
        if not book["permissions"]["edit"] or not sheet_is_open(conn, book):
            return False
        # Only the checked original-sheet path accepts an operating duty.
        if self.storage and self.access.duty_roles(conn, actor, book["id"]) & {
            "funds_operator",
            "accounting_operator",
        }:
            return True
        return book["permissions"]["review"] and book["permissions"]["manage"]

    def industry_ledger(self, actor, book_id, recipe):
        from .industry_ledger import ledger

        return ledger(self, actor, book_id, recipe)

    def registered_sheet(self, actor, book_id, recipe, envelope_id=""):
        if recipe not in DIMENSIONS or recipe in HOSPITAL_KINDS:
            raise AccountingError("该类原表暂不支持登记", 422)
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id)
            if not book["permissions"]["edit"]:
                self.access.book(conn, actor, book_id, "review")
            view = self._registered(conn, actor, book, recipe, envelope_id)
            view["can_correct"] = bool(
                not view["vouchers"] and self._may_register(conn, actor, book)
            )
            rows = conn.execute(
                "SELECT id,external_id,source_version,created_at,status,total_cents,row_count FROM fsc_import_envelopes "
                "WHERE firm_id=? AND company_id=? AND book_id=? AND period=? AND source_system='industry_original' "
                "AND source_object=? AND status IN ('draft','confirmed') ORDER BY created_at DESC,id",
                (actor.firm_id, book["company_id"], book_id, book["period"], recipe),
            )
            view["batches"] = [dict(row) for row in rows]
            view["revisions"] = []
            if view["registration"]["source_version"] > 1:
                for row in conn.execute(
                    "SELECT e.source_version,v.detail_json FROM fsc_import_envelopes e JOIN fsc_import_envelope_events v "
                    "ON e.id=v.envelope_id AND v.event='sheet.revision' WHERE e.book_id=? AND e.source_system='industry_original' "
                    "AND e.source_object=? AND e.external_id=? ORDER BY e.source_version DESC",
                    (book_id, recipe, view["registration"]["external_id"]),
                ):
                    detail = row["detail_json"]
                    view["revisions"].append(
                        {
                            "version": row["source_version"],
                            **(detail if isinstance(detail, dict) else json.loads(detail)),
                        }
                    )
            return view

    def _registered(self, conn, actor, book, recipe, envelope_id=""):
        book_id = book["id"]
        record = conn.execute(
            "SELECT * FROM fsc_import_envelopes WHERE firm_id=? AND company_id=? AND book_id=? "
            "AND period=? AND source_system='industry_original' AND source_object=? "
            "AND status IN ('draft','confirmed') AND (?='' OR id=?) "
            "ORDER BY created_at DESC,id LIMIT 1",
            (
                actor.firm_id,
                book["company_id"],
                book_id,
                book["period"],
                recipe,
                envelope_id,
                envelope_id,
            ),
        ).fetchone()
        if not record:
            raise AccountingError("本账套当月还未登记这类原表", 404)
        return self._sheet_view(conn, actor, book, record)

    @staticmethod
    def verified_rows(record):
        """Check the immutable source and totals without granting access to its contents."""
        rows = FscImportService._rows(record)
        info = FscImportService._view(record)
        book_id, recipe = info["book_id"], info["source_object"]
        evidence = {
            "book_id": book_id,
            "source": [info["source_system"], recipe, info["external_id"], info["source_version"]],
            "sha256": info["sha256"],
            "mapping_version": info["mapping_version"],
            "rule_version": info["rule_version"],
            "unit": info["unit"],
            "currency": info["currency"],
            "rows": rows,
        }
        if (
            not rows
            or _digest(evidence) != info["fingerprint"]
            or info["mapping_version"] != VERSION
        ):
            raise AccountingError("原表核对记录与登记时不一致，暂停展示", 409)
        first = rows[0]["raw"]
        meta = first.get("check_summary")
        if (
            not meta
            or len(rows) != info["row_count"]
            or sum(r["amount_cents"] for r in rows) != info["total_cents"]
            or meta["checks"][-1]["total_cents"] != info["total_cents"]
        ):
            raise AccountingError("原表核对明细与登记合计不一致，暂停展示", 409)
        return info, rows, meta

    def _sheet_view(self, conn, actor, book, record):
        from .sheet_vouchers import sheet_actions

        data = self.sheet_data(record)
        actions = sheet_actions(conn, actor, book, record, self.access)
        if data.get("voucher_blocker"):
            actions.update(can_prepare=False, accounts=[])
            if data["recipe"] == "property_prepaid":
                actions["can_confirm"] = False
        if data["recipe"] in {"taxi", "taxi_ledger"}:
            from ..accounting.decision_history import policy_basis

            topics = ["出租车收入"]
            for key, name in (("third_party", "代付"), ("due", "欠费")):
                if any(
                    row.get("industry", {}).get("values", {}).get(key) for row in data["details"]
                ):
                    topics.append(name)
            data["decision_basis"] = policy_basis(conn, book, topics)
        return {**data, **actions}

    @staticmethod
    def sheet_data(record):
        """Immutable grouping used by both the user view and posting completeness."""
        info, rows, meta = FscImportService.verified_rows(record)
        recipe = info["source_object"]
        first = rows[0]["raw"]
        groups, details = {}, []
        for item in rows:
            raw = item["raw"]
            line = raw["source_line"]
            add_contribution(groups, raw["group"], line, item["amount_cents"])
            details.append(
                {
                    "line": line,
                    **{k: item[k] for k in ("external_id", "date", "amount_cents")},
                    **({"industry": raw["industry"]} if "industry" in raw else {}),
                }
            )
        return {
            **meta,
            **period_summary(recipe, details, groups.values()),
            "sheet": first["sheet"],
            "recipe": recipe,
            "version": VERSION,
            "dimensions": first["dimensions"],
            "book_id": record["book_id"],
            "company_id": record["company_id"],
            "period": record["period"],
            "sha256": info["sha256"],
            "fingerprint": info["fingerprint"],
            "verified": True,
            "can_register": False,
            "detail_count": len(rows),
            "total_cents": info["total_cents"],
            "groups": list(groups.values()),
            "details": details,
            "registration": info,
            "reopened": True,
        }

    def intake_queue(self, actor, book_id):
        from .intake import queue

        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id)
            if not book["permissions"]["edit"]:
                self.access.book(conn, actor, book_id, "review")
            return queue(self, conn, actor, book)

    def original_sheet(
        self,
        actor,
        book_id,
        recipe,
        filename,
        content_type,
        data,
        confirm="",
        *,
        append=False,
        replace_id="",
        reason="",
    ):
        reason = reason.strip()
        if replace_id and (append or not 3 <= len(reason) <= 200):
            raise AccountingError("更正原表须选择原批次并填写 3 至 200 字原因", 422)
        if replace_id:
            assert_no_patient_privacy({"reason": reason}, subject="原表更正")
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "edit")
            if confirm:
                assert_sheet_open(conn, book)
            can_register = self._may_register(conn, actor, book)
            target = None
            if replace_id:
                target = self._row(conn, actor, replace_id)
                if (
                    target["book_id"] != book_id
                    or target["source_system"] != "industry_original"
                    or target["source_object"] != recipe
                ):
                    raise AccountingError("原批次与当前账套、期间或表格类型不符", 404)
        detected = {}
        if recipe == "auto" and (append or confirm or replace_id):
            raise AccountingError("自动识别仅供预览，请核对类型后再登记", 409)
        result = check_sheet(
            recipe,
            book["period"],
            book["company_name"],
            filename,
            content_type,
            data,
            **({"detection": detected} if recipe == "auto" else {}),
        )
        comparison = None
        if detected:
            from .intake import compare

            recipe = result["recipe"]
            with self.db.transaction(actor=actor) as conn:
                current = self.access.book(conn, actor, book_id, "edit")
                if any(book[k] != current[k] for k in ("company_id", "company_name", "period")):
                    raise AccountingError("单位或账期已变，请重新核对", 409)
                comparison = compare(self, conn, actor, current, result, detected["keys"])
            append = comparison["kind"] == "additional"
        scope = {"company_id": book["company_id"], "book_id": book_id, "period": book["period"]}
        scope.update(append=append, replace_id=replace_id, reason=reason if replace_id else "")
        token = _digest([actor.firm_id, actor.user_id, scope, result])
        output = {
            **scope,
            **result,
            "fingerprint": token,
            "can_register": can_register
            and result["verified"]
            and recipe not in HOSPITAL_KINDS
            and not result.get("registration_blocker"),
        }
        if comparison:
            output["comparison"] = comparison
            output["can_register"] &= comparison["kind"] in ("first", "additional")
        if not confirm:
            return output
        if not can_register:
            raise AccountingError("当前期间或权限不允许登记核对草稿", 403)
        if result.get("registration_blocker"):
            raise AccountingError(result["registration_blocker"], 409)
        if confirm != token or not output["can_register"]:
            raise AccountingError("请重新核对原表、账套与合计，医院汇总仅可预览", 409)
        by_line = {line: group["keys"] for group in result["groups"] for line in group["lines"]}
        # The existing default remains one named entry. Additional batches must
        # be explicitly requested. Corrections advance only the selected stream.
        envelope = ImportEnvelopeWrite(
            source_system="industry_original",
            source_object=recipe,
            external_id=target["external_id"]
            if target
            else book["period"] + (("-" + result["sha256"]) if append else ""),
            source_version=int(target["source_version"]) + 1 if target else 1,
            filename=f"{recipe}-{book['period']}"
            + (".xlsx" if result["encoding"] == "XLSX" else ".csv"),
            media_type=XLSX if result["encoding"] == "XLSX" else "text/csv",
            sha256=result["sha256"],
            size_bytes=len(data),
            mapping_version=VERSION,
            rule_version=VERSION,
            unit="元",
            currency="CNY",
            rows=[
                {
                    "external_id": item["external_id"],
                    "date": item["date"],
                    "amount_cents": item["amount_cents"],
                    "raw": {
                        "source_line": item["line"],
                        **({"industry": item["industry"]} if "industry" in item else {}),
                        "sheet": result["sheet"],
                        "group": by_line[item["line"]],
                        "dimensions": result["dimensions"],
                        "total_check": result["checks"][-1],
                    },
                }
                for item in result["details"]
            ],
        )
        envelope.rows[0]["raw"]["check_summary"] = {
            k: result[k] for k in ("checks", "company_column", "encoding", "header_line")
        }
        if result.get("voucher_blocker"):
            envelope.rows[0]["raw"]["check_summary"]["voucher_blocker"] = result["voucher_blocker"]
        stored = (
            self.storage.put_original(envelope.filename, envelope.media_type, data)
            if self.storage
            else None
        )
        try:
            output["registration"] = self._import_envelope(
                actor, book_id, envelope, checked_scope=scope, stored=stored
            )
        finally:
            # Retained inside the transaction before commit. A duplicate or failed
            # request may discard only its own freshly staged copy.
            if stored is not None:
                self.storage.discard(stored)
        if output["registration"]["replayed"]:
            # A retry may follow an already confirmed or even frozen batch.
            # Show its current state without repeating writes.
            current = self.registered_sheet(actor, book_id, recipe, output["registration"]["id"])
            if current["registration"]["id"] != output["registration"]["id"]:
                raise AccountingError("原表状态已变化，请刷新本月记录", 409)
            current["registration"]["replayed"] = True
            return {**current, "fingerprint": token, "reopened": False}
        return output

    def import_envelope(self, actor, book_id: str, request: ImportEnvelopeWrite):
        if request.source_system == "industry_original":
            raise AccountingError("行业原表必须经原表核对入口登记", 422)
        return self._import_envelope(actor, book_id, request)

    def _import_envelope(
        self, actor, book_id: str, request: ImportEnvelopeWrite, *, checked_scope=None, stored=None
    ):
        # 患者隐私红线必须在**开事务写库之前**判定：一旦落库再回滚，日志、审计
        # 与信封事件都可能已经带着敏感值走了一遭。这里是整包拒收的唯一入口，
        # 处理器侧还会再校验一次（纵深防御，不是重复劳动）。
        if request.source_system == "hospital_summary" or request.source_object == (
            "department_summary"
        ):
            assert_no_patient_privacy(request.model_dump(), subject="内部医院汇总导入")
        else:
            # 其它域也扫身份号码：把患者明细伪装成别的来源同样必须拒收。
            assert_no_patient_privacy(request.model_dump(), subject="行业台账导入")
        if not isinstance(request.source_version, int) or request.source_version < 1:
            raise AccountingError("来源版本必须为正整数", 422)
        for field_name in (
            "source_system",
            "source_object",
            "external_id",
            "filename",
            "media_type",
            "mapping_version",
            "rule_version",
            "unit",
            "currency",
        ):
            if not str(getattr(request, field_name) or "").strip():
                raise AccountingError(f"导入信封缺少 {field_name}", 422)
        if not HEX.fullmatch(str(request.sha256 or "").lower()):
            raise AccountingError("原件 SHA-256 格式无效", 422)
        if not isinstance(request.size_bytes, int) or request.size_bytes < 0:
            raise AccountingError("原件大小无效", 422)
        _forbidden(request.rows)
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
        rows = self._validate_rows(request, book["period"])
        adopted = [row for row in rows if row["status"] == "adopted"]
        total = sum(row["amount_cents"] for row in adopted)
        evidence = {
            "book_id": book_id,
            "source": [
                request.source_system,
                request.source_object,
                request.external_id,
                request.source_version,
            ],
            "sha256": request.sha256.lower(),
            "mapping_version": request.mapping_version,
            "rule_version": request.rule_version,
            "unit": request.unit,
            "currency": request.currency,
            "rows": rows,
        }
        fingerprint = _digest(evidence)
        capability = "edit" if checked_scope else "review"
        with self.db.transaction(actor=actor) as conn:
            company_id = self.access.book(conn, actor, book_id, capability)["company_id"]
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, book_id, capability)
            if not checked_scope:
                self.access.company(conn, actor, book["company_id"], manage=True)
            if checked_scope:
                assert_sheet_open(conn, book)
                if not self._may_register(conn, actor, book) or company_id != book["company_id"]:
                    raise AccountingError("原表登记权限已变化，请重新核对", 403)
                if any(book[key] != checked_scope[key] for key in ("company_id", "period")):
                    raise AccountingError("单位或期间已变化，请重新核对原表", 409)
            latest = conn.execute(
                "SELECT * FROM fsc_import_envelopes WHERE book_id=? AND source_system=? "
                "AND source_object=? AND external_id=? ORDER BY source_version DESC LIMIT 1",
                (book_id, request.source_system, request.source_object, request.external_id),
            ).fetchone()
            if latest and int(latest["source_version"]) == request.source_version:
                if (
                    latest["sha256"] == request.sha256.lower()
                    and latest["fingerprint"] == fingerprint
                ):
                    return self._view(latest, replayed=True)
                if checked_scope:
                    raise AccountingError(
                        "本月此类原表已登记其他内容，请先复查原批次，未覆盖原记录", 409
                    )
                raise AccountingError("同一导入版本的内容或映射不一致，请提升版本号", 409)
            if latest and request.source_version < int(latest["source_version"]):
                raise AccountingError("导入信封版本已过期，请使用最新版本或提升版本号", 409)
            if checked_scope:
                from .industry_ledger import validate

                self._check_sheet_batch(conn, book_id, request, rows, latest, checked_scope)
                validate(self, conn, actor, book, request.source_object, rows)
            stamp = _now()
            if latest:
                conn.execute(
                    "UPDATE fsc_import_envelopes SET status='superseded',superseded_at=? WHERE id=?",
                    (stamp, latest["id"]),
                )
            envelope_id = uuid4().hex
            conn.execute(
                "INSERT INTO fsc_import_envelopes(id,firm_id,company_id,book_id,period,source_system,"
                "source_object,external_id,source_version,filename,media_type,sha256,size_bytes,"
                "mapping_version,rule_version,unit,currency,rows_json,row_count,adopted_count,total_cents,"
                "status,fingerprint,created_by,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    envelope_id,
                    actor.firm_id,
                    book["company_id"],
                    book_id,
                    book["period"],
                    request.source_system,
                    request.source_object,
                    request.external_id,
                    request.source_version,
                    request.filename,
                    request.media_type,
                    request.sha256.lower(),
                    request.size_bytes,
                    request.mapping_version,
                    request.rule_version,
                    request.unit,
                    request.currency,
                    json.dumps(rows, ensure_ascii=False),
                    len(rows),
                    len(adopted),
                    total,
                    "draft",
                    fingerprint,
                    actor.user_id,
                    stamp,
                ),
            )
            self._event(conn, envelope_id, "imported", actor, {"version": request.source_version})
            if checked_scope and latest:
                self._event(
                    conn,
                    envelope_id,
                    "sheet.revision",
                    actor,
                    {
                        "reason": checked_scope["reason"],
                        "previous_id": latest["id"],
                        "previous_sha256": latest["sha256"],
                    },
                )
            if checked_scope:
                from ..exception_pool.inspections import schedule

                schedule(conn, actor, book)
            if stored is not None:
                self._event(
                    conn,
                    envelope_id,
                    "sheet.original",
                    actor,
                    {"storage_key": stored["storage_key"]},
                )
                self.storage.retain(stored)
            row = conn.execute(
                "SELECT * FROM fsc_import_envelopes WHERE id=?", (envelope_id,)
            ).fetchone()
            return self._view(row)

    def _validate_rows(self, request: ImportEnvelopeWrite, period: str) -> list[dict[str, Any]]:
        if not isinstance(request.rows, list) or not request.rows:
            raise AccountingError("导入信封必须包含至少一行", 422)
        if len(request.rows) > 5000:
            raise AccountingError("单个导入信封最多 5000 行", 413)
        seen: set[str] = set()
        rows: list[dict[str, Any]] = []
        for index, item in enumerate(request.rows, start=1):
            if not isinstance(item, dict):
                raise AccountingError(f"第 {index} 行结构无效", 422)
            external_id = str(item.get("external_id") or "").strip()
            if not external_id:
                raise AccountingError(f"第 {index} 行缺少外部行 ID", 422)
            if external_id in seen:
                raise AccountingError(f"外部行 ID 重复：{external_id}", 422)
            seen.add(external_id)
            occurred = str(item.get("date") or "").strip()
            if not DATE.fullmatch(occurred):
                raise AccountingError(f"第 {index} 行日期无效", 422)
            if occurred[:7] != period:
                raise AccountingError(f"第 {index} 行日期不在账套期间内", 422)
            amount = item.get("amount_cents")
            if isinstance(amount, bool) or not isinstance(amount, int):
                raise AccountingError(f"第 {index} 行金额必须为整数分", 422)
            quantity = item.get("quantity_milli", 0)
            if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity < 0:
                raise AccountingError(f"第 {index} 行数量无效", 422)
            status = str(item.get("status") or "adopted")
            if status not in ROW_STATUS:
                raise AccountingError(f"第 {index} 行状态无效", 422)
            reason = str(item.get("reason") or "").strip()
            if status in {"excluded", "needs_review"} and not reason:
                raise AccountingError(f"第 {index} 行必须说明排除或待核对原因", 422)
            row_unit = str(item.get("unit") or request.unit)
            row_currency = str(item.get("currency") or request.currency)
            if row_unit != request.unit or row_currency != request.currency:
                raise AccountingError(f"第 {index} 行单位或币种与信封不一致", 422)
            target_kind = str(item.get("target_kind") or "").strip()
            target_id = str(item.get("target_id") or "").strip()
            if bool(target_kind) != bool(target_id):
                raise AccountingError(f"第 {index} 行贡献目标必须同时提供类型和标识", 422)
            rows.append(
                {
                    "row_number": index,
                    "external_id": external_id,
                    "date": occurred,
                    "amount_cents": amount,
                    "quantity_milli": quantity,
                    "status": status,
                    "reason": reason,
                    "unit": row_unit,
                    "currency": row_currency,
                    "target_kind": target_kind,
                    "target_id": target_id,
                    "raw": item.get("raw") if isinstance(item.get("raw"), dict) else {},
                }
            )
        return rows

    def confirm(self, actor, envelope_id: str, expected_version: int, *, expected_fingerprint=None):
        with self.db.transaction(actor=actor) as conn:
            company_id = self._row(conn, actor, envelope_id)["company_id"]
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            row = self._row(conn, actor, envelope_id)
            if row["source_system"] != "industry_original":
                self.access.company(conn, actor, row["company_id"], manage=True)
            if row["source_system"] == "industry_original":
                book = self.access.book(conn, actor, row["book_id"], "review")
                if row["created_by"] == actor.user_id:
                    raise AccountingError(
                        "原表登记人不能确认本人登记的草稿，请交由独立复核人核对", 403
                    )
                assert_sheet_open(conn, book)
                snapshot = self._registered(conn, actor, book, row["source_object"], envelope_id)
                if row["source_object"] == "property_prepaid" and snapshot.get("voucher_blocker"):
                    raise AccountingError(
                        snapshot["voucher_blocker"] + "，请更正该批次后再确认", 409
                    )
                if snapshot["registration"]["id"] != envelope_id or (
                    expected_fingerprint is not None and expected_fingerprint != row["fingerprint"]
                ):
                    raise AccountingError("原表版本已变化，请重新核对", 409)
                from .industry_ledger import validate

                validate(self, conn, actor, book, row["source_object"], self._rows(row))
                if snapshot["has_original"]:
                    from .sheet_vouchers import read_original

                    read_original(conn, self.storage, row)
                else:
                    self.access.company(conn, actor, row["company_id"], manage=True)
            if int(row["source_version"]) != int(expected_version):
                raise AccountingError("导入信封版本已变化，请重新读取", 409)
            if row["status"] != "draft":
                raise AccountingError("只有草稿导入信封可以确认", 409)
            if any(item["status"] == "needs_review" for item in self._rows(row)):
                raise AccountingError("仍有待核对行，不能确认导入信封", 409)
            stamp = _now()
            conn.execute(
                "UPDATE fsc_import_envelopes SET status='confirmed',confirmed_by=?,confirmed_at=? WHERE id=?",
                (actor.user_id, stamp, envelope_id),
            )
            self._event(conn, envelope_id, "confirmed", actor, {"version": expected_version})
            if row["source_system"] == "industry_original":
                from ..exception_pool.inspections import schedule

                schedule(conn, actor, book)
            return self._view(
                conn.execute(
                    "SELECT * FROM fsc_import_envelopes WHERE id=?", (envelope_id,)
                ).fetchone()
            )

    def list(self, actor, book_id: str, period: str | None = None):
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            sql = (
                "SELECT * FROM fsc_import_envelopes WHERE book_id=? AND firm_id=? AND company_id=?"
            )
            params: list[Any] = [book_id, actor.firm_id, book["company_id"]]
            if period:
                sql += " AND period=?"
                params.append(period)
            sql += " ORDER BY source_system,source_object,source_version DESC"
            rows = conn.execute(sql, tuple(params)).fetchall()
            return {"items": [self._view(row) for row in rows]}

    def recent(self, actor, limit: int = 20):
        with self.db.transaction(actor=actor) as conn:
            self.access.require_manager(conn, actor)
            rows = conn.execute(
                "SELECT e.*,co.name AS company_name,b.name AS book_name "
                "FROM fsc_import_envelopes e "
                "JOIN companies co ON co.id=e.company_id "
                "JOIN books b ON b.id=e.book_id "
                "WHERE e.firm_id=? ORDER BY e.created_at DESC,e.id DESC LIMIT ?",
                (actor.firm_id, max(1, min(int(limit), 50))),
            ).fetchall()
            return {
                "items": [
                    {
                        **self._view(row),
                        "company_name": row["company_name"],
                        "book_name": row["book_name"],
                    }
                    for row in rows
                ]
            }

    def detail(self, actor, envelope_id: str):
        with self.db.transaction(actor=actor) as conn:
            row = self._row(conn, actor, envelope_id)
            return {**self._view(row), "rows": self._rows(row)}

    def row_receipt(self, actor, envelope_id: str, row_number: int):
        with self.db.transaction(actor=actor) as conn:
            row = self._row(conn, actor, envelope_id)
            items = self._rows(row)
            item = next((entry for entry in items if entry["row_number"] == int(row_number)), None)
            if item is None:
                raise AccountingError("导入行不存在", 404)
            evidence = {
                "envelope_id": row["id"],
                "book_id": row["book_id"],
                "period": row["period"],
                "source_system": row["source_system"],
                "source_object": row["source_object"],
                "source_version": int(row["source_version"]),
                "sha256": row["sha256"],
                "mapping_version": row["mapping_version"],
                "rule_version": row["rule_version"],
                "row": item,
            }
            return {**evidence, "receipt_fingerprint": _digest(evidence)}

    def _check_sheet_batch(self, conn, bid, request, rows, latest, scope):
        if scope["replace_id"]:
            if (
                not latest
                or latest["id"] != scope["replace_id"]
                or latest["status"] not in ("draft", "confirmed")
            ):
                raise AccountingError("原批次已变化，请重新核对", 409)
            if conn.execute(
                "SELECT 1 FROM fsc_import_envelope_events WHERE envelope_id=? AND event='expense.sent'",
                (latest["id"],),
            ).fetchone():
                raise AccountingError("费用表已发起分摊，不能替换，请通过差异核对处理", 409)
            if latest["sha256"] == request.sha256:
                raise AccountingError("更正文件与原表相同", 409)
            if conn.execute(
                "SELECT 1 FROM fsc_import_envelope_events WHERE envelope_id=? AND event='sheet.drafts'",
                (latest["id"],),
            ).fetchone():
                raise AccountingError("原批次已经制单，不能替换，请按凭证调整流程办理", 409)

        from .industry_ledger import identity
        from .industry_period import SCHEDULES

        def business_key(item):
            raw = item["raw"]
            return identity(request.source_object, raw["group"], raw["industry"])

        check_business = request.source_object in SCHEDULES | {"taxi_ledger", "media_followup"}
        if check_business:
            names = {business_key(r) for r in rows}
            if len(names) != len(rows):
                raise AccountingError("表内项目或合同明细重复", 409)

        def key(item):
            ref = item["external_id"].casefold()
            if not re.fullmatch("row-[0-9]+", ref):
                return ("id", ref)
            return ("line", item["date"], item["amount_cents"], *item["raw"]["group"])

        seen = {key(item): item["raw"]["source_line"] for item in rows}
        for other in conn.execute(
            "SELECT rows_json,sha256 FROM fsc_import_envelopes WHERE book_id=? AND source_system='industry_original' "
            "AND source_object=? AND status IN ('draft','confirmed') AND id<>?",
            (bid, request.source_object, scope["replace_id"]),
        ):
            if other["sha256"] == request.sha256:
                raise AccountingError("同一原表重复登记，请查看已登记批次", 409)
            for item in self._rows(other):
                if check_business and business_key(item) in names:
                    raise AccountingError("项目或合同明细与同月其他批次重复，请核对原表", 409)
                if key(item) in seen:
                    raise AccountingError(
                        f"第 {seen[key(item)]} 行与同月其他批次重复，请核对原单号和明细", 409
                    )

    def _event(self, conn, envelope_id: str, event: str, actor, detail: dict):
        conn.execute(
            "INSERT INTO fsc_import_envelope_events(id,envelope_id,event,actor_id,at,detail_json) VALUES(?,?,?,?,?,?)",
            (
                uuid4().hex,
                envelope_id,
                event,
                actor.user_id,
                _now(),
                json.dumps(detail, ensure_ascii=False, sort_keys=True),
            ),
        )

    def _row(self, conn, actor, envelope_id: str):
        row = conn.execute(
            "SELECT * FROM fsc_import_envelopes WHERE id=? AND firm_id=?",
            (envelope_id, actor.firm_id),
        ).fetchone()
        if not row:
            raise AccountingError("导入信封不存在", 404)
        self.access.book(conn, actor, row["book_id"], "read")
        return row

    @staticmethod
    def _rows(row) -> list[dict]:
        value = row["rows_json"]
        return value if isinstance(value, list) else json.loads(value)

    @staticmethod
    def _view(row, replayed: bool = False):
        return {
            "id": row["id"],
            "book_id": row["book_id"],
            "company_id": row["company_id"],
            "period": row["period"],
            "source_system": row["source_system"],
            "source_object": row["source_object"],
            "external_id": row["external_id"],
            "source_version": int(row["source_version"]),
            "filename": row["filename"],
            "media_type": row["media_type"],
            "sha256": row["sha256"],
            "size_bytes": int(row["size_bytes"]),
            "mapping_version": row["mapping_version"],
            "rule_version": row["rule_version"],
            "unit": row["unit"],
            "currency": row["currency"],
            "row_count": int(row["row_count"]),
            "adopted_count": int(row["adopted_count"]),
            "total_cents": int(row["total_cents"]),
            "status": row["status"],
            "fingerprint": row["fingerprint"],
            "created_by": row["created_by"],
            "created_at": row["created_at"],
            "confirmed_by": row["confirmed_by"],
            "confirmed_at": row["confirmed_at"],
            "replayed": replayed,
        }
