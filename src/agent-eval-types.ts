/** F3 Agent 评测、抽样质检、质量月报与审计回放的前端类型与展示辅助（只读事实，无模型调用）。 */

export type AgentEvalTab = 'operations' | 'evaluation' | 'quality' | 'reports' | 'replay';

export const agentEvalTabs: readonly { id: AgentEvalTab; label: string; hint: string }[] = [
  {
    id: 'operations',
    label: '运营看板',
    hint: '只读事实重算：运行、发现、复核、动作、质检、合成评测与成本预算',
  },
  {
    id: 'evaluation',
    label: '评测集与运行',
    hint: '版本化合成标注评测集、确定性重算指标与门槛检查',
  },
  {
    id: 'quality',
    label: '抽样质检',
    hint: '按期间确定性抽样并脱敏，独立复核人逐条分级',
  },
  {
    id: 'reports',
    label: '质量月报',
    hint: '月度质量报告与门槛状态，不自动授予权限、不自动扩张 L3',
  },
  {
    id: 'replay',
    label: '审计回放',
    hint: '按 Agent 运行重建工具调用、发现、动作回执、事件与审计（只读）',
  },
];

export const agentEvalSourceLabels: Record<string, string> = {
  synthetic: '合成标注评测集',
  redacted_samples: '已授权脱敏样本',
};

export const agentEvalTaskTypeLabels: Record<string, string> = {
  document_classification: '单据分类与字段补全',
  template_matching: '模板匹配',
  bank_match: '银行流水精确匹配',
  expense_reconciliation: '报销三方比对',
  close_attribution: '月结检查归因',
  tax_policy_qa: '税务政策问答',
};

export const agentEvalGateStatusLabels: Record<string, string> = {
  passed: '通过',
  failed: '未通过（已拦截自动放权）',
  insufficient_data: '样本不足（不自动放权）',
};

export const agentEvalGradeLabels: Record<string, string> = {
  good: '良好',
  needs_correction: '需修正',
  bad: '不合格',
};

export const agentEvalRunStatusLabels: Record<string, string> = {
  running: '运行中',
  completed: '已完成',
  degraded: '已降级',
  failed: '失败',
  taken_over: '人工接管',
};

export const agentEvalFindingStatusLabels: Record<string, string> = {
  suggested: '待确认',
  manual_review: '待人工复核',
  confirmed: '已确认',
  confirm_failed: '确认失败',
  rejected: '已驳回',
  acknowledged: '已知悉',
  corrected: '已修正',
};

export const agentEvalPeriodPattern = /^20\d{2}-(0[1-9]|1[0-2])$/;

export function isAgentEvalPeriod(value: string): boolean {
  return agentEvalPeriodPattern.test(value);
}

export type AgentEvalRatio = {
  value: number | null;
  numerator: number;
  denominator: number;
  null_when_zero_denominator?: boolean;
};

export function agentEvalRatioText(ratio: AgentEvalRatio | null | undefined): string {
  if (!ratio || ratio.value === null || ratio.value === undefined) return '—';
  return `${(ratio.value * 100).toFixed(1)}%（${ratio.numerator}/${ratio.denominator}）`;
}

export function agentEvalRateText(value: number | null | undefined): string {
  if (value === null || value === undefined) return '—';
  return `${(value * 100).toFixed(1)}%`;
}

export function agentEvalQuery(
  params: Record<string, string | number | boolean | undefined | null>,
): string {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === '') continue;
    query.set(key, String(value));
  }
  const text = query.toString();
  return text ? `?${text}` : '';
}

export function parseAgentEvalCases(text: string): Record<string, unknown>[] {
  const trimmed = text.trim();
  if (!trimmed) return [];
  let parsed: unknown;
  try {
    parsed = JSON.parse(trimmed);
  } catch {
    throw new Error('用例必须为合法 JSON 数组。');
  }
  if (!Array.isArray(parsed)) throw new Error('用例必须为 JSON 数组。');
  if (parsed.some((item) => typeof item !== 'object' || item === null || Array.isArray(item))) {
    throw new Error('每条用例必须为 JSON 对象。');
  }
  return parsed as Record<string, unknown>[];
}

export type AgentEvalSetVersion = {
  id: string;
  set_id: string;
  version: number;
  case_count: number;
  cases: Record<string, unknown>[];
  cases_sha256: string;
  redaction: Record<string, unknown>;
  note: string;
  created_by: string;
  created_at: string;
  model_used?: boolean;
};

export type AgentEvalSet = {
  id: string;
  book_id: string;
  name: string;
  description: string;
  source: string;
  source_label: string;
  authorization_ref: string;
  created_by: string;
  created_at: string;
  latest_version: number;
  version_count: number;
  synthetic: boolean;
  model_used: boolean;
  human_review_required_for_governance: boolean;
};

