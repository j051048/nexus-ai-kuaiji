"""Read-only voucher archive center over frozen monthly delivery packages.

Archives are append-only snapshots of one book period. They reference the
latest frozen monthly delivery package and never recalculate accounting
values. PDF/A conversion, OFD and electronic signature/time-stamp services
remain outside this module; an archive freezes the database-level evidence
index and can always reproduce its ZIP download.
"""

import hashlib
import io
import json
import re
from html import escape
from uuid import uuid4
from zipfile import ZIP_STORED, ZipFile, ZipInfo

from ..accounting.access import AccessControl
from ..accounting.audit import write_download_audit
from ..accounting.domain import AccountingError
from ..accounting.purpose import (
    book_has_payroll_lineage,
    book_is_rehearsal,
    book_purpose,
    purpose_label,
    require_formal_output_allowed,
)
from ..accounting.service import now
from ..delivery.monthly_package import MonthlyPackageService
from ..delivery.service import encode

MAX_ITEMS = 20000
PERIOD_PATTERN = re.compile(r"^20\d{2}-(0[1-9]|1[0-2])$")

CATEGORY_ORDER = (
    "delivery",
    "report",
    "tax",
    "document",
    "attachment",
    "voucher",
    "approval",
    "bank_receipt",
    "invoice",
    "contract",
)
CATEGORY_LABELS = {
    "delivery": "月度交付包",
    "report": "已发布报表",
    "tax": "税务申报证据",
    "document": "会计单据",
    "attachment": "单据附件",
    "voucher": "记账凭证",
    "approval": "OA 审批快照",
    "bank_receipt": "银行回单",
    "invoice": "发票导入",
    "contract": "合同",
}
STATE_LABELS = {"captured": "已归集", "missing": "缺件"}
DOCUMENT_LABELS = {
    "income_confirmation": "收入确认单",
    "receipt_settlement": "收款核销单",
    "accrual_amortization": "计提摊销单",
    "arrears_settlement": "欠费结算单",
    "payment_ledger": "付款台账",
}
ARCHIVE_STATEMENT = (
    "本归档仅冻结数据库内的清单、证据引用与哈希，不包含 PDF/A、OFD、"
    "电子签章或可信时间戳；真实格式转换与外部签章另行实施。"
)


def digest(data) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def encoded(data) -> bytes:
    return encode(data).encode("utf-8")


def _clip(value, limit) -> str:
    return str(value or "")[:limit]


def _item(
    ordinal,
    category,
    kind,
    *,
    title,
    ref_id=None,
    ref_no="",
    version="",
    status="",
    sha256=None,
    size_bytes=0,
    detail=None,
):
    """One canonical archive item.

    Captured items always carry a source id and a SHA-256; missing items
    always carry the reason they could not be captured. Both shapes are
    checked by the migration's table constraint.
    """
    if category not in CATEGORY_LABELS:
        raise AccountingError("未知的归档分类", 400)
    if ref_id is None or sha256 is None:
        raise AccountingError("归档条目缺少来源标识或哈希", 500)
    return {
        "ordinal": ordinal,
        "category": category,
        "kind": _clip(kind, 60),
        "ref_id": _clip(ref_id, 200),
        "ref_no": _clip(ref_no, 200),
        "title": _clip(title, 300),
        "version": _clip(version, 60),
        "status": _clip(status, 60),
        "state": "captured",
        "sha256": _clip(sha256, 64),
        "size_bytes": int(size_bytes or 0),
        "missing_reason": "",
        "detail": detail if isinstance(detail, dict) else {},
    }


def _missing(ordinal, category, kind, *, title, ref_no="", reason, detail=None):
    if category not in CATEGORY_LABELS:
        raise AccountingError("未知的归档分类", 400)
    return {
        "ordinal": ordinal,
        "category": category,
        "kind": _clip(kind, 60),
        "ref_id": None,
        "ref_no": _clip(ref_no, 200),
        "title": _clip(title, 300),
        "version": "",
        "status": "",
        "state": "missing",
        "sha256": None,
        "size_bytes": 0,
        "missing_reason": _clip(reason, 500),
        "detail": detail if isinstance(detail, dict) else {},
    }


