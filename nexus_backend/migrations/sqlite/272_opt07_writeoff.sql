-- compatibility: incremental
-- OPT07 银行、回单、合同与往来核销（SQLite 镜像 366_opt07_writeoff.sql）。
-- 四种独立事实分别落字段：回单↔流水匹配（receipts/match_status）、银行分录关联
-- （bank_link_voucher_line_id / bank_statement_lines.matched_voucher_line_id）、
-- 往来核销（writeoff_allocations → subledger_allocations）、凭证复核与过账
-- （voucher_status / voucher_review_request_id / voucher_id）。不新增记账实现。

CREATE TABLE IF NOT EXISTS writeoff_bank_files(
 id TEXT PRIMARY KEY,
 firm_id TEXT NOT NULL,
 company_id TEXT NOT NULL,
 book_id TEXT NOT NULL,
 bank TEXT NOT NULL CHECK(bank IN('chengdu_bank','icbc')),
 kind TEXT NOT NULL CHECK(kind IN('bank_receipt','bank_statement')),
 filename TEXT NOT NULL,
 sha256 TEXT NOT NULL CHECK(length(sha256)=64),
 idempotency_key TEXT NOT NULL,
 total_rows INTEGER NOT NULL DEFAULT 0,
 imported_rows INTEGER NOT NULL DEFAULT 0,
 duplicate_rows INTEGER NOT NULL DEFAULT 0,
 rejected_rows INTEGER NOT NULL DEFAULT 0,
 exception_count INTEGER NOT NULL DEFAULT 0,
 reason TEXT NOT NULL,
 created_by TEXT NOT NULL REFERENCES users(id),
 created_at TEXT NOT NULL,
 UNIQUE(firm_id,company_id,idempotency_key),
 UNIQUE(firm_id,company_id,book_id,kind,sha256),
 FOREIGN KEY(book_id,firm_id,company_id) REFERENCES books(id,firm_id,company_id)
);

CREATE TABLE IF NOT EXISTS writeoff_receipts(
 id TEXT PRIMARY KEY,
 firm_id TEXT NOT NULL,
 company_id TEXT NOT NULL,
 book_id TEXT NOT NULL,
 bank TEXT NOT NULL,
 external_key TEXT NOT NULL,
 receipt_no TEXT NOT NULL,
 trade_date TEXT NOT NULL,
 direction TEXT NOT NULL CHECK(direction IN('in','out')),
 our_name TEXT NOT NULL,
 our_account TEXT NOT NULL,
 counterparty_name TEXT NOT NULL,
 counterparty_account TEXT NOT NULL,
 amount_cents INTEGER NOT NULL CHECK(amount_cents>0),
 purpose TEXT NOT NULL DEFAULT '',
 summary TEXT NOT NULL DEFAULT '',
 contract_no TEXT NOT NULL DEFAULT '',
 source_file_id TEXT NOT NULL REFERENCES writeoff_bank_files(id),
 source_row INTEGER NOT NULL,
 state TEXT NOT NULL DEFAULT 'unmatched'
  CHECK(state IN('unmatched','ambiguous','matched','exception')),
 matched_line_id TEXT REFERENCES bank_statement_lines(id),
 matched_by TEXT REFERENCES users(id),
 matched_at TEXT,
 created_by TEXT NOT NULL REFERENCES users(id),
 created_at TEXT NOT NULL,
 UNIQUE(firm_id,company_id,bank,external_key),
 FOREIGN KEY(book_id,firm_id,company_id) REFERENCES books(id,firm_id,company_id)
);
CREATE INDEX IF NOT EXISTS idx_writeoff_receipts_scope
 ON writeoff_receipts(book_id,state,trade_date);

CREATE TABLE IF NOT EXISTS writeoff_statement_meta(
 line_id TEXT PRIMARY KEY REFERENCES bank_statement_lines(id),
 firm_id TEXT NOT NULL,
 company_id TEXT NOT NULL,
 book_id TEXT NOT NULL,
 bank TEXT NOT NULL,
 our_name TEXT NOT NULL,
 our_account TEXT NOT NULL,
 serial_no TEXT NOT NULL,
 trade_date TEXT NOT NULL,
 direction TEXT NOT NULL CHECK(direction IN('in','out')),
 amount_cents INTEGER NOT NULL CHECK(amount_cents>0),
 signed_cents INTEGER NOT NULL CHECK(signed_cents<>0),
 balance_cents INTEGER,
 counterparty_name TEXT NOT NULL DEFAULT '',
 counterparty_account TEXT NOT NULL DEFAULT '',
 summary TEXT NOT NULL DEFAULT '',
 purpose TEXT NOT NULL DEFAULT '',
 contract_no TEXT NOT NULL DEFAULT '',
 receipt_ref TEXT NOT NULL DEFAULT '',
 external_key TEXT NOT NULL,
 source_file_id TEXT NOT NULL REFERENCES writeoff_bank_files(id),
 source_row INTEGER NOT NULL,
 created_by TEXT NOT NULL REFERENCES users(id),
 created_at TEXT NOT NULL,
 UNIQUE(firm_id,company_id,book_id,bank,external_key),
 UNIQUE(source_file_id,source_row),
 FOREIGN KEY(book_id,firm_id,company_id) REFERENCES books(id,firm_id,company_id)
);
CREATE INDEX IF NOT EXISTS idx_writeoff_statement_meta_scope
 ON writeoff_statement_meta(book_id,trade_date);

