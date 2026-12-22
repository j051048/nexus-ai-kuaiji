"""T44: saved source mappings, preview and role checks use the same connector contracts."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from test_opt07_writeoff import case as writeoff_case, _import_statement  # noqa: F401
from test_flow3 import data as statement_data

from app.accounting import admin_settings
from app.accounting.admin_service import AdminService
from app.accounting.domain import AccountingError
from app.accounting.duty_roles import DutyRoleService
from app.connectors.models import ImportCreate
from app.connectors.service import ConnectorService
from app.writeoff.intake import Intake, Upload
from app.writeoff.service import WriteoffService
from app.writeoff.models import WriteoffImportCreate
from test_business import business  # noqa: F401
from test_t34_admin_settings import exercise_sources


def verify_settings(db, owner, cid, bid):
    admin = AdminService(db)
    connector = ConnectorService(db)
    initial = {r["source"]: r for r in admin_settings.sources(admin, owner, cid)["items"]}
    assert initial["oa"]["position"] == "D"
    assert {t["channel"]: t["operator"] for t in initial["business"]["templates"]} == {
        "chuguan_contract": "B",
        "chuguan_receivable": "B",
        "chuguan_settlement": "B",
        "chuguan_receipt": "D",
        "chuguan_payment": "D",
    }
    with db.transaction(actor=owner) as conn:
        assert not admin_settings.intake_advice(conn, owner, cid, "internal")
        assert "未连接" in admin_settings.intake_advice(conn, owner, cid, "interface")
    exercise_sources(db, owner, cid, [])
    with db.transaction(actor=owner) as conn:
        assert "银行网银" in admin_settings.intake_advice(conn, owner, cid, "internal")
        assert "未连接" in admin_settings.intake_advice(conn, owner, cid, "file")
    options = connector.import_options(owner, bid)
    assert options["can_check_income"] is True
    bank = next(t for t in options["templates"] if t["channel"] == "bank_statement")
    assert bank["operator"] == "D" and bank["version"] == 1 and "银行表头" in bank["headers"]


def verify_preview(db, owner, cid, bid):
    connector = ConnectorService(db)
    exercise_sources(db, owner, cid, [])
    payload = ImportCreate(
        book_id=bid,
        company_id=cid,
        channel="bank_statement",
        filename="sample.csv",
        content="银行表头,流水号,交易日期,收付方向,发生金额,余额,对方户名,摘要\n62220001,BS-044,2026-10-15,收入,500.00,1000.00,合成客户甲,货款",
        date_from="2026-10-01",
        date_to="2026-10-31",
    )
    preview = connector.preview_import(owner, payload)
    assert preview["errors"] == 0 and preview["rows"][0]["amount"] == 50000
    assert (
        connector.preview_import(owner, payload.model_copy(update={"date_to": "2026-10-14"}))[
            "errors"
        ]
        == 1
    )
    with db.transaction(actor=owner) as conn:
        for table in ("connector_imports", "bank_statement_lines", "vouchers"):
            assert not conn.execute(f"SELECT 1 FROM {table} WHERE book_id=?", (bid,)).fetchone()
    saved = connector.create_import(owner, payload, preview=preview["fingerprint"])
    assert saved["accepted_rows"] == 1
    history = Intake(WriteoffService(db)).history(owner, bid)["items"]
    assert history[0]["rows"][0]["date"] == "2026-10-15"
    assert connector.preview_import(owner, payload)["rows"][0]["status"] == "duplicate"


def verify_independent_banks(c):
    name = c.writeoff._read_book(c.manager, c.book["id"])["company_name"]
    row = statement_data(c, name)["content"].splitlines()[1]
    other = row.replace("009999", "009998")
    first = _import_statement(c, "chengdu_bank", [row], key="t44-first-specific")
    from test_opt07_writeoff import ICBC_STATEMENT_HEADER

    second = c.writeoff.import_file(
        c.reviewer,
        WriteoffImportCreate(
            book_id=c.book["id"],
            bank="icbc",
            kind="bank_statement",
            filename="工行.csv",
            content=ICBC_STATEMENT_HEADER + "\n" + other,
            idempotency_key="t44-second-specific",
            reason="两家银行同流水号不同账户",
        ),
    )
    assert first["file"]["imported_rows"] == second["file"]["imported_rows"] == 1
    again = _import_statement(c, "chengdu_bank", [row], key="t44-first-specific")
    assert again["replay"] is True
    entries = c.writeoff.overview(c.manager, c.book["id"])["statement_lines"]
    assert len(entries) == 2
    assert {r["bank"] for r in entries} == {"icbc", "chengdu_bank"}
    assert all(r["receipt_ref"] == "CD-01" and r["external_ref"] == "CD-01" for r in entries)


def test_same_serial_independent_banks(writeoff_case):
    verify_independent_banks(writeoff_case)


def verify_bank_boundary(c, first):
    book = c.writeoff._read_book(c.manager, c.book["id"])
    upload = Upload(**statement_data(c, book["company_name"]))
    flow = Intake(c.writeoff)
    connector = ConnectorService(c.db)
    payload = ImportCreate(
        book_id=book["id"],
        company_id=book["company_id"],
        channel="bank_statement",
        filename="cross.csv",
        content="账号,流水号,交易日期,收付方向,发生金额,余额,对方户名,摘要\n622200009999,LS-01,2026-10-15,收入,720.00,1800.00,合成客户甲,规费",
    )
    checked = connector.preview_import(c.manager, payload)
    assert checked["errors"] == 0
    prior = flow.preview(c.maker, upload)
    assert prior["rows"][0]["status"] == "ready"

    def generic():
        return connector.create_import(c.manager, payload, preview=checked["fingerprint"])

    def specific():
        return _import_statement(
            c, "chengdu_bank", [upload.content.splitlines()[1]], key="unique-bank-file"
        )

    if first == "generic":
        generic()
        blocked = flow.preview(c.maker, upload)["rows"][0]
        assert blocked["status"] == "error" and "单位模板" in blocked["reason"]
        with pytest.raises(AccountingError):
            flow.submit(c.maker, upload, prior["fingerprint"])
        with pytest.raises(AccountingError) as denied:
            specific()
        assert denied.value.status == 409
    elif first == "specific":
        specific()
        blocked = connector.preview_import(c.manager, payload)["rows"][0]
        assert blocked["status"] == "error" and "银行专用" in blocked["reason"]
        with pytest.raises(AccountingError) as denied:
            generic()
        assert denied.value.status == 409
        # No preview supplied on the legacy registration path should not bypass the check.
        raw = connector.create_import(c.manager, payload)
        assert raw["accepted_rows"] == 0 and raw["rejected_rows"] == 1
        other = payload.model_copy(update={"content": payload.content.replace("009999", "009998")})
        assert connector.preview_import(c.manager, other)["rows"][0]["status"] == "ready"
    else:
        ready = Barrier(2)

        def run(fn):
            ready.wait(timeout=15)
            try:
                fn()
                return 200
            except AccountingError as error:
                return error.status

        with ThreadPoolExecutor(2) as pool:
            assert sorted(pool.map(run, (generic, specific))) == [200, 409]
    with c.db.transaction(actor=c.manager) as conn:
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM bank_statement_lines WHERE book_id=?", (book["id"],)
            ).fetchone()[0]
            == 1
        )


@pytest.mark.parametrize("first", ["generic", "specific"])
def test_cross_format_dedup(writeoff_case, first):
    verify_bank_boundary(writeoff_case, first)


def verify_bank_wizard_boundary(c, tmp_path, first):
    from app.accounting.service import AccountingService
    from app.business.storage import AttachmentStore
    from app.import_wizard.service import ImportWizardService
    from test_stage12_import_wizard import preview

    wizard = ImportWizardService(
        c.db, AttachmentStore(tmp_path / "bank-files"), AccountingService(c.db)
    )
    bid = c.book["id"]
    account = "622200009999"
    book = c.writeoff._read_book(c.manager, bid)
    upload = Upload(**statement_data(c, book["company_name"]))
    raw = (
        "交易编号,交易日期,摘要,交易对方,金额,方向,凭据引用\n"
        "LS-01,2026-10-15,规费,合成客户甲,720.00,收入,原件001\n"
    )

    def inspect(account_no):
        return preview(wizard, c.manager, bid, raw, account=account_no)[0]

    before = inspect(account)
    assert before["error_count"] == 0
    flow = Intake(c.writeoff)
    if first == "wizard":
        assert wizard.confirm(c.manager, bid, before["id"])["imported"] == 1
        assert flow.preview(c.maker, upload)["rows"][0]["status"] == "error"
        with pytest.raises(AccountingError) as exc:
            _import_statement(c, "chengdu_bank", [upload.content.splitlines()[1]], key="t101-block")
        assert exc.value.status == 409
    else:
        _import_statement(c, "chengdu_bank", [upload.content.splitlines()[1]], key="t101-first")
        assert inspect(account)["error_count"] == 1
        assert inspect("622200009998")["error_count"] == 0
        with pytest.raises(AccountingError) as exc:
            wizard.confirm(c.manager, bid, before["id"])
        assert exc.value.status == 409


@pytest.mark.parametrize("first", ["wizard", "specific"])
def test_t101_cross_wizard(writeoff_case, tmp_path, first):
    verify_bank_wizard_boundary(writeoff_case, tmp_path, first)


def verify_cashier(db, owner, cashier, cid, bid):
    connector = ConnectorService(db)
    grant = DutyRoleService(db).grant(
        owner, bid, cashier.user_id, role="funds_operator", reason="试导入银行来源"
    )
    opts = connector.import_options(cashier, bid)
    assert opts["can_check_income"] is False
    assert {t["channel"] for t in opts["templates"]} == {
        "bank_receipt",
        "bank_statement",
        "weaver_oa_paid",
        "weaver_oa_approval",
        "chuguan_receipt",
        "chuguan_payment",
    }
    payload = ImportCreate(
        book_id=bid,
        company_id=cid,
        channel="bank_statement",
        filename="sample.csv",
        content="账号,流水号,交易日期,收付方向,发生金额,余额,对方户名,摘要\n62220001,BS-044,2026-10-15,收入,500.00,1000.00,合成客户甲,货款",
        date_from="2026-10-01",
        date_to="2026-10-31",
    )
    with pytest.raises(AccountingError) as wrong:
        connector.preview_import(
            cashier, payload.model_copy(update={"channel": "chuguan_contract"})
        )
    assert wrong.value.status == 403
    preview = connector.preview_import(cashier, payload)
    assert preview["errors"] == 0 and "银行专用格式" in preview["preview_only"]
    with pytest.raises(AccountingError) as denied:
        connector.create_import(cashier, payload, preview=preview["fingerprint"])
    assert denied.value.status == 403
    with pytest.raises(AccountingError) as direct:
        connector.create_import(
            cashier, payload.model_copy(update={"date_from": None, "date_to": None})
        )
    assert direct.value.status == 403
    with db.transaction(actor=owner) as conn:
        assert not conn.execute(
            "SELECT 1 FROM connector_imports WHERE book_id=?", (bid,)
        ).fetchone()
    DutyRoleService(db).revoke(owner, bid, grant["id"], reason="撤销经办岗")
    with pytest.raises(AccountingError):
        connector.import_options(cashier, bid)


def test_cashier_preview_and_revocation(business):
    c = business
    verify_cashier(c.db, c.manager, c.actors["cashier"], c.company["id"], c.book["id"])


def test_position_and_advice(business):
    c = business
    verify_settings(c.db, c.manager, c.company["id"], c.book["id"])
    connector = ConnectorService(c.db)
    with pytest.raises(AccountingError):
        connector.import_options(c.actors["employee"], c.book["id"])
    with c.db.transaction(actor=c.manager) as conn:
        assert not admin_settings.intake_advice(conn, c.manager, c.other["id"], "internal")
    assert all(
        "银行表头" not in row["headers"]
        for row in connector.import_options(c.manager, c.other_book["id"])["templates"]
    )


def test_bank_preview_using_saved_headers(business):
    c = business
    verify_preview(c.db, c.manager, c.company["id"], c.book["id"])


@pytest.mark.parametrize(
    "channel,content,expected",
    [
        (
            "tax_invoice_list",
            "发票号码,开票日期,金额,税额,价税合计\nT44,2026-10-03,10.01,0.01,10.02",
            1001,
        ),
        (
            "bank_receipt",
            "账号,流水号,交易日期,收付方向,回单金额,对方户名,回单编号\n62220001,BS-044,2026-10-15,支出,500.00,合成客户甲,HD01",
            -50000,
        ),
    ],
)
def test_mapped_preview(business, channel, content, expected):
    c = business
    connector = ConnectorService(c.db)
    payload = ImportCreate(
        book_id=c.book["id"],
        company_id=c.company["id"],
        channel=channel,
        filename="test.csv",
        content=content,
        date_from="2026-10-01",
        date_to="2026-10-31",
    )
    preview = connector.preview_import(c.manager, payload)
    assert preview["errors"] == 0 and preview["rows"][0]["amount"] == expected
    assert (
        connector.preview_import(
            c.manager, payload.model_copy(update={"content": content.replace("2026-10", "2026-11")})
        )["errors"]
        == 1
    )
