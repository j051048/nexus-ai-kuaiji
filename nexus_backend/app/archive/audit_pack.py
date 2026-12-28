"""Scoped inspection copies of a current archive. Private files never enter the frozen snapshot."""

import csv
import io
import json
from dataclasses import dataclass
from zipfile import ZIP_STORED, ZipFile, ZipInfo

from ..accounting.audit import write_download_audit
from ..accounting.domain import AccountingError
from ..accounting.purpose import require_formal_output_allowed
from ..accounting.service import safe_csv_text
from ..delivery.monthly_package import MonthlyPackageService, money
from ..documents.fleet import check_change
from ..fsc.sheet_vouchers import _file, verify_source
from ..reports.xlsx import render_report_xlsx
from .service import digest, encoded

# This endpoint returns a single in-memory download. Never silently truncate evidence.
MAX_ORIGINALS = 1000
MAX_BYTES = 64 * 1024 * 1024
SUFFIX = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "application/pdf": "pdf",
    "application/xml": "xml",
    "text/csv": "csv",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx",
}
SCOPE_NOTE = (
    "仅含本期最新归档、冻结账表及获授权的已登记原件。"
    "原件范围为已提交资料、已映射业务附件、单据附件和已记账汇总凭证的行业原表。"
    "税务回执、银行回单等其他引用只随冻结记录列示。"
    "未列缺件不代表已收齐所有资料。文件校验值不能替代电子签章。"
)


@dataclass
class Inventory:
    summary: dict
    files: dict
    originals: list
    missing: list


def _independent(vouchers, frozen):
    if {row["id"] for row in vouchers} != {row["id"] for row in frozen} or len(vouchers) != len(
        frozen
    ):
        raise AccountingError("记账凭证与冻结清单不一致，请重新归档", 409)
    for row in vouchers:
        if (
            row["status"] != "posted"
            or row["review_mode"] != "independent"
            or not row["review_maker_id"]
            or not row["review_reviewer_id"]
            or row["review_maker_id"] == row["review_reviewer_id"]
        ):
            raise AccountingError("存在未记账或未经独立复核的凭证，不能下载迎检包", 409)