CREATE TABLE IF NOT EXISTS writeoff_orders(
 id TEXT PRIMARY KEY,
 firm_id TEXT NOT NULL,
 company_id TEXT NOT NULL,
 book_id TEXT NOT NULL,
 order_no TEXT NOT NULL,
 scenario TEXT NOT NULL CHECK(scenario IN(
  'rent_multi_month','multi_vehicle','many_to_one','partial_collection',
  'deposit_offset','refund','waiver','same_name_same_amount',
  'duplicate_receipt','cross_period','duplicate_confirm','other')),
 counterparty_name TEXT NOT NULL,
 counterparty_id TEXT,
 contract_no TEXT NOT NULL DEFAULT '',
 source_type TEXT NOT NULL CHECK(source_type IN('receipt','statement_line','deposit','manual')),
 receipt_id TEXT REFERENCES writeoff_receipts(id),
 bank_line_id TEXT REFERENCES bank_statement_lines(id),
 existing_voucher_id TEXT REFERENCES vouchers(id),
 total_cents INTEGER NOT NULL CHECK(total_cents>0),
 allocated_cents INTEGER NOT NULL CHECK(allocated_cents>=0),
 unallocated_cents INTEGER NOT NULL CHECK(unallocated_cents>=0),
 suggestion_status TEXT NOT NULL DEFAULT 'pending'
  CHECK(suggestion_status IN('pending','accepted','rejected')),
 writeoff_status TEXT NOT NULL DEFAULT 'open'
  CHECK(writeoff_status IN('open','confirmed','reversed')),
 voucher_status TEXT NOT NULL DEFAULT 'none'
  CHECK(voucher_status IN('none','pending_review','approved','posted')),
 match_status TEXT NOT NULL DEFAULT 'not_applicable'
  CHECK(match_status IN('not_applicable','suggested','confirmed','exception')),
 voucher_review_request_id TEXT,
 voucher_id TEXT REFERENCES vouchers(id),
 bank_link_voucher_line_id TEXT REFERENCES voucher_lines(id),
 voucher_spec_json TEXT,
 suggestion_json TEXT NOT NULL DEFAULT '{}',
 description TEXT NOT NULL DEFAULT '',
 reason TEXT NOT NULL,
 updated_by TEXT REFERENCES users(id),
 updated_at TEXT,
 version INTEGER NOT NULL DEFAULT 1 CHECK(version>=1),
 idempotency_key TEXT NOT NULL,
 request_fingerprint TEXT NOT NULL,
 created_by TEXT NOT NULL REFERENCES users(id),
 created_at TEXT NOT NULL,
 accepted_by TEXT REFERENCES users(id),
 accepted_at TEXT,
 confirmed_by TEXT REFERENCES users(id),
 confirmed_at TEXT,
 reversed_by TEXT REFERENCES users(id),
 reversed_at TEXT,
 reversal_reason TEXT NOT NULL DEFAULT '',
 reversal_id TEXT,
 UNIQUE(book_id,order_no),
 UNIQUE(firm_id,idempotency_key),
 CHECK(allocated_cents + unallocated_cents = total_cents),
 CHECK(writeoff_status <> 'reversed' OR (reversed_at IS NOT NULL AND reversed_by IS NOT NULL)),
 FOREIGN KEY(book_id,firm_id,company_id) REFERENCES books(id,firm_id,company_id)
);
CREATE INDEX IF NOT EXISTS idx_writeoff_orders_scope
 ON writeoff_orders(book_id,writeoff_status,created_at);

