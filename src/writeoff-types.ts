export type WriteoffDirection = 'in' | 'out';
export type WriteoffSourceType = 'receipt' | 'statement_line' | 'deposit' | 'manual';
export type WriteoffScenario =
  | 'rent_multi_month'
  | 'multi_vehicle'
  | 'many_to_one'
  | 'partial_collection'
  | 'deposit_offset'
  | 'refund'
  | 'waiver'
  | 'same_name_same_amount'
  | 'duplicate_receipt'
  | 'cross_period'
  | 'duplicate_confirm'
  | 'other';

export type WriteoffBankFormat = {
  label: string;
  headers: string[];
  required: string[];
  receipt_ref_field: string;
};

export type WriteoffBankMeta = {
  bank: string;
  name: string;
  verification_status: string;
  fictional_notice: string;
  pending_verification: string[];
  formats: { bank_receipt: WriteoffBankFormat; bank_statement: WriteoffBankFormat };
};

export type WriteoffBankAccount = {
  id: string;
  firm_id?: string;
  company_id?: string;
  book_id?: string;
  name: string;
  currency?: string;
  active?: boolean | number;
  ledger_account_id?: string;
  ledger_account_version?: number;
  aux_json?: string;
  created_by?: string;
  created_at?: string;
};

export type WriteoffReceiptCandidate = {
  line_id: string;
  line_date: string;
  amount_cents: number;
  amount: string;
  counterparty_name: string;
  counterparty_account: string;
  serial_no: string;
  receipt_ref: string;
  contract_no: string;
  bank: string;
  source_file_id: string;
  score: number;
  reasons: string[];
};

export type WriteoffReceipt = {
  id: string;
  firm_id?: string;
  company_id?: string;
  book_id: string;
  bank: string;
  external_key?: string;
  receipt_no: string;
  trade_date: string;
  direction: WriteoffDirection;
  our_name?: string;
  our_account?: string;
  counterparty_name: string;
  counterparty_account: string;
  amount_cents: number;
  amount: string;
  purpose?: string;
  summary?: string;
  contract_no: string;
  source_file_id: string;
  source_row: number;
  state: 'unmatched' | 'ambiguous' | 'matched' | 'exception';
  matched_line_id?: string;
  matched_order_id?: string;
  matched_at?: string;
  created_by?: string;
  created_at: string;
  candidates: WriteoffReceiptCandidate[];
  candidate_count: number;
  match_state: 'unique' | 'ambiguous' | 'none' | 'matched';
};

export type WriteoffStatementLine = {
  line_id: string;
  id: string;
  book_id: string;
  period: string;
  line_date: string;
  description?: string;
  amount_cents: number;
  amount: string;
  status: 'unmatched' | 'matched' | 'excluded';
  matched_voucher_line_id?: string;
  bank_account_id?: string;
  external_ref?: string;
  source: string;
  bank: string;
  serial_no: string;
  trade_date: string;
  direction: WriteoffDirection;
  counterparty_name: string;
  counterparty_account: string;
  summary: string;
  purpose?: string;
  contract_no: string;
  receipt_ref: string;
  source_file_id?: string;
  linked_receipt_ids: string[];
  matched_receipt_count: number;
};

export type WriteoffOpenItem = {
  id: string;
  kind: string;
  status: string;
  counterparty_id: string;
  counterparty_name: string;
  control_account_id: string;
  control_account_version: number;
  original_date: string;
  due_date: string;
  period: string;
  amount_cents: number;
  amount: string;
  allocated_cents: number;
  remaining_cents: number;
  remaining: string;
};

export type WriteoffOrderSummary = {
  id: string;
  order_no: string;
  book_id: string;
  scenario: string;
  counterparty_name: string;
  counterparty_id: string;
  contract_no: string;
  source_type: string;
  receipt_id: string;
  bank_line_id: string;
  existing_voucher_id: string;
  voucher_id: string;
  total_cents: number;
  total: string;
  allocated_cents: number;
  allocated: string;
  unallocated_cents: number;
  unallocated: string;
  suggestion_status: 'pending' | 'accepted' | 'rejected';
  writeoff_status: 'open' | 'confirmed' | 'reversed';
  voucher_status: 'none' | 'pending_review' | 'approved' | 'posted';
  match_status: 'not_applicable' | 'suggested' | 'confirmed' | 'exception';
  bank_link_voucher_line_id: string;
  version: number;
  created_by: string;
  created_at: string;
  updated_at: string;
};

