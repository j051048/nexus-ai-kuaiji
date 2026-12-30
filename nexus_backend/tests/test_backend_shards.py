"""The legacy full suite must remain an exact, single-candidate partition."""

from pathlib import Path
import re
from xml.etree import ElementTree as ET

import pytest


ROOT = Path(__file__).resolve().parents[2]


def test_verify_collects_the_same_suite_and_requires_every_backend_shard():
    workflow = (ROOT / ".github/workflows/accounting.yml").read_text("utf8")
    verify = workflow.split("  verify:\n")[1].split("\n  e2e:", 1)[0]
    assert "needs: [backend]" in verify and "--backend-merge=4" in verify
    assert "if: always()" in verify and "needs.backend.result" in verify
    assert "actions/download-artifact@v4" in verify and "--collect-only" in verify
    matrix = workflow.split("  backend:\n")[1].split("\n  verify:", 1)[0]
    assert "shard: [1, 2, 3, 4]" in matrix and "fail-fast: false" in matrix
    for job in [matrix, verify]:
        assert "python -m pytest nexus_backend/tests -q" in job
        assert "-p scripts.backend_shards" in job
        assert "continue-on-error" not in job
        assert "scripts/check_pg_test_target.py" in job
    assert "--backend-shard=${{ matrix.shard }}/4" in matrix
    assert "if-no-files-found: error" in matrix and "actions/upload-artifact@v4" in matrix
    assert "provision-worker-login" in matrix and "provision-projection-login" in matrix
    delegated = r"--ignore=([^\s]+)"
    assert re.findall(delegated, matrix) == re.findall(delegated, verify)


def test_no_binary_payloads_in_container_case_ids():
    from test_stage25_material_attachments import test_invalid_material_containers_rejected

    (mark,) = test_invalid_material_containers_rejected.pytestmark
    ids = mark.kwargs["ids"]
    assert len(set(ids)) == len(mark.args[1]) == 6
    assert all(re.fullmatch(r"[a-z-]{1,25}", name) for name in ids)


def test_capacity_requires_a_separate_environment_and_other_skips_fail():
    from types import SimpleNamespace
    from scripts.backend_shards import _skip_reason

    def classify(reason):
        return _skip_reason(SimpleNamespace(longrepr=("test.py", 4, "Skipped: " + reason)))

    assert classify("需独占的四角色本地测试库和容量开关") == "capacity"
    assert classify("skip regression in upgrade") == "unclassified"
    assert classify("bypass") == "unclassified"


def test_partition_is_stable_complete_and_never_splits_a_module():
    from scripts.backend_shards import partition

    ids = [f"m{n}.py::case[{i}]" for n in range(12) for i in range(n + 1)]
    parts = partition(ids, 4)
    assert parts == partition(list(reversed(ids)), 4)
    assert len(parts) == 4 and all(parts)
    assert sorted(x for part in parts for x in part) == sorted(ids)
    assert sum(len({x.split("::")[0] for x in part}) for part in parts) == 12
    assert max(map(len, parts)) <= 21
    for bad in ([], ids[:2], [*ids, ids[0]]):
        with pytest.raises(ValueError):
            partition(bad, 4)


@pytest.mark.parametrize(
    "fault",
    [
        "missing",
        "extra",
        "duplicate",
        "substitution",
        "wrong-shard",
        "other-run",
        "other-attempt",
        "other-source",
        "other-collection",
        "failed",
        "skipped",
        "false-total",
        "bad-time",
        "malformed",
        "unknown-skip",
        "none",
    ],
)
def test_evidence_cannot_be_spliced_or_silently_lose_coverage(tmp_path, fault):
    from scripts.backend_shards import merge, partition, write_report

    ids = [f"t{i}.py::test_invoice[private-{i}]" for i in range(8)]
    context = dict(source="f" * 64, run="7", attempt="1", collection="a" * 64)
    parts = partition(ids, 4)
    for i, part in enumerate(parts, 1):
        path = tmp_path / f"backend-{i}.xml"
        rows = {key: ("passed", 0.5) for key in part}
        if i == 1:
            rows[part[0]] = ("postgres", 0.1)
        write_report(path, context, i, rows)
        assert "private-" not in path.read_text("utf8")
    if fault == "none":
        assert merge(tmp_path, context, parts) == {"passed": 7, "postgres": 1}
        return
    path = tmp_path / "backend-2.xml"
    xml = ET.parse(path)
    root = xml.getroot()
    first, second = list(root)
    if fault.startswith("other-"):
        root.set(fault[6:], "changed")
    elif fault == "wrong-shard":
        root.set("shard", "1")
    elif fault == "duplicate":
        first.set("name", second.get("name"))
    elif fault == "substitution":
        first.set("name", "a" * 64)
    elif fault == "false-total":
        root.set("tests", "1")
    elif fault == "bad-time":
        second.set("time", "nan")
    elif fault in ("skipped", "failed", "unknown-skip"):
        ET.SubElement(first, "failure" if fault == "failed" else "skipped", message="unknown")
        if fault == "unknown-skip":
            root.set("skipped", "1")
    xml.write(path)
    if fault == "malformed":
        path.write_text("broken")
    if fault == "missing":
        path.unlink()
    if fault == "extra":
        (tmp_path / "backend-5.xml").write_bytes(path.read_bytes())
    with pytest.raises(ValueError):
        merge(tmp_path, context, parts)