def _originals(conn, actor, book, items, files, plans, vouchers):
    """Resolve only frozen references through the same visibility gates as their sources."""
    found = {}
    bid = book["id"]

    def add(kind, ref, meta):
        if not meta or any(ref[k] != meta[k] for k in ("sha256", "size_bytes", "media_type")):
            raise AccountingError("归档原件缺失或与登记内容不一致，不能下载迎检包", 409)
        found[(kind, ref["id"])] = (
            {"kind": kind, **{k: ref[k] for k in ("id", "sha256", "size_bytes", "media_type")}},
            {k: meta[k] for k in ("storage_key", "filename", "media_type", "sha256", "size_bytes")},
        )

    requests = {
        original["id"]: item["id"]
        for item in json.loads(files["materials.json"])["items"]
        for original in item["original_refs"]
    }
    for ref in json.loads(files["originals_index.json"])["items"]:
        if ref["kind"] == "material" and ref["id"] in requests:
            row = plans._request(conn, actor, requests[ref["id"]])
            if row["book_id"] != bid:
                raise AccountingError("原件不在当前账套", 404)
            matches = plans.attachments._rows(conn, actor, row, [ref["id"]])
            add("material", ref, matches[0] if matches else None)
        elif ref["kind"] == "business":
            row = conn.execute(
                "SELECT a.* FROM business_attachments a JOIN business_mappings m ON m.event_id=a.event_id "
                "WHERE a.id=? AND a.firm_id=? AND m.book_id=?",
                (ref["id"], actor.firm_id, bid),
            ).fetchone()
            if (
                not row
                or plans.business._event(conn, actor, row["event_id"])["company_id"]
                != book["company_id"]
            ):
                raise AccountingError("业务原件不存在或无权访问", 404)
            add("business", ref, row)
        else:
            raise AccountingError("无法核实资料来源，请重新归档", 409)
    for item in items:
        if item["kind"] != "document_attachment" or item["state"] != "captured":
            continue
        ref = item["detail"]
        doc = conn.execute(
            "SELECT * FROM accounting_documents WHERE id=? AND book_id=? AND company_id=? AND firm_id=? AND period=?",
            (ref["document_id"], bid, book["company_id"], actor.firm_id, book["period"]),
        ).fetchone()
        if not doc:
            raise AccountingError("单据不存在或无权查看", 404)
        check_change(conn, doc, actor)
        attachment = conn.execute(
            "SELECT * FROM accounting_document_attachments a WHERE id=? AND document_id=? AND book_id=? "
            "AND company_id=? AND firm_id=? AND NOT EXISTS (SELECT 1 FROM document_attachment_withdrawals w WHERE w.attachment_id=a.id)",
            (ref["id"], doc["id"], bid, book["company_id"], actor.firm_id),
        ).fetchone()
        add("document", ref, attachment)
    # The archive duty is checked in this transaction and again after the
    # storage reads. It authorizes this frozen package, never the raw sheet API.
    rights = book["permissions"]
    can_include_sheet = (
        rights["edit"]
        or rights["review"]
        or (rights["export"] and "archive_manager" in plans.access.duty_roles(conn, actor, bid))
    )
    for voucher in vouchers:
        if voucher["source_kind"] != "draft":
            continue
        source = conn.execute(
            "SELECT s.* FROM drafts d JOIN sources s ON s.id=d.source_id AND s.book_id=d.book_id WHERE d.id=? AND d.book_id=?",
            (voucher["source_id"], bid),
        ).fetchone()
        if not source:
            raise AccountingError("记账凭证的制单依据不可用，请核对权限与来源", 409)
        row = verify_source(conn, source, voucher["source_id"])
        if row:
            if not can_include_sheet:
                raise AccountingError("缺少行业原表查看权限，请由有权人员核对", 403)
            add("industry", row, _file(conn, row))
    if len(found) > MAX_ORIGINALS:
        raise AccountingError("原件数量超过单包上限，未生成迎检包", 413)
    return list(found.values())


def _csv(headers, rows):
    out = io.StringIO(newline="")
    writer = csv.writer(out)
    writer.writerow(headers)
    for row in rows:
        writer.writerow([safe_csv_text(str(value)) if value is not None else "" for value in row])
    return out.getvalue().encode("utf-8-sig")


def _missing_csv(missing):
    return _csv(
        ["归档序号", "事项", "缺件原因"], ((m["ordinal"], m["title"], m["reason"]) for m in missing)
    )


def _voucher_csv(vouchers):
    return _csv(
        [
            "日期",
            "凭证字",
            "凭证号",
            "行次",
            "摘要",
            "科目编码",
            "科目名称",
            "借方（元）",
            "贷方（元）",
            "凭证标识",
            "来源类别",
            "来源标识",
        ],
        (
            (
                v["voucher_date"],
                v["voucher_type"],
                v["voucher_no"],
                line["line_no"],
                v["description"],
                line["code_snapshot"],
                line["name_snapshot"],
                money(line["debit_cents"]),
                money(line["credit_cents"]),
                v["id"],
                v["source_kind"],
                v["source_id"],
            )
            for v in vouchers
            for line in v["lines"]
        ),
    )


def _original_csv(entries):
    labels = {
        "material": "资料原件",
        "business": "业务事项附件",
        "document": "单据附件",
        "industry": "行业原表",
    }
    return _csv(
        ["包内路径", "类别", "原件标识", "SHA-256"],
        (
            (item["path"], labels[item["kind"]], item["id"], item["sha256"])
            for item in entries
            if "kind" in item
        ),
    )


