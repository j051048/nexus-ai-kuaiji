"""合成归档格式：PDF/A-1b 与 OFD 1.0 摘要页面。

本模块只负责把归档元数据与条目清单排成合成摘要页，并输出可结构校验的
PDF/A-1b 与 OFD 文件；它不代表外部权威验证器结论，也不包含电子签章或
可信时间戳。真实 PDF/A 合规、GB/T 33190 官方验证、字体嵌入与签章服务
需要客户授权和外部组件后另行接入。
"""

from __future__ import annotations

import hashlib
import io
import os
import posixpath
import re
import zlib
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from xml.etree import ElementTree as ET

from PIL import Image, ImageDraw, ImageFont

PAGE_WIDTH_MM = 210.0
PAGE_HEIGHT_MM = 297.0
MARGIN_MM = 16.0
PDF_DPI = 144
PDF_SCALE = PDF_DPI / 25.4
PDF_MEDIA_BOX = (595.276, 841.89)
OFD_NS = "http://www.ofdspec.org/2016"
XML_DECLARATION = b"<?xml version='1.0' encoding='utf-8'?>"

_REGULAR_FONTS = (
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/simsun.ttc",
    "C:/Windows/Fonts/simhei.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
)
_BOLD_FONTS = (
    "C:/Windows/Fonts/msyhbd.ttc",
    "C:/Windows/Fonts/simhei.ttf",
)


@lru_cache(maxsize=8)
def font_source(bold: bool = False):
    """Return (path, label); path is None when only Pillow's default font works."""
    override = os.getenv(
        "NEXUS_ARCHIVE_FONT_BOLD_PATH" if bold else "NEXUS_ARCHIVE_FONT_PATH"
    )
    candidates = []
    if override:
        candidates.append(override)
    candidates.extend(_BOLD_FONTS if bold else _REGULAR_FONTS)
    if bold:
        candidates.extend(_REGULAR_FONTS)
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return candidate, Path(candidate).name
    return None, "pillow-default"


def _pil_font(size_px: int, bold: bool = False):
    path, _label = font_source(bold)
    size_px = max(1, int(size_px))
    if path:
        try:
            return ImageFont.truetype(path, size_px)
        except OSError:
            pass
    try:
        return ImageFont.load_default(size=size_px)
    except TypeError:  # pragma: no cover - older Pillow
        return ImageFont.load_default()


def _text_width_mm(text: str, size_mm: float, bold: bool = False) -> float:
    font = _pil_font(round(size_mm * PDF_SCALE), bold)
    return float(font.getlength(text)) / PDF_SCALE


def _wrap(text: str, size_mm: float, max_width_mm: float, bold: bool = False):
    rows: list[str] = []
    for paragraph in str(text).split("\n"):
        if not paragraph:
            rows.append("")
            continue
        tokens = re.findall(r"[A-Za-z0-9_\-./:%]+|\s+|.", paragraph)
        current = ""
        for token in tokens:
            candidate = current + token
            if current and _text_width_mm(candidate, size_mm, bold) > max_width_mm:
                rows.append(current.rstrip())
                current = "" if token.isspace() else token
                while _text_width_mm(current, size_mm, bold) > max_width_mm and len(current) > 1:
                    cut = len(current) - 1
                    while cut > 1 and _text_width_mm(current[:cut], size_mm, bold) > max_width_mm:
                        cut -= 1
                    rows.append(current[:cut])
                    current = current[cut:]
            else:
                current = candidate
        if current or not rows:
            rows.append(current.rstrip())
    return rows


