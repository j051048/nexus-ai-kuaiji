"""Sensitive-data redaction for F3 eval samples and audit replay."""

from __future__ import annotations

import re
from typing import Any

REDACTION_POLICY = "agent-redaction-v1"
MASK = "[已脱敏]"

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
ID_CARD_RE = re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")
BANK_CARD_RE = re.compile(r"(?<!\d)\d{16,19}(?!\d)")
PHONE_RE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")

# Patterns that indicate real personal identifiers (used to reject raw data
# from synthetic datasets; synthetic bank-scenario account numbers are allowed).
PII_PATTERNS = (
    ("email", EMAIL_RE),
    ("id_card", ID_CARD_RE),
    ("phone", PHONE_RE),
)
TEXT_PATTERNS = (
    ("email", EMAIL_RE),
    ("id_card", ID_CARD_RE),
    ("bank_card", BANK_CARD_RE),
    ("phone", PHONE_RE),
)

SENSITIVE_KEYS = frozenset(
    {
        "account",
        "account_no",
        "account_number",
        "bank_account",
        "bank_account_no",
        "bank_account_number",
        "bank_card",
        "bank_card_no",
        "card_no",
        "id_card",
        "id_number",
        "id_no",
        "phone",
        "mobile",
        "tel",
        "telephone",
        "email",
        "taxpayer_id",
        "taxpayer_no",
        "credit_code",
        "counterparty",
        "counterparty_name",
        "customer_name",
        "seller",
        "buyer",
        "payee",
        "payer",
        "address",
        "contact",
        "holder",
        "owner_name",
        "employee_name",
        "bank_name",
    }
)
_SENSITIVE_TOKENS = frozenset(
    {
        "account",
        "accounts",
        "card",
        "phone",
        "mobile",
        "tel",
        "telephone",
        "email",
        "taxpayer",
        "idcard",
        "contact",
        "payee",
        "payer",
        "counterparty",
        "seller",
        "buyer",
        "customer",
    }
)


def is_sensitive_key(key: str) -> bool:
    normalized = re.sub(r"[^a-z0-9]+", "_", str(key).lower()).strip("_")
    if not normalized:
        return False
    if normalized in SENSITIVE_KEYS:
        return True
    tokens = set(normalized.split("_"))
    return bool(tokens & _SENSITIVE_TOKENS)


def redact_text(value: str) -> str:
    result = value
    for _, pattern in TEXT_PATTERNS:
        result = pattern.sub(MASK, result)
    return result


def redact_data(value: Any) -> tuple[Any, dict[str, Any]]:
    """Recursively redact sensitive keys and patterns.

    Returns ``(redacted_value, summary)`` where ``summary`` is safe to store.
    """

    masked = [0]

    def walk(obj: Any, *, sensitive_context: bool = False) -> Any:
        if isinstance(obj, dict):
            out: dict[str, Any] = {}
            for key, item in obj.items():
                if is_sensitive_key(str(key)):
                    if item is None or item == "" or item == [] or item == {}:
                        out[key] = item
                    else:
                        out[key] = MASK
                        masked[0] += 1
                    continue
                out[key] = walk(item, sensitive_context=sensitive_context)
            return out
        if isinstance(obj, list):
            return [walk(item, sensitive_context=sensitive_context) for item in obj]
        if isinstance(obj, str):
            if sensitive_context and obj.strip():
                masked[0] += 1
                return MASK
            replaced = redact_text(obj)
            if replaced != obj:
                masked[0] += 1
            return replaced
        return obj

    redacted = walk(value)
    return redacted, {
        "applied": True,
        "policy": REDACTION_POLICY,
        "masked_fields": masked[0],
        "mask": MASK,
    }


def find_pii_kinds(value: Any) -> list[str]:
    """Return sorted kinds of personal identifiers found in string values."""

    found: set[str] = set()

    def walk(obj: Any) -> None:
        if isinstance(obj, dict):
            for item in obj.values():
                walk(item)
        elif isinstance(obj, list):
            for item in obj:
                walk(item)
        elif isinstance(obj, str):
            for kind, pattern in PII_PATTERNS:
                if pattern.search(obj):
                    found.add(kind)

    walk(value)
    return sorted(found)