class AuditPack:
    def __init__(self, archive, storage):
        self.archive = archive
        self.db = archive.db
        self.storage = storage
        self.monthly = MonthlyPackageService(self.db)

    def _inventory(self, conn, actor, bid, aid):
        archive = self.archive
        book = archive.access.book(conn, actor, bid, "export")
        require_formal_output_allowed(conn, book, action="导出迎检包")
        scope = (bid, book["period"])
        row = conn.execute(
            "SELECT * FROM archive_packages WHERE book_id=? AND period=? ORDER BY version DESC LIMIT 1",
            scope,
        ).fetchone()
        if not row or row["id"] != aid:
            raise AccountingError("请在本期最新归档中重新检查迎检资料", 409)
        items = archive._load_items(conn, row)
        package = archive._latest_package(conn, *scope)
        if (
            row["company_id"] != book["company_id"]
            or row["firm_id"] != actor.firm_id
            or not package
            or package["id"] != row["source_package_id"]
            or package["manifest_sha256"] != row["source_manifest_sha256"]
            or package["version"] != row["source_package_version"]
            or not conn.execute(
                "SELECT 1 FROM internal_period_locks WHERE book_id=? AND period=?", scope
            ).fetchone()
        ):
            raise AccountingError("请核对锁期状态并按最新冻结交付包重新归档", 409)
        snapshot = self.monthly._snapshot(package)
        manifest = snapshot["manifest"]
        if (
            manifest["book_id"],
            manifest["company_id"],
            manifest["period"],
            manifest["package_id"],
        ) != (bid, book["company_id"], book["period"], package["id"]):
            raise AccountingError("冻结交付包与当前账套范围不一致", 409)
        files = snapshot["files"]
        report = self.monthly.reports._current_in_transaction(conn, actor, package["report_id"])
        frozen = json.loads(files["published_report.json"])["report"]
        if (
            report["book_id"] != bid
            or report["period"] != book["period"]
            or report["status"] != "published"
            or not report["reviewed_by"]
            or report["reviewed_by"] == report["created_by"]
            or any(frozen[k] != report[k] for k in ("id", "version", "content_hash", "reviewed_by"))
        ):
            raise AccountingError("请核实独立复核及已发布报表版本", 409)
        vouchers = archive._rows(
            conn,
            "SELECT id,status,review_mode,review_maker_id,review_reviewer_id,source_kind,source_id FROM vouchers "
            "WHERE book_id=? AND period=? AND firm_id=? AND company_id=? ORDER BY id",
            (*scope, actor.firm_id, book["company_id"]),
        )
        _independent(vouchers, json.loads(files["formal_vouchers.json"]))
        current = archive._build_items(conn, book, package, snapshot)
        if digest(encoded([archive._canonical(i) for i in current])) != row["items_sha256"]:
            raise AccountingError("归档依据已变化，请重新核实并建立最新归档", 409)
        refs = _originals(conn, actor, book, items, files, self.monthly.plans, vouchers)
        missing = [
            {"ordinal": i["ordinal"], "title": i["title"], "reason": i["missing_reason"]}
            for i in items
            if i["state"] == "missing"
        ]
        sources = {
            "archive/manifest.json": row["manifest_json"].encode(),
            "archive/items.json": encoded([archive._canonical(i) for i in items]),
            "source/manifest.json": snapshot["manifest_json"].encode(),
            **{"source/" + k: v.encode() for k, v in files.items()},
        }
        size = sum(map(len, sources.values())) + sum(r["size_bytes"] for r, _ in refs)
        if size > MAX_BYTES:
            raise AccountingError("资料超过单包 64 MB 上限，未生成迎检包", 413)
        summary = {
            "book_id": bid,
            "company_id": book["company_id"],
            "company_name": book["company_name"],
            "period": book["period"],
            "archive_id": aid,
            "archive_no": row["archive_no"],
            "archive_sha256": row["manifest_sha256"],
            "source_sha256": package["manifest_sha256"],
            "missing_count": len(missing),
            "original_count": len(refs),
            "voucher_count": len(vouchers),
            "scope_note": SCOPE_NOTE,
        }
        summary["fingerprint"] = digest(encoded([summary, [r for r, _ in refs]]))
        return Inventory(summary, sources, refs, missing)

    def preview(self, actor, bid, aid):
        with self.db.transaction(actor=actor) as conn:
            inventory = self._inventory(conn, actor, bid, aid)
            return {**inventory.summary, "missing": inventory.missing[:10]}

    def _zip(self, inventory):
        summary = inventory.summary
        entries = []
        out = io.BytesIO()
        with ZipFile(out, "w", compression=ZIP_STORED) as bundle:

            def write(path, data, ref=None):
                info = ZipInfo(path)
                info.external_attr = 0o600 << 16
                bundle.writestr(info, data)
                if out.tell() > MAX_BYTES:
                    raise AccountingError("资料超过单包 64 MB 上限，未生成迎检包", 413)
                entries.append(
                    {"path": path, "sha256": digest(data), "size_bytes": len(data), **(ref or {})}
                )

            for path, data in sorted(inventory.files.items()):
                write(path, data)
            report = json.loads(inventory.files["source/published_report.json"])
            write(
                "report.xlsx",
                render_report_xlsx(
                    report["content"],
                    company_name=summary["company_name"],
                    period=summary["period"],
                    report_version=report["report"]["version"],
                    published_at=report["report"]["published_at"] or "",
                ),
            )
            write("missing.csv", _missing_csv(inventory.missing))
            write(
                "vouchers.csv",
                _voucher_csv(json.loads(inventory.files["source/formal_vouchers.json"])),
            )
            write(
                "README.txt",
                (
                    f"{summary['company_name']} {summary['period']} {summary['archive_no']} 迎检资料\n"
                    f"记账凭证 {summary['voucher_count']} 张，原件 {summary['original_count']} 份，缺件 {summary['missing_count']} 项。\n"
                    "report.xlsx 为财务报表。source 下的 account_balances.csv 为科目余额表，formal_books.json 为账簿，"
                    "formal_vouchers.json 为记账凭证。archive 下为冻结归档清单。missing.csv 列出缺件。\n"
                    "vouchers.csv 为凭证分录，originals.csv 为原件对照表。以冻结记录为准。\n"
                    "manifest.json 可逐文件核对 SHA-256。整个 ZIP 的摘要请与系统下载审计记录比对。\n"
                    + SCOPE_NOTE
                ).encode("utf-8-sig"),
            )
            for index, (ref, meta) in enumerate(inventory.originals, start=1):
                if self.storage is None:
                    raise AccountingError("无法访问原件库，未生成迎检包", 409)
                data = self.storage.read(meta)
                if len(data) != ref["size_bytes"] or digest(data) != ref["sha256"]:
                    raise AccountingError("原件完整性校验失败，未生成迎检包", 409)
                suffix = SUFFIX.get(ref["media_type"], "bin")
                write(f"originals/{index:04d}.{suffix}", data, ref)
            write("originals.csv", _original_csv(entries))
            write("manifest.json", encoded({"schema_version": 1, **summary, "files": entries}))
        if out.tell() > MAX_BYTES:
            raise AccountingError("资料超过单包 64 MB 上限，未生成迎检包", 413)
        return out.getvalue()

    def download(self, actor, bid, aid, fingerprint):
        with self.db.transaction(actor=actor) as conn:
            inventory = self._inventory(conn, actor, bid, aid)
        if fingerprint != inventory.summary["fingerprint"]:
            raise AccountingError("资料范围已变化，请重新检查迎检资料", 409)
        # Storage reads never hold a database transaction. Recheck the entire scope on return.
        content = self._zip(inventory)
        company = inventory.summary["company_id"]
        with self.db.transaction(
            write=True, actor=actor, company_id=company, write_scope="company"
        ) as conn:
            current = self._inventory(conn, actor, bid, aid)
            if current.summary["fingerprint"] != fingerprint:
                raise AccountingError("迎检资料已变化，未导出，请重新检查", 409)
            write_download_audit(
                conn,
                actor,
                action="archive.audit_pack.download",
                object_id=aid,
                company_id=company,
                book_id=bid,
                details={
                    "sha256": digest(content),
                    "size_bytes": len(content),
                    "fingerprint": fingerprint,
                    "original_count": current.summary["original_count"],
                    "missing_count": current.summary["missing_count"],
                },
            )
        return content