def layout_archive(info: dict) -> list[dict]:
    """Lay the archive summary out as A4 pages of text lines in millimetres."""
    pages: list[dict] = []
    cur: list[dict] = []
    y = MARGIN_MM
    content_width = PAGE_WIDTH_MM - 2 * MARGIN_MM

    def new_page():
        nonlocal cur, y
        if cur:
            pages.append({"lines": cur})
        cur = []
        y = MARGIN_MM

    def add(text, size=3.0, bold=False, after=0.6):
        nonlocal y
        for row in _wrap(str(text), size, content_width, bold):
            step = size * 1.32 + 0.5
            if y + step > PAGE_HEIGHT_MM - 14.0 and cur:
                new_page()
            cur.append({"x": MARGIN_MM, "y": y, "text": row, "size": size, "bold": bold})
            y += step
        y += after

    items = info.get("items") or []
    title = info.get("title") or "电子会计凭证归档包"
    add(title, 7.0, True, after=2.0)
    add(
        f"归档号：{info.get('archive_no', '')}    版本：v{info.get('version', '')}"
        f"    状态：{info.get('status_label', '')}",
        3.4,
        True,
        after=0.8,
    )
    add(
        f"账套：{info.get('book_name', '')}    企业：{info.get('company_name', '')}"
        f"    期间：{info.get('period', '')}",
        3.0,
        after=0.6,
    )
    add(
        f"生成时间：{info.get('generated_at', '')}    建立时间：{info.get('created_at', '')}"
        f"    建立人：{info.get('created_by_name') or info.get('created_by', '')}",
        2.8,
        after=2.0,
    )
    add("一、归档指纹与依据", 4.2, True, after=0.8)
    fingerprints = (
        ("清单 SHA-256", info.get("manifest_sha256", "")),
        ("条目 SHA-256", info.get("items_sha256", "")),
        ("依据指纹", info.get("basis_fingerprint", "")),
        (
            "来源交付包",
            f"v{info.get('source_package_version', '')} / "
            f"{info.get('source_manifest_sha256', '')}",
        ),
        (
            "条目统计",
            f"已归集 {info.get('item_count', 0)} 条；缺件 {info.get('missing_count', 0)} 条",
        ),
    )
    for label, value in fingerprints:
        add(f"{label}：{value}", 2.9, after=0.1)
    add(f"归档原因：{info.get('reason', '')}", 2.9, after=2.0)

    add("二、归档条目", 4.2, True, after=0.8)
    if not items:
        add("（无归档条目）", 2.9, after=1.0)
    for item in items:
        add(
            f"#{int(item.get('ordinal', 0)):04d} [{item.get('state_label', '')}] "
            f"{item.get('category_label', '')} / {item.get('kind', '')}",
            3.0,
            True,
            after=0.1,
        )
        add(f"标题：{item.get('title', '')}", 2.8, after=0.1)
        meta = []
        if item.get("ref_no"):
            meta.append(f"编号：{item.get('ref_no')}")
        if item.get("version"):
            meta.append(f"版本：{item.get('version')}")
        if item.get("status"):
            meta.append(f"状态：{item.get('status')}")
        if meta:
            add("；".join(meta), 2.7, after=0.1)
        if item.get("state") == "captured":
            add(f"SHA-256：{item.get('sha256', '')}", 2.6, after=0.1)
        else:
            add(f"缺件原因：{item.get('missing_reason', '')}", 2.7, after=0.1)
        y += 0.7

    add("三、合规声明", 4.2, True, after=0.8)
    add(info.get("statement", ""), 2.8, after=0.4)
    add(info.get("compliance_statement", ""), 2.8, after=0.4)

    if cur:
        pages.append({"lines": cur})
    total = len(pages)
    for index, page in enumerate(pages, start=1):
        page["lines"].append(
            {
                "x": MARGIN_MM,
                "y": PAGE_HEIGHT_MM - 10.0,
                "text": f"电子凭证档案中心 · 合成归档摘要 · 第 {index}/{total} 页",
                "size": 2.5,
                "bold": False,
            }
        )
    return pages


def _parse_time(value) -> datetime:
    text = str(value or "").strip()
    if not text:
        text = datetime.now(timezone.utc).isoformat()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _rasterize(page: dict, width_px: int, height_px: int) -> Image.Image:
    image = Image.new("RGB", (width_px, height_px), (255, 255, 255))
    draw = ImageDraw.Draw(image)
    for line in page["lines"]:
        font = _pil_font(round(line["size"] * PDF_SCALE), line.get("bold", False))
        draw.text(
            (round(line["x"] * PDF_SCALE), round(line["y"] * PDF_SCALE)),
            line["text"],
            font=font,
            fill=(24, 24, 24),
        )
    return image


def _xml_escape(value) -> str:
    text = str(value or "")
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&apos;")
    )


def _xmp_value(value) -> str:
    text = str(value or "")
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def _pdf_hex_utf16(value) -> str:
    return "<FEFF" + str(value or "").encode("utf-16-be").hex().upper() + ">"


def _pdf_date(value) -> str:
    return _parse_time(value).strftime("D:%Y%m%d%H%M%SZ")


def _xmp_datetime(value) -> str:
    return _parse_time(value).strftime("%Y-%m-%dT%H:%M:%SZ")


