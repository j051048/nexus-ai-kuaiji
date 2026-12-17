import { describe, expect, it } from 'vitest';
import {
  memoryCategoryOrder,
  memoryEvaluationLabels,
  memoryGovernanceSummary,
  memoryPayloadSummary,
  memoryScopeSummary,
  memorySourceLabels,
  memoryStateLabel,
  memoryStateTone,
} from './memory-governance';
import type { MemoryGovernanceOverview } from './memory-governance';

const overview: MemoryGovernanceOverview = {
  schema: 'opt12-memory-governance-v1',
  firm_id: 'firm-1',
  company_id: 'company-1',
  book_id: 'book-1',
  period: '2026-10',
  as_of: '2026-10-31T00:00:00+00:00',
  can_manage: true,
  categories: {
    task_context: {
      key: 'task_context',
      label: '任务上下文',
      persistence: 'ephemeral',
      is_persistent: false,
      is_fact: false,
      requires_human_review: false,
      items: [],
      boundary: '仅本次任务临时使用，不写入长期记忆。',
    },
    personal_preferences: {
      key: 'personal_preferences',
      label: '个人偏好',
      persistence: 'personal',
      is_persistent: true,
      display_only: true,
      affects_amounts: false,
      affects_permissions: false,
      is_fact: false,
      requires_human_review: false,
      items: [{ key: 'panel_density', value: 'compact', updated_at: '2026-10-01T00:00:00+00:00' }],
      boundary: '仅归属本人，只影响排序与展示。',
    },
    company_rules: {
      key: 'company_rules',
      label: '企业规则',
      persistence: 'company',
      is_persistent: true,
      is_fact: false,
      requires_human_review: true,
      items: [
        {
          id: 'rule-1',
          rule_key: 'bank_fee_hint',
          title: '手续费提示',
          payload: { note: '优先核对手续费', tags: ['银行'] },
          version: 1,
          status: 'approved',
          proposed_by: 'user-1',
          approved_by: 'user-2',
          approved_at: '2026-10-02T00:00:00+00:00',
          effective_from: null,
          expires_at: null,
          scope_type: 'company',
          book_id: 'book-1',
          period_from: '2026-10',
          period_to: '2026-12',
          owner_id: 'user-1',
          source_type: 'manual',
          evaluation_state: 'not_evaluated',
          resolution_state: 'active',
        },
        {
          id: 'rule-2',
          rule_key: 'pending',
          title: '待批提议',
          payload: {},
          version: 1,
          status: 'proposed',
          proposed_by: 'user-1',
          approved_by: null,
          approved_at: null,
          effective_from: null,
          expires_at: null,
          resolution_state: 'rule_not_approved',
        },
      ],
      boundary: '规则只承载路由与提示。',
    },
    group_policies: {
      key: 'group_policies',
      label: '集团政策',
      persistence: 'group',
      is_persistent: true,
      is_fact: false,
      requires_human_review: true,
      outbound: [
        {
          id: 'grant-1',
          grant_id: 'grant-1',
          policy_id: 'policy-1',
          grantee_company_id: 'company-2',
          status: 'active',
          resolution_state: 'active',
          expires_at: null,
        },
        {
          id: 'grant-2',
          grant_id: 'grant-2',
          policy_id: 'policy-1',
          grantee_company_id: 'company-3',
          status: 'revoked',
          resolution_state: 'grant_revoked',
          revocation_reason: '口径调整',
        },
      ],
      inbound: [],
      boundary: '集团政策仅对已授权、未撤销、未过期且不冲突的目标企业生效。',
    },
    historical_cases: {
      key: 'historical_cases',
      label: '历史案例',
      persistence: 'company',
      is_persistent: true,
      advisory_only: true,
      is_fact: false,
      requires_human_review: true,
      total: 3,
      items: [],
      boundary: '仅作为建议参考，不作为当前事实。',
    },
  },
  resolution: {
    rules: [],
    conflicts: [
      {
        rule_key: 'tax_route',
        reason: 'conflicting_rules',
        message: '同名规则存在冲突定义，未自动采用任何一条',
        candidates: [],
      },
    ],
    excluded: [
      {
        id: 'rule-2',
        rule_key: 'pending',
        title: '待批提议',
        version: 1,
        scope_type: 'company',
        company_id: 'company-1',
        origin: 'own',
        reason: 'rule_not_approved',
        detail: '规则当前状态为 proposed，未生效',
      },
    ],
  },
  boundaries: ['规则按企业、账套、期间、版本、有效期、审核与撤销治理。'],
};

