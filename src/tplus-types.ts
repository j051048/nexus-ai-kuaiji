import { buildQueryString } from './ledgers-types';

/** D1 公司级主账：默认 ours（本系统账簿）；external（外部 T+ 账簿）仅由管理者显式受控切换。 */
export const authorityModes = ['ours', 'external'] as const;
export type AuthorityMode = (typeof authorityModes)[number];

export const authorityLabels: Record<AuthorityMode, string> = {
  ours: '本系统账簿',
  external: '外部 T+ 账簿',
};

export const authorityActionLabels: Record<string, string> = {
  switch_to_ours: '切换为本系统账簿',
  switch_to_external: '切换为外部 T+ 账簿',
};

export const authorityBoundaryText =
  'T+ 仅按批次文件导入导出与回执核对，不承诺实时双向；导出成功不等于 T+ 已入账，差异进入异常池后不自动重推，需人工核对处理。';

export const authoritySwitchNote =
  '主账切换需管理者权限、显式确认与原因说明；切换后按主账核对报表和交接，不改变原凭证，不绕过独立复核。';

export function authorityNextMode(current: AuthorityMode): AuthorityMode {
  return current === 'ours' ? 'external' : 'ours';
}

export type AuthorityCheckItem = {
  code: string;
  label: string;
  count: number;
  ok: boolean;
  hint: string;
};

export type AuthorityChecks = {
  ok: boolean;
  items: AuthorityCheckItem[];
};

export type DeactivationGateItem = {
  code: string;
  label: string;
  count: number;
  ok: boolean;
  hint: string;
};

export type DeactivationGateBook = {
  book_id: string;
  book_name: string;
  ok: boolean;
  monthly_task_count: number;
  signed_monthly_count: number;
  task_count: number;
};

export type DeactivationGateIssue = {
  task_id: string;
  run_id?: string;
  scope_key: string;
  source_type: string;
  frequency?: string;
  reason?: string;
  diff_count?: number | null;
  signed_by?: string | null;
  signed_at?: string | null;
  action?: string;
  action_label?: string;
  reasons?: ReconFreshnessReason[];
  [key: string]: unknown;
};

export type DeactivationGate = {
  ok: boolean;
  items: DeactivationGateItem[];
  books: DeactivationGateBook[];
  unsigned_monthly: DeactivationGateIssue[];
  unresolved_diff: DeactivationGateIssue[];
  stale_recon?: DeactivationGateIssue[];
  books_without_monthly: { book_id: string; book_name: string }[];
  note: string;
};

export type LedgerAuthoritySummary = {
  authority: AuthorityMode;
  authority_label: string;
  version: number;
  is_default: boolean;
  note: string;
  connectivity: string;
  realtime_sync: boolean;
  boundary_note: string;
};

export type AuthorityView = {
  firm_id: string;
  company_id: string;
  authority: AuthorityMode;
  authority_label: string;
  version: number;
  is_default: boolean;
  reason: string;
  updated_by: string | null;
  updated_by_name: string | null;
  updated_at: string | null;
  created_by: string | null;
  created_at: string | null;
  can_manage: boolean;
  checks: AuthorityChecks;
  deactivate_gate?: DeactivationGate;
  note: string;
  mode_note: string;
  connectivity: string;
  realtime_sync: boolean;
  boundary_note: string;
  event_id?: string;
  switched?: boolean;
};

export type AuthorityEvent = {
  id: string;
  action: string;
  action_label: string;
  from_authority: AuthorityMode;
  from_label: string;
  to_authority: AuthorityMode;
  to_label: string;
  actor_id: string;
  actor_name: string | null;
  reason: string;
  checks: AuthorityChecks;
  created_at: string;
};

export type AuthorityEventsResponse = {
  company_id: string;
  events: AuthorityEvent[];
  authority: AuthorityView;
};

export type TplusDataset = 'vouchers' | 'trial_balance';
export const tplusDatasets: readonly TplusDataset[] = ['vouchers', 'trial_balance'];
export const tplusDatasetLabels: Record<TplusDataset, string> = {
  vouchers: '凭证文件',
  trial_balance: '余额表',
};

export type TplusBatchStatus = 'exported' | 'receipt_diff' | 'receipt_matched';
export const tplusBatchStatusLabels: Record<TplusBatchStatus, string> = {
  exported: '已导出待回执',
  receipt_diff: '回执存在差异',
  receipt_matched: '回执逐项匹配',
};

