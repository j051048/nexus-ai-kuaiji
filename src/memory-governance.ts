export type MemoryResolutionState =
  | 'active'
  | 'conflict'
  | 'proposed'
  | 'approved'
  | 'rejected'
  | 'retired'
  | 'expired'
  | 'revoked'
  | 'grant_revoked'
  | 'grant_expired'
  | 'rule_not_approved'
  | 'rule_retired'
  | 'not_effective'
  | 'book_mismatch'
  | 'period_mismatch'
  | 'not_applicable'
  | 'not_active'
  | string;

export type MemoryRuleLifecycle = {
  status: string;
  scope_type: 'company' | 'group' | string;
  version: number;
  source_type: string;
  source_ref: string;
  owner_id: string | null;
  proposed_by: string | null;
  approved_by: string | null;
  approved_at: string | null;
  effective_from: string | null;
  expires_at: string | null;
  book_id: string | null;
  period_from: string | null;
  period_to: string | null;
  retired_by: string | null;
  retired_at: string | null;
  invalidation_reason: string;
  evaluation_state: string;
};

export type MemoryEvaluation = {
  passed?: boolean;
  failures?: { reason: string }[];
  checks?: { key: string; passed: boolean; reason?: string }[];
};

export type MemoryCompanyRule = {
  id: string;
  rule_key: string;
  title: string;
  payload: Record<string, unknown>;
  version: number;
  status: string;
  proposed_by: string | null;
  approved_by: string | null;
  approved_at: string | null;
  effective_from: string | null;
  expires_at: string | null;
  retired_by?: string | null;
  retired_at?: string | null;
  invalidation_reason?: string;
  scope_type?: string;
  book_id?: string | null;
  period_from?: string | null;
  period_to?: string | null;
  owner_id?: string | null;
  source_type?: string;
  source_ref?: string;
  evaluation_state?: string;
  evaluation?: MemoryEvaluation;
  resolution_state: MemoryResolutionState;
  lifecycle?: MemoryRuleLifecycle;
};

export type MemoryPolicyMeta = {
  id: string;
  rule_key: string;
  title: string;
  version: number;
  status: string;
  scope_type: string;
  company_id: string;
  book_id: string | null;
  period_from: string | null;
  period_to: string | null;
  effective_from: string | null;
  expires_at: string | null;
  source_type: string;
  source_ref: string;
  owner_id: string | null;
  approved_by: string | null;
  approved_at: string | null;
  invalidation_reason: string;
};

export type MemoryGrant = {
  id: string;
  grant_id?: string;
  policy_id: string;
  grantor_company_id?: string;
  grantee_company_id?: string;
  granted_by?: string;
  granted_at?: string;
  expires_at?: string | null;
  revoked_by?: string | null;
  revoked_at?: string | null;
  revocation_reason?: string | null;
  status: string;
  resolution_state?: MemoryResolutionState;
  is_active?: boolean;
  policy?: MemoryPolicyMeta;
  payload?: Record<string, unknown> | null;
  authorization?: {
    grantor_company_id: string;
    grantee_company_id: string;
    granted_by: string;
    granted_at: string;
    expires_at: string | null;
    revoked_at: string | null;
    revocation_reason: string | null;
  };
};

export type MemoryPreference = {
  key: string;
  value: string;
  updated_at: string;
};

export type MemoryHistoricalCase = {
  id: string;
  book_id: string;
  period: string;
  corrected: boolean;
  reviewed_by: string;
  approved_version: number;
  created_at: string;
  advisory_only: boolean;
  is_fact: boolean;
  requires_human_review: boolean;
};

export type MemoryResolutionConflict = {
  rule_key: string;
  reason: string;
  message: string;
  candidates: {
    id: string;
    title: string | null;
    version: number;
    scope_type: string;
    company_id: string;
    origin: string;
  }[];
};

export type MemoryExcludedRule = {
  id: string;
  rule_key: string;
  title: string | null;
  version: number;
  scope_type: string;
  company_id: string;
  origin: string;
  grant_id?: string | null;
  reason: string;
  detail: string;
};

export type MemoryGovernanceOverview = {
  schema: string;
  firm_id: string;
  company_id: string;
  book_id: string | null;
  requested_book_id?: string | null;
  requested_book_accessible?: boolean | null;
  book_scope_notice?: string;
  period: string | null;
  as_of: string;
  can_manage: boolean;
  categories: {
    task_context: {
      key: string;
      label: string;
      persistence: string;
      is_persistent: boolean;
      is_fact: boolean;
      requires_human_review: boolean;
      items: unknown[];
      boundary: string;
    };
    personal_preferences: {
      key: string;
      label: string;
      persistence: string;
      is_persistent: boolean;
      display_only: boolean;
      affects_amounts: boolean;
      affects_permissions: boolean;
      is_fact: boolean;
      requires_human_review: boolean;
      items: MemoryPreference[];
      boundary: string;
    };
    company_rules: {
      key: string;
      label: string;
      persistence: string;
      is_persistent: boolean;
      is_fact: boolean;
      requires_human_review: boolean;
      items: MemoryCompanyRule[];
      boundary: string;
    };
    group_policies: {
      key: string;
      label: string;
      persistence: string;
      is_persistent: boolean;
      is_fact: boolean;
      requires_human_review: boolean;
      outbound: MemoryGrant[];
      inbound: MemoryGrant[];
      boundary: string;
    };
    historical_cases: {
      key: string;
      label: string;
      persistence: string;
      is_persistent: boolean;
      advisory_only: boolean;
      is_fact: boolean;
      requires_human_review: boolean;
      total: number;
      items: MemoryHistoricalCase[];
      boundary: string;
    };
  };
  resolution: {
    rules: {
      id: string;
      rule_key: string;
      title: string;
      version: number;
      scope_type: string;
      origin: string;
    }[];
    conflicts: MemoryResolutionConflict[];
    excluded: MemoryExcludedRule[];
  };
  boundaries: string[];
};

