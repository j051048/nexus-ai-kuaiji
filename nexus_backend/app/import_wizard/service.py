import hashlib
import json
from datetime import datetime, timedelta, timezone
from uuid import uuid4
from pydantic import Field, StrictStr, ValidationError

from ..accounting.access import AccessControl
from ..accounting.bank_imports import BankImportService, canonicalize_bank_account
from ..accounting.domain import AccountingError
from ..accounting.invariants import check_bank_columns
from ..accounting.models import ImportRequest, SourceRow, money_to_cents
from ..accounting.service import fingerprint, now
from ..security.redaction import mask_bank_account
from ..writeoff.bank_overlap import other_statements
from .batch import classify, compare_rows
from .models import PreviewRequest
from .parser import MAX_ROWS, convert_row, parse_file, parse_xlsx, validate_import_original
from .storage import ImportOriginalStore


_INCOME_HEADER_TOKENS = ("收入", "收款", "贷方", "转入", "进账", "入账", "income", "credit")
_EXPENSE_HEADER_TOKENS = ("支出", "付款", "借方", "转出", "扣款", "出账", "expense", "debit")


def _header_polarity(label: str) -> str | None:
    text = (label or "").strip().lower()
    if not text:
        return None
    has_in = any(tok in text for tok in _INCOME_HEADER_TOKENS)
    has_out = any(tok in text for tok in _EXPENSE_HEADER_TOKENS)
    if has_in and not has_out:
        return "income"
    if has_out and not has_in:
        return "expense"
    return None


def _validate_mapping_headers(
    table_headers: list[str],
    request: PreviewRequest,
    saved_profile: dict | None = None,
) -> None:
    """服务端防错校验：拦截收支列语义颠倒及复用旧映射时的表头列调换。"""
    cols = request.mapping.columns
    if request.mapping.amount_mode == "split":
        inc_idx = cols.get("income")
        exp_idx = cols.get("expense")
        if inc_idx is not None and 0 <= inc_idx < len(table_headers):
            if _header_polarity(table_headers[inc_idx]) == "expense":
                raise AccountingError(
                    f"列“{table_headers[inc_idx]}”语义为支出，不得映射为收入，请重新核对列映射",
                    422,
                )
        if exp_idx is not None and 0 <= exp_idx < len(table_headers):
            if _header_polarity(table_headers[exp_idx]) == "income":
                raise AccountingError(
                    f"列“{table_headers[exp_idx]}”语义为收入，不得映射为支出，请重新核对列映射",
                    422,
                )
    if saved_profile is not None:
        saved_headers = json.loads(saved_profile["headers_json"])
        for field, col_idx in cols.items():
            if col_idx >= len(table_headers):
                continue
            saved_name = saved_headers[col_idx] if col_idx < len(saved_headers) else None
            current_name = table_headers[col_idx]
            if saved_name is not None and saved_name.strip() != current_name.strip():
                raise AccountingError(
                    f"当前文件第 {col_idx + 1} 列表头“{current_name}”与保存格式“{saved_name}”不一致，"
                    "可能存在列顺序调整，请重新核对列映射后预览",
                    409,
                )