export type AgentEvalSetDetail = {
  eval_set: AgentEvalSet;
  versions: AgentEvalSetVersion[];
  model_used: boolean;
};

export type AgentEvalCheck = {
  metric: string;
  label: string;
  value: number | null;
  numerator: number;
  denominator: number;
  rule: string;
  threshold: number;
  status: string;
  status_label: string;
  blocked: boolean;
};

export type AgentEvalConfusion = { tp: number; fp: number; fn: number; tn: number };

export type AgentEvalMetrics = {
  accuracy: AgentEvalRatio;
  recall: AgentEvalRatio;
  false_block_rate: AgentEvalRatio;
  false_accept_rate: AgentEvalRatio;
  precision: AgentEvalRatio;
};

export type AgentEvalTaskMetrics = AgentEvalMetrics & {
  sample_size?: number;
  confusion_matrix: AgentEvalConfusion;
  task_type: string;
  task_label: string;
  positive_count: number;
  negative_count: number;
};

export type AgentEvalCaseResult = {
  id: string;
  task_type: string;
  task_label: string;
  polarity: string;
  expected: string;
  predicted: string;
  matched: boolean;
  rule: string;
  reason_codes: string[];
  description: string;
};

export type AgentEvalResult = {
  case_count: number;
  positive_count: number;
  negative_count: number;
  confusion_matrix: AgentEvalConfusion;
  metrics: AgentEvalMetrics;
  by_task: Record<string, AgentEvalTaskMetrics>;
  thresholds: Record<string, number>;
  checks: AgentEvalCheck[];
  status: string;
  status_label: string;
  definitions: Record<string, string>;
  cases: AgentEvalCaseResult[];
  model_used: boolean;
  deterministic: boolean;
  reproducible: boolean;
  real_data: boolean;
  human_review_required_for_governance: boolean;
  auto_permission_changes: unknown[];
  governance_note?: string;
};

export type AgentEvalRun = {
  id: string;
  book_id: string;
  set_id: string;
  set_version: number;
  set_version_id: string;
  status: string;
  status_label: string;
  case_count: number;
  accuracy: number | null;
  recall: number | null;
  false_block_rate: number | null;
  false_accept_rate: number | null;
  confusion_matrix: AgentEvalConfusion | null;
  thresholds: Record<string, number> | null;
  checks: AgentEvalCheck[] | null;
  result_sha256: string;
  redaction: Record<string, unknown>;
  idempotency_key: string;
  created_by: string;
  created_at: string;
  model_used: boolean;
  deterministic: boolean;
  real_data: boolean;
  human_review_required_for_governance: boolean;
  auto_permission_changes: unknown[];
};

export type AgentEvalRunDetail = {
  run: AgentEvalRun;
  result: AgentEvalResult;
  definitions: Record<string, string>;
  model_used: boolean;
};

export type AgentEvalSetList = {
  book_id: string;
  eval_sets: AgentEvalSet[];
  total: number;
  limit: number;
  offset: number;
  model_used: boolean;
};

export type AgentEvalRunList = {
  book_id: string;
  runs: AgentEvalRun[];
  total: number;
  limit: number;
  offset: number;
  model_used: boolean;
};

export type AgentEvalSetCreateResult = {
  eval_set: AgentEvalSet;
  version: AgentEvalSetVersion;
  model_used: boolean;
  idempotent_replay?: boolean;
};

export type AgentEvalVersionCreateResult = {
  version: AgentEvalSetVersion;
  model_used: boolean;
  idempotent_replay?: boolean;
};

export type AgentEvalRunCreateResult = {
  run: AgentEvalRun;
  result: AgentEvalResult;
  model_used: boolean;
  idempotent_replay?: boolean;
};

export type AgentEvalGrade = 'good' | 'needs_correction' | 'bad';

export type AgentQualityBatch = {
  id: string;
  book_id: string;
  period: string;
  seed: number;
  sample_size: number;
  sampled_count: number;
  population_count: number;
  status: string;
  status_label: string;
  grade_counts: Record<string, number>;
  graded_count: number;
  ungraded_count: number;
  quality_pass_rate: AgentEvalRatio;
  low_quality_rate: AgentEvalRatio;
  completed_at: string | null;
  redaction: Record<string, unknown>;
  human_grading: boolean;
  created_by?: string;
  created_at?: string;
  model_used?: boolean;
};

export type AgentQualitySample = {
  id: string;
  batch_id: string;
  book_id: string;
  finding_id: string;
  sequence: number;
  snapshot: Record<string, unknown>;
  snapshot_sha256: string;
  grade: AgentEvalGrade | null;
  grade_label: string;
  note: string;
  reviewer_id: string | null;
  reviewed_at: string | null;
  version: number;
  created_at: string;
  updated_at: string;
  redaction: Record<string, unknown>;
};

