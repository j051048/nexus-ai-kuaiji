"""Use only the disposable, restricted PostgreSQL fixture."""

import pytest

from app.accounting.domain import AccountingError
from app.business.storage import AttachmentStore
from app.import_wizard.models import PreviewRequest
from app.import_wizard.service import ImportWizardService
from test_business_postgres import ADMIN_URL, APP_URL, business_case, business_postgres
from test_stage12_import_wizard import CONTENT, MAPPING, preview

pytestmark = pytest.mark.skipif(not ADMIN_URL or not APP_URL, reason="需要专用 PostgreSQL")


def test_pg_correction_replaces_pending_preview_and_keeps_full_lineage(business_case, tmp_path):
    c = business_case
    wizard = ImportWizardService(c.db, AttachmentStore(tmp_path), c.service)
    original, _ = preview(wizard, c.finance, c.book, CONTENT + CONTENT.splitlines()[2] + "\n")
    assert original["same_file_count"] == 1
    new = wizard.upload(c.finance, c.book, "核验后.csv", CONTENT.encode())
    request = PreviewRequest(
        file_id=new["file_id"],
        namespace="statement",
        bank_account="工行-1234",
        mapping=MAPPING,
        previous_preview_id=original["id"],
        correction_reason="核实原件重复记录",
    )
    corrected = wizard.preview(c.finance, c.book, request)
    assert len(corrected["changes"]["removed"]) == 1
    with pytest.raises(AccountingError, match="更正版本"):
        wizard.confirm(c.finance, c.book, original["id"])
    assert wizard.confirm(c.finance, c.book, corrected["id"])["imported"] == 2
    replay, _ = preview(wizard, c.finance, c.book)
    assert replay["historical_count"] == 2
    assert replay["amounts"]["coverage"] == corrected["totals"]
    assert wizard.confirm(c.finance, c.book, replay["id"])["duplicates"] == 2
