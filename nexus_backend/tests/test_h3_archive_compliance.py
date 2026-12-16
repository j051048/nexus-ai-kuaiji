"""H3 归档合规：PDF/A、OFD 转换、签章/时间戳验签、不可变与恢复测试。

所有证书、签名与时间戳令牌均由 archive_pki 在测试进程内临时生成，只用测试根
证书作为信任锚；不连接真实 CA/TSA，不使用任何生产证书或私钥。
"""

import base64
import hashlib
import io
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from zipfile import ZIP_STORED, ZipFile, ZipInfo

import pytest
from pydantic import ValidationError

from app.accounting.database import Database
from app.accounting.domain import AccountingError
from app.archive.compliance import (
    SIGNATURE_PURPOSE,
    TSA_TOKEN_VERSION,
    ArchiveComplianceService,
    verify_recovery_bundle,
)
from app.archive.models import (
    ArchiveConvert,
    ArchiveCreate,
    ArchiveSignatureAttach,
    ArchiveTimestampAttach,
    TimestampToken,
)
from app.archive.service import ArchiveService
from archive_pki import (
    EC_ALGORITHM,
    RSA_ALGORITHM,
    TestPKI,
    make_token,
    sign_bytes,
)
from test_business import business  # noqa: F401
from test_monthly_delivery_package import freeze, ready_case  # noqa: F401
from test_p0_close_dependencies import close_case, command  # noqa: F401

ANCHOR_ENV_NAMES = (
    "NEXUS_ARCHIVE_SIGNER_TRUST_ANCHORS_PEM",
    "NEXUS_ARCHIVE_SIGNER_TRUST_ANCHORS_FILE",
    "NEXUS_ARCHIVE_TSA_TRUST_ANCHORS_PEM",
    "NEXUS_ARCHIVE_TSA_TRUST_ANCHORS_FILE",
)


@pytest.fixture(scope="module")
def pki():
    return TestPKI()


def clear_anchors(monkeypatch):
    for name in ANCHOR_ENV_NAMES:
        monkeypatch.delenv(name, raising=False)


def service(case):
    return ArchiveComplianceService(case.db)


def build_archive(case):
    freeze(case)
    return ArchiveService(case.db).create(
        case.manager,
        case.book["id"],
        ArchiveCreate(
            idempotency_key="h3-archive-1",
            reason="H3 合规测试建立电子凭证档案",
        ),
    )


def target(detail, target_type):
    for item in detail["targets"]:
        if item["target_type"] == target_type:
            return item
    raise AssertionError(f"缺少 {target_type} 目标")


def signature_request(*, key, chain, algorithm, target, idem):
    payload = target["payload"].encode("utf-8")
    return ArchiveSignatureAttach(
        idempotency_key=idem,
        target_type=target["target_type"],
        target_id=target["target_id"],
        algorithm=algorithm,
        signature_base64=sign_bytes(key, algorithm, payload),
        certificate_chain_pem=chain,
    )


def timestamp_request(*, key, chain, algorithm, target, idem, **token_changes):
    token = make_token(
        key=key,
        certificate_chain_pem=chain,
        algorithm=algorithm,
        message_imprint=target["target_sha256"],
    )
    token.update(token_changes)
    return ArchiveTimestampAttach(
        idempotency_key=idem,
        target_type=target["target_type"],
        target_id=target["target_id"],
        token=TimestampToken(**token),
    )


def audit_actions(case):
    with case.db.transaction(actor=case.manager) as conn:
        rows = conn.execute(
            "SELECT action FROM audit_events WHERE action LIKE 'archive.%' ORDER BY id"
        ).fetchall()
    return [row["action"] for row in rows]


