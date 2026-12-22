"""Current Agent recovery proof. Preserve attempts and charges, never resume copied work."""

from collections import Counter


HEARTBEAT = "worker_id started_at heartbeat_at state inflight_count"
TABLE_FIELDS = {
    "kernel_runs": (
        "id actor_id firm_id company_id book_id period scope_version request_key request_hash "
        "goal mode policy_version parent_run_id state version generation lease_until heartbeat "
        "created_ms updated_ms active_ms input_id result_json reads selectors template_pin "
        "notice_id notice_version"
    ),
    "kernel_model_attempts": (
        "id run_id seq firm_id company_id created_by generation step request_hash policy_hash "
        "input_bound output_bound"
    ),
    "kernel_steps": "run_id seq generation tool version duration_ms observation",
    "kernel_events": "run_id seq state code at_ms command_key command_hash",
    "kernel_evidence_refs": "run_id seq object_type object_id version fields_json",
    "kernel_links": "run_id kind target_id",
    "kernel_consumer_signals": "scope_key at_ms",
    "worker_heartbeats": HEARTBEAT,
    "assistant_worker_heartbeats": HEARTBEAT,
    "model_costs": (
        "id run_id event_id intake_run_id chat_turn_id kernel_attempt_id firm_id company_id "
        "created_by kind period provider model charge_token pricing_json quota_enabled "
        "reserved_micro estimated_micro confirmed_micro input_tokens output_tokens state "
        "version created_at sent_at finished_at overrun manual_reason manual_by"
    ),
}
HASHED_FIELDS = {
    "kernel_runs": ("request_key", "input_id", "result_json", "selectors", "template_pin"),
    "kernel_events": ("command_key",),
    "kernel_steps": ("observation",),
    "kernel_evidence_refs": ("object_id", "fields_json"),
    "model_costs": ("manual_reason",),
    "worker_heartbeats": ("worker_id",),
    "assistant_worker_heartbeats": ("worker_id",),
}


def outstanding(tables):
    """Reject lost charges even if a reviewer supplied a digest of the damaged copy."""
    runs = {row["id"]: row for row in tables["kernel_runs"]}
    attempts = {row["id"]: row for row in tables["kernel_model_attempts"]}
    states = Counter()
    pending = set()
    for cost in tables["model_costs"]:
        aid = cost["kernel_attempt_id"]
        if aid is None:
            continue
        attempt = attempts.pop(aid, None)
        run = runs.get(attempt["run_id"]) if attempt else None
        if (
            not run
            or run["mode"] != "planner"
            or cost["id"] != aid
            or cost["kind"] != "chat"
            or not (cost["created_by"] == attempt["created_by"] == run["actor_id"])
            or any(not (cost[k] == attempt[k] == run[k]) for k in ("firm_id", "company_id"))
            or attempt["generation"] > run["generation"]
            or attempt["step"] > run["reads"]
        ):
            raise ValueError("调查、调用与费用的绑定不一致")
        if cost["state"] in {"reserved", "sent", "uncertain"}:
            states[cost["state"]] += 1
            pending.add(run["id"])
    if attempts:
        raise ValueError("调查调用缺少对应费用")
    return dict(states), sorted(pending)


def fence(conn, tables, at_ms):
    """Called by the isolated PG release under table locks, before lifting hold."""
    counts, pending = outstanding(tables)
    stopped = conn.execute(
        "WITH stopped AS (UPDATE accounting.kernel_runs SET "
        "state=CASE WHEN id=ANY(%s::text[]) THEN 'needs_reconciliation' ELSE 'stale' END, "
        "version=version+1, generation=generation+1, heartbeat=0, lease_until=0, updated_ms=%s "
        "WHERE state IN ('queued','running','verifying','waiting_input') "
        "RETURNING id,version,state,updated_ms) "
        "INSERT INTO accounting.kernel_events(run_id,seq,state,code,at_ms) "
        "SELECT id,version,state,'restore_quarantine',updated_ms FROM stopped",
        (pending, at_ms),
    ).rowcount
    signals = conn.execute("DELETE FROM accounting.kernel_consumer_signals").rowcount
    for table in ("worker_heartbeats", "assistant_worker_heartbeats"):
        conn.execute(
            f"UPDATE accounting.{table} SET state='stopped',inflight_count=0 WHERE state<>'stopped'"
        )
    return {"quarantined": stopped, "expired_signals": signals, "pending_costs": counts}
