import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { DocumentsWorkbench } from './DocumentsWorkbench';
import { RoleWorkbench } from './RoleWorkbench';
import {
  availableDocumentActions,
  createDocumentPayload,
  demoBusinessMenus,
  documentDirectionLabel,
  documentFormError,
  documentStatusLabel,
  documentTypes,
  draftTotalCents,
  draftTotals,
  emptyDocumentDraft,
  formatAttachmentSize,
  formatDocumentTime,
  isDocumentDirection,
  moneyToCents,
  shortActorLabel,
  updateDocumentPayload,
  voucherActionsAvailable,
} from './documents-types';
import { navigationCurrent } from './workspace-navigation';
import { workspaceUsesBook, workspaceViews } from './workspace-route';
import {
  defaultWorkPerspective,
  isWorkPerspectiveId,
  perspectiveById,
  perspectiveNav,
  workPerspectives,
} from './work-perspectives';
import type { WorkspaceProfile } from './workspace-types';

const profile: WorkspaceProfile = {
  role: 'accountant',
  display_role: 'firm_owner',
  can_submit: true,
  can_approve: false,
  can_finance: false,
  can_review: true,
  can_accounting: true,
  can_manage: true,
  can_firm_operations: true,
  companies: [{ id: 'company-a', name: '虚构甲企业' }],
  book_count: 1,
};

const session = {
  token: 'offline',
  mode: 'local',
  firm_name: '虚构所',
  user_name: '虚构管理员',
  firm_id: 'firm-a',
  user_id: 'user-a',
  role: 'owner',
  scope_key: 'offline-a',
};

const allCapabilities = {
  accounting: true,
  monthly: true,
  review: true,
  operations: true,
  quality: true,
  processing: true,
  business: true,
  admin: true,
  access: true,
};

describe('P0 六岗位视角与单据入口', () => {
  it('六个视角都有唯一标识，且每个视角都通向单据工作台', () => {
    expect(workPerspectives.map((item) => item.id)).toEqual([
      'cashier',
      'accountant',
      'tax',
      'reviewer',
      'archive',
      'management',
    ]);
    for (const item of workPerspectives) {
      expect(item.label).toBeTruthy();
      expect(item.title).toBeTruthy();
      expect(item.duty).toBeTruthy();
      expect(item.nav).toContain('documents');
      expect(perspectiveNav(item.id, allCapabilities).some((nav) => nav.id === 'documents')).toBe(
        true,
      );
    }
    expect(isWorkPerspectiveId('cashier')).toBe(true);
    expect(isWorkPerspectiveId('unknown')).toBe(false);
  });

  it('默认视角由服务端呈现角色决定，权限不足时导航会隐藏', () => {
    expect(defaultWorkPerspective('accountant')).toBe('accountant');
    expect(defaultWorkPerspective('reviewer')).toBe('reviewer');
    expect(defaultWorkPerspective('firm_owner')).toBe('management');
    expect(defaultWorkPerspective('finance')).toBeNull();
    expect(perspectiveById('management').label).toBe('管理层');
    const noAccounting = { ...allCapabilities, accounting: false };
    expect(perspectiveNav('reviewer', noAccounting).map((item) => item.id)).toEqual([
      'review',
      'cases',
      'monthly',
    ]);
  });

  it('单据工作台是独立路由，不依赖账套，但保留父级导航归属', () => {
    expect(workspaceViews).toContain('documents');
    expect(workspaceUsesBook('documents')).toBe(false);
    expect(navigationCurrent('documents')).toBe('documents');
  });

  it('工作台视角切换只切换说明与导航，不改变标题契约', () => {
    const html = renderToStaticMarkup(
      createElement(RoleWorkbench, {
        session: session as never,
        profile,
        profileError: '',
        onRetryProfile: () => {},
        onOpenTask: () => {},
        onNavigate: () => {},
        revision: 0,
        perspective: 'reviewer',
        onPerspectiveChange: () => {},
      }),
    );
    expect(html).toContain('岗位工作台 · 复核主管');
    expect(html).toContain('复核主管工作台');
    expect(html).toContain('切换岗位视角');
    expect(html).toContain('只筛选已授权的工作，切换岗位不会增加权限。');
    const plain = renderToStaticMarkup(
      createElement(RoleWorkbench, {
        session: session as never,
        profile,
        profileError: '',
        onRetryProfile: () => {},
        onOpenTask: () => {},
        onNavigate: () => {},
        revision: 0,
      }),
    );
    expect(plain).toContain('岗位工作台 · 共享中心负责人');
    expect(plain).not.toContain('切换岗位视角');
  });
});

