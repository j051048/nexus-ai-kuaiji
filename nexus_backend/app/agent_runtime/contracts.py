from dataclasses import dataclass
from enum import StrEnum
from typing import Callable, Literal

from pydantic import BaseModel, ConfigDict, Field


class Effect(StrEnum):
    READ = "read"
    LEGACY = "legacy_only"


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class Scope(Contract):
    actor_id: str
    firm_id: str
    company_id: str
    book_id: str
    period: str = Field(pattern=r"^20\d\d-(0[1-9]|1[0-2])$")
    scope_version: str


class ReadInput(Contract):
    package_id: str | None = Field(default=None, min_length=1, max_length=128)


class Evidence(Contract):
    scope: Scope
    object_type: str
    object_id: str
    version: str
    fields: tuple[str, ...]


class Observation(Contract):
    tool: str
    version: int
    status: Literal["ok", "unknown", "conflict", "stale"]
    facts: dict[str, str | int | bool | None | list[str]]
    evidence_refs: tuple[Evidence, ...]
    dependencies: tuple[str, ...]
    coverage: Literal["complete", "limited"]
    missing: tuple[str, ...]
    next_candidates: tuple[str, ...]


@dataclass(frozen=True)
class ToolSpec:
    name: str
    capability: str
    effect: Effect
    handler: Callable
    input_model: type
    output_model: type
    version: int = 1
    scenario: str = "delivery_blocker"
    fields: tuple[str, ...] = ()
    dependencies: tuple[str, ...] = ()
    max_rows: int = 1
    timeout_seconds: int = 5
