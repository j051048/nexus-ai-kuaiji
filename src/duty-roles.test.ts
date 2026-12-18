/// <reference types="node" />
import { readFileSync } from 'node:fs';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { DutyRoleMatrix, type DutyMatrix, type DutyRolesResponse } from './DutyRolePanel';
import type { Session } from './types';

const session: Session = {
  token: 'offline',
  mode: 'local',
  firm_name: '虚构所',
  user_name: '虚构负责人',
  firm_id: 'firm-a',
  user_id: 'owner-a',
  role: 'owner',
  scope_key: 'offline-a',
};

const matrix: DutyMatrix = {
  book_id: 'book-a',
  firm_id: 'firm-a',
  company: { id: 'company-a', name: '虚构客户' },
  archive: {
    managed: true,
    note: '本账套已设置档案管理岗：导出/出档仅由档案管理岗与管理者执行。',
  },
  capability_labels: {
    read: '查看账套',
    edit: '录入/编辑单据与台账',
    review: '独立复核',
    export: '导出/出档',
    pay: '付款制单/提交',
    approve_payment: '付款审批',
    voucher_prepare: '生成凭证/申请红冲',
    voucher_review: '复核凭证/复核红冲',
  },
  duty_roles: [
    {
      value: 'accounting_operator',
      label: '核算经办',
      description: '录入、编辑、提交会计单据并编制凭证草稿（不得复核）。',
      capabilities: ['edit'],
      capability_labels: ['录入/编辑单据与台账'],
      conflicts_with: ['independent_reviewer', 'review_supervisor'],
    },
    {
      value: 'review_supervisor',
      label: '复核主管',
      description: '独立复核会计单据、凭证与付款审批（须与经办岗分离）。',
      capabilities: ['review', 'approve_payment'],
      capability_labels: ['独立复核', '付款审批'],
      conflicts_with: ['accounting_operator', 'funds_operator', 'tax_operator'],
    },
  ],
  document_types: [
    {
      key: 'document_chain',
      label: '会计业务单据',
      description: '草稿、编辑、提交、独立复核、作废与证据附件。',
      capabilities: ['edit', 'review'],
    },
  ],
  separation_rules: [
    '经办岗（核算/资金/税务）与复核岗（复核主管/独立复核人）不得由同一账号兼任。',
    '付款制单人与审批人必须不同；单据制单人与复核人必须不同；单据凭证生成与复核必须不同。',
  ],
  users: [
    {
      user_id: 'maker-a',
      user_name: '虚构经办人',
      firm_role: 'operator',
      company_role: null,
      book_role: 'viewer',
      duty_roles: [
        {
          role: 'accounting_operator',
          label: '核算经办',
          capabilities: ['edit'],
          capability_labels: ['录入/编辑单据与台账'],
        },
      ],
      payment_roles: [],
      voucher_roles: [{ role: 'voucher_maker', label: '单据凭证制单岗' }],
      capabilities: {
        read: true,
        edit: true,
        review: false,
        export: false,
        pay: false,
        approve_payment: false,
        voucher_prepare: true,
        voucher_review: false,
      },
      conflicts: [],
    },
    {
      user_id: 'cashier-a',
      user_name: '虚构出纳',
      firm_role: 'operator',
      company_role: null,
      book_role: 'viewer',
      duty_roles: [],
      payment_roles: [{ role: 'cashier', label: '出纳' }],
      voucher_roles: [],
      capabilities: {
        read: true,
        edit: false,
        review: false,
        export: false,
        pay: true,
        approve_payment: false,
        voucher_prepare: false,
        voucher_review: false,
      },
      conflicts: ['出纳不得兼任复核或档案管理职责岗位。'],
    },
  ],
  can_grant: true,
  generated_at: '2026-10-10T00:00:00+00:00',
};