export type WriteoffOrderAllocation = {
  id: string;
  item_id: string;
  item_kind: string;
  item_status: string;
  counterparty_id: string;
  counterparty_name: string;
  control_account_id: string;
  original_date: string;
  due_date: string;
  item_amount_cents: number;
  item_amount: string;
  amount_cents: number;
  amount: string;
  remaining_before_cents: number;
  remaining_before: string;
  remaining_after_cents: number;
  remaining_after: string;
  live_remaining_cents: number;
  live_remaining: string;
  subledger_allocation_id: string;
  status: 'planned' | 'confirmed' | 'reversed';
  reversal_id: string;
  reversed_at: string;
};

export type WriteoffOrderEvent = {
  id: string;
  kind: string;
  detail: Record<string, unknown>;
  actor_id: string;
  created_at: string;
};

export type WriteoffFact = {
  key: string;
  label: string;
  status: string;
  detail: string;
  voucher_line_id?: string;
  voucher_id?: string;
};

export type WriteoffOrder = WriteoffOrderSummary & {
  proxy_check?: {
    document_id: string;
    attachment_id: string;
    version: number;
    confirmed_by: string;
    created_at: string;
    sha256: string;
  } | null;
  firm_id?: string;
  company_id: string;
  description?: string;
  reason: string;
  receipt: WriteoffReceipt | null;
  bank_line: WriteoffStatementLine | null;
  bank_link: {
    voucher_line_id: string;
    voucher_id: string;
    line_no: number;
    code: string;
    name: string;
    debit_cents: number;
    credit_cents: number;
  } | null;
  voucher: {
    id: string;
    voucher_no: string;
    voucher_type: string;
    voucher_date: string;
    period: string;
    description: string;
    status: string;
    posted_by: string;
    posted_at: string;
  } | null;
  existing_voucher: boolean;
  voucher_review: {
    id: string;
    version: number;
    status: string;
    policy_version: number;
    prepared_by: string;
    prepared_at: string;
    reviewed_by: string;
    reviewed_at: string;
    command_key: string;
  } | null;
  suggestion: Partial<WriteoffProposal>;
  allocations: WriteoffOrderAllocation[];
  source_remaining_total_after_cents: number;
  source_remaining_total_after: string;
  facts: {
    receipt_statement_match: WriteoffFact;
    bank_entry_link: WriteoffFact;
    subledger_allocation: WriteoffFact;
    voucher_posting: WriteoffFact;
  };
  events: WriteoffOrderEvent[];
  period_locked: boolean;
  period_problem: string;
  permissions: Record<string, boolean>;
  can_accept: boolean;
  can_reject: boolean;
  can_confirm: boolean;
  can_review_voucher: boolean;
  can_post: boolean;
  can_reverse: boolean;
  actions: {
    key: string;
    label: string;
    enabled: boolean;
    effect: string;
  }[];
  accepted_by?: string;
  accepted_at?: string;
  confirmed_by?: string;
  confirmed_at?: string;
  reversed_by?: string;
  reversed_at?: string;
  reversal_reason?: string;
  reversal_id?: string;
};

export type WriteoffFile = {
  id: string;
  firm_id?: string;
  company_id?: string;
  book_id: string;
  bank: string;
  bank_label: string;
  kind: string;
  kind_label: string;
  filename: string;
  sha256: string;
  idempotency_key?: string;
  total_rows: number;
  imported_rows: number;
  duplicate_rows: number;
  rejected_rows: number;
  exception_count: number;
  reason: string;
  created_by: string;
  created_at: string;
};

export type WriteoffException = {
  id: string;
  firm_id?: string;
  company_id?: string;
  book_id: string;
  kind: string;
  dedup_key: string;
  pool_item_id: string;
  source_type: string;
  source_id: string;
  detail_json?: string;
  detail: Record<string, unknown>;
  created_by: string;
  created_at: string;
  title: string;
  pool_status: string;
  pool_version?: number;
  category: string;
  severity: string;
  source_ref: string;
  assignee_id?: string;
};

