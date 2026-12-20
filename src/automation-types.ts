import { centsToMoney } from './documents-types';
import { buildQueryString } from './ledgers-types';

/** C7/C8 L2 自动化任务：规则与模型只输出建议，金额/税额由确定性引擎计算。 */
export const automationTaskTypes = [
  'document_classification',
  'bank_match',
  'invoice_voucher',
] as const;
export type AutomationTaskType = (typeof automationTaskTypes)[number];

export const automationTaskTypeLabels: Record<AutomationTaskType, string> = {
  document_classification: '单据分类与字段补全',
  bank_match: '银行流水匹配与核销建议',
  invoice_voucher: '发票转凭证建议',
};

export const automationSuggestionStatuses = [
  'suggested',
  'manual_review',
  'confirmed',
  'confirm_failed',
  'rejected',
] as const;
export type AutomationSuggestionStatus = (typeof automationSuggestionStatuses)[number];

export const automationSuggestionStatusLabels: Record<AutomationSuggestionStatus, string> = {
  suggested: '待人工确认',
  manual_review: '已转人工（异常池）',
  confirmed: '已确认（仅草稿/建议）',
  confirm_failed: '确认失败（不自动重发）',
  rejected: '已驳回',
};

export const automationLevelLabels: Record<string, string> = {
  L2: 'L2 生成建议，人工确认',
  L3: 'L3 白名单自动生成草稿（不提交、不审批、不过账）',
};

export const automationDocumentTypes = [
  'income_confirmation',
  'receipt_settlement',
  'accrual_amortization',
  'arrears_settlement',
  'payment_ledger',
] as const;
export type AutomationDocumentType = (typeof automationDocumentTypes)[number];

export const automationDocumentTypeLabels: Record<AutomationDocumentType, string> = {
  income_confirmation: '收入确认',
  receipt_settlement: '收款结算',
  accrual_amortization: '计提摊销',
  arrears_settlement: '欠费结算',
  payment_ledger: '付款台账',
};

export interface AutomationReason {
  code: string;
  message?: string;
}

export function suggestionHeading({
  title,
  payload,
}: Pick<AutomationSuggestion, 'title' | 'payload'>): string {
  const { document, fields } = payload;
  if (
    !document ||
    typeof document !== 'object' ||
    !('document_type' in document) ||
    document.document_type !== 'income_confirmation'
  )
    return title;
  const party =
    'counterparty' in document && typeof document.counterparty === 'string'
      ? document.counterparty
      : '';
  const label = '收入确认单草稿建议：' + party;
  if (
    fields &&
    typeof fields === 'object' &&
    'amount_cents' in fields &&
    'tax_cents' in fields &&
    'total_cents' in fields
  ) {
    const { amount_cents: net, tax_cents: tax, total_cents: gross } = fields;
    if (
      typeof net === 'number' &&
      typeof tax === 'number' &&
      typeof gross === 'number' &&
      [net, tax, gross].every(Number.isSafeInteger) &&
      net >= 0 &&
      tax >= 0 &&
      net + tax === gross
    ) {
      return (
        label +
        ' · 价税合计 ¥' +
        centsToMoney(gross) +
        '（不含税 ¥' +
        centsToMoney(net) +
        '，税额 ¥' +
        centsToMoney(tax) +
        '）'
      );
    }
  }
  return label + ' · 金额待核对';
}

export interface AutomationSuggestion {
  id: string;
  book_id: string;
  run_id: string;
  task_type: AutomationTaskType;
  task_type_label?: string;
  status: AutomationSuggestionStatus;
  status_label?: string;
  level: string;
  level_label?: string;
  confidence: number;
  confidence_band?: string;
  rule_id: string;
  title: string;
  source_ref?: string;
  payload: Record<string, unknown>;
  evidence: {
    auto_eligible?: boolean;
    reasons?: AutomationReason[];
    [key: string]: unknown;
  };
  exception_item_id?: string | null;
  result?: Record<string, unknown> | null;
  confirmed_by?: string | null;
  confirmed_at?: string | null;
  last_error?: string | null;
  rejected_by?: string | null;
  rejected_at?: string | null;
  rejection_reason?: string | null;
  version: number;
  created_by?: string | null;
  created_at?: string | null;
  updated_by?: string | null;
  updated_at?: string | null;
  confirmable: boolean;
  rejectable: boolean;
}

export interface AutomationSuggestionList {
  items: AutomationSuggestion[];
  total: number;
  limit: number;
  offset: number;
}

export interface AutomationSettings {
  draft_paths?: Record<string, import('./DraftPaths').DraftPath>;
  book_id: string;
  default_level: string;
  l3_enabled: boolean;
  l3_whitelist: string[];
  allowed_l3_whitelist?: string[];
  effective_levels?: Record<string, string>;
  version: number;
  updated_by?: string | null;
  updated_at?: string | null;
  policy?: string;
}

export interface AutomationEvaluation {
  book_id: string;
  generated_at: string;
  evaluation_mode: string;
  model_used: boolean;
  suggestions: {
    total: number;
    auto_suggest: number;
    manual_review: number;
    statuses: Record<string, number>;
    exception_linked: number;
    auto_suggest_rate: number | null;
    manual_review_rate: number | null;
    by_task: Record<
      string,
      {
        total: number;
        auto_suggest: number;
        manual_review: number;
        statuses: Record<string, number>;
      }
    >;
  };
  confirmations: {
    attempted: number;
    succeeded: number;
    failed: number;
    in_progress: number;
    success_rate: number | null;
  };
  settings: { default_level: string; l3_enabled: boolean; l3_whitelist: string[] };
  definitions: Record<string, string>;
  policy?: string;
}

export interface AutomationRunResult {
  run: { id: string; task_type: AutomationTaskType; summary?: Record<string, unknown> };
  summary?: Record<string, unknown>;
  suggestions: AutomationSuggestion[];
  l3_auto_drafts?: { suggestion_id: string; status: string; error?: string | null }[];
  idempotent_replay?: boolean;
  policy?: string;
}

export const automationSuggestionStatusTone: Record<AutomationSuggestionStatus, string> = {
  suggested: 'pending',
  manual_review: 'warning',
  confirmed: 'done',
  confirm_failed: 'blocked',
  rejected: 'muted',
};

export function automationSuggestionsQuery(params: {
  book_id: string;
  task_type?: string | null;
  status?: string | null;
  limit?: number;
  offset?: number;
}): string {
  const query = buildQueryString({
    book_id: params.book_id,
    task_type: params.task_type,
    status: params.status,
    limit: params.limit ?? 20,
    offset: params.offset ?? 0,
  });
  return query ? `/automation/suggestions?${query}` : '/automation/suggestions';
}

export function automationReasonText(evidence: AutomationSuggestion['evidence']): string {
  const reasons = evidence?.reasons;
  if (!Array.isArray(reasons) || reasons.length === 0) return '';
  return reasons
    .map((reason) => (reason.message ? `${reason.code}：${reason.message}` : reason.code))
    .join('；');
}

export function automationRateText(value: number | null | undefined): string {
  if (typeof value !== 'number' || Number.isNaN(value)) return '—';
  return `${(value * 100).toFixed(1)}%`;
}