export const memoryCategoryOrder = [
  'task_context',
  'personal_preferences',
  'company_rules',
  'group_policies',
  'historical_cases',
] as const;

export const memoryStateLabels: Record<string, string> = {
  active: '已生效',
  conflict: '同名规则定义冲突，未自动采用',
  proposed: '待批准，尚未生效',
  approved: '已批准',
  rejected: '已驳回',
  retired: '已撤销停用',
  retired_rule: '已撤销停用',
  expired: '已过期',
  revoked: '授权已撤销',
  grant_revoked: '授权已撤销',
  grant_expired: '授权已过期',
  rule_not_approved: '规则未批准，未生效',
  rule_retired: '规则已撤销或失效',
  not_effective: '尚未生效',
  book_mismatch: '限定其他账套，不适用当前账套',
  period_mismatch: '限定期间不符，不适用当前期间',
  not_applicable: '不适用当前范围',
  not_active: '未生效',
};

export const memoryRuleStatusLabels: Record<string, string> = {
  proposed: '待批准',
  approved: '已批准',
  rejected: '已驳回',
  retired: '已撤销停用',
  expired: '已过期',
};

export const memorySourceLabels: Record<string, string> = {
  manual: '人工提议',
  correction: '会计修正候选',
  group_policy: '集团政策',
};

export const memoryEvaluationLabels: Record<string, string> = {
  not_evaluated: '未离线评测',
  passed: '离线评测通过',
  failed: '离线评测未通过',
};

export function memoryStateLabel(state: string | undefined) {
  if (!state) return '未生效';
  return memoryStateLabels[state] ?? state;
}

export function memoryStateTone(state: string | undefined) {
  if (state === 'active' || state === 'approved') return 'active';
  if (
    state === 'conflict' ||
    state === 'failed' ||
    state === 'grant_revoked' ||
    state === 'rule_retired'
  )
    return 'danger';
  if (state === 'proposed' || state === 'not_effective' || state === 'not_evaluated')
    return 'pending';
  return 'muted';
}

export function memoryScopeSummary(rule: {
  scope_type?: string;
  book_id?: string | null;
  period_from?: string | null;
  period_to?: string | null;
  effective_from?: string | null;
  expires_at?: string | null;
}) {
  const scope = rule.scope_type === 'group' ? '集团政策' : '企业规则';
  const book = rule.book_id ? `限定账套 ${rule.book_id}` : '不限账套';
  const period =
    rule.period_from || rule.period_to
      ? `限定期间 ${rule.period_from || '不限'} ~ ${rule.period_to || '不限'}`
      : '不限期间';
  const validity =
    rule.effective_from || rule.expires_at
      ? `有效期 ${rule.effective_from || '立即'} ~ ${rule.expires_at || '长期'}`
      : '长期有效';
  return `${scope} · ${book} · ${period} · ${validity}`;
}

export function memoryPayloadSummary(payload: Record<string, unknown>) {
  const parts: string[] = [];
  if (typeof payload.note === 'string' && payload.note.trim())
    parts.push(`提示：${payload.note.trim()}`);
  if (Array.isArray(payload.tags) && payload.tags.length)
    parts.push(`标签：${payload.tags.map((tag) => String(tag)).join('、')}`);
  if (payload.match && typeof payload.match === 'object') {
    const match = payload.match as Record<string, unknown>;
    const entries = Object.entries(match).filter(([, value]) => String(value ?? '').trim());
    if (entries.length)
      parts.push(
        `匹配条件：${entries.map(([key, value]) => `${key}=${String(value)}`).join('；')}`,
      );
  }
  if (typeof payload.priority === 'number') parts.push(`排序优先级：${payload.priority}`);
  return parts.join(' · ') || '未附路由提示';
}

export function memoryGovernanceSummary(overview: MemoryGovernanceOverview) {
  const rules = overview.categories.company_rules.items;
  const policies = overview.categories.group_policies;
  const activeGrants =
    policies.outbound.filter((grant) => grant.status === 'active').length +
    policies.inbound.filter((grant) => grant.status === 'active').length;
  return {
    active_company_rules: rules.filter((rule) => rule.resolution_state === 'active').length,
    pending_company_rules: rules.filter(
      (rule) => rule.status === 'proposed' && rule.resolution_state !== 'active',
    ).length,
    conflicts: overview.resolution.conflicts.length,
    excluded: overview.resolution.excluded.length,
    active_group_grants: activeGrants,
    historical_cases: overview.categories.historical_cases.total,
  };
}
