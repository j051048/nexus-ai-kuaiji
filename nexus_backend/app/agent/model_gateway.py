"""Model gateway boundary and call budget guard for the agent orchestrator (F1/F2).

The agent orchestrator itself is fully deterministic: it never calls a model and
all amounts, taxes, balances, matches and account mappings come from existing
deterministic engines. This module makes that boundary explicit:

- default mode is ``deterministic_only`` and every model call is rejected;
- enabling the gateway requires an operator to inject an explicit provider;
- every call is checked against call / token / cost budgets *before* dispatch;
- actual usage is recorded afterwards and an over-budget response is rejected.

No provider implementation, API key, network access or customer data lives in
this module. Future model-assisted tasks (F3) must flow through this boundary,
not bypass it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from ..accounting.domain import AccountingError


@dataclass(frozen=True)
class ModelBudget:
    """Hard limits for a single gateway; zero limits mean "no model calls"."""

    max_calls: int = 0
    max_tokens: int = 0
    max_cost_micros: int = 0
    currency: str = "CNY"

    def as_dict(self) -> dict[str, Any]:
        return {
            "max_calls": self.max_calls,
            "max_tokens": self.max_tokens,
            "max_cost_micros": self.max_cost_micros,
            "currency": self.currency,
        }


class ModelGatewayError(AccountingError):
    """A model call was refused or rejected by the gateway boundary."""

    def __init__(
        self,
        detail: str,
        *,
        status: int = 409,
        code: str = "model_gateway_disabled",
    ):
        super().__init__(detail, status)
        self.code = code


class ModelGateway:
    """Explicit boundary for optional model calls with a hard budget guard."""

    def __init__(
        self,
        *,
        provider: Callable[[str, Any], dict[str, Any]] | None = None,
        enabled: bool = False,
        budget: ModelBudget | None = None,
    ):
        self.provider = provider
        self.enabled = bool(enabled and provider is not None)
        self.budget = budget or ModelBudget()
        if (
            self.budget.max_calls < 0
            or self.budget.max_tokens < 0
            or self.budget.max_cost_micros < 0
        ):
            raise ValueError("模型预算不能为负数")
        self.calls = 0
        self.tokens = 0
        self.cost_micros = 0

    def usage(self) -> dict[str, int]:
        return {
            "calls": self.calls,
            "tokens": self.tokens,
            "cost_micros": self.cost_micros,
        }

    def within_budget(self) -> bool:
        return (
            self.calls <= self.budget.max_calls
            and self.tokens <= self.budget.max_tokens
            and self.cost_micros <= self.budget.max_cost_micros
        )

    def status(self) -> dict[str, Any]:
        return {
            "mode": "provider_enabled" if self.enabled else "deterministic_only",
            "enabled": self.enabled,
            "provider_configured": self.provider is not None,
            "budget": self.budget.as_dict(),
            "usage": self.usage(),
            "within_budget": self.within_budget(),
            "model_used": False,
            "reason": (
                "已显式注入模型提供方并启用调用预算守卫；编排器自身仍不调用模型"
                if self.enabled
                else "未配置真实模型提供方：编排器与全部工具只运行确定性引擎，模型网关拒绝任何调用"
            ),
        }

    def _guard(
        self, *, expected_tokens: int, expected_cost_micros: int
    ) -> None:
        if not self.enabled:
            raise ModelGatewayError(
                "模型网关未启用：本编排器只调用确定性工具，未发送任何模型请求",
                status=409,
                code="model_gateway_disabled",
            )
        if expected_tokens < 0 or expected_cost_micros < 0:
            raise ValueError("模型预算估算不能为负数")
        if self.calls + 1 > self.budget.max_calls:
            raise ModelGatewayError(
                f"模型调用超出预算：已调用 {self.calls} 次，上限 "
                f"{self.budget.max_calls} 次；请求未发送",
                status=409,
                code="model_budget_calls_exceeded",
            )
        if self.tokens + expected_tokens > self.budget.max_tokens:
            raise ModelGatewayError(
                f"模型 token 超出预算：已使用 {self.tokens}，上限 "
                f"{self.budget.max_tokens}；请求未发送",
                status=409,
                code="model_budget_tokens_exceeded",
            )
        if self.cost_micros + expected_cost_micros > self.budget.max_cost_micros:
            raise ModelGatewayError(
                f"模型成本超出预算：已使用 {self.cost_micros}（微元），上限 "
                f"{self.budget.max_cost_micros}；请求未发送",
                status=409,
                code="model_budget_cost_exceeded",
            )

    def invoke(
        self,
        purpose: str,
        payload: Any,
        *,
        expected_tokens: int = 0,
        expected_cost_micros: int = 0,
    ) -> dict[str, Any]:
        """Invoke an explicitly injected provider under the budget guard."""
        if not isinstance(purpose, str) or not purpose.strip():
            raise ValueError("模型调用用途不能为空")
        self._guard(
            expected_tokens=expected_tokens,
            expected_cost_micros=expected_cost_micros,
        )
        assert self.provider is not None
        result = self.provider(purpose, payload)
        if not isinstance(result, dict) or not isinstance(result.get("text"), str):
            raise ModelGatewayError(
                "模型提供方返回无效结果：缺少文本内容",
                status=502,
                code="model_provider_invalid",
            )
        tokens = result.get("tokens", 0)
        cost_micros = result.get("cost_micros", 0)
        if (
            not isinstance(tokens, int)
            or isinstance(tokens, bool)
            or tokens < 0
            or not isinstance(cost_micros, int)
            or isinstance(cost_micros, bool)
            or cost_micros < 0
        ):
            raise ModelGatewayError(
                "模型提供方返回无效用量：token 与成本须为非负整数",
                status=502,
                code="model_provider_invalid",
            )
        self.calls += 1
        self.tokens += tokens
        self.cost_micros += cost_micros
        if (
            self.tokens > self.budget.max_tokens
            or self.cost_micros > self.budget.max_cost_micros
        ):
            raise ModelGatewayError(
                "模型调用实际消耗超出预算：已记录用量并拒绝该结果，不落库、不参与业务",
                status=409,
                code="model_budget_exceeded",
            )
        return {
            "purpose": purpose,
            "text": result["text"],
            "tokens": tokens,
            "cost_micros": cost_micros,
            "provider": str(result.get("provider", "injected")),
            "model_used": True,
        }
