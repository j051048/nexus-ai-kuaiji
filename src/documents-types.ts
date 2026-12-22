import type { AgentNavigationView } from './AgentNavigation';

export const documentTypes = [
  {
    id: 'income_confirmation',
    label: '收入确认单',
    short: '收入确认',
    hint: '合同或服务完成时确认应收与收入',
  },
  {
    id: 'receipt_settlement',
    label: '收款核销单',
    short: '收款核销',
    hint: '银行到账后核销应收',
  },
  {
    id: 'accrual_amortization',
    label: '计提摊销单',
    short: '计提摊销',
    hint: '按期计提费用或摊销成本',
  },
] as const;

export type DocumentType = (typeof documentTypes)[number]['id'];

/** Types that live in the unified document chain and its ledgers. */
export type DocumentChainType = DocumentType | 'arrears_settlement' | 'payment_ledger';

/** A navigation request from a monthly workflow entry (e.g. the close cockpit). */
export type DocumentsJumpTarget = {
  taxReceipt?: string;
  section?: string;
  documentId?: string;
  version?: string;
  fromDesk?: boolean;
  poolItemId?: string;
  tplusTab?: 'batches' | 'receipts';
  /** One-shot search arrival. Selecting a different row must not recreate the page. */
  lookupEntry?: string;
  bookId?: string;
  companyId?: string;
  period?: string;
  documentType?: DocumentChainType;
};

export const documentStatuses = [
  'draft',
  'submitted',
  'approved',
  'rejected',
  'cancelled',
  'reversed',
] as const;

export type DocumentStatus = (typeof documentStatuses)[number];

export const documentStatusLabels: Record<DocumentStatus, string> = {
  draft: '草稿',
  submitted: '待复核',
  approved: '已批准',
  rejected: '已驳回',
  cancelled: '已作废',
  reversed: '已红冲',
};

export const documentActionLabels: Record<string, string> = {
  created: '创建草稿',
  updated: '修改草稿',
  submitted: '提交复核',
  approved: '复核批准',
  rejected: '复核驳回',
  cancelled: '作废',
  reversed: '红冲',
  exception_recorded: '登记异常',
};

export function isDocumentType(value: unknown): value is DocumentType {
  return documentTypes.some((item) => item.id === value);
}

export function isDocumentStatus(value: unknown): value is DocumentStatus {
  return (documentStatuses as readonly string[]).includes(String(value));
}

export function documentTypeLabel(value: string): string {
  const labels: Record<string, string> = {
    income_confirmation: '收入确认单',
    receipt_settlement: '收款核销单',
    accrual_amortization: '计提摊销单',
    arrears_settlement: '欠费结算单',
    payment_ledger: '付款台账',
  };
  return documentTypes.find((item) => item.id === value)?.label ?? labels[value] ?? value;
}

export function documentTypeHint(value: string): string {
  return documentTypes.find((item) => item.id === value)?.hint ?? '';
}

export function documentStatusLabel(value: string): string {
  return isDocumentStatus(value) ? documentStatusLabels[value] : value;
}

export function documentStatusTone(
  status: string,
): 'draft' | 'pending' | 'ok' | 'danger' | 'muted' {
  if (status === 'submitted') return 'pending';
  if (status === 'approved') return 'ok';
  if (status === 'rejected') return 'danger';
  if (status === 'draft') return 'draft';
  return 'muted';
}

export function documentActionLabel(action: string): string {
  return documentActionLabels[action] ?? action;
}

export const documentDirections = ['debit', 'credit'] as const;

export type DocumentDirection = (typeof documentDirections)[number];

export const documentDirectionLabels: Record<DocumentDirection, string> = {
  debit: '借',
  credit: '贷',
};

export function isDocumentDirection(value: unknown): value is DocumentDirection {
  return value === 'debit' || value === 'credit';
}

export function documentDirectionLabel(value: string): string {
  return isDocumentDirection(value) ? documentDirectionLabels[value] : value;
}

export type DocumentActions = {
  edit: boolean;
  submit: boolean;
  approve: boolean;
  reject: boolean;
  cancel: boolean;
};

/** UI affordances mirror the server state machine; the server still decides. */
export function availableDocumentActions(status: string): DocumentActions {
  return {
    edit: status === 'draft',
    submit: status === 'draft' || status === 'rejected',
    approve: status === 'submitted',
    reject: status === 'submitted',
    cancel: status === 'draft' || status === 'submitted' || status === 'rejected',
  };
}