def _xmp_metadata(title: str, author: str, stamp: str) -> bytes:
    xmp = (
        '<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>\n'
        '<x:xmpmeta xmlns:x="adobe:ns:meta/">\n'
        ' <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">\n'
        '  <rdf:Description rdf:about="" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'xmlns:xmp="http://ns.adobe.com/xap/1.0/" '
        'xmlns:pdf="http://ns.adobe.com/pdf/1.3/" '
        'xmlns:pdfaid="http://www.aiim.org/pdfa/ns/id/">\n'
        f"   <dc:title><rdf:Alt><rdf:li xml:lang=\"x-default\">{_xmp_value(title)}</rdf:li></rdf:Alt></dc:title>\n"
        f"   <dc:creator><rdf:Seq><rdf:li>{_xmp_value(author)}</rdf:li></rdf:Seq></dc:creator>\n"
        f"   <xmp:CreateDate>{_xmp_datetime(stamp)}</xmp:CreateDate>\n"
        f"   <xmp:ModifyDate>{_xmp_datetime(stamp)}</xmp:ModifyDate>\n"
        "   <pdf:Producer>Nexus synthetic PDF/A writer</pdf:Producer>\n"
        "   <pdfaid:part>1</pdfaid:part>\n"
        "   <pdfaid:conformance>B</pdfaid:conformance>\n"
        "  </rdf:Description>\n"
        " </rdf:RDF>\n"
        "</x:xmpmeta>\n"
        '<?xpacket end="w"?>\n'
    )
    return xmp.encode("utf-8")


def _pdf_stream(num: int, entries: str, data: bytes) -> bytes:
    head = (
        f"{num} 0 obj\n<< {entries} /Length {len(data)} >>\nstream\n".encode("ascii")
    )
    return head + data + b"\nendstream\nendobj\n"


def _pdf_object(num: int, body: bytes) -> bytes:
    return f"{num} 0 obj\n".encode("ascii") + body + b"\nendobj\n"


def build_pdfa(info: dict) -> bytes:
    """Render the archive summary as an image-only PDF/A-1b-shaped document."""
    pages = layout_archive(info)
    title = info.get("title") or "电子会计凭证归档包"
    author = info.get("company_name") or info.get("book_name") or "Nexus"
    stamp = info.get("generated_at") or ""
    try:
        from PIL import ImageCms

        icc_profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    except Exception:  # pragma: no cover - Pillow built without littlecms
        raise RuntimeError("缺少 sRGB ICC 色彩配置，不能生成 PDF/A 摘要")

    width_px = round(PAGE_WIDTH_MM * PDF_SCALE)
    height_px = round(PAGE_HEIGHT_MM * PDF_SCALE)
    page_count = len(pages)
    page_ids = [7 + 3 * index for index in range(page_count)]
    kids = " ".join(f"{page_id} 0 R" for page_id in page_ids)
    objects: dict[int, bytes] = {}

    objects[1] = _pdf_object(
        1,
        b"<< /Type /Catalog /Pages 2 0 R /OutputIntents [3 0 R] "
        b"/Metadata 4 0 R /Lang (zh-CN) >>",
    )
    objects[2] = _pdf_object(
        2,
        f"<< /Type /Pages /Kids [{kids}] /Count {page_count} >>".encode("ascii"),
    )
    objects[3] = _pdf_object(
        3,
        b"<< /Type /OutputIntent /S /GTS_PDFA1 "
        b"/OutputConditionIdentifier (sRGB IEC61966-2.1) "
        b"/OutputCondition (sRGB IEC61966-2.1) "
        b"/RegistryName (http://www.color.org) /Info (sRGB IEC61966-2.1) "
        b"/DestOutputProfile 5 0 R >>",
    )
    xmp = _xmp_metadata(title, author, stamp)
    objects[4] = _pdf_stream(4, "/Type /Metadata /Subtype /XML", xmp)
    objects[5] = _pdf_stream(
        5,
        "/N 3 /Alternate /DeviceRGB /Filter /FlateDecode",
        zlib.compress(icc_profile, 9),
    )
    objects[6] = _pdf_object(
        6,
        (
            "<< /Producer (Nexus synthetic PDF/A-1b writer) "
            f"/Title {_pdf_hex_utf16(title)} "
            f"/Author {_pdf_hex_utf16(author)} "
            f"/Subject {_pdf_hex_utf16('电子会计凭证归档摘要（合成页面）')} "
            f"/CreationDate ({_pdf_date(stamp)}) "
            f"/ModDate ({_pdf_date(stamp)}) /Trapped /False >>"
        ).encode("ascii"),
    )

    file_id = hashlib.md5(
        f"{info.get('archive_id', '')}|{info.get('archive_no', '')}|{stamp}".encode(
            "utf-8"
        )
    ).hexdigest().upper()

    for index, page in enumerate(pages):
        page_id = page_ids[index]
        content_id = page_id + 1
        image_id = page_id + 2
        image = _rasterize(page, width_px, height_px)
        raw = image.tobytes()
        compressed = zlib.compress(raw, 9)
        objects[image_id] = _pdf_stream(
            image_id,
            f"/Type /XObject /Subtype /Image /Width {width_px} /Height {height_px} "
            f"/ColorSpace [/ICCBased 5 0 R] /BitsPerComponent 8 /Filter /FlateDecode",
            compressed,
        )
        content = (
            f"q {PDF_MEDIA_BOX[0]} 0 0 {PDF_MEDIA_BOX[1]} 0 0 cm /Im0 Do Q"
        ).encode("ascii")
        objects[content_id] = _pdf_stream(content_id, "", content)
        objects[page_id] = _pdf_object(
            page_id,
            (
                f"<< /Type /Page /Parent 2 0 R "
                f"/MediaBox [0 0 {PDF_MEDIA_BOX[0]} {PDF_MEDIA_BOX[1]}] "
                f"/Resources << /XObject << /Im0 {image_id} 0 R >> >> "
                f"/Contents {content_id} 0 R >>"
            ).encode("ascii"),
        )

    header = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n"
    chunks = [header]
    offsets: dict[int, int] = {}
    cursor = len(header)
    for number in sorted(objects):
        offsets[number] = cursor
        chunk = objects[number]
        chunks.append(chunk)
        cursor += len(chunk)
    xref_offset = cursor
    count = max(objects) + 1
    xref = [f"xref\n0 {count}\n".encode("ascii"), b"0000000000 65535 f \n"]
    for number in range(1, count):
        xref.append(f"{offsets.get(number, 0):010d} 00000 n \n".encode("ascii"))
    trailer = (
        f"trailer\n<< /Size {count} /Root 1 0 R /Info 6 0 R "
        f"/ID [<{file_id}> <{file_id}>] >>\n"
        f"startxref\n{xref_offset}\n%%EOF\n"
    ).encode("ascii")
    return b"".join(chunks + xref + [trailer])


