"""H3 验收测试专用 PKI/TSA 工具。

只在测试进程内存里生成一次性测试根证书、叶证书、签名值与时间戳令牌；
不读取、不写入任何生产证书或私钥，不用于生产环境。
"""

from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from app.delivery.service import encode

RSA_ALGORITHM = "rsa-pss-sha256"
EC_ALGORITHM = "ecdsa-p256-sha256"


def _pem(certificate) -> str:
    return certificate.public_bytes(serialization.Encoding.PEM).decode("ascii")


def _name(common_name: str) -> x509.Name:
    return x509.Name(
        [
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Nexus H3 Test PKI"),
            x509.NameAttribute(NameOID.COMMON_NAME, common_name),
        ]
    )


def _key_usage(**overrides) -> x509.KeyUsage:
    flags = {
        "digital_signature": False,
        "content_commitment": False,
        "key_encipherment": False,
        "data_encipherment": False,
        "key_agreement": False,
        "key_cert_sign": False,
        "crl_sign": False,
        "encipher_only": False,
        "decipher_only": False,
    }
    flags.update(overrides)
    return x509.KeyUsage(**flags)


class Authority:
    """一次性测试根 CA。"""

    def __init__(self, common_name: str, key):
        self.key = key
        self.name = _name(common_name)
        now = datetime.now(timezone.utc)
        self.cert = (
            x509.CertificateBuilder()
            .subject_name(self.name)
            .issuer_name(self.name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=1))
            .not_valid_after(now + timedelta(days=730))
            .add_extension(
                x509.BasicConstraints(ca=True, path_length=None), critical=True
            )
            .add_extension(
                _key_usage(digital_signature=True, key_cert_sign=True, crl_sign=True),
                critical=True,
            )
            .add_extension(
                x509.SubjectKeyIdentifier.from_public_key(key.public_key()),
                critical=False,
            )
            .sign(key, hashes.SHA256())
        )

    @property
    def pem(self) -> str:
        return _pem(self.cert)

    def issue(self, common_name: str, *, key, extended_usage, critical: bool = True):
        now = datetime.now(timezone.utc)
        return (
            x509.CertificateBuilder()
            .subject_name(_name(common_name))
            .issuer_name(self.name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=1))
            .not_valid_after(now + timedelta(days=365))
            .add_extension(
                x509.BasicConstraints(ca=False, path_length=None), critical=True
            )
            .add_extension(
                _key_usage(digital_signature=True, content_commitment=True),
                critical=True,
            )
            .add_extension(
                x509.ExtendedKeyUsage([extended_usage]), critical=critical
            )
            .add_extension(
                x509.SubjectKeyIdentifier.from_public_key(key.public_key()),
                critical=False,
            )
            .add_extension(
                x509.AuthorityKeyIdentifier.from_issuer_public_key(
                    self.key.public_key()
                ),
                critical=False,
            )
            .sign(self.key, hashes.SHA256())
        )


def sign_bytes(key, algorithm: str, message: bytes) -> str:
    if algorithm == RSA_ALGORITHM:
        signature = key.sign(
            message,
            padding.PSS(
                mgf=padding.MGF1(hashes.SHA256()),
                salt_length=hashes.SHA256().digest_size,
            ),
            hashes.SHA256(),
        )
    elif algorithm == EC_ALGORITHM:
        signature = key.sign(message, ec.ECDSA(hashes.SHA256()))
    else:
        raise ValueError(f"unsupported test algorithm: {algorithm}")
    return base64.b64encode(signature).decode("ascii")