export type DocumentLineDraft = {
  summary: string;
  direction: DocumentDirection;
  account_code: string;
  amount: string;
};

export type DocumentFormDraft = {
  document_type: DocumentType;
  document_date: string;
  summary: string;
  counterparty: string;
  lines: DocumentLineDraft[];
};

export type DocumentLine = {
  id?: string;
  line_no?: number;
  summary: string;
  direction?: DocumentDirection | string;
  direction_label?: string;
  account_code: string;
  amount: string;
  amount_cents?: number;
  payload?: Record<string, unknown>;
};

export type DocumentSummary = {
  id: string;
  firm_id?: string;
  company_id?: string;
  book_id?: string;
  document_type: string;
  document_type_label?: string;
  document_no: string;
  period: string;
  document_date: string;
  summary: string;
  counterparty: string;
  currency?: string;
  total_amount_cents?: number;
  total_amount: string;
  status: DocumentStatus | string;
  status_label?: string;
  version: number;
  reversal_of_id?: string | null;
  line_count?: number;
  created_by?: string;
  created_at?: string;
  updated_by?: string;
  updated_at?: string;
  submitted_by?: string | null;
  submitted_at?: string | null;
  reviewed_by?: string | null;
  reviewed_at?: string | null;
  review_note?: string | null;
  cancelled_by?: string | null;
  cancelled_at?: string | null;
  cancel_reason?: string | null;
};

export type DocumentEvent = {
  id: string;
  sequence: number;
  action: string;
  action_label?: string;
  from_status?: string | null;
  to_status?: string | null;
  actor_id: string;
  actor_firm_id?: string;
  note?: string | null;
  created_at?: string;
};

