#!/usr/bin/env python
"""Generate the C5 synthetic taxi-company full-month golden sample.

Every value is synthesized. No customer data, real credentials or real
channels are used. The command builds a throwaway SQLite database, drives the
whole month through the public service APIs (connectors, documents, payments,
accrual, vouchers, reports) and writes a deterministic golden JSON.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "nexus_backend"))
sys.path.insert(0, str(ROOT / "nexus_backend" / "tests"))

from taxi_golden_sample import run_golden  # noqa: E402

DEFAULT_OUT = ROOT / "docs/pilot/templates/taxi_golden_2026-10.json"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--db", type=Path, default=None)
    args = parser.parse_args(argv)

    with tempfile.TemporaryDirectory(prefix="nexus-c5-taxi-") as tmp:
        db_path = args.db if args.db is not None else Path(tmp) / "taxi-golden.db"
        golden = run_golden(db_path)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(golden, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"已写入合成金样例：{args.out}")
    print(
        "单据 {documents} 张，凭证 {vouchers} 张，试算平衡 {debit} = {credit} 分，"
        "报表 {status}/{mode}，利润 {profit} 分".format(
            documents=len(golden["documents"]),
            vouchers=sum(1 for item in golden["documents"] if item["voucher"]),
            debit=golden["trial_balance_totals"]["debit_cents"],
            credit=golden["trial_balance_totals"]["credit_cents"],
            status=golden["report"]["status"],
            mode=golden["report"]["mode"],
            profit=golden["report"]["profit_cents"],
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
