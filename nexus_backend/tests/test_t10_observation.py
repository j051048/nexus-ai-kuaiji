import csv

import pytest
from scripts import t10_pilot as pilot


def fill(path, blind=False):
    with path.open(encoding="utf-8-sig") as stream:
        rows = list(csv.reader(stream))
    for row in rows[1:]:
        if blind:
            row[2:] = ["基础设置", "25", "1", "0", "0", "0", "0", "0", "0", "0"]
        else:
            for i, cell in enumerate(row):
                if cell == "":
                    row[i] = "1"
    save(path, rows)
    return rows


def save(path, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        csv.writer(stream).writerows(rows)


def test_denominator_time_and_zero_tolerance(tmp_path):
    pilot.prepare(tmp_path / "kit", "2026-12", "taxi01")
    path = tmp_path / "kit" / "blind.csv"
    with pytest.raises(ValueError):
        pilot.blind(path)
    rows = fill(path, True)
    assert len(rows) == 37 and pilot.blind(path)["independent"] == 6
    rows[1][3] = "31"
    save(path, rows)
    assert pilot.blind(path)["independent"] == 5
    assert pilot.blind(path)["target_met"]
    rows[1][-1] = "1"
    save(path, rows)
    assert not pilot.blind(path)["target_met"]
    rows[1] = rows[2]
    save(path, rows)
    with pytest.raises(ValueError):
        pilot.blind(path)


def test_dual_period_handover_and_external_work(tmp_path):
    folder = tmp_path / "kit"
    pilot.prepare(folder, "2026-12", "taxi01")
    with pytest.raises(FileExistsError):
        pilot.prepare(folder, "2026-12", "taxi01")
    with pytest.raises(ValueError):
        pilot.compare(folder, "2026-12", "taxi01")
    shifts = fill(folder / "shifts.csv")
    totals = fill(folder / "totals.csv")
    result = pilot.compare(folder, "2026-12", "taxi01")
    assert list(result) == ["2026-12", "2027-01"]
    assert result["2027-01"]["共享"]["协作分钟"] == 16
    assert result["2026-12"]["共享"]["中心分钟"] == 20
    assert result["2026-12"]["checks"]["reduction_reportable"] is False
    totals[-1][-1] = "15"
    save(folder / "totals.csv", totals)
    assert "review_backlog_up" in str(
        pilot.compare(folder, "2026-12", "taxi01")["2027-01"]["checks"]
    )
    with pytest.raises(ValueError):
        pilot.compare(folder, "2026-12", "taxi02")
    shifts[-1][-1] = ""
    save(folder / "shifts.csv", shifts)
    with pytest.raises(ValueError):
        pilot.compare(folder, "2026-12", "taxi01")


def test_blind_timer_and_help_are_per_person(tmp_path):
    folder = tmp_path / "blind"
    pilot.prepare(folder, "2026-12", "taxi01")
    path = folder / "blind.csv"
    rows = fill(path, True)
    rows[4][3] = "61"
    rows[2][5] = "1"
    rows[7][5] = "1"
    save(path, rows)
    report = pilot.blind(path)
    assert report["independent"] == 4 and not report["target_met"]
    assert report["overdue"] == 1 and report["help_count"] == 2
    assert report["by_cohort"] == {"首次": 3, "熟练": 1}
    rows[7][5] = "-1"
    save(path, rows)
    with pytest.raises(ValueError):
        pilot.blind(path)
