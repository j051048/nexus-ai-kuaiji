import csv, io
import pytest
from app.accounting.domain import AccountingError
from app.tplus.service import TplusService
from app.tplus.models import ReceiptSubmit, ExportBatchCreate
from test_d1d3_tplus import _receipt_csv, cents_to_money
from test_business import business  # noqa: F401
from test_b04_pilot import setup_b03
from test_tax02_closing import _account, _line, _post


def handoff(s, actor, data):
    b = data["batch"]
    i = data["items"][0]

    def send(ref, status, **overrides):
        row = dict(
            key=i["item_key"],
            ref="记-0038",
            status=status,
            debit=cents_to_money(i["debit_cents"]),
            credit=cents_to_money(i["credit_cents"]),
        )
        row.update(overrides)
        return s.submit_receipt(
            actor,
            b["id"],
            ReceiptSubmit(
                receipt_ref=ref, content=_receipt_csv(b["id"], 1, b["content_sha256"], [row])
            ),
        )

    def stage():
        return s.get_batch(actor, b["id"])["items"][0]["stage"]

    assert stage() == "exported"
    send("第一次", "成功")
    assert stage() == "accepted"
    with pytest.raises(AccountingError):
        send("第一次", "已记账")
    with pytest.raises(AccountingError):
        send("金额不符", "已记账", debit="9999.99")
    send("总账读回", "已记账")
    assert stage() == "posted"
    assert send("总账读回", "已记账")["idempotent_replay"]
    with pytest.raises(AccountingError):
        send("迟到拒收", "失败")
    assert stage() == "posted"


def test_auxiliary_file_and_posting(business):
    from app.ledgers.service import LedgersService
    from app.ledgers.models import EntityCreate

    c = business
    opening, posting = setup_b03(c)
    b = c.book["id"]
    pid = LedgersService(c.db).create_entity(
        c.manager, b, EntityCreate(kind="project", code="XM08", name="车辆更新")
    )["id"]
    account = _account(c, "6602.09", "项目费用", "expense", "debit", ("project",))
    _post(
        c,
        posting,
        [
            _line(account, debit="52.80", aux={"project": pid}),
            _line(opening["bank"], credit="52.80"),
        ],
        "t09-auxiliary",
    )
    s = TplusService(c.db)
    data = s.create_batch(
        c.manager, ExportBatchCreate(book_id=b, dataset="vouchers", idempotency_key="t09-file")
    )
    lines = list(csv.DictReader(io.StringIO(data["content"]["content"].lstrip("\ufeff"))))
    assert len(lines) == 2 and "XM08" in lines[0]["辅助核算"]
    assert lines[0]["分录行号"] == "1" and lines[0]["借方金额"] == "52.80"
    assert data["items"][0]["payload"]["review_version"]
    assert data["items"][0]["payload"]["contract"]["layout"] == "local-aux-v1"
    handoff(s, c.manager, data)


def test_rejected_only_and_unknown(business):
    c = business
    opening, posting = setup_b03(c)
    for i in (1, 2, 3):
        _post(
            c,
            posting,
            [_line(opening["expense"], debit=f"{i}.00"), _line(opening["bank"], credit=f"{i}.00")],
            f"t09-line-{i}",
        )
    s = TplusService(c.db)
    data = s.create_batch(
        c.manager,
        ExportBatchCreate(book_id=c.book["id"], dataset="vouchers", idempotency_key="t09-file"),
    )
    b = data["batch"]
    a, r, u = [
        dict(
            key=i["item_key"],
            ref="",
            debit=cents_to_money(i["debit_cents"]),
            credit=cents_to_money(i["credit_cents"]),
        )
        for i in data["items"]
    ]

    def send(ref, rows):
        return s.submit_receipt(
            c.manager,
            b["id"],
            ReceiptSubmit(
                receipt_ref=ref, content=_receipt_csv(b["id"], 1, b["content_sha256"], rows)
            ),
        )

    send("混合结果", [dict(a, ref="记-1"), dict(r, status="失败")])
    d = s.get_batch(c.manager, b["id"])
    assert [i["stage"] for i in d["items"]] == ["accepted", "rejected", "unknown"]
    retry = s.rejected_file(c.manager, b["id"], d["batch"]["version"])
    assert (
        r["key"] in retry["content"]
        and u["key"] not in retry["content"]
        and a["key"] not in retry["content"]
    )
    send("已核实补录", [dict(r, ref="记-2")])
    with pytest.raises(AccountingError):
        s.rejected_file(c.manager, b["id"], d["batch"]["version"])
    with pytest.raises(AccountingError):
        send("编号复用", [dict(u, ref="记-2")])
    send("核实第三张", [dict(u, ref="记-3")])
    assert [i["stage"] for i in s.get_batch(c.manager, b["id"])["items"]] == ["accepted"] * 3


def test_active_template_change_invalidates_export(business):
    from test_t08_close import source
    from test_fsc13_closing_authority import _confirm
    from test_tax01_pilot import TP_CONFIG

    c = business
    source(c)
    _confirm(c, "tplus_voucher", TP_CONFIG)
    service = TplusService(c.db)
    original = service.create_batch(
        c.manager,
        ExportBatchCreate(book_id=c.book["id"], dataset="vouchers", idempotency_key="t09-contract"),
    )
    payload = original["items"][0]["payload"]
    assert payload["voucher_type"] == "记"
    assert payload["contract"]["template_hash"] == TP_CONFIG["template_sha256"]
    assert payload["contract"]["profile_version"] == 1
    _confirm(
        c, "tplus_voucher", dict(TP_CONFIG, tplus_version="合成客户第二版"), expected_version=1
    )
    detail = service.get_batch(c.manager, original["batch"]["id"])
    assert not detail["content_available"]
    assert detail["content"]["content"] is None


def test_changed_authority_needs_new_approval(business):
    from test_t123_foundation import test_independent_activation as prepare
    from test_fsc13_closing_authority import _confirm
    from test_tax01_pilot import TP_CONFIG

    c = business
    prepare(c)
    service = TplusService(c.db)
    original = service.create_batch(
        c.manager,
        ExportBatchCreate(book_id=c.book["id"], dataset="vouchers", idempotency_key="t09-setup"),
    )
    payload = original["items"][0]["payload"]
    assert payload["voucher_type"] == "收" and payload["external_word"] == "记"
    assert payload["contract"]["setup_hash"]
    _confirm(c, "tplus_voucher", TP_CONFIG)
    with pytest.raises(AccountingError, match="重新核准"):
        service.get_batch(c.manager, original["batch"]["id"])