def test_conversion_roundtrip_permissions_and_audit(ready_case, monkeypatch):
    clear_anchors(monkeypatch)
    c = ready_case
    book_id = c.book["id"]
    created = build_archive(c)
    svc = service(c)

    initial = svc.detail(c.manager, book_id, created["id"])
    assert initial["conversions"] == []
    assert initial["signatures"] == []
    assert initial["timestamps"] == []
    assert initial["verification_runs"] == []
    assert initial["can_manage"] is True
    assert [(t["target_type"], t["target_id"]) for t in initial["targets"]] == [
        ("manifest", created["id"])
    ]
    assert initial["trust"]["signature"]["configured"] is False
    assert initial["trust"]["timestamp"]["configured"] is False
    assert "合成摘要页" in initial["limits"]["pdfa_standard"]
    assert "不包含真实 CA" in initial["statement"]

    pdfa_request = ArchiveConvert(idempotency_key="h3-conv-pdfa", format="pdfa-1b")
    pdfa = svc.convert(c.manager, book_id, created["id"], pdfa_request)
    assert pdfa["validation_status"] == "valid"
    assert pdfa["validator"] == "nexus-pdfa-structural-v1"
    assert pdfa["pages"] >= 1
    assert len(pdfa["output_sha256"]) == 64
    assert pdfa["source_manifest_sha256"] == created["manifest_sha256"]
    replay = svc.convert(c.manager, book_id, created["id"], pdfa_request)
    assert replay["id"] == pdfa["id"]

    with pytest.raises(AccountingError) as error:
        svc.convert(
            c.manager,
            book_id,
            created["id"],
            ArchiveConvert(idempotency_key="h3-conv-pdfa", format="ofd-1"),
        )
    assert error.value.status == 409
    assert "幂等标识" in error.value.detail
    with pytest.raises(AccountingError) as error:
        svc.convert(
            c.manager,
            book_id,
            created["id"],
            ArchiveConvert(idempotency_key="h3-conv-other", format="pdfa-1b"),
        )
    assert error.value.status == 409
    assert "同格式" in error.value.detail

    ofd_request = ArchiveConvert(idempotency_key="h3-conv-ofd", format="ofd-1")
    ofd = svc.convert(c.manager, book_id, created["id"], ofd_request)
    assert ofd["validation_status"] == "valid"
    assert ofd["validator"] == "nexus-ofd-structural-v1"
    assert ofd["pages"] >= 1

    detail = svc.detail(c.manager, book_id, created["id"])
    assert {item["format"] for item in detail["conversions"]} == {"pdfa-1b", "ofd-1"}
    targets = {(t["target_type"], t["target_id"]): t for t in detail["targets"]}
    for target_id, target_sha in (
        (pdfa["id"], pdfa["output_sha256"]),
        (ofd["id"], ofd["output_sha256"]),
    ):
        item = targets[("conversion", target_id)]
        assert item["target_sha256"] == target_sha
        payload = json.loads(item["payload"])
        assert payload["purpose"] == SIGNATURE_PURPOSE
        assert payload["target_type"] == "conversion"
        assert payload["target_sha256"] == target_sha
        assert payload["manifest_sha256"] == created["manifest_sha256"]
        assert hashlib.sha256(item["payload"].encode("utf-8")).hexdigest() == item[
            "payload_sha256"
        ]
    manifest = targets[("manifest", created["id"])]
    manifest_payload = json.loads(manifest["payload"])
    assert manifest_payload["target_sha256"] == created["manifest_sha256"]
    assert manifest_payload["target_id"] == created["id"]

    pdf_raw = svc.download_artifact(c.manager, book_id, created["id"], pdfa["id"])
    assert pdf_raw["media_type"] == "application/pdf"
    assert pdf_raw["content"].startswith(b"%PDF-1.")
    assert hashlib.sha256(pdf_raw["content"]).hexdigest() == pdfa["output_sha256"]
    assert b"pdfaid:part>1<" in pdf_raw["content"]
    assert b"/GTS_PDFA1" in pdf_raw["content"]
    assert pdf_raw["filename"].endswith(".pdf")

    ofd_raw = svc.download_artifact(c.manager, book_id, created["id"], ofd["id"])
    assert ofd_raw["media_type"] == "application/ofd"
    assert hashlib.sha256(ofd_raw["content"]).hexdigest() == ofd["output_sha256"]
    with ZipFile(io.BytesIO(ofd_raw["content"])) as package:
        names = set(package.namelist())
        assert {"OFD.xml", "Doc_0/Document.xml", "Doc_0/PublicRes.xml"} <= names
        assert any(name.startswith("Doc_0/Pages/Page_") for name in names)
        for info in package.infolist():
            assert info.date_time == (1980, 1, 1, 0, 0, 0)

    with pytest.raises(AccountingError) as error:
        svc.download_artifact(c.manager, book_id, created["id"], "not-a-conversion")
    assert error.value.status == 404
    with pytest.raises(AccountingError) as error:
        svc.convert(
            c.manager,
            book_id,
            created["id"],
            ArchiveConvert(idempotency_key="h3-conv-download", format="pdfa-1b"),
        )
    assert error.value.status == 409

    # 服务端权限：财务成员只有读写/编辑，没有导出/归档权。
    with pytest.raises(AccountingError) as error:
        svc.convert(
            c.actors["finance"],
            book_id,
            created["id"],
            ArchiveConvert(idempotency_key="h3-finance-conv", format="ofd-1"),
        )
    assert error.value.status == 403
    with pytest.raises(AccountingError) as error:
        svc.download_artifact(
            c.actors["finance"], book_id, created["id"], pdfa["id"]
        )
    assert error.value.status == 403
    with pytest.raises(AccountingError) as error:
        svc.convert(
            c.actors["employee"],
            book_id,
            created["id"],
            ArchiveConvert(idempotency_key="h3-employee-conv", format="ofd-1"),
        )
    assert error.value.status == 404
    with pytest.raises(AccountingError) as error:
        svc.detail(c.manager, c.other_book["id"], created["id"])
    assert error.value.status == 404
    with pytest.raises(AccountingError) as error:
        svc.export_recovery(c.manager, c.other_book["id"], created["id"])
    assert error.value.status == 404
    with pytest.raises(AccountingError) as error:
        svc.verify(c.actors["employee"], book_id, created["id"])
    assert error.value.status == 404

    # 账套复核人保留导出权限，可在服务端完成转换。
    reviewer = c.actors["accountant"]
    reviewer_conversion = svc.convert(
        reviewer,
        book_id,
        created["id"],
        ArchiveConvert(idempotency_key="h3-reviewer-ofd", format="ofd-1"),
    )
    assert reviewer_conversion["id"] == ofd["id"]

    listing = svc.list(c.manager, book_id)
    assert listing["archives"][0]["compliance"]["conversion_count"] == 2
    assert listing["trust"]["signature"]["configured"] is False
    assert any(item["format"] == "pdfa-1b" for item in listing["formats"])

    actions = audit_actions(c)
    assert actions.count("archive.conversion.create") == 2
    assert actions.count("archive.artifact.download") == 2

    with pytest.raises(ValidationError):
        ArchiveConvert(idempotency_key="bad-format", format="docx")
    with pytest.raises(ValidationError):
        ArchiveConvert(
            idempotency_key="bad-extra",
            format="pdfa-1b",
            unexpected="value",
        )