export function formatDocumentTime(value: string | null | undefined): string {
  if (!value) return '—';
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return value;
  return new Intl.DateTimeFormat('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).format(parsed);
}

export function shortActorLabel(value: string | null | undefined): string {
  if (!value) return '—';
  return value.length > 8 ? `${value.slice(0, 8)}…` : value;
}

export type DocumentDetail = DocumentSummary & {
  lines: DocumentLine[];
  events: DocumentEvent[];
  vouchers?: {
    generation?: DocumentVoucherView;
    reversal?: DocumentVoucherView;
  };
  attachments?: DocumentAttachment[];
  withdrawn_attachments?: DocumentWithdrawnAttachment[];
  exceptions?: DocumentException[];
  source?: DocumentSource;
};

/** P2 B4：异常原因登记类别（与服务端 EXCEPTION_CATEGORIES 保持一致）。 */
export const documentExceptionCategories = [
  { id: 'incomplete', label: '资料不完整' },
  { id: 'amount_mismatch', label: '金额或科目不一致' },
  { id: 'source_missing', label: '原始来源缺失' },
  { id: 'approval_missing', label: '审批或附件缺失' },
  { id: 'other', label: '其他' },
] as const;

export type DocumentExceptionCategory = (typeof documentExceptionCategories)[number]['id'];

export function isDocumentExceptionCategory(value: unknown): value is DocumentExceptionCategory {
  return documentExceptionCategories.some((item) => item.id === value);
}

export function documentExceptionCategoryLabel(value: string): string {
  return documentExceptionCategories.find((item) => item.id === value)?.label ?? value;
}

export type DocumentException = {
  id: string;
  category: string;
  category_label: string;
  reason: string;
  registered_by: string;
  registered_at: string;
};

export type DocumentSource = {
  kind: string;
  kind_label: string;
  record_id: string;
  source_ref: string;
  source_url: string;
  ledger_section: string | null;
  detail: string;
  reversal_of_id?: string | null;
};

/** B4：待办条目是跨账套的单据摘要，附带实时权限标记与所属公司/账套。 */
export type TodoKind = 'review' | 'author';

export type DocumentTodoItem = DocumentSummary & {
  todo_kind: TodoKind | string;
  todo_kind_label?: string;
  company_name?: string;
  book_name?: string;
  period_status?: string;
  can_review: boolean;
  can_edit: boolean;
};

export type DocumentTodoListResponse = {
  items: DocumentTodoItem[];
  total: number;
  limit: number;
  offset: number;
  has_more: boolean;
  counts: { review: number; author: number };
};

export type DocumentTodoQuery = {
  companyId?: string;
  period?: string;
  status?: string;
  kind?: string;
  limit: number;
  offset: number;
};

const PERIOD_PATTERN = /^20\d{2}-(0[1-9]|1[0-2])$/;

/** 构建“我的待办”查询串；非法期间（非 YYYY-MM）不发送，由界面先校验。 */
export function todoQueryString(options: DocumentTodoQuery): string {
  const query = new URLSearchParams({
    limit: String(options.limit),
    offset: String(options.offset),
  });
  if (options.companyId) query.set('company_id', options.companyId);
  if (options.period && PERIOD_PATTERN.test(options.period)) query.set('period', options.period);
  if (options.status && options.status !== 'all') query.set('status', options.status);
  if (options.kind && options.kind !== 'all') query.set('kind', options.kind);
  return query.toString();
}

export type DocumentBatchItem = {
  document_id: string;
  expected_version: number;
};

/** 批量请求逐项携带列表加载时的版本号，服务端据此拒绝过期或重复项。 */
export function batchItemsForTodos(items: DocumentTodoItem[]): DocumentBatchItem[] {
  return items.map((item) => ({ document_id: item.id, expected_version: item.version }));
}

/** 只有待我复核且服务端标记 can_review 的条目才进入批量复核选择。 */
export function isBatchReviewable(item: DocumentTodoItem): boolean {
  return item.todo_kind === 'review' && item.status === 'submitted' && item.can_review === true;
}

export type DocumentBatchResult = {
  document_id: string;
  expected_version: number;
  success: boolean;
  status_code: number;
  error: string;
  document_no?: string;
  status?: string;
  status_label?: string;
  version?: number;
};

export type DocumentBatchResponse = {
  action: 'approve' | 'reject';
  book_id: string;
  total: number;
  succeeded: number;
  failed: number;
  results: DocumentBatchResult[];
};

export function batchResultSummary(response: DocumentBatchResponse): string {
  const action = response.action === 'approve' ? '批量复核批准' : '批量退回';
  return `${action}完成：共 ${response.total} 张，成功 ${response.succeeded} 张，失败 ${response.failed} 张。`;
}

export function batchResultLine(result: DocumentBatchResult, fallbackLabel: string): string {
  const label = result.document_no || fallbackLabel;
  if (result.success) {
    const status = result.status_label || documentStatusLabel(result.status ?? '');
    return `${label}：成功（${status}，v${result.version ?? result.expected_version}）`;
  }
  const current = result.status
    ? ` 当前 ${result.status_label || documentStatusLabel(result.status)} v${result.version ?? '—'}`
    : '';
  return `${label}：失败（${result.status_code} ${result.error || '未知错误'}）${current}`;
}

/** 来源链接只接受 http/https，避免把未知协议渲染成可点击跳转。 */
export function safeSourceUrl(value: string | null | undefined): string {
  const raw = (value ?? '').trim();
  if (!raw) return '';
  try {
    const parsed = new URL(raw);
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return '';
    return parsed.toString();
  } catch {
    return '';
  }
}

const SOURCE_LEDGER_SECTIONS: readonly DemoBusinessSection[] = ['arrears', 'payment', 'accrual'];

/** 将服务端 ledger_section 映射到工作台内可跳转的台账分区。 */
export function sourceLedgerSection(value: string | null | undefined): DemoBusinessSection | null {
  return (SOURCE_LEDGER_SECTIONS as readonly string[]).includes(String(value))
    ? (value as DemoBusinessSection)
    : null;
}

export function ledgerSectionLabel(section: DemoBusinessSection): string {
  const labels: Record<DemoBusinessSection, string> = {
    arrears: '欠费结算',
    payment: '付款台账',
    accrual: '计提摊销',
  };
  return labels[section];
}

export type DocumentAttachment = {
  id: string;
  filename: string;
  media_type: string;
  sha256: string;
  size_bytes: number;
  created_by: string;
  created_at: string;
};

export type DocumentAttachmentUpload = {
  attachment: DocumentAttachment;
  version: number;
  duplicate: boolean;
};

/** B6：撤回记录追加保存，原附件与原件不物理删除。 */
export type DocumentAttachmentWithdrawal = {
  id: string;
  reason: string;
  withdrawn_by: string;
  withdrawn_at: string;
};

export type DocumentWithdrawnAttachment = DocumentAttachment & {
  withdrawal: DocumentAttachmentWithdrawal;
};

export type DocumentAttachmentWithdrawResult = {
  attachment: DocumentAttachment;
  withdrawal: DocumentAttachmentWithdrawal;
  version: number;
  withdrawn: boolean;
};

export type DocumentVoucherRoleValue = 'voucher_maker' | 'voucher_reviewer';

export type DocumentVoucherRole = {
  id: string;
  user_id: string;
  user_name: string;
  role: DocumentVoucherRoleValue | string;
  role_label?: string;
  state: 'active' | 'revoked' | string;
  reason: string;
  granted_by: string;
  granted_at: string;
  revoked_by?: string | null;
  revoked_at?: string | null;
};

export type DocumentVoucherRoleList = {
  book_id: string;
  roles: DocumentVoucherRole[];
  can_grant: boolean;
  roles_supported: { value: string; label: string }[];
};

export type DocumentVoucherRoleResult = DocumentVoucherRole & {
  book_id?: string;
  replayed?: boolean;
};

export type DocumentVoucherStage = 'pending' | 'approved' | 'posted' | 'withdrawn';

export type DocumentVoucherPreviewLine = {
  account_id?: string;
  account_version?: number;
  account_code?: string | null;
  account_name?: string | null;
  debit?: string;
  credit?: string;
  auxiliary_values?: Record<string, unknown>;
  source_ref?: string;
};

export type DocumentVoucherSummary = {
  id: string;
  voucher_type: string;
  voucher_no: number;
  voucher_no_label?: string;
  voucher_date: string;
  period?: string;
  description?: string;
  status?: string;
  amount_cents?: number;
  amount: string;
  posted_by?: string;
  posted_at?: string;
};

export type DocumentVoucherView = {
  kind: string;
  kind_label?: string;
  attempt?: number;
  review_request_id: string;
  request_version?: number;
  status: DocumentVoucherStage | string;
  status_label?: string;
  request_status?: string;
  prepared_by?: string;
  prepared_name?: string | null;
  prepared_at?: string;
  reviewed_by?: string | null;
  reviewed_name?: string | null;
  reviewed_at?: string | null;
  review_reason?: string;
  withdrawn?: boolean;
  withdrawal_reason?: string | null;
  preview?: {
    voucher_date?: string;
    voucher_type?: string;
    description?: string;
    relation_kind?: string | null;
    original_voucher_id?: string | null;
    reason?: string | null;
    lines?: DocumentVoucherPreviewLine[];
  } | null;
  voucher?: DocumentVoucherSummary | null;
};

export const voucherReportStageLabels: Record<string, string> = {
  not_requested: '未申请生成',
  withdrawn: '申请已撤回',
  pending: '待复核',
  approved: '已复核待记账',
  posted: '已记账',
  reversed: '已红冲',
};

export const voucherReportStages = [
  'not_requested',
  'withdrawn',
  'pending',
  'approved',
  'posted',
  'reversed',
] as const;

export function voucherReportStageLabel(stage: string | null | undefined): string {
  const key = String(stage ?? '');
  return voucherReportStageLabels[key] ?? (key || '—');
}

export type DocumentVoucherBatchKind = 'generation' | 'reversal';

export type DocumentVoucherBatchResult = {
  book_id?: string;
  document_id: string;
  expected_version: number;
  kind?: DocumentVoucherBatchKind | string;
  success: boolean;
  status_code: number;
  error: string;
  document_no?: string;
  status?: string;
  status_label?: string;
  version?: number;
  voucher_stage?: string;
  voucher_stage_label?: string;
  review_request_id?: string;
  request_version?: number;
  attempt?: number;
  voucher_no_label?: string | null;
  voucher_stages?: Record<
    string,
    {
      stage?: string;
      stage_label?: string;
      attempt?: number;
      withdrawal_reason?: string | null;
    }
  >;
};

export type DocumentVoucherBatchResponse = {
  action: 'voucher' | 'reversal' | 'retry' | string;
  kind?: DocumentVoucherBatchKind | string;
  book_id?: string;
  reason?: string;
  total: number;
  succeeded: number;
  failed: number;
  results: DocumentVoucherBatchResult[];
};

export type DocumentVoucherRetryItem = {
  book_id: string;
  document_id: string;
  expected_version: number;
  kind: DocumentVoucherBatchKind;
  reason?: string;
};

export function voucherBatchActionLabel(action: string): string {
  if (action === 'voucher') return '批量申请生成凭证';
  if (action === 'reversal') return '批量申请红冲';
  if (action === 'retry') return '重试失败项';
  return '批量凭证申请';
}

export function voucherBatchSummary(response: DocumentVoucherBatchResponse): string {
  return `${voucherBatchActionLabel(response.action)}完成：共 ${response.total} 张，成功 ${response.succeeded} 张，失败 ${response.failed} 张。`;
}

export function voucherBatchResultLine(
  result: DocumentVoucherBatchResult,
  fallbackLabel: string,
): string {
  const label = result.document_no || fallbackLabel;
  const stage =
    result.voucher_stage_label ||
    (result.voucher_stage ? voucherReportStageLabel(result.voucher_stage) : '');
  if (result.success) {
    const parts = [stage || '已提交'];
    if (result.attempt && result.attempt > 1) parts.push(`第 ${result.attempt} 次申请`);
    if (result.voucher_no_label) parts.push(result.voucher_no_label);
    parts.push(`v${result.version ?? result.expected_version}`);
    return `${label}：成功（${parts.join('，')}）`;
  }
  const current = result.status
    ? ` 当前单据 ${result.status_label || documentStatusLabel(result.status)} v${result.version ?? '—'}`
    : '';
  const voucher = stage ? ` 当前凭证阶段 ${stage}` : '';
  return `${label}：失败（${result.status_code} ${result.error || '未知错误'}）${current}${voucher}`;
}

/** 重试项沿用失败回显的最新版本号，并保留红冲原因。 */
export function voucherRetryItem(
  result: DocumentVoucherBatchResult,
  fallbackBookId: string,
  defaultReason?: string,
): DocumentVoucherRetryItem | null {
  const bookId = result.book_id || fallbackBookId;
  if (!bookId) return null;
  const kind: DocumentVoucherBatchKind = result.kind === 'reversal' ? 'reversal' : 'generation';
  const trimmed = (defaultReason ?? '').trim();
  return {
    book_id: bookId,
    document_id: result.document_id,
    expected_version: result.version ?? result.expected_version,
    kind,
    ...(kind === 'reversal' ? { reason: trimmed.length >= 3 ? trimmed : '单据红冲' } : {}),
  };
}

export function reconciliationVoucherLabel(view: DocumentVoucherView | null | undefined): string {
  if (!view) return '未申请';
  const stage = view.status_label || voucherReportStageLabel(view.status);
  const parts = [stage];
  if (view.attempt && view.attempt > 1) parts.push(`第 ${view.attempt} 次申请`);
  if (view.voucher) {
    parts.push(
      view.voucher.voucher_no_label || `${view.voucher.voucher_type}字${view.voucher.voucher_no}号`,
    );
  }
  return parts.join(' · ');
}

export function voucherAmountCheckLabel(matched: boolean | null | undefined): string {
  if (matched === true) return '一致';
  if (matched === false) return '不一致';
  return '—';
}

export type DocumentVoucherReconciliationSummary = {
  documents: number;
  amount_cents: number;
  amount: string;
  needs_attention: number;
  amount_mismatch: number;
  reversal_pending: number;
  withdrawn_reversal: number;
  by_stage: Record<string, number>;
  by_stage_amount_cents: Record<string, number>;
  by_stage_amount: Record<string, string>;
  posted_amount_cents?: number;
  posted_amount?: string;
  reversed_amount_cents?: number;
  reversed_amount?: string;
  pending_amount_cents?: number;
  pending_amount?: string;
  not_requested_amount_cents?: number;
  not_requested_amount?: string;
  withdrawn_amount_cents?: number;
  withdrawn_amount?: string;
};

export type DocumentVoucherReconciliationItem = {
  id: string;
  book_id: string;
  document_type: string;
  document_type_label: string;
  document_no: string;
  period: string;
  document_date: string;
  summary: string;
  counterparty?: string | null;
  total_amount_cents: number;
  total_amount: string;
  status: string;
  status_label: string;
  version: number;
  stage: string;
  stage_label: string;
  generation_status: string;
  generation_status_label: string;
  reversal_status: string;
  reversal_status_label: string;
  generation: DocumentVoucherView | null;
  reversal: DocumentVoucherView | null;
  amount_matched: boolean | null;
  reversal_amount_matched: boolean | null;
  reversal_pending: boolean;
  withdrawn_reversal: boolean;
  needs_attention: boolean;
  anomalies: string[];
};

export type DocumentVoucherReconciliationResponse = {
  book_id: string;
  book_name: string;
  company_id: string;
  company_name: string;
  period: string | null;
  document_type: string | null;
  generated_at: string;
  summary: DocumentVoucherReconciliationSummary;
  items: DocumentVoucherReconciliationItem[];
  total: number;
  limit: number;
  offset: number;
  has_more: boolean;
};

export function voucherReconciliationQuery(options: {
  period?: string;
  documentType?: string;
  offset?: number;
  limit?: number;
}): string {
  const query = new URLSearchParams({
    limit: String(options.limit ?? 20),
    offset: String(options.offset ?? 0),
  });
  const period = (options.period ?? '').trim();
  if (period) query.set('period', period);
  if (options.documentType && options.documentType !== 'all') {
    query.set('document_type', options.documentType);
  }
  return query.toString();
}

/** 仅待复核、由当前账号提交且账套可编辑时，才显示撤回凭证申请入口。 */
export function canWithdrawVoucherRequest(
  detail: Pick<DocumentDetail, 'vouchers'>,
  kind: 'generation' | 'reversal',
  userId: string,
  canEdit: boolean,
): boolean {
  if (!canEdit || !userId) return false;
  const view = detail.vouchers?.[kind];
  return (
    !!view && view.status === 'pending' && view.withdrawn !== true && view.prepared_by === userId
  );
}

export type DocumentListResponse = {
  items: DocumentSummary[];
  total: number;
  limit: number;
  offset: number;
  has_more: boolean;
};

const AMOUNT = /^(0|[1-9]\d{0,11})(\.\d{1,2})?$/;

export function moneyToCents(value: string): number | null {
  const text = value.trim();
  if (!AMOUNT.test(text)) return null;
  const [whole, fraction = ''] = text.split('.');
  return Number(whole) * 100 + Number(fraction.padEnd(2, '0'));
}

export function centsToMoney(cents: number): string {
  const sign = cents < 0 ? '-' : '';
  const absolute = Math.abs(cents);
  return `${sign}${Math.floor(absolute / 100)}.${String(absolute % 100).padStart(2, '0')}`;
}

export function defaultDocumentDate(period: string): string {
  return /^20\d{2}-(0[1-9]|1[0-2])$/.test(period)
    ? `${period}-01`
    : new Date().toISOString().slice(0, 10);
}

export function emptyDocumentDraft(bookPeriod: string): DocumentFormDraft {
  return {
    document_type: 'income_confirmation',
    document_date: defaultDocumentDate(bookPeriod),
    summary: '',
    counterparty: '',
    lines: [{ summary: '', direction: 'debit', account_code: '', amount: '' }],
  };
}

export function isCalendarDate(value: string): boolean {
  if (!/^20\d{2}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])$/.test(value)) return false;
  const date = new Date(`${value}T00:00:00Z`);
  return !Number.isNaN(date.getTime()) && date.toISOString().slice(0, 10) === value;
}

