"""Explicit, versioned commands for organization administration."""

from typing import Literal

from pydantic import Field, StrictBool, StrictStr, model_validator

from .models import CompanyCreate, InputModel
from ..operations.requests import PolicyRequest


class AdminCompanyUpdate(CompanyCreate):
    tax_id_action: Literal["keep", "replace", "clear"] = "keep"
    confirm_tax_id: StrictBool = False
    reason: StrictStr = Field(min_length=1, max_length=1000)
    expected_version: int = Field(strict=True, ge=1)

    @model_validator(mode="after")
    def explicit_tax_change(self):
        if self.tax_id_action == "replace":
            if not self.tax_id or not self.confirm_tax_id:
                raise ValueError("请输入并确认新税号")
        elif "tax_id" in self.model_fields_set or self.confirm_tax_id != (
            self.tax_id_action == "clear"
        ):
            raise ValueError("保留税号请勿传入税号，清空税号须单独确认")
        return self


class AdminCompanyStatus(InputModel):
    status: Literal["active", "suspended", "archived"]
    reason: StrictStr = Field(min_length=1, max_length=1000)
    expected_version: int = Field(strict=True, ge=1)


class AdminAIControlUpdate(InputModel):
    enabled: bool = Field(strict=True)
    reason: StrictStr = Field(min_length=1, max_length=1000)
    expected_enabled: bool = Field(strict=True)
    expected_updated_at: StrictStr | None = Field(min_length=1, max_length=128)
    expected_company_version: int = Field(strict=True, ge=1)


class AdminAIPolicyUpdate(PolicyRequest):
    reason: StrictStr = Field(min_length=1, max_length=1000)