def test_compliance_records_are_append_only(ready_case, monkeypatch, pki):
    clear_anchors(monkeypatch)
    monkeypatch.setenv("NEXUS_ARCHIVE_SIGNER_TRUST_ANCHORS_PEM", pki.signer_anchors_pem)
    monkeypatch.setenv("NEXUS_ARCHIVE_TSA_TRUST_ANCHORS_PEM", pki.tsa_anchors_pem)
    c = ready_case
    book_id = c.book["id"]
    created = build_archive(c)
    svc = service(c)
    pdfa = svc.convert(
        c.manager,
        book_id,
        created["id"],
        ArchiveConvert(idempotency_key="h3-append-pdfa", format="pdfa-1b"),
    )
    detail = svc.detail(c.manager, book_id, created["id"])
    manifest = target(detail, "manifest")
    key, chain = pki.rsa_signer()
    svc.attach_signature(
        c.manager,
        book_id,
        created["id"],
        signature_request(
            key=key,
            chain=chain,
            algorithm=RSA_ALGORITHM,
            target=manifest,
            idem="h3-append-sig",
        ),
    )
    tsa_key, tsa_chain = pki.rsa_tsa()
    svc.attach_timestamp(
        c.manager,
        book_id,
        created["id"],
        timestamp_request(
            key=tsa_key,
            chain=tsa_chain,
            algorithm=RSA_ALGORITHM,
            target=manifest,
            idem="h3-append-tsa",
        ),
    )
    verify = svc.verify(c.manager, book_id, created["id"])
    assert verify["verdict"] == "passed"

    for table in (
        "archive_conversions",
        "archive_signatures",
        "archive_timestamps",
        "archive_verification_runs",
    ):
        for sql in (f"UPDATE {table} SET created_at=created_at", f"DELETE FROM {table}"):
            with pytest.raises(sqlite3.IntegrityError):
                with c.db.transaction(write=True) as conn:
                    conn.execute(sql)
    with c.db.transaction(actor=c.manager) as conn:
        row = conn.execute(
            "SELECT output_sha256 FROM archive_conversions WHERE id=?", (pdfa["id"],)
        ).fetchone()
        assert row["output_sha256"] == pdfa["output_sha256"]


