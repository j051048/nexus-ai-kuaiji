"""Playwright shard manifests must cover the unsharded test collection exactly."""

from scripts import check_playwright_shards as shard_manifest


def test_collect_specs_walks_nested_suites_and_inherits_file() -> None:
    report = {
        "suites": [
            {
                "title": "file.spec.ts",
                "file": "file.spec.ts",
                "specs": [{"id": "a", "title": "one", "line": 3}],
                "suites": [
                    {
                        "title": "describe",
                        "specs": [{"id": "b", "title": "two", "line": 9}],
                    }
                ],
            }
        ]
    }
    assert shard_manifest.collect_specs(report) == [
        {"id": "a", "file": "file.spec.ts", "title": "one", "line": 3},
        {"id": "b", "file": "file.spec.ts", "title": "two", "line": 9},
    ]


def test_summary_requires_exact_disjoint_partition() -> None:
    full = [
        {"id": "a", "file": "one.spec.ts"},
        {"id": "b", "file": "one.spec.ts"},
        {"id": "c", "file": "two.spec.ts"},
    ]
    rows = [
        {"id": "a", "file": "one.spec.ts", "shard": 1},
        {"id": "b", "file": "one.spec.ts", "shard": 2},
        {"id": "c", "file": "two.spec.ts", "shard": 2},
    ]
    result = shard_manifest.summarize(full, rows, [1, 2])
    assert result["ok"] is True
    assert result["shards"] == [{"specs": 1, "files": 1}, {"specs": 2, "files": 2}]

    broken = shard_manifest.summarize(full, [rows[0], rows[0], rows[1]], [1, 2])
    assert broken["ok"] is False
    assert broken["missing_ids"] == ["c"]
    assert broken["duplicate_ids"] == ["a"]
