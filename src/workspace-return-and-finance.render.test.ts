/// <reference types="node" />
import { readFileSync } from 'node:fs';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { WorkspaceHome } from './WorkspaceHome';
import { FirmCockpitContent } from './FirmCockpit';
import type { FirmSnapshot } from './firm-cockpit-focus';
import type { Session } from './types';
import type { WorkspaceProfile, WorkspaceTask, WorkspaceTasks } from './workspace-types';

const session: Session = {
  token: 'offline-test',
  mode: 'local',
  firm_id: 'firm-1',
  firm_name: '虚构共享财务中心',
  user_id: 'user-1',
  user_name: '测试用户',
  role: 'client_member',
  scope_key: 'firm-1:user-1',
};

function makeTask(overrides: Partial<WorkspaceTask>): WorkspaceTask {
  return {
    key: 'business:ev-1',
    kind: 'business',
    ref: 'ev-1',
    company_id: 'comp-1',
    company_name: '虚构澄光精密科技有限公司',
    book_id: null,
    event_id: 'ev-1',
    draft_id: null,
    batch_id: null,
    title: '十一月车辆维修费用报销',
    state: 'returned',
    priority: 1,
    due_on: null,
    updated_at: '2026-11-10T00:00:00Z',
    bucket: 'action',
    action_label: '修改并重提',
    responsible: '我',
    overdue: false,
    amount: '188.50',
    ...overrides,
  };
}

function renderHome(profile: WorkspaceProfile, initialTasks: WorkspaceTasks) {
  return renderToStaticMarkup(
    createElement(WorkspaceHome, {
      session,
      profile,
      profileError: '',
      initialTasks,
      revision: 0,
      onRetryProfile: () => {},
      onOpen: () => {},
      onNew: () => {},
      onReview: () => {},
      onAccounting: () => {},
      onBusiness: () => {},
      onMaterials: () => {},
    }),
  );
}

