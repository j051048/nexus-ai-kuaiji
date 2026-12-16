"""电子签章/CA 接入点、时间戳验签与归档合规服务（H3）。

边界声明（与 docs/H3_ELECTRONIC_SIGNATURE_CA_TIMESTAMP_ARCHIVE_COMPLIANCE_20261216.md 一致）：

- PDF/A-1b 与 OFD 1.0 为合成摘要页转换，校验器为结构自检，不替代 veraPDF /
  OFD 官方验证工具；不包含真实电子签章、真实 CA 签发或可信时间戳服务。
- 签章与时间戳只验证外部已经签好的签名值/时间戳令牌；服务不生成私钥、
  不签发证书、不充当 CA/TSA。信任锚只来自部署环境变量，不入库、不入仓。
- 不提供证书撤销（CRL/OCSP）检查；不执行任何自动销毁或保留期到期删除。
- 归档、转换产物、签章、时间戳与验证运行记录只增、不可改、不可删。
"""

from __future__ import annotations

import base64
import binascii
import io
import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4
from zipfile import ZIP_STORED, ZipFile, ZipInfo

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from cryptography.x509.oid import ExtendedKeyUsageOID

from ..accounting.access import AccessControl
from ..accounting.audit import write_download_audit
from ..accounting.domain import AccountingError
from ..accounting.service import now
from ..delivery.service import encode
from . import formats
from .service import (
    ARCHIVE_STATEMENT,
    CATEGORY_LABELS,
    PERIOD_PATTERN,
    STATE_LABELS,
    ArchiveService,
    digest,
    encoded,
)

SIGNATURE_PURPOSE = "nexus-archive-signature-v1"
TSA_TOKEN_VERSION = "nexus-test-tsa-v1"
FORMAT_LABELS = {
    "pdfa-1b": "PDF/A-1b 合成摘要",
    "ofd-1": "OFD 1.0 合成摘要",
}
FORMAT_EXTENSIONS = {"pdfa-1b": "pdf", "ofd-1": "ofd"}
FORMAT_MEDIA_TYPES = {"pdfa-1b": "application/pdf", "ofd-1": "application/ofd"}
TARGET_LABELS = {"manifest": "归档清单", "conversion": "归档转换产物"}
COMPLIANCE_STATEMENT = (
    "本合规扩展的 PDF/A-1b 与 OFD 为合成摘要页转换，校验器仅做结构与元数据自检；"
    "签章与时间戳只验证外部签名值和测试 TSA 令牌，不包含真实 CA 签发、可信时间戳、"
    "印章图片、证书撤销检查或自动销毁；真实对外签署与长期保存策略须经客户授权和法务确认。"
)

ANCHOR_ENV = {
    "signer": (
        "NEXUS_ARCHIVE_SIGNER_TRUST_ANCHORS_PEM",
        "NEXUS_ARCHIVE_SIGNER_TRUST_ANCHORS_FILE",
    ),
    "tsa": (
        "NEXUS_ARCHIVE_TSA_TRUST_ANCHORS_PEM",
        "NEXUS_ARCHIVE_TSA_TRUST_ANCHORS_FILE",
    ),
}

PEM_CERT_PATTERN = re.compile(
    r"-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----", re.DOTALL
)
MAX_CHAIN_CERTS = 5
MAX_SIGNATURE_BYTES = 16384
FUTURE_SKEW = timedelta(seconds=300)


# -- trust anchors and certificate material ----------------------------------


def _split_pem_certificates(text: str) -> list[str]:
    return PEM_CERT_PATTERN.findall(str(text or ""))


def parse_certificate_chain(pem_text: str) -> list[x509.Certificate]:
    blocks = _split_pem_certificates(pem_text)
    if not blocks:
        raise ValueError("未包含 PEM 证书")
    if len(blocks) > MAX_CHAIN_CERTS:
        raise ValueError("证书链过长")
    certificates = []
    for block in blocks:
        try:
            certificates.append(x509.load_pem_x509_certificate(block.encode("ascii")))
        except Exception as error:  # noqa: BLE001 - normalize all parse failures
            raise ValueError("证书无法解析") from error
    return certificates


def trust_anchors(kind: str) -> list[x509.Certificate]:
    pem_env, file_env = ANCHOR_ENV[kind]
    inline = (os.getenv(pem_env) or "").strip()
    path = (os.getenv(file_env) or "").strip()
    if inline and path:
        raise AccountingError("归档信任锚配置冲突：PEM 与文件不能同时设置", 409)
    text = inline
    if not text and path:
        try:
            text = Path(path).read_text(encoding="utf-8")
        except OSError as error:
            raise AccountingError("归档信任锚文件不可读", 409) from error
    if not text.strip():
        return []
    blocks = _split_pem_certificates(text)
    if not blocks:
        raise AccountingError("归档信任锚配置不包含 PEM 证书", 409)
    try:
        return parse_certificate_chain(text)
    except ValueError as error:
        raise AccountingError("归档信任锚证书无法解析", 409) from error


def trust_status() -> dict:
    result = {}
    for kind, key in (("signer", "signature"), ("tsa", "timestamp")):
        try:
            anchors = trust_anchors(kind)
            result[key] = {
                "configured": bool(anchors),
                "anchor_count": len(anchors),
                "error": "",
            }
        except AccountingError as error:
            result[key] = {
                "configured": False,
                "anchor_count": 0,
                "error": error.detail,
            }
    result["source"] = "环境变量（PEM 内容或文件路径）；信任锚不入库、不入仓"
    result["revocation_check"] = "未实现 CRL/OCSP 检查"
    return result


def _parse_time(value) -> datetime:
    text = str(value or "").strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _run_check(checks, check_id, ok, detail=""):
    checks.append({"id": check_id, "ok": bool(ok), "detail": str(detail)})


