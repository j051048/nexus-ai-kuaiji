import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { VoucherReconciliationTable } from './VoucherReconciliationPanel';
import { DocumentsWorkbench } from './DocumentsWorkbench';
import {
  canWithdrawVoucherRequest,
  reconciliationVoucherLabel,
  voucherAmountCheckLabel,
  voucherBatchResultLine,
  voucherBatchSummary,
  voucherReconciliationQuery,
  voucherReportStageLabel,
  voucherReportStages,
  voucherRetryItem,
  type DocumentVoucherBatchResponse,
  type DocumentVoucherBatchResult,
  type DocumentVoucherReconciliationItem,
  type DocumentVoucherReconciliationResponse,
} from './documents-types';
import type { Session } from './types';

const session: Session = {
  token: 'offline-test',
  mode: 'local',
  firm_id: 'firm-1',
  firm_name: '虚构共享财务中心',
  user_id: 'user-1',
  user_name: '测试用户',
  role: 'reviewer',
  scope_key: 'firm-1:user-1',
};

function batchResult(
  overrides: Partial<DocumentVoucherBatchResult> = {},
): DocumentVoucherBatchResult {
  return {
    book_id: 'book-1',
    document_id: 'doc-1',
    expected_version: 2,
    kind: 'generation',
    success: true,
    status_code: 200,
    error: '',
    document_no: '记-202612-0001',
    status: 'approved',
    status_label: '已批准',
    version: 2,
    voucher_stage: 'pending',
    voucher_stage_label: '待复核',
    ...overrides,
  };
}

function reconcileItem(
  overrides: Partial<DocumentVoucherReconciliationItem> = {},
): DocumentVoucherReconciliationItem {
  return {
    id: 'doc-1',
    book_id: 'book-1',
    document_type: 'income_confirmation',
    document_type_label: '收入确认单',
    document_no: '记-202612-0001',
    period: '2026-12',
    document_date: '2026-12-15',
    summary: '虚构收入确认',
    counterparty: '虚构客户甲',
    total_amount_cents: 10000,
    total_amount: '100.00',
    status: 'approved',
    status_label: '已批准',
    version: 2,
    stage: 'not_requested',
    stage_label: '未申请生成',
    generation_status: 'not_requested',
    generation_status_label: '未申请生成',
    reversal_status: 'not_requested',
    reversal_status_label: '未申请生成',
    generation: null,
    reversal: null,
    amount_matched: null,
    reversal_amount_matched: null,
    reversal_pending: false,
    withdrawn_reversal: false,
    needs_attention: true,
    anomalies: [],
    ...overrides,
  };
}

function report(
  items: DocumentVoucherReconciliationItem[],
): DocumentVoucherReconciliationResponse {
  return {
    book_id: 'book-1',
    book_name: '演示账套',
    company_id: 'company-1',
    company_name: '虚构演示公司',
    period: '2026-12',
    document_type: null,
    generated_at: '2026-12-15T10:00:00+08:00',
    summary: {
      documents: items.length,
      amount_cents: 10000,
      amount: '100.00',
      needs_attention: 1,
      amount_mismatch: 0,
      reversal_pending: 0,
      withdrawn_reversal: 0,
      by_stage: { not_requested: 1 },
      by_stage_amount_cents: { not_requested: 10000 },
      by_stage_amount: { not_requested: '100.00' },
    },
    items,
    total: items.length,
    limit: 20,
    offset: 0,
    has_more: false,
  };
}

