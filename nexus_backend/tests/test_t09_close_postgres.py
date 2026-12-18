from test_month4_close_postgres import p0_pg, p0_case, reviewed_close, _lock  # noqa: F401
from app.b04_close.models import CloseCommand
from test_t09_readback import readback


def test_published_readback(p0_case, reviewed_close):
    c = p0_case
    assert _lock(c, reviewed_close)["close"]["status"] == "locked"
    reviewed_close.close.publish(
        c.reviewer,
        reviewed_close.run["id"],
        CloseCommand(expected_version=1, reason="复核外部报表"),
    )
    readback(c)