describe('员工退回卡与企业财务待核验队列真实样本回归', () => {
  const employeeProfile: WorkspaceProfile = {
    role: 'employee',
    display_role: 'employee',
    can_submit: true,
    can_approve: false,
    can_finance: false,
    can_review: false,
    can_accounting: false,
    can_manage: false,
    companies: [{ id: 'comp-1', name: '虚构澄光精密科技有限公司' }],
    book_count: 0,
  };

  it('员工退回卡独立展示普通单据摘要与审批人真实退回原因，分页时明确当前页范围', () => {
    const html = renderHome(employeeProfile, {
      tasks: [
        makeTask({
          title: '十一月车辆维修费用报销',
          return_reason: '请补充本次差旅用途和行程原件',
        }),
      ],
      counts: { action: 25, waiting: 1 },
      pagination: { total: 25, limit: 20, offset: 0, has_more: true },
    });
    expect(html).toContain('当前页有 1 单被退回');
    expect(html).toContain('十一月车辆维修费用报销');
    expect(html).toContain('退回原因：');
    expect(html).toContain('请补充本次差旅用途和行程原件');
    expect(html).toContain('去补件');
  });

  it('退回卡样式显式覆盖旧 28px 网格并保证按钮至少 44px 触控高度', () => {
    const css = readFileSync(new URL('./workspace.css', import.meta.url), 'utf8');
    expect(css).toMatch(/\.workspace-intake-actions > \.workspace-returned[\s\S]*?display:\s*flex/);
    expect(css).toMatch(
      /\.workspace-returned-actions > \.button\s*\{[^}]*min-height:\s*var\(--control-height-touch\)/,
    );
  });

  it('财务队列存在非空卡点汇总时不重复显示“需要我处理”，并将卡点融入单行队列表头', () => {
    const financeProfile: WorkspaceProfile = {
      role: 'finance',
      display_role: 'finance',
      can_submit: true,
      can_approve: false,
      can_finance: true,
      can_review: false,
      can_accounting: false,
      can_manage: false,
      companies: [{ id: 'comp-1', name: '虚构澄光精密科技有限公司' }],
      book_count: 0,
    };
    const html = renderHome(financeProfile, {
      tasks: [1, 2, 3, 4].map((index) =>
        makeTask({
          key: `finance:f-${index}`,
          kind: 'finance',
          ref: `f-${index}`,
          event_id: `f-${index}`,
          title: `出租车维修报销-${index}`,
          state: 'department_approved',
          action_label: '核验资料',
          responsible: '企业财务',
          amount: '38.20',
        }),
      ),
      counts: { action: 4, waiting: 0 },
      backlog_summary: [
        {
          code: 'shared_center',
          label: '共享中心（待处理）',
          count: 4,
          eta_minutes: 20,
          eta_label: '约 20 分钟',
        },
      ],
      pagination: { total: 4, limit: 20, offset: 0, has_more: false },
    });
    expect(html.match(/需要我处理/g)).toHaveLength(1);
    expect(html).toContain('当前页卡点：共享中心 4');
    expect(html).toContain('class="workspace-finance-backlog"');
  });

  it('经营驾驶舱日常概览把首要风险与卡点放在趋势图之前', () => {
    const insights = readFileSync(new URL('./FirmInsights.tsx', import.meta.url), 'utf8');
    const riskLeadIdx = insights.indexOf('aria-label="首要风险与卡点"');
    const chartsIdx = insights.indexOf('{chartsBlock}', riskLeadIdx);
    expect(riskLeadIdx).toBeGreaterThan(0);
    expect(chartsIdx).toBeGreaterThan(riskLeadIdx);
  });

  it('集团总览多账套与未开通两家企业按钮带有各自企业无障碍标识并保留高亮焦点类', () => {
    const snapshot: FirmSnapshot = {
      period: '2026-10',
      summary: {
        clients: 2,
        opened: 1,
        closed: 0,
        overdue: 1,
        exceptions: 0,
        risk_clients: 1,
        projection_stale: 0,
      },
      companies: [
        {
          company_id: 'comp-multi',
          company_name: '虚构多账套子公司',
          period: '2026-10',
          period_status: 'open',
          book_id: null,
          book_count: 2,
          stage: 'intake',
          lead_user_id: 'u-lin',
          lead_name: '林会计',
          reviewer_name: '周复核',
          due_on: '2026-10-25',
          risk: 1,
          tasks: { intake: 2, review: 0, exception: 0, delivery: 0, overdue: 1 },
        },
        {
          company_id: 'comp-open',
          company_name: '虚构待开通子公司',
          period: '2026-10',
          period_status: 'unopened',
          book_id: null,
          book_count: 0,
          stage: 'unopened',
          lead_user_id: null,
          lead_name: '',
          reviewer_name: '',
          due_on: '',
          risk: 1,
          tasks: { intake: 0, review: 0, exception: 0, delivery: 0, overdue: 0 },
        },
      ],
      coordination: [
        {
          company_id: 'comp-multi',
          company_name: '虚构多账套子公司',
          period: '2026-10',
          period_status: 'open',
          book_id: null,
          book_count: 2,
          stage: 'intake',
          lead_user_id: 'u-lin',
          lead_name: '林会计',
          reviewer_name: '周复核',
          due_on: '2026-10-25',
          risk: 1,
          tasks: { intake: 2, review: 0, exception: 0, delivery: 0, overdue: 1 },
        },
        {
          company_id: 'comp-open',
          company_name: '虚构待开通子公司',
          period: '2026-10',
          period_status: 'unopened',
          book_id: null,
          book_count: 0,
          stage: 'unopened',
          lead_user_id: null,
          lead_name: '',
          reviewer_name: '',
          due_on: '',
          risk: 1,
          tasks: { intake: 0, review: 0, exception: 0, delivery: 0, overdue: 0 },
        },
      ],
      stages: {},
      risks: [],
      workload: [],
      pagination: { total: 2, limit: 20, offset: 0, has_more: false },
    };
    const html = renderToStaticMarkup(
      createElement(FirmCockpitContent, {
        data: snapshot,
        focusedCompanyId: 'comp-open',
        onOpenBook: () => {},
        onOpenInbox: () => {},
        onMonthly: () => {},
        onOnboarding: () => {},
      }),
    );
    expect(html).toContain('aria-label="选择虚构多账套子公司本月账套"');
    expect(html).toContain('aria-label="安排虚构待开通子公司本月开通"');
    expect(html).toContain(
      'data-company-id="comp-open" class="cockpit-client needs-coordination is-focused"',
    );
  });
});
