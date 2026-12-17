-- compatibility: incremental
-- OPT07 银行、回单、合同与往来核销（PostgreSQL 镜像 272_opt07_writeoff.sql）。
-- 四种独立事实分别落字段：回单↔流水匹配、银行分录关联、往来核销、凭证复核与过账。
SET LOCAL search_path=accounting,pg_catalog;

CREATE TABLE IF NOT EXISTS accounting.writeoff_bank_files(
 id TEXT PRIMARY KEY,
 firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
 company_id TEXT NOT NULL REFERENCES accounting.companies(id),
 book_id TEXT NOT NULL REFERENCES accounting.books(id),
 bank TEXT NOT NULL CHECK(bank IN('chengdu_bank','icbc')),
 kind TEXT NOT NULL CHECK(kind IN('bank_receipt','bank_statement')),
 filename TEXT NOT NULL,
 sha256 TEXT NOT NULL CHECK(char_length(sha256)=64),
 idempotency_key TEXT NOT NULL,
 total_rows INTEGER NOT NULL DEFAULT 0,
 imported_rows INTEGER NOT NULL DEFAULT 0,
 duplicate_rows INTEGER NOT NULL DEFAULT 0,
 rejected_rows INTEGER NOT NULL DEFAULT 0,
 exception_count INTEGER NOT NULL DEFAULT 0,
 reason TEXT NOT NULL,
 created_by TEXT NOT NULL REFERENCES accounting.users(id),
 created_at TEXT NOT NULL,
 UNIQUE(firm_id,company_id,idempotency_key),
 UNIQUE(firm_id,company_id,book_id,kind,sha256)
);

CREATE TABLE IF NOT EXISTS accounting.writeoff_receipts(
 id TEXT PRIMARY KEY,
 firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
 company_id TEXT NOT NULL REFERENCES accounting.companies(id),
 book_id TEXT NOT NULL REFERENCES accounting.books(id),
 bank TEXT NOT NULL,
 external_key TEXT NOT NULL,
 receipt_no TEXT NOT NULL,
 trade_date TEXT NOT NULL,
 direction TEXT NOT NULL CHECK(direction IN('in','out')),
 our_name TEXT NOT NULL,
 our_account TEXT NOT NULL,
 counterparty_name TEXT NOT NULL,
 counterparty_account TEXT NOT NULL,
 amount_cents BIGINT NOT NULL CHECK(amount_cents>0),
 purpose TEXT NOT NULL DEFAULT '',
 summary TEXT NOT NULL DEFAULT '',
 contract_no TEXT NOT NULL DEFAULT '',
 source_file_id TEXT NOT NULL REFERENCES accounting.writeoff_bank_files(id),
 source_row INTEGER NOT NULL,
 state TEXT NOT NULL DEFAULT 'unmatched'
  CHECK(state IN('unmatched','ambiguous','matched','exception')),
 matched_line_id TEXT REFERENCES accounting.bank_statement_lines(id),
 matched_by TEXT REFERENCES accounting.users(id),
 matched_at TEXT,
 created_by TEXT NOT NULL REFERENCES accounting.users(id),
 created_at TEXT NOT NULL,
 UNIQUE(firm_id,company_id,bank,external_key)
);
CREATE INDEX IF NOT EXISTS idx_writeoff_receipts_scope
 ON accounting.writeoff_receipts(book_id,state,trade_date);

