/// <reference types="node" />
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { DutyRoleMatrix, type DutyMatrix, type DutyRolesResponse } from './DutyRolePanel';
import {
  LedgersWorkbench,
  paymentOrderFundingGate,
  type FundingSourceView,
} from './LedgersWorkbench';
import type { Book, Session } from './types';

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

const book: Book = {
  id: 'book-a',
  name: '2026年10月账套',
  period: '2026-10',
  pending_count: 0,
  exception_count: 0,
  approved_count: 0,
  company_id: 'company-a',
  company_name: '虚构客户',
  permissions: {
    edit: true,
    review: true,
    export: false,
    manage: true,
    pay: true,
    approve_payment: true,
    voucher_prepare: false,
    voucher_review: false,
  },
};

function source(overrides: Partial<FundingSourceView> = {}): FundingSourceView {
  return {
    id: 'src-1',
    book_id: 'book-a',
    source_key: 'oa_approval:OA-2026-001',
    source_type: 'oa_approval',
    source_ref: 'OA-2026-001',
    approval_status: 'approved',
    source_status: 'payable',
    settlement_status: 'unpaid',
    approved_amount_cents: 12000,
    paid_amount_cents: 0,
    reserved_cents: 0,
    available_cents: 12000,
    supplier_name: '虚构供应商',
    payee_account: '6222000000000001',
    review_reason: '',
    version: 1,
    created_at: '2026-10-01T00:00:00+00:00',
    updated_at: '2026-10-01T00:00:00+00:00',
    payable: true,
    ...overrides,
  };
}

describe('OPT02 付款来源前端门禁纯函数', () => {
  it('历史兼容账套未关联来源不因新规则被阻断', () => {
    expect(paymentOrderFundingGate({ funding_source_id: null }, 'legacy', null)).toEqual({
      blockedReason: '',
      sourceBlocked: false,
    });
  });

  it('显式账套未关联来源时阻断制单', () => {
    const gate = paymentOrderFundingGate({ funding_source_id: null }, 'explicit', null);
    expect(gate.blockedReason).toContain('必须关联可付款来源');
    expect(gate.sourceBlocked).toBe(false);
  });

  it('已付款来源阻断第二次付款并明确提示', () => {
    const gate = paymentOrderFundingGate(
      { funding_source_id: 'src-1' },
      'legacy',
      source({ source_status: 'already_paid', settlement_status: 'paid', payable: false }),
    );
    expect(gate.blockedReason).toContain('不得重新发起第二次付款');
    expect(gate.sourceBlocked).toBe(true);
  });

  it('人工核查、关闭、未审批、无余额与来源缺失均阻断制单', () => {
    for (const [item, expected] of [
      [source({ source_status: 'manual_review', payable: false }), '人工核查'],
      [source({ source_status: 'closed', payable: false }), '已关闭'],
      [source({ approval_status: 'unknown' }), '有效审批'],
      [source({ available_cents: 0, payable: false }), '可用余额'],
      [null, '未找到关联的付款来源'],
    ] as const) {
      const gate = paymentOrderFundingGate({ funding_source_id: 'src-1' }, 'legacy', item);
      expect(gate.blockedReason).toContain(expected);
      expect(gate.sourceBlocked).toBe(true);
    }
  });

  it('可付款且审批通过、余额充足的来源放行制单', () => {
    expect(paymentOrderFundingGate({ funding_source_id: 'src-1' }, 'explicit', source())).toEqual({
      blockedReason: '',
      sourceBlocked: false,
    });
  });
});

describe('OPT02 前端首屏与矩阵展示', () => {
  it('付款台账分区展示资金来源与结算区域及不可重付说明', () => {
    const html = renderToStaticMarkup(
      createElement(LedgersWorkbench, {
        section: 'payment',
        session,
        books: [book],
        bookId: book.id,
        onBookChange: () => {},
        onOpenDocument: () => {},
      }),
    );
    expect(html).toContain('资金来源与结算');
    expect(html).toContain('当前资金策略：历史兼容（legacy）');
    expect(html).toContain('已付款来源不可重新开放或再次发起付款');
    expect(html).toContain('来源核准、结算与冲突规则由后端最终校验');
    expect(html).toContain('查询付款台账');
    expect(html).toContain('承接 OA 已付款清单 / 付款申请');
  });

  it('权限矩阵在管理者视图展示资金策略与显式资金授权入口', () => {
    const matrix: DutyMatrix = {
      book_id: 'book-a',
      firm_id: 'firm-a',
      company: { id: 'company-a', name: '虚构客户' },
      archive: { managed: false, note: '未设置档案管理岗' },
      capability_labels: {},
      duty_roles: [],
      document_types: [],
      separation_rules: [],
      funding: {
        mode: 'legacy',
        mode_label: '历史兼容（legacy）',
        explicit_requires_grant: true,
        note: '显式资金授权账套制单需显式授权。',
      },
      users: [
        {
          user_id: 'maker-a',
          user_name: '虚构制单岗',
          firm_role: 'operator',
          company_role: null,
          book_role: 'member',
          duty_roles: [],
          funding_roles: [{ role: 'payment_maker', label: '付款制单人（显式资金授权）' }],
          payment_roles: [],
          voucher_roles: [],
          capabilities: {},
          conflicts: [],
        },
      ],
      can_grant: true,
      generated_at: '2026-10-10T00:00:00+00:00',
    };
    const roles: DutyRolesResponse = {
      book_id: 'book-a',
      can_grant: true,
      archive_managed: false,
      roles: [],
      roles_supported: [],
    };
    const html = renderToStaticMarkup(
      createElement(DutyRoleMatrix, { session, bookId: 'book-a', matrix, roles }),
    );
    expect(html).toContain('资金策略与显式资金授权');
    expect(html).toContain('aria-label="资金策略模式"');
    expect(html).toContain('保存资金策略');
    expect(html).toContain('显式资金授权记录');
    expect(html).toContain('历史兼容影响盘点（只读）');
    expect(html).toContain('付款制单人（显式资金授权）');
    expect(html).toContain('当前为历史兼容策略');
  });

  it('只读矩阵不展示资金策略与资金授权管理入口', () => {
    const matrix: DutyMatrix = {
      book_id: 'book-a',
      firm_id: 'firm-a',
      company: { id: 'company-a', name: '虚构客户' },
      archive: { managed: false, note: '未设置档案管理岗' },
      capability_labels: {},
      duty_roles: [],
      document_types: [],
      separation_rules: [],
      users: [],
      can_grant: false,
      generated_at: '2026-10-10T00:00:00+00:00',
    };
    const roles: DutyRolesResponse = {
      book_id: 'book-a',
      can_grant: false,
      archive_managed: false,
      roles: [],
      roles_supported: [],
    };
    const html = renderToStaticMarkup(
      createElement(DutyRoleMatrix, { session, bookId: 'book-a', matrix, roles }),
    );
    expect(html).not.toContain('资金策略与显式资金授权');
    expect(html).not.toContain('保存资金策略');
  });
});