export const tplusReceiptResultLabels: Record<string, string> = {
  matched: '一致',
  amount_diff: '金额不一致',
  missing: '回执缺失',
  extra: '回执多出',
  rejected: 'T+ 回执失败',
};

export function tplusBatchTone(status: string): 'ok' | 'pending' | 'danger' | 'muted' {
  if (status === 'receipt_matched') return 'ok';
  if (status === 'receipt_diff') return 'danger';
  if (status === 'exported') return 'pending';
  return 'muted';
}

export function tplusDiffTone(result: string): 'ok' | 'danger' | 'muted' {
  if (result === 'matched') return 'ok';
  if (result === 'amount_diff' || result === 'rejected') return 'danger';
  return 'muted';
}

type HandoffBatch = Pick<TplusBatch, 'id' | 'status'> & { claimed: boolean };

export function pickupNotice(status: TplusBatchStatus, replay: boolean) {
  if (status === 'receipt_matched') return '原批次回执已核对，请勿重复导入。';
  if (status === 'receipt_diff') return '原批次回执有差异，请核对后处理，请勿重复导入。';
  if (replay) return '已关联原批次，导入结果待确认，请人工核对回执，请勿重复导入。';
  return '已领取复核版本。下载下方 CSV，导入后请登记回执。';
}

export function handoffMessage(
  authorized: boolean,
  batches: readonly (Pick<TplusBatch, 'dataset' | 'status'> & { idempotency_key?: string })[],
  grantKey?: string,
  handoff?: HandoffBatch | null,
  dataset: TplusDataset = 'vouchers',
) {
  const name = dataset === 'trial_balance' ? '余额表' : '凭证';
  if (authorized && handoff && !handoff.claimed)
    return '复核人已重新签认，请领取原批次的查看授权，请勿重复导入。';
  const previous =
    (authorized && handoff?.claimed ? handoff : null) ??
    batches.find(
      (batch) =>
        batch.dataset === dataset &&
        (!authorized || (!!grantKey && batch.idempotency_key === grantKey)),
    );
  if (authorized && !previous) return `复核人已签认本期${name}。领取时再次核对版本。`;
  if (!previous) return `等待复核人交接本期${name}。`;
  const result =
    previous.status === 'receipt_matched'
      ? '回执已核对'
      : previous.status === 'receipt_diff'
        ? '回执有差异，请核对'
        : '已导出，待核对回执';
  return authorized
    ? '本次签认已领取，' + result + '。请查看原批次，无需重复领取。'
    : `最近${name}批次${result}。当前没有可领取的签认，请勿重复交接。`;
}

export type TplusBatch = {
  id: string;
  firm_id: string;
  company_id: string;
  book_id: string;
  period: string;
  dataset: TplusDataset;
  dataset_label: string;
  format_version: string;
  idempotency_key: string;
  request_fingerprint: string;
  current_version: number;
  status: TplusBatchStatus;
  status_label: string;
  content_sha256: string;
  filename: string;
  row_count: number;
  total_debit_cents: number;
  total_credit_cents: number;
  total_debit: string;
  total_credit: string;
  authority_mode: string;
  authority_label: string;
  note: string;
  created_by: string;
  created_by_name: string | null;
  created_at: string;
  updated_by: string;
  updated_by_name: string | null;
  updated_at: string;
  version: number;
  external_posted: boolean;
  posting_boundary: string;
};

export type TplusVersion = {
  id: string;
  batch_id: string;
  version: number;
  content_sha256: string;
  filename: string;
  row_count: number;
  total_debit_cents: number;
  total_credit_cents: number;
  reason: string;
  created_by: string;
  created_at: string;
};

export type TplusItem = {
  stage?: 'exported' | 'accepted' | 'posted' | 'rejected' | 'unknown';
  external_ref?: string;
  id: string;
  batch_id: string;
  batch_version: number;
  item_key: string;
  row_no: number;
  kind: string;
  reference_id: string;
  payload: Record<string, unknown>;
  debit_cents: number;
  credit_cents: number;
  amount_cents: number;
  content_hash: string;
};