class TestPKI:
    """测试签名者、测试 TSA 与一条不受信任的旁路签发者。"""

    __test__ = False

    def __init__(self) -> None:
        self.signer_root = Authority(
            "Nexus H3 Test Signer Root",
            rsa.generate_private_key(public_exponent=65537, key_size=2048),
        )
        self.signer_rsa_key = rsa.generate_private_key(
            public_exponent=65537, key_size=2048
        )
        self.signer_rsa_cert = self.signer_root.issue(
            "Nexus H3 Test Signer RSA",
            key=self.signer_rsa_key,
            extended_usage=ExtendedKeyUsageOID.CODE_SIGNING,
        )
        self.signer_ec_key = ec.generate_private_key(ec.SECP256R1())
        self.signer_ec_cert = self.signer_root.issue(
            "Nexus H3 Test Signer EC",
            key=self.signer_ec_key,
            extended_usage=ExtendedKeyUsageOID.EMAIL_PROTECTION,
            critical=False,
        )
        self.tsa_root = Authority(
            "Nexus H3 Test TSA Root",
            rsa.generate_private_key(public_exponent=65537, key_size=2048),
        )
        self.tsa_rsa_key = rsa.generate_private_key(
            public_exponent=65537, key_size=2048
        )
        self.tsa_rsa_cert = self.tsa_root.issue(
            "Nexus H3 Test TSA RSA",
            key=self.tsa_rsa_key,
            extended_usage=ExtendedKeyUsageOID.TIME_STAMPING,
        )
        self.tsa_ec_key = ec.generate_private_key(ec.SECP256R1())
        self.tsa_ec_cert = self.tsa_root.issue(
            "Nexus H3 Test TSA EC",
            key=self.tsa_ec_key,
            extended_usage=ExtendedKeyUsageOID.TIME_STAMPING,
        )
        self.rogue_root = Authority(
            "Nexus H3 Rogue Root",
            rsa.generate_private_key(public_exponent=65537, key_size=2048),
        )
        self.rogue_key = rsa.generate_private_key(
            public_exponent=65537, key_size=2048
        )
        self.rogue_cert = self.rogue_root.issue(
            "Nexus H3 Rogue Signer",
            key=self.rogue_key,
            extended_usage=ExtendedKeyUsageOID.CODE_SIGNING,
        )

    @property
    def signer_anchors_pem(self) -> str:
        return self.signer_root.pem

    @property
    def tsa_anchors_pem(self) -> str:
        return self.tsa_root.pem

    @staticmethod
    def chain(leaf, root) -> str:
        return _pem(leaf) + "\n" + _pem(root)

    def rsa_signer(self) -> tuple[object, str]:
        return self.signer_rsa_key, self.chain(self.signer_rsa_cert, self.signer_root.cert)

    def ec_signer(self) -> tuple[object, str]:
        return self.signer_ec_key, self.chain(self.signer_ec_cert, self.signer_root.cert)

    def rogue_signer(self) -> tuple[object, str]:
        return self.rogue_key, self.chain(self.rogue_cert, self.rogue_root.cert)

    def rsa_tsa(self) -> tuple[object, str]:
        return self.tsa_rsa_key, self.chain(self.tsa_rsa_cert, self.tsa_root.cert)

    def ec_tsa(self) -> tuple[object, str]:
        return self.tsa_ec_key, self.chain(self.tsa_ec_cert, self.tsa_root.cert)


def make_token(
    *,
    key,
    certificate_chain_pem: str,
    algorithm: str,
    message_imprint: str,
    serial_number: str = "0f1e2d3c4b5a",
    gen_time: str | None = None,
    policy_oid: str = "1.3.6.1.4.1.99999.1.1",
    version: str = "nexus-test-tsa-v1",
) -> dict:
    """构造与 compliance 服务 tokent_info 规范 JSON 绑定的测试时间戳令牌。"""
    stamp = gen_time or (
        datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )
    tst_info = {
        "version": version,
        "policy_oid": policy_oid,
        "hash_algorithm": "sha256",
        "message_imprint": message_imprint,
        "serial_number": serial_number,
        "gen_time": stamp,
    }
    payload = encode(tst_info).encode("utf-8")
    return {
        **tst_info,
        "algorithm": algorithm,
        "signature_base64": sign_bytes(key, algorithm, payload),
        "certificate_chain_pem": certificate_chain_pem,
    }
