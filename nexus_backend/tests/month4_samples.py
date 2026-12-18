import base64
import io
import zipfile
from app.reports import xlsx
from app.documents.month_end import HEADER, Upload


def sample(kind="A1", code="1122", revision=0, error=False, period="2026-10", auxiliary="车001"):
    sheet = xlsx._Sheet()
    for row in (
        HEADER,
        [kind, period, "001", code, "借", "832.19", auxiliary, "1/1", "832.19"],
        [
            kind,
            period,
            "001",
            "1002",
            "贷",
            "0.00" if error else "832.19",
            "车001",
            "1/1",
            "832.19",
        ],
    ):
        sheet.add([sheet.inline(v) for v in row])
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        z.writestr("[Content_Types].xml", xlsx._content_types_xml())
        z.writestr("_rels/.rels", xlsx._root_rels_xml())
        z.writestr("xl/workbook.xml", xlsx._workbook_xml())
        z.writestr("xl/_rels/workbook.xml.rels", xlsx._workbook_rels_xml())
        z.writestr("xl/styles.xml", xlsx._styles_xml())
        z.writestr("xl/worksheets/sheet1.xml", xlsx._sheet_xml(sheet))
    return Upload(
        kind="workbook", revision=revision, data=base64.b64encode(buffer.getvalue()).decode()
    )
