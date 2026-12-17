"""OPT01：归档格式标识使用非安全 MD5 的兼容性，与安全摘要 SHA-256 明确区分。"""

from __future__ import annotations

import hashlib
import inspect
import io
import re
from zipfile import ZipFile

from app.archive import formats
from app.archive.service import digest


def _archive_info(**overrides) -> dict:
    info = {
        "archive_id": "arc-opt01-001",
        "archive_no": "ARC-2026-001",
        "generated_at": "2026-12-16T00:00:00Z",
        "created_at": "2026-12-16T00:00:00Z",
        "created_by": "user-1",
        "title": "OPT01 归档格式标识回归",
        "company_name": "示例企业",
        "book_name": "主账套",
        "period": "2026-11",
        "version": 1,
        "status_label": "已冻结",
        "manifest_sha256": "a" * 64,
        "items_sha256": "b" * 64,
        "basis_fingerprint": "c" * 64,
        "item_count": 0,
        "missing_count": 0,
        "reason": "回归",
        "statement": "合成声明",
        "compliance_statement": "合成合规声明",
        "items": [],
    }
    info.update(overrides)
    return info


def _expected_md5(info: dict) -> str:
    payload = (
        f"{info.get('archive_id', '')}|{info.get('archive_no', '')}|{info.get('generated_at', '')}"
    )
    return hashlib.md5(payload.encode("utf-8"), usedforsecurity=False).hexdigest()


def _ofd_doc_id(output: bytes) -> str:
    with ZipFile(io.BytesIO(output)) as archive:
        text = archive.read("OFD.xml").decode("utf-8")
    match = re.search(r"<(?:\w+:)?DocID>([0-9a-fA-F]+)</", text)
    assert match is not None
    return match.group(1)


def test_pdfa_file_identifier_keeps_md5_compatibility_as_non_security_id() -> None:
    info = _archive_info()
    expected = _expected_md5(info)
    output = formats.build_pdfa(info)
    assert f"/ID [<{expected.upper()}> <{expected.upper()}>]".encode("ascii") in output
    assert f"/ID [<{expected.upper()}> <{expected.upper()}>]".encode("ascii") in formats.build_pdfa(
        info
    )
    changed = formats.build_pdfa(_archive_info(archive_no="ARC-2026-002"))
    assert (
        f"/ID [<{_expected_md5(_archive_info(archive_no='ARC-2026-002')).upper()}>".encode("ascii")
        in changed
    )
    assert "usedforsecurity=False" in inspect.getsource(formats.build_pdfa)


def test_ofd_document_identifier_keeps_md5_compatibility_as_non_security_id() -> None:
    info = _archive_info()
    expected = _expected_md5(info)
    output = formats.build_ofd(info)
    assert _ofd_doc_id(output) == expected
    assert _ofd_doc_id(formats.build_ofd(info)) == expected
    assert "usedforsecurity=False" in inspect.getsource(formats.build_ofd)


def test_security_digest_remains_sha256_and_is_not_md5() -> None:
    payload = b"opt01-security-digest"
    assert digest(payload) == hashlib.sha256(payload).hexdigest()
    assert digest(payload) != hashlib.md5(payload).hexdigest()
    assert "sha256" in inspect.getsource(digest)
