"""Agent orchestrator package (F1/F2).

The orchestrator only routes deterministic tool calls to existing accounting
engines, records facts, escalates low-confidence/manual items to the exception
pool and gates write actions behind preview + explicit human confirmation.
No model calls are made and no model is allowed to compute amounts, taxes or
balances.
"""

from .service import AgentOrchestratorService

__all__ = ["AgentOrchestratorService"]