export type TplusReceiptItem = {
  id: string;
  receipt_id: string;
  batch_id: string;
  batch_version: number;
  item_key: string;
  external_ref: string;
  reported_debit_cents: number | null;
  reported_credit_cents: number | null;
  reported_closing_cents: number | null;
  reported_debit: string | null;
  reported_credit: string | null;
  reported_closing: string | null;
  receipt_status: string;
  result: string;
  result_label: string;
  note: string;
  exception_item_id: string | null;
  exception_status: string | null;
  exception_status_label: string | null;
};

export type TplusReceipt = {
  source: 'manual_registration';
  external_verified: false;
  id: string;
  firm_id: string;
  company_id: string;
  batch_id: string;
  batch_version: number;
  receipt_ref: string;
  receipt_sha256: string;
  result_status: string;
  result_status_label: string;
  matched_count: number;
  diff_count: number;
  item_count: number;
  note: string;
  received_by: string;
  received_by_name: string | null;
  received_at: string;
  items?: TplusReceiptItem[];
  differences?: TplusReceiptItem[];
};

export type TplusBatchDetail = {
  voucher_trace?: {
    voucher: string;
    external_ref: string;
    receipt_no: string;
    allocations: { period: string; amount_cents: number }[];
    lines: {
      line_no: number;
      code_snapshot: string;
      name_snapshot: string;
      debit_cents: number;
      credit_cents: number;
    }[];
  }[];
  batch: TplusBatch;
  versions: TplusVersion[];
  items_version: number;
  items: TplusItem[];
  content: {
    version: number;
    filename: string;
    content_sha256: string;
    content: string | null;
  };
  content_available?: boolean;
  content_restricted_reason?: string | null;
  receipts: TplusReceipt[];
  ledger_authority: LedgerAuthoritySummary;
  connectivity: string;
  realtime_sync: boolean;
  boundary_note: string;
  idempotent_replay?: boolean;
  rebuilt?: boolean;
  unchanged?: boolean;
};

export type TplusBatchesResponse = {
  book_id: string;
  company_id: string;
  batches: TplusBatch[];
  pagination: { limit: number; offset: number; total: number; has_more: boolean };
  ledger_authority: LedgerAuthoritySummary;
  connectivity: string;
  boundary_note: string;
};

type ReviewGrant<D extends TplusDataset> = {
  book_id: string;
  dataset: D;
  idempotency_key: string;
  preview_digest: string;
  note: string;
};

export type TplusOverview = {
  split_role?: 'review' | 'archive' | null;
  handoff_batch?: HandoffBatch | null;
  review_grant?: ReviewGrant<'vouchers'> | null;
  balance_handoff_batch?: HandoffBatch | null;
  balance_review_grant?: ReviewGrant<'trial_balance'> | null;
  book_id: string;
  book_name: string;
  company_id: string;
  company_name: string;
  period: string;
  can_export: boolean;
  export_blocked_reason?: string | null;
  can_manage_authority: boolean;
  ledger_authority: LedgerAuthoritySummary;
  batches: {
    total: number;
    exported: number;
    receipt_diff: number;
    receipt_matched: number;
  };
  open_differences: number;
  connectivity: string;
  realtime_sync: boolean;
  boundary_note: string;
};

export type TplusReceiptSubmitResponse = {
  batch: TplusBatch;
  receipt: TplusReceipt;
  differences: TplusReceiptItem[];
  idempotent_replay: boolean;
  ledger_authority: LedgerAuthoritySummary;
  connectivity: string;
  boundary_note: string;
};

export const RECEIPT_HEADERS = [
  '批次编号',
  '批次版本',
  '内容指纹',
  '对象键',
  '外部引用',
  '借方金额',
  '贷方金额',
  '期末余额',
  '回执状态',
  '回执说明',
] as const;

export const VOUCHER_HEADERS = [
  '对象键',
  '凭证日期',
  '凭证类型',
  '凭证字号',
  '摘要',
  '科目编码',
  '科目名称',
  '借方金额',
  '贷方金额',
  '来源类型',
  '来源单号',
  '制单人',
  '记账时间',
] as const;

export const BALANCE_HEADERS = [
  '对象键',
  '科目编码',
  '科目名称',
  '科目类别',
  '余额方向',
  '期初余额',
  '借方发生额',
  '贷方发生额',
  '期末余额',
] as const;

export function tplusQuery(
  params: Record<string, string | number | boolean | null | undefined>,
): string {
  return buildQueryString(params);
}

