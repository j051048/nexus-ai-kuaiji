"""F3 agent evaluation, sampling QA, operations dashboard and audit replay.

The module is deterministic and fact-based: every metric is recomputed from
synthetic labeled cases or stored agent fact tables. It never calls a model,
never uses customer data and never changes model-governance permissions based
on evaluation results.
"""

from .service import AgentEvaluationService

__all__ = ["AgentEvaluationService"]