const roles: DutyRolesResponse = {
  book_id: 'book-a',
  can_grant: true,
  archive_managed: true,
  roles: [
    {
      id: 'grant-1',
      user_id: 'maker-a',
      user_name: '虚构经办人',
      role: 'accounting_operator',
      role_label: '核算经办',
      state: 'active',
      reason: '安排核算经办',
      granted_by: 'owner-a',
      granted_at: '2026-10-01T00:00:00+00:00',
      revoked_by: null,
      revoked_at: null,
    },
    {
      id: 'grant-2',
      user_id: 'reviewer-a',
      user_name: '虚构复核人',
      role: 'review_supervisor',
      role_label: '复核主管',
      state: 'revoked',
      reason: '岗位调整',
      granted_by: 'owner-a',
      granted_at: '2026-09-01T00:00:00+00:00',
      revoked_by: 'owner-a',
      revoked_at: '2026-10-02T00:00:00+00:00',
    },
  ],
  roles_supported: [
    {
      value: 'accounting_operator',
      label: '核算经办',
      description: '录入、编辑、提交会计单据并编制凭证草稿（不得复核）。',
      capabilities: ['edit'],
      capability_labels: ['录入/编辑单据与台账'],
    },
    {
      value: 'review_supervisor',
      label: '复核主管',
      description: '独立复核会计单据、凭证与付款审批（须与经办岗分离）。',
      capabilities: ['review', 'approve_payment'],
      capability_labels: ['独立复核', '付款审批'],
    },
  ],
};

describe('B7 岗位职责与权限矩阵界面', () => {
  it('renders separation rules, capability matrix, conflicts and both active and revoked grants', () => {
    const html = renderToStaticMarkup(
      createElement(DutyRoleMatrix, {
        session,
        bookId: 'book-a',
        matrix,
        roles,
      }),
    );
    expect(html).toContain('岗位职责与权限矩阵');
    expect(html).toContain('本账套已设置档案管理岗');
    expect(html).toContain('经办岗（核算/资金/税务）与复核岗');
    expect(html).toContain('虚构经办人');
    expect(html).toContain('核算经办');
    expect(html).toContain('单据凭证制单岗');
    expect(html).toContain('录入/编辑单据与台账');
    expect(html).toContain('生成凭证/申请红冲');
    expect(html).toContain('出纳不得兼任复核或档案管理职责岗位。');
    expect(html).toContain('生效中');
    expect(html).toContain('已撤销');
    expect(html).toContain('授予岗位职责');
    expect(html).toContain('撤销所选岗位');
    expect(html).toContain('aria-label="职责分离规则"');
    expect(html).toContain('aria-label="成员权限与冲突矩阵"');
  });

  it('hides grant controls for read-only viewers and offers no grants message', () => {
    const html = renderToStaticMarkup(
      createElement(DutyRoleMatrix, {
        session,
        bookId: 'book-a',
        matrix: { ...matrix, can_grant: false },
        roles: { ...roles, can_grant: false, roles: [] },
      }),
    );
    expect(html).not.toContain('授予岗位职责');
    expect(html).not.toContain('撤销所选岗位');
    expect(html).toContain('尚未授予任何职责岗位。');
    expect(html).toContain('本账套已设置档案管理岗');
  });

  it('renders an inline error instead of an empty matrix when loading failed', () => {
    const html = renderToStaticMarkup(
      createElement(DutyRoleMatrix, {
        session,
        bookId: 'book-a',
        matrix: null,
        roles: null,
        error: '无权查看这本账',
      }),
    );
    expect(html).toContain('role="alert"');
    expect(html).toContain('无权查看这本账');
    expect(html).not.toContain('成员权限与冲突矩阵');
  });

  it('uses design tokens in the duty-role stylesheet and never hard-coded hex colours', () => {
    const css = readFileSync(new URL('./duty-roles.css', import.meta.url), 'utf8');
    expect(css).not.toMatch(/#[0-9a-fA-F]{3,8}\b/);
    expect(css).toContain('var(--border)');
    expect(css).toContain('var(--surface)');
    expect(css).toContain('var(--text-secondary)');
  });
});