export function documentFormError(draft: DocumentFormDraft): string {
  if (!isDocumentType(draft.document_type)) return '请选择单据类型。';
  if (!isCalendarDate(draft.document_date)) return '单据日期须为有效的 YYYY-MM-DD 日期。';
  if (draft.summary.trim().length < 1) return '单据摘要不能为空。';
  if (draft.summary.trim().length > 200) return '单据摘要不能超过 200 个字。';
  if (draft.counterparty.trim().length > 120) return '往来单位不能超过 120 个字。';
  if (draft.lines.length < 1) return '单据至少需要一行分录。';
  if (draft.lines.length > 200) return '单据最多支持 200 行分录。';
  for (const [index, line] of draft.lines.entries()) {
    const position = index + 1;
    if (!isDocumentDirection(line.direction)) return `第 ${position} 行请选择借方或贷方。`;
    if (line.summary.trim().length < 1) return `第 ${position} 行缺少摘要。`;
    if (line.summary.trim().length > 200) return `第 ${position} 行摘要不能超过 200 个字。`;
    if (!/^[A-Za-z0-9._-]{1,40}$/.test(line.account_code.trim()))
      return `第 ${position} 行科目代码只能是 1–40 位字母、数字、点、下划线或短横线。`;
    const cents = moneyToCents(line.amount);
    if (cents === null) return `第 ${position} 行金额须为不超过两位小数的非负数。`;
    if (cents <= 0) return `第 ${position} 行金额必须大于 0。`;
  }
  return '';
}