def verify_signature_evidence(
    *,
    chain_pem: str,
    algorithm: str,
    payload: bytes,
    signature: bytes,
    anchors: list[x509.Certificate],
    at: datetime,
    purpose: str,
) -> dict:
    """Verify a certificate chain, trust anchor, required usage and signature.

    purpose is "signature" (document/archive signer) or "timestamp" (TSA).
    The checks are returned unmodified so callers can persist the audit proof.
    """
    checks: list[dict] = []
    try:
        certificates = parse_certificate_chain(chain_pem)
    except ValueError as error:
        _run_check(checks, "certificate_chain", False, f"证书链无效：{error}")
        return {"checks": checks, "ok": False, "signer": None}

    leaf = certificates[0]
    chain_ok = True
    chain_detail = f"证书链 {len(certificates)} 级，签名与颁发者匹配"
    try:
        for index in range(len(certificates) - 1):
            certificates[index].verify_directly_issued_by(certificates[index + 1])
        certificates[-1].verify_directly_issued_by(certificates[-1])
    except Exception as error:  # noqa: BLE001 - report failure class only
        chain_ok = False
        chain_detail = f"证书链校验失败：{type(error).__name__}"
    _run_check(checks, "certificate_chain", chain_ok, chain_detail)

    root_der = certificates[-1].public_bytes(serialization.Encoding.DER)
    anchor_hit = any(
        anchor.public_bytes(serialization.Encoding.DER) == root_der
        for anchor in anchors
    )
    _run_check(
        checks,
        "trust_anchor",
        anchor_hit,
        "根证书与部署信任锚匹配"
        if anchor_hit
        else ("未配置信任锚" if not anchors else "根证书不在部署信任锚中"),
    )

    validity_ok = all(
        certificate.not_valid_before_utc <= at <= certificate.not_valid_after_utc
        for certificate in certificates
    )
    _run_check(
        checks,
        "validity_window",
        validity_ok,
        f"证书有效期覆盖校验时间 {at.isoformat()}",
    )

    ca_ok = True
    for certificate in certificates[1:]:
        try:
            constraints = certificate.extensions.get_extension_for_class(
                x509.BasicConstraints
            ).value
            if not constraints.ca:
                ca_ok = False
        except x509.ExtensionNotFound:
            ca_ok = False
    _run_check(checks, "ca_constraints", ca_ok, "签发证书均带 CA 基本约束")

    key_usage_ok = True
    try:
        constraints = leaf.extensions.get_extension_for_class(
            x509.BasicConstraints
        ).value
        if constraints.ca:
            key_usage_ok = False
    except x509.ExtensionNotFound:
        pass
    try:
        key_usage = leaf.extensions.get_extension_for_class(x509.KeyUsage).value
        if not key_usage.digital_signature:
            key_usage_ok = False
    except x509.ExtensionNotFound:
        if purpose == "timestamp":
            key_usage_ok = False
    _run_check(
        checks,
        "key_usage",
        key_usage_ok,
        "叶证书非 CA 且具备 digitalSignature"
        if key_usage_ok
        else "叶证书缺少 digitalSignature 或错误标记为 CA",
    )

    eku_ok = True
    eku_detail = "未限制扩展密钥用法"
    try:
        eku_extension = leaf.extensions.get_extension_for_class(x509.ExtendedKeyUsage)
        eku = eku_extension.value
        oids = set(eku)
        if purpose == "timestamp":
            eku_ok = (
                ExtendedKeyUsageOID.TIME_STAMPING in oids
                and bool(eku_extension.critical)
            )
            eku_detail = "时间戳证书 EKU 含 critical timeStamping"
        else:
            eku_ok = bool(
                oids
                & {
                    ExtendedKeyUsageOID.CODE_SIGNING,
                    ExtendedKeyUsageOID.EMAIL_PROTECTION,
                }
            )
            eku_detail = "签名证书 EKU 含 codeSigning 或 emailProtection"
        if not eku_ok:
            eku_detail = "扩展密钥用法不满足用途要求"
    except x509.ExtensionNotFound:
        if purpose == "timestamp":
            eku_ok = False
            eku_detail = "时间戳证书缺少 EKU timeStamping"
    _run_check(checks, "extended_key_usage", eku_ok, eku_detail)

    signature_ok = False
    signature_detail = "签名算法或密钥类型不匹配"
    try:
        public_key = leaf.public_key()
        if algorithm == "rsa-pss-sha256":
            if not isinstance(public_key, rsa.RSAPublicKey):
                raise ValueError("RSA 算法与密钥类型不匹配")
            public_key.verify(
                signature,
                payload,
                padding.PSS(
                    mgf=padding.MGF1(hashes.SHA256()),
                    salt_length=hashes.SHA256().digest_size,
                ),
                hashes.SHA256(),
            )
        elif algorithm == "ecdsa-p256-sha256":
            if not isinstance(public_key, ec.EllipticCurvePublicKey):
                raise ValueError("ECDSA 算法与密钥类型不匹配")
            public_key.verify(signature, payload, ec.ECDSA(hashes.SHA256()))
        else:
            raise ValueError("不支持的签名算法")
        signature_ok = True
        signature_detail = "签名值校验通过"
    except Exception as error:  # noqa: BLE001 - do not leak key details
        signature_detail = f"签名值校验失败：{type(error).__name__}"
    _run_check(checks, "signature_value", signature_ok, signature_detail)

    signer = {
        "subject": leaf.subject.rfc4514_string(),
        "serial": format(leaf.serial_number, "x"),
        "not_before": leaf.not_valid_before_utc.isoformat(),
        "not_after": leaf.not_valid_after_utc.isoformat(),
    }
    return {
        "checks": checks,
        "ok": all(item["ok"] for item in checks),
        "signer": signer,
    }


def _archive_signature_payload(
    *,
    archive_id: str,
    archive_no: str,
    manifest_sha256: str,
    target_type: str,
    target_id: str,
    target_sha256: str,
) -> bytes:
    payload = {
        "purpose": SIGNATURE_PURPOSE,
        "archive_id": archive_id,
        "archive_no": archive_no,
        "manifest_sha256": manifest_sha256,
        "target_type": target_type,
        "target_id": target_id,
        "target_sha256": target_sha256,
    }
    return encode(payload).encode("utf-8")


def _verify_evidence(
    *,
    chain_pem: str,
    algorithm: str,
    payload: bytes,
    signature: bytes,
    anchors: list[x509.Certificate],
    at: datetime,
    purpose: str,
):
    result = verify_signature_evidence(
        chain_pem=chain_pem,
        algorithm=algorithm,
        payload=payload,
        signature=signature,
        anchors=anchors,
        at=at,
        purpose=purpose,
    )
    failures = [item["id"] for item in result["checks"] if not item["ok"]]
    return result, failures


def _load_anchor_pem(pem_text) -> list[x509.Certificate]:
    if not (pem_text or "").strip():
        return []
    try:
        return parse_certificate_chain(pem_text)
    except ValueError:
        return []


# -- recovery bundle (independent of the database) ---------------------------


def _bundle_signature_target(
    target_type: str,
    target_id: str,
    manifest: dict,
    conversions: dict,
    manifest_sha256: str,
):
    if target_type == "manifest":
        if target_id != manifest.get("archive_id"):
            return None
        # 归档清单 JSON 不含自身摘要；清单摘要来自外层合规清单并以条目哈希绑定。
        return manifest_sha256 or None
    conversion = conversions.get(target_id)
    if not conversion:
        return None
    return conversion.get("output_sha256")


