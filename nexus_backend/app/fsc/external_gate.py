"""External T+ primary-ledger completion gate.

When a company has switched its ledger authority to external T+ (or has an
active caliber rule designating an external T+ source), internal review alone
must not mark reports or monthly delivery packages as complete. The company
needs (1) an active versioned caliber rule that designates the external source
and its reference, (2) an independent review of the internal report, and
(3) a T+ export receipt matched item-by-item for the current batch version.
"""

from __future__ import annotations

from ..tplus.authority import authority_mode
from .caliber import EXTERNAL_AUTHORITY_SOURCES, FscCaliberService


def _blocker(code: str, message: str, owner: str, entry: str) -> dict[str, str]:
    return {"code": code, "message": message, "owner": owner, "entry": entry}


def external_completion_gate(conn, book: dict, *, report=None, stage: str) -> dict:
    mode = authority_mode(conn, book["firm_id"], book["company_id"])
    rule = FscCaliberService.active_for_period(
        conn, book["company_id"], "financial_report", book["period"]
    )
    external_rule = bool(rule and rule["authority_source"] in EXTERNAL_AUTHORITY_SOURCES)
    required = mode == "external" or external_rule
    if not required:
        return {
            "required": False,
            "stage": stage,
            "authority": mode,
            "rule": None,
            "receipt": None,
            "blockers": [],
        }
    blockers: list[dict[str, str]] = []
    if rule is None:
        blockers.append(
            _blocker(
                "caliber_rule_missing",
                "外部 T+ 主账缺少生效口径规则：须先启用经另一授权人确认的期间口径，"
                "指定权威来源与唯一业务键",
                "事务所管理员",
                "口径规则 · 生效版本",
            )
        )
    elif rule["authority_source"] not in EXTERNAL_AUTHORITY_SOURCES or not rule["authority_ref"]:
        blockers.append(
            _blocker(
                "authority_source_missing",
                "生效口径未指定外部 T+ 权威来源或来源引用，不得对外标记已完成",
                "事务所管理员",
                "口径规则 · 权威来源",
            )
        )
    if report is not None and (
        not report["reviewed_by"] or report["reviewed_by"] == report["created_by"]
    ):
        blockers.append(
            _blocker(
                "independent_review_missing",
                "报表缺少独立复核人，外部 T+ 主账不得按内部完成对外交付或发布",
                "项目复核人",
                "财务报表 · 独立复核",
            )
        )
    # Select the current voucher batch before looking for a receipt. A positive
    # older receipt must not mask a newer export, mismatch or changed ledger.
    from ..tplus.service import TplusService

    batch = conn.execute(
        "SELECT id,current_version,content_sha256,status FROM tplus_export_batches "
        "WHERE firm_id=? AND company_id=? AND book_id=? AND period=? AND dataset='vouchers' "
        "ORDER BY created_at DESC,id DESC LIMIT 1",
        (book["firm_id"], book["company_id"], book["id"], book["period"]),
    ).fetchone()
    from ..accounting.domain import AccountingError

    receipt_row = None
    try:
        matches = (
            batch
            and batch["status"] == "receipt_matched"
            and TplusService.current_voucher_export_matches(conn, book, batch)
        )
    except AccountingError as error:
        # Keep listing the six-table discrepancies when the mapping has also changed.
        matches = False
        blockers.append(
            _blocker("tplus_config_stale", str(error.detail), "财务主管", "主账设置与 T+ 交接")
        )
    if matches:
        receipt_row = conn.execute(
            "SELECT r.id,r.batch_id,r.batch_version,r.receipt_ref,r.result_status,"
            "r.matched_count,r.diff_count,r.received_at "
            "FROM tplus_export_receipts r "
            "WHERE r.batch_id=? AND r.batch_version=? AND r.result_status='matched' "
            "AND r.matched_count>0 AND r.diff_count=0 "
            "ORDER BY r.received_at DESC,r.id DESC LIMIT 1",
            (batch["id"], batch["current_version"]),
        ).fetchone()
    receipt = dict(receipt_row) if receipt_row else None
    if receipt:
        from ..tplus.handoff import posted_keys

        if (
            len(posted_keys(conn, batch["id"], batch["current_version"]))
            != receipt["matched_count"]
        ):
            receipt = None
    if receipt is None:
        blockers.append(
            _blocker(
                "tplus_receipt_missing",
                "外部 T+ 主账缺少当前批次版本逐项一致且标明已记账的 T+ 回执，不得对外标记已完成",
                "复核人",
                "T+ 导出批次 · 回执",
            )
        )
    # The six sheets can only be reconciled after internal publication.
    # A third-party upload or a successful receipt cannot replace this check.
    readback = None
    if stage == "monthly_delivery" and report is not None:
        from ..documents.month_end import current, latest, report_matches

        evidence = current(conn, book, latest(conn, book["id"], "external"))
        if not (
            evidence
            and evidence.get("scope") == "ledger_v1"
            and evidence["status"] == "signed"
            and not evidence.get("errors")
            and report_matches(evidence, report)
        ):
            blockers.append(
                _blocker(
                    "tplus_readback_missing",
                    "外部主账六表尚未逐项核对并独立复核，或报表版本已变化。请处理差异后重新核对",
                    "核算会计、财务主管",
                    "T+ 交接 · 六表核对",
                )
            )
        else:
            readback = {
                k: evidence[k]
                for k in ("revision", "digest", "report_id", "report_version", "report_hash")
            }
    from ..tplus.handoff import bridge_mapping

    mapping = bridge_mapping(conn, book)
    return {
        "mapping": mapping["fingerprint"] if mapping else None,
        "required": True,
        "readback": readback,
        "stage": stage,
        "authority": mode,
        "rule": {
            "id": rule["id"],
            "version": int(rule["version"]),
            "subject": rule["subject"],
            "period_from": rule["period_from"],
            "period_to": rule["period_to"],
            "authority_source": rule["authority_source"],
            "authority_ref": rule["authority_ref"],
            "fingerprint": rule["fingerprint"],
        }
        if rule
        else None,
        "receipt": receipt,
        "blockers": blockers,
    }


def external_completion_error(gate: dict) -> str:
    return "外部 T+ 主账对外完成被阻断：" + "；".join(
        item["message"] for item in gate.get("blockers", [])
    )
