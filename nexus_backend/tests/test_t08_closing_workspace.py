import pytest
from app.periodic.service import PeriodicService
from test_business import business  # noqa: F401
from test_fsc13_closing_authority import _confirm
from test_tax01_pilot import TP_CONFIG


@pytest.mark.parametrize("mode", ["unconfirmed", "internal", "tplus_voucher", "hybrid"])
def test_closing_mode_reaches_scoped_workspace(business, mode):
    if mode != "unconfirmed":
        _confirm(
            business, mode, None if mode == "internal" else {**TP_CONFIG, "authority_mode": mode}
        )
    data = PeriodicService(business.db).workspace(business.manager, business.book["id"])
    assert data["can_generate"]
    assert data["closing_mode"] == mode