def verify_recovery_bundle(
    data: bytes,
    *,
    signer_anchors_pem: str | None = None,
    tsa_anchors_pem: str | None = None,
) -> dict:
    """Verify an exported archive recovery ZIP without touching the database."""
    checks: list[dict] = []

    def check(check_id, ok, detail=""):
        _run_check(checks, check_id, ok, detail)

    def finish(archive_no="", manifest_sha256=""):
        return {
            "verdict": "passed" if checks and all(item["ok"] for item in checks) else "failed",
            "bundle": "nexus-archive-recovery-v1",
            "archive_no": archive_no,
            "manifest_sha256": manifest_sha256,
            "checks": checks,
            "statement": COMPLIANCE_STATEMENT,
        }

    try:
        package = ZipFile(io.BytesIO(data))
        names = set(package.namelist())
        corrupt = package.testzip()
    except Exception as error:  # noqa: BLE001 - corrupt input is a failed check
        check("bundle_zip", False, f"ZIP 解析失败：{type(error).__name__}")
        return finish()
    check("bundle_zip", corrupt is None, "ZIP 完整性")

    def read(name: str) -> bytes:
        if name not in names:
            raise KeyError(name)
        return package.read(name)

    try:
        manifest_file = json.loads(read("compliance_manifest.json").decode("utf-8"))
        if not isinstance(manifest_file, dict) or manifest_file.get("schema_version") != 1:
            raise ValueError("合规清单结构无效")
        file_hashes = manifest_file.get("files") or {}
        if not isinstance(file_hashes, dict):
            raise ValueError("合规清单文件哈希无效")
        listed_ok = set(names) == set(file_hashes) | {"compliance_manifest.json"}
        hashes_ok = all(
            name in names and digest(read(name)) == expected
            for name, expected in file_hashes.items()
        )
        check(
            "bundle_manifest",
            listed_ok and hashes_ok,
            "ZIP 内文件与合规清单哈希一致且无未列文件"
            if listed_ok and hashes_ok
            else "ZIP 文件与合规清单不一致",
        )
    except (KeyError, ValueError, TypeError, json.JSONDecodeError) as error:
        check("bundle_manifest", False, f"合规清单解析失败：{type(error).__name__}")
        return finish()

    archive_no = str(manifest_file.get("archive_no") or "")
    manifest_sha = str(manifest_file.get("manifest_sha256") or "")
    try:
        manifest_raw = read("archive_manifest.json")
        manifest = json.loads(manifest_raw.decode("utf-8"))
        if not isinstance(manifest, dict):
            raise ValueError("归档清单结构无效")
        identity_ok = (
            digest(manifest_raw) == manifest_sha
            and manifest.get("archive_id") == manifest_file.get("archive_id")
            and manifest.get("archive_no") == archive_no
            and manifest.get("items_sha256") == manifest_file.get("items_sha256")
            and manifest.get("book_id") == manifest_file.get("book_id")
            and manifest.get("period") == manifest_file.get("period")
            and manifest.get("version") == manifest_file.get("version")
        )
        check("archive_manifest", identity_ok, "归档清单摘要与身份一致")
    except (KeyError, ValueError, TypeError, json.JSONDecodeError) as error:
        check("archive_manifest", False, f"归档清单解析失败：{type(error).__name__}")
        return finish(archive_no, manifest_sha)

    try:
        items_raw = read("items.json")
        items = json.loads(items_raw.decode("utf-8"))
        if not isinstance(items, list):
            raise ValueError("条目清单不是数组")
        if digest(items_raw) != manifest.get("items_sha256") or len(items) != (
            int(manifest.get("item_count") or 0) + int(manifest.get("missing_count") or 0)
        ):
            raise ValueError("条目数或摘要有误")
        captured = sum(1 for item in items if item.get("state") == "captured")
        if captured != int(manifest.get("item_count") or 0):
            raise ValueError("已归集条目数有误")
        check("archive_items", True, f"条目 {len(items)} 条，摘要一致")
    except (KeyError, ValueError, TypeError, json.JSONDecodeError) as error:
        check("archive_items", False, f"归档条目校验失败：{error}")
        items = []

    try:
        compliance = json.loads(read("compliance.json").decode("utf-8"))
        if not isinstance(compliance, dict):
            raise ValueError("合规记录结构无效")
        conversions = compliance.get("conversions") or []
        signatures = compliance.get("signatures") or []
        timestamps = compliance.get("timestamps") or []
        if not all(isinstance(group, list) for group in (conversions, signatures, timestamps)):
            raise ValueError("合规记录分组无效")
        conversion_map = {item["id"]: item for item in conversions}
    except (KeyError, ValueError, TypeError, json.JSONDecodeError) as error:
        check("compliance_records", False, f"合规记录解析失败：{error}")
        return finish(archive_no, manifest_sha)
    check("compliance_records", True, "合规记录可解析")

    for conversion in conversions:
        conversion_id = str(conversion.get("id") or "")
        fmt = conversion.get("format") or ""
        extension = FORMAT_EXTENSIONS.get(fmt)
        artifact_name = f"artifacts/{conversion_id}.{extension}" if extension else ""
        try:
            if not extension or artifact_name not in names:
                raise KeyError("缺少转换产物")
            artifact = read(artifact_name)
            sha_ok = digest(artifact) == conversion.get("output_sha256")
            structure_ok = False
            detail = ""
            if sha_ok:
                validation = formats.validate_format(fmt, artifact)
                structure_ok = bool(validation.get("valid"))
                detail = f"{validation.get('validator')} valid={structure_ok}"
            check(
                f"conversion:{conversion_id}:artifact",
                sha_ok and structure_ok,
                detail if sha_ok else "转换产物摘要与记录不一致",
            )
        except (KeyError, ValueError) as error:
            check(f"conversion:{conversion_id}:artifact", False, f"转换产物校验失败：{error}")

    signer_anchors = _load_anchor_pem(signer_anchors_pem)
    tsa_anchors = _load_anchor_pem(tsa_anchors_pem)
    if signatures:
        check(
            "signer_anchors",
            bool(signer_anchors),
            "已提供签名信任锚" if signer_anchors else "未提供有效的签名信任锚 PEM",
        )
    if timestamps:
        check(
            "tsa_anchors",
            bool(tsa_anchors),
            "已提供 TSA 信任锚" if tsa_anchors else "未提供有效的 TSA 信任锚 PEM",
        )

    for record in signatures:
        record_id = str(record.get("id") or "")
        target_type = record.get("target_type") or ""
        target_id = str(record.get("target_id") or "")
        target_sha = _bundle_signature_target(
            target_type, target_id, manifest, conversion_map, manifest_sha
        )
        try:
            expected_payload = _archive_signature_payload(
                archive_id=str(manifest.get("archive_id") or ""),
                archive_no=str(manifest.get("archive_no") or ""),
                manifest_sha256=manifest_sha,
                target_type=target_type,
                target_id=target_id,
                target_sha256=str(record.get("target_sha256") or ""),
            )
            payload = str(record.get("payload") or "").encode("utf-8")
            target_ok = (
                target_sha is not None and target_sha == record.get("target_sha256")
            )
            check(
                f"signature:{record_id}:target",
                target_ok,
                "签名目标摘要与归档/转换产物一致"
                if target_ok
                else "签名目标不存在或摘要不一致",
            )
            check(
                f"signature:{record_id}:payload",
                payload == expected_payload
                and digest(payload) == record.get("payload_sha256"),
                "签名负载与归档元数据一致",
            )
            signature = base64.b64decode(
                str(record.get("signature_base64") or ""), validate=True
            )
            result, failures = _verify_evidence(
                chain_pem=str(record.get("certificate_chain_pem") or ""),
                algorithm=str(record.get("algorithm") or ""),
                payload=payload,
                signature=signature,
                anchors=signer_anchors,
                at=_parse_time(record.get("verified_at") or manifest.get("created_at")),
                purpose="signature",
            )
            check(
                f"signature:{record_id}:crypto",
                result["ok"],
                "证书链、信任锚与签名校验通过"
                if result["ok"]
                else f"校验失败项：{', '.join(failures)}",
            )
        except (ValueError, KeyError, TypeError, binascii.Error) as error:
            check(f"signature:{record_id}:crypto", False, f"签名验证异常：{type(error).__name__}")

    for record in timestamps:
        record_id = str(record.get("id") or "")
        target_type = record.get("target_type") or ""
        target_id = str(record.get("target_id") or "")
        target_sha = _bundle_signature_target(
            target_type, target_id, manifest, conversion_map, manifest_sha
        )
        try:
            target_ok = (
                target_sha is not None and target_sha == record.get("target_sha256")
            )
            imprint_ok = target_ok and record.get("message_imprint") == target_sha
            check(
                f"timestamp:{record_id}:target",
                target_ok and imprint_ok,
                "时间戳消息摘要与目标一致"
                if target_ok and imprint_ok
                else "时间戳目标不存在或消息摘要不一致",
            )
            token = record.get("token") or {}
            if not isinstance(token, dict):
                raise ValueError("时间戳令牌结构无效")
            token_payload = encode(token).encode("utf-8")
            check(
                f"timestamp:{record_id}:token",
                digest(token_payload) == record.get("token_sha256"),
                "时间戳令牌规范 JSON 摘要一致",
            )
            signature = base64.b64decode(
                str(record.get("signature_base64") or ""), validate=True
            )
            result, failures = _verify_evidence(
                chain_pem=str(record.get("certificate_chain_pem") or ""),
                algorithm=str(record.get("algorithm") or ""),
                payload=token_payload,
                signature=signature,
                anchors=tsa_anchors,
                at=_parse_time(token.get("gen_time") or record.get("gen_time")),
                purpose="timestamp",
            )
            check(
                f"timestamp:{record_id}:crypto",
                result["ok"],
                "TSA 证书链、信任锚与令牌签名校验通过"
                if result["ok"]
                else f"校验失败项：{', '.join(failures)}",
            )
        except (ValueError, KeyError, TypeError, binascii.Error) as error:
            check(f"timestamp:{record_id}:crypto", False, f"时间戳验证异常：{type(error).__name__}")

    return finish(archive_no, manifest_sha)


