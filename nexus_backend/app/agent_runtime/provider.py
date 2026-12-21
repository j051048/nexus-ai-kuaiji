"""Planning is injection-only until the independent pilot gate has been signed."""

import json
import time

from ..accounting.domain import AccountingError
from ..concurrency.provider import provider_scope
from ..intelligence.provider import ExecutionLimits, effective_settings
from ..operations.meter import BudgetError
from .attempts import Attempts, usage
from .planner import Decision, policy_hash, project, resolve
from .readers import verify
from .store import scope_of

VERSION = "delivery-choice-v1"
PROMPT = "仅按证据缺口选择给定候选。原样返回该项的 decision、candidate_id（取 id）、reason_code。禁止调用工具。"
INPUT = 4000
OUTPUT = 400


class Planner:
    def __init__(self, transport, meter, *, cap_micro, allowed, checkpoint=None):
        self.transport = transport
        self.meter = meter
        self.cap = cap_micro
        self.allowed = allowed
        self.checkpoint = checkpoint or (lambda stage: None)
        self.model = effective_settings(transport.settings, "chat").model
        self.config = self._config()

    def _config(self):
        settings = effective_settings(self.transport.settings, "chat")
        return policy_hash(
            settings.model,
            self.meter.pricing.chat.snapshot("openai_compatible", self.model),
            [
                INPUT,
                OUTPUT,
                self.cap,
                settings.base_url,
                settings.timeout_seconds,
                settings.response_format,
            ],
            VERSION,
        )

    def available(self, scope):
        return (
            self.cap > 0
            and self.meter.pricing.chat.configured
            and self.allowed(scope)
            and self.transport.settings.chat_available
            and self._config() == self.config
        )

    def select(self, rt, job, actor, row, items, options, deadline):
        scope = scope_of(row)
        request = project(items, options)
        attempts = Attempts(rt, self.meter, self.model, self.cap)
        ticket = None
        marked = False
        with rt.db.transaction(actor=actor) as conn:
            rt.row(conn, actor, job["id"])
            existing = usage(rt.db, conn, job["id"])
            if any(e["state"] in {"reserved", "sent", "uncertain"} for e in existing):
                return "unknown"
            if any(e["step"] == row["reads"] and e["state"] != "released" for e in existing):
                return "handoff"
            for item in items:
                verify(rt.db, conn, actor, scope, item)
        if not self.available(scope):
            return "rules"

        def before_send():
            nonlocal marked
            if not self.available(scope) or time.monotonic() >= deadline:
                raise BudgetError("authorization_changed")
            attempts.mark(actor, job, ticket)
            marked = True
            self.checkpoint("marked")
            # A concurrent pause can also land while rebuilding evidence.
            with rt.db.transaction(actor=actor) as conn:
                attempts._check(conn, actor, job)
                for item in items:
                    verify(rt.db, conn, actor, scope, item)
            if not self.available(scope) or time.monotonic() >= deadline:
                raise BudgetError("authorization_changed")
            # Use a new snapshot for the last check before HTTP dispatch.
            with rt.db.transaction(actor=actor) as conn:
                attempts._check(conn, actor, job)
            if time.monotonic() >= deadline:
                raise BudgetError("authorization_changed")

        try:
            ticket = attempts.reserve(actor, job, request, self.config, INPUT, OUTPUT)
            self.checkpoint("reserved")
            with provider_scope(rt.db, actor, scope.company_id):
                reply = self.transport.structured_chat(
                    output_type=Decision,
                    prompt_version=VERSION,
                    system=PROMPT,
                    user_content=json.dumps(request, ensure_ascii=False),
                    before_send=before_send,
                    limits=ExecutionLimits(
                        context_tokens=INPUT,
                        output_tokens=OUTPUT,
                        timeout_seconds=8,
                        deadline_monotonic=deadline,
                    ),
                )
            self.checkpoint("received")
        except Exception as error:
            if not ticket:
                if isinstance(error, BudgetError):
                    return "rules"
                raise
            known = getattr(error, "usage", None)
            attempts.finish(actor, ticket, known, unsent=not marked)
            if (
                not marked
                and isinstance(error, AccountingError)
                and not isinstance(error, BudgetError)
            ):
                raise
            return "unknown" if marked and known is None else "handoff"
        if not marked:
            attempts.finish(actor, ticket, unsent=True)
            return "handoff"
        if not attempts.finish(actor, ticket, reply.usage) or not reply.usage:
            return "unknown"
        self.checkpoint("settled")
        if not self.available(scope) or time.monotonic() >= deadline:
            return "handoff"
        if any(
            type(t) is not int or t < 0 or t > limit
            for t, limit in (
                (reply.usage.prompt_tokens, INPUT),
                (reply.usage.completion_tokens, OUTPUT),
            )
        ):
            return "handoff"
        return resolve(request, reply.data)