describe('P1 前端单据工作台（纯函数与首屏）', () => {
  it('11 个 demo 业务菜单全部映射，未开放能力不伪装成可用', () => {
    expect(demoBusinessMenus).toHaveLength(11);
    expect(demoBusinessMenus.map((item) => item.label)).toEqual([
      '收入确认单',
      '收款核销单',
      '欠费结算单',
      '付款台账',
      '计提摊销台账',
      '计提摊销字典',
      '凭证生成',
      '电子凭证归档',
      '财务报表',
      '科目余额表',
      '经营报表',
    ]);
    expect(demoBusinessMenus.every((item) => item.note.length > 0)).toBe(true);
    expect(
      demoBusinessMenus
        .filter((item) => item.state === 'implemented' || item.state === 'partial')
        .every(
          (item) =>
            item.documentType ||
            item.view ||
            item.section ||
            item.formalBooksPanel ||
            item.fallbackView,
        ),
    ).toBe(true);
    expect(
      demoBusinessMenus.filter((item) => item.section).map((item) => [item.label, item.section]),
    ).toEqual([
      ['欠费结算单', 'arrears'],
      ['付款台账', 'payment'],
      ['计提摊销台账', 'accrual'],
      ['计提摊销字典', 'accrual'],
    ]);
  });

  it('草稿校验、金额换算与更新载荷保持服务端契约', () => {
    expect(documentStatusLabel('submitted')).toBe('待复核');
    expect(documentStatusLabel('reversed')).toBe('已红冲');
    expect(documentTypes.map((item) => item.id)).toEqual([
      'income_confirmation',
      'receipt_settlement',
      'accrual_amortization',
    ]);
    expect(moneyToCents('12.3')).toBe(1230);
    expect(moneyToCents('12.345')).toBeNull();
    expect(moneyToCents('-1')).toBeNull();

    const draft = emptyDocumentDraft('2026-10');
    draft.summary = '已确认收入';
    draft.counterparty = '虚构客户';
    draft.lines = [
      { summary: '应收', direction: 'debit', account_code: '1122', amount: '107.00' },
      { summary: '收入', direction: 'credit', account_code: '6001', amount: '100.50' },
      { summary: '销项税', direction: 'credit', account_code: '2221.01', amount: '6.50' },
    ];
    expect(documentFormError(draft)).toBe('');
    expect(draftTotalCents(draft)).toBe(10700);
    expect(draftTotals(draft)).toEqual({
      debitCents: 10700,
      creditCents: 10700,
      balanced: true,
    });
    expect(createDocumentPayload(draft)).toMatchObject({
      document_type: 'income_confirmation',
      summary: '已确认收入',
      lines: [
        { summary: '应收', direction: 'debit', account_code: '1122', amount: '107.00' },
        { summary: '收入', direction: 'credit', account_code: '6001', amount: '100.50' },
        { summary: '销项税', direction: 'credit', account_code: '2221.01', amount: '6.50' },
      ],
    });
    expect(updateDocumentPayload(draft)).not.toHaveProperty('document_type');
    draft.lines[0].amount = '0';
    expect(documentFormError(draft)).toContain('第 1 行金额必须大于 0');
    draft.lines[0].amount = '1.2.3';
    expect(documentFormError(draft)).toContain('不超过两位小数');
  });

  it('单据行方向、借贷合计与凭证动作由状态决定', () => {
    expect(documentDirectionLabel('debit')).toBe('借');
    expect(documentDirectionLabel('credit')).toBe('贷');
    expect(isDocumentDirection('debit')).toBe(true);
    expect(isDocumentDirection('debit ')).toBe(false);
    const draft = emptyDocumentDraft('2026-10');
    draft.summary = '方向校验测试';
    draft.document_date = '2026-10-15';
    expect(draft.lines[0]?.direction).toBe('debit');
    draft.lines = [
      { summary: '应收', direction: 'debit', account_code: '1122', amount: '100.00' },
      { summary: '收入', direction: 'credit', account_code: '6001', amount: '90.00' },
    ];
    expect(draftTotalCents(draft)).toBe(10000);
    expect(draftTotals(draft)).toMatchObject({
      debitCents: 10000,
      creditCents: 9000,
      balanced: false,
    });
    draft.lines[0].direction = 'sideways' as never;
    expect(documentFormError(draft)).toContain('请选择借方或贷方');

    expect(voucherActionsAvailable({ status: 'approved' })).toEqual({
      generate: true,
      reviewGeneration: false,
      reverse: false,
      reviewReversal: false,
    });
    expect(
      voucherActionsAvailable({
        status: 'approved',
        vouchers: {
          generation: { kind: 'generation', review_request_id: 'r1', status: 'pending' },
        },
      }),
    ).toMatchObject({ generate: false, reviewGeneration: true, reverse: false });
    expect(
      voucherActionsAvailable({
        status: 'approved',
        vouchers: {
          generation: { kind: 'generation', review_request_id: 'r1', status: 'posted' },
        },
      }),
    ).toMatchObject({ generate: false, reviewGeneration: false, reverse: true });
    expect(
      voucherActionsAvailable({
        status: 'approved',
        vouchers: {
          generation: { kind: 'generation', review_request_id: 'r1', status: 'posted' },
          reversal: { kind: 'reversal', review_request_id: 'r2', status: 'pending' },
        },
      }),
    ).toMatchObject({ reverse: false, reviewReversal: true });
    expect(voucherActionsAvailable({ status: 'reversed' })).toEqual({
      generate: false,
      reviewGeneration: false,
      reverse: false,
      reviewReversal: false,
    });
  });

  it('界面动作严格镜像状态机，服务端仍是最终裁决', () => {
    expect(availableDocumentActions('draft')).toMatchObject({
      edit: true,
      submit: true,
      approve: false,
      reject: false,
      cancel: true,
    });
    expect(availableDocumentActions('submitted')).toMatchObject({
      edit: false,
      submit: false,
      approve: true,
      reject: true,
      cancel: true,
    });
    expect(availableDocumentActions('approved')).toEqual({
      edit: false,
      submit: false,
      approve: false,
      reject: false,
      cancel: false,
    });
  });

  it('凭证动作受独立岗位权限约束，附件大小按可读单位展示', () => {
    const pending = {
      status: 'approved' as const,
      vouchers: {
        generation: {
          kind: 'generation' as const,
          review_request_id: 'r1',
          status: 'pending' as const,
        },
      },
    };
    expect(
      voucherActionsAvailable(pending, { voucher_prepare: false, voucher_review: false }),
    ).toEqual({
      generate: false,
      reviewGeneration: false,
      reverse: false,
      reviewReversal: false,
    });
    expect(
      voucherActionsAvailable(pending, { voucher_prepare: true, voucher_review: false }),
    ).toMatchObject({ generate: false, reviewGeneration: false });
    expect(
      voucherActionsAvailable(pending, { voucher_prepare: false, voucher_review: true }),
    ).toMatchObject({ generate: false, reviewGeneration: true });
    expect(
      voucherActionsAvailable(
        { status: 'approved', vouchers: { generation: pending.vouchers.generation } },
        { voucher_prepare: true, voucher_review: true },
      ),
    ).toMatchObject({ generate: false, reviewGeneration: true, reverse: false });
    expect(
      voucherActionsAvailable(
        {
          status: 'approved',
          vouchers: {
            generation: { kind: 'generation', review_request_id: 'r1', status: 'posted' },
          },
        },
        { voucher_prepare: false, voucher_review: true },
      ),
    ).toMatchObject({ generate: false, reviewGeneration: false, reverse: false });
    expect(formatAttachmentSize(0)).toBe('0 B');
    expect(formatAttachmentSize(1024)).toBe('1.0 KB');
    expect(formatAttachmentSize(1024 * 1024)).toBe('1.0 MB');
    expect(formatAttachmentSize(Number.NaN)).toBe('—');
  });

  it('流转记录时间与操作人标识按展示格式输出', () => {
    expect(formatDocumentTime(undefined)).toBe('—');
    expect(formatDocumentTime('not-a-date')).toBe('not-a-date');
    const rendered = formatDocumentTime('2026-12-15T07:00:00Z');
    expect(rendered).not.toContain('T');
    expect(rendered).toMatch(/\d{4}\/\d{2}\/\d{2} \d{2}:\d{2}/);
    expect(shortActorLabel('')).toBe('—');
    expect(shortActorLabel('local-accountant')).toBe('local-ac…');
    expect(shortActorLabel('abc')).toBe('abc');
  });

  it('单据工作台首屏说明用途，不自动编造单据数据', () => {
    const html = renderToStaticMarkup(
      createElement(DocumentsWorkbench, {
        session: session as never,
        onNavigate: () => {},
      }),
    );
    expect(html).toContain('单据工作台');
    expect(html).toContain('收入确认单');
    expect(html).toContain('更多业务入口');
    expect(html).not.toContain('Demo 业务菜单');
  });
});