export type AgentQualityBatchList = {
  book_id: string;
  period: string | null;
  batches: AgentQualityBatch[];
  total: number;
  limit: number;
  offset: number;
  model_used: boolean;
};

export type AgentQualityBatchCreateResult = {
  batch: AgentQualityBatch;
  samples: AgentQualitySample[];
  model_used: boolean;
  human_grading: boolean;
};

export type AgentQualityBatchDetail = {
  batch: AgentQualityBatch;
  samples: AgentQualitySample[];
  model_used: boolean;
};

export type AgentQualityReviewResult = {
  sample: AgentQualitySample;
  batch: AgentQualityBatch;
  replayed?: boolean;
  model_used: boolean;
};

export type AgentEvalGatewayStatus = {
  mode: string;
  enabled: boolean;
  model_used: boolean;
  within_budget: boolean;
  usage: { calls: number; tokens: number; cost_micros: number };
  budget: unknown;
  provider?: string | null;
  reason?: string | null;
  [key: string]: unknown;
};

export type AgentEvalReportMetrics = {
  runs: {
    total: number;
    by_status: Record<string, number>;
    terminal: number;
    success_rate: AgentEvalRatio;
    degraded_rate: AgentEvalRatio;
    failure_rate: AgentEvalRatio;
    takeover_rate: AgentEvalRatio;
  };
  findings: {
    total: number;
    by_status: Record<string, number>;
    with_actions: number;
    manual_only: number;
  };
  reviews: {
    total: number;
    by_decision: Record<string, number>;
    accuracy: AgentEvalRatio;
    correction_rate: AgentEvalRatio;
    rejection_rate: AgentEvalRatio;
  };
  actions: {
    total: number;
    by_status: Record<string, number>;
    confirmation_success_rate: AgentEvalRatio;
  };
  quality: {
    batch_count: number;
    sample_count: number;
    graded_count: number;
    ungraded_count: number;
    grade_counts: Record<string, number>;
    quality_pass_rate: AgentEvalRatio;
    low_quality_rate: AgentEvalRatio;
  };
  synthetic_eval: null | {
    run_id: string;
    set_id: string;
    set_version: number;
    case_count: number;
    status: string;
    confusion_matrix: AgentEvalConfusion;
    accuracy: AgentEvalRatio;
    recall: AgentEvalRatio;
    false_block_rate: AgentEvalRatio;
    false_accept_rate: AgentEvalRatio;
  };
  cost: AgentEvalGatewayStatus;
};

export type AgentEvalReportBody = {
  book_id: string;
  period: string;
  metrics: AgentEvalReportMetrics;
  batches: AgentQualityBatch[];
  thresholds: Record<string, number>;
  checks: AgentEvalCheck[];
  gate_status: string;
  gate_status_label: string;
  definitions: Record<string, string>;
  facts_only: boolean;
  model_used: boolean;
  auto_permission_changes: unknown[];
  auto_l3_enabled: boolean;
  human_review_required_for_governance: boolean;
  governance_note: string;
  data_scope: string;
  redaction_policy: string;
};

export type AgentEvalReport = {
  id: string;
  book_id: string;
  period: string;
  version: number;
  status: string;
  status_label: string;
  report_sha256: string;
  idempotency_key: string;
  generated_by: string;
  generated_at: string;
  model_used: boolean;
  facts_only: boolean;
  human_review_required_for_governance: boolean;
  auto_permission_changes: unknown[];
  report: AgentEvalReportBody;
};

export type AgentEvalReportList = {
  book_id: string;
  period: string | null;
  reports: AgentEvalReport[];
  total: number;
  limit: number;
  offset: number;
  model_used: boolean;
};

export type AgentEvalReportCreateResult = {
  report: AgentEvalReport;
  report_body: AgentEvalReportBody;
  idempotent_replay?: boolean;
  model_used: boolean;
};

export type AgentEvalReportDetail = {
  report: AgentEvalReport;
  report_body: AgentEvalReportBody;
  definitions: Record<string, string>;
  model_used: boolean;
};

