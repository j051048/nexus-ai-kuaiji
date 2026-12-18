"""Customer source workbooks remain unconfirmed. These are local normalized examples."""

import pytest
from app.accounting.domain import AccountingError
from app.reports import xlsx
from app.tplus_recon import readback
from test_stage12_import_wizard import xlsx as table_file


def build(rows):
    sheet = xlsx._Sheet()
    for row in rows:
        sheet.add([sheet.inline(v) for v in row])
    return table_file(xlsx._sheet_xml(sheet))


def test_tplus_normalized_xlsx():
    row = ["甲单位", "a", "2026-10", "v1-test", "利润表", "净利润", "本期", "列报", "800.05"]
    assert readback.parse_return(build([readback.HEAD, row]))["rows"] == [row]
    with pytest.raises(AccountingError, match="表头"):
        readback.parse_return(build([list(reversed(readback.HEAD)), row]))