def _pdf_chunks(data: bytes):
    """Return ({objnum: chunk}, trailer, ok) parsed through the xref table."""
    if not data.startswith(b"%PDF-1.4"):
        raise ValueError("PDF 头不是 1.4")
    start_idx = data.rfind(b"startxref")
    if start_idx < 0:
        raise ValueError("缺少 startxref")
    xref_offset = int(data[start_idx + len(b"startxref") :].split()[0])
    match = re.match(rb"xref\s+0\s+(\d+)\s*\n", data[xref_offset : xref_offset + 64])
    if not match:
        raise ValueError("交叉引用表格式无效")
    count = int(match.group(1))
    pos = xref_offset + match.end()
    entries: list[tuple[int, bytes]] = []
    for _ in range(count):
        line = data[pos : pos + 20]
        if len(line) < 20:
            raise ValueError("交叉引用表不完整")
        entries.append((int(line[:10]), line[17:18]))
        pos += 20
    in_use = [(index, offset) for index, (offset, kind) in enumerate(entries) if kind == b"n"]
    chunks: dict[int, bytes] = {}
    for position, (number, offset) in enumerate(in_use):
        if number == 0:
            continue
        end = in_use[position + 1][1] if position + 1 < len(in_use) else xref_offset
        if not data[offset:end].startswith(f"{number} 0 obj".encode("ascii")):
            raise ValueError(f"对象 {number} 偏移无效")
        chunks[number] = data[offset:end]
    trailer_pos = data.find(b"trailer", xref_offset)
    if trailer_pos < 0:
        raise ValueError("缺少 trailer")
    return chunks, data[trailer_pos:]


def _pdf_dict(chunk: bytes) -> bytes:
    marker = chunk.find(b"\nstream")
    return chunk if marker < 0 else chunk[:marker]


def _stream_payload(chunk: bytes) -> bytes:
    start = chunk.find(b"stream\n")
    if start < 0:
        start = chunk.find(b"stream\r\n")
        if start < 0:
            return b""
        start += 8
    else:
        start += 7
    end = chunk.rfind(b"endstream")
    if end < 0:
        return b""
    return chunk[start:end]


