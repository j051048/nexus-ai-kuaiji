"""Fixed expectations are deliberately independent of settlement and report outputs."""

from copy import deepcopy
import csv

import pytest

from scripts.plt09_measurement import ROLES
from scripts.shared_pilot_records import export_records


def _example():
    periods = [(i, p) for i in range(1, 6) for p in ("2026-12", "2027-01")]
    return {
        "strict_five": False,
        "augmented": True,
        "roster": [[i, p, k, k] for i, p in periods for k in "ABCDE"],
        "scorecard": [[i, p, k, label, "未采集"] for i, p in periods for k, label in ROLES],
        "periods": [
            dict(
                entity=i,
                period=p,
                customer_acknowledged=True,
                bank_closing_cents=889971 if p == "2026-12" else 779942,
                payable_remaining_cents=1000000,
                strict_five_blocker="tplus_requires_joint_capabilities",
                **{
                    k: f"{i}-{p}-{k}"
                    for k in (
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
                },
            )
            for i, p in periods
        ],
        "successful_mutating_requests_including_replays": [
            ["administrator", area, 1] for area in ("reports", "tplus", "b04-close")
        ],
    }


def test_local_records_only_and_no_missing_denominators(tmp_path):
    sample = _example()
    export_records(sample, tmp_path / "valid")
    for name, n in (("roster", 50), ("scorecard", 150), ("periods", 10), ("comparison", 20)):
        with (tmp_path / "valid" / (name + ".csv")).open(encoding="utf-8-sig") as file:
            assert len(list(csv.reader(file))) == n + 1

    def invalid(change):
        data = deepcopy(sample)
        change(data)
        with pytest.raises(ValueError):
            export_records(data, tmp_path / "bad")
        assert not (tmp_path / "bad").exists()

    invalid(lambda d: d.update(strict_five=True))
    invalid(lambda d: d["roster"][5].__setitem__(3, "sixth"))
    invalid(lambda d: d["periods"][1].update(batch_id=d["periods"][0]["batch_id"]))
    invalid(lambda d: d["periods"][1].update(bank_closing_cents=973190))
    invalid(lambda d: d["periods"][0].update(customer_acknowledged=False))
    invalid(lambda d: d["periods"][0].update(attachment_id=""))
    invalid(lambda d: d["periods"][1].update(payable_remaining_cents=0))
    invalid(lambda d: d["scorecard"].pop())
    invalid(lambda d: d["scorecard"][1].__setitem__(4, "0"))
    invalid(lambda d: d.update(successful_mutating_requests_including_replays=[]))


def test_daily_scope_cannot_absorb_governance(tmp_path):
    data = _example()
    data.update(
        strict_five=True, augmented=False, admin_setup_only=dict(books=10, companies=5, opening=120)
    )
    for r in data["periods"]:
        r["strict_five_blocker"] = None
    calls = [["administrator", a, n] for a, n in data["admin_setup_only"].items()]
    calls.extend(
        [
            ["B", "reports", 40],
            ["E", "reports", 30],
            ["B", "b04-close", 20],
            ["E", "b04-close", 20],
            ["E", "tplus", 20],
            ["A", "tplus", 40],
            ["C", "business", 10],
            ["D", "business", 10],
        ]
    )
    data["successful_mutating_requests_including_replays"] = calls
    export_records(data, tmp_path / "daily")
    calls.append(["administrator", "posting", 1])
    with pytest.raises(ValueError):
        export_records(data, tmp_path / "bad")