export type WriteoffPostedVoucher = {
  id: string;
  voucher_no: string;
  voucher_type: string;
  voucher_date: string;
  description: string;
  bank_lines: {
    id: string;
    line_no: number;
    code: string;
    name: string;
    debit_cents: number;
    credit_cents: number;
    amount_cents: number;
    amount: string;
  }[];
};

export function bankImportKinds(caps?: Record<string, boolean>) {
  const kinds: ('bank_receipt' | 'bank_statement')[] = [];
  if (caps?.edit && caps.register_bank) kinds.push('bank_receipt');
  if (caps?.review && caps.import_statement) kinds.push('bank_statement');
  return kinds;
}

export type WriteoffOverview = {
  receivable_rollforward?: {
    carried_cents: number;
    added_cents: number;
    settled_cents: number;
    cancelled_cents: number;
    remaining_cents: number;
  };
  book_id: string;
  period: string;
  permissions: Record<string, boolean>;
  period_status: string;
  period_locked: boolean;
  receipts: WriteoffReceipt[];
  statement_lines: WriteoffStatementLine[];
  open_items: WriteoffOpenItem[];
  orders: WriteoffOrderSummary[];
  exceptions: WriteoffException[];
  files: WriteoffFile[];
  posted_vouchers: WriteoffPostedVoucher[];
  counts: {
    receipts_total: number;
    receipts_unmatched: number;
    receipts_ambiguous: number;
    receipts_matched: number;
    statements_total: number;
    statements_unmatched: number;
    statements_matched: number;
    open_items: number;
    open_items_truncated?: boolean;
    orders: number;
    exceptions: number;
    exceptions_open: number;
  };
  notes: {
    four_facts: { key: string; label: string; description: string }[];
    existing_voucher: string;
    pending_verification: string;
  };
};

export type WriteoffVoucherDraft = {
  voucher_date: string;
  voucher_type: string;
  description: string;
  lines: {
    account_id: string;
    account_version: number;
    debit: string;
    credit: string;
    source_ref: string;
  }[];
};

export type WriteoffProposalAllocation = {
  overdue_days?: number | null;
  source_contract?: string | null;
  bridge_id?: string;
  source_item_id?: string;
  item_id: string;
  item_kind: string;
  counterparty_id: string;
  counterparty_name: string;
  original_date: string;
  due_date: string;
  remaining_before_cents: number;
  remaining_before: string;
  amount_cents: number;
  amount: string;
  remaining_after_cents: number;
  remaining_after: string;
};

export type WriteoffProposal = {
  receipt_id: string;
  receipt_no: string;
  trade_date: string;
  direction: WriteoffDirection;
  amount_cents: number;
  amount: string;
  counterparty_name: string;
  counterparty_id: string | null;
  contract_no: string;
  source: {
    type: string;
    receipt_id?: string;
    source_file_id?: string;
    source_row?: number;
  };
  match_state: 'unique' | 'ambiguous' | 'none';
  candidates: WriteoffReceiptCandidate[];
  candidate_allocations: WriteoffProposalAllocation[];
  unallocated_cents: number;
  unallocated: string;
  voucher_draft: WriteoffVoucherDraft | null;
  voucher_draft_hint: string;
};

export type WriteoffSuggestionResponse = {
  book_id: string;
  period: string;
  proposals: WriteoffProposal[];
  note: string;
};

export type WriteoffImportResponse = {
  file: WriteoffFile;
  replay: boolean;
  created?: { receipts: string[]; statement_lines: string[] };
  exceptions?: { exception_id: string; pool_item_id: string }[];
};

export type WriteoffVoucherSpecLine = {
  account_id: string;
  account_version: number;
  debit: string;
  credit: string;
  auxiliary_values?: Record<string, string>;
  source_ref: string;
};

export type WriteoffVoucherSpec = {
  voucher_date: string;
  voucher_type: string;
  description: string;
  lines: WriteoffVoucherSpecLine[];
};
