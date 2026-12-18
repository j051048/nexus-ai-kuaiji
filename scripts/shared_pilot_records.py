"""Export the local shared47 drill only. No sign-off, staffing or deployment verdict."""

import argparse
from collections import Counter
import csv
import json
from pathlib import Path

from scripts.plt09_measurement import Cell, ROLES, write_csv


# Fixed inputs for the two-month synthetic exercise, in cents.
EXPECTED = {"2026-12": 889971, "2027-01": 779942}
JOBS = dict(A="档案", B="核算", C="税务", D="出纳", E="复核")
IDS = (
    "book_id",
    "opening_version_id",
    "attachment_id",
    "event_id",
    "voucher_id",
    "payment_voucher_id",
    "workbook_voucher_id",
    "report_id",
    "bank_account_id",
    "batch_id",
    "archive_id",
    "package_id",
)


def _check(condition, message):
    if not condition:
        raise ValueError(message)


def _csv(path, columns, rows):
    with path.open("x", encoding="utf-8-sig", newline="") as f:
        out = csv.writer(f)
        out.writerow(columns)
        out.writerows(rows)


def export_records(data, directory):
    strict = data["strict_five"] is True and data["augmented"] is False
    _check(strict or (data["strict_five"] is False and data["augmented"] is True), "演练模式不一致")
    cells = [(n, p) for n in range(1, 6) for p in EXPECTED]
    rows = data["periods"]
    _check(Counter((r["entity"], r["period"]) for r in rows) == Counter(cells), "缺期或重复")
    for key in IDS:
        ids = [r[key] for r in rows]
        _check(
            all(isinstance(x, str) and x.strip() and x[0].isalnum() for x in ids)
            and len(set(ids)) == 10,
            f"缺少或复用 {key}",
        )
    comparisons = []
    for r in rows:
        i, p = r["entity"], r["period"]
        _check(
            r["customer_acknowledged"] is True
            and r["strict_five_blocker"]
            == (None if strict else "tplus_requires_joint_capabilities"),
            "签收或五岗阻断证据缺失",
        )
        for account, expected, value in (
            ("1002", EXPECTED[p], r["bank_closing_cents"]),
            ("2202", 1000000, r["payable_remaining_cents"]),
        ):
            _check(type(value) is int and value == expected, "跨期金额不符")
            comparisons.append(
                [i, p, account, expected, value, value - expected, r["book_id"], r["report_id"]]
            )
    roster = data["roster"]
    _check(
        Counter((i, p, k) for i, p, k, u in roster)
        == Counter((i, p, k) for i, p in cells for k in JOBS),
        "岗位不完整",
    )
    users = {k: u for i, p, k, u in roster}
    _check(
        len(set(users.values())) == 5
        and all(u and u[0].isalnum() and users[k] == u for i, p, k, u in roster),
        "五岗人员不一致",
    )
    expected_cards = [[i, p, k, label, "未采集"] for i, p in cells for k, label in ROLES]
    _check(sorted(data["scorecard"]) == sorted(expected_cards), "服务分母、标题或采集状态不符")
    calls = data["successful_mutating_requests_including_replays"]
    _check(
        all(
            who in {*JOBS, "administrator", "external"}
            and area.isascii()
            and area.replace("-", "").replace("_", "").isalnum()
            and area[0].isalnum()
            and type(n) is int
            and n > 0
            for who, area, n in calls
        ),
        "无效请求计数",
    )
    if strict:
        counts = {(who, area): n for who, area, n in calls}
        setup = {area: n for who, area, n in calls if who == "administrator"}
        _check(
            len(counts) == len(calls)
            and setup == data.get("admin_setup_only")
            and set(setup) == {"opening", "books", "companies"}
            and setup["books"] == 10
            and setup["companies"] == 5,
            "管理员介入日常办理或漏报开账",
        )
        for who, area, n in (
            ("B", "reports", 40),
            ("E", "reports", 30),
            ("B", "b04-close", 20),
            ("E", "b04-close", 20),
            ("A", "tplus", 40),
            ("E", "tplus", 20),
        ):
            _check(counts.get((who, area)) == n, "岗位办理记录不完整")
        _check(
            all(counts.get((k, "business"), 0) >= 10 for k in ("C", "D")), "部门审批或财务核验缺失"
        )
    else:
        _check(
            {"reports", "b04-close", "tplus"}
            <= {area for who, area, n in calls if who == "administrator"},
            "不能忽略治理支援",
        )
    directory.mkdir(parents=True, exist_ok=False)
    _csv(
        directory / "comparison.csv",
        ["合成法人", "期间", "科目", "预期分", "实测分", "差额分", "账套", "报表"],
        comparisons,
    )
    _csv(
        directory / "roster.csv",
        ["合成法人", "期间", "岗位", "合成账号", "职责"],
        ([i, p, k, u, JOBS[k]] for i, p, k, u in roster),
    )
    cols = (
        "entity",
        "period",
        *IDS,
        "bank_closing_cents",
        "payable_remaining_cents",
        "customer_acknowledged",
        "strict_five_blocker",
    )
    _csv(directory / "periods.csv", cols, ([r[c] for c in cols] for r in rows))
    _csv(directory / "requests.csv", ["合成身份", "接口域", "抽样非GET成功请求含重放"], calls)
    write_csv(
        [Cell(f"demo{i}", f"合成法人{i}", k, label, p) for i, p, k, label, _ in expected_cards],
        directory / "scorecard.csv",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    export_records(json.loads(args.evidence.read_text(encoding="utf8")), args.output)
