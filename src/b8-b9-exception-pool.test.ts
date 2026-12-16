import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { DocumentsWorkbench } from './DocumentsWorkbench';
import { AutomationMetricsReport, ExceptionPoolWorkbench } from './ExceptionPoolWorkbench';
import { ledgerSections } from './ledgers-types';
import {
  metricsQuery,
  newIdempotencyKey,
  poolQuery,
  poolSeverityTone,
  poolStatusTone,
  poolTimeText,
  poolTraceDocumentId,
  poolTraceSummary,
  type AutomationMetrics,
  type PoolTrace,
} from './pool-types';
import type { Book, Session } from './types';

const session: Session = {
  token: 'offline-test',
  mode: 'local',
  firm_name: '虚构共享财务中心',
  user_name: '测试用户',
  firm_id: 'firm-1',
  user_id: 'user-1',
  role: 'reviewer',
  scope_key: 'firm-1:user-1',
};

const book: Book = {
  id: 'book-1',
  name: '2026年10月账套',
  period: '2026-10',
  pending_count: 0,
  exception_count: 0,
  approved_count: 0,
  company_id: 'company-1',
  company_name: '合成租赁有限公司',
  permissions: {
    edit: true,
    review: true,
    export: true,
    manage: false,
    pay: false,
    approve_payment: false,
    voucher_prepare: false,
    voucher_review: false,
  },
};

const traceDocument = {
  id: 'doc-1',
  document_no: '记-202610-0001',
  document_type: 'income_confirmation',
  period: '2026-10',
  status: 'draft',
  book_id: 'book-1',
};

function metricsReport(overrides: Partial<AutomationMetrics> = {}): AutomationMetrics {
  return {
    company_id: 'company-1',
    book_id: null,
    document_type: null,
    period: '2026-10',
    window: {
      from: '2026-09-30T16:00:00+00:00',
      to: '2026-10-31T16:00:00+00:00',
      timezone: 'Asia/Shanghai',
      basis: '单据事件时间（UTC ISO8601），半开区间 [from, to)',
    },
    as_of: '2026-12-16T00:00:00+00:00',
    metrics: {
      straight_through_rate: {
        code: 'straight_through_rate',
        label: '直通率',
        value: 0.3333,
        numerator: 1,
        denominator: 3,
        unit: 'ratio',
        display: '33.3%',
        source: 'accounting_document_events',
      },
      exception_rate: {
        code: 'exception_rate',
        label: '异常率',
        value: 0,
        numerator: 0,
        denominator: 3,
        unit: 'ratio',
        display: '0.0%',
        source: 'document_exception_records',
      },
      manual_minutes: {
        code: 'manual_minutes',
        label: '人工处理分钟',
        value: 12.5,
        unit: 'minutes',
        display: '12.5 分钟',
        document_count: 2,
        source: 'accounting_document_events',
      },
      pending_count: {
        code: 'pending_count',
        label: '待处理量',
        value: 4,
        unit: 'count',
        display: '4',
        components: {
          pool_open: 1,
          documents_awaiting_review: 1,
          voucher_requests_pending: 1,
          voucher_requests_approved_unposted: 1,
        },
        source: 'exception_pool_items / accounting_documents / accounting_document_vouchers',
      },
      overdue_count: {
        code: 'overdue_count',
        label: '超时数',
        value: 1,
        unit: 'count',
        display: '1',
        components: { pool_overdue: 1 },
        source: 'exception_pool_items',
      },
    },
    counts: {
      submitted_documents: 3,
      straight_through_documents: 1,
      exception_documents: 0,
      documents_in_scope: 5,
    },
    by_document_type: [
      {
        key: 'income_confirmation',
        label: 'income_confirmation',
        submitted_count: 3,
        straight_through_count: 1,
        straight_through_rate: 0.3333,
        straight_through_display: '33.3%',
        exception_document_count: 0,
        exception_rate: 0,
        exception_display: '0.0%',
      },
    ],
    by_period: [
      {
        key: '2026-10',
        label: '2026-10',
        submitted_count: 3,
        straight_through_count: 1,
        straight_through_rate: 0.3333,
        straight_through_display: '33.3%',
        exception_document_count: 0,
        exception_rate: 0,
        exception_display: '0.0%',
      },
    ],
    definitions: [
      {
        code: 'straight_through_rate',
        name: '直通率',
        numerator: '统计窗口内提交且未经驳回、未登记异常、未撤回凭证申请，且生成凭证已记账的单据数',
        denominator: '统计窗口内提交的单据数（按 submitted 事件时间落入窗口的单据去重）',
        unit: 'ratio',
        time_window: '按单据事件时间（UTC ISO8601，半开区间 [from, to)）',
        source:
          'accounting_document_events / accounting_document_vouchers / document_exception_records',
      },
      {
        code: 'exception_rate',
        name: '异常率',
        numerator: '统计窗口内提交且存在单据异常记录或当前凭证申请已撤回的单据数',
        denominator: '统计窗口内提交的单据数',
        unit: 'ratio',
        time_window: '按单据事件时间（UTC ISO8601，半开区间 [from, to)）',
        source: 'document_exception_records / manual_review_withdrawals',
      },
    ],
    telemetry: {
      event_count: 2,
      by_type: { pool_item_collected: 1, document_submitted: 1 },
      note: '埋点仅用于观测；指标由单据事件与异常池事实重算，埋点缺失或失败不影响指标与业务',
    },
    source: 'document_events',
    computed_at: '2026-12-16T00:00:00+00:00',
    ...overrides,
  };
}

