"""Classify original occurrences separately from effective bank transactions."""

from collections import defaultdict, deque

from ..accounting.domain import AccountingError
from ..accounting.invariants import money_to_cents


def repeated_lines(rows):
    """Also works with v1 previews whose duplicate status has no subtype."""
    first = {}
    for row in rows:
        if not row.get("source"):
            continue
        key = row["source"]["stable_transaction_id"]
        if key in first:
            yield row["line"], first[key]
        else:
            first[key] = row.get("original_position", row["line"])


def classify(rows):
    repeats = dict(repeated_lines(rows))
    sums = {
        key: {"income": 0, "expense": 0}
        for key in ("original", "coverage", "historical", "excluded", "new")
    }
    incomplete = False
    for row in rows:
        if row["errors"]:
            incomplete = True
            continue
        source = row["source"]
        side = source["direction"]
        amount = money_to_cents(source["amount"])
        sums["original"][side] += amount
        if row["line"] in repeats:
            row.update(duplicate_kind="same_file", repeated_position=repeats[row["line"]])
            sums["excluded"][side] += amount
        else:
            sums["coverage"][side] += amount
            if row["status"] == "duplicate":
                row["duplicate_kind"] = "historical"
                sums["historical"][side] += amount
            else:
                sums["new"][side] += amount
    return {
        key: None
        if incomplete and key in ("original", "coverage")
        else {side: f"{n // 100}.{n % 100:02d}" for side, n in amounts.items()}
        for key, amounts in sums.items()
    }


def compare_rows(before, rows, headers, columns):
    """Pair identical rows before matching a changed row by unique transaction ID."""

    def identity(row):
        for field in ("stable_transaction_id", "external_id"):
            if field in columns and (key := row["raw"][columns[field]].strip()):
                return key
        return None

    exact = defaultdict(deque)
    for row in before:
        exact[tuple(row["raw"])].append(row)
    unmatched = []
    for row in rows:
        same = exact[tuple(row["raw"])]
        if same:
            original = same.popleft()
            row["previous_position"] = original.get("original_position", original["line"])
        else:
            unmatched.append(row)
    available = defaultdict(list)
    for bucket in exact.values():
        for row in bucket:
            available[identity(row)].append(row)
    added = updated = 0
    for row in unmatched:
        key = identity(row)
        candidates = available[key]
        if not key:
            candidates = [r for r in candidates if r["line"] == row["line"]]
        if len(candidates) != 1:
            row["change"] = "added"
            added += 1
            continue
        original = candidates[0]
        available[key].remove(original)
        row["previous_position"] = original.get("original_position", original["line"])
        row["change"] = "updated"
        row["changed_fields"] = [
            header for header, old, new in zip(headers, original["raw"], row["raw"]) if old != new
        ]
        row["previous_raw"] = original["raw"]
        updated += 1
    removed = []
    repeats = dict(repeated_lines(before))
    for bucket in available.values():
        for original in bucket:
            raw = original["raw"]
            position = original.get("original_position", original["line"])
            if original["line"] in repeats and original["status"] == "duplicate":
                reason = "同批重复"
            elif (
                not identity(original)
                and not raw[columns["date"]].strip()
                and raw[columns["description"]].strip().startswith(("说明", "小计", "合计"))
            ):
                reason = "说明或小计"
            else:
                raise AccountingError(f"原表第{position}行缺失或交易号已变，请保留该行并核实", 409)
            removed.append({"original_position": position, "reason": reason, "raw": raw})
    return {"updated": updated, "added": added, "removed": removed}