def validate_pdfa(data: bytes) -> dict:
    """Structural self-check for the synthetic PDF/A-1b output."""
    checks: list[dict] = []

    def check(name: str, ok: bool, detail: str = ""):
        checks.append({"id": name, "ok": bool(ok), "detail": detail})

    header_ok = data.startswith(b"%PDF-1.4") and b"%\xe2\xe3\xcf\xd3" in data[:64]
    check("pdf_header", header_ok, "PDF 1.4 头与二进制标记")
    chunks: dict[int, bytes] = {}
    trailer = b""
    try:
        chunks, trailer = _pdf_chunks(data)
        parsed = True
    except (ValueError, IndexError) as error:
        parsed = False
        check("xref_trailer", False, f"交叉引用表解析失败：{error}")

    if parsed:
        trailer_ok = (
            bool(chunks)
            and b"/Root" in trailer
            and b"/Info" in trailer
            and re.search(
                rb"/ID\s*\[\s*<[0-9A-Fa-f]{32}>\s*<[0-9A-Fa-f]{32}>\s*\]", trailer
            )
            is not None
            and b"/Encrypt" not in trailer
        )
        check("xref_trailer", trailer_ok, "交叉引用表、trailer、/ID 与未加密")

    dicts = {number: _pdf_dict(chunk) for number, chunk in chunks.items()}
    catalog = next(
        (number for number, body in dicts.items() if b"/Type /Catalog" in body), None
    )
    pages_objects = [
        number for number, body in dicts.items() if b"/Type /Page " in body
    ]
    pages_node = next(
        (number for number, body in dicts.items() if b"/Type /Pages" in body), None
    )
    declared = None
    if pages_node is not None:
        match = re.search(rb"/Count\s+(\d+)", dicts[pages_node])
        if match:
            declared = int(match.group(1))
    catalog_ok = (
        catalog is not None
        and b"/OutputIntents" in dicts[catalog]
        and b"/Metadata" in dicts[catalog]
        and pages_node is not None
        and bool(pages_objects)
        and declared == len(pages_objects)
    )
    check(
        "catalog_pages",
        bool(catalog_ok),
        f"Catalog/Pages 一致；页数 {len(pages_objects)}",
    )

    metadata_ok = False
    output_intent_ok = False
    profile_ok = False
    metadata_objects = [
        number for number, body in dicts.items() if b"/Type /Metadata" in body
    ]
    for number in metadata_objects:
        payload = _stream_payload(chunks[number])
        required = [
            re.search(rb"pdfaid:part>\s*1\s*<", payload),
            re.search(rb"pdfaid:conformance>\s*B\s*<", payload),
            re.search(rb"<dc:title", payload),
            re.search(rb"xmp:CreateDate", payload),
            re.search(rb"pdf:Producer", payload),
        ]
        if all(required):
            metadata_ok = True
    check("xmp_pdfaid", metadata_ok, "XMP pdfaid 1/B、标题与创建时间")
    intents = [
        number for number, body in dicts.items() if b"/Type /OutputIntent" in body
    ]
    for number in intents:
        if (
            b"/S /GTS_PDFA1" in dicts[number]
            and b"/DestOutputProfile" in dicts[number]
        ):
            output_intent_ok = True
    check("output_intent", output_intent_ok, "PDF/A OutputIntent 与 ICC 引用")

    forbidden = (b"/Encrypt", b"/JavaScript", b"/JS", b"/Launch", b"/EmbeddedFile", b"/AcroForm", b"/LZWDecode")
    forbidden_hits = [
        token.decode("ascii")
        for token in forbidden
        if any(token in body for body in dicts.values()) or token in trailer
    ]
    check("forbidden_features", not forbidden_hits, f"禁用特性：{forbidden_hits or '无'}")

    image_numbers = [
        number for number, body in dicts.items() if b"/Subtype /Image" in body
    ]
    image_ok = bool(image_numbers)
    for number in image_numbers:
        body = dicts[number]
        icc_based = re.search(rb"/ColorSpace\s*\[\s*/ICCBased\s+(\d+)\s+0\s+R\s*\]", body)
        ref = int(icc_based.group(1)) if icc_based else None
        if (
            not icc_based
            or b"/BitsPerComponent 8" not in body
            or b"/Filter /FlateDecode" not in body
            or ref not in dicts
            or b"/N 3" not in dicts[ref]
            or b"/Alternate /DeviceRGB" not in dicts[ref]
        ):
            image_ok = False
    profile_ok = any(
        b"/N 3" in body and b"/Alternate /DeviceRGB" in body
        for body in dicts.values()
    )
    check(
        "image_icc",
        bool(image_ok and profile_ok),
        f"图像 ICCBased/8bit/Flate；图像数 {len(image_numbers)}",
    )

    fonts_ok = not any(
        b"/Type /Font" in body or b"/BaseFont" in body for body in dicts.values()
    )
    check("no_font_objects", fonts_ok, "纯图像页面无字体对象")

    boxes_ok = bool(pages_objects) and all(
        re.search(
            rb"/MediaBox\s*\[\s*0\s+0\s+595\.276\s+841\.89\s*\]", dicts[number]
        )
        is not None
        for number in pages_objects
    )
    check("a4_media_box", boxes_ok, "A4 页面尺寸 595.276 x 841.89 pt")

    page_refs_ok = bool(pages_objects)
    for number in pages_objects:
        body = dicts[number]
        if b"/Contents" not in body or b"/Im0" not in body:
            page_refs_ok = False
            break
        image_ref = re.search(rb"/Im0\s+(\d+)\s+0\s+R", body)
        if not image_ref or int(image_ref.group(1)) not in image_numbers:
            page_refs_ok = False
            break
    check("page_image_refs", page_refs_ok, "每页引用页图像与内容流")

    return {
        "format": "pdfa-1b",
        "standard": "ISO 19005-1 PDF/A-1b（合成摘要页）",
        "validator": "nexus-pdfa-structural-v1",
        "valid": all(item["ok"] for item in checks),
        "checks": checks,
        "pages": len(pages_objects),
        "note": "结构/元数据自检，不替代 veraPDF 全量验证；页面为合成栅格摘要。",
    }


