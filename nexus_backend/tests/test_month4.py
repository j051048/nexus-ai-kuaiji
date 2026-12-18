import pytest
from app.accounting.domain import AccountingError
from test_b1_b2_b3_ledgers import env, _row, PaymentLedgerImport, PaymentLedgerDocumentRequest


def entry(case, **kwargs):
    return case.payment_ledger.import_rows(
        case.creator,
        case.book["id"],
        PaymentLedgerImport(source_type="manual", rows=[_row(**kwargs)]),
    )["items"][0]


def make(case, row):
    return case.payment_ledger.create_document(
        case.creator,
        case.book["id"],
        row["id"],
        PaymentLedgerDocumentRequest(expected_version=row["version"]),
    )


def test_exception_must_not_create(env):
    row = entry(env, invoice_amount="50.00")
    assert row["status"] == "exception"
    with pytest.raises(AccountingError, match="异常"):
        make(env, row)


def test_rollback_draft(env, monkeypatch):
    row = entry(env)

    def crash(*args):
        raise RuntimeError("simulate audit fault")

    monkeypatch.setattr(env.payment_ledger, "_audit", crash)
    with pytest.raises(RuntimeError):
        make(env, row)
    with env.db.transaction(actor=env.creator) as conn:
        assert not conn.execute(
            "SELECT id FROM accounting_documents WHERE book_id=?", (env.book["id"],)
        ).fetchall()


def test_plan_rollback(env, monkeypatch):
    from test_b1_b2_b3_ledgers import _dictionary, GeneratePlanRequest, PlanDocumentRequest

    a, b, u = env.accrual, env.book["id"], env.creator
    d = a.create_dictionary(u, b, _dictionary(code="D-LEASE"))["dictionary"]["id"]
    a.change_dictionary_status(u, b, d, "activate")
    plan = a.generate_plan(u, b, d, GeneratePlanRequest())["items"][0]

    def crash(*args):
        raise RuntimeError("simulate audit fault")

    monkeypatch.setattr(a, "_audit", crash)
    with pytest.raises(RuntimeError):
        a.create_document_from_plan(u, b, plan["id"], PlanDocumentRequest())
    with env.db.transaction(actor=u) as conn:
        assert not conn.execute(
            "SELECT id FROM accounting_documents WHERE book_id=?", (b,)
        ).fetchall()


def test_month_workbook():
    from app.documents.month_end import inspect_sheets

    header = ["模板", "期间", "凭证块", "科目", "方向", "金额", "辅助", "分摊期", "原始合计"]
    for code in "ABCD":
        row = [code + "1", "2026-10", "组1", "6602", "借", "832.19", "车001", "1/1", "832.19"]
        peer = row.copy()
        peer[3:5] = ["1002", "贷"]

        def check():
            return inspect_sheets({code: [header, row, peer]}, "2026-10")

        assert not check()["errors"]
        peer[5] = "0"
        assert "F3" in str(check()["errors"])
        peer[5] = "=1/0"
        assert check()["errors"]
        peer[5] = "832.19"
        row[1] = "2026-09"
        assert "B2" in str(check()["errors"])


def test_external():
    from app.documents.month_end import read_external, HEAD, EXTERNAL

    header = ",".join(HEAD)
    records = [f"合成甲,2026-10,{tab},{name},元,0.00" for name, (tab, _, _) in EXTERNAL.items()]

    def check(data):
        return read_external(("\n".join([header] + data)).encode(), "合成甲", "2026-10", None)

    assert check(records)["status"] == "pending_report"
    assert check(records[:-1])["errors"]
    assert check(records + [records[0]])["errors"]
    assert check([r.replace("合成甲", "合成乙") for r in records])["errors"]
    assert check([records[0].replace("0.00", "0.01")] + records[1:])["errors"]


def test_version_and_signature(env):
    from app.documents.month_end import MonthEnd, Upload
    import base64

    s = MonthEnd(env.documents)
    b = env.book["id"]

    def upload(user, rev):
        return s.submit(
            user,
            b,
            Upload(
                kind="workbook", revision=rev, data=base64.b64encode(b"not spreadsheet").decode()
            ),
        )

    with pytest.raises(AccountingError):
        upload(env.outside if hasattr(env, "outside") else env.outsider, 0)
    v = upload(env.creator, 0)
    assert v["errors"] and v["revision"] == 1
    with pytest.raises(AccountingError):
        s.sign(env.reviewer, b, "workbook", 1)
    with pytest.raises(AccountingError):
        upload(env.creator, 0)
    assert s.state(env.creator, b)["workbook"]["revision"] == 1


def test_paid_lists():
    from app.documents.month_end import allocate

    def row(source, value):
        return dict(
            source_ref=source + ":1",
            amount_cents=value,
            supplier_name="甲",
            payee_account="123",
            status="imported",
            payment_date="2026-10-02",
        )

    ledger = [row("weaver_oa_paid", 1200), row("chuguan_payment", 800), row("chuguan_payment", 400)]
    slips = [
        dict(
            counterparty_name="甲",
            counterparty_account="123",
            amount_cents=1200,
            trade_date="2026-10-02",
            direction="out",
        )
    ]
    assert allocate(ledger, slips) == 1200
    for bad in [ledger[:-1], ledger + ledger[:1], ledger[:1]]:
        with pytest.raises(AccountingError):
            allocate(bad, slips)
    with pytest.raises(AccountingError):
        allocate(ledger, [{**slips[0], "direction": "in"}])


def test_invoice_flag_prevents_draft(env):
    row = entry(env, invoice_status="exception")
    with pytest.raises(AccountingError):
        make(env, row)


def test_restore_month_evidence():
    from scripts.recovery_opt_contract import TABLE_FIELDS, HASHED_FIELDS

    assert "source_b64" in TABLE_FIELDS["month_end_evidence"]
    assert {"source_b64", "result_json", "digest"} <= set(HASHED_FIELDS["month_end_evidence"])