export function createDocumentPayload(draft: DocumentFormDraft) {
  return {
    document_type: draft.document_type,
    document_date: draft.document_date,
    summary: draft.summary.trim(),
    counterparty: draft.counterparty.trim(),
    lines: draft.lines.map((line) => ({
      summary: line.summary.trim(),
      direction: line.direction,
      account_code: line.account_code.trim(),
      amount: line.amount.trim(),
    })),
  };
}

export function updateDocumentPayload(draft: DocumentFormDraft) {
  const payload = createDocumentPayload(draft);
  return {
    document_date: payload.document_date,
    summary: payload.summary,
    counterparty: payload.counterparty,
    lines: payload.lines,
  };
}

export function draftTotals(draft: DocumentFormDraft): {
  debitCents: number;
  creditCents: number;
  balanced: boolean;
} {
  let debitCents = 0;
  let creditCents = 0;
  for (const line of draft.lines) {
    const cents = moneyToCents(line.amount) ?? 0;
    if (line.direction === 'credit') creditCents += cents;
    else debitCents += cents;
  }
  return {
    debitCents,
    creditCents,
    balanced: debitCents > 0 && debitCents === creditCents,
  };
}

/** Card total matches the server: the amount is the debit side only. */
export function draftTotalCents(draft: DocumentFormDraft): number {
  return draftTotals(draft).debitCents;
}