def _ofd_el(name: str) -> str:
    return f"{{{OFD_NS}}}{name}"


def _ofd_local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _ofd_children(parent, name: str):
    return [child for child in parent if _ofd_local(child.tag) == name]


def _num(value: float) -> str:
    text = f"{value:.3f}".rstrip("0").rstrip(".")
    return text if text else "0"


def _xml_bytes(root) -> bytes:
    ET.indent(root, space="  ")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def build_ofd(info: dict) -> bytes:
    """Render the archive summary as an OFD 1.0 package with text objects."""
    pages = layout_archive(info)
    title = info.get("title") or "电子会计凭证归档包"
    author = info.get("company_name") or info.get("book_name") or "Nexus"
    stamp = info.get("generated_at") or ""
    font_id = 100
    page_ids = [index + 1 for index in range(len(pages))]
    layer_ids = [200 + index for index in range(len(pages))]
    next_id = 1000
    page_contents: list[bytes] = []

    for index, page in enumerate(pages):
        content_root = ET.Element(_ofd_el("Page"))
        area = ET.SubElement(content_root, _ofd_el("Area"))
        ET.SubElement(area, _ofd_el("PhysicalBox")).text = "0 0 210 297"
        content = ET.SubElement(content_root, _ofd_el("Content"))
        layer = ET.SubElement(content, _ofd_el("Layer"), {"ID": str(layer_ids[index])})
        for line in page["lines"]:
            width = max(_text_width_mm(line["text"], line["size"], line.get("bold", False)), 0.5)
            height = line["size"] * 1.25
            boundary = " ".join(
                _num(value) for value in (line["x"], line["y"], width, height)
            )
            text_object = ET.SubElement(
                layer,
                _ofd_el("TextObject"),
                {
                    "ID": str(next_id),
                    "Boundary": boundary,
                    "Font": str(font_id),
                    "Size": _num(line["size"]),
                    "CTM": "1 0 0 1 0 0",
                },
            )
            code = ET.SubElement(
                text_object,
                _ofd_el("TextCode"),
                {"X": "0", "Y": _num(line["size"] * 0.85)},
            )
            code.text = line["text"]
            next_id += 1
        page_contents.append(_xml_bytes(content_root))

    max_unit = max(
        [font_id, *page_ids, *layer_ids, next_id - 1]
    )

    ofd_root = ET.Element(
        _ofd_el("OFD"), {"DocType": "OFD", "Version": "1.0"}
    )
    doc_body = ET.SubElement(ofd_root, _ofd_el("DocBody"))
    doc_info = ET.SubElement(doc_body, _ofd_el("DocInfo"))
    doc_id = hashlib.md5(
        f"{info.get('archive_id', '')}|{info.get('archive_no', '')}|{stamp}".encode(
            "utf-8"
        )
    ).hexdigest()
    ET.SubElement(doc_info, _ofd_el("DocID")).text = doc_id
    ET.SubElement(doc_info, _ofd_el("Title")).text = title
    ET.SubElement(doc_info, _ofd_el("Author")).text = author
    ET.SubElement(doc_info, _ofd_el("CreationDate")).text = _parse_time(stamp).strftime(
        "%Y-%m-%d"
    )
    ET.SubElement(doc_info, _ofd_el("Creator")).text = "Nexus synthetic OFD writer"
    ET.SubElement(doc_info, _ofd_el("Producer")).text = "Nexus synthetic OFD writer"
    ET.SubElement(doc_body, _ofd_el("DocRoot")).text = "Doc_0/Document.xml"
    ofd_xml = _xml_bytes(ofd_root)

    document = ET.Element(_ofd_el("Document"))
    common = ET.SubElement(document, _ofd_el("CommonData"))
    ET.SubElement(common, _ofd_el("MaxUnitID")).text = str(max_unit)
    page_area = ET.SubElement(common, _ofd_el("PageArea"))
    ET.SubElement(page_area, _ofd_el("PhysicalBox")).text = "0 0 210 297"
    ET.SubElement(common, _ofd_el("PublicRes")).text = "PublicRes.xml"
    ET.SubElement(common, _ofd_el("DefaultFontSize")).text = "3"
    pages_el = ET.SubElement(document, _ofd_el("Pages"))
    for index, page_id in enumerate(page_ids):
        ET.SubElement(
            pages_el,
            _ofd_el("Page"),
            {"ID": str(page_id), "BaseLoc": f"Pages/Page_{index}/Content.xml"},
        )
    document_xml = _xml_bytes(document)

    public_res = ET.Element(_ofd_el("Res"), {"BaseLoc": "Res"})
    fonts = ET.SubElement(public_res, _ofd_el("Fonts"))
    ET.SubElement(
        fonts,
        _ofd_el("Font"),
        {"ID": str(font_id), "FontName": "宋体", "FamilyName": "宋体"},
    )
    public_res_xml = _xml_bytes(public_res)

    files: dict[str, bytes] = {
        "OFD.xml": ofd_xml,
        "Doc_0/Document.xml": document_xml,
        "Doc_0/PublicRes.xml": public_res_xml,
    }
    for index, content in enumerate(page_contents):
        files[f"Doc_0/Pages/Page_{index}/Content.xml"] = content

    buffer = io.BytesIO()
    from zipfile import ZIP_STORED, ZipFile, ZipInfo

    with ZipFile(buffer, "w", compression=ZIP_STORED) as package:
        for name in sorted(files):
            entry = ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            entry.compress_type = ZIP_STORED
            entry.external_attr = 0o600 << 16
            package.writestr(entry, files[name])
    return buffer.getvalue()


