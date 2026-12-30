"""File-level pytest partitions and independent full-collection evidence check.

Run with -p scripts.backend_shards. Only hashed node IDs, module names, timings
and fixed reason codes leave the runner. Raw pytest logs are not artifacts.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from hashlib import sha256
import math
import os
from pathlib import Path
import platform
import re
from xml.etree import ElementTree as ET

import pytest

from scripts.release_candidate import candidate_fingerprint


def partition(ids: list[str], count: int) -> list[list[str]]:
    """Greedy balance by collected cases. Keep module fixtures and order intact."""
    modules = defaultdict(list)
    for key in ids:
        modules[key.split("::", 1)[0]].append(key)
    if not 1 <= count <= len(modules) or len(ids) != len(set(ids)):
        raise ValueError("Incomplete or duplicate backend test inventory")
    parts = [[] for _ in range(count)]
    for name in sorted(modules, key=lambda name: (-len(modules[name]), name)):
        min(parts, key=len).extend(sorted(modules[name]))
    return parts


def _digest(value):
    return sha256(value.encode("utf8")).hexdigest()


def _identity(key):
    return key.split("::", 1)[0], _digest(key)


def write_report(path, context, index, rows):
    counts = Counter(status for status, _ in rows.values())
    root = ET.Element(
        "testsuite",
        **context,
        shard=str(index),
        tests=str(len(rows)),
        skipped=str(len(rows) - counts["passed"]),
        errors="0",
        failures="0",
    )
    for key, (status, elapsed) in rows.items():
        module, name = _identity(key)
        case = ET.SubElement(root, "testcase", classname=module, name=name, time=f"{elapsed:.6f}")
        if status != "passed":
            ET.SubElement(case, "skipped", message=status)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        ET.ElementTree(root).write(stream, encoding="utf-8", xml_declaration=True)


def merge(directory, context, parts):
    expected = {f"backend-{i}.xml" for i in range(1, len(parts) + 1)}
    if {p.name for p in directory.glob("backend-*.xml")} != expected:
        raise ValueError("Missing or extra backend shard reports")
    totals = Counter()
    times = Counter()
    for i, part in enumerate(parts, 1):
        path = directory / f"backend-{i}.xml"
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 16_000_000:
            raise ValueError("Invalid backend report")
        try:
            root = ET.parse(path).getroot()
        except ET.ParseError as exc:
            raise ValueError("Malformed backend report") from exc
        wanted = {_identity(key) for key in part}
        skipped = 0
        for case in root:
            key = case.get("classname"), case.get("name")
            if case.tag != "testcase" or key not in wanted:
                raise ValueError(f"Unexpected or duplicate backend case in shard {i}")
            wanted.remove(key)
            elapsed = float(case.get("time", "nan"))
            if not math.isfinite(elapsed) or elapsed < 0:
                raise ValueError("Invalid backend duration")
            times[key[0]] += elapsed
            if not len(case):
                totals["passed"] += 1
                continue
            reason = case[0].get("message")
            if (
                len(case) != 1
                or case[0].tag != "skipped"
                or len(case[0])
                or reason
                not in ("postgres", "worker", "projection", "recovery", "pilot", "capacity")
            ):
                raise ValueError(f"Failed or unclassified case in shard {i}")
            skipped += 1
            totals[reason] += 1
        attrs = dict(
            context,
            shard=str(i),
            tests=str(len(part)),
            skipped=str(skipped),
            errors="0",
            failures="0",
        )
        if wanted or root.tag != "testsuite" or root.attrib != attrs or skipped == len(part):
            raise ValueError(f"Incomplete or mismatched backend evidence in shard {i}")
    print("Backend outcomes", dict(totals), "Longest modules (s)", times.most_common(10))
    return dict(totals)


def _skip_reason(report):
    message = str(report.longrepr[-1]).lower() if isinstance(report.longrepr, tuple) else ""
    for name, patterns in (
        ("capacity", ("需独占的四角色本地测试库和容量开关",)),
        ("recovery", ("recovery", "恢复", "p01", "gotrue")),
        ("pilot", ("opt15_pg", "opt16_pg")),
        ("projection", ("projection",)),
        ("worker", ("worker",)),
        ("postgres", ("postgres", "dsn", "ak05")),
    ):
        if any(word in message for word in patterns):
            return name
    return "postgres" if re.search(r"(?<![a-z])pg(?![a-z])", message) else "unclassified"


def pytest_addoption(parser):
    parser.addoption("--backend-shard", help="Run one complete module partition, e.g. 1/4")
    parser.addoption("--backend-merge", type=int, help="Verify N reports in a collect-only pass")
    parser.addoption("--backend-dir", type=Path, default=Path("tmp_test/backend-reports"))


def pytest_configure(config):
    shard, count = config.option.backend_shard, config.option.backend_merge
    if bool(shard) == bool(count) or bool(count) != config.option.collectonly:
        raise pytest.UsageError("Use one shard or --collect-only with --backend-merge")
    index = None
    if shard:
        index, count = map(int, shard.split("/"))
        if not 1 <= index <= count:
            raise pytest.UsageError("Invalid backend shard")
    config.pluginmanager.register(_Shard(index, count, config.option.backend_dir))


class _Shard:
    def __init__(self, index, count, directory):
        self.index, self.count, self.directory = index, count, directory
        self.reports = defaultdict(dict)
        self.invalid = False

    def pytest_collectreport(self, report):
        if not report.passed:
            self.invalid = True

    @pytest.hookimpl(tryfirst=True)
    def pytest_collection_modifyitems(self, config, items):
        ids = [item.nodeid for item in items]
        self.parts = partition(ids, self.count)
        self.context = dict(
            source=candidate_fingerprint()["source_sha256"],
            commit=os.environ.get("GITHUB_SHA", "local"),
            run=os.environ.get("GITHUB_RUN_ID", "local"),
            attempt=os.environ.get("GITHUB_RUN_ATTEMPT", "1"),
            python=platform.python_version(),
            pytest=pytest.__version__,
            collection=_digest("\n".join(sorted(ids))),
            shards=str(self.count),
        )
        if self.index:
            keep = set(self.parts[self.index - 1])
            others = [item for item in items if item.nodeid not in keep]
            items[:] = [item for item in items if item.nodeid in keep]
            config.hook.pytest_deselected(items=others)

    def pytest_runtest_logreport(self, report):
        phases = self.reports[report.nodeid]
        if report.when in phases or report.failed or hasattr(report, "wasxfail"):
            self.invalid = True
        phases[report.when] = report

    @pytest.hookimpl(trylast=True)
    def pytest_sessionfinish(self, session, exitstatus):
        if exitstatus or not hasattr(self, "parts"):
            return
        try:
            if self.invalid:
                raise ValueError("Invalid collection or execution, including skip at collection")
            if self.context["source"] != candidate_fingerprint()["source_sha256"]:
                raise ValueError("Candidate changed during the backend run")
            if self.index is None:
                merge(self.directory, self.context, self.parts)
                return
            if set(self.reports) != set(self.parts[self.index - 1]):
                raise ValueError("Incomplete backend execution")
            rows = {}
            for key, phases in self.reports.items():
                if not {"setup", "teardown"} <= phases.keys() or not phases["teardown"].passed:
                    raise ValueError("Incomplete backend setup or teardown")
                result = phases["setup"] if phases["setup"].skipped else phases.get("call")
                if result is None or not (result.passed or result.skipped):
                    raise ValueError("Missing backend result")
                status = "passed" if result.passed else _skip_reason(result)
                if status == "unclassified":
                    raise ValueError(f"Review new skip for {_identity(key)}")
                rows[key] = (status, sum(p.duration for p in phases.values()))
            write_report(
                self.directory / f"backend-{self.index}.xml", self.context, self.index, rows
            )
        except ValueError as exc:
            session.config.get_terminal_writer().line(str(exc), red=True)
            session.exitstatus = pytest.ExitCode.TESTS_FAILED
