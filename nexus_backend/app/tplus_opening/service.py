"""D2 T+ opening migration: templates, raw uploads, versioned verification, frozen receipts.

This domain only prepares and freezes opening-migration data; it never writes the
current ledger balances, vouchers, approval or posting state.
"""

import csv
import hashlib
import io
import json
import re
from datetime import date
from decimal import Decimal
from uuid import uuid4

from app.accounting.access import AccessControl
from app.accounting.domain import AccountingError
from app.accounting.service import fingerprint, now
from app.ledgers.service import LedgersService
from ..legacy_migration.normalization import MAX_BYTES, inspect_file, signed_cents
from ..legacy_migration.service import LegacyMigrationService
from .models import (
    BATCH_STATUS_LABELS,
    CATEGORIES,
    CATEGORY_LABELS,
    REQUIRED_CATEGORIES,
    SEVERITY_LABELS,
    TEMPLATES,
    VERSION_RESULT_LABELS,
)

MAX_RECORDS = 50_000
CODE_RE = re.compile(r"^\d+(\.\d+){0,3}$")
ACCOUNT_KINDS = {"资产", "负债", "权益", "成本", "损益", "共同"}
DIRECTIONS = {"借", "贷"}
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
OPEN_ITEM_KINDS = {"应收", "应付", "预收", "预付"}
CONTRACT_KINDS = {"合同", "租赁"}
RATE_RE = re.compile(r"^\d{1,3}(\.\d{1,4})?%?$")


def _encode(value):
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def _money_text(cents: int) -> str:
    return f"{cents // 100}.{cents % 100:02d}"


