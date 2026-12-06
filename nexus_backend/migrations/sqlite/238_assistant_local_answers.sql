-- compatibility: incremental
-- Deterministic answers (for example a tax rate read from an approved policy
-- item) do not dispatch a request to any supplier.  They still belong to the
-- conversation, but they must not fabricate a sent_at marker.  Rebuild the
-- table because SQLite cannot alter a CHECK constraint in place.
CREATE TABLE assistant_turns_local_answer(
 id TEXT PRIMARY KEY,conversation_id TEXT NOT NULL,firm_id TEXT NOT NULL,company_id TEXT NOT NULL,created_by TEXT NOT NULL,
 kind TEXT NOT NULL DEFAULT 'chat' CHECK(kind='chat'),provider TEXT NOT NULL,model TEXT NOT NULL,expected_scope_version INTEGER NOT NULL CHECK(expected_scope_version=1),
 question TEXT NOT NULL CHECK(length(trim(question)) BETWEEN 1 AND 4000),input_fingerprint TEXT NOT NULL CHECK(length(input_fingerprint)=64),model_fingerprint TEXT NOT NULL CHECK(length(model_fingerprint)=64),
 snapshot_json TEXT NOT NULL CHECK(json_valid(snapshot_json) AND json_type(snapshot_json)='object' AND length(CAST(snapshot_json AS BLOB))<=65536),
 history_json TEXT NOT NULL CHECK(json_valid(history_json) AND json_type(history_json)='array' AND json_array_length(history_json)<=12 AND length(CAST(history_json AS BLOB))<=49152),
 status TEXT NOT NULL DEFAULT 'queued' CHECK(status IN ('queued','running','succeeded','failed','interrupted','stale','cancelled')),attempt_count INTEGER NOT NULL DEFAULT 0 CHECK(attempt_count BETWEEN 0 AND 3),
 available_at TEXT NOT NULL,sent_at TEXT,lease_token TEXT,lease_until TEXT,worker_id TEXT,error_code TEXT NOT NULL DEFAULT '',error_detail TEXT NOT NULL DEFAULT '',reply_json TEXT,
 answered_locally INTEGER NOT NULL DEFAULT 0 CHECK(answered_locally IN (0,1)),
 request_key TEXT NOT NULL,request_fingerprint TEXT NOT NULL CHECK(length(request_fingerprint)=64),created_at TEXT NOT NULL,updated_at TEXT NOT NULL,finished_at TEXT,
 UNIQUE(conversation_id,request_key),UNIQUE(id,firm_id,company_id,created_by),FOREIGN KEY(conversation_id,firm_id,company_id,created_by) REFERENCES assistant_conversations(id,firm_id,company_id,created_by),
 CHECK(reply_json IS NULL OR (json_valid(reply_json) AND json_type(reply_json)='object')),
 CHECK((status='running' AND lease_token IS NOT NULL AND lease_until IS NOT NULL AND worker_id IS NOT NULL AND finished_at IS NULL)
 OR (status='queued' AND lease_token IS NULL AND lease_until IS NULL AND worker_id IS NULL AND finished_at IS NULL AND sent_at IS NULL AND answered_locally=0)
 OR (status IN ('succeeded','failed','interrupted','stale','cancelled') AND lease_token IS NULL AND lease_until IS NULL AND worker_id IS NULL AND finished_at IS NOT NULL)),
 CHECK((status='succeeded' AND reply_json IS NOT NULL AND (sent_at IS NOT NULL OR answered_locally=1)) OR (status<>'succeeded' AND reply_json IS NULL))
);
INSERT INTO assistant_turns_local_answer(
 id,conversation_id,firm_id,company_id,created_by,kind,provider,model,expected_scope_version,question,
 input_fingerprint,model_fingerprint,snapshot_json,history_json,status,attempt_count,available_at,
 sent_at,lease_token,lease_until,worker_id,error_code,error_detail,reply_json,answered_locally,
 request_key,request_fingerprint,created_at,updated_at,finished_at
)
SELECT id,conversation_id,firm_id,company_id,created_by,kind,provider,model,expected_scope_version,question,
 input_fingerprint,model_fingerprint,snapshot_json,history_json,status,attempt_count,available_at,
 sent_at,lease_token,lease_until,worker_id,error_code,error_detail,reply_json,0,
 request_key,request_fingerprint,created_at,updated_at,finished_at
