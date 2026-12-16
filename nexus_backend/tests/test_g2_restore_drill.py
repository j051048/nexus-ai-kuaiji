"""G2 restore drill guard helpers (no database needed)."""

import pytest

from scripts.g2_restore_drill import (
    _database_name,
    _sanitize,
    _swap_database,
    _validate_isolated_url,
)

VALID = "postgresql://admin:secret@127.0.0.1:25631/ak01_local_ak05_ci_pg16_demo_unified"


def test_valid_isolated_url_is_accepted_and_database_name_extracted():
    parsed = _validate_isolated_url(VALID, "database")
    assert parsed.hostname == "127.0.0.1"
    assert parsed.port == 25631
    assert _database_name(VALID) == "ak01_local_ak05_ci_pg16_demo_unified"


@pytest.mark.parametrize(
    "url",
    [
        "postgresql://admin:secret@127.0.0.1:5432/ak01_local_ak05_demo",
        "postgresql://admin:secret@db.example.test:25631/ak01_local_ak05_demo",
        "postgresql://admin:secret@127.0.0.1:25631/ak01_demo",
        "postgresql://admin:secret@127.0.0.1:25631/ak01_local_ak05_demo?sslmode=disable",
        "postgresql://admin:secret@127.0.0.1:25631/ak01_local_ak05_demo#fragment",
        "postgresql://127.0.0.1:25631/ak01_local_ak05_demo",
        "mysql://admin:secret@127.0.0.1:25631/ak01_local_ak05_demo",
    ],
)
def test_non_isolated_or_malformed_url_is_rejected(url):
    with pytest.raises(ValueError):
        _validate_isolated_url(url, "database")


def test_swap_database_keeps_credentials_and_rejects_non_identifier():
    swapped = _swap_database(VALID, "ak01_local_ak05_g2r_16_token")
    assert swapped == ("postgresql://admin:secret@127.0.0.1:25631/ak01_local_ak05_g2r_16_token")
    for bad in ("Upper", "with-dash", "schema.name", "a/b", ""):
        with pytest.raises(ValueError):
            _swap_database(VALID, bad)


def test_sanitize_removes_specific_and_generic_dsns():
    message = f"failed for {VALID} and postgres://other:pw@127.0.0.1:25632/ak01_local_ak05_x"
    cleaned = _sanitize(message, [VALID])
    assert "secret" not in cleaned
    assert "other:pw" not in cleaned
    assert "<dsn>" in cleaned
