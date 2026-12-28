from app.tplus.service import TplusService
from app.tplus.models import ExportBatchCreate
from test_fix03_tplus_export_authority import docs, _approved_document, _generate_and_post  # noqa: F401
from test_fsc_r09_tplus import _sign
from test_sheet_voucher_flow import team
from test_t94d_staffing import _actions


def exercise(db, owner, bid):
    roles = team(db, owner, bid)
    s = TplusService(db)
    vouchers = _sign(s, roles["E"], bid, "vouchers")
    balances = _sign(s, roles["E"], bid, "trial_balance")

    def picks():
        return {
            key: value
            for key, value in _actions(db, owner, bid).items()
            if value["kind"] == "tplus"
        }

    pending = picks()
    assert set(pending) == {vouchers["preview_digest"], balances["preview_digest"]}
    assert "余额" in pending[balances["preview_digest"]]["label"]
    for row in pending.values():
        assert [u["user_id"] for u in row["candidates"]] == [roles["A"].user_id]
    s.create_batch(roles["A"], ExportBatchCreate(**balances))
    assert set(picks()) == {vouchers["preview_digest"]}


def test_both_tplus_datasets_retain_independent_archive_pickup(docs):
    _generate_and_post(docs, _approved_document(docs, summary="交接清单核对"))
    exercise(docs.db, docs.manager, docs.book["id"])