export type VoucherActionPermissions = {
  voucher_prepare?: boolean;
  voucher_review?: boolean;
};

export function voucherActionsAvailable(
  detail: Pick<DocumentDetail, 'status' | 'vouchers'>,
  permissions?: VoucherActionPermissions,
) {
  const generation = detail.vouchers?.generation;
  const reversal = detail.vouchers?.reversal;
  const generationOpen = !!generation && generation.status !== 'withdrawn';
  const generationPosted = generation?.status === 'posted';
  const reversalOpen = !!reversal && reversal.status !== 'withdrawn';
  const canPrepare = permissions === undefined ? true : permissions.voucher_prepare === true;
  const canReview = permissions === undefined ? true : permissions.voucher_review === true;
  return {
    generate: canPrepare && detail.status === 'approved' && !generationOpen,
    reviewGeneration:
      canReview &&
      detail.status === 'approved' &&
      !!generation &&
      (generation.status === 'pending' || generation.status === 'approved'),
    reverse: canPrepare && detail.status === 'approved' && generationPosted && !reversalOpen,
    reviewReversal:
      canReview &&
      detail.status === 'approved' &&
      generationPosted &&
      !!reversal &&
      (reversal.status === 'pending' || reversal.status === 'approved'),
  };
}

export function formatAttachmentSize(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return '—';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

/** B1–B3 台账分区；由业务单据内的页签承载，不新增独立路由。 */
export type DemoBusinessSection = 'arrears' | 'payment' | 'accrual';

/** Truthful implementation status. Never label a placeholder as implemented. */
export type DemoBusinessState = 'implemented' | 'partial' | 'planned';

export const demoBusinessStateLabels: Record<DemoBusinessState, string> = {
  implemented: '可办理',
  partial: '限部分业务',
  planned: '暂未开放',
};

export type DemoBusinessMenu = {
  id: string;
  label: string;
  hint: string;
  state: DemoBusinessState;
  /** What really exists now and what is still missing. */
  note: string;
  /** Which navigation capability is required to open this entry. */
  requires?: 'accounting' | 'operations';
  documentType?: DocumentType;
  view?: AgentNavigationView;
  section?: DemoBusinessSection;
  /** Formal-books panel opened for the currently selected book. */
  formalBooksPanel?: 'statements' | 'trial-balance';
  /** Existing capability that can still be opened from a planned empty state. */
  fallbackView?: AgentNavigationView;
};

/** The eleven business entries from the Yonyou demo, mapped to real routes. */
export const demoBusinessMenus: readonly DemoBusinessMenu[] = [
  {
    id: 'income-confirmation',
    label: '收入确认单',
    hint: '合同或服务完成→应收与收入确认',
    state: 'implemented',
    note: '收入确认单草稿、复核、凭证生成与红冲链路已可用。',
    documentType: 'income_confirmation',
  },
  {
    id: 'receipt-settlement',
    label: '收款核销单',
    hint: '银行到账→核销应收',
    state: 'implemented',
    note: '收款核销单草稿、复核、凭证生成与红冲链路已可用。',
    documentType: 'receipt_settlement',
  },
  {
    id: 'arrears-settlement',
    label: '欠费结算单',
    hint: '欠费台账与催收结算',
    state: 'implemented',
    note: '欠费结算台账、账龄汇总、催收登记与复核凭证链路已可用。',
    section: 'arrears',
  },
  {
    id: 'payment-ledger',
    label: '付款台账',
    hint: '付款申请与执行台账',
    state: 'implemented',
    note: '付款台账、OA 快照挂接、异常行提示、单据与付款单联动已可用。',
    section: 'payment',
  },
  {
    id: 'accrual-amortization',
    label: '计提摊销台账',
    hint: '按期计提费用与摊销成本',
    state: 'implemented',
    note: '计提摊销计划、来源计划导入与单据生成已可用。',
    section: 'accrual',
  },
  {
    id: 'accrual-dictionary',
    label: '计提摊销字典',
    hint: '计提规则与摊销政策模板',
    state: 'implemented',
    note: '计提摊销字典、版本化映射模板与启停流程已可用。',
    section: 'accrual',
  },
  {
    id: 'voucher-generation',
    label: '凭证生成',
    hint: '账套内凭证生成、复核与红冲',
    state: 'partial',
    note: '账套内凭证生成、复核与红冲已可用；用友 T+ 真实推送与回读未接入（当前仅有合成 54 列适配与本地回执桩）。',
    requires: 'accounting',
    view: 'accounting',
  },
  {
    id: 'voucher-archive',
    label: '电子凭证归档',
    hint: '独立电子凭证档案中心：归档号、版本、指纹、缺件清单、检索与导出',
    state: 'implemented',
    note: '电子凭证档案中心已可用：按月结冻结交付包建立只增不改的归档版本，生成归档号、版本、指纹与缺件清单，支持检索与 ZIP 导出。PDF/A、OFD、电子签章与可信时间戳尚未提供（归档只冻结数据库清单、证据引用与哈希）。',
    requires: 'accounting',
    view: 'archive',
  },
  {
    id: 'financial-statements',
    label: '财务报表',
    hint: '正式资产负债表、利润表与现金流量表',
    state: 'partial',
    note: '账套内正式三表、复核与 XLSX 导出已可用；T+ 取数模式未接入。',
    requires: 'accounting',
    formalBooksPanel: 'statements',
  },
  {
    id: 'trial-balance',
    label: '科目余额表',
    hint: '正式账簿科目余额表',
    state: 'implemented',
    note: '正式账簿的科目余额表与凭证钻取已可用。',
    requires: 'accounting',
    formalBooksPanel: 'trial-balance',
  },
  {
    id: 'operating-report',
    label: '经营报表',
    hint: '数据看板',
    state: 'partial',
    note: '数据看板与经营指标已可用；单车/驾驶员/项目多维损益与日报/月报尚未上线。',
    requires: 'operations',
    view: 'insights',
  },
];

export type DemoBusinessCapabilities = {
  canOpenAccounting: boolean;
  canOpenOperations: boolean;
};

/** Display-only gate; the server still authorizes every target. */
export function demoBusinessMenuVisible(
  item: DemoBusinessMenu,
  capabilities: DemoBusinessCapabilities,
): boolean {
  if (item.requires === 'accounting') return capabilities.canOpenAccounting;
  if (item.requires === 'operations') return capabilities.canOpenOperations;
  return true;
}

export function visibleDemoBusinessMenus(
  capabilities: DemoBusinessCapabilities,
): DemoBusinessMenu[] {
  return demoBusinessMenus.filter((item) => demoBusinessMenuVisible(item, capabilities));
}