describe('B8/B9 异常池与自动化指标前端纯函数', () => {
  it('查询串只发送有效筛选条件', () => {
    expect(poolQuery({ company_id: 'company-1', book_id: 'book-1' })).toBe(
      '?company_id=company-1&book_id=book-1',
    );
    expect(
      poolQuery({
        company_id: 'company-1',
        status: 'open',
        source_type: 'document',
        overdue: true,
        mine: true,
        q: '  缺少发票  ',
        limit: 20,
        offset: 0,
      }),
    ).toBe(
      '?company_id=company-1&status=open&source_type=document&overdue=true&mine=true&q=%E7%BC%BA%E5%B0%91%E5%8F%91%E7%A5%A8&limit=20&offset=0',
    );
    expect(poolQuery({ company_id: 'company-1', overdue: false, mine: false, q: '   ' })).toBe(
      '?company_id=company-1',
    );
    expect(metricsQuery({ company_id: 'company-1', period: '2026-10', from: '', to: '  ' })).toBe(
      '?company_id=company-1&period=2026-10',
    );
    expect(
      metricsQuery({
        company_id: 'company-1',
        period: '2026-10',
        from: '2026-10-01T00:00:00+08:00',
        to: '2026-10-31T23:59:59+08:00',
      }),
    ).toContain('from=2026-10-01T00%3A00%3A00%2B08%3A00');
  });

  it('状态与严重程度仅影响展示样式', () => {
    expect(poolStatusTone('open')).toBe('danger');
    expect(poolStatusTone('acknowledged')).toBe('pending');
    expect(poolStatusTone('in_progress')).toBe('pending');
    expect(poolStatusTone('resolved')).toBe('ok');
    expect(poolStatusTone('unknown')).toBe('muted');
    expect(poolSeverityTone('blocking')).toBe('danger');
    expect(poolSeverityTone('warning')).toBe('pending');
  });

  it('来源追溯摘要保留原单据、凭证、工单与人工登记证据', () => {
    const documentTrace: PoolTrace = {
      trace_type: 'document',
      available: true,
      label: '单据异常记录',
      record_id: 'dex-1',
      category: 'incomplete',
      category_label: '资料不完整',
      reason: '缺少发票复印件',
      document: traceDocument,
    };
    expect(poolTraceSummary(documentTrace)).toContain('记-202610-0001');
    expect(poolTraceSummary(documentTrace)).toContain('资料不完整');
    expect(poolTraceSummary(documentTrace)).toContain('缺少发票复印件');
    expect(poolTraceDocumentId(documentTrace)).toBe('doc-1');

    const voucherTrace: PoolTrace = {
      trace_type: 'document_voucher',
      available: true,
      label: '凭证申请撤回记录',
      kind_label: '生成凭证',
      reason: '金额待复核',
      document: traceDocument,
    };
    expect(poolTraceSummary(voucherTrace)).toContain('凭证申请：生成凭证');
    expect(poolTraceDocumentId(voucherTrace)).toBe('doc-1');

    const caseTrace: PoolTrace = {
      trace_type: 'case',
      available: true,
      label: '异常工单',
      title: '补开发票',
      state: 'open',
      due_on: '2026-01-01',
    };
    expect(poolTraceSummary(caseTrace)).toContain('补开发票');
    expect(poolTraceSummary(caseTrace)).toContain('要求完成：2026-01-01');
    expect(poolTraceDocumentId(caseTrace)).toBe('');

    const intelligenceTrace: PoolTrace = {
      trace_type: 'intelligence',
      available: true,
      label: '智能核查发现',
      code: 'amount_mismatch',
      event_description: '报销金额与发票金额不一致',
    };
    expect(poolTraceSummary(intelligenceTrace)).toContain('amount_mismatch');
    expect(poolTraceDocumentId(intelligenceTrace)).toBe('');

    const manualTrace: PoolTrace = {
      trace_type: 'manual',
      available: true,
      label: '人工登记',
      source_ref: '银行回单核对',
      detail: '回单金额与台账不一致',
    };
    expect(poolTraceSummary(manualTrace)).toContain('银行回单核对');
    expect(poolTraceDocumentId(manualTrace)).toBe('');

    const unavailableTrace: PoolTrace = {
      trace_type: 'document',
      available: false,
      label: '单据异常记录已不可用',
      document: traceDocument,
    };
    expect(poolTraceDocumentId(unavailableTrace)).toBe('');
    expect(poolTraceSummary(unavailableTrace)).toBe('单据异常记录已不可用');
  });

  it('时间展示按 Asia/Shanghai，不编造缺失时间', () => {
    expect(poolTimeText('2026-12-16T01:30:00+00:00')).toBe('2026-12-16 09:30');
    expect(poolTimeText(null)).toBe('—');
    expect(poolTimeText('')).toBe('—');
    expect(poolTimeText('不是时间')).toBe('不是时间');
  });

  it('人工登记幂等键满足长度与格式', () => {
    const key = newIdempotencyKey();
    expect(key.startsWith('pool-')).toBe(true);
    expect(key.length).toBeGreaterThanOrEqual(8);
    expect(key.length).toBeLessThanOrEqual(120);
    expect(newIdempotencyKey()).not.toBe(key);
  });

  it('单据工作台分区包含异常池与自动化指标', () => {
    const ids = ledgerSections.map((item) => item.id);
    expect(ids).toContain('exceptions');
    expect(ids).toContain('metrics');
    expect(ledgerSections.find((item) => item.id === 'exceptions')?.label).toBe('异常池');
    expect(ledgerSections.find((item) => item.id === 'metrics')?.label).toBe('自动化指标');
  });
});