CREATE TABLE IF NOT EXISTS writeoff_allocations(
 id TEXT PRIMARY KEY,
 firm_id TEXT NOT NULL,
 company_id TEXT NOT NULL,
 book_id TEXT NOT NULL,
 order_id TEXT NOT NULL REFERENCES writeoff_orders(id),
 item_id TEXT NOT NULL REFERENCES subledger_items(id),
 amount_cents INTEGER NOT NULL CHECK(amount_cents>0),
 remaining_before_cents INTEGER NOT NULL CHECK(remaining_before_cents>=0),
 remaining_after_cents INTEGER NOT NULL CHECK(remaining_after_cents>=0),
 subledger_allocation_id TEXT REFERENCES subledger_allocations(id),
 status TEXT NOT NULL DEFAULT 'planned' CHECK(status IN('planned','confirmed','reversed')),
 reversal_id TEXT,
 created_by TEXT NOT NULL REFERENCES users(id),
 created_at TEXT NOT NULL,
 reversed_at TEXT,
 UNIQUE(order_id,item_id),
 CHECK(remaining_before_cents - remaining_after_cents = amount_cents),
 FOREIGN KEY(book_id,firm_id,company_id) REFERENCES books(id,firm_id,company_id)
);
CREATE INDEX IF NOT EXISTS idx_writeoff_allocations_order
 ON writeoff_allocations(order_id,status);

CREATE TABLE IF NOT EXISTS writeoff_reversals(
 id TEXT PRIMARY KEY,
 firm_id TEXT NOT NULL,
 company_id TEXT NOT NULL,
 book_id TEXT NOT NULL,
 order_id TEXT NOT NULL REFERENCES writeoff_orders(id),
 reason TEXT NOT NULL,
 idempotency_key TEXT NOT NULL,
 request_fingerprint TEXT NOT NULL,
 reversed_allocations_json TEXT NOT NULL DEFAULT '[]',
 created_by TEXT NOT NULL REFERENCES users(id),
 created_at TEXT NOT NULL,
 UNIQUE(firm_id,idempotency_key),
 UNIQUE(order_id),
 FOREIGN KEY(book_id,firm_id,company_id) REFERENCES books(id,firm_id,company_id)
);

CREATE TABLE IF NOT EXISTS writeoff_exceptions(
 id TEXT PRIMARY KEY,
 firm_id TEXT NOT NULL,
 company_id TEXT NOT NULL,
 book_id TEXT NOT NULL,
 kind TEXT NOT NULL,
 dedup_key TEXT NOT NULL,
 pool_item_id TEXT NOT NULL REFERENCES exception_pool_items(id),
 source_type TEXT NOT NULL DEFAULT 'bank_file',
 source_id TEXT NOT NULL,
 detail_json TEXT NOT NULL DEFAULT '{}',
 created_by TEXT NOT NULL REFERENCES users(id),
 created_at TEXT NOT NULL,
 UNIQUE(firm_id,company_id,dedup_key),
 FOREIGN KEY(book_id,firm_id,company_id) REFERENCES books(id,firm_id,company_id)
);
CREATE INDEX IF NOT EXISTS idx_writeoff_exceptions_scope
 ON writeoff_exceptions(book_id,created_at);

CREATE TABLE IF NOT EXISTS writeoff_events(
 id TEXT PRIMARY KEY,
 firm_id TEXT NOT NULL,
 company_id TEXT NOT NULL,
 book_id TEXT NOT NULL,
 order_id TEXT,
 file_id TEXT,
 kind TEXT NOT NULL,
 detail_json TEXT NOT NULL DEFAULT '{}',
 actor_id TEXT NOT NULL REFERENCES users(id),
 created_at TEXT NOT NULL,
 FOREIGN KEY(book_id,firm_id,company_id) REFERENCES books(id,firm_id,company_id)
);
CREATE INDEX IF NOT EXISTS idx_writeoff_events_order
 ON writeoff_events(order_id,created_at);
CREATE INDEX IF NOT EXISTS idx_writeoff_events_scope
 ON writeoff_events(book_id,created_at);

-- 核销单进入统一待办投影：新增或状态变化时把企业标记为脏，由投影刷新器重建。
CREATE TRIGGER IF NOT EXISTS wp_i_writeoff_orders AFTER INSERT ON writeoff_orders BEGIN
 INSERT INTO workspace_projection_state(firm_id,company_id,revision,built_revision,dirty_at)
 VALUES(NEW.firm_id,NEW.company_id,1,0,datetime('now'))
 ON CONFLICT(firm_id,company_id) DO UPDATE SET revision=revision+1,dirty_at=datetime('now');END;
CREATE TRIGGER IF NOT EXISTS wp_u_writeoff_orders AFTER UPDATE ON writeoff_orders BEGIN
 INSERT INTO workspace_projection_state(firm_id,company_id,revision,built_revision,dirty_at)
 VALUES(NEW.firm_id,NEW.company_id,1,0,datetime('now'))
 ON CONFLICT(firm_id,company_id) DO UPDATE SET revision=revision+1,dirty_at=datetime('now');END;
