"""Bounded candidate selection. No model-supplied tool, query, identity or parameters."""

from typing import Literal
from pydantic import Field

from ..accounting.service import fingerprint
from .contracts import Contract
from .readers import TOOLS


class Decision(Contract):
    decision: Literal["read", "ask", "finish", "handoff"]
    candidate_id: str = Field(min_length=1, max_length=40)
    reason_code: Literal["missing_fact", "missing_batch", "coverage", "manual_review"]


def choices(items):
    if not items:
        return []
    if "delivery_batch" in items[-1].missing:
        return [("ask", "delivery_batch", "missing_batch"), ("handoff", "", "manual_review")]
    seen = {item.tool for item in items}
    pending = list(
        dict.fromkeys(
            tool
            for item in items
            for tool in item.next_candidates
            if tool in TOOLS and tool not in seen
        )
    )
    if len(pending) < 2:
        return []
    return [("read", tool, "missing_fact") for tool in pending] + [
        ("finish", "", "coverage"),
        ("handoff", "", "manual_review"),
    ]


def project(items, options):
    # The only egress is server enums, ordinal IDs and booleans. In particular
    # no OCR, receipt text, package IDs, account data or conversation history.
    return {
        "goal": "delivery_blocker",
        "known": [{"tool": i.tool, "verified": i.status == "ok"} for i in items if i.tool in TOOLS],
        "candidates": [
            {
                "id": f"C{len(items)}-{index}",
                "decision": action,
                "target": tool,
                "reason_code": reason,
            }
            for index, (action, tool, reason) in enumerate(options)
        ],
    }


def resolve(request, decision):
    for c in request["candidates"]:
        if (c["id"], c["decision"], c["reason_code"]) == (
            decision.candidate_id,
            decision.decision,
            decision.reason_code,
        ):
            return c["target"] if decision.decision == "read" else decision.decision
    return "handoff"


def policy_hash(model, price, limits, version):
    return fingerprint(
        {
            "model": model,
            "price": price,
            "limits": limits,
            "prompt": version,
            "tools": {k: v.version for k, v in TOOLS.items()},
        }
    )
