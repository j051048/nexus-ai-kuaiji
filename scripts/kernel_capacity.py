"""Read only successful synthetic pytest measurements. Never enable a feature here."""

import argparse
import json
import math
from pathlib import Path
from xml.etree import ElementTree


def require(value):
    if not value:
        raise ValueError("缺少完整且成功的隔离测量，不可生成容量结论")


def properties(path, tests):
    tree = ElementTree.parse(path)
    cases = tree.findall(".//testcase")
    require(len(cases) == len(tests) and {e.get("name") for e in cases} == tests)
    require(all(e.find(tag) is None for tag in ("skipped", "error", "failure") for e in cases))
    pairs = [
        (e.get("name"), e.get("value")) for e in tree.findall(".//testsuite/properties/property")
    ]
    require(len(pairs) == len(dict(pairs)))
    return dict(pairs)


def decision(rows, shutdown):
    require(type(shutdown) in (float, int) and 0 < shutdown < 600)
    require(len(rows) == 3)
    for width, row in enumerate(rows):
        require(row["width"] == width and row["legacy"] == 50)
        require(row["runs"] == (100 if width else 0) and row["mixed"] == (50 if width else 0))
        require(set(row["legacy_by_kind_ms"]) == {"chat", "ocr", "proposal"})
        values = [row["legacy_ms"], *row["legacy_by_kind_ms"].values()]
        if width:
            values.extend(row[k] for k in ("p95_ms", "mixed_ms", "quiet_ms"))
        require(all(type(v) in (float, int) and math.isfinite(v) and v > 0 for v in values))
    off, serial, pair = rows
    old = [100 * (r["legacy_ms"] / off["legacy_ms"] - 1) for r in rows[1:]]
    gain = 100 * (1 - pair["p95_ms"] / serial["p95_ms"])
    gates = {
        "serial_legacy": serial["legacy_ms"] * 10 <= off["legacy_ms"] * 11,
        "parallel_legacy": pair["legacy_ms"] * 10 <= off["legacy_ms"] * 11,
        "speed": pair["p95_ms"] * 5 <= serial["p95_ms"] * 4,
    }
    return dict(
        dataset="synthetic-k7-v1",
        companies=10,
        books_per_company=5,
        legacy_per_wave=dict(ocr=17, proposal=17, chat=16),
        provider_delay_ms=40,
        timing="wave start through observed terminal status, nearest rank, 40ms polling",
        shutdown_seconds=shutdown,
        measurements=rows,
        legacy_change_pct=dict(serial=round(old[0], 2), parallel=round(old[1], 2)),
        investigation_p95_reduction_pct=round(gain, 2),
        performance_gates=gates,
        real_model_calls=0,
        signed_cost_limit=None,
        parallel_release=False,
    )


def report(capacity, shutdown, warm=None):
    measurements = properties(capacity, {f"test_load[{i}]" for i in range(3)})
    stopped = properties(shutdown, {"test_shutdown_and_legacy_recovery"})
    rows = [json.loads(measurements[f"capacity-{i}"]) for i in range(3)]
    seconds = float(stopped["shutdown_seconds"])
    summary = decision(rows, seconds)
    if warm:
        baseline = json.loads(properties(warm, {"test_load[0]"})["capacity-0"])
        second = decision([baseline, *rows[1:]], seconds)
        summary["repeat_off"] = {
            "measurement": baseline,
            "legacy_change_pct": second["legacy_change_pct"],
            "performance_gates": second["performance_gates"],
        }
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("capacity", type=Path)
    parser.add_argument("shutdown", type=Path)
    parser.add_argument("--repeat-off", type=Path)
    args = parser.parse_args()
    print(
        json.dumps(
            report(args.capacity, args.shutdown, args.repeat_off),
            ensure_ascii=False,
            indent=2,
            allow_nan=False,
        )
    )
