import { buildQueryString } from './ledgers-types';

/** 异常池统一状态：待处理 → 已认领 → 处理中 → 已解决（可重新打开）。 */
export const poolStatuses = ['open', 'acknowledged', 'in_progress', 'resolved'] as const;
export type PoolStatus = (typeof poolStatuses)[number];

export const poolStatusLabels: Record<PoolStatus, string> = {
  open: '待处理',
  acknowledged: '已认领',
  in_progress: '处理中',
  resolved: '已解决',
};

export const poolSourceTypes = [
  'document',
  'document_voucher',
  'case',
  'intelligence',
  'manual',
  'automation',
  'tplus_export',
] as const;
export function inspectionCaption(sourceLabel: string | undefined, text: string) {
  return sourceLabel === '主动检查'
    ? text.replace(/批次 [0-9a-f]{24}([0-9a-f]{8})\b/gi, '批次尾号 $1')
    : text;
}

export type PoolSourceType = (typeof poolSourceTypes)[number];

export const poolSourceLabels: Record<PoolSourceType, string> = {
  document: '单据异常',
  document_voucher: '凭证申请撤回',
  case: '异常工单',
  intelligence: '智能发现',
  manual: '人工登记',
  automation: '自动化建议',
  tplus_export: 'T+ 导出差异',
};

export const poolCategories = [
  'incomplete',
  'amount_mismatch',
  'source_missing',
  'approval_missing',
  'other',
  'case_overdue',
  'intelligence',
] as const;
export type PoolCategory = (typeof poolCategories)[number];

export const poolCategoryLabels: Record<PoolCategory, string> = {
  incomplete: '资料不完整',
  amount_mismatch: '金额或科目不一致',
  source_missing: '原始来源缺失',
  approval_missing: '审批或附件缺失',
  other: '其他',
  case_overdue: '异常工单超期',
  intelligence: '智能核查发现',
};

/** 人工登记可选的异常分类（不含系统来源专用的 case_overdue / intelligence）。 */
export const manualPoolCategories = [
  'incomplete',
  'amount_mismatch',
  'source_missing',
  'approval_missing',
  'other',
] as const;
export type ManualPoolCategory = (typeof manualPoolCategories)[number];

export const poolSeverities = ['warning', 'blocking'] as const;
export type PoolSeverity = (typeof poolSeverities)[number];

export const poolSeverityLabels: Record<PoolSeverity, string> = {
  warning: '警告',
  blocking: '阻断',
};

export const poolPriorities = ['normal', 'high', 'urgent'] as const;
export type PoolPriority = (typeof poolPriorities)[number];

export const poolPriorityLabels: Record<PoolPriority, string> = {
  normal: '普通',
  high: '高',
  urgent: '紧急',
};

export const poolResolutionCodes = ['fixed', 'false_positive', 'duplicate', 'accepted'] as const;
export type PoolResolutionCode = (typeof poolResolutionCodes)[number];

export const poolResolutionLabels: Record<PoolResolutionCode, string> = {
  fixed: '已修复',
  false_positive: '误报',
  duplicate: '重复',
  accepted: '已接受',
};

export type PoolItem = {
  id: string;
  firm_id: string;
  company_id: string;
  book_id: string | null;
  dedup_key: string;
  source_type: PoolSourceType | string;
  source_type_label?: string;
  source_id: string;
  source_ref: string;
  title: string;
  category: PoolCategory | string;
  category_label?: string;
  severity: PoolSeverity | string;
  severity_label?: string;
  status: PoolStatus | string;
  status_label?: string;
  priority: PoolPriority | string;
  priority_label?: string;
  merged_into?: string | null;
  assignee_id: string | null;
  assignee_name?: string | null;
  due_at: string | null;
  is_overdue: boolean;
  first_seen_at: string;
  last_seen_at: string;
  resolved_at: string | null;
  resolved_by: string | null;
  resolved_by_name?: string | null;
  resolution_code: string | null;
  resolution_code_label?: string | null;
  resolution_note: string | null;
  version: number;
  created_by: string;
  created_by_name?: string | null;
  created_at: string;
  updated_by: string | null;
  updated_at: string;
};