# -- service -----------------------------------------------------------------


class ArchiveComplianceService:
    def __init__(self, db):
        self.db = db
        self.access = AccessControl()
        self.archive = ArchiveService(db)

    def _company(self, actor, book_id, capability):
        with self.db.transaction(actor=actor) as conn:
            return self.access.book(conn, actor, book_id, capability)["company_id"]

    def _load_archive(self, conn, actor, book_id, archive_id, capability="read"):
        book = self.access.book(conn, actor, book_id, capability)
        row = conn.execute(
            "SELECT * FROM archive_packages WHERE id=? AND book_id=?",
            (archive_id, book_id),
        ).fetchone()
        if not row:
            raise AccountingError("归档记录不存在或无权访问", 404)
        self.archive._verified_manifest(row)
        items = self.archive._load_items(conn, row)
        return book, row, items

    # -- views ---------------------------------------------------------------

    @staticmethod
    def _conversion_view(row):
        validation = json.loads(row["validation_json"])
        return {
            "id": row["id"],
            "archive_id": row["archive_id"],
            "book_id": row["book_id"],
            "format": row["format"],
            "format_label": FORMAT_LABELS.get(row["format"], row["format"]),
            "source_manifest_sha256": row["source_manifest_sha256"],
            "output_sha256": row["output_sha256"],
            "output_size": row["output_size"],
            "validation": validation,
            "validation_status": "valid" if validation.get("valid") else "invalid",
            "pages": validation.get("pages"),
            "validator": validation.get("validator"),
            "generated_at": row["generated_at"],
            "idempotency_key": row["idempotency_key"],
            "created_at": row["created_at"],
            "created_by": row["created_by"],
        }

    @staticmethod
    def _signature_view(row):
        return {
            "id": row["id"],
            "archive_id": row["archive_id"],
            "target_type": row["target_type"],
            "target_label": TARGET_LABELS.get(row["target_type"], row["target_type"]),
            "target_id": row["target_id"],
            "target_sha256": row["target_sha256"],
            "algorithm": row["algorithm"],
            "signature_base64": base64.b64encode(row["signature_value"]).decode("ascii"),
            "certificate_chain_pem": row["certificate_chain_pem"],
            "payload": row["payload_json"],
            "payload_sha256": row["payload_sha256"],
            "signer_subject": row["signer_subject"],
            "signer_serial": row["signer_serial"],
            "cert_not_before": row["cert_not_before"],
            "cert_not_after": row["cert_not_after"],
            "verified_at": row["verified_at"],
            "verification": json.loads(row["verification_json"]),
            "idempotency_key": row["idempotency_key"],
            "created_at": row["created_at"],
            "created_by": row["created_by"],
        }

    @staticmethod
    def _timestamp_view(row):
        return {
            "id": row["id"],
            "archive_id": row["archive_id"],
            "target_type": row["target_type"],
            "target_label": TARGET_LABELS.get(row["target_type"], row["target_type"]),
            "target_id": row["target_id"],
            "target_sha256": row["target_sha256"],
            "token_format": row["token_format"],
            "message_imprint": row["message_imprint"],
            "tsa_serial": row["tsa_serial"],
            "gen_time": row["gen_time"],
            "algorithm": row["algorithm"],
            "signature_base64": base64.b64encode(row["signature_value"]).decode("ascii"),
            "certificate_chain_pem": row["certificate_chain_pem"],
            "token": json.loads(row["token_json"]),
            "token_sha256": row["token_sha256"],
            "tsa_certificate_pem": row["tsa_certificate_pem"],
            "tsa_subject": row["tsa_subject"],
            "verification": json.loads(row["verification_json"]),
            "idempotency_key": row["idempotency_key"],
            "created_at": row["created_at"],
            "created_by": row["created_by"],
        }

    @staticmethod
    def _run_view(row):
        return {
            "id": row["id"],
            "archive_id": row["archive_id"],
            "verdict": row["verdict"],
            "checks": json.loads(row["checks_json"]),
            "conversion_count": row["conversion_count"],
            "signature_count": row["signature_count"],
            "timestamp_count": row["timestamp_count"],
            "created_at": row["created_at"],
            "created_by": row["created_by"],
        }

    def _targets(self, row, conversions):
        targets = [
            {
                "target_type": "manifest",
                "target_id": row["id"],
                "target_sha256": row["manifest_sha256"],
                "label": f"归档清单 {row['archive_no']} v{row['version']}",
                "payload": self._payload(
                    row, "manifest", row["id"], row["manifest_sha256"]
                ).decode("utf-8"),
                "payload_sha256": digest(
                    self._payload(row, "manifest", row["id"], row["manifest_sha256"])
                ),
            }
        ]
        for conversion in conversions:
            payload = self._payload(
                row, "conversion", conversion["id"], conversion["output_sha256"]
            )
            targets.append(
                {
                    "target_type": "conversion",
                    "target_id": conversion["id"],
                    "target_sha256": conversion["output_sha256"],
                    "label": f"{FORMAT_LABELS.get(conversion['format'], conversion['format'])} {conversion['id'][:8]}",
                    "payload": payload.decode("utf-8"),
                    "payload_sha256": digest(payload),
                }
            )
        return targets

    @staticmethod
    def _payload(row, target_type, target_id, target_sha256) -> bytes:
        return _archive_signature_payload(
            archive_id=row["id"],
            archive_no=row["archive_no"],
            manifest_sha256=row["manifest_sha256"],
            target_type=target_type,
            target_id=target_id,
            target_sha256=target_sha256,
        )

    def list(self, actor, book_id, *, period=None):
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id)
            target = period or book["period"]
            if not PERIOD_PATTERN.match(target):
                raise AccountingError("期间格式应为 YYYY-MM", 400)
            rows = conn.execute(
                "SELECT * FROM archive_packages WHERE book_id=? AND period=? ORDER BY version DESC",
                (book_id, target),
            ).fetchall()
            archives = []
            max_version = rows[0]["version"] if rows else 0
            for row in rows:
                view = ArchiveService._view(row, max_version)
                counts = {
                    table: conn.execute(
                        f"SELECT COUNT(*) FROM {table} WHERE archive_id=?", (row["id"],)
                    ).fetchone()[0]
                    for table in (
                        "archive_conversions",
                        "archive_signatures",
                        "archive_timestamps",
                        "archive_verification_runs",
                    )
                }
                last = conn.execute(
                    "SELECT verdict, created_at FROM archive_verification_runs "
                    "WHERE archive_id=? ORDER BY created_at DESC, id DESC LIMIT 1",
                    (row["id"],),
                ).fetchone()
                view["compliance"] = {
                    "conversion_count": counts["archive_conversions"],
                    "signature_count": counts["archive_signatures"],
                    "timestamp_count": counts["archive_timestamps"],
                    "verification_count": counts["archive_verification_runs"],
                    "last_verdict": last["verdict"] if last else None,
                    "last_verified_at": last["created_at"] if last else None,
                }
                archives.append(view)
            return {
                "book": ArchiveService._book_view(book),
                "period": target,
                "permissions": book["permissions"],
                "archives": archives,
                "formats": [
                    {"format": fmt, "label": label}
                    for fmt, label in FORMAT_LABELS.items()
                ],
                "statement": COMPLIANCE_STATEMENT,
                "trust": trust_status(),
            }

    def detail(self, actor, book_id, archive_id):
        with self.db.transaction(actor=actor) as conn:
            book, row, _items = self._load_archive(conn, actor, book_id, archive_id)
            conversions = conn.execute(
                "SELECT * FROM archive_conversions WHERE archive_id=? AND book_id=? ORDER BY created_at, id",
                (archive_id, book_id),
            ).fetchall()
            signatures = conn.execute(
                "SELECT * FROM archive_signatures WHERE archive_id=? AND book_id=? ORDER BY created_at, id",
                (archive_id, book_id),
            ).fetchall()
            timestamps = conn.execute(
                "SELECT * FROM archive_timestamps WHERE archive_id=? AND book_id=? ORDER BY created_at, id",
                (archive_id, book_id),
            ).fetchall()
            runs = conn.execute(
                "SELECT * FROM archive_verification_runs WHERE archive_id=? AND book_id=? "
                "ORDER BY created_at DESC, id DESC LIMIT 20",
                (archive_id, book_id),
            ).fetchall()
            max_version = conn.execute(
                "SELECT MAX(version) FROM archive_packages WHERE book_id=? AND period=?",
                (book_id, row["period"]),
            ).fetchone()[0]
            archive_view = ArchiveService._view(row, max_version or row["version"])
            conversion_views = [self._conversion_view(item) for item in conversions]
            return {
                "archive": archive_view,
                "book": ArchiveService._book_view(book),
                "permissions": book["permissions"],
                "can_manage": bool(book["permissions"].get("export")),
                "conversions": conversion_views,
                "signatures": [self._signature_view(item) for item in signatures],
                "timestamps": [self._timestamp_view(item) for item in timestamps],
                "verification_runs": [self._run_view(item) for item in runs],
                "targets": self._targets(row, conversions),
                "trust": trust_status(),
                "statement": COMPLIANCE_STATEMENT,
                "archive_statement": ARCHIVE_STATEMENT,
                "limits": {
                    "pdfa_standard": "ISO 19005-1 PDF/A-1b（合成摘要页）",
                    "ofd_standard": "GB/T 33190-2016 OFD 1.0（合成摘要页）",
                    "validators": [
                        "nexus-pdfa-structural-v1",
                        "nexus-ofd-structural-v1",
                    ],
                    "external_verifier": "未接入 veraPDF / OFD 官方验证器",
                    "trust_anchor_source": "部署环境变量",
                    "revocation_check": "未实现 CRL/OCSP",
                    "timestamp_profile": "nexus-test-tsa-v1（非 RFC 3161 真实 TSA）",
                },
            }

    # -- conversion ----------------------------------------------------------

    def _render_info(self, conn, book, row):
        items = self.archive._load_items(conn, row)
        item_views = []
        for item in items:
            view = dict(item)
            view["category_label"] = CATEGORY_LABELS.get(
                view.get("category"), view.get("category", "")
            )
            view["state_label"] = STATE_LABELS.get(view.get("state"), view.get("state", ""))
            item_views.append(view)
        max_version = conn.execute(
            "SELECT MAX(version) FROM archive_packages WHERE book_id=? AND period=?",
            (book["id"], row["period"]),
        ).fetchone()[0]
        creator = conn.execute(
            "SELECT name FROM users WHERE id=?", (row["created_by"],)
        ).fetchone()
        return {
            "title": "电子会计凭证归档包",
            "archive_id": row["id"],
            "archive_no": row["archive_no"],
            "version": row["version"],
            "status_label": "当前版本"
            if row["version"] == (max_version or row["version"])
            else "历史版本（已被替代）",
            "book_name": book["name"],
            "company_name": book.get("company_name", ""),
            "period": row["period"],
            "manifest_sha256": row["manifest_sha256"],
            "items_sha256": row["items_sha256"],
            "basis_fingerprint": row["basis_fingerprint"],
            "source_package_version": row["source_package_version"],
            "source_manifest_sha256": row["source_manifest_sha256"],
            "item_count": row["item_count"],
            "missing_count": row["missing_count"],
            "created_by": row["created_by"],
            "created_by_name": creator["name"] if creator else row["created_by"],
            "created_at": row["created_at"],
            "reason": row["reason"],
            "generated_at": row["created_at"],
            "statement": ARCHIVE_STATEMENT,
            "compliance_statement": COMPLIANCE_STATEMENT,
            "items": item_views,
        }

    def convert(self, actor, book_id, archive_id, request):
        fingerprint = digest(encoded(request.model_dump()))
        company_id = self._company(actor, book_id, "export")
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            if not self.db.is_postgres:
                conn.create_function(
                    "archive_sha256",
                    1,
                    lambda value: digest(value) if isinstance(value, str) else None,
                    deterministic=True,
                )
            book = self.access.book(conn, actor, book_id, "export")
            if book["company_id"] != company_id:
                raise AccountingError("账套企业范围已变化，请重试", 409)
            row = conn.execute(
                "SELECT * FROM archive_packages WHERE id=? AND book_id=?",
                (archive_id, book_id),
            ).fetchone()
            if not row:
                raise AccountingError("归档记录不存在或无权访问", 404)
            existing = conn.execute(
                "SELECT * FROM archive_conversions WHERE book_id=? AND created_by=? "
                "AND idempotency_key=?",
                (book_id, actor.user_id, request.idempotency_key),
            ).fetchone()
            if existing:
                if existing["request_fingerprint"] != fingerprint:
                    raise AccountingError("幂等标识已用于不同的格式转换请求", 409)
                return self._conversion_view(existing)
            self.archive._verified_manifest(row)
            same_format = conn.execute(
                "SELECT * FROM archive_conversions WHERE archive_id=? AND format=?",
                (archive_id, request.format),
            ).fetchone()
            if same_format:
                if same_format["created_by"] == actor.user_id:
                    raise AccountingError("该归档已存在同格式转换产物", 409)
                # 同归档同格式只保留一份确定性转换产物；其他有导出权的成员
                # 直接复用已存证产物，不重复生成、不新增审计事件。
                return self._conversion_view(same_format)
            stamp = now()
            info = self._render_info(conn, book, row)
            info["generated_at"] = stamp
            try:
                if request.format == "pdfa-1b":
                    output = formats.build_pdfa(info)
                else:
                    output = formats.build_ofd(info)
                validation = formats.validate_format(request.format, output)
            except RuntimeError as error:
                raise AccountingError(str(error), 500) from error
            if not validation.get("valid"):
                failed = [
                    item["id"] for item in validation.get("checks", []) if not item["ok"]
                ]
                raise AccountingError(
                    f"生成的归档格式未通过结构校验：{', '.join(failed)}", 500
                )
            conversion_id = str(uuid4())
            output_sha256 = digest(output)
            conn.execute(
                "INSERT INTO archive_conversions("
                "id,archive_id,book_id,firm_id,company_id,format,source_manifest_sha256,"
                "output_sha256,output_size,output_bytes,validation_json,generated_at,"
                "idempotency_key,request_fingerprint,created_by,created_at"
                ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    conversion_id,
                    archive_id,
                    book_id,
                    book["firm_id"],
                    book["company_id"],
                    request.format,
                    row["manifest_sha256"],
                    output_sha256,
                    len(output),
                    output,
                    encode(validation),
                    stamp,
                    request.idempotency_key,
                    fingerprint,
                    actor.user_id,
                    stamp,
                ),
            )
            write_download_audit(
                conn,
                actor,
                action="archive.conversion.create",
                object_id=conversion_id,
                company_id=book["company_id"],
                book_id=book_id,
                details={
                    "kind": "archive_conversion",
                    "archive_id": archive_id,
                    "archive_no": row["archive_no"],
                    "version": row["version"],
                    "format": request.format,
                    "output_sha256": output_sha256,
                    "size_bytes": len(output),
                    "validator": validation.get("validator"),
                    "pages": validation.get("pages"),
                },
            )
            stored = conn.execute(
                "SELECT * FROM archive_conversions WHERE id=?", (conversion_id,)
            ).fetchone()
            return self._conversion_view(stored)

    # -- signatures ----------------------------------------------------------

    def _resolve_target(self, conn, row, target_type, target_id):
        if target_type == "manifest":
            if target_id != row["id"]:
                raise AccountingError("清单目标标识与归档不一致", 400)
            return row["manifest_sha256"]
        conversion = conn.execute(
            "SELECT * FROM archive_conversions WHERE id=? AND archive_id=? AND book_id=?",
            (target_id, row["id"], row["book_id"]),
        ).fetchone()
        if not conversion:
            raise AccountingError("转换产物不存在或不属于该归档", 404)
        return conversion["output_sha256"]

    def attach_signature(self, actor, book_id, archive_id, request):
        fingerprint = digest(encoded(request.model_dump()))
        company_id = self._company(actor, book_id, "export")
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, book_id, "export")
            if book["company_id"] != company_id:
                raise AccountingError("账套企业范围已变化，请重试", 409)
            row = conn.execute(
                "SELECT * FROM archive_packages WHERE id=? AND book_id=?",
                (archive_id, book_id),
            ).fetchone()
            if not row:
                raise AccountingError("归档记录不存在或无权访问", 404)
            existing = conn.execute(
                "SELECT * FROM archive_signatures WHERE book_id=? AND created_by=? "
                "AND idempotency_key=?",
                (book_id, actor.user_id, request.idempotency_key),
            ).fetchone()
            if existing:
                if existing["request_fingerprint"] != fingerprint:
                    raise AccountingError("幂等标识已用于不同的签章请求", 409)
                return self._signature_view(existing)
            self.archive._verified_manifest(row)
            self.archive._load_items(conn, row)
            target_sha256 = self._resolve_target(
                conn, row, request.target_type, request.target_id
            )
            anchors = trust_anchors("signer")
            if not anchors:
                raise AccountingError(
                    "未配置签名信任锚；请通过部署环境变量配置测试或生产 CA 根证书", 409
                )
            try:
                signature_bytes = base64.b64decode(
                    request.signature_base64, validate=True
                )
            except (binascii.Error, ValueError) as error:
                raise AccountingError("签名值不是有效的 Base64", 400) from error
            if not signature_bytes or len(signature_bytes) > MAX_SIGNATURE_BYTES:
                raise AccountingError("签名值长度无效", 400)
            try:
                certificates = parse_certificate_chain(request.certificate_chain_pem)
            except ValueError as error:
                raise AccountingError(f"证书链无效：{error}", 400) from error
            payload = self._payload(
                row, request.target_type, request.target_id, target_sha256
            )
            verified_at = now()
            result, failures = _verify_evidence(
                chain_pem=request.certificate_chain_pem,
                algorithm=request.algorithm,
                payload=payload,
                signature=signature_bytes,
                anchors=anchors,
                at=_parse_time(verified_at),
                purpose="signature",
            )
            if not result["ok"]:
                raise AccountingError(
                    f"签名验证失败：{', '.join(failures)}", 400
                )
            leaf = certificates[0]
            signature_id = str(uuid4())
            conn.execute(
                "INSERT INTO archive_signatures("
                "id,archive_id,book_id,firm_id,company_id,target_type,target_id,target_sha256,"
                "payload_json,payload_sha256,algorithm,signature_value,certificate_chain_pem,"
                "signer_subject,signer_serial,cert_not_before,cert_not_after,verified_at,"
                "verification_json,idempotency_key,request_fingerprint,created_by,created_at"
                ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    signature_id,
                    archive_id,
                    book_id,
                    book["firm_id"],
                    book["company_id"],
                    request.target_type,
                    request.target_id,
                    target_sha256,
                    payload.decode("utf-8"),
                    digest(payload),
                    request.algorithm,
                    signature_bytes,
                    request.certificate_chain_pem.strip(),
                    leaf.subject.rfc4514_string(),
                    format(leaf.serial_number, "x"),
                    leaf.not_valid_before_utc.isoformat(),
                    leaf.not_valid_after_utc.isoformat(),
                    verified_at,
                    encode(result),
                    request.idempotency_key,
                    fingerprint,
                    actor.user_id,
                    verified_at,
                ),
            )
            write_download_audit(
                conn,
                actor,
                action="archive.signature.attach",
                object_id=signature_id,
                company_id=book["company_id"],
                book_id=book_id,
                details={
                    "kind": "archive_signature",
                    "archive_id": archive_id,
                    "target_type": request.target_type,
                    "target_id": request.target_id,
                    "target_sha256": target_sha256,
                    "algorithm": request.algorithm,
                    "signer_subject": leaf.subject.rfc4514_string(),
                    "signer_serial": format(leaf.serial_number, "x"),
                },
            )
            stored = conn.execute(
                "SELECT * FROM archive_signatures WHERE id=?", (signature_id,)
            ).fetchone()
            return self._signature_view(stored)

    def attach_timestamp(self, actor, book_id, archive_id, request):
        fingerprint = digest(encoded(request.model_dump()))
        company_id = self._company(actor, book_id, "export")
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, book_id, "export")
            if book["company_id"] != company_id:
                raise AccountingError("账套企业范围已变化，请重试", 409)
            row = conn.execute(
                "SELECT * FROM archive_packages WHERE id=? AND book_id=?",
                (archive_id, book_id),
            ).fetchone()
            if not row:
                raise AccountingError("归档记录不存在或无权访问", 404)
            existing = conn.execute(
                "SELECT * FROM archive_timestamps WHERE book_id=? AND created_by=? "
                "AND idempotency_key=?",
                (book_id, actor.user_id, request.idempotency_key),
            ).fetchone()
            if existing:
                if existing["request_fingerprint"] != fingerprint:
                    raise AccountingError("幂等标识已用于不同的时间戳请求", 409)
                return self._timestamp_view(existing)
            self.archive._verified_manifest(row)
            self.archive._load_items(conn, row)
            target_sha256 = self._resolve_target(
                conn, row, request.target_type, request.target_id
            )
            anchors = trust_anchors("tsa")
            if not anchors:
                raise AccountingError(
                    "未配置 TSA 信任锚；请通过部署环境变量配置测试或生产 TSA 根证书", 409
                )
            token = request.token
            if token.version != TSA_TOKEN_VERSION:
                raise AccountingError("不支持的时间戳令牌版本", 400)
            if token.message_imprint != target_sha256:
                raise AccountingError("时间戳消息摘要与目标不一致", 400)
            try:
                gen_time = _parse_time(token.gen_time)
            except ValueError as error:
                raise AccountingError("时间戳生成时间格式无效", 400) from error
            if gen_time > _parse_time(now()) + FUTURE_SKEW:
                raise AccountingError("时间戳生成时间超出允许范围", 400)
            try:
                signature_bytes = base64.b64decode(
                    token.signature_base64, validate=True
                )
            except (binascii.Error, ValueError) as error:
                raise AccountingError("时间戳签名值不是有效的 Base64", 400) from error
            if not signature_bytes or len(signature_bytes) > MAX_SIGNATURE_BYTES:
                raise AccountingError("时间戳签名值长度无效", 400)
            try:
                certificates = parse_certificate_chain(token.certificate_chain_pem)
            except ValueError as error:
                raise AccountingError(f"时间戳证书链无效：{error}", 400) from error
            tst_info = token.model_dump(
                exclude={"algorithm", "signature_base64", "certificate_chain_pem"}
            )
            tst_info_json = encode(tst_info)
            token_payload = tst_info_json.encode("utf-8")
            result, failures = _verify_evidence(
                chain_pem=token.certificate_chain_pem,
                algorithm=token.algorithm,
                payload=token_payload,
                signature=signature_bytes,
                anchors=anchors,
                at=gen_time,
                purpose="timestamp",
            )
            if not result["ok"]:
                raise AccountingError(
                    f"时间戳验证失败：{', '.join(failures)}", 400
                )
            leaf = certificates[0]
            timestamp_id = str(uuid4())
            created_at = now()
            conn.execute(
                "INSERT INTO archive_timestamps("
                "id,archive_id,book_id,firm_id,company_id,target_type,target_id,target_sha256,"
                "token_format,message_imprint,tsa_serial,gen_time,token_json,token_sha256,"
                "algorithm,signature_value,certificate_chain_pem,tsa_certificate_pem,tsa_subject,"
                "verification_json,idempotency_key,request_fingerprint,created_by,created_at"
                ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    timestamp_id,
                    archive_id,
                    book_id,
                    book["firm_id"],
                    book["company_id"],
                    request.target_type,
                    request.target_id,
                    target_sha256,
                    token.version,
                    token.message_imprint,
                    token.serial_number,
                    token.gen_time,
                    tst_info_json,
                    digest(token_payload),
                    token.algorithm,
                    signature_bytes,
                    token.certificate_chain_pem.strip(),
                    leaf.public_bytes(serialization.Encoding.PEM).decode("ascii"),
                    leaf.subject.rfc4514_string(),
                    encode(result),
                    request.idempotency_key,
                    fingerprint,
                    actor.user_id,
                    created_at,
                ),
            )
            write_download_audit(
                conn,
                actor,
                action="archive.timestamp.attach",
                object_id=timestamp_id,
                company_id=book["company_id"],
                book_id=book_id,
                details={
                    "kind": "archive_timestamp",
                    "archive_id": archive_id,
                    "target_type": request.target_type,
                    "target_id": request.target_id,
                    "target_sha256": target_sha256,
                    "message_imprint": token.message_imprint,
                    "tsa_serial": token.serial_number,
                    "gen_time": token.gen_time,
                    "tsa_subject": leaf.subject.rfc4514_string(),
                },
            )
            stored = conn.execute(
                "SELECT * FROM archive_timestamps WHERE id=?", (timestamp_id,)
            ).fetchone()
            return self._timestamp_view(stored)

    # -- verification --------------------------------------------------------

    def verify(self, actor, book_id, archive_id):
        company_id = self._company(actor, book_id, "export")
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, book_id, "export")
            if book["company_id"] != company_id:
                raise AccountingError("账套企业范围已变化，请重试", 409)
            row = conn.execute(
                "SELECT * FROM archive_packages WHERE id=? AND book_id=?",
                (archive_id, book_id),
            ).fetchone()
            if not row:
                raise AccountingError("归档记录不存在或无权访问", 404)
            checks: list[dict] = []
            self.archive._verified_manifest(row)
            self.archive._load_items(conn, row)
            _run_check(checks, "archive_manifest", True, "归档清单摘要与冻结记录一致")
            _run_check(checks, "archive_items", True, "归档条目摘要与数量一致")

            conversions = conn.execute(
                "SELECT * FROM archive_conversions WHERE archive_id=? AND book_id=? ORDER BY created_at, id",
                (archive_id, book_id),
            ).fetchall()
            signatures = conn.execute(
                "SELECT * FROM archive_signatures WHERE archive_id=? AND book_id=? ORDER BY created_at, id",
                (archive_id, book_id),
            ).fetchall()
            timestamps = conn.execute(
                "SELECT * FROM archive_timestamps WHERE archive_id=? AND book_id=? ORDER BY created_at, id",
                (archive_id, book_id),
            ).fetchall()
            conversion_map = {item["id"]: item for item in conversions}
            for conversion in conversions:
                data = bytes(conversion["output_bytes"])
                sha_ok = digest(data) == conversion["output_sha256"]
                structure_ok = False
                if sha_ok:
                    validation = formats.validate_format(conversion["format"], data)
                    structure_ok = bool(validation.get("valid"))
                    stored = json.loads(conversion["validation_json"])
                    structure_ok = structure_ok and bool(stored.get("valid"))
                _run_check(
                    checks,
                    f"conversion:{conversion['id']}:artifact",
                    sha_ok and structure_ok,
                    "转换产物摘要与结构校验通过"
                    if sha_ok and structure_ok
                    else (
                        "转换产物摘要不一致"
                        if not sha_ok
                        else "转换产物结构校验失败"
                    ),
                )

            try:
                signer_anchors = trust_anchors("signer")
            except AccountingError as error:
                signer_anchors = []
                _run_check(checks, "signer_anchors", False, error.detail)
            if signer_anchors:
                _run_check(checks, "signer_anchors", True, "已配置签名信任锚")
            if signatures and not signer_anchors:
                if not any(item["id"] == "signer_anchors" for item in checks):
                    _run_check(checks, "signer_anchors", False, "未配置签名信任锚")
            for record in signatures:
                target_sha = (
                    row["manifest_sha256"]
                    if record["target_type"] == "manifest"
                    else (
                        conversion_map[record["target_id"]]["output_sha256"]
                        if record["target_id"] in conversion_map
                        else None
                    )
                )
                target_ok = (
                    target_sha is not None and target_sha == record["target_sha256"]
                )
                _run_check(
                    checks,
                    f"signature:{record['id']}:target",
                    target_ok,
                    "签名目标摘要一致"
                    if target_ok
                    else "签名目标不存在或摘要不一致",
                )
                expected_payload = self._payload(
                    row, record["target_type"], record["target_id"], record["target_sha256"]
                )
                payload = record["payload_json"].encode("utf-8")
                _run_check(
                    checks,
                    f"signature:{record['id']}:payload",
                    payload == expected_payload
                    and digest(payload) == record["payload_sha256"],
                    "签名负载与归档元数据一致",
                )
                try:
                    signature_bytes = bytes(record["signature_value"])
                except TypeError:
                    signature_bytes = b""
                result, failures = _verify_evidence(
                    chain_pem=record["certificate_chain_pem"],
                    algorithm=record["algorithm"],
                    payload=payload,
                    signature=signature_bytes,
                    anchors=signer_anchors,
                    at=_parse_time(record["verified_at"]),
                    purpose="signature",
                )
                _run_check(
                    checks,
                    f"signature:{record['id']}:crypto",
                    result["ok"],
                    "证书链、信任锚与签名校验通过"
                    if result["ok"]
                    else f"校验失败项：{', '.join(failures)}",
                )

            try:
                tsa_anchors = trust_anchors("tsa")
            except AccountingError as error:
                tsa_anchors = []
                _run_check(checks, "tsa_anchors", False, error.detail)
            if tsa_anchors:
                _run_check(checks, "tsa_anchors", True, "已配置 TSA 信任锚")
            if timestamps and not tsa_anchors:
                if not any(item["id"] == "tsa_anchors" for item in checks):
                    _run_check(checks, "tsa_anchors", False, "未配置 TSA 信任锚")
            for record in timestamps:
                target_sha = (
                    row["manifest_sha256"]
                    if record["target_type"] == "manifest"
                    else (
                        conversion_map[record["target_id"]]["output_sha256"]
                        if record["target_id"] in conversion_map
                        else None
                    )
                )
                target_ok = (
                    target_sha is not None
                    and target_sha == record["target_sha256"]
                    and target_sha == record["message_imprint"]
                )
                _run_check(
                    checks,
                    f"timestamp:{record['id']}:target",
                    target_ok,
                    "时间戳目标与消息摘要一致"
                    if target_ok
                    else "时间戳目标不存在或消息摘要不一致",
                )
                token_payload = record["token_json"].encode("utf-8")
                _run_check(
                    checks,
                    f"timestamp:{record['id']}:token",
                    digest(token_payload) == record["token_sha256"],
                    "时间戳令牌规范 JSON 摘要一致",
                )
                try:
                    signature_bytes = bytes(record["signature_value"])
                except TypeError:
                    signature_bytes = b""
                result, failures = _verify_evidence(
                    chain_pem=record["certificate_chain_pem"],
                    algorithm=record["algorithm"],
                    payload=token_payload,
                    signature=signature_bytes,
                    anchors=tsa_anchors,
                    at=_parse_time(record["gen_time"]),
                    purpose="timestamp",
                )
                _run_check(
                    checks,
                    f"timestamp:{record['id']}:crypto",
                    result["ok"],
                    "TSA 证书链、信任锚与令牌签名校验通过"
                    if result["ok"]
                    else f"校验失败项：{', '.join(failures)}",
                )

            verdict = "passed" if all(item["ok"] for item in checks) else "failed"
            run_id = str(uuid4())
            stamp = now()
            conn.execute(
                "INSERT INTO archive_verification_runs("
                "id,archive_id,book_id,firm_id,company_id,verdict,checks_json,"
                "conversion_count,signature_count,timestamp_count,created_by,created_at"
                ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    run_id,
                    archive_id,
                    book_id,
                    book["firm_id"],
                    book["company_id"],
                    verdict,
                    encode(checks),
                    len(conversions),
                    len(signatures),
                    len(timestamps),
                    actor.user_id,
                    stamp,
                ),
            )
            write_download_audit(
                conn,
                actor,
                action="archive.verify",
                object_id=archive_id,
                company_id=book["company_id"],
                book_id=book_id,
                details={
                    "kind": "archive_verification",
                    "run_id": run_id,
                    "archive_no": row["archive_no"],
                    "version": row["version"],
                    "verdict": verdict,
                    "checks": len(checks),
                    "failed": [item["id"] for item in checks if not item["ok"]],
                },
            )
            run_row = conn.execute(
                "SELECT * FROM archive_verification_runs WHERE id=?", (run_id,)
            ).fetchone()
            return {
                "run": self._run_view(run_row),
                "verdict": verdict,
                "checks": checks,
                "counts": {
                    "conversions": len(conversions),
                    "signatures": len(signatures),
                    "timestamps": len(timestamps),
                },
                "trust": trust_status(),
                "statement": COMPLIANCE_STATEMENT,
            }

    # -- artifact download ---------------------------------------------------

    def download_artifact(self, actor, book_id, archive_id, conversion_id):
        company_id = self._company(actor, book_id, "export")
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, book_id, "export")
            if book["company_id"] != company_id:
                raise AccountingError("账套企业范围已变化，请重试", 409)
            conversion = conn.execute(
                "SELECT * FROM archive_conversions WHERE id=? AND archive_id=? AND book_id=?",
                (conversion_id, archive_id, book_id),
            ).fetchone()
            if not conversion:
                raise AccountingError("转换产物不存在或无权访问", 404)
            data = bytes(conversion["output_bytes"])
            if digest(data) != conversion["output_sha256"]:
                raise AccountingError("转换产物完整性校验失败", 409)
            validation = formats.validate_format(conversion["format"], data)
            if not validation.get("valid"):
                raise AccountingError("转换产物结构校验失败", 409)
            write_download_audit(
                conn,
                actor,
                action="archive.artifact.download",
                object_id=conversion_id,
                company_id=book["company_id"],
                book_id=book_id,
                details={
                    "kind": "archive_conversion",
                    "archive_id": archive_id,
                    "format": conversion["format"],
                    "sha256": conversion["output_sha256"],
                    "size_bytes": len(data),
                },
            )
        fmt = conversion["format"]
        return {
            "content": data,
            "media_type": FORMAT_MEDIA_TYPES.get(fmt, "application/octet-stream"),
            "filename": f"voucher-archive-{conversion_id[:8]}.{FORMAT_EXTENSIONS.get(fmt, 'bin')}",
        }

    # -- recovery bundle -----------------------------------------------------

    def export_recovery(self, actor, book_id, archive_id):
        company_id = self._company(actor, book_id, "export")
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, book_id, "export")
            if book["company_id"] != company_id:
                raise AccountingError("账套企业范围已变化，请重试", 409)
            row = conn.execute(
                "SELECT * FROM archive_packages WHERE id=? AND book_id=?",
                (archive_id, book_id),
            ).fetchone()
            if not row:
                raise AccountingError("归档记录不存在或无权访问", 404)
            self.archive._verified_manifest(row)
            items = self.archive._load_items(conn, row)
            conversions = conn.execute(
                "SELECT * FROM archive_conversions WHERE archive_id=? AND book_id=? ORDER BY created_at, id",
                (archive_id, book_id),
            ).fetchall()
            signatures = conn.execute(
                "SELECT * FROM archive_signatures WHERE archive_id=? AND book_id=? ORDER BY created_at, id",
                (archive_id, book_id),
            ).fetchall()
            timestamps = conn.execute(
                "SELECT * FROM archive_timestamps WHERE archive_id=? AND book_id=? ORDER BY created_at, id",
                (archive_id, book_id),
            ).fetchall()
            stamp = now()
            files: dict[str, bytes] = {}
            files["archive_manifest.json"] = row["manifest_json"].encode("utf-8")
            files["items.json"] = encode(
                [self.archive._canonical(item) for item in items]
            ).encode("utf-8")
            conversion_records = []
            for conversion in conversions:
                fmt = conversion["format"]
                extension = FORMAT_EXTENSIONS.get(fmt, "bin")
                artifact_name = f"artifacts/{conversion['id']}.{extension}"
                artifact = bytes(conversion["output_bytes"])
                files[artifact_name] = artifact
                record = self._conversion_view(conversion)
                record["artifact"] = artifact_name
                conversion_records.append(record)
            compliance = {
                "schema_version": 1,
                "archive_id": row["id"],
                "archive_no": row["archive_no"],
                "book_id": row["book_id"],
                "company_id": row["company_id"],
                "period": row["period"],
                "version": row["version"],
                "manifest_sha256": row["manifest_sha256"],
                "items_sha256": row["items_sha256"],
                "statement": COMPLIANCE_STATEMENT,
                "archive_statement": ARCHIVE_STATEMENT,
                "conversions": conversion_records,
                "signatures": [
                    self._signature_view(record) for record in signatures
                ],
                "timestamps": [self._timestamp_view(record) for record in timestamps],
            }
            files["compliance.json"] = encode(compliance).encode("utf-8")
            manifest_file = {
                "schema_version": 1,
                "bundle": "nexus-archive-recovery-v1",
                "archive_id": row["id"],
                "archive_no": row["archive_no"],
                "book_id": row["book_id"],
                "company_id": row["company_id"],
                "period": row["period"],
                "version": row["version"],
                "manifest_sha256": row["manifest_sha256"],
                "items_sha256": row["items_sha256"],
                "generated_at": stamp,
                "exported_by": actor.user_id,
                "files": {
                    name: digest(content) for name, content in sorted(files.items())
                },
            }
            files["compliance_manifest.json"] = encode(manifest_file).encode("utf-8")
            buffer = io.BytesIO()
            with ZipFile(buffer, "w", compression=ZIP_STORED) as package:
                for name in sorted(files):
                    entry = ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                    entry.compress_type = ZIP_STORED
                    entry.external_attr = 0o600 << 16
                    package.writestr(entry, files[name])
            content = buffer.getvalue()
            write_download_audit(
                conn,
                actor,
                action="archive.recovery.export",
                object_id=archive_id,
                company_id=book["company_id"],
                book_id=book_id,
                details={
                    "kind": "archive_recovery_bundle",
                    "archive_no": row["archive_no"],
                    "version": row["version"],
                    "sha256": digest(content),
                    "size_bytes": len(content),
                    "conversion_count": len(conversions),
                    "signature_count": len(signatures),
                    "timestamp_count": len(timestamps),
                },
            )
        return {
            "content": content,
            "filename": f"archive-recovery-{row['archive_no']}.zip",
            "media_type": "application/zip",
            "bundle_sha256": digest(content),
        }