export type AgentEvalOpsDashboard = {
  book_id: string;
  generated_at: string;
  runs: AgentEvalReportMetrics['runs'];
  findings: AgentEvalReportMetrics['findings'] & {
    open: number;
    auto_share: AgentEvalRatio;
  };
  actions: AgentEvalReportMetrics['actions'];
  reviews: AgentEvalReportMetrics['reviews'];
  quality_sampling: {
    latest_batch: AgentQualityBatch | null;
    latest_report: null | {
      id: string;
      period: string;
      version: number;
      status: string;
      status_label: string;
      report_sha256: string;
      generated_at: string;
    };
  };
  synthetic_evaluation: null | {
    run_id: string;
    set_id: string;
    set_version: number;
    case_count: number;
    status: string;
    confusion_matrix: AgentEvalConfusion;
    accuracy: AgentEvalRatio;
    recall: AgentEvalRatio;
    false_block_rate: AgentEvalRatio;
    false_accept_rate: AgentEvalRatio;
  };
  cost_budget: AgentEvalGatewayStatus;
  definitions: Record<string, string>;
  gates: {
    quality_gate_required_for_expansion: boolean;
    auto_permission_grant: boolean;
    auto_l3_expansion: boolean;
  };
  facts_only: boolean;
  model_used: boolean;
  automatic_actions: unknown[];
  auto_l3_enabled: boolean;
  auto_permission_changes: unknown[];
};

export type AgentRunSummary = {
  id: string;
  book_id: string;
  task_type: string;
  task_type_label?: string;
  status: string;
  status_label?: string;
  level?: string;
  request?: Record<string, unknown>;
  summary?: Record<string, unknown>;
  degraded_reason?: string | null;
  created_by: string;
  created_at: string;
  finished_at?: string | null;
  taken_over_by?: string | null;
  taken_over_at?: string | null;
  takeover_reason?: string | null;
  findings_count?: number;
  findings_by_status?: Record<string, number>;
  model_used?: boolean;
  deterministic?: boolean;
  human_gate?: boolean;
  writes_performed?: number;
};

export type AgentRunList = {
  book_id: string;
  runs: AgentRunSummary[];
  total: number;
  limit: number;
  offset: number;
};

export type AgentReplayReceipt = {
  id: string;
  idempotency_key: string;
  status: string;
  result: unknown;
  error: string | null;
  actor_id: string;
  created_at: string;
};

export type AgentReplayAction = {
  id: string;
  finding_id: string;
  action_kind: string;
  status: string;
  fingerprint: string;
  preview: unknown;
  expected_suggestion_version: number;
  expires_at: string;
  version: number;
  result: unknown;
  error: string | null;
  created_by: string;
  created_at: string;
  confirmed_by: string | null;
  confirmed_at: string | null;
  receipts: AgentReplayReceipt[];
};

export type AgentReplayFinding = {
  id: string;
  task_type: string;
  status: string;
  title?: string;
  summary?: string;
  confidence?: number;
  confidence_band?: string;
  rule_id?: string;
  source_type?: string;
  source_ref?: string;
  payload?: unknown;
  evidence?: unknown;
  reviews?: unknown[];
  actions?: AgentReplayAction[];
  [key: string]: unknown;
};

export type AgentReplayStep = {
  id: string;
  run_id: string;
  sequence: number;
  tool_name: string;
  action: string;
  step_kind?: string;
  status: string;
  detail: Record<string, unknown>;
  payload?: Record<string, unknown>;
  created_at: string;
};

export type AgentReplayEvent = {
  id: string;
  event_type: string;
  run_id: string | null;
  finding_id: string | null;
  action_id: string | null;
  note: string;
  payload: unknown;
  actor_id: string;
  created_at: string;
};

export type AgentReplayAudit = {
  id: string;
  action: string;
  object_id: string;
  user_id: string;
  details: unknown;
  created_at: string;
};

export type AgentReplayExceptionItem = {
  id: string;
  book_id: string;
  source_type: string;
  source_id: string;
  source_ref: string;
  title: string;
  category: string;
  severity: string;
  status: string;
  priority: string;
  assignee_id: string | null;
  due_at: string | null;
  resolution_code: string | null;
  version: number;
};

export type AgentReplayResponse = {
  run: {
    id: string;
    book_id: string;
    task_type: string;
    status: string;
    request: Record<string, unknown>;
    summary: Record<string, unknown>;
    degraded_reason: string | null;
    result: unknown;
    created_by: string;
    created_at: string;
    finished_at: string | null;
    taken_over_by: string | null;
    taken_over_at: string | null;
    takeover_reason: string | null;
  };
  steps: AgentReplayStep[];
  findings: AgentReplayFinding[];
  events: AgentReplayEvent[];
  audit: AgentReplayAudit[];
  exception_items: AgentReplayExceptionItem[];
  model_gateway: AgentEvalGatewayStatus;
  replay_sha256: string;
  replay_version: string;
  redaction: {
    applied: boolean;
    policy: string;
    masked_fields: number;
    scope: string;
  };
  read_only: boolean;
  model_used: boolean;
  deterministic: boolean;
  auto_permission_changes: unknown[];
};