export type PoolSource = {
  id: string;
  source_type: string;
  source_type_label?: string;
  source_id: string;
  source_ref: string;
  detail: string;
  linked_by: string | null;
  linked_by_name?: string | null;
  linked_at: string;
};

export type PoolEvent = {
  id: string;
  sequence: number;
  action: string;
  action_label?: string;
  actor_id: string;
  actor_name?: string | null;
  note: string;
  from_status: string | null;
  to_status: string | null;
  payload: Record<string, unknown>;
  created_at: string;
};

export type PoolTraceDocument = {
  id: string;
  document_no: string;
  document_type: string;
  period: string;
  status: string;
  book_id: string;
};

export type PoolTrace = {
  trace_type:
    | 'document'
    | 'document_voucher'
    | 'case'
    | 'intelligence'
    | 'manual'
    | 'connector_record'
    | 'connector_error'
    | 'writeoff'
    | 'automation'
    | 'tplus_export';
  batch_id?: string;
  batch_version?: number;
  receipt_id?: string;
  issue_kind?: string;
  pool_version?: number;
  item_key?: string;
  result_label?: string;
  import_id?: string;
  error_id?: string;
  channel?: string;
  row_number?: number;
  data_row?: number;
  file_id?: string;
  filename?: string;
  exception_id?: string;
  line_id?: string;
  task_type?: string;
  suggestion_id?: string;
  available: boolean;
  label: string;
  record_id?: string;
  category?: string;
  category_label?: string;
  reason?: string;
  registered_by?: string;
  registered_at?: string;
  request_id?: string;
  kind?: string;
  kind_label?: string;
  attempt?: number;
  request_status?: string;
  withdrawn_by?: string;
  withdrawn_at?: string;
  case_id?: string;
  title?: string;
  request_reason?: string;
  state?: string;
  priority?: string;
  due_on?: string | null;
  assignee_id?: string | null;
  book_id?: string | null;
  event_id?: string;
  code?: string;
  event_description?: string;
  event_created_at?: string | null;
  source_ref?: string;
  material_id?: string;
  invoice_rows?: { batch_id: string; line: number; duplicate: boolean }[];
  sheet?: { recipe: string; id: string; fingerprint: string };
  detail?: string;
  document?: PoolTraceDocument;
};

export type PoolPermissions = {
  can_manage: boolean;
  can_assign: boolean;
  can_claim: boolean;
  can_start: boolean;
  can_comment: boolean;
  can_resolve: boolean;
  can_reopen: boolean;
};

export type PoolItemDetail = PoolItem & {
  resolution_blocker?: string;
  assignee_unavailable?: boolean;
  sources: PoolSource[];
  events: PoolEvent[];
  traces: PoolTrace[];
  permissions: PoolPermissions;
};

export type PoolListCounts = {
  total: number;
  open: number;
  overdue: number;
  mine: number;
  by_status: Record<string, number>;
};

export type PoolListResponse = {
  items: PoolItem[];
  total: number;
  counts: PoolListCounts;
  as_of: string;
  limit: number;
  offset: number;
};

export type PoolSyncResult = {
  items_created: number;
  sources_added: number;
  unchanged: number;
  merged: number;
  companies: {
    company_id: string;
    items_created: number;
    sources_added: number;
    unchanged: number;
    merged: number;
  }[];
  warnings: string[];
  synced_at: string;
  book_id: string | null;
};

export type PoolAssignee = {
  user_id: string;
  name: string;
};

export type PoolAssigneesResponse = {
  assignees: PoolAssignee[];
};

export function poolAssigneePath(company: string, item: string) {
  return `/exception-pool/assignees?company_id=${encodeURIComponent(company)}&item_id=${encodeURIComponent(item)}`;
}

export function poolAssigneeAvailable(
  result: { item: string; people: PoolAssignee[] } | null,
  item: string,
  user: string,
) {
  return result?.item === item && result.people.some((person) => person.user_id === user);
}