def test_signature_attach_verification_and_rejections(ready_case, monkeypatch, pki):
    clear_anchors(monkeypatch)
    c = ready_case
    book_id = c.book["id"]
    created = build_archive(c)
    svc = service(c)
    detail = svc.detail(c.manager, book_id, created["id"])
    manifest = target(detail, "manifest")
    rsa_key, rsa_chain = pki.rsa_signer()
    rsa_request = signature_request(
        key=rsa_key,
        chain=rsa_chain,
        algorithm=RSA_ALGORITHM,
        target=manifest,
        idem="h3-sig-rsa",
    )

    with pytest.raises(AccountingError) as error:
        svc.attach_signature(c.manager, book_id, created["id"], rsa_request)
    assert error.value.status == 409
    assert "未配置签名信任锚" in error.value.detail

    monkeypatch.setenv("NEXUS_ARCHIVE_SIGNER_TRUST_ANCHORS_PEM", pki.signer_anchors_pem)
    attached = svc.attach_signature(c.manager, book_id, created["id"], rsa_request)
    assert attached["target_type"] == "manifest"
    assert attached["target_id"] == created["id"]
    assert attached["algorithm"] == RSA_ALGORITHM
    assert attached["verification"]["ok"] is True
    assert attached["verification"]["signer"]["subject"] == (
        "CN=Nexus H3 Test Signer RSA,O=Nexus H3 Test PKI"
    )
    assert "Nexus H3 Test Signer RSA" in attached["signer_subject"]
    replay = svc.attach_signature(c.manager, book_id, created["id"], rsa_request)
    assert replay["id"] == attached["id"]
    assert "private" not in json.dumps(attached, ensure_ascii=False).lower()
    assert "private" not in json.dumps(
        svc.detail(c.manager, book_id, created["id"]), ensure_ascii=False
    ).lower()

    ec_key, ec_chain = pki.ec_signer()
    ec_attached = svc.attach_signature(
        c.manager,
        book_id,
        created["id"],
        signature_request(
            key=ec_key,
            chain=ec_chain,
            algorithm=EC_ALGORITHM,
            target=manifest,
            idem="h3-sig-ec",
        ),
    )
    assert ec_attached["algorithm"] == EC_ALGORITHM
    assert ec_attached["verification"]["ok"] is True

    # 幂等键复用但请求内容不同：冲突。
    with pytest.raises(AccountingError) as error:
        svc.attach_signature(
            c.manager,
            book_id,
            created["id"],
            signature_request(
                key=ec_key,
                chain=ec_chain,
                algorithm=EC_ALGORITHM,
                target=manifest,
                idem="h3-sig-rsa",
            ),
        )
    assert error.value.status == 409

    rogue_key, rogue_chain = pki.rogue_signer()
    with pytest.raises(AccountingError) as error:
        svc.attach_signature(
            c.manager,
            book_id,
            created["id"],
            signature_request(
                key=rogue_key,
                chain=rogue_chain,
                algorithm=RSA_ALGORITHM,
                target=manifest,
                idem="h3-sig-rogue",
            ),
        )
    assert error.value.status == 400
    assert "签名验证失败" in error.value.detail

    # 签名值与负载不匹配。
    wrong_payload = base64.b64encode(
        base64.b64decode(
            sign_bytes(rsa_key, RSA_ALGORITHM, b"different payload")
        )
    ).decode("ascii")
    with pytest.raises(AccountingError) as error:
        svc.attach_signature(
            c.manager,
            book_id,
            created["id"],
            ArchiveSignatureAttach(
                idempotency_key="h3-sig-wrong-payload",
                target_type="manifest",
                target_id=created["id"],
                algorithm=RSA_ALGORITHM,
                signature_base64=wrong_payload,
                certificate_chain_pem=rsa_chain,
            ),
        )
    assert error.value.status == 400
    assert "签名验证失败" in error.value.detail

    with pytest.raises(AccountingError) as error:
        svc.attach_signature(
            c.manager,
            book_id,
            created["id"],
            ArchiveSignatureAttach(
                idempotency_key="h3-sig-bad-b64",
                target_type="manifest",
                target_id=created["id"],
                algorithm=RSA_ALGORITHM,
                signature_base64="%%%not-base64%%%",
                certificate_chain_pem=rsa_chain,
            ),
        )
    assert error.value.status == 400
    assert "Base64" in error.value.detail

    with pytest.raises(AccountingError) as error:
        svc.attach_signature(
            c.manager,
            book_id,
            created["id"],
            ArchiveSignatureAttach(
                idempotency_key="h3-sig-bad-chain",
                target_type="manifest",
                target_id=created["id"],
                algorithm=RSA_ALGORITHM,
                signature_base64="AAAA",
                certificate_chain_pem="not a certificate",
            ),
        )
    assert error.value.status == 400
    assert "证书链无效" in error.value.detail

    with pytest.raises(AccountingError) as error:
        svc.attach_signature(
            c.manager,
            book_id,
            created["id"],
            ArchiveSignatureAttach(
                idempotency_key="h3-sig-bad-target",
                target_type="manifest",
                target_id="wrong-archive",
                algorithm=RSA_ALGORITHM,
                signature_base64=rsa_request.signature_base64,
                certificate_chain_pem=rsa_chain,
            ),
        )
    assert error.value.status == 400
    assert "清单目标标识与归档不一致" in error.value.detail

    # 信任锚错误：用测试 TSA 根作为签名信任锚，合法签名者应被拒绝。
    monkeypatch.setenv("NEXUS_ARCHIVE_SIGNER_TRUST_ANCHORS_PEM", pki.tsa_anchors_pem)
    with pytest.raises(AccountingError) as error:
        svc.attach_signature(
            c.manager,
            book_id,
            created["id"],
            signature_request(
                key=rsa_key,
                chain=rsa_chain,
                algorithm=RSA_ALGORITHM,
                target=manifest,
                idem="h3-sig-wrong-anchor",
            ),
        )
    assert error.value.status == 400
    assert "签名验证失败" in error.value.detail

    detail = svc.detail(c.manager, book_id, created["id"])
    assert len(detail["signatures"]) == 2
    assert {item["algorithm"] for item in detail["signatures"]} == {
        RSA_ALGORITHM,
        EC_ALGORITHM,
    }
    actions = audit_actions(c)
    assert actions.count("archive.signature.attach") == 2