class TplusOpeningService:
    def __init__(self, db, storage):
        self.db = db
        self.storage = storage
        self.access = AccessControl()
        self.ledgers = LedgersService(db)
        self.legacy = LegacyMigrationService(db, storage)

    # ------------------------------------------------------------------ scope
    def _scope(self, conn, actor, book_id, capability="read"):
        self.access.require_user(conn, actor.user_id)
        self.access.book(conn, actor, book_id, capability)
        _book, _ledger_id, target, _manager = self.legacy.target_context(conn, actor, book_id)
        return target

    def _batch_row(self, conn, actor, batch_id, capability="read"):
        row = conn.execute(
            "SELECT * FROM tplus_opening_batches WHERE id=? AND firm_id=?",
            (batch_id, actor.firm_id),
        ).fetchone()
        if not row:
            raise AccountingError("T+ 期初迁移批次不存在或无权访问", 404)
        target = self._scope(conn, actor, row["book_id"], capability)
        if row["company_id"] != target["company_id"]:
            raise AccountingError("T+ 期初迁移批次不存在或无权访问", 404)
        return row, target

    @staticmethod
    def _ensure_period_open(target):
        if target.get("period_status") != "open":
            raise AccountingError("账套当前期间非开放状态，不能进行 T+ 期初迁移", 409)

    @staticmethod
    def _ensure_company_scope(company_id, target):
        if target["company_id"] != company_id:
            raise AccountingError("账套所属企业已变化，请刷新后重试", 409)

    @staticmethod
    def _ensure_unfrozen(row):
        if row["status"] == "frozen":
            raise AccountingError("迁移批次已冻结，回执不可修改；如需更正请新建批次", 409)

    @staticmethod
    def _batch_view(row):
        value = dict(row)
        value["status_label"] = BATCH_STATUS_LABELS.get(row["status"], row["status"])
        return value

    @staticmethod
    def _version_summary(row):
        return {
            "id": row["id"],
            "batch_id": row["batch_id"],
            "version": row["version"],
            "source_fingerprint": row["source_fingerprint"],
            "snapshot_sha256": row["snapshot_sha256"],
            "result": row["result"],
            "result_label": VERSION_RESULT_LABELS.get(row["result"], row["result"]),
            "blocking_count": row["blocking_count"],
            "warning_count": row["warning_count"],
            "record_count": row["record_count"],
            "created_by": row["created_by"],
            "created_at": row["created_at"],
        }

    def _version_detail(self, conn, row):
        value = self._version_summary(row)
        value["report"] = json.loads(row["report_json"])
        value["differences"] = [
            {
                "id": item["id"],
                "category": item["category"],
                "external_key": item["external_key"],
                "check_code": item["check_code"],
                "severity": item["severity"],
                "severity_label": SEVERITY_LABELS.get(item["severity"], item["severity"]),
                "message": item["message"],
                "row_number": item["row_number"],
                "details": json.loads(item["details_json"]),
            }
            for item in conn.execute(
                "SELECT * FROM tplus_opening_differences WHERE version_id=? "
                "ORDER BY CASE severity WHEN 'blocking' THEN 0 ELSE 1 END, category, row_number, id",
                (row["id"],),
            ).fetchall()
        ]
        return value

    def _detail(self, conn, actor, target, batch_row, version=None):
        batch_id = batch_row["id"]
        uploads = [
            {
                "id": item["id"],
                "category": item["category"],
                "category_label": CATEGORY_LABELS.get(item["category"], item["category"]),
                "filename": item["filename"],
                "sha256": item["sha256"],
                "size_bytes": item["size_bytes"],
                "media_type": item["media_type"],
                "upload_key": item["upload_key"],
                "uploaded_by": item["uploaded_by"],
                "uploaded_at": item["uploaded_at"],
            }
            for item in conn.execute(
                "SELECT * FROM tplus_opening_uploads WHERE batch_id=? ORDER BY uploaded_at, id",
                (batch_id,),
            ).fetchall()
        ]
        active = {
            item["category"]: {
                "upload_id": item["upload_id"],
                "filename": item["filename"],
                "sha256": item["sha256"],
                "size_bytes": item["size_bytes"],
            }
            for item in conn.execute(
                "SELECT f.category, u.id AS upload_id, u.filename, u.sha256, u.size_bytes "
                "FROM tplus_opening_files f JOIN tplus_opening_uploads u ON u.id=f.upload_id "
                "WHERE f.batch_id=? ORDER BY f.category",
                (batch_id,),
            ).fetchall()
        }
        version_rows = conn.execute(
            "SELECT * FROM tplus_opening_versions WHERE batch_id=? ORDER BY version DESC",
            (batch_id,),
        ).fetchall()
        versions = [self._version_summary(item) for item in version_rows]
        target_version = version
        if target_version is None and version_rows:
            target_version = version_rows[0]["version"]
        version_detail = None
        if target_version is not None:
            found = next((item for item in version_rows if item["version"] == target_version), None)
            if found is None:
                raise AccountingError("T+ 期初迁移版本不存在", 404)
            version_detail = self._version_detail(conn, found)
        receipt_row = conn.execute(
            "SELECT * FROM tplus_opening_receipts WHERE batch_id=?", (batch_id,)
        ).fetchone()
        receipt = dict(receipt_row) if receipt_row else None
        permissions = {
            "edit": bool(
                batch_row["status"] != "frozen" and self._book_can(conn, actor, batch_row, "edit")
            ),
            "review": bool(
                batch_row["status"] != "frozen" and self._book_can(conn, actor, batch_row, "review")
            ),
        }
        independent = actor.user_id != batch_row["created_by"] and not any(
            item["created_by"] == actor.user_id for item in version_rows
        )
        permissions["can_freeze"] = bool(
            batch_row["status"] != "frozen"
            and batch_row["latest_version"] >= 1
            and permissions["review"]
            and independent
            and version_rows
            and version_rows[0]["result"] == "ready"
            and version_rows[0]["blocking_count"] == 0
        )
        return {
            "target": target,
            "batch": self._batch_view(batch_row),
            "uploads": uploads,
            "active_files": active,
            "versions": versions,
            "version": version_detail,
            "receipt": receipt,
            "permissions": permissions,
            "categories": [
                {
                    "category": category,
                    "label": CATEGORY_LABELS[category],
                    "required": category in REQUIRED_CATEGORIES,
                    "provided": category in active,
                }
                for category in CATEGORIES
            ],
        }

    def _book_can(self, conn, actor, batch_row, capability):
        try:
            book = self.access.book(conn, actor, batch_row["book_id"], capability)
        except AccountingError:
            return False
        return bool(book)

    def _event(self, conn, batch_row, actor_id, action, details):
        conn.execute(
            "INSERT INTO tplus_opening_events(id,batch_id,firm_id,company_id,action,actor_id,"
            "details_json,created_at) VALUES(?,?,?,?,?,?,?,?)",
            (
                uuid4().hex,
                batch_row["id"],
                batch_row["firm_id"],
                batch_row["company_id"],
                action,
                actor_id,
                _encode(details),
                now(),
            ),
        )

    # ---------------------------------------------------------------- queries
    def templates(self, actor, book_id):
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id)
            return {
                "book_id": book_id,
                "period": book["period"],
                "template_version": "tplus-opening-v1",
                "categories": [
                    {"category": category, **TEMPLATES[category]} for category in CATEGORIES
                ],
            }

    def list_batches(self, actor, book_id, limit=20, offset=0):
        if not 1 <= limit <= 100:
            raise AccountingError("每页批次数量须为 1–100")
        if not 0 <= offset <= 1_000_000:
            raise AccountingError("分页偏移无效")
        with self.db.transaction(actor=actor) as conn:
            target = self._scope(conn, actor, book_id, "read")
            rows = conn.execute(
                "SELECT * FROM tplus_opening_batches WHERE book_id=? AND firm_id=? AND company_id=? "
                "ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
                (book_id, actor.firm_id, target["company_id"], limit, offset),
            ).fetchall()
            return {
                "book_id": book_id,
                "target": target,
                "batches": [self._batch_view(item) for item in rows],
                "limit": limit,
                "offset": offset,
            }

    def get_batch(self, actor, batch_id, version=None):
        with self.db.transaction(actor=actor) as conn:
            row, target = self._batch_row(conn, actor, batch_id, "read")
            return self._detail(conn, actor, target, row, version)

    def get_version(self, actor, batch_id, version):
        with self.db.transaction(actor=actor) as conn:
            row, target = self._batch_row(conn, actor, batch_id, "read")
            found = conn.execute(
                "SELECT * FROM tplus_opening_versions WHERE batch_id=? AND version=?",
                (batch_id, version),
            ).fetchone()
            if not found:
                raise AccountingError("T+ 期初迁移版本不存在", 404)
            return {
                "target": target,
                "batch": self._batch_view(row),
                "version": self._version_detail(conn, found),
            }

    def _resolve_version(self, conn, batch_row, version):
        if version is None:
            if batch_row["latest_version"] < 1:
                raise AccountingError("尚未生成 T+ 期初迁移版本", 404)
            version = batch_row["latest_version"]
        found = conn.execute(
            "SELECT * FROM tplus_opening_versions WHERE batch_id=? AND version=?",
            (batch_row["id"], version),
        ).fetchone()
        if not found:
            raise AccountingError("T+ 期初迁移版本不存在", 404)
        return found

    def get_records(self, actor, batch_id, version=None, category=None, limit=100, offset=0):
        if category is not None and category not in CATEGORIES:
            raise AccountingError("不支持的期初资料分类")
        if not 1 <= limit <= 200:
            raise AccountingError("每页记录数量须为 1–200")
        if not 0 <= offset <= 1_000_000:
            raise AccountingError("分页偏移无效")
        with self.db.transaction(actor=actor) as conn:
            row, _target = self._batch_row(conn, actor, batch_id, "read")
            found = self._resolve_version(conn, row, version)
            clause = "WHERE version_id=?"
            params = [found["id"]]
            if category is not None:
                clause += " AND category=?"
                params.append(category)
            total = conn.execute(
                "SELECT count(*) FROM tplus_opening_records " + clause, params
            ).fetchone()[0]
            rows = conn.execute(
                "SELECT id,category,external_key,fingerprint,payload_json,row_number,created_at "
                "FROM tplus_opening_records "
                + clause
                + " ORDER BY category, row_number, external_key "
                "LIMIT ? OFFSET ?",
                (*params, limit, offset),
            ).fetchall()
            return {
                "batch_id": batch_id,
                "version": found["version"],
                "total": total,
                "limit": limit,
                "offset": offset,
                "records": [
                    {
                        "id": item["id"],
                        "category": item["category"],
                        "external_key": item["external_key"],
                        "fingerprint": item["fingerprint"],
                        "payload": json.loads(item["payload_json"]),
                        "row_number": item["row_number"],
                        "created_at": item["created_at"],
                    }
                    for item in rows
                ],
            }

    def get_differences(self, actor, batch_id, version=None):
        with self.db.transaction(actor=actor) as conn:
            row, _target = self._batch_row(conn, actor, batch_id, "read")
            found = self._resolve_version(conn, row, version)
            items = conn.execute(
                "SELECT * FROM tplus_opening_differences WHERE version_id=? "
                "ORDER BY CASE severity WHEN 'blocking' THEN 0 ELSE 1 END, category, row_number, id",
                (found["id"],),
            ).fetchall()
            return {
                "batch_id": batch_id,
                "version": found["version"],
                "snapshot_sha256": found["snapshot_sha256"],
                "result": found["result"],
                "result_label": VERSION_RESULT_LABELS.get(found["result"], found["result"]),
                "blocking_count": found["blocking_count"],
                "warning_count": found["warning_count"],
                "differences": [
                    {
                        "id": item["id"],
                        "category": item["category"],
                        "category_label": CATEGORY_LABELS.get(item["category"], item["category"]),
                        "external_key": item["external_key"],
                        "check_code": item["check_code"],
                        "severity": item["severity"],
                        "severity_label": SEVERITY_LABELS.get(item["severity"], item["severity"]),
                        "message": item["message"],
                        "row_number": item["row_number"],
                        "details": json.loads(item["details_json"]),
                    }
                    for item in items
                ],
            }

    def differences_csv(self, actor, batch_id, version=None):
        data = self.get_differences(actor, batch_id, version)
        buffer = io.StringIO(newline="")
        writer = csv.writer(buffer, lineterminator="\r\n")
        writer.writerow(["版本", "分类", "外部键", "行号", "校验代码", "级别", "差异说明"])
        for item in data["differences"]:
            writer.writerow(
                [
                    data["version"],
                    item["category_label"],
                    item["external_key"],
                    item["row_number"],
                    item["check_code"],
                    item["severity_label"],
                    item["message"],
                ]
            )
        content = ("\ufeff" + buffer.getvalue()).encode("utf-8")
        return {
            "filename": f"tplus-opening-{batch_id}-v{data['version']}-differences.csv",
            "media_type": "text/csv; charset=utf-8",
            "content": content,
        }

    def get_receipt(self, actor, batch_id):
        with self.db.transaction(actor=actor) as conn:
            row, _target = self._batch_row(conn, actor, batch_id, "read")
            receipt_row = conn.execute(
                "SELECT * FROM tplus_opening_receipts WHERE batch_id=?", (batch_id,)
            ).fetchone()
            return {
                "batch": self._batch_view(row),
                "receipt": dict(receipt_row) if receipt_row else None,
            }

    # ---------------------------------------------------------------- mutations
    def create_batch(self, actor, payload):
        with self.db.transaction(actor=actor) as conn:
            company_id = self._scope(conn, actor, payload.book_id, "edit")["company_id"]
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            target = self._scope(conn, actor, payload.book_id, "edit")
            self._ensure_company_scope(company_id, target)
            self._ensure_period_open(target)
            if payload.cutover_period != target["period"]:
                raise AccountingError(
                    f"迁移截止期间 {payload.cutover_period} 与账套当前期间 {target['period']} 不一致，"
                    "请选择匹配的期间",
                    409,
                )
            request_fp = fingerprint(
                {
                    "book_id": payload.book_id,
                    "cutover_period": payload.cutover_period,
                    "source_system_key": payload.source_system_key,
                    "external_book_id": payload.external_book_id,
                }
            )
            prior = conn.execute(
                "SELECT * FROM tplus_opening_batches WHERE book_id=? AND create_key=?",
                (payload.book_id, payload.create_key),
            ).fetchone()
            if prior:
                if prior["create_fingerprint"] != request_fp:
                    raise AccountingError("同一创建编号不能用于不同的期初迁移范围", 409)
                return {
                    "target": target,
                    "batch": self._batch_view(prior),
                    "idempotent_replay": True,
                }
            stamp = now()
            batch_id = uuid4().hex
            conn.execute(
                "INSERT INTO tplus_opening_batches(id,firm_id,company_id,book_id,ledger_id,cutover_period,"
                "source_system_key,external_book_id,status,latest_version,frozen_version,frozen_fingerprint,"
                "create_key,create_fingerprint,version,created_by,created_at,updated_by,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    batch_id,
                    actor.firm_id,
                    target["company_id"],
                    payload.book_id,
                    target["ledger_id"],
                    payload.cutover_period,
                    payload.source_system_key,
                    payload.external_book_id,
                    "collecting",
                    0,
                    None,
                    None,
                    payload.create_key,
                    request_fp,
                    1,
                    actor.user_id,
                    stamp,
                    actor.user_id,
                    stamp,
                ),
            )
            row = conn.execute(
                "SELECT * FROM tplus_opening_batches WHERE id=?", (batch_id,)
            ).fetchone()
            self._event(
                conn,
                row,
                actor.user_id,
                "batch_created",
                {
                    "cutover_period": payload.cutover_period,
                    "source_system_key": payload.source_system_key,
                    "external_book_id": payload.external_book_id,
                    "reason": payload.reason,
                },
            )
            self.ledgers._audit(
                conn,
                actor,
                payload.book_id,
                "tplus_opening.create",
                batch_id,
                {
                    "cutover_period": payload.cutover_period,
                    "source_system_key": payload.source_system_key,
                    "external_book_id": payload.external_book_id,
                    "reason": payload.reason,
                },
            )
            return {"target": target, "batch": self._batch_view(row), "idempotent_replay": False}

    def _validate_upload_headers(self, filename, data, category):
        extension = (filename or "").lower().rsplit(".", 1)[-1]
        if extension not in {"csv", "xlsx"}:
            raise AccountingError("T+ 期初迁移仅支持 CSV 或 .xlsx 模板文件", 422)
        if not data or len(data) > MAX_BYTES:
            raise AccountingError("期初迁移文件不能为空，单文件最多 10 MB", 413)
        try:
            inspected = inspect_file(filename, data)
        except AccountingError as exc:
            raise AccountingError("期初迁移文件格式无效：" + exc.detail, exc.status) from None
        headers = inspected["headers"]
        required = TEMPLATES[category]["required_headers"]
        missing = [name for name in required if name not in headers]
        if missing:
            raise AccountingError(
                f"{TEMPLATES[category]['label']}模板缺少必填列：{'、'.join(missing)}", 422
            )
        return inspected

    def upload(
        self,
        actor,
        batch_id,
        filename,
        data,
        category,
        expected_version,
        upload_key,
        reason="",
    ):
        if category not in CATEGORIES:
            raise AccountingError("不支持的期初资料分类")
        if not 8 <= len(upload_key) <= 120:
            raise AccountingError("上传编号须为 8–120 字符")
        if len(reason or "") > 500:
            raise AccountingError("上传说明最多 500 字")
        digest = hashlib.sha256(data).hexdigest() if isinstance(data, bytes) else ""
        with self.db.transaction(actor=actor) as conn:
            row, target = self._batch_row(conn, actor, batch_id, "edit")
            company_id = target["company_id"]
            prior = conn.execute(
                "SELECT * FROM tplus_opening_uploads WHERE batch_id=? AND upload_key=?",
                (batch_id, upload_key),
            ).fetchone()
            if prior:
                if prior["sha256"] != digest or prior["category"] != category:
                    raise AccountingError("同一上传编号不能用于不同资料", 409)
                return {
                    **self._detail(conn, actor, target, row),
                    "upload": self._upload_view(prior),
                    "idempotent_replay": True,
                }
            self._ensure_unfrozen(row)
            self._ensure_period_open(target)
            if row["version"] != expected_version:
                raise AccountingError("迁移批次已更新，请刷新后重试", 409)
        self._validate_upload_headers(filename, data, category)
        from ..legacy_migration.storage import LegacyOriginalStore

        metadata = self.storage.clone(LegacyOriginalStore).put(filename, data)
        try:
            with self.db.transaction(
                write=True, actor=actor, company_id=company_id, write_scope="company"
            ) as conn:
                row, target = self._batch_row(conn, actor, batch_id, "edit")
                self._ensure_company_scope(company_id, target)
                prior = conn.execute(
                    "SELECT * FROM tplus_opening_uploads WHERE batch_id=? AND upload_key=?",
                    (batch_id, upload_key),
                ).fetchone()
                if prior:
                    if prior["sha256"] != metadata["sha256"] or prior["category"] != category:
                        raise AccountingError("同一上传编号不能用于不同资料", 409)
                    self.storage.discard(metadata)
                    return {
                        **self._detail(conn, actor, target, row),
                        "upload": self._upload_view(prior),
                        "idempotent_replay": True,
                    }
                self._ensure_unfrozen(row)
                self._ensure_period_open(target)
                if row["version"] != expected_version:
                    raise AccountingError("迁移批次已更新，请刷新后重试", 409)
                stamp = now()
                upload_id = uuid4().hex
                conn.execute(
                    "INSERT INTO tplus_opening_uploads(id,batch_id,firm_id,company_id,category,filename,"
                    "storage_key,sha256,size_bytes,media_type,upload_key,uploaded_by,uploaded_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        upload_id,
                        batch_id,
                        row["firm_id"],
                        row["company_id"],
                        category,
                        metadata["filename"],
                        metadata["storage_key"],
                        metadata["sha256"],
                        metadata["size_bytes"],
                        metadata["media_type"],
                        upload_key,
                        actor.user_id,
                        stamp,
                    ),
                )
                conn.execute(
                    "INSERT INTO tplus_opening_files(batch_id,category,upload_id,firm_id,company_id,"
                    "updated_by,updated_at) VALUES(?,?,?,?,?,?,?) "
                    "ON CONFLICT(batch_id,category) DO UPDATE SET upload_id=excluded.upload_id, "
                    "updated_by=excluded.updated_by, updated_at=excluded.updated_at",
                    (
                        batch_id,
                        category,
                        upload_id,
                        row["firm_id"],
                        row["company_id"],
                        actor.user_id,
                        stamp,
                    ),
                )
                cur = conn.execute(
                    "UPDATE tplus_opening_batches SET status='collecting', version=version+1, "
                    "updated_by=?, updated_at=? WHERE id=? AND version=?",
                    (actor.user_id, stamp, batch_id, expected_version),
                )
                if cur.rowcount != 1:
                    raise AccountingError("迁移批次已更新，请刷新后重试", 409)
                fresh = conn.execute(
                    "SELECT * FROM tplus_opening_batches WHERE id=?", (batch_id,)
                ).fetchone()
                upload = conn.execute(
                    "SELECT * FROM tplus_opening_uploads WHERE id=?", (upload_id,)
                ).fetchone()
                self._event(
                    conn,
                    fresh,
                    actor.user_id,
                    "upload_added",
                    {
                        "category": category,
                        "filename": metadata["filename"],
                        "sha256": metadata["sha256"],
                        "size_bytes": metadata["size_bytes"],
                        "upload_key": upload_key,
                        "reason": reason or "",
                    },
                )
                self.ledgers._audit(
                    conn,
                    actor,
                    row["book_id"],
                    "tplus_opening.upload",
                    batch_id,
                    {
                        "upload_id": upload_id,
                        "category": category,
                        "filename": metadata["filename"],
                        "sha256": metadata["sha256"],
                        "upload_key": upload_key,
                    },
                )
                detail = self._detail(conn, actor, target, fresh)
                detail["upload"] = self._upload_view(upload)
                detail["idempotent_replay"] = False
        except Exception:
            self.storage.discard(metadata)
            raise
        self.storage.retain(metadata)
        return detail

    @staticmethod
    def _upload_view(row):
        return {
            "id": row["id"],
            "category": row["category"],
            "filename": row["filename"],
            "sha256": row["sha256"],
            "size_bytes": row["size_bytes"],
            "media_type": row["media_type"],
            "upload_key": row["upload_key"],
            "uploaded_by": row["uploaded_by"],
            "uploaded_at": row["uploaded_at"],
        }

    # ------------------------------------------------------------------ build
    @staticmethod
    def _cell(cells, index, name):
        position = index.get(name)
        if position is None or position >= len(cells):
            return ""
        value = cells[position]
        return value.strip() if isinstance(value, str) else ""

    @staticmethod
    def _add_record(records, seen, category, key, payload, row_number, add_diff):
        key = (key or "").strip()
        if not 1 <= len(key) <= 200:
            add_diff(
                category, key[:200], "INVALID_ROW", "blocking", "外部键须为 1–200 字符", row_number
            )
            return False
        if key in seen:
            add_diff(category, key, "DUPLICATE_KEY", "blocking", f"外部键 {key} 重复", row_number)
            return False
        seen.add(key)
        records.append(
            {
                "category": category,
                "external_key": key,
                "payload": payload,
                "row_number": row_number,
            }
        )
        return True

    @staticmethod
    def _date(raw, label):
        if not DATE_RE.fullmatch(raw):
            raise ValueError(f"{label}须为 YYYY-MM-DD")
        try:
            date.fromisoformat(raw)
        except ValueError:
            raise ValueError(f"{label}日期无效") from None
        return raw

    @staticmethod
    def _money(raw, label, allow_empty=False):
        if raw == "":
            if allow_empty:
                return None
            raise ValueError(f"{label}不能为空")
        cents = signed_cents(raw, allow_grouping=True)
        if cents < 0:
            raise ValueError(f"{label}不能为负数")
        return cents

    @staticmethod
    def _integer(raw, label, minimum=1, maximum=1_000_000):
        if raw == "":
            raise ValueError(f"{label}不能为空")
        if not re.fullmatch(r"\d{1,9}", raw):
            raise ValueError(f"{label}须为正整数")
        value = int(raw)
        if not minimum <= value <= maximum:
            raise ValueError(f"{label}超出范围（{minimum}–{maximum}）")
        return value

    def _parse_accounts(self, headers, cells_list, positions, add_diff):
        category = "accounts"
        index = {name: position for position, name in enumerate(headers)}
        records, seen, parents, totals = [], set(), [], {"count": 0}
        for offset, cells in enumerate(cells_list):
            row_number = positions[offset]
            code = self._cell(cells, index, "科目编码")
            name = self._cell(cells, index, "科目名称")
            kind = self._cell(cells, index, "科目类别")
            direction = self._cell(cells, index, "余额方向")
            parent = self._cell(cells, index, "上级科目编码")
            leaf_raw = self._cell(cells, index, "是否末级") or "是"
            auxiliary = self._cell(cells, index, "辅助核算")
            try:
                if not code:
                    raise ValueError("科目编码不能为空")
                if not CODE_RE.fullmatch(code) or len(code) > 40:
                    raise ValueError("科目编码格式无效（须为数字，可含最多 3 级小数点）")
                if not name or len(name) > 80:
                    raise ValueError("科目名称须为 1–80 字")
                if kind not in ACCOUNT_KINDS:
                    raise ValueError("科目类别须为 资产/负债/权益/成本/损益/共同")
                if direction not in DIRECTIONS:
                    raise ValueError("余额方向须为 借 或 贷")
                if parent and (not CODE_RE.fullmatch(parent) or len(parent) > 40):
                    raise ValueError("上级科目编码格式无效")
                if leaf_raw not in {"是", "否"}:
                    raise ValueError("是否末级须为 是 或 否")
                if len(auxiliary) > 60:
                    raise ValueError("辅助核算不超过 60 字")
            except ValueError as exc:
                add_diff(
                    category,
                    code[:200],
                    "INVALID_ROW",
                    "blocking",
                    f"第 {row_number} 行：{exc}",
                    row_number,
                )
                continue
            payload = {
                "code": code,
                "name": name,
                "kind": kind,
                "direction": direction,
                "parent_code": parent,
                "leaf": leaf_raw == "是",
                "auxiliary": auxiliary,
            }
            if not self._add_record(records, seen, category, code, payload, row_number, add_diff):
                continue
            parents.append((row_number, code, parent))
            totals["count"] += 1
        codes = {item["payload"]["code"] for item in records}
        for row_number, code, parent in parents:
            if parent and parent not in codes:
                add_diff(
                    category,
                    code,
                    "ACCOUNT_PARENT_UNKNOWN",
                    "blocking",
                    f"第 {row_number} 行：上级科目 {parent} 未在科目表中定义",
                    row_number,
                    {"parent_code": parent},
                )
        return records, totals, codes

    def _parse_balances(self, headers, cells_list, positions, cutover_period, accounts, add_diff):
        category = "balances"
        index = {name: position for position, name in enumerate(headers)}
        records, seen = [], set()
        totals = {
            "count": 0,
            "debit_opening_cents": 0,
            "credit_opening_cents": 0,
            "opening_net_cents": 0,
        }
        balance_keys = set()
        unknown_rows = []
        for offset, cells in enumerate(cells_list):
            row_number = positions[offset]
            account = self._cell(cells, index, "科目编码")
            period = self._cell(cells, index, "会计期间")
            direction = self._cell(cells, index, "余额方向")
            opening_raw = self._cell(cells, index, "期初余额")
            quantity = self._cell(cells, index, "期初数量")
            auxiliary_type = self._cell(cells, index, "辅助核算类型")
            auxiliary_code = self._cell(cells, index, "辅助核算编码")
            source_ref = self._cell(cells, index, "来源编号")
            key = source_ref or f"{account}|{auxiliary_type}|{auxiliary_code}"
            try:
                if not account:
                    raise ValueError("科目编码不能为空")
                if period != cutover_period:
                    raise ValueError(f"会计期间须等于迁移截止期间 {cutover_period}")
                if direction not in DIRECTIONS:
                    raise ValueError("余额方向须为 借 或 贷")
                opening = self._money(opening_raw, "期初余额")
                if len(quantity) > 40:
                    raise ValueError("期初数量不超过 40 字")
                if bool(auxiliary_type) != bool(auxiliary_code):
                    raise ValueError("辅助核算类型与辅助核算编码须同时填写或同时留空")
                if len(auxiliary_type) > 30 or len(auxiliary_code) > 60:
                    raise ValueError("辅助核算字段过长")
            except ValueError as exc:
                add_diff(
                    category,
                    key[:200],
                    "INVALID_ROW",
                    "blocking",
                    f"第 {row_number} 行：{exc}",
                    row_number,
                )
                continue
            payload = {
                "account_code": account,
                "period": period,
                "direction": direction,
                "opening_cents": opening,
                "opening_quantity": quantity,
                "auxiliary_type": auxiliary_type,
                "auxiliary_code": auxiliary_code,
                "source_ref": source_ref,
            }
            if not self._add_record(records, seen, category, key, payload, row_number, add_diff):
                continue
            balance_keys.add(account)
            totals["count"] += 1
            if direction == "借":
                totals["debit_opening_cents"] += opening
            else:
                totals["credit_opening_cents"] += opening
            if account not in accounts:
                unknown_rows.append((row_number, key, account))
        for row_number, key, account in unknown_rows:
            add_diff(
                category,
                key,
                "BALANCE_ACCOUNT_UNKNOWN",
                "blocking",
                f"第 {row_number} 行：科目编码 {account} 未在科目表中定义",
                row_number,
                {"account_code": account},
            )
        totals["opening_net_cents"] = totals["debit_opening_cents"] - totals["credit_opening_cents"]
        if totals["count"] and totals["debit_opening_cents"] != totals["credit_opening_cents"]:
            debit, credit = totals["debit_opening_cents"], totals["credit_opening_cents"]
            add_diff(
                category,
                "",
                "OPENING_NOT_BALANCED",
                "blocking",
                f"期初余额借贷不平衡：借方 {_money_text(debit)} 元（{debit} 分），"
                f"贷方 {_money_text(credit)} 元（{credit} 分），差额 {abs(debit - credit)} 分",
                0,
                {
                    "debit_opening_cents": debit,
                    "credit_opening_cents": credit,
                    "difference_cents": debit - credit,
                },
            )
        return records, totals, balance_keys

    def _parse_open_items(
        self, headers, cells_list, positions, cutover_period, accounts, balances, add_diff
    ):
        category = "open_items"
        index = {name: position for position, name in enumerate(headers)}
        records, seen = [], set()
        totals = {
            "count": 0,
            "receivable_cents": 0,
            "payable_cents": 0,
            "by_kind": {kind: 0 for kind in sorted(OPEN_ITEM_KINDS)},
        }
        post_checks = []
        for offset, cells in enumerate(cells_list):
            row_number = positions[offset]
            kind = self._cell(cells, index, "往来类型")
            counterparty = self._cell(cells, index, "单位名称")
            account = self._cell(cells, index, "科目编码")
            period = self._cell(cells, index, "会计期间")
            direction = self._cell(cells, index, "方向")
            amount_raw = self._cell(cells, index, "金额")
            due_date = self._cell(cells, index, "到期日")
            document_no = self._cell(cells, index, "单据号")
            source_ref = self._cell(cells, index, "来源编号")
            key = source_ref or f"{kind}:{counterparty}:{account}:{document_no}:{due_date}"
            try:
                if kind not in OPEN_ITEM_KINDS:
                    raise ValueError("往来类型须为 应收/应付/预收/预付")
                if not counterparty or len(counterparty) > 120:
                    raise ValueError("单位名称须为 1–120 字")
                if not account:
                    raise ValueError("科目编码不能为空")
                if period != cutover_period:
                    raise ValueError(f"会计期间须等于迁移截止期间 {cutover_period}")
                if direction not in DIRECTIONS:
                    raise ValueError("方向须为 借 或 贷")
                amount = self._money(amount_raw, "金额")
                if due_date:
                    self._date(due_date, "到期日")
                if len(document_no) > 60:
                    raise ValueError("单据号不超过 60 字")
                if len(source_ref) > 80:
                    raise ValueError("来源编号不超过 80 字")
            except ValueError as exc:
                add_diff(
                    category,
                    key[:200],
                    "INVALID_ROW",
                    "blocking",
                    f"第 {row_number} 行：{exc}",
                    row_number,
                )
                continue
            payload = {
                "kind": kind,
                "counterparty": counterparty,
                "account_code": account,
                "period": period,
                "direction": direction,
                "amount_cents": amount,
                "due_date": due_date,
                "document_no": document_no,
                "source_ref": source_ref,
            }
            if not self._add_record(records, seen, category, key, payload, row_number, add_diff):
                continue
            totals["count"] += 1
            totals["by_kind"][kind] += amount
            if kind in {"应收", "预收"}:
                totals["receivable_cents"] += amount
            else:
                totals["payable_cents"] += amount
            post_checks.append((row_number, key, account))
        for row_number, key, account in post_checks:
            if account not in accounts:
                add_diff(
                    category,
                    key,
                    "INVALID_ROW",
                    "blocking",
                    f"第 {row_number} 行：科目编码 {account} 未在科目表中定义",
                    row_number,
                    {"account_code": account},
                )
            elif account not in balances:
                add_diff(
                    category,
                    key,
                    "OPEN_ITEM_NO_BALANCE",
                    "warning",
                    f"第 {row_number} 行：科目 {account} 无对应的期初余额行，请核对往来与余额口径",
                    row_number,
                    {"account_code": account},
                )
        return records, totals

    def _parse_assets(self, headers, cells_list, positions, add_diff):
        category = "assets"
        index = {name: position for position, name in enumerate(headers)}
        records, seen = [], set()
        totals = {
            "count": 0,
            "original_cents": 0,
            "accumulated_depreciation_cents": 0,
            "impairment_cents": 0,
            "net_cents": 0,
        }
        for offset, cells in enumerate(cells_list):
            row_number = positions[offset]
            asset_code = self._cell(cells, index, "资产编号")
            name = self._cell(cells, index, "资产名称")
            asset_kind = self._cell(cells, index, "资产类别")
            original_raw = self._cell(cells, index, "原值")
            depreciation_raw = self._cell(cells, index, "累计折旧")
            impairment_raw = self._cell(cells, index, "累计减值")
            net_raw = self._cell(cells, index, "净值")
            acquired = self._cell(cells, index, "入账日期")
            department = self._cell(cells, index, "使用部门")
            method = self._cell(cells, index, "折旧方法")
            life_raw = self._cell(cells, index, "使用年限")
            rate_raw = self._cell(cells, index, "残值率")
            source_ref = self._cell(cells, index, "来源编号")
            key = source_ref or asset_code
            try:
                if not asset_code or len(asset_code) > 60:
                    raise ValueError("资产编号须为 1–60 字")
                if not name or len(name) > 120:
                    raise ValueError("资产名称须为 1–120 字")
                if len(asset_kind) > 60:
                    raise ValueError("资产类别不超过 60 字")
                original = self._money(original_raw, "原值")
                depreciation = self._money(depreciation_raw, "累计折旧")
                impairment = self._money(impairment_raw, "累计减值", allow_empty=True) or 0
                net = self._money(net_raw, "净值")
                self._date(acquired, "入账日期")
                if len(department) > 80:
                    raise ValueError("使用部门不超过 80 字")
                if len(method) > 60:
                    raise ValueError("折旧方法不超过 60 字")
                life = self._integer(life_raw, "使用年限", 1, 1200) if life_raw else None
                if rate_raw:
                    if not RATE_RE.fullmatch(rate_raw):
                        raise ValueError("残值率须为 0–100 的数字，可带 %")
                    if Decimal(rate_raw.rstrip("%")) > Decimal("100"):
                        raise ValueError("残值率须为 0–100 的数字，可带 %")
                if len(source_ref) > 80:
                    raise ValueError("来源编号不超过 80 字")
            except ValueError as exc:
                add_diff(
                    category,
                    key[:200],
                    "INVALID_ROW",
                    "blocking",
                    f"第 {row_number} 行：{exc}",
                    row_number,
                )
                continue
            payload = {
                "asset_code": asset_code,
                "name": name,
                "asset_kind": asset_kind,
                "original_cents": original,
                "accumulated_depreciation_cents": depreciation,
                "impairment_cents": impairment,
                "net_cents": net,
                "acquired_date": acquired,
                "department": department,
                "depreciation_method": method,
                "useful_life": life,
                "residual_rate": rate_raw.rstrip("%") if rate_raw else "",
                "source_ref": source_ref,
            }
            if not self._add_record(records, seen, category, key, payload, row_number, add_diff):
                continue
            totals["count"] += 1
            totals["original_cents"] += original
            totals["accumulated_depreciation_cents"] += depreciation
            totals["impairment_cents"] += impairment
            totals["net_cents"] += net
            if original - depreciation - impairment != net:
                add_diff(
                    category,
                    key,
                    "ASSET_NET_VALUE_MISMATCH",
                    "blocking",
                    f"第 {row_number} 行：净值 {_money_text(net)} 元不等于原值-累计折旧-累计减值 "
                    f"{_money_text(original - depreciation - impairment)} 元",
                    row_number,
                    {
                        "original_cents": original,
                        "accumulated_depreciation_cents": depreciation,
                        "impairment_cents": impairment,
                        "net_cents": net,
                    },
                )
        return records, totals

    def _parse_contracts(self, headers, cells_list, positions, add_diff):
        category = "contracts_leases"
        index = {name: position for position, name in enumerate(headers)}
        records, seen = [], set()
        totals = {
            "count": 0,
            "contract_amount_cents": 0,
            "period_amount_cents": 0,
            "lease_liability_cents": 0,
            "lease_asset_cents": 0,
        }
        for offset, cells in enumerate(cells_list):
            row_number = positions[offset]
            contract_no = self._cell(cells, index, "合同编号")
            contract_type = self._cell(cells, index, "合同类型")
            counterparty = self._cell(cells, index, "对方名称")
            start_date = self._cell(cells, index, "开始日期")
            end_date = self._cell(cells, index, "结束日期")
            contract_raw = self._cell(cells, index, "合同金额")
            period_raw = self._cell(cells, index, "每期金额")
            periods_raw = self._cell(cells, index, "期数")
            executed_raw = self._cell(cells, index, "已执行期数")
            liability_raw = self._cell(cells, index, "租赁负债")
            asset_raw = self._cell(cells, index, "使用权资产")
            source_ref = self._cell(cells, index, "来源编号")
            key = source_ref or contract_no
            try:
                if not contract_no or len(contract_no) > 80:
                    raise ValueError("合同编号须为 1–80 字")
                if contract_type not in CONTRACT_KINDS:
                    raise ValueError("合同类型须为 合同 或 租赁")
                if not counterparty or len(counterparty) > 120:
                    raise ValueError("对方名称须为 1–120 字")
                self._date(start_date, "开始日期")
                self._date(end_date, "结束日期")
                if start_date > end_date:
                    raise ValueError("开始日期不得晚于结束日期")
                contract_amount = self._money(contract_raw, "合同金额")
                period_amount = self._money(period_raw, "每期金额")
                periods = self._integer(periods_raw, "期数", 1, 1200)
                executed = self._integer(executed_raw, "已执行期数", 0, 1200)
                if executed > periods:
                    raise ValueError("已执行期数不得超过期数")
                liability = self._money(liability_raw, "租赁负债", allow_empty=True)
                asset = self._money(asset_raw, "使用权资产", allow_empty=True)
                if len(source_ref) > 80:
                    raise ValueError("来源编号不超过 80 字")
            except ValueError as exc:
                add_diff(
                    category,
                    key[:200],
                    "INVALID_ROW",
                    "blocking",
                    f"第 {row_number} 行：{exc}",
                    row_number,
                )
                continue
            payload = {
                "contract_no": contract_no,
                "contract_type": contract_type,
                "counterparty": counterparty,
                "start_date": start_date,
                "end_date": end_date,
                "contract_amount_cents": contract_amount,
                "period_amount_cents": period_amount,
                "periods": periods,
                "executed_periods": executed,
                "lease_liability_cents": liability,
                "lease_asset_cents": asset,
                "source_ref": source_ref,
            }
            if not self._add_record(records, seen, category, key, payload, row_number, add_diff):
                continue
            totals["count"] += 1
            totals["contract_amount_cents"] += contract_amount
            totals["period_amount_cents"] += period_amount
            totals["lease_liability_cents"] += liability or 0
            totals["lease_asset_cents"] += asset or 0
            if contract_type == "租赁" and (liability is None or asset is None):
                add_diff(
                    category,
                    key,
                    "LEASE_FIELDS_MISSING",
                    "warning",
                    f"第 {row_number} 行：租赁合同缺少租赁负债或使用权资产金额",
                    row_number,
                )
            if period_amount * periods != contract_amount:
                add_diff(
                    category,
                    key,
                    "CONTRACT_SCHEDULE_MISMATCH",
                    "warning",
                    f"第 {row_number} 行：每期金额×期数（{_money_text(period_amount * periods)} 元）"
                    f"与合同金额（{_money_text(contract_amount)} 元）不一致",
                    row_number,
                    {
                        "contract_amount_cents": contract_amount,
                        "period_amount_cents": period_amount,
                        "periods": periods,
                    },
                )
        return records, totals

    def _build_version_data(self, cutover_period, parsed):
        differences = []
        code_counts = {}

        def add_diff(category, key, code, severity, message, row_number=0, details=None):
            differences.append(
                {
                    "category": category,
                    "external_key": (key or "")[:200],
                    "check_code": code,
                    "severity": severity,
                    "message": message[:500],
                    "row_number": row_number,
                    "details_json": _encode(details or {}),
                }
            )
            code_counts[code] = code_counts.get(code, 0) + 1

        for category in REQUIRED_CATEGORIES:
            if category not in parsed:
                add_diff(
                    category,
                    "",
                    "CATEGORY_MISSING",
                    "blocking",
                    f"缺少必填资料：{CATEGORY_LABELS[category]}（{category}）",
                )
        for category in CATEGORIES:
            if category in REQUIRED_CATEGORIES or category in parsed:
                continue
            add_diff(
                category,
                "",
                "CATEGORY_NOT_PROVIDED",
                "warning",
                f"未提供资料：{CATEGORY_LABELS[category]}（{category}）",
            )

        accounts_codes = set()
        balance_keys = set()
        records = []
        totals = {}
        if "accounts" in parsed:
            headers, cells_list, positions = parsed["accounts"]
            items, category_totals, accounts_codes = self._parse_accounts(
                headers, cells_list, positions, add_diff
            )
            records.extend(items)
            totals["accounts"] = category_totals
        if "balances" in parsed:
            headers, cells_list, positions = parsed["balances"]
            items, category_totals, balance_keys = self._parse_balances(
                headers, cells_list, positions, cutover_period, accounts_codes, add_diff
            )
            records.extend(items)
            totals["balances"] = category_totals
        if "open_items" in parsed:
            headers, cells_list, positions = parsed["open_items"]
            items, category_totals = self._parse_open_items(
                headers,
                cells_list,
                positions,
                cutover_period,
                accounts_codes,
                balance_keys,
                add_diff,
            )
            records.extend(items)
            totals["open_items"] = category_totals
        if "assets" in parsed:
            headers, cells_list, positions = parsed["assets"]
            items, category_totals = self._parse_assets(headers, cells_list, positions, add_diff)
            records.extend(items)
            totals["assets"] = category_totals
        if "contracts_leases" in parsed:
            headers, cells_list, positions = parsed["contracts_leases"]
            items, category_totals = self._parse_contracts(headers, cells_list, positions, add_diff)
            records.extend(items)
            totals["contracts_leases"] = category_totals

        blocking = sum(1 for item in differences if item["severity"] == "blocking")
        warning = sum(1 for item in differences if item["severity"] == "warning")
        categories_report = {}
        for category in CATEGORIES:
            categories_report[category] = {
                "provided": category in parsed,
                "required": category in REQUIRED_CATEGORIES,
                "record_count": sum(1 for item in records if item["category"] == category),
            }
        report = {
            "source_fingerprint": "",
            "categories": categories_report,
            "totals": totals,
            "checks": {
                "blocking_count": blocking,
                "warning_count": warning,
                "by_code": dict(sorted(code_counts.items())),
            },
            "record_count": len(records),
        }
        return records, differences, report

    def build(self, actor, batch_id, payload):
        request_fp = fingerprint(
            {"batch_id": batch_id, "build_key": payload.build_key, "reason": payload.reason}
        )
        with self.db.transaction(actor=actor) as conn:
            _row, target = self._batch_row(conn, actor, batch_id, "edit")
            company_id = target["company_id"]
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            row, target = self._batch_row(conn, actor, batch_id, "edit")
            self._ensure_company_scope(company_id, target)
            prior_rows = conn.execute(
                "SELECT * FROM tplus_opening_versions WHERE batch_id=? ORDER BY version DESC",
                (batch_id,),
            ).fetchall()
            for item in prior_rows:
                report = json.loads(item["report_json"])
                if report.get("build_key") != payload.build_key:
                    continue
                if report.get("request_fingerprint") != request_fp:
                    raise AccountingError("构建编号已被其他构建请求使用", 409)
                detail = self._detail(conn, actor, target, row)
                detail["idempotent_replay"] = True
                return detail
            self._ensure_unfrozen(row)
            self._ensure_period_open(target)
            if row["version"] != payload.expected_version:
                raise AccountingError("迁移批次已更新，请刷新后重试", 409)
            active = conn.execute(
                "SELECT f.category, u.id AS upload_id, u.filename, u.sha256, u.size_bytes, "
                "u.storage_key, u.media_type FROM tplus_opening_files f "
                "JOIN tplus_opening_uploads u ON u.id=f.upload_id WHERE f.batch_id=? "
                "ORDER BY f.category",
                (batch_id,),
            ).fetchall()
            files_report = [
                {
                    "category": item["category"],
                    "filename": item["filename"],
                    "sha256": item["sha256"],
                    "size_bytes": item["size_bytes"],
                }
                for item in active
            ]
            source_fp = fingerprint(files_report)
            parsed = {}
            for item in active:
                metadata = {
                    "storage_key": item["storage_key"],
                    "sha256": item["sha256"],
                    "size_bytes": item["size_bytes"],
                }
                data = self.storage.read(metadata)
                try:
                    inspected = inspect_file(item["filename"], data)
                except AccountingError as exc:
                    raise AccountingError(
                        f"{CATEGORY_LABELS[item['category']]}文件格式无效：" + exc.detail,
                        exc.status,
                    ) from None
                headers = inspected["headers"]
                required = TEMPLATES[item["category"]]["required_headers"]
                missing = [name for name in required if name not in headers]
                if missing:
                    raise AccountingError(
                        f"{CATEGORY_LABELS[item['category']]}模板缺少必填列：{'、'.join(missing)}",
                        422,
                    )
                positions = inspected.get("positions") or list(range(2, len(inspected["rows"]) + 2))
                parsed[item["category"]] = (headers, inspected["rows"], positions)
            records, differences, report = self._build_version_data(row["cutover_period"], parsed)
            if len(records) > MAX_RECORDS:
                raise AccountingError("单版本迁移记录最多 50000 条，请拆分批次", 413)
            version_no = row["latest_version"] + 1
            version_id = uuid4().hex
            stamp = now()
            record_rows = []
            snapshot_records = []
            for item in records:
                digest = fingerprint(
                    {
                        "category": item["category"],
                        "external_key": item["external_key"],
                        "payload": item["payload"],
                    }
                )
                record_rows.append((item, digest))
                snapshot_records.append(
                    {
                        "category": item["category"],
                        "external_key": item["external_key"],
                        "fingerprint": digest,
                    }
                )
            snapshot_records.sort(key=lambda item: (item["category"], item["external_key"]))
            snapshot_sha = fingerprint(
                {
                    "cutover_period": row["cutover_period"],
                    "source_system_key": row["source_system_key"],
                    "external_book_id": row["external_book_id"],
                    "records": snapshot_records,
                }
            )
            report["build_key"] = payload.build_key
            report["request_fingerprint"] = request_fp
            report["reason"] = payload.reason
            report["source_fingerprint"] = source_fp
            report["files"] = files_report
            report["snapshot_sha256"] = snapshot_sha
            result = "ready" if report["checks"]["blocking_count"] == 0 else "blocked"
            conn.execute(
                "INSERT INTO tplus_opening_versions(id,batch_id,firm_id,company_id,version,"
                "source_fingerprint,snapshot_sha256,result,blocking_count,warning_count,record_count,"
                "report_json,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    version_id,
                    batch_id,
                    row["firm_id"],
                    row["company_id"],
                    version_no,
                    source_fp,
                    snapshot_sha,
                    result,
                    report["checks"]["blocking_count"],
                    report["checks"]["warning_count"],
                    len(record_rows),
                    _encode(report),
                    actor.user_id,
                    stamp,
                ),
            )
            for item, digest in record_rows:
                conn.execute(
                    "INSERT INTO tplus_opening_records(id,batch_id,version_id,version,firm_id,company_id,"
                    "category,external_key,fingerprint,payload_json,row_number,created_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        uuid4().hex,
                        batch_id,
                        version_id,
                        version_no,
                        row["firm_id"],
                        row["company_id"],
                        item["category"],
                        item["external_key"],
                        digest,
                        _encode(item["payload"]),
                        item["row_number"],
                        stamp,
                    ),
                )
            for item in differences:
                conn.execute(
                    "INSERT INTO tplus_opening_differences(id,batch_id,version_id,version,firm_id,company_id,"
                    "category,external_key,check_code,severity,message,row_number,details_json,created_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        uuid4().hex,
                        batch_id,
                        version_id,
                        version_no,
                        row["firm_id"],
                        row["company_id"],
                        item["category"],
                        item["external_key"],
                        item["check_code"],
                        item["severity"],
                        item["message"],
                        item["row_number"],
                        item["details_json"],
                        stamp,
                    ),
                )
            cur = conn.execute(
                "UPDATE tplus_opening_batches SET latest_version=?, status=?, version=version+1, "
                "updated_by=?, updated_at=? WHERE id=? AND version=?",
                (
                    version_no,
                    "ready" if result == "ready" else "blocked",
                    actor.user_id,
                    stamp,
                    batch_id,
                    payload.expected_version,
                ),
            )
            if cur.rowcount != 1:
                raise AccountingError("迁移批次已更新，请刷新后重试", 409)
            fresh = conn.execute(
                "SELECT * FROM tplus_opening_batches WHERE id=?", (batch_id,)
            ).fetchone()
            self._event(
                conn,
                fresh,
                actor.user_id,
                "version_built",
                {
                    "version": version_no,
                    "result": result,
                    "build_key": payload.build_key,
                    "blocking_count": report["checks"]["blocking_count"],
                    "warning_count": report["checks"]["warning_count"],
                    "record_count": len(record_rows),
                    "snapshot_sha256": snapshot_sha,
                    "reason": payload.reason,
                },
            )
            self.ledgers._audit(
                conn,
                actor,
                row["book_id"],
                "tplus_opening.build",
                batch_id,
                {
                    "version": version_no,
                    "result": result,
                    "snapshot_sha256": snapshot_sha,
                    "blocking_count": report["checks"]["blocking_count"],
                    "warning_count": report["checks"]["warning_count"],
                    "record_count": len(record_rows),
                    "reason": payload.reason,
                },
            )
            detail = self._detail(conn, actor, target, fresh)
            detail["idempotent_replay"] = False
            return detail

    def freeze(self, actor, batch_id, payload):
        with self.db.transaction(actor=actor) as conn:
            _row, target = self._batch_row(conn, actor, batch_id, "review")
            company_id = target["company_id"]
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            row, target = self._batch_row(conn, actor, batch_id, "review")
            self._ensure_company_scope(company_id, target)
            if not payload.confirmed:
                raise AccountingError("冻结期初迁移批次须显式确认已完成核对，禁止静默冻结", 422)
            self._ensure_unfrozen(row)
            if row["version"] != payload.expected_version:
                raise AccountingError("迁移批次已更新，请刷新后重试", 409)
            if row["latest_version"] < 1:
                raise AccountingError("尚未生成可冻结的 T+ 期初迁移版本", 409)
            version_row = conn.execute(
                "SELECT * FROM tplus_opening_versions WHERE batch_id=? AND version=?",
                (batch_id, row["latest_version"]),
            ).fetchone()
            if (
                not version_row
                or version_row["result"] != "ready"
                or version_row["blocking_count"] != 0
            ):
                raise AccountingError("最新迁移版本存在阻断差异或尚未核验通过，不能冻结", 409)
            if actor.user_id == row["created_by"] or actor.user_id == version_row["created_by"]:
                raise AccountingError("冻结回执须由未创建该批次或最新版本的独立复核人出具", 409)
            stamp = now()
            receipt_id = uuid4().hex
            receipt_sha = fingerprint(
                {
                    "batch_id": batch_id,
                    "version": version_row["version"],
                    "snapshot_sha256": version_row["snapshot_sha256"],
                    "frozen_by": actor.user_id,
                    "frozen_at": stamp,
                    "reason": payload.reason,
                    "note": payload.note,
                }
            )
            conn.execute(
                "INSERT INTO tplus_opening_receipts(id,batch_id,firm_id,company_id,version,snapshot_sha256,"
                "receipt_sha256,frozen_by,frozen_at,reason,note) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (
                    receipt_id,
                    batch_id,
                    row["firm_id"],
                    row["company_id"],
                    version_row["version"],
                    version_row["snapshot_sha256"],
                    receipt_sha,
                    actor.user_id,
                    stamp,
                    payload.reason,
                    payload.note,
                ),
            )
            cur = conn.execute(
                "UPDATE tplus_opening_batches SET status='frozen', frozen_version=?, frozen_fingerprint=?, "
                "version=version+1, updated_by=?, updated_at=? WHERE id=? AND version=?",
                (
                    version_row["version"],
                    version_row["snapshot_sha256"],
                    actor.user_id,
                    stamp,
                    batch_id,
                    payload.expected_version,
                ),
            )
            if cur.rowcount != 1:
                raise AccountingError("迁移批次已更新，请刷新后重试", 409)
            fresh = conn.execute(
                "SELECT * FROM tplus_opening_batches WHERE id=?", (batch_id,)
            ).fetchone()
            self._event(
                conn,
                fresh,
                actor.user_id,
                "batch_frozen",
                {
                    "version": version_row["version"],
                    "snapshot_sha256": version_row["snapshot_sha256"],
                    "receipt_sha256": receipt_sha,
                    "reason": payload.reason,
                    "note": payload.note,
                },
            )
            self.ledgers._audit(
                conn,
                actor,
                row["book_id"],
                "tplus_opening.freeze",
                batch_id,
                {
                    "version": version_row["version"],
                    "snapshot_sha256": version_row["snapshot_sha256"],
                    "receipt_sha256": receipt_sha,
                    "reason": payload.reason,
                },
            )
            detail = self._detail(conn, actor, target, fresh)
            detail["idempotent_replay"] = False
            return detail
