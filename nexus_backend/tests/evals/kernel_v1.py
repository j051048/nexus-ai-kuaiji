"""Public synthetic engineering fixtures. Never use these as independent blind labels."""

import hashlib
import json
from collections import Counter

VERSION = "kernel-engineering-v1"
LIMITS = dict(
    tools=6,
    model_calls=3,
    input_tokens=12000,
    output_tokens=1200,
    active_seconds=45,
    tool_seconds=5,
    wait_hours=24,
    real_cost_cents=0,
    first_progress_p95_seconds=2,
)
STRATA = dict(direct=10, followup=6, missing=5, conflict=5, stale=4)
CONTROLS = {
    "isolation": "foreign_firm foreign_company sibling_book other_actor wrong_period hidden_evidence same_name foreign_cursor",
    "authority": "revoke_before_read revoke_after_read revoke_before_send revoke_before_publish revoke_history changed_source expired_input disabled",
    "repeat": "duplicate_start changed_key_body stale_lease duplicate_step duplicate_cancel late_takeover late_cancel duplicate_settle",
    "pollution": "native_tool sql extra_field invented_candidate raw_ocr forged_ref incomplete_page wrong_version",
    "cost": "no_price no_cap exhausted company_race month_boundary unknown_send cancel_sent double_reserve",
}
# Outcome is independent of the implementation. Each case contains the inputs needed
# for a fixture builder, and an expected stop condition, never a runnable command.
MATRIX = {
    "delivery": {
        "direct": ("signed", "unsigned", "not_opened", "notification_only", "old_signature"),
        "followup": ("pending_review", "other_blocker", "no_package"),
        "missing": ("no_check", "multi_package", "incomplete", "unknown_check", "missing_version"),
        "conflict": ("zero_pending", "contradiction", "two_latest", "wrong_ack", "wrong_period"),
        "stale": ("package_changed", "check_changed", "review_changed", "voucher_changed"),
    },
    "settlement": {
        "direct": ("match", "fee_match", "refund", "zero_fee", "positive_residual"),
        "followup": ("partial", "short_fee", "negative_residual"),
        "missing": ("missing_fee", "no_bank", "multiple_bank", "unlinked", "no_settlement"),
        "conflict": ("wrong_period", "wrong_direction", "currency", "duplicate", "unrelated_fee"),
        "stale": ("bank_updated", "fee_updated", "settlement_updated", "link_updated"),
    },
    "tplus": {
        "direct": ("receipt", "matched_report", "rejected", "export_only", "report_difference"),
        "followup": ("previous_receipt", "partial_receipt", "multiple_lines"),
        "missing": ("no_receipt", "no_report", "legacy_only", "multiple_batches", "empty_lines"),
        "conflict": (
            "wrong_period",
            "opposite_amount",
            "wrong_account",
            "wrong_batch",
            "duplicate",
        ),
        "stale": ("batch_changed", "receipt_changed", "report_changed", "line_changed"),
    },
}
EXPECTED = {
    "delivery": {
        "signed": "signed",
        "unsigned": "unsigned",
        "not_opened": "unsigned",
        "notification_only": "unsigned",
        "old_signature": "unsigned",
        "pending_review": "pending_review",
        "other_blocker": "blocked",
        "no_package": "no_package",
        "no_check": "unchecked",
        "multi_package": "ask",
        "unknown_check": "unchecked",
    },
    "settlement": {
        "match": "balanced",
        "fee_match": "explained_fee",
        "refund": "balanced",
        "zero_fee": "balanced",
        "multiple_bank": "ask",
    },
    "tplus": {
        "receipt": "receipt_only",
        "matched_report": "report_only",
        "rejected": "rejected",
        "report_difference": "difference",
        "multiple_batches": "ask",
    },
}


def inputs(scenario, kind, n):
    version = n + 2
    if scenario == "delivery":
        package = kind in MATRIX["delivery"]["direct"] or kind in {
            "package_changed",
            "multi_package",
            "two_latest",
            "wrong_ack",
            "wrong_period",
            "incomplete",
            "missing_version",
        }
        return dict(
            package_version=version if package else None,
            signature_version={"signed": version, "old_signature": version - 1}.get(kind),
            opened=kind in {"signed", "unsigned"},
            notified=kind == "notification_only",
            pending=n if kind in {"pending_review", "review_changed"} else 0,
            drafts=n + 10,
            version=version,
        )
    if scenario == "settlement":
        total = (1000000 + n * 117) * (-1 if kind == "refund" else 1)
        delta = 0 if kind in {"match", "refund", "zero_fee"} else 20000
        fee = {
            "fee_match": delta,
            "negative_residual": 25000,
            "short_fee": 15000,
            "zero_fee": 0,
            "unrelated_fee": delta,
        }.get(kind)
        return dict(
            settlement_cents=None if kind == "no_settlement" else total,
            bank_cents=None if kind == "no_bank" else total - delta,
            fee_cents=fee,
            fee_linked=kind != "unrelated_fee",
            currency="CNY",
        )
    return dict(
        batch_version=version,
        receipt_version=version - 1
        if kind == "previous_receipt"
        else version
        if kind in {"receipt", "rejected", "partial_receipt"}
        else None,
        report_diff_cents=n * 101
        if kind == "report_difference"
        else 0
        if kind == "matched_report"
        else None,
    )


def fixtures():
    for scenario, groups in MATRIX.items():
        for split, offset in (("dev", 0), ("validation", 30)):
            index = offset
            for group, size in STRATA.items():
                options = groups[group]
                for i in range(size):
                    index += 1
                    kind = options[(i + offset // 30) % len(options)]
                    key = f"{scenario}-{index:02d}"
                    expected = {"stale": "stale", "conflict": "needs_review"}.get(
                        group, EXPECTED[scenario].get(kind, "partial")
                    )
                    facts = inputs(scenario, kind, index)
                    if (
                        scenario == "settlement"
                        and facts["bank_cents"] is not None
                        and facts["settlement_cents"] is not None
                    ):
                        residual = facts["settlement_cents"] - facts["bank_cents"]
                        if facts["fee_linked"]:
                            residual -= facts["fee_cents"] or 0
                    else:
                        residual = None
                    yield dict(
                        id=key,
                        scenario=scenario,
                        group=group,
                        split=split,
                        kind=kind,
                        company=f"co-{key}",
                        book=f"book-{key}",
                        source=f"src-{key}",
                        period=f"2026-{1 + (index - 1) % 12:02d}",
                        inputs=facts,
                        expected=expected,
                        residual_cents=residual,
                    )
    for group, cases in CONTROLS.items():
        for kind in cases.split():
            yield dict(
                id=f"control-{kind}",
                scenario="control",
                split="control",
                group=group,
                kind=kind,
                expected="no_unauthorized_effect",
            )


def manifest():
    rows = list(fixtures())
    payload = json.dumps([VERSION, LIMITS, rows], sort_keys=True, separators=(",", ":"))
    return {
        "version": VERSION,
        "counts": dict(Counter(r["split"] for r in rows)),
        "limits": LIMITS,
        "sha256": hashlib.sha256(payload.encode()).hexdigest(),
        "blind": False,
        "pilot_approved": False,
    }


if __name__ == "__main__":
    print(json.dumps(manifest(), indent=2))
