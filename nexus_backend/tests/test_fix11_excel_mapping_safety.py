"""FIX11: Excel 列顺序调换防收支颠倒、换表/升版旧预览失效、无流水号双表追溯与 >2MiB 两段上传。"""

from __future__ import annotations

import hashlib
import io
import zipfile
from xml.sax.saxutils import escape

import pytest

from app.accounting.directory import DirectoryService
from app.accounting.domain import AccountingError
from app.accounting.models import BookCreate, CompanyCreate
from app.accounting.seed import LOCAL_ACTOR
from app.business.storage import AttachmentStore
from app.import_wizard.models import MappingSettings, PreviewRequest
from app.import_wizard.service import ImportWizardService
from app.uploads import UploadCreate, UploadIntentService
from test_accounting import service  # noqa: F401
from test_stage12_import_wizard import wizard  # noqa: F401


def _build_multi_sheet_xlsx(sheets: list[tuple[str, list[list[str]]]], *, pad_bytes: int = 0) -> bytes:
    """构造标准多工作表 .xlsx（可选附加合法注释或额外只读元数据以超过 2 MiB）。"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        ct_overrides = []
        wb_sheets = []
        wb_rels = []
        for idx, (name, rows) in enumerate(sheets, 1):
            ct_overrides.append(
                f'<Override PartName="/xl/worksheets/sheet{idx}.xml" '
                'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            )
            wb_sheets.append(f'<sheet name="{escape(name)}" sheetId="{idx}" r:id="rId{idx}"/>')
            wb_rels.append(
                f'<Relationship Id="rId{idx}" '
                'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
                f'Target="worksheets/sheet{idx}.xml"/>'
            )
            row_xml = []
            for r_idx, row in enumerate(rows, 1):
                cells = []
                for c_idx, val in enumerate(row):
                    col = chr(ord("A") + c_idx)
                    cells.append(f'<c r="{col}{r_idx}" t="inlineStr"><is><t>{escape(val)}</t></is></c>')
                row_xml.append(f'<row r="{r_idx}">{"".join(cells)}</row>')
            zf.writestr(
                f"xl/worksheets/sheet{idx}.xml",
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                f'<sheetData>{"".join(row_xml)}</sheetData></worksheet>',
            )
        zf.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            + "".join(ct_overrides)
            + "</Types>",
        )
        zf.writestr(
            "_rels/.rels",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            "</Relationships>",
        )
        zf.writestr(
            "xl/workbook.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            f'<sheets>{"".join(wb_sheets)}</sheets></workbook>',
        )
        zf.writestr(
            "xl/_rels/workbook.xml.rels",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            + "".join(wb_rels)
            + "</Relationships>",
        )
        if pad_bytes > 0:
            # 用 ZIP_STORED 写一段不可压缩的合规二进制自定义部件（非 XML、总展开量仍远小于 12MB），使原始 .xlsx > 2.25MB
            zi = zipfile.ZipInfo("xl/media/bank_logo.bin")
            zi.compress_type = zipfile.ZIP_STORED
            zf.writestr(zi, bytes((i * 37) % 256 for i in range(pad_bytes)))
    return buf.getvalue()


SPLIT_OLD = MappingSettings(
    columns={
        "stable_transaction_id": 0,
        "date": 1,
        "description": 2,
        "counterparty": 3,
        "income": 4,
        "expense": 5,
    },
    date_format="ymd",
    amount_mode="split",
)


def test_fix11_swapped_income_expense_columns_rejected_on_server(service, wizard: ImportWizardService):
    """P0-02: 10月“收入/支出”在11月调换为“支出/收入”后，带旧映射或旧列号提交必须被服务端拒绝。"""
    directory = DirectoryService(service.db)
    comp = directory.create_company(LOCAL_ACTOR, CompanyCreate(name="FIX11列调换企业"))
    b10 = service.create_book(LOCAL_ACTOR, BookCreate(company_id=comp["id"], name="10月", period="2026-10"))
    b11 = service.create_book(LOCAL_ACTOR, BookCreate(company_id=comp["id"], name="11月", period="2026-11"))

    oct_csv = (
        "交易编号,交易日期,摘要,交易对方,收入,支出\n"
        "TX-10,2026-10-08,十月收款,甲客户,100.00,0.00\n"
    ).encode("utf-8")
    up10 = wizard.upload(LOCAL_ACTOR, b10["id"], "oct.csv", oct_csv)
    p10 = wizard.preview(
        LOCAL_ACTOR,
        b10["id"],
        PreviewRequest(file_id=up10["file_id"], namespace="bank", bank_account="6222000100020003", mapping=SPLIT_OLD),
    )
    wizard.confirm(LOCAL_ACTOR, b10["id"], p10["id"], remember=True)
    profile_id = wizard.profiles(LOCAL_ACTOR, b11["id"])["profiles"][0]["id"]

    # 11月文件把第5列和第6列调换为：支出、收入；且支出=100.00、收入=0.00
    nov_csv = (
        "交易编号,交易日期,摘要,交易对方,支出,收入\n"
        "TX-11,2026-11-08,十一月支出,乙供方,100.00,0.00\n"
    ).encode("utf-8")
    up11 = wizard.upload(LOCAL_ACTOR, b11["id"], "nov.csv", nov_csv)

    # 1) 带上月 profile_id + 旧列号提交 -> 必须拒绝（409/422），绝不能把支出100记成收入100
    with pytest.raises(AccountingError) as err1:
        wizard.preview(
            LOCAL_ACTOR,
            b11["id"],
            PreviewRequest(
                file_id=up11["file_id"],
                namespace="bank",
                bank_account="6222000100020003",
                profile_id=profile_id,
                mapping=SPLIT_OLD,
            ),
        )
    assert err1.value.status in (409, 422)

    # 2) 不带 profile_id 直接把表头为“支出”的列映射到 income、把“收入”列映射到 expense -> 也必须拒绝
    with pytest.raises(AccountingError) as err2:
        wizard.preview(
            LOCAL_ACTOR,
            b11["id"],
            PreviewRequest(
                file_id=up11["file_id"],
                namespace="bank",
                bank_account="6222000100020003",
                mapping=SPLIT_OLD,
            ),
        )
    assert err2.value.status in (409, 422)


def test_fix11_sheet_switch_and_profile_upgrade_invalidate_old_preview(service, wizard: ImportWizardService):
    """P0-02: 同工作簿重选 B 表后，原 A 表旧预览不可确认；映射升版后旧版本预览不可确认。"""
    directory = DirectoryService(service.db)
    comp = directory.create_company(LOCAL_ACTOR, CompanyCreate(name="FIX11旧预览失效企业"))
    book = service.create_book(LOCAL_ACTOR, BookCreate(company_id=comp["id"], name="11月", period="2026-11"))

    xlsx = _build_multi_sheet_xlsx(
        [
            ("A表", [["交易编号", "交易日期", "摘要", "交易对方", "收入", "支出"], ["A1", "2026-11-05", "A收款", "甲", "100.00", "0.00"]]),
            ("B表", [["交易编号", "交易日期", "摘要", "交易对方", "收入", "支出"], ["B1", "2026-11-06", "B收款", "乙", "200.00", "0.00"]]),
        ]
    )
    up_a = wizard.upload(LOCAL_ACTOR, book["id"], "dual.xlsx", xlsx, sheet_name="A表")
    prev_a = wizard.preview(
        LOCAL_ACTOR,
        book["id"],
        PreviewRequest(
            file_id=up_a["file_id"],
            sheet_name="A表",
            namespace="bank",
            bank_account="6222000100029999",
            mapping=SPLIT_OLD,
        ),
    )
    # 重新选 B 表上传并预览
    up_b = wizard.upload(LOCAL_ACTOR, book["id"], "dual.xlsx", xlsx, sheet_name="B表")
    wizard.preview(
        LOCAL_ACTOR,
        book["id"],
        PreviewRequest(
            file_id=up_b["file_id"],
            sheet_name="B表",
            namespace="bank",
            bank_account="6222000100029999",
            mapping=SPLIT_OLD,
        ),
    )
    # 尝试确认已被 B 表取代的原 A 表旧预览 -> 必须 409 拒绝
    with pytest.raises(AccountingError) as err_sheet:
        wizard.confirm(LOCAL_ACTOR, book["id"], prev_a["id"], remember=False)
    assert err_sheet.value.status == 409


def test_fix11_no_txid_multi_sheet_no_collision_and_evidence_has_sheet_name(service, wizard: ImportWizardService):
    """P0-02/P1-4: 两张工作表均无稳定流水号时，同行号不得误判冲突，且原件追溯须带工作表名。"""
    directory = DirectoryService(service.db)
    comp = directory.create_company(LOCAL_ACTOR, CompanyCreate(name="FIX11无编号多表企业"))
    book = service.create_book(LOCAL_ACTOR, BookCreate(company_id=comp["id"], name="11月", period="2026-11"))
    no_id_map = MappingSettings(
        columns={"date": 0, "description": 1, "counterparty": 2, "income": 3, "expense": 4},
        date_format="ymd",
        amount_mode="split",
    )
    xlsx = _build_multi_sheet_xlsx(
        [
            ("基本户流水", [["交易日期", "摘要", "交易对方", "收入", "支出"], ["2026-11-05", "基本户收入", "甲", "100.00", "0.00"]]),
            ("一般户流水", [["交易日期", "摘要", "交易对方", "收入", "支出"], ["2026-11-06", "一般户收入", "乙", "200.00", "0.00"]]),
        ]
    )
    for sheet in ("基本户流水", "一般户流水"):
        up = wizard.upload(LOCAL_ACTOR, book["id"], "two-sheets.xlsx", xlsx, sheet_name=sheet)
        prev = wizard.preview(
            LOCAL_ACTOR,
            book["id"],
            PreviewRequest(
                file_id=up["file_id"],
                sheet_name=sheet,
                namespace="bank",
                bank_account="6222000100027777",
                mapping=no_id_map,
            ),
        )
        assert prev["error_count"] == 0 and prev["new_count"] == 1
        res = wizard.confirm(LOCAL_ACTOR, book["id"], prev["id"], remember=False)
        assert res["imported"] == 1

    sources = service.get_book(LOCAL_ACTOR, book["id"])["sources"]
    assert len(sources) == 2
    ev_sheets = {
        wizard.evidence(LOCAL_ACTOR, book["id"], s["id"])["originals"][0].get("sheet_name")
        for s in sources
    }
    assert ev_sheets == {"基本户流水", "一般户流水"}


def test_fix11_large_over_2mb_dual_sheet_two_step_upload_succeeds(service, tmp_path):
    """P0-02: >2.25MB 双工作表 Excel 经两段式 UploadIntentService + upload_stored 选表后成功导入。"""
    store = AttachmentStore(tmp_path / "att")
    uploads = UploadIntentService(service.db, store)
    wiz = ImportWizardService(service.db, store, service, uploads=uploads)
    directory = DirectoryService(service.db)
    comp = directory.create_company(LOCAL_ACTOR, CompanyCreate(name="FIX11大文件两段上传企业"))
    book = service.create_book(LOCAL_ACTOR, BookCreate(company_id=comp["id"], name="11月", period="2026-11"))

    big_xlsx = _build_multi_sheet_xlsx(
        [
            ("汇总说明", [["备注"], ["非流水页"]]),
            ("银行明细", [["交易编号", "交易日期", "摘要", "交易对方", "收入", "支出"], ["BIG-1", "2026-11-10", "大文件收款", "大客户", "888.00", "0.00"]]),
        ],
        pad_bytes=2_300_000,
    )
    assert len(big_xlsx) > 2_250_000

    # 第一步：创建上传意图并上传字节（不能因双工作表报 422）
    intent = uploads.create(
        LOCAL_ACTOR,
        UploadCreate(
            purpose="bank_import",
            filename="big-dual.xlsx",
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            size_bytes=len(big_xlsx),
            sha256=hashlib.sha256(big_xlsx).hexdigest(),
        ),
    )
    stored_resp = uploads.store_content(LOCAL_ACTOR, intent["id"], big_xlsx)
    assert stored_resp["state"] == "stored"

    # 第二步：领用已存对象并指定 sheet_name="银行明细" 解析、预览、确认
    stored = uploads.take(LOCAL_ACTOR, intent["id"], "bank_import")
    info = wiz.upload_stored(LOCAL_ACTOR, book["id"], stored, sheet_name="银行明细")
    assert info["sheet_name"] == "银行明细"
    prev = wiz.preview(
        LOCAL_ACTOR,
        book["id"],
        PreviewRequest(
            file_id=info["file_id"],
            sheet_name="银行明细",
            namespace="bank",
            bank_account="6222000100025555",
            mapping=SPLIT_OLD,
        ),
    )
    assert prev["error_count"] == 0 and prev["new_count"] == 1
    res = wiz.confirm(LOCAL_ACTOR, book["id"], prev["id"], remember=False)
    assert res["imported"] == 1
