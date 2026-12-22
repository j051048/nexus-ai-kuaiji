"""Synthetic bank originals, revalidation, and month-end coverage."""

import pytest

from app.accounting.domain import AccountingError
from app.accounting.seed import LOCAL_ACTOR
from app.import_wizard.models import PreviewRequest
from app.import_wizard.service import ImportWizardService
from test_accounting import book, service  # noqa: F401
from test_business import business  # noqa: F401
from test_c01_bank_evidence import coverage_case, declaration, review  # noqa: F401
from test_stage12_import_wizard import CONTENT, MAPPING, preview, wizard  # noqa: F401


def batch(size):
    return "编号,交易日期,摘要,交易对方,金额,方向,凭据引用\n" + "".join(
        f"PT{i},2026-10-01,模拟收款,模拟对方{i},0.01,收入,回单{i}\n" for i in range(size)
    )


@pytest.mark.parametrize("size", [1001, 5000])
def test_max_wizard_batch_confirms_atomically(wizard, book, size):
    view, _ = preview(wizard, LOCAL_ACTOR, book, batch(size))
    assert wizard.confirm(LOCAL_ACTOR, book, view["id"])["imported"] == size
    assert wizard.confirm(LOCAL_ACTOR, book, view["id"])["replayed"]


def test_too_large_fails_at_upload(wizard, book):
    with pytest.raises(AccountingError, match="5,000"):
        preview(wizard, LOCAL_ACTOR, book, batch(5001))


def test_totals_distinguish_history_from_repeated_rows(wizard, book):
    first, _ = preview(wizard, LOCAL_ACTOR, book, CONTENT.split("CN002")[0])
    wizard.confirm(LOCAL_ACTOR, book, first["id"])
    view, _ = preview(wizard, LOCAL_ACTOR, book, CONTENT + CONTENT.split("\r\n", 1)[1])
    assert [row.get("duplicate_kind") for row in view["rows"]] == [
        "historical",
        None,
        "same_file",
        "same_file",
    ]
    assert view["totals"] == {"income": "10.00", "expense": "0.00"}
    amounts = view["amounts"]
    assert amounts["original"] == {"income": "20.00", "expense": "0.60"}
    assert amounts["coverage"] == {"income": "10.00", "expense": "0.30"}
    assert amounts["excluded"] == {"income": "10.00", "expense": "0.30"}
    assert amounts["historical"] == {"income": "0.00", "expense": "0.30"}
    receipt = wizard.confirm(LOCAL_ACTOR, book, view["id"])
    assert (receipt["imported"], receipt["duplicates"]) == (1, 3)


def test_coverage_requires_clean_statement_and_counts_historical_once(coverage_case):
    c = coverage_case
    who, bid = c.c.manager, c.c.book["id"]
    wiz = ImportWizardService(c.c.db, c.storage)
    original = wiz.original(who, bid, c.original["file_id"])["data"].decode()
    record = original.splitlines()[1]
    view, item = preview(
        wiz, who, bid, original + record + "\n", MAPPING, c.account["id"], "coverage"
    )
    wiz.confirm(who, bid, view["id"])
    with pytest.raises(AccountingError, match="同批重复"):
        c.sub.declare_bank_coverage(
            who,
            declaration(
                c,
                source_preview_id=view["id"],
                source_file_id=item["file_id"],
                source_sha256=item["sha256"],
                closing="9999.40",
            ),
        )
    clean, source = preview(wiz, who, bid, original, MAPPING, c.account["id"], "coverage")
    assert wiz.confirm(who, bid, clean["id"])["duplicates"] == 1
    row = c.sub.declare_bank_coverage(
        who,
        declaration(
            c,
            source_preview_id=clean["id"],
            source_file_id=source["file_id"],
            source_sha256=source["sha256"],
        ),
    )
    assert review(c, c.c.actors["accountant"], row)["state"] == "verified"


def test_corrected_original_requires_full_recheck_and_preserves_previous(wizard, book):
    broken = CONTENT.replace("10.00", "10.xx")
    before, file = preview(wizard, LOCAL_ACTOR, book, broken)
    assert before["amounts"]["original"] is None
    corrected = wizard.upload(LOCAL_ACTOR, book, "核实后.csv", CONTENT.encode())
    after = wizard.preview(
        LOCAL_ACTOR,
        book,
        PreviewRequest(
            file_id=corrected["file_id"],
            namespace="statement",
            bank_account="工行-1234",
            mapping=MAPPING,
            previous_preview_id=before["id"],
            correction_reason="对照原始银行回单",
        ),
    )
    assert after["error_count"] == 0
    assert after["changes"]["updated"] == 1
    assert after["rows"][1]["changed_fields"] == ["金额"]
    assert wizard.confirm(LOCAL_ACTOR, book, after["id"])["imported"] == 2
    assert wizard.original(LOCAL_ACTOR, book, file["file_id"])["data"] == broken.encode()


