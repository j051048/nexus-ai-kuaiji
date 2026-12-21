"""T91: rehearse the reviewed T87 file set without staging, committing or signing."""

import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path

from scripts import release_candidate as rc
from scripts import release_gate

REVIEW = "deploy/release/migration-review.json"
T87 = "docs/T87_MIGRATION_REVIEW_20261221"
REQUIRED = {
    "nexus_backend/migrations/postgres/393_case_accounting_collector.sql",
    "nexus_backend/app/workspace/bank_tasks.py",
    "nexus_backend/app/cases/service.py",
    "nexus_backend/app/cases/router.py",
    "nexus_backend/app/workspace/service.py",
    "nexus_backend/app/workspace/desks.py",
    "nexus_backend/tests/test_t77_handoffs.py",
    "nexus_backend/tests/test_t77_handoffs_postgres.py",
    "nexus_backend/tests/test_t82_case_http.py",
    "src/CasePanel.tsx",
    "src/upload-client.ts",
    "scripts/t81_browser_gate.cjs",
    REVIEW,
}
PREPARATION = {
    ".dockerignore",
    "Dockerfile",
    ".github/workflows/accounting.yml",
    ".github/workflows/deploy-web.yml",
    ".github/workflows/deploy-backend.yml",
    ".github/workflows/deploy-paddle.yml",
    "deploy/pilot/target.example.json",
    "scripts/deploy_coolify.py",
    "scripts/pilot_candidate.py",
    "scripts/pilot_target.py",
    "nexus_backend/tests/test_t88_t91_pilot.py",
    "nexus_backend/tests/test_t90_pilot_roles_postgres.py",
}


def digest(data):
    return sha256(data).hexdigest()


def overlay(base, upstream, work):
    if base.keys() - upstream.keys() or base.keys() - work.keys():
        raise ValueError("missing source, reconcile deletions manually")
    out = upstream.copy()
    for name, value in work.items():
        if value == base.get(name):
            continue
        if upstream.get(name) not in (base.get(name), value):
            raise ValueError("source conflict: " + name)
        out[name] = value
    return out


def require_delivery(files):
    missing = REQUIRED - files.keys()
    if missing:
        raise ValueError("missing dependencies: " + ", ".join(sorted(missing)))


def require_pending(review, expected):
    if (
        review.get("schema") != "migration-release-review-v1"
        or review.get("status") != "pending_human_review"
        or review.get("reviewed_by", False) is not None
        or review.get("reviewed_at", False) is not None
        or review.get("candidate_migration_sha256") != expected
    ):
        raise ValueError("pending review must match the exact migration inventory")


def tree(root, revision):
    listing = bytearray()
    for row in rc._git(root, "ls-tree", "-r", "-z", revision).split(b"\0"):
        if row:
            header, path = row.split(b"\t", 1)
            mode, _, oid = header.split()
            listing += mode + b" " + oid + b" 0\t" + path + b"\0"
    return dict(rc._index_blobs(root, listing))


def current(root, base):
    actual = {}
    work = rc.source_inventory(root)
    for name, sha in work:
        if sha is None:
            raise ValueError("candidate contains deletion")
        raw = (root / name).read_bytes()
        if digest(raw) != sha:
            raise ValueError("source moved during inspection")
        normalized = raw.replace(b"\r\n", b"\n")
        if base.get(name) in (raw, normalized):
            actual[name] = base[name]
        else:
            if b"\0" in raw or b"\r" in normalized:
                raise ValueError("review non-text change separately")
            actual[name] = normalized
    return actual, work


def rehearse(root, out):
    def git(*args):
        return rc._git(root, *args)

    def state():
        return (
            git("rev-parse", "HEAD").decode().strip(),
            git("rev-parse", "origin/main").decode().strip(),
            git("ls-files", "--stage", "-z"),
        )

    initial = state()
    head, up, index = initial
    if git("merge-base", head, up).decode().strip() != head or git(
        "diff", "--cached", "--name-only"
    ):
        raise ValueError("reconcile divergence or staged changes separately")
    base = dict(rc._index_blobs(root, index))
    before = tree(root, up)
    actual, work = current(root, base)
    src = overlay(base, before, actual)
    require_delivery(src)
    folder = root / T87
    with (folder / "delivery.csv").open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.reader(f))[1:]
    expected = {name: sha for _, name, _, sha, _ in rows}
    if (
        len(rows) != len(expected)
        or not REQUIRED <= expected.keys()
        or PREPARATION & expected.keys()
    ):
        raise ValueError("invalid T87 change manifest")
    original_review = src[REVIEW]
    index_inv = sorted((k, digest(v)) for k, v in base.items())
    indexed = rc._fingerprint(index_inv, head)
    require_pending(json.loads(original_review), indexed["migration_sha256"])
    # Pair the proposed review only in memory and the isolated rehearsal copy.
    src[REVIEW] = (folder / "migration-review.pending.json").read_bytes().replace(b"\r\n", b"\n")
    inventory = sorted((name, digest(value)) for name, value in src.items())
    delta = {name: sha for name, sha in inventory if base.get(name) != src[name]}
    if delta.keys() != expected.keys() | PREPARATION or any(
        delta[k] != v for k, v in expected.items()
    ):
        raise ValueError("T87 manifest changed or unreviewed files present")
    fp = rc._fingerprint(inventory, up)
    review = json.loads(src[REVIEW])
    require_pending(review, fp["migration_sha256"])
    try:
        release_gate.verify_migration(review, fp)
    except release_gate.GateError:
        pass
    else:
        raise ValueError("unsigned migration unexpectedly accepted")
    fp["upstream_local_ref"] = fp.pop("head")
    summary = dict(
        **fp,
        head_local=head,
        index_sha256=digest(index),
        indexed_migrations=indexed["migration_sha256"],
        previous_changes=len(expected),
        pilot_changes=len(PREPARATION),
        untracked=sorted(src.keys() - base.keys() - before.keys()),
        status="local_projection_only",
        approval="pending_human_review",
        deploy_allowed=False,
    )
    if (
        out.exists()
        or not out.resolve().is_relative_to((root / "tmp_test").resolve())
        or not (root / "tmp_test").resolve().is_relative_to(root)
    ):
        raise ValueError("fresh local rehearsal folder required")
    out.mkdir(parents=True)
    dest = out / "delivery"
    for name, sha in inventory:
        p = dest / name
        if not p.resolve().is_relative_to(dest):
            raise ValueError("invalid path")
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("xb") as f:
            f.write(src[name])
        if digest(p.read_bytes()) != sha:
            raise ValueError("copy mismatch")
    if state() != initial or rc.source_inventory(root) != work:
        raise ValueError("source or Git state changed during rehearsal")
    for name, value in [("inventory", inventory), ("projected", summary), ("delta", delta)]:
        with (out / (name + ".json")).open("x", encoding="utf8") as file:
            json.dump(value, file, indent=2)
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    options = parser.parse_args()
    print(json.dumps(rehearse(rc.ROOT, options.out.resolve()), indent=2))