def test_timestamp_attach_verification_and_rejections(ready_case, monkeypatch, pki):
    clear_anchors(monkeypatch)
    c = ready_case
    book_id = c.book["id"]
    created = build_archive(c)
    svc = service(c)
    detail = svc.detail(c.manager, book_id, created["id"])
    manifest = target(detail, "manifest")
    tsa_key, tsa_chain = pki.rsa_tsa()
    request = timestamp_request(
        key=tsa_key,
        chain=tsa_chain,
        algorithm=RSA_ALGORITHM,
        target=manifest,
        idem="h3-tsa-rsa",
    )

    with pytest.raises(AccountingError) as error:
        svc.attach_timestamp(c.manager, book_id, created["id"], request)
    assert error.value.status == 409
    assert "未配置 TSA 信任锚" in error.value.detail

    monkeypatch.setenv("NEXUS_ARCHIVE_TSA_TRUST_ANCHORS_PEM", pki.tsa_anchors_pem)
    attached = svc.attach_timestamp(c.manager, book_id, created["id"], request)
    assert attached["token_format"] == TSA_TOKEN_VERSION
    assert attached["message_imprint"] == created["manifest_sha256"]
    assert attached["verification"]["ok"] is True
    assert attached["target_id"] == created["id"]
    replay = svc.attach_timestamp(c.manager, book_id, created["id"], request)
    assert replay["id"] == attached["id"]
    assert "private" not in json.dumps(attached, ensure_ascii=False).lower()

    ec_key, ec_chain = pki.ec_tsa()
    ec_attached = svc.attach_timestamp(
        c.manager,
        book_id,
        created["id"],
        timestamp_request(
            key=ec_key,
            chain=ec_chain,
            algorithm=EC_ALGORITHM,
            target=manifest,
            idem="h3-tsa-ec",
        ),
    )
    assert ec_attached["algorithm"] == EC_ALGORITHM
    assert ec_attached["verification"]["ok"] is True

    with pytest.raises(AccountingError) as error:
        svc.attach_timestamp(
            c.manager,
            book_id,
            created["id"],
            timestamp_request(
                key=tsa_key,
                chain=tsa_chain,
                algorithm=RSA_ALGORITHM,
                target=manifest,
                idem="h3-tsa-rsa",
                serial_number="different",
                message_imprint=manifest["target_sha256"],
            ),
        )
    assert error.value.status == 409
    assert "幂等标识" in error.value.detail

    with pytest.raises(AccountingError) as error:
        svc.attach_timestamp(
            c.manager,
            book_id,
            created["id"],
            timestamp_request(
                key=tsa_key,
                chain=tsa_chain,
                algorithm=RSA_ALGORITHM,
                target=manifest,
                idem="h3-tsa-wrong-imprint",
                message_imprint="0" * 64,
            ),
        )
    assert error.value.status == 400
    assert "时间戳消息摘要与目标不一致" in error.value.detail

    future = (
        (datetime.now(timezone.utc) + timedelta(hours=1))
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )
    with pytest.raises(AccountingError) as error:
        svc.attach_timestamp(
            c.manager,
            book_id,
            created["id"],
            timestamp_request(
                key=tsa_key,
                chain=tsa_chain,
                algorithm=RSA_ALGORITHM,
                target=manifest,
                idem="h3-tsa-future",
                gen_time=future,
            ),
        )
    assert error.value.status == 400
    assert "时间戳生成时间超出允许范围" in error.value.detail

    with pytest.raises(AccountingError) as error:
        svc.attach_timestamp(
            c.manager,
            book_id,
            created["id"],
            timestamp_request(
                key=tsa_key,
                chain=tsa_chain,
                algorithm=RSA_ALGORITHM,
                target=manifest,
                idem="h3-tsa-bad-time",
                gen_time="not-a-time",
            ),
        )
    assert error.value.status == 400
    assert "时间戳生成时间格式无效" in error.value.detail

    rogue_key, rogue_chain = pki.rogue_signer()
    with pytest.raises(AccountingError) as error:
        svc.attach_timestamp(
            c.manager,
            book_id,
            created["id"],
            timestamp_request(
                key=rogue_key,
                chain=rogue_chain,
                algorithm=RSA_ALGORITHM,
                target=manifest,
                idem="h3-tsa-rogue",
            ),
        )
    assert error.value.status == 400
    assert "时间戳验证失败" in error.value.detail

    # 测试中的令牌版本受严格校验，外部真实 RFC 3161 令牌未接入。
    token = request.token.model_dump()
    token["version"] = "rfc3161"
    with pytest.raises(ValidationError):
        TimestampToken(**token)

    detail = svc.detail(c.manager, book_id, created["id"])
    assert len(detail["timestamps"]) == 2
    assert {item["algorithm"] for item in detail["timestamps"]} == {
        RSA_ALGORITHM,
        EC_ALGORITHM,
    }
    actions = audit_actions(c)
    assert actions.count("archive.timestamp.attach") == 2