CREATE TABLE IF NOT EXISTS accounting.writeoff_statement_meta(
 line_id TEXT PRIMARY KEY REFERENCES accounting.bank_statement_lines(id),
 firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
 company_id TEXT NOT NULL REFERENCES accounting.companies(id),
 book_id TEXT NOT NULL REFERENCES accounting.books(id),
 bank TEXT NOT NULL,
 our_name TEXT NOT NULL,
 our_account TEXT NOT NULL,
 serial_no TEXT NOT NULL,
 trade_date TEXT NOT NULL,
 direction TEXT NOT NULL CHECK(direction IN('in','out')),
 amount_cents BIGINT NOT NULL CHECK(amount_cents>0),
 signed_cents BIGINT NOT NULL CHECK(signed_cents<>0),
 balance_cents BIGINT,
 counterparty_name TEXT NOT NULL DEFAULT '',
 counterparty_account TEXT NOT NULL DEFAULT '',
 summary TEXT NOT NULL DEFAULT '',
 purpose TEXT NOT NULL DEFAULT '',
 contract_no TEXT NOT NULL DEFAULT '',
 receipt_ref TEXT NOT NULL DEFAULT '',
 external_key TEXT NOT NULL,
 source_file_id TEXT NOT NULL REFERENCES accounting.writeoff_bank_files(id),
 source_row INTEGER NOT NULL,
 created_by TEXT NOT NULL REFERENCES accounting.users(id),
 created_at TEXT NOT NULL,
 UNIQUE(firm_id,company_id,book_id,bank,external_key),
 UNIQUE(source_file_id,source_row)
);
CREATE INDEX IF NOT EXISTS idx_writeoff_statement_meta_scope
 ON accounting.writeoff_statement_meta(book_id,trade_date);

