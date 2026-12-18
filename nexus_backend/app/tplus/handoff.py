"""Evidence derived from immutable batch items and original return files."""

import csv
import hashlib
import io
import json

from ..accounting.domain import AccountingError
from ..opening.foundation import check_aux


def dimensions(conn, book, aux):
    if not aux:
        return ""
    check_aux(conn, book, aux)
    values = {}
    for kind, value in sorted(aux.items()):
        if kind in ("project", "counterparty"):
            match = conn.execute(
                "SELECT code FROM company_master_entities WHERE id=? AND company_id=? AND firm_id=? AND kind=? AND active=1",
                (value, book["company_id"], book["firm_id"], kind),
            ).fetchone()
            if not match:
                raise AccountingError("辅助档案缺少企业内编码，请核对档案", 409)
            value = match["code"]
        values[kind] = value
    return json.dumps(values, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def posted_keys(conn, batch_id, version):
    """A success receipt means acceptance only. Require an explicit matched posting row."""
    found = set()
    for receipt in conn.execute(
        "SELECT id,content_text,receipt_sha256 FROM tplus_export_receipts WHERE batch_id=? AND batch_version=?",
        (batch_id, version),
    ).fetchall():
        raw = receipt["content_text"]
        if hashlib.sha256(raw.encode()).hexdigest() != receipt["receipt_sha256"]:
            raise AccountingError("原始回执校验失败，请核查文件", 409)
        if "已记账" not in raw:
            continue
        matched = {
            r["item_key"]
            for r in conn.execute(
                "SELECT item_key FROM tplus_export_receipt_items WHERE receipt_id=? AND result='matched'",
                (receipt["id"],),
            ).fetchall()
        }
        for row in csv.reader(io.StringIO(raw)):
            if len(row) == 10 and row[8].strip() == "已记账" and row[3].strip() in matched:
                found.add(row[3].strip())
    return found


def annotate(conn, batch, version, items, receipts):
    last = next((x for x in receipts if x["batch_version"] == version), None)
    posted = posted_keys(conn, batch["id"], version)
    index = {r["item_key"]: r for r in last["items"]} if last else {}
    for item in items:
        key = item["item_key"]
        evidence = index.get(key, {})
        state = {"matched": "accepted", "rejected": "rejected"}.get(
            evidence.get("result"), "unknown" if last else "exported"
        )
        if state == "accepted" and key in posted:
            state = "posted"
        item.update(stage=state, external_ref=evidence.get("external_ref", ""))
    return items