def _ofd_resolve(base_dir: str, relative: str) -> str | None:
    relative = str(relative or "").replace("\\", "/").strip()
    if not relative or relative.startswith("/") or ".." in relative.split("/"):
        return None
    return posixpath.normpath(posixpath.join(base_dir, relative)) if base_dir else posixpath.normpath(relative)


def _parse_box(value: str):
    try:
        return tuple(float(part) for part in str(value).split())
    except ValueError:
        return ()


def validate_ofd(data: bytes) -> dict:
    """Structural self-check for the synthetic OFD package."""
    checks: list[dict] = []

    def check(name: str, ok: bool, detail: str = ""):
        checks.append({"id": name, "ok": bool(ok), "detail": detail})

    from zipfile import ZipFile

    try:
        package = ZipFile(io.BytesIO(data))
        names = set(package.namelist())
        corrupt = package.testzip()
    except Exception as error:  # pragma: no cover - depends on corrupt input
        check("zip_package", False, f"ZIP 解析失败：{error}")
        return {
            "format": "ofd-1",
            "standard": "GB/T 33190-2016 OFD 1.0（合成摘要页）",
            "validator": "nexus-ofd-structural-v1",
            "valid": False,
            "checks": checks,
            "pages": 0,
        }
    check("zip_package", corrupt is None, "ZIP 完整性与条目读取")

    def read(name: str):
        if name not in names:
            raise ValueError(f"缺少 {name}")
        return package.read(name)

    pages_parsed = 0
    try:
        root = ET.fromstring(read("OFD.xml"))
        doc_root_el = next(
            (el for el in root.iter() if _ofd_local(el.tag) == "DocRoot"), None
        )
        doc_root = (doc_root_el.text or "").strip() if doc_root_el is not None else ""
        check(
            "ofd_root",
            _ofd_local(root.tag) == "OFD"
            and doc_root == "Doc_0/Document.xml"
            and doc_root in names,
            f"OFD.xml DocRoot={doc_root}",
        )
        doc_dir = posixpath.dirname(doc_root)
        document = ET.fromstring(read(doc_root))
        common = next(
            (el for el in document if _ofd_local(el.tag) == "CommonData"), None
        )
        if common is None:
            raise ValueError("缺少 CommonData")
        page_area = next(
            (el for el in common if _ofd_local(el.tag) == "PageArea"), None
        )
        doc_box = ()
        if page_area is not None:
            box_el = next(
                (el for el in page_area if _ofd_local(el.tag) == "PhysicalBox"), None
            )
            if box_el is not None:
                doc_box = _parse_box(box_el.text)
        doc_ok = (
            _ofd_local(document.tag) == "Document"
            and len(doc_box) == 4
            and doc_box[:2] == (0.0, 0.0)
            and abs(doc_box[2] - 210.0) < 0.1
            and abs(doc_box[3] - 297.0) < 0.1
        )
        check("document", doc_ok, f"Document/CommonData 页面 {doc_box}")

        public_el = next(
            (el for el in common if _ofd_local(el.tag) == "PublicRes"), None
        )
        public_path = (
            _ofd_resolve(doc_dir, public_el.text)
            if public_el is not None and public_el.text
            else None
        )
        font_ids: set[str] = set()
        font_ok = False
        if public_path and public_path in names:
            res = ET.fromstring(read(public_path))
            fonts = [
                el
                for el in res.iter()
                if _ofd_local(el.tag) == "Font"
            ]
            for font in fonts:
                font_id = font.get("ID")
                if not font_id or not (font.get("FontName") or "").strip():
                    font_ok = False
                    break
                if font_id in font_ids:
                    font_ok = False
                    break
                font_ids.add(font_id)
            else:
                font_ok = bool(fonts)
        check("font_resources", font_ok, f"PublicRes 字体数 {len(font_ids)}")

        pages_el = next(
            (el for el in document if _ofd_local(el.tag) == "Pages"), None
        )
        page_entries = [
            el
            for el in (list(pages_el) if pages_el is not None else [])
            if _ofd_local(el.tag) == "Page"
        ]
        ids: list[str] = []
        text_count = 0
        box_ok = bool(page_entries)
        font_refs_ok = bool(page_entries)
        text_ok = bool(page_entries)
        for entry in page_entries:
            if entry.get("ID"):
                ids.append(entry.get("ID"))
            base_loc = entry.get("BaseLoc") or ""
            content_path = _ofd_resolve(doc_dir, base_loc)
            if not content_path or content_path not in names:
                box_ok = font_refs_ok = text_ok = False
                continue
            content = ET.fromstring(read(content_path))
            if _ofd_local(content.tag) != "Page":
                text_ok = False
            page_area_el = next(
                (el for el in content if _ofd_local(el.tag) == "Area"), None
            )
            page_box = ()
            if page_area_el is not None:
                box_el = next(
                    (el for el in page_area_el if _ofd_local(el.tag) == "PhysicalBox"),
                    None,
                )
                if box_el is not None:
                    page_box = _parse_box(box_el.text)
            if not (
                len(page_box) == 4
                and page_box[:2] == (0.0, 0.0)
                and abs(page_box[2] - 210.0) < 0.1
                and abs(page_box[3] - 297.0) < 0.1
            ):
                box_ok = False
            layers = [
                el
                for el in content.iter()
                if _ofd_local(el.tag) == "Layer"
            ]
            if not layers:
                text_ok = False
            for element in content.iter():
                local = _ofd_local(element.tag)
                if local in {"Layer", "TextObject"} and element.get("ID"):
                    ids.append(element.get("ID"))
                if local != "TextObject":
                    continue
                text_count += 1
                font_ref = element.get("Font") or ""
                if not font_ref or font_ref not in font_ids:
                    font_refs_ok = False
                boundary = _parse_box(element.get("Boundary"))
                if len(boundary) != 4:
                    text_ok = False
                codes = [
                    child
                    for child in element
                    if _ofd_local(child.tag) == "TextCode"
                ]
                if not codes or not any((code.text or "").strip() for code in codes):
                    text_ok = False
            pages_parsed += 1
        unique_ok = len(ids) == len(set(ids)) and bool(ids)
        check(
            "page_entries",
            bool(page_entries) and all(
                _ofd_resolve(doc_dir, entry.get("BaseLoc") or "") in names
                for entry in page_entries
            )
            and pages_parsed == len(page_entries),
            f"页面 {pages_parsed}/{len(page_entries)}",
        )
        check("page_content", text_ok and box_ok and text_count > 0, f"TextObject {text_count} 个")
        check("font_references", font_refs_ok, "TextObject 均引用已声明字体")
        check("unique_ids", unique_ok, f"唯一 ID {len(set(ids))}/{len(ids)}")
    except (KeyError, ValueError, ET.ParseError) as error:
        check("ofd_structure", False, f"结构解析失败：{error}")

    return {
        "format": "ofd-1",
        "standard": "GB/T 33190-2016 OFD 1.0（合成摘要页）",
        "validator": "nexus-ofd-structural-v1",
        "valid": all(item["ok"] for item in checks),
        "checks": checks,
        "pages": pages_parsed,
        "note": "结构自检，不替代 OFD 官方阅读器/验证工具；合成页面、字体按名称引用。",
    }


def validate_format(fmt: str, data: bytes) -> dict:
    if fmt == "pdfa-1b":
        return validate_pdfa(data)
    if fmt == "ofd-1":
        return validate_ofd(data)
    raise ValueError(f"不支持的归档格式：{fmt}")