CREATE TABLE IF NOT EXISTS accounting.writeoff_orders(
 id TEXT PRIMARY KEY,
 firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
 company_id TEXT NOT NULL REFERENCES accounting.companies(id),
 book_id TEXT NOT NULL REFERENCES accounting.books(id),
 order_no TEXT NOT NULL,
 scenario TEXT NOT NULL CHECK(scenario IN(
  'rent_multi_month','multi_vehicle','many_to_one','partial_collection',
  'deposit_offset','refund','waiver','same_name_same_amount',
  'duplicate_receipt','cross_period','duplicate_confirm','other')),
 counterparty_name TEXT NOT NULL,
 counterparty_id TEXT,
 contract_no TEXT NOT NULL DEFAULT '',
 source_type TEXT NOT NULL CHECK(source_type IN('receipt','statement_line','deposit','manual')),
 receipt_id TEXT REFERENCES accounting.writeoff_receipts(id),
 bank_line_id TEXT REFERENCES accounting.bank_statement_lines(id),
 existing_voucher_id TEXT REFERENCES accounting.vouchers(id),
 total_cents BIGINT NOT NULL CHECK(total_cents>0),
 allocated_cents BIGINT NOT NULL CHECK(allocated_cents>=0),
 unallocated_cents BIGINT NOT NULL CHECK(unallocated_cents>=0),
 suggestion_status TEXT NOT NULL DEFAULT 'pending'
  CHECK(suggestion_status IN('pending','accepted','rejected')),
 writeoff_status TEXT NOT NULL DEFAULT 'open'
  CHECK(writeoff_status IN('open','confirmed','reversed')),
 voucher_status TEXT NOT NULL DEFAULT 'none'
  CHECK(voucher_status IN('none','pending_review','approved','posted')),
 match_status TEXT NOT NULL DEFAULT 'not_applicable'
  CHECK(match_status IN('not_applicable','suggested','confirmed','exception')),
 voucher_review_request_id TEXT,
 voucher_id TEXT REFERENCES accounting.vouchers(id),
 bank_link_voucher_line_id TEXT REFERENCES accounting.voucher_lines(id),
 voucher_spec_json TEXT,
 suggestion_json TEXT NOT NULL DEFAULT '{}',
 description TEXT NOT NULL DEFAULT '',
 reason TEXT NOT NULL,
 updated_by TEXT REFERENCES accounting.users(id),
 updated_at TEXT,
 version INTEGER NOT NULL DEFAULT 1 CHECK(version>=1),
 idempotency_key TEXT NOT NULL,
 request_fingerprint TEXT NOT NULL,
 created_by TEXT NOT NULL REFERENCES accounting.users(id),
 created_at TEXT NOT NULL,
 accepted_by TEXT REFERENCES accounting.users(id),
 accepted_at TEXT,
 confirmed_by TEXT REFERENCES accounting.users(id),
 confirmed_at TEXT,
 reversed_by TEXT REFERENCES accounting.users(id),
 reversed_at TEXT,
 reversal_reason TEXT NOT NULL DEFAULT '',
 reversal_id TEXT,
 UNIQUE(book_id,order_no),
 UNIQUE(firm_id,idempotency_key),
 CHECK(allocated_cents + unallocated_cents = total_cents),
 CHECK(writeoff_status <> 'reversed' OR (reversed_at IS NOT NULL AND reversed_by IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS idx_writeoff_orders_scope
 ON accounting.writeoff_orders(book_id,writeoff_status,created_at);

CREATE TABLE IF NOT EXISTS accounting.writeoff_allocations(
 id TEXT PRIMARY KEY,
 firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
 company_id TEXT NOT NULL REFERENCES accounting.companies(id),
 book_id TEXT NOT NULL REFERENCES accounting.books(id),
 order_id TEXT NOT NULL REFERENCES accounting.writeoff_orders(id),
 item_id TEXT NOT NULL REFERENCES accounting.subledger_items(id),
 amount_cents BIGINT NOT NULL CHECK(amount_cents>0),
 remaining_before_cents BIGINT NOT NULL CHECK(remaining_before_cents>=0),
 remaining_after_cents BIGINT NOT NULL CHECK(remaining_after_cents>=0),
 subledger_allocation_id TEXT REFERENCES accounting.subledger_allocations(id),
 status TEXT NOT NULL DEFAULT 'planned' CHECK(status IN('planned','confirmed','reversed')),
 reversal_id TEXT,
 created_by TEXT NOT NULL REFERENCES accounting.users(id),
 created_at TEXT NOT NULL,
 reversed_at TEXT,
 UNIQUE(order_id,item_id),
 CHECK(remaining_before_cents - remaining_after_cents = amount_cents)
);
CREATE INDEX IF NOT EXISTS idx_writeoff_allocations_order
 ON accounting.writeoff_allocations(order_id,status);

CREATE TABLE IF NOT EXISTS accounting.writeoff_reversals(
 id TEXT PRIMARY KEY,
 firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
 company_id TEXT NOT NULL REFERENCES accounting.companies(id),
 book_id TEXT NOT NULL REFERENCES accounting.books(id),
 order_id TEXT NOT NULL REFERENCES accounting.writeoff_orders(id),
 reason TEXT NOT NULL,
 idempotency_key TEXT NOT NULL,
 request_fingerprint TEXT NOT NULL,
 reversed_allocations_json TEXT NOT NULL DEFAULT '[]',
 created_by TEXT NOT NULL REFERENCES accounting.users(id),
 created_at TEXT NOT NULL,
 UNIQUE(firm_id,idempotency_key),
 UNIQUE(order_id)
);

CREATE TABLE IF NOT EXISTS accounting.writeoff_exceptions(
 id TEXT PRIMARY KEY,
 firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
 company_id TEXT NOT NULL REFERENCES accounting.companies(id),
 book_id TEXT NOT NULL REFERENCES accounting.books(id),
 kind TEXT NOT NULL,
 dedup_key TEXT NOT NULL,
 pool_item_id TEXT NOT NULL REFERENCES accounting.exception_pool_items(id),
 source_type TEXT NOT NULL DEFAULT 'bank_file',
 source_id TEXT NOT NULL,
 detail_json TEXT NOT NULL DEFAULT '{}',
 created_by TEXT NOT NULL REFERENCES accounting.users(id),
 created_at TEXT NOT NULL,
 UNIQUE(firm_id,company_id,dedup_key)
);
CREATE INDEX IF NOT EXISTS idx_writeoff_exceptions_scope
 ON accounting.writeoff_exceptions(book_id,created_at);

CREATE TABLE IF NOT EXISTS accounting.writeoff_events(
 id TEXT PRIMARY KEY,
 firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
 company_id TEXT NOT NULL REFERENCES accounting.companies(id),
 book_id TEXT NOT NULL REFERENCES accounting.books(id),
 order_id TEXT,
 file_id TEXT,
 kind TEXT NOT NULL,
 detail_json TEXT NOT NULL DEFAULT '{}',
 actor_id TEXT NOT NULL REFERENCES accounting.users(id),
 created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_writeoff_events_order
 ON accounting.writeoff_events(order_id,created_at);
CREATE INDEX IF NOT EXISTS idx_writeoff_events_scope
 ON accounting.writeoff_events(book_id,created_at);

-- RLS：仅 accounting_app 可读写，按账套授权；不开放删除。
ALTER TABLE accounting.writeoff_bank_files ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.writeoff_bank_files FORCE ROW LEVEL SECURITY;
ALTER TABLE accounting.writeoff_receipts ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.writeoff_receipts FORCE ROW LEVEL SECURITY;
ALTER TABLE accounting.writeoff_statement_meta ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.writeoff_statement_meta FORCE ROW LEVEL SECURITY;
ALTER TABLE accounting.writeoff_orders ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.writeoff_orders FORCE ROW LEVEL SECURITY;
ALTER TABLE accounting.writeoff_allocations ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.writeoff_allocations FORCE ROW LEVEL SECURITY;
ALTER TABLE accounting.writeoff_reversals ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.writeoff_reversals FORCE ROW LEVEL SECURITY;
ALTER TABLE accounting.writeoff_exceptions ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.writeoff_exceptions FORCE ROW LEVEL SECURITY;
ALTER TABLE accounting.writeoff_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.writeoff_events FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS writeoff_bank_files_read ON accounting.writeoff_bank_files;
CREATE POLICY writeoff_bank_files_read ON accounting.writeoff_bank_files
 FOR SELECT TO accounting_app
 USING (firm_id = accounting.actor_firm() AND accounting.book_allowed(book_id));
DROP POLICY IF EXISTS writeoff_bank_files_insert ON accounting.writeoff_bank_files;
CREATE POLICY writeoff_bank_files_insert ON accounting.writeoff_bank_files
 FOR INSERT TO accounting_app
 WITH CHECK (firm_id = accounting.actor_firm() AND accounting.book_allowed(book_id, true)
  AND created_by = accounting.actor_user());
DROP POLICY IF EXISTS writeoff_bank_files_update ON accounting.writeoff_bank_files;
CREATE POLICY writeoff_bank_files_update ON accounting.writeoff_bank_files
 FOR UPDATE TO accounting_app
 USING (firm_id = accounting.actor_firm() AND accounting.book_allowed(book_id, true))
 WITH CHECK (firm_id = accounting.actor_firm() AND accounting.book_allowed(book_id, true));

DROP POLICY IF EXISTS writeoff_receipts_read ON accounting.writeoff_receipts;
CREATE POLICY writeoff_receipts_read ON accounting.writeoff_receipts
 FOR SELECT TO accounting_app
 USING (firm_id = accounting.actor_firm() AND accounting.book_allowed(book_id));
DROP POLICY IF EXISTS writeoff_receipts_insert ON accounting.writeoff_receipts;
CREATE POLICY writeoff_receipts_insert ON accounting.writeoff_receipts
 FOR INSERT TO accounting_app
 WITH CHECK (firm_id = accounting.actor_firm() AND accounting.book_allowed(book_id, true)
  AND created_by = accounting.actor_user());
DROP POLICY IF EXISTS writeoff_receipts_update ON accounting.writeoff_receipts;
CREATE POLICY writeoff_receipts_update ON accounting.writeoff_receipts
 FOR UPDATE TO accounting_app
 USING (firm_id = accounting.actor_firm() AND accounting.book_allowed(book_id, true))
 WITH CHECK (firm_id = accounting.actor_firm() AND accounting.book_allowed(book_id, true));

DROP POLICY IF EXISTS writeoff_statement_meta_read ON accounting.writeoff_statement_meta;
CREATE POLICY writeoff_statement_meta_read ON accounting.writeoff_statement_meta
 FOR SELECT TO accounting_app
 USING (firm_id = accounting.actor_firm() AND accounting.book_allowed(book_id));
DROP POLICY IF EXISTS writeoff_statement_meta_insert ON accounting.writeoff_statement_meta;
CREATE POLICY writeoff_statement_meta_insert ON accounting.writeoff_statement_meta
 FOR INSERT TO accounting_app
 WITH CHECK (firm_id = accounting.actor_firm() AND accounting.book_allowed(book_id, true)
  AND created_by = accounting.actor_user());
DROP POLICY IF EXISTS writeoff_statement_meta_update ON accounting.writeoff_statement_meta;
CREATE POLICY writeoff_statement_meta_update ON accounting.writeoff_statement_meta
 FOR UPDATE TO accounting_app
 USING (firm_id = accounting.actor_firm() AND accounting.book_allowed(book_id, true))
 WITH CHECK (firm_id = accounting.actor_firm() AND accounting.book_allowed(book_id, true));

DROP POLICY IF EXISTS writeoff_orders_read ON accounting.writeoff_orders;
CREATE POLICY writeoff_orders_read ON accounting.writeoff_orders
 FOR SELECT TO accounting_app
 USING (firm_id = accounting.actor_firm() AND accounting.book_allowed(book_id));
DROP POLICY IF EXISTS writeoff_orders_insert ON accounting.writeoff_orders;
CREATE POLICY writeoff_orders_insert ON accounting.writeoff_orders
 FOR INSERT TO accounting_app
 WITH CHECK (firm_id = accounting.actor_firm() AND accounting.book_allowed(book_id, true)
  AND created_by = accounting.actor_user());
DROP POLICY IF EXISTS writeoff_orders_update ON accounting.writeoff_orders;
CREATE POLICY writeoff_orders_update ON accounting.writeoff_orders
 FOR UPDATE TO accounting_app
 USING (firm_id = accounting.actor_firm() AND accounting.book_allowed(book_id, true))
 WITH CHECK (firm_id = accounting.actor_firm() AND accounting.book_allowed(book_id, true));

DROP POLICY IF EXISTS writeoff_allocations_read ON accounting.writeoff_allocations;
CREATE POLICY writeoff_allocations_read ON accounting.writeoff_allocations
 FOR SELECT TO accounting_app
 USING (firm_id = accounting.actor_firm() AND accounting.book_allowed(book_id));
DROP POLICY IF EXISTS writeoff_allocations_insert ON accounting.writeoff_allocations;
CREATE POLICY writeoff_allocations_insert ON accounting.writeoff_allocations
 FOR INSERT TO accounting_app
 WITH CHECK (firm_id = accounting.actor_firm() AND accounting.book_allowed(book_id, true)
  AND created_by = accounting.actor_user());
DROP POLICY IF EXISTS writeoff_allocations_update ON accounting.writeoff_allocations;
CREATE POLICY writeoff_allocations_update ON accounting.writeoff_allocations
 FOR UPDATE TO accounting_app
 USING (firm_id = accounting.actor_firm() AND accounting.book_allowed(book_id, true))
 WITH CHECK (firm_id = accounting.actor_firm() AND accounting.book_allowed(book_id, true));

DROP POLICY IF EXISTS writeoff_reversals_read ON accounting.writeoff_reversals;
CREATE POLICY writeoff_reversals_read ON accounting.writeoff_reversals
 FOR SELECT TO accounting_app
 USING (firm_id = accounting.actor_firm() AND accounting.book_allowed(book_id));
DROP POLICY IF EXISTS writeoff_reversals_insert ON accounting.writeoff_reversals;
CREATE POLICY writeoff_reversals_insert ON accounting.writeoff_reversals
 FOR INSERT TO accounting_app
 WITH CHECK (firm_id = accounting.actor_firm() AND accounting.book_allowed(book_id, true)
  AND created_by = accounting.actor_user());

DROP POLICY IF EXISTS writeoff_exceptions_read ON accounting.writeoff_exceptions;
CREATE POLICY writeoff_exceptions_read ON accounting.writeoff_exceptions
 FOR SELECT TO accounting_app
 USING (firm_id = accounting.actor_firm() AND accounting.book_allowed(book_id));
DROP POLICY IF EXISTS writeoff_exceptions_insert ON accounting.writeoff_exceptions;
CREATE POLICY writeoff_exceptions_insert ON accounting.writeoff_exceptions
 FOR INSERT TO accounting_app
 WITH CHECK (firm_id = accounting.actor_firm() AND accounting.book_allowed(book_id, true)
  AND created_by = accounting.actor_user());

DROP POLICY IF EXISTS writeoff_events_read ON accounting.writeoff_events;
CREATE POLICY writeoff_events_read ON accounting.writeoff_events
 FOR SELECT TO accounting_app
 USING (firm_id = accounting.actor_firm() AND accounting.book_allowed(book_id));
DROP POLICY IF EXISTS writeoff_events_insert ON accounting.writeoff_events;
CREATE POLICY writeoff_events_insert ON accounting.writeoff_events
 FOR INSERT TO accounting_app
 WITH CHECK (firm_id = accounting.actor_firm() AND accounting.book_allowed(book_id, true)
  AND actor_id = accounting.actor_user());

REVOKE ALL ON accounting.writeoff_bank_files, accounting.writeoff_receipts,
  accounting.writeoff_statement_meta, accounting.writeoff_orders,
  accounting.writeoff_allocations, accounting.writeoff_reversals,
  accounting.writeoff_exceptions, accounting.writeoff_events
  FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT, UPDATE ON accounting.writeoff_bank_files, accounting.writeoff_receipts,
  accounting.writeoff_statement_meta, accounting.writeoff_orders,
  accounting.writeoff_allocations, accounting.writeoff_reversals,
  accounting.writeoff_exceptions, accounting.writeoff_events TO accounting_app;

-- 投影刷新身份只读核销单；应用用户通过新增策略读取 writeoff 投影行
-- （090 的 workspace_projection_read 按 kind 白名单判定，新 kind 需独立策略）。
GRANT SELECT ON accounting.writeoff_orders TO accounting_projection;
DROP POLICY IF EXISTS writeoff_projection_source_read ON accounting.writeoff_orders;
CREATE POLICY writeoff_projection_source_read ON accounting.writeoff_orders
 FOR SELECT TO accounting_projection USING (true);
DROP POLICY IF EXISTS writeoff_projection_read ON accounting.workspace_task_projections;
CREATE POLICY writeoff_projection_read ON accounting.workspace_task_projections
 FOR SELECT TO accounting_app
 USING (firm_id = accounting.actor_firm() AND kind = 'writeoff'
  AND accounting.book_allowed(book_id));

-- 核销单进入统一待办投影：写入/状态变化时把企业标记为脏（专用函数，不接受其他来源）。
CREATE OR REPLACE FUNCTION accounting.opt07_writeoff_projection_bump() RETURNS TRIGGER
LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog,accounting,pg_temp AS $bump$
DECLARE
 value JSONB;
 target_firm TEXT;
 target_company TEXT;
BEGIN
 IF TG_TABLE_SCHEMA<>'accounting' OR TG_LEVEL<>'ROW' OR TG_WHEN<>'AFTER'
 OR TG_NAME<>'opt07_writeoff_projection_bump' OR TG_NARGS<>0
 OR TG_OP<>ALL(ARRAY['INSERT','UPDATE','DELETE'])
 OR TG_TABLE_NAME<>'writeoff_orders'
 OR TG_RELID IS DISTINCT FROM to_regclass('accounting.writeoff_orders') THEN
  RAISE EXCEPTION 'Untrusted writeoff projection trigger source' USING ERRCODE='42501';
 END IF;
 value:=CASE WHEN TG_OP='DELETE' THEN to_jsonb(OLD) ELSE to_jsonb(NEW) END;
 target_firm:=value->>'firm_id';
 target_company:=value->>'company_id';
 IF target_firm IS NULL OR target_company IS NULL THEN RETURN coalesce(NEW,OLD); END IF;
 IF NOT EXISTS(SELECT 1 FROM accounting.firm_clients fc
  WHERE fc.firm_id=target_firm AND fc.company_id=target_company) THEN
  RETURN coalesce(NEW,OLD);
 END IF;
 INSERT INTO accounting.workspace_projection_state(firm_id,company_id,revision,built_revision,dirty_at)
  VALUES(target_firm,target_company,1,0,
   to_char(now() AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"+00:00"'))
  ON CONFLICT(firm_id,company_id) DO UPDATE
   SET revision=accounting.workspace_projection_state.revision+1,dirty_at=EXCLUDED.dirty_at;
 RETURN coalesce(NEW,OLD);
END $bump$;

REVOKE ALL ON FUNCTION accounting.opt07_writeoff_projection_bump()
 FROM PUBLIC, accounting_app, accounting_worker, accounting_projection;
DROP TRIGGER IF EXISTS opt07_writeoff_projection_bump ON accounting.writeoff_orders;
CREATE TRIGGER opt07_writeoff_projection_bump
 AFTER INSERT OR UPDATE OR DELETE ON accounting.writeoff_orders
 FOR EACH ROW EXECUTE FUNCTION accounting.opt07_writeoff_projection_bump();
