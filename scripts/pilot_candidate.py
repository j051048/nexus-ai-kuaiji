"""T91-R: inspect a local pilot projection. Never create an approval or alter the Git index."""

import argparse
import re
import subprocess
from hashlib import sha1, sha256
import json
from pathlib import Path

from scripts import release_candidate as rc
from scripts import release_gate

REVIEW = "deploy/release/migration-review.json"
HANDOFF_MIGRATION = "nexus_backend/migrations/postgres/403_inspection_tax_handoffs.sql"
RESUME_MIGRATION = "nexus_backend/migrations/postgres/404_resumed_proposal_due.sql"
REQUIRED = {
    RESUME_MIGRATION,
    "public/entry-guard.js",
    HANDOFF_MIGRATION,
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
    "nexus_backend/app/assistant/routing.py",
    "nexus_backend/app/assistant/service.py",
    "nexus_backend/tests/test_akr_continuity.py",
    "nexus_backend/migrations/postgres/401_kernel_receipt_scope.sql",
    "nexus_backend/migrations/postgres/402_archive_separation.sql",
    "nexus_backend/tests/test_akr_access_postgres.py",
    "scripts/recovery_kernel_contract.py",
    "scripts/release_recovery_hold.py",
    REVIEW,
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


def pending_scope(files, review):
    # Match the exact unsigned predecessor, including the preceding migration bytes.
    if RESUME_MIGRATION in files:
        limits = {"postgres": 403, "sqlite": 299}
    elif HANDOFF_MIGRATION in files:
        limits = {"postgres": 402, "sqlite": 299}
    else:
        limits = {"postgres": 392, "sqlite": 293}
    past = []
    additions = []
    seen = set()
    for path, raw in sorted(files.items()):
        if not path.startswith("nexus_backend/migrations/"):
            continue
        match = re.fullmatch(
            r"nexus_backend/migrations/(postgres|sqlite)/([0-9]+)_[^/]+\.sql", path
        )
        if not match:
            raise ValueError("invalid migration path: " + path)
        engine, version = match.groups()
        key = engine, int(version)
        if key in seen:
            raise ValueError("duplicate migration version: " + path)
        seen.add(key)
        if int(version) <= limits[engine]:
            past.append((path, digest(raw)))
        else:
            additions.append({"path": path, "sha256": digest(raw)})
    previous = rc._digest(past)
    whole = sorted(past + [(row["path"], row["sha256"]) for row in additions])
    renewed = bool(additions) and review.get("candidate_migration_sha256") == rc._digest(whole)
    require_pending(review, rc._digest(whole) if renewed else previous)
    if renewed:
        prior = review.get("previous_pending_review")
        if not isinstance(prior, dict) or prior.get("candidate_migration_sha256") != previous:
            raise ValueError("prior migration inventory must be preserved")
    return {
        "review_matches": renewed or not additions,
        "review_inventory": len(whole) if renewed else len(past),
        "new_migrations": additions,
        "deploy_allowed": False,
        "signed": False,
    }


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
        if (root / name).is_symlink() or not (root / name).resolve().is_relative_to(root):
            raise ValueError("unexpected source link")
        raw = (root / name).read_bytes()
        if digest(raw) != sha:
            raise ValueError("source moved during inspection")
        normalized = raw.replace(b"\r\n", b"\n")
        if base.get(name) in (raw, normalized):
            actual[name] = base[name]
        else:
            if b"\0" in raw or b"\r" in normalized:
                raise ValueError("review non-text change separately")
            obj = subprocess.run(
                ["git", "hash-object", "--path=" + name, "--stdin"],
                cwd=root,
                input=raw,
                capture_output=True,
                check=True,
                timeout=20,
            )
            for data in (normalized, raw):
                blob = b"blob " + str(len(data)).encode() + b"\0" + data
                if obj.stdout.strip() == sha1(blob, usedforsecurity=False).hexdigest().encode():
                    actual[name] = data
                    break
            else:
                raise ValueError("non-standard Git filter: " + name)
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
    if any(src[k] != v for k, v in before.items() if k.startswith("nexus_backend/migrations/")):
        raise ValueError("historical SQL changed")
    index_inv = sorted((k, digest(v)) for k, v in base.items())
    indexed = rc._fingerprint(index_inv, head)
    inventory = sorted((name, digest(value)) for name, value in src.items())
    delta = {name: sha for name, sha in inventory if base.get(name) != src[name]}
    fp = rc._fingerprint(inventory, up)
    review = json.loads(src[REVIEW])
    scope = pending_scope(src, review)
    if before[REVIEW] != src[REVIEW]:
        prior = json.loads(before[REVIEW])
        old = review.get("previous_pending_review", {})
        require_pending(prior, old.get("candidate_migration_sha256"))
        if not scope["review_matches"] or any(
            prior.get(k) != review.get(k)
            for k in ("baseline_digest", "baseline_reference", "rollback")
        ):
            raise ValueError("review renewal changed the baseline or omits migrations")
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
        pilot_changes=len(delta),
        **scope,
        untracked=sorted(src.keys() - base.keys() - before.keys()),
        status="local_projection_only",
        approval="pending_human_review",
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