FROM assistant_turns;
-- SQLite validates every trigger that mentions assistant_turns while the old
-- table is being dropped, so temporarily remove the cross-table guard and put
-- it back unchanged after the rename.
DROP TRIGGER assistant_message_scope_guard;
DROP TABLE assistant_turns;
ALTER TABLE assistant_turns_local_answer RENAME TO assistant_turns;
CREATE TRIGGER assistant_message_scope_guard BEFORE INSERT ON assistant_messages WHEN NOT EXISTS(
 SELECT 1 FROM assistant_turns t WHERE t.id=NEW.turn_id AND t.conversation_id=NEW.conversation_id
 AND ((NEW.role='user' AND json(NEW.content_json)=json(json_object('question',t.question))) OR (NEW.role='assistant' AND t.status='succeeded' AND json(NEW.content_json)=json(t.reply_json))))
 BEGIN SELECT RAISE(ABORT,'Message must match an immutable turn');END;
CREATE UNIQUE INDEX idx_assistant_one_active ON assistant_turns(conversation_id) WHERE status IN ('queued','running');
CREATE INDEX idx_assistant_dispatch ON assistant_turns(status,available_at,firm_id,company_id,created_at,id);
CREATE INDEX idx_telemetry_assistant_turns ON assistant_turns(firm_id,company_id,created_at DESC,id DESC);
CREATE INDEX batch2_assistant_due ON assistant_turns(status,available_at,firm_id,company_id,created_at,id);
CREATE TRIGGER assistant_turn_identity BEFORE UPDATE ON assistant_turns WHEN
 NEW.id<>OLD.id OR NEW.conversation_id<>OLD.conversation_id OR NEW.firm_id<>OLD.firm_id OR NEW.company_id<>OLD.company_id OR NEW.created_by<>OLD.created_by OR NEW.kind<>OLD.kind OR NEW.provider<>OLD.provider OR NEW.model<>OLD.model OR NEW.expected_scope_version<>OLD.expected_scope_version OR NEW.question<>OLD.question OR NEW.input_fingerprint<>OLD.input_fingerprint OR NEW.model_fingerprint<>OLD.model_fingerprint OR NEW.snapshot_json<>OLD.snapshot_json OR NEW.history_json<>OLD.history_json OR NEW.request_key<>OLD.request_key OR NEW.request_fingerprint<>OLD.request_fingerprint OR NEW.created_at<>OLD.created_at OR (OLD.sent_at IS NOT NULL AND NEW.sent_at IS NOT OLD.sent_at) OR (OLD.answered_locally=1 AND NEW.answered_locally<>1)
 BEGIN SELECT RAISE(ABORT,'Turn input and send marker are immutable');END;
CREATE TRIGGER assistant_turn_no_delete BEFORE DELETE ON assistant_turns BEGIN SELECT RAISE(ABORT,'Conversation history cannot be deleted');END;
CREATE TRIGGER ops_dirty_assistant_turns_insert AFTER INSERT ON assistant_turns BEGIN
 INSERT INTO ops_company_dirty(firm_id,company_id,dirty_at) SELECT NEW.firm_id,NEW.company_id,strftime('%Y-%m-%dT%H:%M:%f+00:00','now') WHERE 1
 ON CONFLICT(firm_id,company_id) DO UPDATE SET revision=ops_company_dirty.revision+1;
 INSERT INTO ops_company_refresh(firm_id,company_id,next_due_at) SELECT NEW.firm_id,NEW.company_id,strftime('%Y-%m-%dT%H:%M:%f+00:00','now') WHERE 1 ON CONFLICT(firm_id,company_id) DO NOTHING;
END;
CREATE TRIGGER ops_dirty_assistant_turns_update AFTER UPDATE ON assistant_turns BEGIN
 INSERT INTO ops_company_dirty(firm_id,company_id,dirty_at) SELECT NEW.firm_id,NEW.company_id,strftime('%Y-%m-%dT%H:%M:%f+00:00','now') WHERE 1
 ON CONFLICT(firm_id,company_id) DO UPDATE SET revision=ops_company_dirty.revision+1;
 INSERT INTO ops_company_refresh(firm_id,company_id,next_due_at) SELECT NEW.firm_id,NEW.company_id,strftime('%Y-%m-%dT%H:%M:%f+00:00','now') WHERE 1 ON CONFLICT(firm_id,company_id) DO NOTHING;
END;