export type PoolFilters = {
  company_id?: string;
  book_id?: string;
  status?: string;
  source_type?: string;
  category?: string;
  assignee_id?: string;
  overdue?: boolean;
  mine?: boolean;
  q?: string;
  limit?: number;
  offset?: number;
};

export type MetricDefinition = {
  code: string;
  name: string;
  numerator: string;
  denominator: string;
  unit: string;
  time_window: string;
  source: string;
  version?: string;
  deprecated_alias_of?: string;
};

export type RateMetric = {
  code: string;
  label: string;
  value: number | null;
  numerator: number;
  denominator: number;
  unit: 'ratio';
  display: string;
  source: string;
  data_status?: 'sufficient' | 'insufficient_denominator';
  period?: string;
  updated_at?: string;
  caliber_version?: string;
  numerator_definition?: string;
  denominator_definition?: string;
};

export type ManualMinutesMetric = {
  code: string;
  label: string;
  value: number;
  numerator?: number;
  denominator?: number;
  unit: 'minutes' | 'minutes_total';
  display: string;
  document_count: number;
  source: string;
  is_labour_time?: boolean;
  deprecated?: boolean;
  deprecated_alias_of?: string;
  measure?: string;
  period?: string;
  updated_at?: string;
  note?: string;
};

export type EffectiveWorkMetric = {
  code: string;
  label: string;
  value: number | null;
  numerator: number | null;
  denominator: number;
  unit: 'minutes_total';
  display: string;
  data_status: string;
  display_reason?: string;
  waiting_seconds_by_category?: Record<string, number | null>;
  period?: string;
  source: string;
  updated_at: string | null;
  caliber_version?: string;
};

export type PendingMetric = {
  code: string;
  label: string;
  value: number;
  unit: 'count';
  display: string;
  components: {
    pool_open: number;
    documents_awaiting_review: number;
    voucher_requests_pending: number;
    voucher_requests_approved_unposted: number;
  };
  source: string;
};

export type OverdueMetric = {
  code: string;
  label: string;
  value: number;
  unit: 'count';
  display: string;
  components: { pool_overdue: number };
  source: string;
};

export type MetricsGroup = {
  key: string;
  label: string;
  submitted_count: number;
  straight_through_count: number;
  straight_through_rate: number | null;
  straight_through_display: string;
  exception_document_count: number;
  exception_rate: number | null;
  exception_display: string;
  documents_in_scope?: number;
  automated_handling_count?: number;
  automated_handling_rate?: number | null;
  automated_handling_display?: string;
  first_pass_count?: number;
  first_pass_rate?: number | null;
  first_pass_display?: string;
  formal_completion_count?: number;
  formal_completion_rate?: number | null;
  formal_completion_display?: string;
  manual_change_count?: number;
  manual_change_rate?: number | null;
  manual_change_display?: string;
  rejection_count?: number;
  rejection_rate?: number | null;
  rejection_display?: string;
  exclusion_reasons?: Record<string, number>;
};

export type MetricsSampleRow = {
  sample_id: string;
  document_no: string;
  company_id: string;
  book_id: string;
  document_type?: string;
  period: string;
  process_version: string;
  process_version_recorded?: boolean;
  source_kind: string;
  flags: Record<string, boolean>;
  exclusion_reasons: string[];
  submitted_at: string;
  approved_at: string | null;
  process_elapsed_seconds: number;
};

export type MetricsExclusions = {
  excluded_documents: number;
  reasons: Record<string, number>;
  reason_labels: Record<string, string>;
};