class ArchiveService:
    def __init__(self, db):
        self.db, self.access = db, AccessControl()

    # -- reads -----------------------------------------------------------

    @staticmethod
    def _rows(conn, sql, args):
        rows = conn.execute(sql, args).fetchmany(MAX_ITEMS + 1)
        if len(rows) > MAX_ITEMS:
            raise AccountingError("归档条目超出单包上限，请联系管理员", 409)
        return rows

    @staticmethod
    def _latest_package(conn, book_id, period):
        return conn.execute(
            "SELECT * FROM monthly_delivery_packages WHERE book_id=? AND period=? "
            "ORDER BY version DESC LIMIT 1",
            (book_id, period),
        ).fetchone()

    @staticmethod
    def _book_view(book):
        return {
            key: book[key]
            for key in (
                "id",
                "name",
                "period",
                "period_status",
                "company_id",
                "company_name",
                "purpose",
                "permissions",
            )
            if key in book.keys()
        }

    @staticmethod
    def _package_summary(conn, package):
        if not package:
            return None
        ack = conn.execute(
            "SELECT created_at, created_by FROM monthly_delivery_acknowledgements WHERE package_id=?",
            (package["id"],),
        ).fetchone()
        return {
            "id": package["id"],
            "period": package["period"],
            "version": package["version"],
            "report_id": package["report_id"],
            "report_version": package["report_version"],
            "manifest_sha256": package["manifest_sha256"],
            "created_by": package["created_by"],
            "created_at": package["created_at"],
            "acknowledged": bool(ack),
        }

    @staticmethod
    def _view(row, max_version, *, rehearsal=False, synthetic_lineage=False, purpose=None):
        return {
            "id": row["id"],
            "archive_no": row["archive_no"],
            "version": row["version"],
            "period": row["period"],
            "book_id": row["book_id"],
            "company_id": row["company_id"],
            "source_package_id": row["source_package_id"],
            "source_package_version": row["source_package_version"],
            "source_manifest_sha256": row["source_manifest_sha256"],
            "manifest_sha256": row["manifest_sha256"],
            "items_sha256": row["items_sha256"],
            "basis_fingerprint": row["basis_fingerprint"],
            "item_count": row["item_count"],
            "missing_count": row["missing_count"],
            "supersedes_id": row["supersedes_id"],
            "reason": row["reason"],
            "created_by": row["created_by"],
            "created_at": row["created_at"],
            "is_current": row["version"] == max_version,
            "status": "current" if row["version"] == max_version else "superseded",
            "rehearsal": bool(rehearsal),
            "synthetic_lineage": bool(synthetic_lineage),
            "purpose": purpose or ("rehearsal" if rehearsal else "formal"),
            "read_only": bool(synthetic_lineage) and not rehearsal,
        }

    @staticmethod
    def _category_counts(items):
        counts = []
        for key in CATEGORY_ORDER:
            subset = [item for item in items if item["category"] == key]
            if not subset:
                continue
            counts.append(
                {
                    "key": key,
                    "label": CATEGORY_LABELS[key],
                    "captured": sum(1 for item in subset if item["state"] == "captured"),
                    "missing": sum(1 for item in subset if item["state"] == "missing"),
                    "total": len(subset),
                }
            )
        return counts

    @staticmethod
    def _public_item(item):
        return {
            **item,
            "category_label": CATEGORY_LABELS[item["category"]],
            "state_label": STATE_LABELS[item["state"]],
        }

    @staticmethod
    def _canonical(item):
        return {
            key: item[key]
            for key in (
                "ordinal",
                "category",
                "kind",
                "ref_id",
                "ref_no",
                "title",
                "version",
                "status",
                "state",
                "sha256",
                "size_bytes",
                "missing_reason",
                "detail",
            )
        }

    @staticmethod
    def _item_from_row(row):
        try:
            detail = json.loads(row["detail_json"] or "{}")
        except (TypeError, ValueError) as error:
            raise AccountingError("归档条目详情已损坏", 409) from error
        return {
            "ordinal": row["ordinal"],
            "category": row["category"],
            "kind": row["kind"],
            "ref_id": row["ref_id"],
            "ref_no": row["ref_no"],
            "title": row["title"],
            "version": row["version"],
            "status": row["status"],
            "state": row["state"],
            "sha256": row["sha256"],
            "size_bytes": row["size_bytes"],
            "missing_reason": row["missing_reason"],
            "detail": detail,
        }

    def _verified_manifest(self, row):
        raw = row["manifest_json"]
        try:
            manifest = json.loads(raw)
        except (TypeError, ValueError) as error:
            raise AccountingError("归档清单完整性校验失败", 409) from error
        if not isinstance(manifest, dict) or encode(manifest) != raw:
            raise AccountingError("归档清单完整性校验失败", 409)
        if digest(raw) != row["manifest_sha256"]:
            raise AccountingError("归档清单完整性校验失败", 409)
        expected = {
            "archive_id": row["id"],
            "archive_no": row["archive_no"],
            "version": row["version"],
            "book_id": row["book_id"],
            "company_id": row["company_id"],
            "period": row["period"],
            "source_package_id": row["source_package_id"],
            "source_package_version": row["source_package_version"],
            "source_manifest_sha256": row["source_manifest_sha256"],
            "basis_fingerprint": row["basis_fingerprint"],
            "items_sha256": row["items_sha256"],
            "item_count": row["item_count"],
            "missing_count": row["missing_count"],
        }
        if any(manifest.get(key) != value for key, value in expected.items()):
            raise AccountingError("归档清单与冻结记录不一致", 409)
        return manifest

    def _load_items(self, conn, row):
        self._verified_manifest(row)
        rows = conn.execute(
            "SELECT * FROM archive_items WHERE archive_id=? AND book_id=? ORDER BY ordinal",
            (row["id"], row["book_id"]),
        ).fetchall()
        items = [self._item_from_row(item) for item in rows]
        if len(items) != row["item_count"] + row["missing_count"]:
            raise AccountingError("归档条目数量不一致", 409)
        if [item["ordinal"] for item in items] != list(range(1, len(items) + 1)):
            raise AccountingError("归档条目序号不一致", 409)
        if digest(encoded([self._canonical(item) for item in items])) != row["items_sha256"]:
            raise AccountingError("归档条目完整性校验失败", 409)
        if sum(1 for item in items if item["state"] == "captured") != row["item_count"]:
            raise AccountingError("归档条目数量不一致", 409)
        return items

    def list(self, actor, book_id, *, period=None, q=None):
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id)
            target = period or book["period"]
            if not PERIOD_PATTERN.match(target):
                raise AccountingError("期间格式应为 YYYY-MM", 400)
            package = self._latest_package(conn, book_id, target)
            rows = conn.execute(
                "SELECT * FROM archive_packages WHERE book_id=? AND period=? ORDER BY version DESC",
                (book_id, target),
            ).fetchall()
            if q and q.strip():
                needle = q.strip().casefold()
                rows = [
                    row
                    for row in rows
                    if needle in row["archive_no"].casefold()
                    or needle in row["reason"].casefold()
                    or needle in row["period"].casefold()
                ]
            max_version = rows[0]["version"] if rows else 0
            rehearsal = book_is_rehearsal(book)
            lineage = book_has_payroll_lineage(conn, book_id)
            return {
                "book": self._book_view(book),
                "period": target,
                "permissions": book["permissions"],
                "purpose": book_purpose(book),
                "purpose_label": purpose_label(book),
                "rehearsal": rehearsal,
                "synthetic_lineage": lineage,
                "can_archive": bool(book["permissions"].get("export"))
                and not rehearsal
                and not lineage,
                "latest_package": self._package_summary(conn, package),
                "archives": [
                    self._view(
                        row,
                        max_version,
                        rehearsal=rehearsal,
                        synthetic_lineage=lineage,
                        purpose=book_purpose(book),
                    )
                    for row in rows
                ],
            }

    def readiness(self, actor, book_id):
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id)
            period = book["period"]
            package = self._latest_package(conn, book_id, period)
            latest = conn.execute(
                "SELECT * FROM archive_packages WHERE book_id=? AND period=? "
                "ORDER BY version DESC LIMIT 1",
                (book_id, period),
            ).fetchone()
            blockers = []
            preview = None
            recheck = None
            rehearsal = book_is_rehearsal(book)
            lineage = book_has_payroll_lineage(conn, book_id)
            if rehearsal:
                blockers.append(
                    {
                        "code": "rehearsal_book",
                        "message": "演练账套仅用于合成工资演练与内部核对，不可建立正式归档",
                    }
                )
            if lineage:
                blockers.append(
                    {
                        "code": "synthetic_payroll_lineage",
                        "message": "账套包含合成工资演练来源记录，仅可只读盘点，不可建立正式归档",
                    }
                )
            if not package:
                blockers.append(
                    {
                        "code": "no_frozen_package",
                        "message": "本账套本期尚无冻结月度交付包，不能建立归档",
                    }
                )
            else:
                snapshot = MonthlyPackageService._snapshot(package)
                items = self._build_items(conn, book, package, snapshot)
                if latest:
                    from collections import Counter

                    def key(r):
                        return digest(encoded({**self._canonical(r), "ordinal": 0}))

                    def inventory(rows):
                        return Counter(key(r) for r in rows)

                    old = self._load_items(conn, latest)
                    before, after = inventory(old), inventory(items)
                    removed = before - after
                    added = after - before
                    changed = sum(removed.values()) + sum(added.values())
                    recheck = dict(
                        archive_id=latest["id"],
                        version=latest["version"],
                        changed=changed,
                        removed=sum(removed.values()),
                        added=sum(added.values()),
                        package_changed=latest["source_package_id"] != package["id"],
                        affected_categories=sorted(
                            {
                                CATEGORY_LABELS[r["category"]]
                                for r in [*old, *items]
                                if key(r) in removed or key(r) in added
                            }
                        ),
                    )
                missing = [item for item in items if item["state"] == "missing"]
                preview = {
                    "item_count": sum(1 for item in items if item["state"] == "captured"),
                    "missing_count": len(missing),
                    "categories": self._category_counts(items),
                    "missing": [self._public_item(item) for item in missing[:100]],
                    "missing_truncated": len(missing) > 100,
                }
            if not book["permissions"].get("export"):
                blockers.append(
                    {
                        "code": "no_export_permission",
                        "message": "当前账号没有该账套的归档/导出权限",
                    }
                )
            return {
                "book": self._book_view(book),
                "period": period,
                "permissions": book["permissions"],
                "purpose": book_purpose(book),
                "purpose_label": purpose_label(book),
                "rehearsal": rehearsal,
                "synthetic_lineage": lineage,
                "can_archive": bool(book["permissions"].get("export"))
                and not rehearsal
                and not lineage,
                "latest_package": self._package_summary(conn, package),
                "latest_archive": self._view(
                    latest,
                    latest["version"],
                    rehearsal=rehearsal,
                    synthetic_lineage=lineage,
                    purpose=book_purpose(book),
                )
                if latest
                else None,
                "blockers": blockers,
                "recheck": recheck,
                "preview": preview,
            }

    def detail(self, actor, book_id, archive_id, *, category=None, state=None, q=None):
        if category is not None and category not in CATEGORY_LABELS:
            raise AccountingError("未知的归档分类", 400)
        if state is not None and state not in STATE_LABELS:
            raise AccountingError("未知的归档条目状态", 400)
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id)
            row = conn.execute(
                "SELECT * FROM archive_packages WHERE id=? AND book_id=?",
                (archive_id, book_id),
            ).fetchone()
            if not row:
                raise AccountingError("归档记录不存在或无权访问", 404)
            items = self._load_items(conn, row)
            max_version = conn.execute(
                "SELECT MAX(version) FROM archive_packages WHERE book_id=? AND period=?",
                (book_id, row["period"]),
            ).fetchone()[0]
            view = self._view(
                row,
                max_version or row["version"],
                rehearsal=book_is_rehearsal(book),
                synthetic_lineage=book_has_payroll_lineage(conn, book_id),
                purpose=book_purpose(book),
            )
            counts = self._category_counts(items)
        needle = (q or "").strip().casefold()
        shown = []
        for item in items:
            if category is not None and item["category"] != category:
                continue
            if state is not None and item["state"] != state:
                continue
            if needle:
                haystack = " ".join(
                    str(part)
                    for part in (
                        item["kind"],
                        item["ref_no"],
                        item["title"],
                        item["status"],
                        item["missing_reason"],
                        item["category"],
                        encode(item["detail"]),
                    )
                ).casefold()
                if needle not in haystack:
                    continue
            shown.append(self._public_item(item))
        return {
            "archive": view,
            "permissions": book["permissions"],
            "categories": counts,
            "items": shown,
            "filtered_count": len(shown),
            "total_count": len(items),
            "state_labels": STATE_LABELS,
            "statement": ARCHIVE_STATEMENT,
        }

    # -- item construction ----------------------------------------------

    @staticmethod
    def _writeoff_references(conn, book):
        """Freeze identifiers only. Receipt contents still require T+ export access."""
        scope = book["id"], book["company_id"], book["firm_id"]
        references = {}
        for row in conn.execute(
            "SELECT w.id,w.voucher_id,w.version,w.writeoff_status,w.suggestion_json,r.receipt_no "
            "FROM writeoff_orders w JOIN writeoff_receipts r ON r.id=w.receipt_id "
            "AND r.book_id=w.book_id AND r.company_id=w.company_id AND r.firm_id=w.firm_id "
            "WHERE w.book_id=? AND w.company_id=? AND w.firm_id=? AND w.voucher_id IS NOT NULL "
            "AND w.writeoff_status IN ('confirmed','reversed') ORDER BY w.id",
            scope,
        ).fetchall():
            proof = json.loads(row["suggestion_json"] or "{}").get("proxy_check")
            item = dict(
                order_id=row["id"],
                version=row["version"],
                status=row["writeoff_status"],
                receipt_no=row["receipt_no"],
                matched_receipts=[],
            )
            if proof:
                item["proxy_check"] = {
                    k: proof[k] for k in ("id", "document_id", "version", "attachment_id", "sha256")
                }
            references.setdefault(row["voucher_id"], []).append(item)
        if references:
            for row in conn.execute(
                "SELECT DISTINCT i.item_key,i.batch_id,i.batch_version "
                "FROM tplus_export_receipt_items i JOIN tplus_export_batches b ON b.id=i.batch_id "
                "WHERE b.book_id=? AND b.company_id=? AND b.firm_id=? AND b.dataset='vouchers' "
                "AND i.result='matched' AND i.external_ref<>'' ORDER BY i.item_key,i.batch_id,i.batch_version",
                scope,
            ).fetchall():
                for item in references.get(row["item_key"], []):
                    item["matched_receipts"].append(
                        dict(batch_id=row["batch_id"], version=row["batch_version"])
                    )
        return references

    def _build_items(self, conn, book, package, snapshot):
        book_id = book["id"]
        firm_id = book["firm_id"]
        company_id = book["company_id"]
        period = book["period"]
        files = snapshot["files"]
        manifest = snapshot["manifest"]
        file_index = {entry["path"]: entry for entry in manifest["files"]}
        items = []

        def add(category, kind, **kwargs):
            items.append(_item(len(items) + 1, category, kind, **kwargs))

        def add_missing(category, kind, **kwargs):
            items.append(_missing(len(items) + 1, category, kind, **kwargs))

        # Frozen monthly delivery package itself.
        ack = conn.execute(
            "SELECT created_at, created_by FROM monthly_delivery_acknowledgements WHERE package_id=?",
            (package["id"],),
        ).fetchone()
        snapshot_text = package["snapshot_json"]
        add(
            "delivery",
            "monthly_delivery_package",
            ref_id=package["id"],
            ref_no=f"月度交付包 v{package['version']}",
            title=f"{period} 月度交付包 v{package['version']}",
            version=str(package["version"]),
            status="frozen",
            sha256=package["manifest_sha256"],
            size_bytes=len(snapshot_text.encode("utf-8")),
            detail={
                "package_id": package["id"],
                "period": package["period"],
                "version": package["version"],
                "report_id": package["report_id"],
                "report_version": package["report_version"],
                "contact_user_id": package["contact_user_id"],
                "manifest_sha256": package["manifest_sha256"],
                "created_by": package["created_by"],
                "created_at": package["created_at"],
                "acknowledged": bool(ack),
                "acknowledged_by": ack["created_by"] if ack else None,
                "acknowledged_at": ack["created_at"] if ack else None,
            },
        )

        # Published report is frozen inside the delivery package.
        report = None
        try:
            report_doc = json.loads(files.get("published_report.json", "{}"))
            report = report_doc.get("report") if isinstance(report_doc, dict) else None
        except (TypeError, ValueError):
            report = None
        if isinstance(report, dict) and report.get("id"):
            entry = file_index.get("published_report.json", {})
            add(
                "report",
                "published_report",
                ref_id=report["id"],
                ref_no=f"报表 v{report.get('version', '')}",
                title=f"{period} 已发布报表 v{report.get('version', '')}",
                version=str(report.get("version", "")),
                status=str(report.get("status", "")),
                sha256=entry.get("sha256", digest(encoded(report))),
                size_bytes=entry.get("size_bytes", len(encoded(report))),
                detail={"report": report},
            )
        else:
            add_missing(
                "report",
                "published_report",
                title=f"{period} 已发布报表",
                reason="冻结月度交付包未包含已发布报表",
            )

        # Snapshot evidence identifiers, versions and digests. Never embed private source files.
        for kind, title, query in (
            (
                "tplus_readback",
                "账表读回",
                "SELECT id,revision AS rev,step AS state,digest FROM month_end_evidence WHERE book_id=? AND kind='external'",
            ),
            (
                "tplus_receipt",
                "凭证回执",
                "SELECT r.id,r.batch_version AS rev,r.result_status AS state,r.receipt_sha256 AS digest,r.batch_id,r.receipt_ref FROM tplus_export_receipts r JOIN tplus_export_batches b ON b.id=r.batch_id WHERE b.book_id=?",
            ),
            (
                "periodic_evidence",
                "资产与库存审批",
                "SELECT id,revision AS rev,step AS state,digest,stream,asset_id FROM periodic_evidence WHERE book_id=?",
            ),
            (
                "closing_external",
                "关账外部依据",
                "SELECT id,source_version AS rev,status AS state,content_fingerprint AS digest,source_object FROM closing_external_evidence WHERE book_id=?",
            ),
        ):
            for evidence in conn.execute(query + " ORDER BY 1", (book["id"],)).fetchall():
                detail = dict(evidence)
                blob = encoded(detail)
                add(
                    "report",
                    kind,
                    ref_id=detail["id"],
                    ref_no=title,
                    title=title,
                    version=str(detail["rev"]),
                    status=detail["state"],
                    sha256=digest(blob),
                    size_bytes=len(blob),
                    detail=detail,
                )

        # Tax filing / payment receipts (current rows only, as frozen in v2).
        try:
            tax_doc = json.loads(files.get("tax_filings.json", "{}"))
        except (TypeError, ValueError):
            tax_doc = {}
        current_filings = tax_doc.get("current") if isinstance(tax_doc, dict) else None
        current_filings = current_filings if isinstance(current_filings, list) else []
        for entry_row in current_filings:
            if not isinstance(entry_row, dict):
                continue
            ref_id = entry_row.get("id") or f"{period}:{entry_row.get('kind', 'filing')}"
            kind_label = {"vat": "增值税", "surtax": "附加税"}.get(
                str(entry_row.get("kind", "")), str(entry_row.get("kind", "申报"))
            )
            add(
                "tax",
                "tax_filing",
                ref_id=str(ref_id),
                ref_no=str(entry_row.get("external_ref") or ref_id),
                title=f"{period} {kind_label}申报/缴款回执",
                version=str(entry_row.get("workpaper_version") or ""),
                status=str(entry_row.get("status") or ""),
                sha256=digest(encoded(entry_row)),
                size_bytes=len(encoded(entry_row)),
                detail=entry_row,
            )
        if not current_filings:
            add_missing(
                "tax",
                "tax_filing",
                title=f"{period} 税务申报证据",
                reason="本期未登记任何申报或缴款回执，冻结交付包未含税务证据",
            )

        documents = self._rows(
            conn,
            "SELECT * FROM accounting_documents WHERE book_id=? AND firm_id=? "
            "AND company_id=? AND period=? ORDER BY document_no, id",
            (book_id, firm_id, company_id, period),
        )
        attachments = self._rows(
            conn,
            "SELECT a.*, d.document_no AS document_no, d.document_type AS document_type "
            "FROM accounting_document_attachments a "
            "JOIN accounting_documents d ON d.id=a.document_id AND d.book_id=a.book_id "
            "WHERE a.book_id=? AND d.book_id=? AND a.firm_id=? AND a.company_id=? "
            "AND d.period=? AND NOT EXISTS ("
            "  SELECT 1 FROM document_attachment_withdrawals w WHERE w.attachment_id=a.id"
            ") ORDER BY d.document_no, a.created_at, a.id",
            (book_id, book_id, firm_id, company_id, period),
        )
        attachment_count = {}
        for attachment in attachments:
            attachment_count[attachment["document_id"]] = (
                attachment_count.get(attachment["document_id"], 0) + 1
            )
        links = self._rows(
            conn,
            "SELECT l.document_id, l.kind, l.voucher_id FROM accounting_document_vouchers l "
            "WHERE l.book_id=? AND l.firm_id=? AND l.company_id=? AND l.voucher_id IS NOT NULL",
            (book_id, firm_id, company_id),
        )
        generation_link = {}
        reversal_link = {}
        documents_by_voucher = {}
        for link in links:
            if link["kind"] == "generation":
                generation_link[link["document_id"]] = link["voucher_id"]
            else:
                reversal_link[link["document_id"]] = link["voucher_id"]
            documents_by_voucher.setdefault(link["voucher_id"], []).append(link["document_id"])

        for doc in documents:
            label = DOCUMENT_LABELS.get(doc["document_type"], doc["document_type"])
            doc_attachments = attachment_count.get(doc["id"], 0)
            gen_voucher = generation_link.get(doc["id"])
            rev_voucher = reversal_link.get(doc["id"])
            detail = {
                "id": doc["id"],
                "document_type": doc["document_type"],
                "type_label": label,
                "document_no": doc["document_no"],
                "period": doc["period"],
                "document_date": doc["document_date"],
                "summary": doc["summary"],
                "counterparty": doc["counterparty"],
                "total_amount_cents": doc["total_amount_cents"],
                "status": doc["status"],
                "version": doc["version"],
                "reversal_of_id": doc["reversal_of_id"],
                "created_by": doc["created_by"],
                "created_at": doc["created_at"],
                "submitted_by": doc["submitted_by"],
                "submitted_at": doc["submitted_at"],
                "reviewed_by": doc["reviewed_by"],
                "reviewed_at": doc["reviewed_at"],
                "review_note": doc["review_note"],
                "attachment_count": doc_attachments,
                "generation_voucher_id": gen_voucher,
                "reversal_voucher_id": rev_voucher,
            }
            add(
                "document",
                "accounting_document",
                ref_id=doc["id"],
                ref_no=doc["document_no"],
                title=f"{label} {doc['document_no']}",
                version=str(doc["version"]),
                status=doc["status"],
                sha256=digest(encoded(detail)),
                size_bytes=len(encoded(detail)),
                detail=detail,
            )
            if doc["status"] == "draft":
                add_missing(
                    "document",
                    "document_submission",
                    ref_no=doc["document_no"],
                    title=f"{label} {doc['document_no']} 未提交复核",
                    reason="本期单据仍为草稿，未提交复核即归档",
                    detail={"document_id": doc["id"]},
                )
            elif doc["status"] == "submitted":
                add_missing(
                    "document",
                    "document_review",
                    ref_no=doc["document_no"],
                    title=f"{label} {doc['document_no']} 待复核",
                    reason="本期单据仍处于待复核状态，未完成复核即归档",
                    detail={"document_id": doc["id"]},
                )
            if doc["status"] in ("approved", "reversed"):
                if doc_attachments == 0:
                    add_missing(
                        "attachment",
                        "document_attachment",
                        ref_no=doc["document_no"],
                        title=f"{label} {doc['document_no']} 缺少附件证据",
                        reason="已复核单据没有有效附件证据",
                        detail={"document_id": doc["id"]},
                    )
                if gen_voucher is None:
                    add_missing(
                        "voucher",
                        "document_voucher",
                        ref_no=doc["document_no"],
                        title=f"{label} {doc['document_no']} 未生成凭证",
                        reason="已复核单据未关联生成凭证",
                        detail={"document_id": doc["id"]},
                    )

        for attachment in attachments:
            label = DOCUMENT_LABELS.get(attachment["document_type"], attachment["document_type"])
            detail = {
                "id": attachment["id"],
                "document_id": attachment["document_id"],
                "document_no": attachment["document_no"],
                "document_type": attachment["document_type"],
                "filename": attachment["filename"],
                "media_type": attachment["media_type"],
                "sha256": attachment["sha256"],
                "size_bytes": attachment["size_bytes"],
                "created_by": attachment["created_by"],
                "created_at": attachment["created_at"],
            }
            add(
                "attachment",
                "document_attachment",
                ref_id=attachment["id"],
                ref_no=attachment["document_no"],
                title=f"附件 {attachment['filename']}（{label} {attachment['document_no']}）",
                status="active",
                sha256=attachment["sha256"],
                size_bytes=attachment["size_bytes"],
                detail=detail,
            )

        vouchers = self._rows(
            conn,
            "SELECT * FROM vouchers WHERE book_id=? AND firm_id=? AND company_id=? "
            "AND period=? ORDER BY voucher_type, voucher_no",
            (book_id, firm_id, company_id, period),
        )
        writeoffs = self._writeoff_references(conn, book) if vouchers else {}
        for voucher in vouchers:
            detail = {
                "id": voucher["id"],
                "period": voucher["period"],
                "voucher_type": voucher["voucher_type"],
                "voucher_no": voucher["voucher_no"],
                "voucher_date": voucher["voucher_date"],
                "status": voucher["status"],
                "description": voucher["description"],
                "source_kind": voucher["source_kind"],
                "source_id": voucher["source_id"],
                "source_version": voucher["source_version"],
                "reversal_of": voucher["reversal_of"],
                "relation_kind": voucher["relation_kind"],
                "posted_by": voucher["posted_by"],
                "posted_at": voucher["posted_at"],
                "content_fingerprint": voucher["content_fingerprint"],
                "document_ids": sorted(documents_by_voucher.get(voucher["id"], [])),
            }
            if voucher["id"] in writeoffs:
                detail["writeoffs"] = writeoffs[voucher["id"]]
            fingerprint = voucher["content_fingerprint"]
            add(
                "voucher",
                "accounting_voucher",
                ref_id=voucher["id"],
                ref_no=f"{voucher['voucher_type']}-{voucher['voucher_no']}",
                title=f"{voucher['voucher_type']}字 {voucher['voucher_no']} 号 {voucher['description']}",
                version=str(voucher["source_version"] or ""),
                status=voucher["status"],
                sha256=fingerprint,
                size_bytes=len(encoded(detail)),
                detail=detail,
            )

        approvals = self._rows(
            conn,
            "SELECT * FROM oa_approval_snapshots WHERE book_id=? AND firm_id=? "
            "AND company_id=? AND period=? ORDER BY approved_at, id",
            (book_id, firm_id, company_id, period),
        )
        for approval in approvals:
            try:
                parsed_lines = json.loads(approval["lines_json"] or "[]")
            except (TypeError, ValueError):
                parsed_lines = []
            if not isinstance(parsed_lines, list):
                parsed_lines = []
            lines_text = encode(parsed_lines)
            lines_truncated = len(lines_text) > 8000
            detail = {
                "id": approval["id"],
                "oa_event_id": approval["oa_event_id"],
                "oa_version": approval["oa_version"],
                "period": approval["period"],
                "title": approval["title"],
                "approved_by": approval["approved_by"],
                "approved_at": approval["approved_at"],
                "source_sha256": approval["source_sha256"],
                "fingerprint": approval["fingerprint"],
                "line_count": len(parsed_lines),
                "lines": [] if lines_truncated else parsed_lines,
                "lines_truncated": lines_truncated,
            }
            add(
                "approval",
                "oa_approval_snapshot",
                ref_id=approval["id"],
                ref_no=approval["oa_event_id"],
                title=f"OA 审批 {approval['title']}",
                version=str(approval["oa_version"]),
                status="approved",
                sha256=digest(encoded(detail)),
                size_bytes=len(encoded(detail)),
                detail=detail,
            )

        bank_receipts = self._rows(
            conn,
            "SELECT r.*, m.id AS _match_id, m.status AS _match_status, "
            "m.updated_at AS _match_updated_at FROM connector_records r "
            "LEFT JOIN connector_bank_matches m ON m.receipt_record_id=r.id "
            "AND m.book_id=? AND m.firm_id=? AND m.company_id=? "
            "WHERE r.firm_id=? AND r.company_id=? AND r.channel='bank_receipt' "
            "AND (m.id IS NOT NULL OR EXISTS (SELECT 1 FROM connector_record_links l "
            "  WHERE l.record_id=r.id AND l.firm_id=? AND l.company_id=? AND l.book_id=? "
            "    AND l.channel='bank_receipt')) ORDER BY r.created_at, r.id",
            (
                book_id,
                firm_id,
                company_id,
                firm_id,
                company_id,
                firm_id,
                company_id,
                book_id,
            ),
        )
        for record in bank_receipts:
            record_text = record["record_json"]
            record_bytes = record_text.encode("utf-8")
            try:
                parsed_record = json.loads(record_text) if len(record_bytes) <= 8000 else None
            except (TypeError, ValueError):
                parsed_record = None
            detail = {
                "id": record["id"],
                "external_key": record["external_key"],
                "channel": record["channel"],
                "created_at": record["created_at"],
                "match_id": record["_match_id"],
                "match_status": record["_match_status"],
                "matched_at": record["_match_updated_at"],
                "record": parsed_record,
                "record_truncated": parsed_record is None,
            }
            add(
                "bank_receipt",
                "bank_receipt_record",
                ref_id=record["id"],
                ref_no=record["external_key"],
                title=f"银行回单 {record['external_key']}",
                status=record["_match_status"] or "linked",
                sha256=digest(record_text),
                size_bytes=len(record_bytes),
                detail=detail,
            )

        invoices = self._rows(
            conn,
            "SELECT * FROM invoice_import_batches WHERE book_id=? AND firm_id=? "
            "AND company_id=? ORDER BY created_at, id",
            (book_id, firm_id, company_id),
        )
        for batch in invoices:
            detail = {
                "id": batch["id"],
                "filename": batch["filename"],
                "sha256": batch["sha256"],
                "size_bytes": batch["size_bytes"],
                "row_count": batch["row_count"],
                "direction": batch["direction"],
                "created_by": batch["created_by"],
                "created_at": batch["created_at"],
            }
            add(
                "invoice",
                "invoice_import_batch",
                ref_id=batch["id"],
                ref_no=batch["filename"],
                title=f"发票导入批次 {batch['filename']}（{batch['row_count']} 行）",
                status=batch["direction"],
                sha256=batch["sha256"],
                size_bytes=batch["size_bytes"],
                detail=detail,
            )

        contracts = self._rows(
            conn,
            "SELECT * FROM lease_contracts WHERE book_id=? AND firm_id=? AND company_id=? "
            "AND start_period<=? AND end_period>=? ORDER BY start_period, id",
            (book_id, firm_id, company_id, period, period),
        )
        for contract in contracts:
            detail = {
                "id": contract["id"],
                "customer_name": contract["customer_name"],
                "customer_external_id": contract["customer_external_id"],
                "vehicle_external_id": contract["vehicle_external_id"],
                "start_period": contract["start_period"],
                "end_period": contract["end_period"],
                "monthly_cents": contract["monthly_cents"],
                "status": contract["status"],
                "version": contract["version"],
                "source_fingerprint": contract["source_fingerprint"],
                "created_by": contract["created_by"],
                "created_at": contract["created_at"],
            }
            add(
                "contract",
                "lease_contract",
                ref_id=contract["id"],
                ref_no=f"租赁合同 {contract['customer_name']} {contract['vehicle_external_id']}",
                title=(
                    f"租赁合同 {contract['customer_name']} / {contract['vehicle_external_id']}"
                    f"（{contract['start_period']}~{contract['end_period']}）"
                ),
                version=str(contract["version"]),
                status=contract["status"],
                sha256=digest(encoded(detail)),
                size_bytes=len(encoded(detail)),
                detail=detail,
            )

        if len(items) > MAX_ITEMS:
            raise AccountingError("归档条目超出单包上限，请联系管理员", 409)
        return items

    # -- writes ----------------------------------------------------------

    def _company(self, actor, book_id, capability):
        with self.db.transaction(actor=actor) as conn:
            return self.access.book(conn, actor, book_id, capability)["company_id"]

    def create(self, actor, book_id, request):
        fingerprint = digest(encoded(request.model_dump()))
        company_id = self._company(actor, book_id, "export")
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            if not self.db.is_postgres:
                conn.create_function(
                    "archive_sha256",
                    1,
                    lambda value: digest(value) if isinstance(value, str) else None,
                    deterministic=True,
                )
            book = self.access.book(conn, actor, book_id, "export")
            if book["company_id"] != company_id:
                raise AccountingError("账套企业范围已变化，请重试", 409)
            require_formal_output_allowed(conn, book, action="建立凭证归档")
            existing = conn.execute(
                "SELECT * FROM archive_packages WHERE book_id=? AND created_by=? "
                "AND idempotency_key=?",
                (book_id, actor.user_id, request.idempotency_key),
            ).fetchone()
            if existing:
                if existing["request_fingerprint"] != fingerprint:
                    raise AccountingError("幂等标识已用于不同的归档请求", 409)
                max_version = conn.execute(
                    "SELECT MAX(version) FROM archive_packages WHERE book_id=? AND period=?",
                    (book_id, existing["period"]),
                ).fetchone()[0]
                return self._view(
                    existing,
                    max_version or existing["version"],
                    purpose=book_purpose(book),
                )
            package = self._latest_package(conn, book_id, book["period"])
            if not package:
                raise AccountingError("本账套本期尚无冻结月度交付包，不能建立归档", 409)
            snapshot = MonthlyPackageService._snapshot(package)
            items = self._build_items(conn, book, package, snapshot)
            previous = conn.execute(
                "SELECT * FROM archive_packages WHERE book_id=? AND period=? "
                "ORDER BY version DESC LIMIT 1",
                (book_id, book["period"]),
            ).fetchone()
            version = (previous["version"] if previous else 0) + 1
            archive_id = str(uuid4())
            archive_no = f"ARC-{book['period'].replace('-', '')}-{version:04d}"
            items_sha256 = digest(encoded([self._canonical(item) for item in items]))
            captured = sum(1 for item in items if item["state"] == "captured")
            missing = len(items) - captured
            try:
                report = json.loads(snapshot["files"]["published_report.json"])["report"]
            except (KeyError, TypeError, ValueError) as error:
                raise AccountingError("冻结月度交付包缺少已发布报表", 409) from error
            basis = {
                "book_id": book_id,
                "company_id": book["company_id"],
                "period": book["period"],
                "source_package_id": package["id"],
                "source_package_version": package["version"],
                "source_manifest_sha256": package["manifest_sha256"],
                "report_id": report.get("id"),
                "report_version": report.get("version"),
                "report_content_hash": report.get("content_hash") or "",
                "items_sha256": items_sha256,
                "item_count": captured,
                "missing_count": missing,
            }
            basis_fingerprint = digest(encoded(basis))
            stamp = now()
            manifest = {
                "schema_version": 1,
                "archive_id": archive_id,
                "archive_no": archive_no,
                "version": version,
                "book_id": book_id,
                "firm_id": book["firm_id"],
                "company_id": book["company_id"],
                "period": book["period"],
                "created_by": actor.user_id,
                "created_at": stamp,
                "source_package_id": package["id"],
                "source_package_version": package["version"],
                "source_manifest_sha256": package["manifest_sha256"],
                "report_id": report.get("id"),
                "report_version": report.get("version"),
                "supersedes_id": previous["id"] if previous else None,
                "basis_fingerprint": basis_fingerprint,
                "items_sha256": items_sha256,
                "item_count": captured,
                "missing_count": missing,
                "reason": request.reason,
                "categories": self._category_counts(items),
                "statement": ARCHIVE_STATEMENT,
            }
            manifest_json = encode(manifest)
            manifest_sha256 = digest(manifest_json)
            conn.execute(
                "INSERT INTO archive_packages(id,archive_no,book_id,firm_id,company_id,"
                "period,version,source_package_id,source_package_version,"
                "source_manifest_sha256,manifest_json,manifest_sha256,items_sha256,"
                "basis_fingerprint,item_count,missing_count,supersedes_id,reason,"
                "idempotency_key,request_fingerprint,created_by,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    archive_id,
                    archive_no,
                    book_id,
                    book["firm_id"],
                    book["company_id"],
                    book["period"],
                    version,
                    package["id"],
                    package["version"],
                    package["manifest_sha256"],
                    manifest_json,
                    manifest_sha256,
                    items_sha256,
                    basis_fingerprint,
                    captured,
                    missing,
                    previous["id"] if previous else None,
                    request.reason,
                    request.idempotency_key,
                    fingerprint,
                    actor.user_id,
                    stamp,
                ),
            )
            for item in items:
                conn.execute(
                    "INSERT INTO archive_items(id,archive_id,book_id,firm_id,company_id,"
                    "ordinal,category,kind,ref_id,ref_no,title,version,status,state,"
                    "sha256,size_bytes,missing_reason,detail_json) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        str(uuid4()),
                        archive_id,
                        book_id,
                        book["firm_id"],
                        book["company_id"],
                        item["ordinal"],
                        item["category"],
                        item["kind"],
                        item["ref_id"],
                        item["ref_no"],
                        item["title"],
                        item["version"],
                        item["status"],
                        item["state"],
                        item["sha256"],
                        item["size_bytes"],
                        item["missing_reason"],
                        encode(item["detail"]),
                    ),
                )
            write_download_audit(
                conn,
                actor,
                action="archive.create",
                object_id=archive_id,
                company_id=book["company_id"],
                book_id=book_id,
                details={
                    "kind": "voucher_archive",
                    "archive_no": archive_no,
                    "version": version,
                    "item_count": captured,
                    "missing_count": missing,
                    "manifest_sha256": manifest_sha256,
                    "basis_fingerprint": basis_fingerprint,
                },
            )
            row = conn.execute(
                "SELECT * FROM archive_packages WHERE id=?", (archive_id,)
            ).fetchone()
            return self._view(row, version, purpose=book_purpose(book))

    # -- download --------------------------------------------------------

    @staticmethod
    def _readme(book, row, manifest, items):
        esc = escape
        counts = manifest.get("categories") or []
        parts = [
            "<!doctype html>",
            '<html lang="zh-CN"><head><meta charset="utf-8">',
            f"<title>电子凭证档案 {esc(row['archive_no'])}</title>",
            "<style>body{font-family:sans-serif;max-width:960px;margin:2rem auto;line-height:1.6}"
            "table{border-collapse:collapse;width:100%}td,th{border:1px solid #ccc;padding:4px 8px;text-align:left}"
            "code{font-family:monospace}</style></head><body>",
            f"<h1>电子凭证档案 {esc(row['archive_no'])}</h1>",
            f"<p>账套：{esc(book['name'])}（{esc(book['company_name'])}），期间：{esc(row['period'])}，"
            f"版本：{esc(str(row['version']))}，状态：{esc(str(manifest.get('status', 'current')))}</p>",
            f"<p>归档理由：{esc(row['reason'])}</p>",
            "<p>本归档仅冻结数据库内的清单、证据引用与哈希，不包含 PDF/A、OFD、电子签章或可信时间戳。</p>",
            "<h2>来源</h2>",
            f"<p>冻结月度交付包：<code>{esc(row['source_package_id'])}</code> 版本 "
            f"{esc(str(row['source_package_version']))}，清单 SHA-256："
            f"<code>{esc(row['source_manifest_sha256'])}</code></p>",
            f"<p>本归档清单 SHA-256：<code>{esc(row['manifest_sha256'])}</code>；"
            f"条目 SHA-256：<code>{esc(row['items_sha256'])}</code>；"
            f"依据指纹：<code>{esc(row['basis_fingerprint'])}</code></p>",
            "<h2>分类统计</h2>",
            "<table><thead><tr><th>分类</th><th>已归集</th><th>缺件</th><th>合计</th></tr></thead><tbody>",
        ]
        for count in counts:
            parts.append(
                "<tr><td>"
                + esc(CATEGORY_LABELS.get(count.get("key", ""), str(count.get("key", ""))))
                + "</td><td>"
                + esc(str(count.get("captured", 0)))
                + "</td><td>"
                + esc(str(count.get("missing", 0)))
                + "</td><td>"
                + esc(str(count.get("total", 0)))
                + "</td></tr>"
            )
        parts.append("</tbody></table>")
        missing_items = [item for item in items if item["state"] == "missing"]
        if missing_items:
            parts.append("<h2>缺件清单</h2><ul>")
            for item in missing_items:
                parts.append(
                    "<li>" + esc(item["title"]) + " — " + esc(item["missing_reason"]) + "</li>"
                )
            parts.append("</ul>")
        parts.append("</body></html>")
        return "\n".join(parts)

    def download(self, actor, book_id, archive_id):
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "export")
            row = conn.execute(
                "SELECT * FROM archive_packages WHERE id=? AND book_id=?",
                (archive_id, book_id),
            ).fetchone()
            if not row:
                raise AccountingError("归档记录不存在或无权访问", 404)
            manifest = self._verified_manifest(row)
            items = self._load_items(conn, row)
            package = conn.execute(
                "SELECT * FROM monthly_delivery_packages WHERE id=? AND book_id=?",
                (row["source_package_id"], book_id),
            ).fetchone()
            if (
                not package
                or package["version"] != row["source_package_version"]
                or package["manifest_sha256"] != row["source_manifest_sha256"]
            ):
                raise AccountingError("归档来源交付包缺失或已被改动", 409)
            snapshot = MonthlyPackageService._snapshot(package)
        stream = io.BytesIO()
        with ZipFile(stream, "w", compression=ZIP_STORED) as archive:
            contents = {
                "README.html": self._readme(book, row, manifest, items),
                "manifest.json": row["manifest_json"],
                "items.json": encode([self._canonical(item) for item in items]),
            }
            for name, data in sorted(contents.items()):
                entry = ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                entry.external_attr = 0o600 << 16
                archive.writestr(entry, data.encode("utf-8"))
            for path, data in sorted(snapshot["files"].items()):
                entry = ZipInfo(f"source/{path}", date_time=(1980, 1, 1, 0, 0, 0))
                entry.external_attr = 0o600 << 16
                archive.writestr(entry, data.encode("utf-8"))
        content = stream.getvalue()
        with self.db.transaction(
            write=True,
            actor=actor,
            company_id=book["company_id"],
            write_scope="company",
        ) as conn:
            current_book = self.access.book(conn, actor, book_id, "export")
            if current_book["company_id"] != book["company_id"]:
                raise AccountingError("账套企业范围已变化，请重试", 409)
            current = conn.execute(
                "SELECT * FROM archive_packages WHERE id=? AND book_id=?",
                (archive_id, book_id),
            ).fetchone()
            if not current:
                raise AccountingError("归档记录不存在或无权访问", 404)
            write_download_audit(
                conn,
                actor,
                action="archive.download",
                object_id=archive_id,
                company_id=book["company_id"],
                book_id=book_id,
                details={
                    "kind": "voucher_archive",
                    "archive_no": current["archive_no"],
                    "version": current["version"],
                    "sha256": digest(content),
                    "size_bytes": len(content),
                },
            )
        return content