def dumped(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class WizardBatch(ImportRequest):
    """Validated server-side files have a separate bound from direct JSON imports."""

    source_name: StrictStr = Field(min_length=1, max_length=150)
    rows: list[SourceRow] = Field(min_length=1, max_length=MAX_ROWS)


class ImportWizardService:
    def __init__(self, db, storage, ledger=None, uploads=None):
        self.db, self.ledger = db, ledger
        self.access = AccessControl()
        self.storage = storage.clone(ImportOriginalStore)
        self.bank = BankImportService(db)
        self.uploads = uploads

    def _book(self, conn, actor, book_id, edit=False):
        book = self.access.book(conn, actor, book_id, "edit" if edit else "read")
        if edit and book["period_status"] != "open":
            raise AccountingError("该会计期间已关闭，不能继续导入", 403)
        return book

    def _company_of_book(self, actor, book_id):
        """Resolve the book's company up front for a company-scoped write lock."""
        with self.db.transaction(actor=actor) as conn:
            return self._book(conn, actor, book_id)["company_id"]

    def inspect_sheets(self, actor, book_id, filename, data):
        with self.db.transaction(actor=actor) as conn:
            self._book(conn, actor, book_id, True)
        if not filename or not filename.lower().endswith(".xlsx"):
            return {"filename": filename or "", "sheets": []}
        if not data or data[:2] != b"PK":
            raise AccountingError("仅支持CSV与.xlsx；旧版.xls请另存为.xlsx或CSV", 422)
        return {"filename": filename, "sheets": parse_xlsx(data, list_sheets=True)}

    def upload(self, actor, book_id, filename, data, sheet_name=None):
        with self.db.transaction(actor=actor) as conn:
            company_id = self._book(conn, actor, book_id, True)["company_id"]
        metadata, table = self.storage.put(filename, data, sheet_name=sheet_name)
        try:
            return self._record(actor, book_id, company_id, metadata, table)
        except Exception:
            self.storage.discard(metadata)
            raise

    def upload_stored(self, actor, book_id, stored, sheet_name=None):
        """两段式直传：校验已存原始件后登记，不再复制对象。"""
        with self.db.transaction(actor=actor) as conn:
            company_id = self._book(conn, actor, book_id, True)["company_id"]
        data = self.storage.read(stored)
        filename, media_type = validate_import_original(
            stored["filename"], stored["media_type"], data, sheet_name=sheet_name
        )
        metadata = {**stored, "filename": filename, "media_type": media_type}
        table = parse_file(filename, data, sheet_name=sheet_name)
        return self._record(actor, book_id, company_id, metadata, table)

    def upload_intent(self, actor, book_id, upload_id, sheet_name=None):
        if self.uploads is None:
            raise AccountingError("大文件直传尚未配置", 409)
        with self.db.transaction(actor=actor) as conn:
            self._book(conn, actor, book_id)
        stored = self.uploads.peek(actor, upload_id, "bank_import", allow_consumed=True)
        data = self.storage.read(stored)
        filename, media_type = validate_import_original(
            stored["filename"], stored["media_type"], data, sheet_name=sheet_name
        )
        table = parse_file(filename, data, sheet_name=sheet_name)
        return self.uploads.consume(
            actor,
            upload_id,
            "bank_import",
            book_id,
            lambda conn, metadata: self._record(
                actor,
                book_id,
                None,
                {**metadata, "filename": filename, "media_type": media_type},
                table,
                conn=conn,
            ),
        )

    def _record(self, actor, book_id, company_id, metadata, table, conn=None):
        if conn is None:
            with self.db.transaction(
                write=True, actor=actor, company_id=company_id, write_scope="company"
            ) as transaction:
                return self._record(actor, book_id, company_id, metadata, table, transaction)
        book = self._book(conn, actor, book_id, not metadata.get("_upload_replay"))
        if metadata.get("_upload_replay"):
            item = self._file(conn, book_id, metadata["id"])
            return self._upload_result(dict(item), json.loads(item["table_json"]))
        threshold = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        count = conn.execute(
            "SELECT COUNT(*) FROM bank_import_files WHERE book_id=? AND created_by=? AND created_at>?",
            (book_id, actor.user_id, threshold),
        ).fetchone()[0]
        if count >= 20:
            raise AccountingError("此账套每人每小时最多上传20个导入文件，请稍后重试", 429)
        conn.execute(
            "INSERT INTO bank_import_files(id,book_id,firm_id,company_id,storage_key,filename,media_type,sha256,size_bytes,table_json,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                metadata["id"],
                book_id,
                actor.firm_id,
                book["company_id"],
                metadata["storage_key"],
                metadata["filename"],
                metadata["media_type"],
                metadata["sha256"],
                metadata["size_bytes"],
                dumped(table),
                actor.user_id,
                now(),
            ),
        )
        result = self._upload_result(metadata, table)
        self.storage.retain(metadata)
        return result

    @staticmethod
    def _upload_result(metadata, table):
        return {
            "file_id": metadata["id"],
            "filename": metadata["filename"],
            "sha256": metadata["sha256"],
            "headers": table["headers"],
            "sample_rows": table["rows"][:5],
            "row_count": len(table["rows"]),
            "encoding": table["encoding"],
            "suggested_columns": table["suggested_columns"],
            "ambiguous_fields": table["ambiguous_fields"],
            "sheet_name": table.get("sheet_name"),
            "available_sheets": table.get("available_sheets", []),
        }

    def _file(self, conn, book_id, file_id):
        item = conn.execute(
            "SELECT * FROM bank_import_files WHERE id=? AND book_id=?", (file_id, book_id)
        ).fetchone()
        if not item:
            raise AccountingError("导入原件不存在或无权访问", 404)
        return item

    def _accessible_profiles(self, conn, actor, book, *, namespace=None, limit=200):
        """Return saved import profiles visible to actor inside same firm, company, and book purpose.

        Both SQLite and PostgreSQL enforce book-level authorization so a user granted
        only a single month cannot read or infer profiles from unauthorized prior books,
        and rehearsal books never share mappings with formal books.
        """
        purpose = book.get("purpose") or "formal"
        if namespace is None:
            records = conn.execute(
                "SELECT p.*, b.period AS book_period FROM bank_import_profiles p "
                "JOIN books b ON b.id=p.book_id AND b.firm_id=p.firm_id AND b.company_id=p.company_id "
                "WHERE p.firm_id=? AND p.company_id=? AND COALESCE(b.purpose,'formal')=? "
                "ORDER BY CASE WHEN p.book_id=? THEN 0 ELSE 1 END, p.created_at DESC, p.version DESC, p.id DESC LIMIT ?",
                (actor.firm_id, book["company_id"], purpose, book["id"], limit),
            ).fetchall()
        else:
            records = conn.execute(
                "SELECT p.*, b.period AS book_period FROM bank_import_profiles p "
                "JOIN books b ON b.id=p.book_id AND b.firm_id=p.firm_id AND b.company_id=p.company_id "
                "WHERE p.firm_id=? AND p.company_id=? AND COALESCE(b.purpose,'formal')=? AND p.namespace=? "
                "ORDER BY CASE WHEN p.book_id=? THEN 0 ELSE 1 END, p.created_at DESC, p.version DESC, p.id DESC LIMIT ?",
                (actor.firm_id, book["company_id"], purpose, namespace, book["id"], limit),
            ).fetchall()
        allowed_cache = {book["id"]: True}
        visible = []
        for row in records:
            bid = row["book_id"]
            if bid not in allowed_cache:
                try:
                    self.access.book(conn, actor, bid, "read")
                    allowed_cache[bid] = True
                except AccountingError:
                    allowed_cache[bid] = False
            if allowed_cache[bid]:
                visible.append(row)
        return visible

    def profiles(self, actor, book_id):
        with self.db.transaction(actor=actor) as conn:
            book = self._book(conn, actor, book_id, True)
            records = self._accessible_profiles(conn, actor, book, limit=200)
            latest = []
            seen: set[tuple[str, str]] = set()
            for row in records:
                key = (row["namespace"], row["bank_account"])
                if key in seen:
                    continue
                seen.add(key)
                latest.append(row)
                if len(latest) >= 50:
                    break
            mask_counts: dict[tuple[str, str], int] = {}
            for row in latest:
                mk = (row["namespace"], mask_bank_account(row["bank_account"]))
                mask_counts[mk] = mask_counts.get(mk, 0) + 1
            bank_names = {
                r["id"]: r["name"]
                for r in conn.execute(
                    "SELECT id, name FROM bank_accounts WHERE book_id=? AND active IS TRUE",
                    (book_id,),
                ).fetchall()
            }

            def _label(row) -> str:
                canonical = row["bank_account"]
                masked = mask_bank_account(canonical)
                period = row["book_period"] if "book_period" in row.keys() else ""
                alias = bank_names.get(canonical)
                if alias:
                    return f"{alias}（{masked}）"
                if mask_counts.get((row["namespace"], masked), 0) > 1:
                    prefix = canonical[:4] if len(canonical) >= 8 and canonical.isdigit() else ""
                    tag = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:4]
                    base_label = f"{prefix}****{canonical[-4:]}" if prefix else masked
                    return f"{base_label}（{period or '账户'} · #{tag}）"
                return f"{masked}（{period}）" if period else masked

            return {
                "profiles": [
                    {
                        "id": row["id"],
                        "namespace": row["namespace"],
                        "bank_account": mask_bank_account(row["bank_account"]),
                        "account_label": _label(row),
                        "headers": json.loads(row["headers_json"]),
                        "mapping": json.loads(row["mapping_json"]),
                        "version": row["version"],
                        "reused_from_book_id": None
                        if row["book_id"] == book_id
                        else row["book_id"],
                    }
                    for row in latest
                ]
            }

    def _resolve_profile(
        self, conn, actor, book, profile_id: str, namespace: str, claimed_account: str
    ):
        purpose = book.get("purpose") or "formal"
        row = conn.execute(
            "SELECT p.*, COALESCE(b.purpose,'formal') AS book_purpose "
            "FROM bank_import_profiles p "
            "JOIN books b ON b.id=p.book_id AND b.firm_id=p.firm_id AND b.company_id=p.company_id "
            "WHERE p.id=? AND p.firm_id=? AND p.company_id=?",
            (profile_id, actor.firm_id, book["company_id"]),
        ).fetchone()
        if not row or row["book_purpose"] != purpose:
            raise AccountingError("所选保存格式不存在或无权访问", 403)
        if row["book_id"] != book["id"]:
            try:
                self.access.book(conn, actor, row["book_id"], "read")
            except AccountingError:
                raise AccountingError(
                    "所选保存格式所属账套权限已失效，请重新选择或输入完整账号", 403
                ) from None
        if row["namespace"] != namespace:
            raise AccountingError("所选保存格式与当前来源标识不匹配，请重新选择", 409)
        canonical = row["bank_account"]
        if claimed_account and claimed_account not in {canonical, mask_bank_account(canonical)}:
            raise AccountingError("所选保存格式与当前银行账号不匹配，请重新确认账户", 409)
        return canonical

    def _resolve_bank_account(
        self, conn, actor, book, request: PreviewRequest
    ) -> tuple[str, dict | None]:
        """Resolve an authorized profile_id or masked label to a canonical bank_account.

        Ambiguous or unmatched masked labels are rejected so masked strings are never
        written into deduplication keys. Also returns resolution metadata so confirm()
        can re-verify implicit masked authorization and detect newly introduced ambiguity.
        """
        if request.profile_id:
            canonical = self._resolve_profile(
                conn, actor, book, request.profile_id, request.namespace, request.bank_account
            )
            profile_row = conn.execute(
                "SELECT id, book_id, version, headers_json, mapping_json FROM bank_import_profiles WHERE id=?",
                (request.profile_id,),
            ).fetchone()
            return canonical, {
                "mode": "profile_id",
                "profile_id": request.profile_id,
                "source_book_id": profile_row["book_id"] if profile_row else None,
                "profile_version": int(profile_row["version"]) if profile_row else None,
                "masked_input": request.bank_account,
                "profile_row": dict(profile_row) if profile_row else None,
            }
        bank_account = request.bank_account
        if "*" not in bank_account:
            return canonicalize_bank_account(bank_account), None
        visible = self._accessible_profiles(
            conn, actor, book, namespace=request.namespace, limit=200
        )
        matched_rows = [
            row for row in visible if mask_bank_account(row["bank_account"]) == bank_account
        ]
        matched = sorted({row["bank_account"] for row in matched_rows})
        if len(matched) == 1:
            chosen = matched_rows[0]
            return matched[0], {
                "mode": "masked",
                "profile_id": chosen["id"],
                "source_book_id": chosen["book_id"],
                "masked_input": bank_account,
            }
        if len(matched) > 1:
            raise AccountingError(
                "脱敏尾号对应多个已保存银行账户，请先明确选择对应格式或输入完整银行账号后重新预览",
                409,
            )
        raise AccountingError(
            "未找到与该脱敏账号对应的已授权银行账户，请输入完整银行账号后重新预览",
            422,
        )

    def _rows(self, conn, actor, book, item, request):
        table = json.loads(item["table_json"])
        if request.sheet_name and table.get("sheet_name") != request.sheet_name:
            raise AccountingError(
                "预览指定的工作表与上传文件页签不一致，请重新选择工作表并预览", 409
            )
        if any(column >= len(table["headers"]) for column in request.mapping.columns.values()):
            raise AccountingError("映射列超出文件实际列数", 422)
        saved_profile = None
        if request.profile_id:
            prow = conn.execute(
                "SELECT headers_json, mapping_json FROM bank_import_profiles WHERE id=?",
                (request.profile_id,),
            ).fetchone()
            saved_profile = dict(prow) if prow else None
        _validate_mapping_headers(table["headers"], request, saved_profile=saved_profile)
        sheet_name = table.get("sheet_name")
        other = other_statements(conn, book, "wizard")
        output, seen, seen_facts = [], {}, set()
        for number, raw in enumerate(table["rows"], 2):
            errors, warnings, source, status = [], [], None, "new"
            try:
                check_bank_columns(
                    dict(zip(table["headers"], raw, strict=True)), request.bank_account
                )
                source_row, generated = convert_row(
                    raw, request.mapping, item["sha256"], number, sheet_name=sheet_name
                )
                source = source_row.model_dump()
                if source_row.date[:7] != book["period"]:
                    errors.append("交易日期不属于当前会计期间")
                digest = fingerprint(
                    source_row.model_dump(exclude={"external_id", "stable_transaction_id"})
                )
                stable = source_row.stable_transaction_id
                if f"{request.bank_account}|{stable}" in other:
                    errors.append("其他入口已登记相同账号与流水号，请核对原件，勿重复导入")
                if generated:
                    warnings.append(
                        "缺银行交易号，仅同一文件同一行可幂等；换文件或排序后须人工辨别相似流水"
                    )
                previous = seen.get(stable)
                existing = conn.execute(
                    "SELECT source_id,content_fingerprint FROM bank_import_keys WHERE book_id=? AND namespace=? AND bank_account=? AND stable_transaction_id=?",
                    (book["id"], request.namespace, request.bank_account, stable),
                ).fetchone()
                if previous:
                    status = "duplicate" if previous == digest else "conflict"
                elif existing:
                    status = (
                        "duplicate" if existing["content_fingerprint"] == digest else "conflict"
                    )
                else:
                    elsewhere = (
                        conn.execute(
                            "SELECT accounting.bank_identity_elsewhere(?,?,?,?)",
                            (book["id"], request.namespace, request.bank_account, stable),
                        ).fetchone()[0]
                        if self.db.is_postgres
                        else conn.execute(
                            "SELECT 1 FROM bank_import_keys WHERE firm_id=? AND company_id=? AND book_id<>? AND namespace=? AND bank_account=? AND stable_transaction_id=?",
                            (
                                actor.firm_id,
                                book["company_id"],
                                book["id"],
                                request.namespace,
                                request.bank_account,
                                stable,
                            ),
                        ).fetchone()
                        is not None
                    )
                    if elsewhere:
                        errors.append("该企业其他账套已有同一交易号，请联系会计核对")
                    similar = conn.execute(
                        "SELECT 1 FROM sources s LEFT JOIN bank_import_keys k ON k.source_id=s.id AND k.book_id=s.book_id WHERE s.book_id=? AND s.source_kind='bank' AND s.date=? AND s.direction=? AND s.amount_cents=? AND s.counterparty=? AND (k.bank_account=? OR k.source_id IS NULL) AND NOT EXISTS(SELECT 1 FROM bank_source_dispositions d WHERE d.source_id=s.id AND d.book_id=s.book_id) LIMIT 1",
                        (
                            book["id"],
                            source_row.date,
                            source_row.direction,
                            money_to_cents(source_row.amount),
                            source_row.counterparty,
                            request.bank_account,
                        ),
                    ).fetchone()
                    if similar:
                        warnings.append(
                            "存在同日期、金额、方向和交易对方的流水；导入后会计须辨别是否独立交易"
                        )
                if status == "conflict":
                    errors.append("同一交易号对应不同内容，整批禁止确认")
                facts = (
                    source_row.date,
                    source_row.amount,
                    source_row.direction,
                    source_row.counterparty,
                )
                if facts in seen_facts and status == "new":
                    warnings.append(
                        "本文件有同日期、金额、方向和交易对方的其他交易号，导入后须辨别是否独立交易"
                    )
                seen_facts.add(facts)
                seen[stable] = digest
            except ValidationError as error:
                labels = {
                    "external_id": "流水编号",
                    "stable_transaction_id": "银行交易号",
                    "date": "日期",
                    "description": "摘要",
                    "counterparty": "交易对方",
                    "amount": "金额",
                    "direction": "收入支出方向",
                    "evidence_ref": "凭据引用",
                }
                for problem in error.errors():
                    label = labels.get(str(problem["loc"][-1]), "字段")
                    if problem["type"] == "string_too_long":
                        errors.append(f"{label}过长，最多{problem['ctx']['max_length']}字")
                    elif problem["type"] == "string_too_short":
                        errors.append(f"{label}不能为空")
                    else:
                        errors.append(
                            label + "：" + problem["msg"].removeprefix("Value error, ")[:180]
                        )
            except ValueError as error:
                errors.append(str(error).split("\n")[0][:200])
            positions = table.get("row_positions", [])
            position = positions[number - 2] if number - 2 < len(positions) else number
            output.append(
                {
                    "line": number,
                    "original_position": position,
                    "raw": raw,
                    "source": source,
                    "status": "error" if errors else status,
                    "errors": errors,
                    "warnings": warnings,
                }
            )
        return output, classify(output)

    def _require_latest(self, conn, book_id, preview_id):
        previous = (
            "payload_json::jsonb->'request'->>'previous_preview_id'"
            if self.db.is_postgres
            else "json_extract(payload_json,'$.request.previous_preview_id')"
        )
        if conn.execute(
            f"SELECT 1 FROM bank_import_previews WHERE book_id=? AND {previous}=? LIMIT 1",
            (book_id, preview_id),
        ).fetchone():
            raise AccountingError("该预览已有更正版本，请使用最新复验结果", 409)

    def _compare(self, conn, actor, book_id, item, request, rows):
        parent = conn.execute(
            "SELECT * FROM bank_import_previews WHERE book_id=? AND id=? AND created_by=?",
            (book_id, request.previous_preview_id, actor.user_id),
        ).fetchone()
        if not parent:
            raise AccountingError("原预览不存在或无权复验", 404)
        old = json.loads(parent["payload_json"])
        original = self._file(conn, book_id, parent["file_id"])
        self.storage.read(original)
        headers = json.loads(item["table_json"])["headers"]
        if (
            fingerprint(old) != parent["fingerprint"]
            or old["request"]["namespace"] != request.namespace
            or old["request"]["bank_account"] != request.bank_account
            or old["request"]["mapping"] != request.mapping.model_dump()
            or json.loads(original["table_json"])["headers"] != headers
        ):
            raise AccountingError("原预览、来源、账号、表头或字段对应已变化，请重新核对", 409)
        return {
            "previous_file_id": original["id"],
            "previous_sha256": original["sha256"],
            "previous_count": len(old["rows"]),
            **compare_rows(old["rows"], rows, headers, request.mapping.columns),
        }

    def preview(self, actor, book_id, request: PreviewRequest):
        company_id = self._company_of_book(actor, book_id)
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            book = self._book(conn, actor, book_id, True)
            item = self._file(conn, book_id, request.file_id)
            self.storage.read(item)
            canonical_account, resolution_meta = self._resolve_bank_account(
                conn, actor, book, request
            )
            effective_request = (
                request.model_copy(update={"bank_account": canonical_account})
                if canonical_account != request.bank_account
                else request
            )
            rows, amounts = self._rows(conn, actor, book, item, effective_request)
            changes = None
            if request.previous_preview_id:
                self._require_latest(conn, book_id, request.previous_preview_id)
                changes = self._compare(conn, actor, book_id, item, effective_request, rows)
            totals = amounts["new"]
            identifier = uuid4().hex
            table_meta = json.loads(item["table_json"])
            resolution_clean = (
                {k: v for k, v in resolution_meta.items() if k != "profile_row"}
                if resolution_meta
                else None
            )
            payload = {
                "request": effective_request.model_dump(),
                "rows": rows,
                "totals": totals,
                "parser_version": 2,
                "sha256": item["sha256"],
                "sheet_name": table_meta.get("sheet_name"),
                "header_fingerprint": fingerprint(table_meta["headers"]),
                "period": book["period"],
                "amounts": amounts,
                "changes": changes,
                **({"account_resolution": resolution_clean} if resolution_clean else {}),
            }
            conn.execute(
                "INSERT INTO bank_import_previews(id,book_id,firm_id,company_id,file_id,payload_json,fingerprint,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    identifier,
                    book_id,
                    actor.firm_id,
                    book["company_id"],
                    item["id"],
                    dumped(payload),
                    fingerprint(payload),
                    actor.user_id,
                    now(),
                ),
            )
            return {
                "id": identifier,
                "rows": rows,
                "totals": totals,
                "amounts": amounts,
                "changes": changes,
                "same_file_count": sum(r.get("duplicate_kind") == "same_file" for r in rows),
                "historical_count": sum(r.get("duplicate_kind") == "historical" for r in rows),
                "error_count": sum(bool(row["errors"]) for row in rows),
                "new_count": sum(row["status"] == "new" for row in rows),
                "duplicate_count": sum(row["status"] == "duplicate" for row in rows),
                "company_name": book["company_name"],
                "period": book["period"],
                "namespace": request.namespace,
                "bank_account": request.bank_account,
            }

    def confirm(self, actor, book_id, preview_id, remember=False):
        company_id = self._company_of_book(actor, book_id)
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            book = self._book(conn, actor, book_id, True)
            preview = conn.execute(
                "SELECT * FROM bank_import_previews WHERE id=? AND book_id=?", (preview_id, book_id)
            ).fetchone()
            if not preview:
                raise AccountingError("预览不存在或无权访问", 404)
            prior = conn.execute(
                "SELECT result_json FROM bank_import_confirmations WHERE preview_id=? AND book_id=?",
                (preview_id, book_id),
            ).fetchone()
            if prior:
                return {**json.loads(prior[0]), "replayed": True}
            self._require_latest(conn, book_id, preview_id)
            payload = json.loads(preview["payload_json"])
            request = PreviewRequest(**payload["request"])
            if "*" in request.bank_account:
                raise AccountingError(
                    "该预览包含未解析的脱敏账号，无法确认导入，请明确选择银行账户后重新预览",
                    409,
                )
            if request.profile_id:
                canonical = self._resolve_profile(
                    conn, actor, book, request.profile_id, request.namespace, request.bank_account
                )
                if canonical != request.bank_account:
                    raise AccountingError("所选保存格式与预览账户不一致，请重新预览", 409)
                res = (
                    payload.get("account_resolution")
                    if isinstance(payload.get("account_resolution"), dict)
                    else {}
                )
                bound_ver = res.get("profile_version")
                if bound_ver is not None:
                    latest_ver = conn.execute(
                        "SELECT MAX(version) FROM bank_import_profiles WHERE firm_id=? AND company_id=? AND namespace=? AND bank_account=?",
                        (actor.firm_id, book["company_id"], request.namespace, canonical),
                    ).fetchone()[0]
                    if latest_ver is not None and int(latest_ver) > int(bound_ver):
                        raise AccountingError("所选银行映射格式已升级，请使用最新格式重新预览", 409)
            elif isinstance(payload.get("account_resolution"), dict):
                res = payload["account_resolution"]
                if res.get("mode") == "masked":
                    source_book_id = res.get("source_book_id")
                    if source_book_id and source_book_id != book["id"]:
                        try:
                            self.access.book(conn, actor, source_book_id, "read")
                        except AccountingError:
                            raise AccountingError(
                                "预览所依赖的历史银行映射账套权限已失效，请重新选择账户或输入完整账号",
                                403,
                            ) from None
                    masked_req = request.model_copy(
                        update={"bank_account": res.get("masked_input", ""), "profile_id": None}
                    )
                    recheck_canonical, _ = self._resolve_bank_account(conn, actor, book, masked_req)
                    if recheck_canonical != request.bank_account:
                        raise AccountingError(
                            "预览后脱敏尾号对应银行账户已发生变化，请明确选择账户后重新预览", 409
                        )
            item = self._file(conn, book_id, request.file_id)
            self.storage.read(item)
            # 若同账套同原件在本次预览之后已被同一操作人切换工作表并生成新预览，使原旧预览失效
            newer_same_file = conn.execute(
                "SELECT p.id, p.file_id, p.payload_json FROM bank_import_previews p "
                "JOIN bank_import_files f ON f.id=p.file_id AND f.book_id=p.book_id "
                "WHERE p.book_id=? AND f.sha256=? AND p.created_by=? AND p.id<>? AND p.created_at>=? "
                "ORDER BY p.created_at DESC, p.id DESC LIMIT 20",
                (book_id, item["sha256"], preview["created_by"], preview_id, preview["created_at"]),
            ).fetchall()
            for cand in newer_same_file:
                if cand["file_id"] == preview["file_id"]:
                    continue
                cand_payload = json.loads(cand["payload_json"])
                if cand_payload.get("sheet_name") != payload.get("sheet_name"):
                    raise AccountingError(
                        "该工作簿已重新选择工作表并生成新预览，原工作表旧预览已失效，请确认最新预览",
                        409,
                    )
            if any(row["errors"] for row in payload["rows"]):
                raise AccountingError("预览存在错误，请修正后重新预览，不能跳过错误行", 409)
            if (
                fingerprint(payload) != preview["fingerprint"]
                or request.file_id != preview["file_id"]
            ):
                raise AccountingError("预览与原件不符，请重新预览", 409)
            current_rows, amounts = self._rows(conn, actor, book, item, request)
            if any(row["errors"] for row in current_rows):
                raise AccountingError("预览后交易身份或内容已变化，请重新核对；整批未导入", 409)
            changes = None
            if request.previous_preview_id:
                changes = self._compare(conn, actor, book_id, item, request, current_rows)
            if payload.get("parser_version") == 1:
                # Old immutable previews predate the duplicate subtypes.
                classify(payload["rows"])
            elif (
                payload.get("parser_version") != 2
                or payload["sha256"] != item["sha256"]
                or payload["period"] != book["period"]
                or payload["changes"] != changes
                or payload["amounts"] != amounts
            ):
                raise AccountingError("预览依据或金额已变化，请重新预览，整批未导入", 409)
            if current_rows != payload["rows"] or amounts["new"] != payload["totals"]:
                raise AccountingError("预览后流水状态已变化，请重新预览，整批未导入", 409)
            imported_request = WizardBatch(
                source_name=item["filename"],
                namespace=request.namespace,
                bank_account=request.bank_account,
                rows=[SourceRow(**row["source"]) for row in payload["rows"]],
            )
            result = self.bank.import_in_transaction(conn, actor, book, imported_request)
            result = {**result, "book_id": book_id, "preview_id": preview_id, "file_id": item["id"]}
            for row in payload["rows"]:
                identity = conn.execute(
                    "SELECT source_id FROM bank_import_keys WHERE book_id=? AND namespace=? AND bank_account=? AND stable_transaction_id=?",
                    (
                        book_id,
                        request.namespace,
                        request.bank_account,
                        row["source"]["stable_transaction_id"],
                    ),
                ).fetchone()
                conn.execute(
                    "INSERT INTO bank_import_source_files(preview_id,file_id,book_id,firm_id,company_id,source_id,row_number) VALUES(?,?,?,?,?,?,?)",
                    (
                        preview_id,
                        item["id"],
                        book_id,
                        actor.firm_id,
                        book["company_id"],
                        identity[0],
                        row["line"],
                    ),
                )
            conn.execute(
                "INSERT INTO bank_import_confirmations(preview_id,book_id,firm_id,company_id,result_json,created_by,created_at) VALUES(?,?,?,?,?,?,?)",
                (
                    preview_id,
                    book_id,
                    actor.firm_id,
                    book["company_id"],
                    dumped(result),
                    actor.user_id,
                    now(),
                ),
            )
            if remember:
                version = conn.execute(
                    "SELECT COALESCE(MAX(version),0)+1 FROM bank_import_profiles WHERE book_id=? AND namespace=? AND bank_account=?",
                    (book_id, request.namespace, request.bank_account),
                ).fetchone()[0]
                conn.execute(
                    "INSERT INTO bank_import_profiles(id,book_id,firm_id,company_id,namespace,bank_account,version,headers_json,mapping_json,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        uuid4().hex,
                        book_id,
                        actor.firm_id,
                        book["company_id"],
                        request.namespace,
                        request.bank_account,
                        version,
                        dumped(json.loads(item["table_json"])["headers"]),
                        dumped(request.mapping.model_dump()),
                        actor.user_id,
                        now(),
                    ),
                )
            conn.execute(
                "INSERT INTO audit_events(firm_id,book_id,user_id,action,object_id,details,created_at) VALUES(?,?,?,?,?,?,?)",
                (
                    actor.firm_id,
                    book_id,
                    actor.user_id,
                    "source.import.wizard",
                    preview_id,
                    dumped(
                        {
                            "file_sha256": item["sha256"],
                            "parser_version": payload["parser_version"],
                            "previous_preview_id": request.previous_preview_id,
                            "amounts": amounts,
                            **result,
                        }
                    ),
                    now(),
                ),
            )
            return result

    def original(self, actor, book_id, file_id):
        with self.db.transaction(actor=actor) as conn:
            self._book(conn, actor, book_id)
            item = self._file(conn, book_id, file_id)
            data = self.storage.read(item)
            return {"data": data, "filename": item["filename"], "media_type": item["media_type"]}

    def evidence(self, actor, book_id, source_id):
        with self.db.transaction(actor=actor) as conn:
            self._book(conn, actor, book_id)
            if not conn.execute(
                "SELECT 1 FROM sources WHERE id=? AND book_id=?", (source_id, book_id)
            ).fetchone():
                raise AccountingError("来源不存在或无权访问", 404)
            records = conn.execute(
                "SELECT f.id,f.filename,f.sha256,f.size_bytes,f.table_json,p.payload_json,l.row_number FROM bank_import_source_files l JOIN bank_import_files f ON f.id=l.file_id AND f.book_id=l.book_id JOIN bank_import_previews p ON p.id=l.preview_id AND p.book_id=l.book_id WHERE l.source_id=? AND l.book_id=? ORDER BY f.created_at DESC,f.id LIMIT 20",
                (source_id, book_id),
            ).fetchall()
            return {
                "originals": [
                    {
                        "file_id": r["id"],
                        "filename": r["filename"],
                        "sha256": r["sha256"],
                        "sheet_name": json.loads(r["table_json"]).get("sheet_name"),
                        "row_number": r["row_number"],
                        "original_position": next(
                            (
                                line.get("original_position", line["line"])
                                for line in json.loads(r["payload_json"])["rows"]
                                if line["line"] == r["row_number"]
                            ),
                            r["row_number"],
                        ),
                        "headers": json.loads(r["table_json"])["headers"],
                        "raw": next(
                            (
                                line["raw"]
                                for line in json.loads(r["payload_json"])["rows"]
                                if line["line"] == r["row_number"]
                            ),
                            [],
                        ),
                        "normalized": next(
                            (
                                line["source"]
                                for line in json.loads(r["payload_json"])["rows"]
                                if line["line"] == r["row_number"]
                            ),
                            None,
                        ),
                        "mapping": json.loads(r["payload_json"])["request"]["mapping"],
                    }
                    for r in records
                ]
            }