def test_verification_run_records_pass_and_tamper(ready_case, monkeypatch, pki):
    clear_anchors(monkeypatch)
    monkeypatch.setenv("NEXUS_ARCHIVE_SIGNER_TRUST_ANCHORS_PEM", pki.signer_anchors_pem)
    monkeypatch.setenv("NEXUS_ARCHIVE_TSA_TRUST_ANCHORS_PEM", pki.tsa_anchors_pem)
    c = ready_case
    book_id = c.book["id"]
    created = build_archive(c)
    svc = service(c)
    pdfa = svc.convert(
        c.manager,
        book_id,
        created["id"],
        ArchiveConvert(idempotency_key="h3-verify-pdfa", format="pdfa-1b"),
    )
    ofd = svc.convert(
        c.manager,
        book_id,
        created["id"],
        ArchiveConvert(idempotency_key="h3-verify-ofd", format="ofd-1"),
    )
    detail = svc.detail(c.manager, book_id, created["id"])
    manifest = target(detail, "manifest")
    conversion = target(detail, "conversion")
    assert conversion["target_id"] in {pdfa["id"], ofd["id"]}
    signer_key, signer_chain = pki.rsa_signer()
    signature = svc.attach_signature(
        c.manager,
        book_id,
        created["id"],
        signature_request(
            key=signer_key,
            chain=signer_chain,
            algorithm=RSA_ALGORITHM,
            target=manifest,
            idem="h3-verify-sig",
        ),
    )
    tsa_key, tsa_chain = pki.rsa_tsa()
    stamp = svc.attach_timestamp(
        c.manager,
        book_id,
        created["id"],
        timestamp_request(
            key=tsa_key,
            chain=tsa_chain,
            algorithm=RSA_ALGORITHM,
            target=conversion,
            idem="h3-verify-tsa",
        ),
    )

    result = svc.verify(c.manager, book_id, created["id"])
    assert result["verdict"] == "passed"
    assert result["run"]["verdict"] == "passed"
    assert result["counts"] == {"conversions": 2, "signatures": 1, "timestamps": 1}
    assert result["trust"]["signature"]["configured"] is True
    assert result["trust"]["timestamp"]["configured"] is True
    ids = {item["id"] for item in result["checks"]}
    assert {
        "archive_manifest",
        "archive_items",
        "signer_anchors",
        "tsa_anchors",
        f"conversion:{pdfa['id']}:artifact",
        f"conversion:{ofd['id']}:artifact",
        f"signature:{signature['id']}:target",
        f"signature:{signature['id']}:payload",
        f"signature:{signature['id']}:crypto",
        f"timestamp:{stamp['id']}:target",
        f"timestamp:{stamp['id']}:token",
        f"timestamp:{stamp['id']}:crypto",
    } <= ids
    assert all(item["ok"] for item in result["checks"])

    detail = svc.detail(c.manager, book_id, created["id"])
    assert detail["verification_runs"][0]["verdict"] == "passed"
    listing = svc.list(c.manager, book_id)
    assert listing["archives"][0]["compliance"]["last_verdict"] == "passed"

    # 缺信任锚时验签失败并记录 failed 运行。
    clear_anchors(monkeypatch)
    failed = svc.verify(c.manager, book_id, created["id"])
    assert failed["verdict"] == "failed"
    failed_ids = {item["id"] for item in failed["checks"] if not item["ok"]}
    assert "signer_anchors" in failed_ids
    assert "tsa_anchors" in failed_ids
    assert failed["run"]["verdict"] == "failed"

    # 恢复信任锚后，篡改转换产物字节，服务端校验与验签必须失败。
    monkeypatch.setenv("NEXUS_ARCHIVE_SIGNER_TRUST_ANCHORS_PEM", pki.signer_anchors_pem)
    monkeypatch.setenv("NEXUS_ARCHIVE_TSA_TRUST_ANCHORS_PEM", pki.tsa_anchors_pem)
    with c.db.transaction(write=True) as conn:
        conn.execute("DROP TRIGGER archive_conversions_no_update")
        conn.execute(
            "UPDATE archive_conversions SET output_bytes=? WHERE id=?",
            (b"X" * pdfa["output_size"], pdfa["id"]),
        )
    tampered = svc.verify(c.manager, book_id, created["id"])
    assert tampered["verdict"] == "failed"
    tampered_checks = {item["id"]: item for item in tampered["checks"]}
    assert tampered_checks[f"conversion:{pdfa['id']}:artifact"]["ok"] is False
    assert tampered_checks[f"conversion:{ofd['id']}:artifact"]["ok"] is True
    with pytest.raises(AccountingError) as error:
        svc.download_artifact(c.manager, book_id, created["id"], pdfa["id"])
    assert error.value.status == 409
    assert "完整性校验失败" in error.value.detail

    actions = audit_actions(c)
    assert actions.count("archive.verify") == 3


def test_recovery_bundle_verifies_independently_and_detects_tamper(
    ready_case, monkeypatch, pki
):
    clear_anchors(monkeypatch)
    monkeypatch.setenv("NEXUS_ARCHIVE_SIGNER_TRUST_ANCHORS_PEM", pki.signer_anchors_pem)
    monkeypatch.setenv("NEXUS_ARCHIVE_TSA_TRUST_ANCHORS_PEM", pki.tsa_anchors_pem)
    c = ready_case
    book_id = c.book["id"]
    created = build_archive(c)
    svc = service(c)
    pdfa = svc.convert(
        c.manager,
        book_id,
        created["id"],
        ArchiveConvert(idempotency_key="h3-recovery-pdfa", format="pdfa-1b"),
    )
    detail = svc.detail(c.manager, book_id, created["id"])
    manifest = target(detail, "manifest")
    signer_key, signer_chain = pki.rsa_signer()
    signature = svc.attach_signature(
        c.manager,
        book_id,
        created["id"],
        signature_request(
            key=signer_key,
            chain=signer_chain,
            algorithm=RSA_ALGORITHM,
            target=manifest,
            idem="h3-recovery-sig",
        ),
    )
    tsa_key, tsa_chain = pki.rsa_tsa()
    stamp = svc.attach_timestamp(
        c.manager,
        book_id,
        created["id"],
        timestamp_request(
            key=tsa_key,
            chain=tsa_chain,
            algorithm=RSA_ALGORITHM,
            target=manifest,
            idem="h3-recovery-tsa",
        ),
    )
    bundle = svc.export_recovery(c.manager, book_id, created["id"])
    assert bundle["media_type"] == "application/zip"
    assert bundle["filename"] == (
        f"archive-recovery-{created['archive_no']}.zip"
    )
    assert hashlib.sha256(bundle["content"]).hexdigest() == bundle["bundle_sha256"]

    verified = verify_recovery_bundle(
        bundle["content"],
        signer_anchors_pem=pki.signer_anchors_pem,
        tsa_anchors_pem=pki.tsa_anchors_pem,
    )
    assert verified["verdict"] == "passed", [
        check for check in verified["checks"] if not check["ok"]
    ]
    assert verified["archive_no"] == created["archive_no"]
    assert verified["manifest_sha256"] == created["manifest_sha256"]
    ids = {item["id"]: item for item in verified["checks"]}
    assert ids["bundle_manifest"]["ok"] is True
    assert ids["archive_manifest"]["ok"] is True
    assert ids["archive_items"]["ok"] is True
    assert ids[f"conversion:{pdfa['id']}:artifact"]["ok"] is True
    assert ids[f"signature:{signature['id']}:crypto"]["ok"] is True
    assert ids[f"timestamp:{stamp['id']}:crypto"]["ok"] is True
    assert "不使用真实 CA" not in verified["statement"]
    assert "合成摘要页" in verified["statement"]

    # 不提供信任锚：独立验签不得放行。
    without_anchors = verify_recovery_bundle(bundle["content"])
    assert without_anchors["verdict"] == "failed"
    missing = {item["id"] for item in without_anchors["checks"] if not item["ok"]}
    assert "signer_anchors" in missing
    assert "tsa_anchors" in missing

    # 错误的信任锚：独立验签失败。
    wrong_anchor = verify_recovery_bundle(
        bundle["content"],
        signer_anchors_pem=pki.tsa_anchors_pem,
        tsa_anchors_pem=pki.signer_anchors_pem,
    )
    assert wrong_anchor["verdict"] == "failed"

    # 篡改恢复包中的转换产物，保留合规清单不变：哈希校验必须失败。
    with ZipFile(io.BytesIO(bundle["content"])) as package:
        members = {name: package.read(name) for name in package.namelist()}
    artifact_name = f"artifacts/{pdfa['id']}.pdf"
    assert artifact_name in members
    members[artifact_name] = members[artifact_name] + b"\n%tampered\n"
    tampered_buffer = io.BytesIO()
    with ZipFile(tampered_buffer, "w", compression=ZIP_STORED) as package:
        for name in sorted(members):
            entry = ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            entry.compress_type = ZIP_STORED
            package.writestr(entry, members[name])
    tampered = verify_recovery_bundle(
        tampered_buffer.getvalue(),
        signer_anchors_pem=pki.signer_anchors_pem,
        tsa_anchors_pem=pki.tsa_anchors_pem,
    )
    assert tampered["verdict"] == "failed"
    tampered_ids = {item["id"]: item for item in tampered["checks"]}
    assert tampered_ids["bundle_manifest"]["ok"] is False
    assert tampered_ids[f"conversion:{pdfa['id']}:artifact"]["ok"] is False

    garbage = verify_recovery_bundle(b"not a zip")
    assert garbage["verdict"] == "failed"
    assert {item["id"] for item in garbage["checks"]} == {"bundle_zip"}

    actions = audit_actions(c)
    assert actions.count("archive.recovery.export") == 1