export type AutomationMetrics = {
  company_id: string | null;
  book_id: string | null;
  document_type: string | null;
  period: string | null;
  caliber_version?: string;
  caliber_history?: { version: string; note: string }[];
  window: { from: string; to: string; timezone: string; basis: string };
  as_of: string;
  metrics: {
    straight_through_rate: RateMetric;
    automated_handling_rate: RateMetric;
    first_pass_rate: RateMetric;
    formal_completion_rate: RateMetric;
    exception_rate: RateMetric;
    manual_change_rate: RateMetric;
    rejection_rate: RateMetric;
    process_elapsed_minutes: ManualMinutesMetric;
    effective_work_minutes: EffectiveWorkMetric;
    manual_minutes: ManualMinutesMetric;
    pending_count: PendingMetric;
    overdue_count: OverdueMetric;
  };
  breakdown?: Record<string, number>;
  exclusions?: { straight_through_rate: MetricsExclusions };
  sample_ledger?: MetricsSampleRow[];
  counts: {
    submitted_documents: number;
    straight_through_documents: number;
    exception_documents: number;
    documents_in_scope: number;
    automated_handling_documents?: number;
    first_pass_documents?: number;
    formal_completion_documents?: number;
    manual_change_documents?: number;
    rejection_documents?: number;
  };
  by_document_type: MetricsGroup[];
  by_period: MetricsGroup[];
  by_company?: MetricsGroup[];
  by_book?: MetricsGroup[];
  by_process_version?: MetricsGroup[];
  definitions: MetricDefinition[];
  telemetry: { event_count: number; by_type: Record<string, number>; note: string };
  source: string;
  computed_at: string;
};

export type MetricsFilters = {
  company_id?: string;
  book_id?: string;
  document_type?: string;
  period?: string;
  from?: string;
  to?: string;
};

/** 异常池列表查询串：空值与 false 不发送。 */
export function poolQuery(filters: PoolFilters): string {
  const query = buildQueryString({
    company_id: filters.company_id,
    book_id: filters.book_id,
    status: filters.status,
    source_type: filters.source_type,
    category: filters.category,
    assignee_id: filters.assignee_id,
    overdue: filters.overdue === true,
    mine: filters.mine === true,
    q: filters.q?.trim(),
    limit: filters.limit,
    offset: filters.offset,
  });
  return query ? `?${query}` : '';
}

/** 指标查询串：仅发送用户明确选择的公司、期间与时间窗。 */
export function metricsQuery(filters: MetricsFilters): string {
  const query = buildQueryString({
    company_id: filters.company_id,
    book_id: filters.book_id,
    document_type: filters.document_type,
    period: filters.period,
    from: filters.from?.trim(),
    to: filters.to?.trim(),
  });
  return query ? `?${query}` : '';
}

/** 状态 tone 只影响样式，不改变服务端返回值。 */
export function poolStatusTone(status: string): 'draft' | 'pending' | 'ok' | 'danger' | 'muted' {
  if (status === 'open') return 'danger';
  if (status === 'acknowledged') return 'pending';
  if (status === 'in_progress') return 'pending';
  if (status === 'resolved') return 'ok';
  return 'muted';
}

export function poolSeverityTone(severity: string): 'ok' | 'pending' | 'danger' | 'muted' {
  if (severity === 'blocking') return 'danger';
  if (severity === 'warning') return 'pending';
  return 'muted';
}

/** 来源追溯的一行摘要，用于详情卡片展示；不编造缺失字段。 */
export function poolTraceSummary(trace: PoolTrace): string {
  if (!trace.available) return trace.label;
  const parts: string[] = [];
  if (trace.trace_type === 'document' || trace.trace_type === 'document_voucher') {
    if (trace.document) parts.push(`单据 ${trace.document.document_no}`);
    if (trace.category_label) parts.push(trace.category_label);
    if (trace.reason) parts.push(trace.reason);
    if (trace.kind_label) parts.push(`凭证申请：${trace.kind_label}`);
  } else if (trace.trace_type === 'case') {
    if (trace.title) parts.push(trace.title);
    if (trace.state) parts.push(trace.state);
    if (trace.due_on) parts.push(`要求完成：${trace.due_on}`);
  } else if (trace.trace_type === 'intelligence') {
    if (trace.code) parts.push(trace.code);
    if (trace.event_description) parts.push(trace.event_description);
  } else if (trace.trace_type === 'tplus_export') {
    if (trace.batch_version) parts.push('第 ' + trace.batch_version + ' 版');
    if (trace.item_key) parts.push(trace.item_key);
    if (trace.result_label) parts.push(trace.result_label);
  } else if (trace.trace_type === 'connector_error' || trace.trace_type === 'connector_record') {
    if (trace.row_number) parts.push('第 ' + trace.row_number + ' 行');
    if (trace.source_ref) parts.push(trace.source_ref);
    if (trace.state === 'resolved') parts.push('已处理，请复查');
  } else if (trace.trace_type === 'writeoff') {
    if (trace.filename) parts.push(trace.filename);
    if (trace.data_row) parts.push('第 ' + trace.data_row + ' 条数据');
    if (trace.source_ref) parts.push(trace.source_ref);
  } else if (trace.trace_type === 'automation' || trace.trace_type === 'manual') {
    if (trace.source_ref) parts.push(trace.source_ref);
    if (trace.detail) parts.push(trace.detail);
  }
  return parts.join(' · ') || trace.label;
}