describe('OPT12 记忆治理类型、边界与文案', () => {
  it('五类记忆顺序固定且边界文案可区分', () => {
    expect([...memoryCategoryOrder]).toEqual([
      'task_context',
      'personal_preferences',
      'company_rules',
      'group_policies',
      'historical_cases',
    ]);
    expect(overview.categories.task_context.is_persistent).toBe(false);
    expect(overview.categories.personal_preferences.affects_amounts).toBe(false);
    expect(overview.categories.personal_preferences.affects_permissions).toBe(false);
    expect(overview.categories.company_rules.requires_human_review).toBe(true);
    expect(overview.categories.group_policies.boundary).toContain('撤销');
    expect(overview.categories.historical_cases.advisory_only).toBe(true);
  });

  it('状态与来源文案表达生效、审批、撤销与冲突', () => {
    expect(memoryStateLabel('active')).toBe('已生效');
    expect(memoryStateLabel('conflict')).toContain('冲突');
    expect(memoryStateLabel('rule_not_approved')).toContain('未批准');
    expect(memoryStateLabel('grant_revoked')).toBe('授权已撤销');
    expect(memoryStateLabel('book_mismatch')).toContain('其他账套');
    expect(memoryStateLabel('period_mismatch')).toContain('期间不符');
    expect(memoryStateLabel('unknown_state')).toBe('unknown_state');
    expect(memorySourceLabels.correction).toBe('会计修正候选');
    expect(memorySourceLabels.group_policy).toBe('集团政策');
    expect(memoryEvaluationLabels.failed).toBe('离线评测未通过');
    expect(memoryStateTone('active')).toBe('active');
    expect(memoryStateTone('conflict')).toBe('danger');
    expect(memoryStateTone('proposed')).toBe('pending');
    expect(memoryStateTone('expired')).toBe('muted');
  });

  it('范围、内容摘要与治理计数来自真实返回结构', () => {
    expect(
      memoryScopeSummary({
        scope_type: 'company',
        book_id: 'book-1',
        period_from: '2026-10',
        period_to: '2026-12',
        effective_from: null,
        expires_at: '2026-12-31',
      }),
    ).toBe('企业规则 · 限定账套 book-1 · 限定期间 2026-10 ~ 2026-12 · 有效期 立即 ~ 2026-12-31');
    expect(
      memoryScopeSummary({
        scope_type: 'group',
        book_id: null,
        period_from: null,
        period_to: null,
        effective_from: null,
        expires_at: null,
      }),
    ).toBe('集团政策 · 不限账套 · 不限期间 · 长期有效');
    expect(
      memoryPayloadSummary({
        note: '优先核对手续费',
        tags: ['银行', '手续费'],
        match: { keyword: '手续费', account_code: '6603' },
        priority: 10,
      }),
    ).toBe(
      '提示：优先核对手续费 · 标签：银行、手续费 · 匹配条件：keyword=手续费；account_code=6603 · 排序优先级：10',
    );
    expect(memoryPayloadSummary({})).toBe('未附路由提示');
    expect(memoryGovernanceSummary(overview)).toEqual({
      active_company_rules: 1,
      pending_company_rules: 1,
      conflicts: 1,
      excluded: 1,
      active_group_grants: 1,
      historical_cases: 3,
    });
  });
});