def test_backup_restore_preserves_compliance_evidence(ready_case, monkeypatch, pki, tmp_path):
    clear_anchors(monkeypatch)
    monkeypatch.setenv("NEXUS_ARCHIVE_SIGNER_TRUST_ANCHORS_PEM", pki.signer_anchors_pem)
    monkeypatch.setenv("NEXUS_ARCHIVE_TSA_TRUST_ANCHORS_PEM", pki.tsa_anchors_pem)
    c = ready_case
    book_id = c.book["id"]
    created = build_archive(c)
    svc = service(c)
    pdfa = svc.convert(
        c.manager,
        book_id,
        created["id"],
        ArchiveConvert(idempotency_key="h3-backup-pdfa", format="pdfa-1b"),
    )
    ofd = svc.convert(
        c.manager,
        book_id,
        created["id"],
        ArchiveConvert(idempotency_key="h3-backup-ofd", format="ofd-1"),
    )
    detail = svc.detail(c.manager, book_id, created["id"])
    manifest = target(detail, "manifest")
    signer_key, signer_chain = pki.rsa_signer()
    svc.attach_signature(
        c.manager,
        book_id,
        created["id"],
        signature_request(
            key=signer_key,
            chain=signer_chain,
            algorithm=RSA_ALGORITHM,
            target=manifest,
            idem="h3-backup-sig",
        ),
    )
    tsa_key, tsa_chain = pki.rsa_tsa()
    svc.attach_timestamp(
        c.manager,
        book_id,
        created["id"],
        timestamp_request(
            key=tsa_key,
            chain=tsa_chain,
            algorithm=RSA_ALGORITHM,
            target=manifest,
            idem="h3-backup-tsa",
        ),
    )
    bundle = svc.export_recovery(c.manager, book_id, created["id"])

    destination = tmp_path / "archive-restored.db"
    source = sqlite3.connect(c.db.path)
    target_connection = sqlite3.connect(destination)
    try:
        source.backup(target_connection)
    finally:
        target_connection.close()
        source.close()

    restored_db = Database(destination)
    try:
        with restored_db.transaction(actor=c.manager) as conn:
            restored_initial_events = conn.execute(
                "SELECT COUNT(*) FROM audit_events WHERE action LIKE 'archive.%'"
            ).fetchone()[0]
        with c.db.transaction(actor=c.manager) as conn:
            original_events = conn.execute(
                "SELECT COUNT(*) FROM audit_events WHERE action LIKE 'archive.%'"
            ).fetchone()[0]
        assert restored_initial_events == original_events
        restored = ArchiveComplianceService(restored_db)
        result = restored.verify(c.manager, book_id, created["id"])
        assert result["verdict"] == "passed"
        restored_detail = restored.detail(c.manager, book_id, created["id"])
        assert restored_detail["archive"]["archive_no"] == created["archive_no"]
        assert {item["id"] for item in restored_detail["conversions"]} == {
            pdfa["id"],
            ofd["id"],
        }
        assert len(restored_detail["signatures"]) == 1
        assert len(restored_detail["timestamps"]) == 1
        raw = restored.download_artifact(c.manager, book_id, created["id"], pdfa["id"])
        assert raw["content"][:8] == b"%PDF-1.4" or raw["content"].startswith(b"%PDF-1.")
        assert hashlib.sha256(raw["content"]).hexdigest() == pdfa["output_sha256"]

        verified_bundle = verify_recovery_bundle(
            bundle["content"],
            signer_anchors_pem=pki.signer_anchors_pem,
            tsa_anchors_pem=pki.tsa_anchors_pem,
        )
        assert verified_bundle["verdict"] == "passed", [
            check for check in verified_bundle["checks"] if not check["ok"]
        ]

        # 恢复后的副本仍受只增约束；篡改副本数据后校验必须失败。
        with restored_db.transaction(write=True) as conn:
            conn.execute("DROP TRIGGER archive_conversions_no_update")
            conn.execute(
                "UPDATE archive_conversions SET output_bytes=? WHERE id=?",
                (b"X" * ofd["output_size"], ofd["id"]),
            )
        failed = restored.verify(c.manager, book_id, created["id"])
        assert failed["verdict"] == "failed"
        checks = {item["id"]: item for item in failed["checks"]}
        assert checks[f"conversion:{ofd['id']}:artifact"]["ok"] is False
    finally:
        restored_db.close()