/** 可按原单据跳转的追溯项（仅已关联且可用的单据追溯）。 */
export function poolTraceDocumentId(trace: PoolTrace): string {
  if (!trace.available) return '';
  if (trace.trace_type !== 'document' && trace.trace_type !== 'document_voucher') return '';
  return trace.document?.id ?? '';
}

/** ISO 时间显示为 Asia/Shanghai 的 YYYY-MM-DD HH:mm（展示失败时回退原文，不编造时间）。 */
export function poolTimeText(value: string | null | undefined): string {
  if (!value) return '—';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  const parts = new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).formatToParts(date);
  const pick = (type: string) => parts.find((part) => part.type === type)?.value ?? '';
  return `${pick('year')}-${pick('month')}-${pick('day')} ${pick('hour')}:${pick('minute')}`;
}

/** 人工登记请求幂等键：至少 8 位，同一表单重复提交复用同一个键。 */
export function newIdempotencyKey(): string {
  const random =
    typeof crypto !== 'undefined' && 'randomUUID' in crypto
      ? crypto.randomUUID()
      : `${Date.now()}-${Math.random().toString(16).slice(2)}`;
  return `pool-${random}`.slice(0, 120);
}

/** These labels describe the next step. Only the source API can authorize access. */
export function poolSourceAction(trace: PoolTrace, bookId: string) {
  if (!trace.available || (trace.book_id && trace.book_id !== bookId)) return null;
  const owner = trace.channel?.startsWith('bank_')
    ? '出纳'
    : trace.channel?.startsWith('tax_')
      ? '税务会计'
      : '核算会计';
  switch (trace.trace_type) {
    case 'connector_error':
      return trace.error_id && trace.import_id ? { text: '核对导入错误行', owner } : null;
    case 'connector_record':
      return trace.record_id && trace.import_id ? { text: '查看导入原行', owner } : null;
    case 'writeoff':
      if (!trace.file_id || !trace.exception_id || trace.book_id !== bookId) return null;
      if (trace.receipt_id && trace.issue_kind === 'proxy_review')
        return { text: '查看代付依据', owner: '出纳' };
      if (trace.receipt_id && trace.issue_kind === 'ambiguous_receipt')
        return { text: '核对候选流水', owner: '出纳' };
      return { text: '核对银行记录', owner: '出纳' };
    case 'automation':
      return trace.suggestion_id
        ? { text: '核对建议依据', owner: trace.task_type === 'bank_match' ? '出纳' : '核算会计' }
        : null;
    case 'tplus_export':
      return trace.batch_id && trace.batch_version && trace.receipt_id && trace.item_key
        ? { text: '核对 T+ 回执差异', owner: '交付归档' }
        : null;
    case 'intelligence':
      return trace.event_id ? { text: '核对识别结果和原件', owner: '核算会计' } : null;
    case 'case':
      return trace.case_id ? { text: '打开工单补件', owner: '工单经办人' } : null;
    case 'manual':
      return { text: '补充处理依据', owner: '经办人' };
    default:
      return null;
  }
}