describe('B8/B9 工作台服务端渲染', () => {
  it('异常池分区展示筛选、人工登记与空态提示', () => {
    const html = renderToStaticMarkup(
      createElement(ExceptionPoolWorkbench, {
        section: 'exceptions',
        session,
        books: [book],
        bookId: book.id,
        onBookChange: () => undefined,
        onOpenDocument: () => undefined,
      }),
    );
    expect(html).toContain('异常池');
    expect(html).toContain('合成租赁有限公司 · 2026年10月账套 · 2026-10');
    expect(html).toContain('同步异常来源');
    expect(html).toContain('异常状态');
    expect(html).toContain('只看超期');
    expect(html).toContain('只看我的');
    expect(html).toContain('人工登记异常');
    expect(html).toContain('异常标题');
    expect(html).toContain('当前筛选下没有异常项');
    expect(html).toContain('未解决异常不会被静默关闭');
    expect(html).not.toContain('自动化指标');
  });

  it('自动化指标分区展示筛选控件，未加载时不显示任何指标数值', () => {
    const html = renderToStaticMarkup(
      createElement(ExceptionPoolWorkbench, {
        section: 'metrics',
        session,
        books: [book],
        bookId: book.id,
        onBookChange: () => undefined,
        onOpenDocument: () => undefined,
      }),
    );
    expect(html).toContain('自动化指标');
    expect(html).toContain('指标期间');
    expect(html).toContain('查询指标');
    expect(html).toContain('刷新指标');
    expect(html).not.toContain('ep-metric-card');
    expect(html).not.toContain('直通率</strong>');
  });

  it('指标报告按服务端返回值展示分子分母、口径、分组与埋点说明', () => {
    const html = renderToStaticMarkup(
      createElement(AutomationMetricsReport, { report: metricsReport() }),
    );
    expect(html).toContain('33.3%');
    expect(html).toContain('分子 1 / 分母 3');
    expect(html).toContain('0.0%');
    expect(html).toContain('12.5 分钟');
    expect(html).toContain('覆盖 2 张单据');
    expect(html).toContain('异常池未解决 1');
    expect(html).toContain('待复核单据 1');
    expect(html).toContain('待复核凭证申请 1');
    expect(html).toContain('已批准未记账 1');
    expect(html).toContain('超时数');
    expect(html).toContain('按单据类型');
    expect(html).toContain('按期间');
    expect(html).toContain('income_confirmation');
    expect(html).toContain('指标口径定义');
    expect(html).toContain(
      '统计窗口内提交且未经驳回、未登记异常、未撤回凭证申请，且生成凭证已记账的单据数',
    );
    expect(html).toContain('埋点观测（不参与指标计算）');
    expect(html).toContain('窗口内埋点事件数：2');
    expect(html).toContain('pool_item_collected 1');
    expect(html).toContain('埋点缺失或失败不影响指标与业务');
    expect(html).toContain('范围内单据 5 张');
  });

  it('无提交单据时比率显示为破折号并明确提示，不冒充 0% 直通', () => {
    const empty = metricsReport({
      counts: {
        submitted_documents: 0,
        straight_through_documents: 0,
        exception_documents: 0,
        documents_in_scope: 2,
      },
      by_document_type: [],
      by_period: [],
      metrics: {
        ...metricsReport().metrics,
        straight_through_rate: {
          ...metricsReport().metrics.straight_through_rate,
          value: null,
          numerator: 0,
          denominator: 0,
          display: '—',
        },
        exception_rate: {
          ...metricsReport().metrics.exception_rate,
          value: null,
          numerator: 0,
          denominator: 0,
          display: '—',
        },
      },
    });
    const html = renderToStaticMarkup(createElement(AutomationMetricsReport, { report: empty }));
    expect(html).toContain('—');
    expect(html).toContain('窗口内暂无提交单据，直通率与异常率按口径显示为“—”，不代表 0% 直通。');
    expect(html).toContain('范围内暂无单据分组');
    expect(html).not.toContain('0.0%');
  });

  it('单据工作台导航包含异常池与自动化指标入口', () => {
    const html = renderToStaticMarkup(createElement(DocumentsWorkbench, { session }));
    expect(html).toContain('异常池');
    expect(html).toContain('自动化指标');
    expect(html).toContain('台账分区');
  });
});