describe('B5 凭证阶段与对账标签', () => {
  it('覆盖未申请到已红冲全部阶段', () => {
    expect(voucherReportStages).toEqual([
      'not_requested',
      'withdrawn',
      'pending',
      'approved',
      'posted',
      'reversed',
    ]);
    expect(voucherReportStageLabel('approved')).toBe('已复核待记账');
    expect(voucherReportStageLabel('unknown_stage')).toBe('unknown_stage');
    expect(voucherReportStageLabel(null)).toBe('—');
    expect(voucherAmountCheckLabel(true)).toBe('一致');
    expect(voucherAmountCheckLabel(false)).toBe('不一致');
    expect(voucherAmountCheckLabel(null)).toBe('—');
  });

  it('汇总与结果行区分成功、失败与重试次数', () => {
    const response: DocumentVoucherBatchResponse = {
      action: 'reversal',
      kind: 'reversal',
      book_id: 'book-1',
      total: 2,
      succeeded: 1,
      failed: 1,
      results: [],
    };
    expect(voucherBatchSummary(response)).toBe(
      '批量申请红冲完成：共 2 张，成功 1 张，失败 1 张。',
    );
    expect(
      voucherBatchResultLine(
        batchResult({ attempt: 2, request_version: 2 }),
        'fallback',
      ),
    ).toBe('记-202612-0001：成功（待复核，第 2 次申请，v2）');
    expect(
      voucherBatchResultLine(
        batchResult({
          success: false,
          status_code: 409,
          error: '单据状态已变化',
          status_label: '已红冲',
          version: 4,
        }),
        'fallback',
      ),
    ).toBe(
      '记-202612-0001：失败（409 单据状态已变化） 当前单据 已红冲 v4 当前凭证阶段 待复核',
    );
  });

  it('重试项沿用最新版本号并保留红冲原因', () => {
    const reversal = voucherRetryItem(
      batchResult({
        kind: 'reversal',
        success: false,
        expected_version: 3,
        version: 5,
        document_no: undefined,
      }),
      'book-1',
      '整批红冲调整',
    );
    expect(reversal).toEqual({
      book_id: 'book-1',
      document_id: 'doc-1',
      expected_version: 5,
      kind: 'reversal',
      reason: '整批红冲调整',
    });
    const generation = voucherRetryItem(
      batchResult({
        kind: 'generation',
        book_id: undefined,
        version: undefined,
        expected_version: 2,
      }),
      '',
    );
    expect(generation).toBeNull();
    expect(
      voucherRetryItem(
        batchResult({
          kind: 'generation',
          book_id: undefined,
          version: undefined,
          expected_version: 2,
        }),
        'book-2',
      ),
    ).toEqual({
      book_id: 'book-2',
      document_id: 'doc-1',
      expected_version: 2,
      kind: 'generation',
    });
  });

  it('对账查询串仅发送有效期间与单据类型', () => {
    const query = new URLSearchParams(
      voucherReconciliationQuery({
        period: ' 2026-12 ',
        documentType: 'income_confirmation',
        offset: 20,
        limit: 20,
      }),
    );
    expect(query.get('period')).toBe('2026-12');
    expect(query.get('document_type')).toBe('income_confirmation');
    expect(query.get('offset')).toBe('20');
    expect(query.get('limit')).toBe('20');
    const empty = new URLSearchParams(
      voucherReconciliationQuery({ documentType: 'all', period: '' }),
    );
    expect(empty.has('period')).toBe(false);
    expect(empty.has('document_type')).toBe(false);
  });

  it('仅本人提交的待复核申请且账套可编辑时可撤回', () => {
    const detail = {
      vouchers: {
        generation: {
          kind: 'generation' as const,
          review_request_id: 'req-1',
          status: 'pending',
          prepared_by: 'user-1',
          withdrawn: false,
        },
        reversal: {
          kind: 'reversal' as const,
          review_request_id: 'req-2',
          status: 'pending',
          prepared_by: 'user-2',
          withdrawn: false,
        },
      },
    };
    expect(canWithdrawVoucherRequest(detail, 'generation', 'user-1', true)).toBe(true);
    expect(canWithdrawVoucherRequest(detail, 'generation', 'user-2', true)).toBe(false);
    expect(canWithdrawVoucherRequest(detail, 'generation', 'user-1', false)).toBe(false);
    expect(canWithdrawVoucherRequest(detail, 'reversal', 'user-1', true)).toBe(false);
    expect(
      reconciliationVoucherLabel({
        kind: 'generation' as const,
        status: 'posted',
        status_label: '已记账',
        attempt: 2,
        voucher: {
          voucher_type: '记',
          voucher_no: 1,
          voucher_no_label: '记字1号',
        },
      } as never),
    ).toBe('已记账 · 第 2 次申请 · 记字1号');
  });
});

describe('B5 对账表与工作台渲染', () => {
  it('对账表展示单据金额、凭证阶段、异常项与操作入口', () => {
    const html = renderToStaticMarkup(
      createElement(VoucherReconciliationTable, {
        report: report([
          reconcileItem({
            anomalies: ['单据已红冲但红冲凭证未记账'],
            withdrawn_reversal: true,
            reversal: {
              kind: 'reversal',
              status: 'withdrawn',
              status_label: '已撤回',
              withdrawal_reason: '科目选错',
              attempt: 2,
            } as never,
          }),
        ]),
        onOpenDocument: () => undefined,
      }),
    );
    expect(html).toContain('凭证对账清单');
    expect(html).toContain('记-202612-0001');
    expect(html).toContain('¥100.00');
    expect(html).toContain('未申请生成');
    expect(html).toContain('已撤回');
    expect(html).toContain('撤回原因：科目选错');
    expect(html).toContain('第 2 次申请');
    expect(html).toContain('单据已红冲但红冲凭证未记账');
    expect(html).toContain('查看单据');
    expect(html).toContain('is-attention');
  });

  it('工作台首屏包含凭证对账模式与批量凭证申请入口', () => {
    const html = renderToStaticMarkup(
      createElement(DocumentsWorkbench, { session }),
    );
    expect(html).toContain('凭证对账');
    expect(html).toContain('我的待办');
    expect(html).toContain('批量凭证申请');
    expect(html).toContain('批量申请生成凭证');
    expect(html).toContain('批量类型：生成凭证');
    expect(html).toContain('批量类型：红冲');
    expect(html).toContain('批量申请红冲');
    expect(html).toContain('不自动复核或入账');
  });
});