def corrected_request(wizard, book, old_id, content):
    replacement = wizard.upload(LOCAL_ACTOR, book, "更正.csv", content.encode())
    return PreviewRequest(
        file_id=replacement["file_id"],
        namespace="statement",
        bank_account="工行-1234",
        mapping=MAPPING,
        previous_preview_id=old_id,
        correction_reason="对照原表复验",
    )


def test_thousand_line_recheck_accounts_for_all_exclusions(wizard, book):
    lines = batch(982).splitlines()
    dirty = [
        *lines[:-2],
        *lines[1:11],
        *[f",,小计{i},,,," for i in range(8)],
        *(line.replace("0.01", "金额待核") for line in lines[-2:]),
    ]
    before, _ = preview(wizard, LOCAL_ACTOR, book, "\n".join(dirty))
    assert len(before["rows"]) == 1000
    assert (before["new_count"], before["same_file_count"], before["error_count"]) == (980, 10, 10)
    assert before["amounts"]["original"] is None
    with pytest.raises(AccountingError, match="存在错误"):
        wizard.confirm(LOCAL_ACTOR, book, before["id"])
    req = corrected_request(wizard, book, before["id"], "\n".join([lines[0], *reversed(lines[1:])]))
    after = wizard.preview(LOCAL_ACTOR, book, req)
    assert after["changes"]["updated"] == 2
    assert len(after["changes"]["removed"]) == 18
    assert after["new_count"] == 982
    assert after["amounts"]["coverage"] == {"income": "9.82", "expense": "0.00"}
    assert wizard.confirm(LOCAL_ACTOR, book, after["id"])["imported"] == 982


def test_recheck_must_preserve_scope_and_cannot_drop_transactions(wizard, book):
    first, _ = preview(wizard, LOCAL_ACTOR, book)
    missing = corrected_request(wizard, book, first["id"], CONTENT.split("CN002")[0])
    with pytest.raises(AccountingError, match="账号"):
        wizard.preview(LOCAL_ACTOR, book, missing.model_copy(update={"bank_account": "另一账号"}))
    with pytest.raises(AccountingError, match="缺失"):
        wizard.preview(LOCAL_ACTOR, book, missing)
    request = corrected_request(wizard, book, first["id"], CONTENT.replace("10.00", "11.00"))
    current = wizard.preview(LOCAL_ACTOR, book, request)
    with pytest.raises(AccountingError, match="更正版本"):
        wizard.confirm(LOCAL_ACTOR, book, first["id"])
    assert wizard.confirm(LOCAL_ACTOR, book, current["id"])["imported"] == 2


def test_preexisting_v1_preview_cannot_double_count_or_mutate(wizard, book):
    import json
    from uuid import uuid4
    from app.accounting.service import fingerprint

    first, _ = preview(wizard, LOCAL_ACTOR, book, CONTENT + CONTENT.splitlines()[2] + "\n")
    legacy = uuid4().hex
    with wizard.db.transaction(write=True, actor=LOCAL_ACTOR) as conn:
        row = conn.execute(
            "SELECT * FROM bank_import_previews WHERE id=?", (first["id"],)
        ).fetchone()
        saved = json.loads(row["payload_json"])
        old = {key: saved[key] for key in ("request", "rows", "totals")}
        old["parser_version"] = 1
        old["request"].pop("previous_preview_id")
        old["request"].pop("correction_reason")
        for line in old["rows"]:
            line.pop("duplicate_kind", None)
            line.pop("repeated_position", None)
        conn.execute(
            "INSERT INTO bank_import_previews(id,book_id,firm_id,company_id,file_id,payload_json,"
            "fingerprint,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (
                legacy,
                book,
                row["firm_id"],
                row["company_id"],
                row["file_id"],
                json.dumps(old),
                fingerprint(old),
                row["created_by"],
                row["created_at"],
            ),
        )
    result = wizard.confirm(LOCAL_ACTOR, book, legacy)
    assert (result["imported"], result["duplicates"]) == (2, 1)
    assert wizard.confirm(LOCAL_ACTOR, book, legacy)["replayed"]
    with pytest.raises(AccountingError, match="整批未导入"):
        wizard.confirm(LOCAL_ACTOR, book, first["id"])
