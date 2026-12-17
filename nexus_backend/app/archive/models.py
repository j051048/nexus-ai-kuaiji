"""Commands for the append-only voucher archive center and H3 compliance."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints

Identifier = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=1000)]
SHA256 = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
TargetId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
TargetType = Literal["manifest", "conversion"]


class ArchiveCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    idempotency_key: Identifier
    reason: Reason


class ArchiveConvert(BaseModel):
    model_config = ConfigDict(extra="forbid")
    idempotency_key: Identifier
    format: Literal["pdfa-1b", "ofd-1"]


class ArchiveSignatureAttach(BaseModel):
    model_config = ConfigDict(extra="forbid")
    idempotency_key: Identifier
    target_type: TargetType
    target_id: TargetId
    algorithm: Literal["rsa-pss-sha256", "ecdsa-p256-sha256"]
    signature_base64: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=24000)
    ]
    certificate_chain_pem: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40000)
    ]


class TimestampToken(BaseModel):
    """Test TSA time-stamp token binding (non-RFC 3161 profile)."""

    model_config = ConfigDict(extra="forbid")
    version: Literal["nexus-test-tsa-v1"]
    policy_oid: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
    ]
    hash_algorithm: Literal["sha256"]
    message_imprint: SHA256
    serial_number: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
    ]
    gen_time: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
    algorithm: Literal["rsa-pss-sha256", "ecdsa-p256-sha256"]
    signature_base64: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=24000)
    ]
    certificate_chain_pem: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40000)
    ]


class ArchiveTimestampAttach(BaseModel):
    model_config = ConfigDict(extra="forbid")
    idempotency_key: Identifier
    target_type: TargetType
    target_id: TargetId
    token: TimestampToken
