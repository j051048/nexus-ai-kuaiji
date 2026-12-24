"""Playwright shard manifests must cover the unsharded test collection exactly."""

from scripts import check_playwright_shards as shard_manifest


def test_collect_specs_walks_nested_suites_and_inherits_file() -> None:
    report = {
        "suites": [
            {
                "title": "file.spec.ts",
                "file": "file.spec.ts",
                "specs": [
                    {
                        "id": "a",
                        "title": "one",
                        "line": 3,
                        "tests": [{"projectName": "chromium"}],
                    }
                ],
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
        {
            "id": "a",
            "file": "file.spec.ts",
            "title": "one",
            "line": 3,
            "project": "chromium",
        },
        {"id": "b", "file": "file.spec.ts", "title": "two", "line": 9, "project": ""},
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


def test_fix08_empty_manifest_or_empty_shard_must_fail() -> None:
    """FIX08.2: 空全集或存在 0 用例必跑分片不得判为通过。"""
    assert shard_manifest.summarize([], [], [0, 0, 0, 0])["ok"] is False
    full = [{"id": "a", "file": "one.spec.ts"}]
    rows = [{"id": "a", "file": "one.spec.ts", "shard": 1}]
    assert shard_manifest.summarize(full, rows, [1, 0])["ok"] is False


def test_fix08_verify_execution_reports_detects_missing_unexecuted_skipped_flaky_and_drift(
    tmp_path,
) -> None:
    """FIX08.2: 实跑报告核验必须拦截仅清单未执行、失败退出、截断 JSON、跳过、跨候选及重试偶发。"""
    verify = getattr(shard_manifest, "verify_execution_reports", None)
    assert callable(verify), "verify_execution_reports 尚未实现"

    expected = [
        {"id": "s1", "file": "a.spec.ts", "title": "用例一", "project": "chromium"},
        {"id": "s2", "file": "b.spec.ts", "title": "用例二", "project": "chromium"},
    ]

    def _report(specs_payload, errors=None, candidate="cand-A"):
        return {
            "candidate": candidate,
            "errors": errors or [],
            "suites": [
                {
                    "title": s["file"],
                    "file": s["file"],
                    "specs": [
                        {
                            "id": s["id"],
                            "file": s["file"],
                            "title": s["title"],
                            "tests": [
                                {
                                    "projectName": s.get("project", "chromium"),
                                    "results": s["results"],
                                }
                            ],
                        }
                    ],
                }
                for s in specs_payload
            ],
        }

    # 1) 完整正确对照：2 片全过、0 跳过、0 重试、同候选
    p1 = tmp_path / "pw1.json"
    p2 = tmp_path / "pw2.json"
    p1.write_text(
        __import__("json").dumps(
            _report([{**expected[0], "results": [{"status": "passed", "duration": 100}]}])
        ),
        encoding="utf-8",
    )
    p2.write_text(
        __import__("json").dumps(
            _report([{**expected[1], "results": [{"status": "passed", "duration": 120}]}])
        ),
        encoding="utf-8",
    )
    good = verify(
        expected,
        [(1, p1, 0), (2, p2, 0)],
        expected_candidate="cand-A",
    )
    assert good["ok"] is True
    assert good["executed"] == 2 and good["passed"] == 2 and good["flaky"] == []

    # 2) 仅收集未执行（results 为空）必须失败
    p_empty = tmp_path / "pw_unexec.json"
    p_empty.write_text(
        __import__("json").dumps(_report([{**expected[0], "results": []}])),
        encoding="utf-8",
    )
    unexec = verify(expected, [(1, p_empty, 0), (2, p2, 0)], expected_candidate="cand-A")
    assert unexec["ok"] is False and unexec["unexecuted"]

    # 3) 跳过用例必须失败
    p_skip = tmp_path / "pw_skip.json"
    p_skip.write_text(
        __import__("json").dumps(
            _report([{**expected[0], "results": [{"status": "skipped", "duration": 0}]}])
        ),
        encoding="utf-8",
    )
    skipped = verify(expected, [(1, p_skip, 0), (2, p2, 0)], expected_candidate="cand-A")
    assert skipped["ok"] is False and skipped["skipped"] == 1

    # 4) 跨候选报告拼接必须失败
    p_drift = tmp_path / "pw_drift.json"
    p_drift.write_text(
        __import__("json").dumps(
            _report(
                [{**expected[1], "results": [{"status": "passed", "duration": 50}]}],
                candidate="cand-B",
            )
        ),
        encoding="utf-8",
    )
    drifted = verify(expected, [(1, p1, 0), (2, p_drift, 0)], expected_candidate="cand-A")
    assert drifted["ok"] is False and drifted["candidate_mismatch"]

    # 5) 截断 JSON 或非零退出码必须失败
    p_bad = tmp_path / "pw_broken.json"
    p_bad.write_text("{broken json", encoding="utf-8")
    broken_json = verify(expected, [(1, p_bad, 0), (2, p2, 0)])
    assert broken_json["ok"] is False
    nonzero = verify(expected, [(1, p1, 1), (2, p2, 0)])
    assert nonzero["ok"] is False

    # 6) 重试后通过必须标记 flaky 且保留首次失败，绝不按多次通过重复计数
    p_flaky = tmp_path / "pw_flaky.json"
    p_flaky.write_text(
        __import__("json").dumps(
            _report(
                [
                    {
                        **expected[0],
                        "results": [
                            {"status": "failed", "duration": 200, "error": {"message": "首次超时"}},
                            {"status": "passed", "duration": 90},
                        ],
                    }
                ]
            )
        ),
        encoding="utf-8",
    )
    flaky_res = verify(expected, [(1, p_flaky, 0), (2, p2, 0)], expected_candidate="cand-A")
    assert flaky_res["ok"] is True
    assert flaky_res["passed"] == 2
    assert len(flaky_res["flaky"]) == 1
    assert "首次超时" in flaky_res["flaky"][0]["first_error"]
