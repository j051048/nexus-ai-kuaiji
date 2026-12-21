"""Exercise the previous SQLite schema with a persisted turn, not just a blank install."""

from app.accounting import database
from test_stage15_assistant_meter import chat_case, policy, ai_case, cost_case, question


def test_upgrade_keeps_existing_chat_cost_and_old_reader(request, monkeypatch):
    original = database.migration_files
    monkeypatch.setenv("ACCOUNTING_TEST_SCHEMA_TEMPLATE", "0")
    with monkeypatch.context() as patch:
        patch.setattr(
            database,
            "migration_files",
            lambda db: [p for p in original(db) if int(p.name[:3]) <= 294],
        )
        c = request.getfixturevalue("chat_case")
        policy(c, chat_reserve="0.10")
        actor, conv, turn = question(c)
        with c.db.transaction(write=True, actor=actor) as conn:
            conn.execute(
                "INSERT INTO model_costs(id,chat_turn_id,kind,created_by,firm_id,company_id,period,"
                "provider,model,charge_token,pricing_json,quota_enabled,reserved_micro,state,version,created_at) "
                "VALUES(?,?,'chat',?,?,?,'2026-10','openai_compatible','synthetic','synthetic-only-token','{}',1,100000,'reserved',1,'2026-10-01')",
                (turn["id"], turn["id"], actor.user_id, actor.firm_id, c.company["id"]),
            )
    db = database.Database(c.db.path)
    with db.transaction(actor=actor) as conn:
        row = conn.execute(
            "SELECT chat_turn_id,kernel_attempt_id,reserved_micro FROM model_costs"
        ).fetchone()
        assert tuple(row) == (turn["id"], None, 100000)
        assert conn.execute("pragma foreign_key_check").fetchall() == []
    with monkeypatch.context() as patch:
        patch.setattr(
            database,
            "migration_files",
            lambda db: [p for p in original(db) if int(p.name[:3]) <= 294],
        )
        previous = database.Database(c.db.path)
        with previous.transaction(actor=actor) as conn:
            assert (
                conn.execute(
                    "SELECT COUNT(*) FROM model_costs WHERE chat_turn_id=?", (turn["id"],)
                ).fetchone()[0]
                == 1
            )
