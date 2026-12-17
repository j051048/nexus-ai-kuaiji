"""Persistent dialogue lane. Sent requests are never automatically replayed."""

import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from app.accounting.domain import Actor, AccountingError
from app.accounting.service import now
from app.intelligence.endpoints import AIEndpointPolicyService
from app.intelligence.provider import ProviderError, effective_settings
from app.operations.meter import BudgetError
from .models import AssistantModelReply, AssistantReply
from .monitor import AssistantMonitor
from .service import encode
from . import tax_rates
from . import tax_status


logger = logging.getLogger(__name__)


class AssistantWorker:
    def __init__(
        self,
        service,
        provider,
        meter,
        concurrency=1,
        lease_seconds=180,
        poll_seconds=1,
        monitor=None,
    ):
        if concurrency not in {1, 2} or not 30 <= lease_seconds <= 600:
            raise ValueError("会计助手并发为 1–2，租约为 30–600 秒")
        self.service, self.db, self.provider, self.meter = service, service.db, provider, meter
        self.concurrency, self.lease_seconds, self.poll_seconds = (
            concurrency,
            lease_seconds,
            poll_seconds,
        )
        self.worker_id = "assistant-" + uuid4().hex
        self.monitor = monitor or AssistantMonitor(self.db, self.worker_id)
        self._stop = threading.Event()
        self._thread = None
        self._inflight_lock = threading.Lock()
        self._inflight = 0
        self.monitor_interval = 15.0
        self._monitor_stop = threading.Event()
        self._monitor_threads = []

    def _private(self, name, args=(), rows=False):
        with closing(self.db.connect()) as conn:
            try:
                conn.begin(write=True, role="accounting_worker")
                from app.concurrency.settings import SchedulingSettings

                conn.execute(
                    "SELECT set_config('app.processing_requested_limit',?,true)",
                    (str(SchedulingSettings.from_env().requested_global_limit),),
                )
                marks = ",".join("?" for _ in args)
                query = (
                    "SELECT row_to_json(t)::text FROM accounting." + name + "(" + marks + ") t"
                    if rows
                    else "SELECT accounting." + name + "(" + marks + ")"
                )
                result = conn.execute(query, args)
                value = (
                    [json.loads(r[0]) for r in result.fetchall()] if rows else result.fetchone()[0]
                )
                conn.commit()
                return value
            except Exception:
                conn.rollback()
                raise

    @staticmethod
    def _actor(turn):
        return Actor(turn["created_by"], turn["firm_id"])

    def _current(self, conn, turn):
        actor = self._actor(turn)
        conversation = self.service._conversation(conn, actor, turn["conversation_id"])
        if not self.service._availability(conn, actor, conversation["company_id"])[
            "company_enabled"
        ]:
            raise AccountingError("企业已关闭模型处理，资料不会继续发送", 403)
        from .delivery_context import is_delivery_question
        from .service import (
            _last_user_question,
            extract_question_period,
            is_company_directory_question,
            should_include_group_overview,
        )

        history = self.service._history(conn, turn["conversation_id"], turn["id"])
        if encode(history) != turn["history_json"]:
            raise AccountingError("已保存对话历史不匹配，不会发送伪造上下文", 409)
        prior_q = _last_user_question(history)
        group_requested = should_include_group_overview(turn["question"], prior_q)
        period_hint = extract_question_period(turn["question"]) or (
            extract_question_period(prior_q) if group_requested else None
        )
        context = self.service.snapshot_in_transaction(
            conn,
            actor,
            conversation,
            delivery_task=is_delivery_question(turn["question"]),
            company_directory=is_company_directory_question(turn["question"]),
            financial_details=bool(conversation["book_ids"]),
            group_overview=group_requested,
            question_period=period_hint if group_requested else None,
            question_text=turn["question"],
        )
        if (
            context["input_fingerprint"] != turn["input_fingerprint"]
            or encode(context) != turn["snapshot_json"]
        ):
            raise AccountingError("会计助手引用资料已变化，请重新提交当前问题", 409)
        if self.provider.configuration_fingerprint() != turn["model_fingerprint"]:
            raise AccountingError("模型配置已变化，请明确提交新问题", 409)
        return context

    def _check(self, conn, turn):
        if self.db.is_postgres:
            conn.execute(
                "SELECT set_config('app.assistant_turn_id',?,true),set_config('app.assistant_token',?,true)",
                (turn["id"], turn["lease_token"]),
            )
            valid = conn.execute(
                "SELECT accounting.assistant_check(?,?)", (turn["id"], turn["lease_token"])
            ).fetchone()[0]
            if not valid:
                raise AccountingError("会计助手租约或授权已失效", 409)
        else:
            row = conn.execute(
                "SELECT 1 FROM assistant_turns WHERE id=? AND status='running' AND lease_token=? AND lease_until>?",
                (turn["id"], turn["lease_token"], now()),
            ).fetchone()
            if not row:
                raise AccountingError("会计助手租约已失效", 409)
        return self._current(conn, turn)

    def claim(self):
        if self.db.is_postgres:
            rows = self._private("assistant_claim", (self.worker_id, self.lease_seconds), rows=True)
            return rows[0] if rows else None
        with self.db.transaction(write=True) as conn:
            stamp = now()
            for row in conn.execute(
                "SELECT * FROM assistant_turns WHERE status='running' AND lease_until<=? ORDER BY lease_until,id LIMIT 100",
                (stamp,),
            ).fetchall():
                outcome = (
                    "interrupted"
                    if row["sent_at"]
                    else "failed"
                    if row["attempt_count"] >= 3
                    else "queued"
                )
                conn.execute(
                    "UPDATE assistant_turns SET status=?,lease_token=NULL,lease_until=NULL,worker_id=NULL,error_code=?,error_detail=?,updated_at=?,finished_at=?,available_at=? WHERE id=?",
                    (
                        outcome,
                        "response_unknown" if row["sent_at"] else "lease_expired",
                        "请求已经发出，结果未知；不会自动重复发送"
                        if row["sent_at"]
                        else "未发送请求已恢复排队",
                        stamp,
                        None if outcome == "queued" else stamp,
                        stamp,
                        row["id"],
                    ),
                )
            active = sum(
                conn.execute(
                    "SELECT COUNT(*) FROM " + table + " WHERE status='running'"
                ).fetchone()[0]
                for table in ("assistant_turns", "ocr_jobs", "proposal_jobs")
            )
            from app.concurrency.settings import SchedulingSettings

            requested_limit = SchedulingSettings.from_env().requested_global_limit
            persisted_limit = conn.execute(
                "SELECT processing_global_limit FROM processing_runtime_limits WHERE singleton=1"
            ).fetchone()[0]
            if active >= min(requested_limit, persisted_limit):
                return None
            conn.execute(
                "INSERT OR IGNORE INTO ocr_company_schedule(firm_id,company_id) SELECT DISTINCT firm_id,company_id FROM assistant_turns WHERE status='queued'"
            )
            rows = conn.execute(
                """SELECT t.* FROM assistant_turns t JOIN ocr_company_schedule s ON s.firm_id=t.firm_id AND s.company_id=t.company_id
              WHERE t.status='queued' AND t.available_at<=? AND NOT EXISTS(SELECT 1 FROM assistant_turns a WHERE a.firm_id=t.firm_id AND a.company_id=t.company_id AND a.status='running')
              AND NOT EXISTS(SELECT 1 FROM ocr_jobs a WHERE a.firm_id=t.firm_id AND a.company_id=t.company_id AND a.status='running')
              AND NOT EXISTS(SELECT 1 FROM proposal_jobs a WHERE a.firm_id=t.firm_id AND a.company_id=t.company_id AND a.status='running')
              ORDER BY s.last_dispatch_seq,t.created_at,t.id LIMIT 100""",
                (stamp,),
            ).fetchall()
            for row in rows:
                turn = dict(row)
                try:
                    self._current(conn, turn)
                except AccountingError:
                    conn.execute(
                        "UPDATE assistant_turns SET status='stale',error_code='scope_changed',error_detail='授权、资料或模型配置已变化，请重新提交',updated_at=?,finished_at=? WHERE id=?",
                        (stamp, stamp, turn["id"]),
                    )
                    continue
                seq = conn.execute(
                    "SELECT COALESCE(MAX(last_dispatch_seq),0)+1 FROM ocr_company_schedule"
                ).fetchone()[0]
                conn.execute(
                    "UPDATE ocr_company_schedule SET last_dispatch_seq=? WHERE firm_id=? AND company_id=?",
                    (seq, turn["firm_id"], turn["company_id"]),
                )
                token = uuid4().hex
                lease_until = (
                    datetime.now(timezone.utc) + timedelta(seconds=self.lease_seconds)
                ).isoformat()
                conn.execute(
                    "UPDATE assistant_turns SET status='running',attempt_count=attempt_count+1,lease_token=?,lease_until=?,worker_id=?,updated_at=?,error_code='',error_detail='' WHERE id=?",
                    (token, lease_until, self.worker_id, stamp, turn["id"]),
                )
                return dict(
                    conn.execute(
                        "SELECT * FROM assistant_turns WHERE id=?", (turn["id"],)
                    ).fetchone()
                )
        return None

    def _acceptance_policy(self, conn, turn, expected):
        chat = effective_settings(self.provider.settings, "chat")
        current = AIEndpointPolicyService(self.db).check_send(
            conn,
            self._actor(turn),
            turn["company_id"],
            "chat",
            {"chat"},
            chat.base_url,
            chat.model,
            bool(chat.api_key),
            allow_http=bool(getattr(self.provider.settings, "allow_http", False)),
        )
        if current != expected:
            raise AccountingError("模型处理政策已改变，旧回复不会发布", 409)

    def finish(
        self,
        turn,
        outcome,
        reply=None,
        code="",
        detail="",
        policy_evidence=None,
        local_answer=False,
    ):
        answer = encode(reply.model_dump()) if reply else None
        if self.db.is_postgres and policy_evidence is None:
            return self._private(
                "assistant_finish",
                (
                    turn["id"],
                    turn["lease_token"],
                    outcome,
                    answer,
                    code,
                    detail,
                    bool(local_answer),
                ),
            )
        with self.db.transaction(write=True, actor=self._actor(turn)) as conn:
            if self.db.is_postgres:
                # Policy proof and publication share the normal domain write
                # lock. A read check followed by a separate finish transaction
                # would leave a policy-revocation race between the two.
                try:
                    self._check(conn, turn)
                    self._acceptance_policy(conn, turn, policy_evidence)
                except AccountingError:
                    outcome, answer, code, detail = (
                        "stale",
                        None,
                        "scope_changed",
                        "资料、权限或模型处理政策已变化，旧回复不会发布",
                    )
                # Only the dedicated worker login has this role; keep the
                # existing SECURITY DEFINER completion and its lease fences.
                conn.execute("SET LOCAL ROLE accounting_worker")
                return conn.execute(
                    "SELECT accounting.assistant_finish(?,?,?,?,?,?,?)",
                    (
                        turn["id"],
                        turn["lease_token"],
                        outcome,
                        answer,
                        code,
                        detail,
                        bool(local_answer) and outcome == "succeeded",
                    ),
                ).fetchone()[0]
            row = conn.execute(
                "SELECT * FROM assistant_turns WHERE id=? AND status='running' AND lease_token=? AND lease_until>?",
                (turn["id"], turn["lease_token"], now()),
            ).fetchone()
            if not row:
                return False
            try:
                self._current(conn, turn)
                if policy_evidence is not None:
                    self._acceptance_policy(conn, turn, policy_evidence)
            except AccountingError:
                outcome, answer, code, detail = (
                    "stale",
                    None,
                    "scope_changed",
                    "资料或权限已变化，旧回复不会发布",
                )
            stamp = now()
            conn.execute(
                "UPDATE assistant_turns SET status=?,reply_json=?,lease_token=NULL,lease_until=NULL,worker_id=NULL,error_code=?,error_detail=?,answered_locally=?,updated_at=?,finished_at=? WHERE id=?",
                (
                    outcome,
                    answer if outcome == "succeeded" else None,
                    code,
                    detail,
                    1 if (local_answer and outcome == "succeeded") else 0,
                    stamp,
                    stamp,
                    turn["id"],
                ),
            )
            if outcome == "succeeded":
                conn.execute(
                    "INSERT INTO assistant_messages(id,conversation_id,turn_id,role,content_json,created_at) VALUES(?,?,?,'assistant',?,?)",
                    (uuid4().hex, turn["conversation_id"], turn["id"], answer, stamp),
                )
            return True

    def _answer_tax_rate(self, turn, started_at):
        """Answer a specific-rate question from approved policy, never a model.

        The same pre-send policy check applies, so the deterministic lane cannot
        become a side door around the company's AI egress rules.  No supplier
        is called and no cost row is created.
        """
        actor = self._actor(turn)
        with self.db.transaction(
            write=True,
            actor=actor,
            company_id=turn["company_id"],
            write_scope="company",
        ) as conn:
            self._check(conn, turn)
            chat = effective_settings(self.provider.settings, "chat")
            try:
                evidence = AIEndpointPolicyService(self.db).check_send(
                    conn,
                    actor,
                    turn["company_id"],
                    "chat",
                    {"chat"},
                    chat.base_url,
                    chat.model,
                    bool(chat.api_key),
                    allow_http=bool(getattr(self.provider.settings, "allow_http", False)),
                )
            except AccountingError as policy_denied:
                raise ProviderError("policy_rejected", policy_denied.detail) from None
            company = self.service.access.company(conn, actor, turn["company_id"])
            answer = tax_rates.resolve(conn, actor, company["id"], turn["question"])
        reply = AssistantReply(answer=answer["answer"], citation_ids=[], proposals=[])
        self.finish(
            turn,
            "succeeded",
            reply,
            code=answer["code"],
            policy_evidence=evidence,
            local_answer=True,
        )
        return True

    def _answer_tax_filing(self, turn, started_at):
        """Answer a filing-status question from verified tax facts, never a model.

        Local return confirmation is never reported as a filed return; only an
        independently verified external receipt counts.  The same pre-send
        policy check applies, and no supplier is called.
        """
        actor = self._actor(turn)
        with self.db.transaction(
            write=True,
            actor=actor,
            company_id=turn["company_id"],
            write_scope="company",
        ) as conn:
            self._check(conn, turn)
            chat = effective_settings(self.provider.settings, "chat")
            try:
                evidence = AIEndpointPolicyService(self.db).check_send(
                    conn,
                    actor,
                    turn["company_id"],
                    "chat",
                    {"chat"},
                    chat.base_url,
                    chat.model,
                    bool(chat.api_key),
                    allow_http=bool(getattr(self.provider.settings, "allow_http", False)),
                )
            except AccountingError as policy_denied:
                raise ProviderError("policy_rejected", policy_denied.detail) from None
            company = self.service.access.company(conn, actor, turn["company_id"])
            answer = tax_status.resolve(conn, actor, company["id"], turn["question"])
        reply = AssistantReply(answer=answer["answer"], citation_ids=[], proposals=[])
        self.finish(
            turn,
            "succeeded",
            reply,
            code=answer["code"],
            policy_evidence=evidence,
            local_answer=True,
        )
        return True

    def run_once(self):
        if self._stop.is_set():
            return None
        started_at = time.monotonic()
        turn = self.claim()
        if turn is None:
            return None
        with self._inflight_lock:
            self._inflight += 1
        try:
            return self._process_claimed(turn, started_at)
        finally:
            with self._inflight_lock:
                self._inflight -= 1

    def inflight_count(self):
        with self._inflight_lock:
            return self._inflight

    def _process_claimed(self, turn, started_at):
        context = self.meter.context(self._actor(turn), turn)
        attempted, result, error = False, None, None
        chat_limits = None
        try:
            if tax_rates.is_rate_question(turn["question"]):
                return self._answer_tax_rate(turn, started_at)
            if tax_status.is_filing_status_question(turn["question"]):
                return self._answer_tax_filing(turn, started_at)
            if not self.provider.available:
                raise ProviderError("unavailable", "会计对话模型尚未配置，未发送任何资料")
            with self.db.transaction(write=True, actor=self._actor(turn)) as conn:
                snapshot = self._check(conn, turn)
                chat = effective_settings(self.provider.settings, "chat")
                try:
                    evidence = AIEndpointPolicyService(self.db).check_send(
                        conn,
                        self._actor(turn),
                        turn["company_id"],
                        "chat",
                        {"chat"},
                        chat.base_url,
                        chat.model,
                        bool(chat.api_key),
                        allow_http=bool(getattr(self.provider.settings, "allow_http", False)),
                    )
                except AccountingError as policy_denied:
                    raise ProviderError("policy_rejected", policy_denied.detail) from None
                from app.intelligence.provider import ExecutionLimits

                chat_limits = ExecutionLimits.from_evidence(
                    evidence,
                    started_at=started_at,
                    timeout_cap=chat.timeout_seconds,
                )
                from .context_pack import build_assistant_context_pack
                from .provider import PROMPT_VERSION
                from app.intelligence.context_pack import fingerprint as context_fingerprint

                model_context = build_assistant_context_pack(
                    snapshot,
                    turn["question"],
                    json.loads(turn["history_json"]),
                    firm_id=turn["firm_id"],
                    company_id=turn["company_id"],
                    limits=chat_limits,
                    policy_version=context_fingerprint(evidence),
                    prompt_version=PROMPT_VERSION,
                    response_format=chat.response_format,
                )
                context.before_send(conn)
                if self.db.is_postgres:
                    sent = conn.execute(
                        "SELECT accounting.assistant_mark_sent(?,?,?)",
                        (turn["id"], turn["lease_token"], turn["model_fingerprint"]),
                    ).fetchone()[0]
                    if not sent:
                        raise AccountingError("助手请求已发送或租约已变化", 409)
                else:
                    sent = conn.execute(
                        "UPDATE assistant_turns SET sent_at=?,updated_at=? WHERE id=? AND sent_at IS NULL AND status='running' AND lease_token=?",
                        (now(), now(), turn["id"], turn["lease_token"]),
                    ).rowcount
                    if not sent:
                        raise AccountingError("助手请求已发送或租约已变化", 409)
            attempted = True
            from app.concurrency.provider import provider_scope

            with provider_scope(self.db, self._actor(turn), turn["company_id"]):
                result = self.provider.reply(
                    snapshot,
                    turn["question"],
                    json.loads(turn["history_json"]),
                    limits=chat_limits,
                    context_pack=model_context,
                )
            reply = (
                result.data
                if isinstance(result.data, AssistantModelReply)
                else AssistantModelReply.model_validate(
                    result.data.model_dump() if hasattr(result.data, "model_dump") else result.data
                )
            )
            allowed = {item["id"] for item in snapshot["evidence"]}
            if set(reply.citation_ids) - allowed:
                raise ProviderError(
                    "citation_invalid", "模型引用了当前资料范围之外的证据，回复未发布"
                )
            from .fact_validation import render_assistant_reply

            reply, validation_code = render_assistant_reply(
                reply, model_context, with_validation=True
            )
            with self.db.transaction(actor=self._actor(turn)) as conn:
                self._check(conn, turn)
            # Cost facts survive a later authorization change; content does not.
            context.finish(result=result, attempted=True)
            self.finish(turn, "succeeded", reply, code=validation_code, policy_evidence=evidence)
        except BudgetError as caught:
            error = ProviderError(caught.code, caught.detail)
            context.finish(result=result, error=error, attempted=attempted)
            self.finish(turn, "failed", code=error.code, detail=error.detail)
        except AccountingError as caught:
            error = ProviderError(
                "scope_changed" if caught.status in {403, 404, 409} else "policy_rejected",
                caught.detail,
            )
            if hasattr(caught, "llm_attempted"):
                error.llm_attempted = caught.llm_attempted
            error.usage = getattr(caught, "usage", None)
            context.finish(result=result, error=error, attempted=attempted)
            self.finish(
                turn,
                "stale" if caught.status in {403, 404, 409} else "failed",
                code=error.code,
                detail=error.detail,
            )
        except ProviderError as caught:
            error = caught
            context.finish(result=result, error=error, attempted=attempted)
            unknown = (
                attempted
                and getattr(caught, "llm_attempted", None) is not False
                and caught.code
                in {
                    "timeout",
                    "network",
                    "network_error",
                    "transport",
                    "response_unknown",
                }
            )
            self.finish(
                turn,
                "interrupted" if unknown else "failed",
                code="model_unavailable" if caught.code == "unavailable" else caught.code,
                detail=caught.detail,
            )
        except Exception:
            # No supplier body, credentials, private prompt or stack in API.
            logger.exception("assistant worker failed before a safe result")
            error = ProviderError(
                "response_unknown" if attempted else "worker_failed",
                "请求结果未知，未自动重复发送" if attempted else "后台处理失败，请检查任务状态",
            )
            context.finish(result=result, error=error, attempted=attempted)
            self.finish(
                turn, "interrupted" if attempted else "failed", code=error.code, detail=error.detail
            )
        return turn["id"]

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self.prepare_run()
        self._thread = threading.Thread(target=self._loop, name=self.worker_id, daemon=True)
        self._thread.start()

    def prepare_run(self):
        if (
            (self._thread and self._thread.is_alive())
            or self.inflight_count()
            or any(thread.is_alive() for thread in self._monitor_threads)
        ):
            raise RuntimeError("会计助手尚未排空，不能重新启动")
        self._stop.clear()
        self._monitor_stop.clear()
        self._monitor_threads = []

    def _record_heartbeat(self, stopped=False):
        inflight = 0 if stopped else self.inflight_count()
        state = "stopped" if stopped else "active" if inflight else "idle"
        heartbeat = getattr(self.monitor, "heartbeat", None)
        if callable(heartbeat):
            heartbeat(inflight=inflight, state=state)
        else:
            # Legacy monitors expose only tick; the production monitor keeps
            # bounded alert refresh separate from the liveness writer.
            self.monitor.tick(inflight=inflight, state=state)

    def _control_monitor(self, role):
        try:
            while not self._monitor_stop.is_set():
                try:
                    if role == "heartbeat":
                        self._record_heartbeat()
                    else:
                        self.monitor.refresh()
                except Exception:
                    logger.warning("会计助手运行监测暂不可用，处理任务保持原有租约控制")
                self._monitor_stop.wait(max(0.01, self.monitor_interval))
        finally:
            if role == "heartbeat":
                try:
                    self._record_heartbeat(stopped=True)
                except Exception:
                    logger.warning("会计助手停止心跳保存失败")

    def _start_control_monitors(self):
        if not self.monitor:
            return
        roles = ["heartbeat"]
        if callable(getattr(self.monitor, "refresh", None)):
            roles.append("refresh")
        for role in roles:
            thread = threading.Thread(
                target=self._control_monitor,
                args=(role,),
                name=self.worker_id + "-" + role,
                daemon=True,
            )
            self._monitor_threads.append(thread)
            thread.start()

    def _loop(self):
        try:
            self._start_control_monitors()
            with ThreadPoolExecutor(max_workers=self.concurrency) as pool:
                pending = set()
                while not self._stop.is_set():
                    for future in list(pending):
                        if future.done():
                            pending.remove(future)
                            try:
                                future.result()
                            except Exception:
                                logger.warning("会计助手后台任务失败，保留任务等待租约恢复")
                    if len(pending) < self.concurrency:
                        pending.add(pool.submit(self.run_once))
                    self._stop.wait(self.poll_seconds)
            # Executor shutdown drains already claimed work first. Heartbeats
            # remain active throughout that wait, including after stop().
        finally:
            self._monitor_stop.set()
            for thread in self._monitor_threads:
                if thread.ident is not None:
                    # Dispatcher ownership includes all monitor database work;
                    # wait_for_idle applies the caller's finite join deadline.
                    thread.join()

    def stop(self):
        self._stop.set()

    def wait_for_idle(self, timeout=30):
        if self._thread:
            self._thread.join(timeout=max(0, timeout))
            if self._thread.is_alive():
                return False
        return self.inflight_count() == 0 and not any(
            thread.is_alive() for thread in self._monitor_threads
        )