def test_anchor_configuration_file_variants_and_conflicts(
    ready_case, monkeypatch, pki, tmp_path
):
    clear_anchors(monkeypatch)
    c = ready_case
    book_id = c.book["id"]
    created = build_archive(c)
    svc = service(c)
    detail = svc.detail(c.manager, book_id, created["id"])
    manifest = target(detail, "manifest")
    signer_key, signer_chain = pki.rsa_signer()
    tsa_key, tsa_chain = pki.rsa_tsa()

    # PEM 与文件同时设置：配置冲突必须在服务端被拒绝。
    signer_file = tmp_path / "signer-anchors.pem"
    signer_file.write_text(pki.signer_anchors_pem, encoding="utf-8")
    monkeypatch.setenv("NEXUS_ARCHIVE_SIGNER_TRUST_ANCHORS_PEM", pki.signer_anchors_pem)
    monkeypatch.setenv(
        "NEXUS_ARCHIVE_SIGNER_TRUST_ANCHORS_FILE", str(signer_file)
    )
    with pytest.raises(AccountingError) as error:
        svc.attach_signature(
            c.manager,
            book_id,
            created["id"],
            signature_request(
                key=signer_key,
                chain=signer_chain,
                algorithm=RSA_ALGORITHM,
                target=manifest,
                idem="h3-anchor-conflict",
            ),
        )
    assert error.value.status == 409
    assert "配置冲突" in error.value.detail
    monkeypatch.delenv("NEXUS_ARCHIVE_SIGNER_TRUST_ANCHORS_PEM")

    # 只配置文件路径：读取文件中的 PEM 根证书并完成验签。
    attached = svc.attach_signature(
        c.manager,
        book_id,
        created["id"],
        signature_request(
            key=signer_key,
            chain=signer_chain,
            algorithm=RSA_ALGORITHM,
            target=manifest,
            idem="h3-anchor-file-sig",
        ),
    )
    assert attached["verification"]["ok"] is True

    tsa_file = tmp_path / "tsa-anchors.pem"
    tsa_file.write_text(pki.tsa_anchors_pem, encoding="utf-8")
    monkeypatch.setenv("NEXUS_ARCHIVE_TSA_TRUST_ANCHORS_FILE", str(tsa_file))
    stamp = svc.attach_timestamp(
        c.manager,
        book_id,
        created["id"],
        timestamp_request(
            key=tsa_key,
            chain=tsa_chain,
            algorithm=RSA_ALGORITHM,
            target=manifest,
            idem="h3-anchor-file-tsa",
        ),
    )
    assert stamp["verification"]["ok"] is True
    status = svc.detail(c.manager, book_id, created["id"])["trust"]
    assert status["signature"]["configured"] is True
    assert status["timestamp"]["configured"] is True
    assert status["signature"]["error"] == ""
    assert status["timestamp"]["error"] == ""

    # 文件不存在：服务端拒绝。
    monkeypatch.setenv(
        "NEXUS_ARCHIVE_SIGNER_TRUST_ANCHORS_FILE", str(tmp_path / "missing.pem")
    )
    with pytest.raises(AccountingError) as error:
        svc.attach_signature(
            c.manager,
            book_id,
            created["id"],
            signature_request(
                key=signer_key,
                chain=signer_chain,
                algorithm=RSA_ALGORITHM,
                target=manifest,
                idem="h3-anchor-missing-file",
            ),
        )
    assert error.value.status == 409
    assert "文件不可读" in error.value.detail

    # PEM 环境变量中不是证书：服务端拒绝。
    monkeypatch.delenv("NEXUS_ARCHIVE_SIGNER_TRUST_ANCHORS_FILE")
    monkeypatch.setenv("NEXUS_ARCHIVE_SIGNER_TRUST_ANCHORS_PEM", "not-a-pem-cert")
    with pytest.raises(AccountingError) as error:
        svc.attach_signature(
            c.manager,
            book_id,
            created["id"],
            signature_request(
                key=signer_key,
                chain=signer_chain,
                algorithm=RSA_ALGORITHM,
                target=manifest,
                idem="h3-anchor-invalid-pem",
            ),
        )
    assert error.value.status == 409
    assert "不包含 PEM 证书" in error.value.detail
    status = svc.detail(c.manager, book_id, created["id"])["trust"]
    assert status["signature"]["configured"] is False
    assert "不包含 PEM 证书" in status["signature"]["error"]