/** 申请编号：同一导出表单重复提交复用同一个键，避免重复建批次。 */
export function newTplusIdempotencyKey(): string {
  const random =
    typeof crypto !== 'undefined' && 'randomUUID' in crypto
      ? crypto.randomUUID()
      : `${Date.now()}-${Math.random().toString(16).slice(2)}`;
  return `tplus-${random}`.slice(0, 120);
}

/** 仅格式化已有分值，不重新计算任何金额。 */
export function centsText(cents: number, signed = false): string {
  const sign = cents < 0 ? '-' : '';
  const abs = Math.abs(cents);
  const whole = Math.floor(abs / 100);
  const frac = String(abs % 100).padStart(2, '0');
  return signed || cents >= 0 ? `${sign}${whole}.${frac}` : `${whole}.${frac}`;
}

function csvCell(value: string): string {
  if (/[",\r\n]/.test(value)) return `"${value.replace(/"/g, '""')}"`;
  return value;
}

/** 只预填关联键。外部编号、金额、状态和说明须来自实际回执。 */
export function buildReceiptTemplate(
  batch: Pick<TplusBatch, 'id' | 'dataset' | 'current_version' | 'content_sha256'>,
  items: Pick<TplusItem, 'item_key'>[],
): string {
  const lines = [RECEIPT_HEADERS.join(',')];
  for (const item of items) {
    lines.push(
      [
        csvCell(batch.id),
        String(batch.current_version),
        csvCell(batch.content_sha256),
        csvCell(item.item_key),
        ...Array(6).fill(''),
      ].join(','),
    );
  }
  return lines.join('\n');
}

export function authoritySwitchErrors(
  view: Pick<AuthorityView, 'authority' | 'can_manage'>,
  target: AuthorityMode,
  reason: string,
  confirmed: boolean,
): string[] {
  const errors: string[] = [];
  if (!view.can_manage) errors.push('仅管理者（共享中心或本单位管理员）可切换主账。');
  if (target === view.authority) errors.push('目标模式与当前主账相同，无需切换。');
  if (reason.trim().length < 2) errors.push('请填写至少 2 个字符的切换原因。');
  if (!confirmed) errors.push('须勾选显式确认，禁止静默切换。');
  return errors;
}

export function receiptSubmitErrors(receiptRef: string, content: string): string[] {
  const errors: string[] = [];
  if (receiptRef.trim().length < 2) errors.push('请填写至少 2 个字符的回执引用。');
  const rows = content
    .trim()
    .split(/\r?\n/)
    .slice(1)
    .filter((line) => line.trim());
  if (!rows.length) errors.push('请粘贴 T+ 回执 CSV 内容（须包含标准表头与至少一行数据）。');
  else if (rows.some((line) => line.trim().endsWith(',,,,,,')))
    errors.push('请按实际回执填写外部引用、金额和处理结果，不能直接提交空白模板。');
  return errors;
}

export function rebuildErrors(reason: string): string[] {
  if (reason.trim().length < 2) return ['请填写至少 2 个字符的重建原因。'];
  return [];
}

export function tplusExportBlockedHint(reason?: string | null): string {
  if (reason && reason.trim()) return `当前不可导出或读取导出文件：${reason}`;
  return '仅具备账套复核（review）与导出（export）权限的成员可创建、重建导出批次与登记回执。';
}

export function createBatchErrors(idempotencyKey: string): string[] {
  if (idempotencyKey.trim().length < 1) return ['请填写导出申请编号。'];
  return [];
}

export function receiptHeaderLine(): string {
  return RECEIPT_HEADERS.join(',');
}

// ---------------------------------------------------------------- D5 双轨对账
export const reconFrequencies = ['daily', 'monthly'] as const;
export type ReconFrequency = (typeof reconFrequencies)[number];
export const reconFrequencyLabels: Record<ReconFrequency, string> = {
  daily: '日核对',
  monthly: '月度核对',
};

export const reconSourceTypes = ['tplus_report', 'opening_migration'] as const;
export type ReconSourceType = (typeof reconSourceTypes)[number];
export const reconSourceTypeLabels: Record<ReconSourceType, string> = {
  tplus_report: 'T+ 报表导入',
  opening_migration: '期初迁移冻结快照',
};

export const reconTaskStatusLabels: Record<string, string> = {
  pending: '待对账',
  balanced: '差异归零（待独立签认）',
  diff: '存在差异',
  signed: '已签认',
};

export const reconDiffCategoryLabels: Record<string, string> = {
  missing_in_tplus: '我方有、T+ 无',
  extra_in_tplus: 'T+ 有、我方无',
  opening_diff: '期初余额差异',
  debit_diff: '借方发生额差异',
  credit_diff: '贷方发生额差异',
  closing_diff: '期末余额差异',
  name_diff: '科目名称不一致',
};

export const reconDiffCategoryOrder = [
  'missing_in_tplus',
  'extra_in_tplus',
  'opening_diff',
  'debit_diff',
  'credit_diff',
  'closing_diff',
  'name_diff',
] as const;

export const RECON_REPORT_HEADERS = [
  '科目编码',
  '科目名称',
  '期初余额',
  '借方发生额',
  '贷方发生额',
  '期末余额',
] as const;

export const RECON_REPORT_SAMPLE =
  '科目编码,科目名称,期初余额,借方发生额,贷方发生额,期末余额\r\n' +
  '1002,银行存款,50000.00,12000.00,8000.00,54000.00\r\n' +
  '6001,主营业务收入,0.00,0.00,880.00,-880.00\r\n';

export const RECON_DIFF_REPORT_HEADERS = [
  '差异序号',
  '科目编码',
  '科目名称',
  '差异类别',
  '差异字段',
  '我方金额(分)',
  '对方金额(分)',
  '差额(分)',
  '是否阻断',
  '说明',
  '追溯凭证',
] as const;

export const reconBoundaryNote =
  '双轨对账只读：只读取我方账簿与 T+ 报表/冻结期初快照并逐分比对，不写凭证、不调整余额、不自动抹平差异，也不伪造 T+ 回执或签认；差异未归零或未独立签认前，主账不得停用 T+ 记账。';

export const reconSignIndependenceNote =
  '签认须由具备账套复核权限的独立复核人完成，且不能与本次对账运行创建人为同一人；签认后若产生新的对账运行，须重新签认。';

export type ReconLibrary = {
  frequencies: ReconFrequency[];
  frequency_labels: Record<string, string>;
  source_types: ReconSourceType[];
  source_type_labels: Record<string, string>;
  task_status_labels: Record<string, string>;
  diff_category_labels: Record<string, string>;
  diff_category_order: string[];
  report_headers: string[];
  report_sample: string;
  diff_report_headers: string[];
  field_labels: Record<string, string>;
};

export type ReconTask = {
  id: string;
  firm_id: string;
  company_id: string;
  book_id: string;
  frequency: ReconFrequency;
  frequency_label: string;
  period: string;
  scope_key: string;
  scope_date: string | null;
  scope_label: string;
  source_type: ReconSourceType;
  source_label: string;
  status: string;
  status_label: string;
  latest_run_id: string | null;
  latest_run_sha256: string | null;
  latest_diff_count: number;
  latest_balanced: boolean;
  signed_run_id: string | null;
  signed_by: string | null;
  signed_by_name: string | null;
  signed_at: string | null;
  version: number;
  created_by: string;
  created_by_name: string | null;
  created_at: string;
  updated_by: string;
  updated_by_name: string | null;
  updated_at: string;
};

export type ReconSignoff = {
  id: string;
  run_id: string;
  task_id: string;
  run_sha256: string;
  diff_count_at_signoff: number;
  signed_by: string;
  signed_by_name: string | null;
  signed_at: string;
  note: string;
  signature_sha256: string;
  created_at: string;
};

export type ReconTraceEntry = {
  type?: string;
  voucher_type?: string;
  voucher_no?: string;
  voucher_date?: string;
  line_no?: number;
  [key: string]: unknown;
};

export type ReconDifference = {
  id: string;
  line_no: number;
  account_code: string;
  our_account_name: string | null;
  tplus_account_name: string | null;
  category: string;
  category_label: string;
  field_name: string | null;
  field_label: string;
  our_cents: number | null;
  tplus_cents: number | null;
  diff_cents: number;
  blocking: boolean;
  message: string;
  trace: ReconTraceEntry[];
  trace_summary: string;
};

export type ReconTotals = {
  opening_cents: number;
  debit_cents: number;
  credit_cents: number;
  closing_cents: number;
};

export type ReconFreshnessReason = {
  code: string;
  label: string;
  detail?: string;
};

export type ReconFreeze = {
  freeze_version: number | null;
  frozen_at: string | null;
  snapshot_fingerprint: string | null;
  frozen: boolean;
  source_scope: {
    freeze_version?: number;
    source_scope?: Record<string, unknown>;
    internal_scope?: Record<string, unknown>;
  } | null;
};

export type ReconFreshness = {
  fresh: boolean;
  reasons: ReconFreshnessReason[];
  action: string;
  action_label: string;
  task_id: string;
  book_id: string;
  run_id: string;
  scope_key: string;
  source_type: string;
  freeze_version: number | null;
  snapshot_fingerprint: string | null;
  note: string;
};

export type ReconRun = {
  id: string;
  task_id: string;
  firm_id: string;
  company_id: string;
  book_id: string;
  frequency: ReconFrequency;
  frequency_label: string;
  period: string;
  scope_key: string;
  scope_date: string | null;
  source_type: ReconSourceType;
  source_label: string;
  version_no: number;
  idempotency_key: string;
  source_name: string;
  source_sha256: string;
  ledger_sha256: string;
  report_sha256: string;
  our_totals: ReconTotals;
  tplus_totals: ReconTotals;
  account_count: number;
  matched_count: number;
  diff_count: number;
  blocking_diff_count: number;
  status: string;
  status_label: string;
  note: string;
  created_by: string;
  created_by_name: string | null;
  created_at: string;
  signoff: ReconSignoff | null;
  freeze?: ReconFreeze;
  differences?: ReconDifference[];
  idempotent_replay?: boolean;
};

export type ReconTaskDetail = ReconTask & {
  runs: ReconRun[];
  latest_run: ReconRun | null;
  signoff: ReconSignoff | null;
  freshness?: ReconFreshness | null;
};

export type ReconCounts = {
  total: number;
  pending: number;
  balanced: number;
  diff: number;
  signed: number;
};

export type ReconOverview = {
  book_id: string;
  book_name: string;
  company_id: string;
  firm_id: string;
  period: string;
  counts: ReconCounts;
  unresolved_diff_tasks: number;
  tasks: ReconTask[];
  deactivation_gate: DeactivationGate;
  library: ReconLibrary;
  permissions: Record<string, boolean>;
  boundary_note: string;
  sign_independence_note: string;
};

export type ReconTaskCreateResponse = ReconTaskDetail;
export type ReconRunCreateResponse = ReconRun;
export type ReconSignoffResponse = {
  task: ReconTaskDetail;
  signoff: ReconSignoff;
  signed: boolean;
};

export function reconTaskTone(status: string): 'ok' | 'pending' | 'danger' | 'muted' {
  if (status === 'signed' || status === 'balanced') return 'ok';
  if (status === 'diff') return 'danger';
  if (status === 'pending') return 'pending';
  return 'muted';
}

export function reconModeText(status: string): string {
  return reconTaskStatusLabels[status] ?? status;
}

export function newReconIdempotencyKey(): string {
  const random =
    typeof crypto !== 'undefined' && 'randomUUID' in crypto
      ? crypto.randomUUID()
      : `${Date.now()}-${Math.random().toString(16).slice(2)}`;
  return `recon-${random}`.slice(0, 120);
}

export function reconTaskErrors(
  frequency: ReconFrequency,
  scopeDate: string,
  sourceType: ReconSourceType,
): string[] {
  const errors: string[] = [];
  if (!reconFrequencies.includes(frequency)) errors.push('请选择日核对或月度核对。');
  if (!reconSourceTypes.includes(sourceType)) errors.push('请选择对账数据来源。');
  if (frequency === 'daily') {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(scopeDate.trim()))
      errors.push('日核对须填写 YYYY-MM-DD 格式的核对日期。');
  }
  return errors;
}

export function reconRunErrors(idempotencyKey: string): string[] {
  if (idempotencyKey.trim().length < 1) return ['请填写对账运行申请编号。'];
  return [];
}

export function reconSignoffErrors(note: string, confirmed: boolean): string[] {
  const errors: string[] = [];
  if (note.trim().length < 2) errors.push('请填写至少 2 个字符的签认说明。');
  if (!confirmed) errors.push('须勾选显式确认签认，禁止静默签认或伪造签认。');
  return errors;
}

export function reconDiffTone(blocking: boolean): 'ok' | 'danger' | 'pending' {
  return blocking ? 'danger' : 'pending';
}
