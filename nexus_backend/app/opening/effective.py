"""Account versions are append-only. A later effective date cannot change an earlier book."""

# Revisions cannot predate their predecessor. Select the latest revision that
# started by the requested period, then check its end date separately. Filtering
# the end date here would resurrect a superseded version when a revision expires.
VERSION_AT_PERIOD = (
    "(SELECT MAX(av.version) FROM ledger_account_versions av "
    "WHERE av.account_id=a.id AND av.effective_from<=?)"
)


def version_at_period(conn, account_id, period):
    return conn.execute(
        "SELECT MAX(version) FROM ledger_account_versions WHERE account_id=? AND effective_from<=?",
        (account_id, period),
    ).fetchone()[0]
