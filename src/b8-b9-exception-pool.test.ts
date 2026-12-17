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

function ratioMetric(
  code: string,
  label: string,
  numerator: number,
  denominator: number,
  source: string,
  display?: string,
): AutomationMetrics['metrics']['straight_through_rate'] {
  const value = denominator > 0 ? Math.round((numerator / denominator) * 10000) / 10000 : null;
  return {
    code,
    label,
    value,
    numerator,
    denominator,
    unit: 'ratio',
    display: display ?? (value === null ? '—' : `${(value * 100).toFixed(1)}%`),
    source,
    data_status: denominator > 0 ? 'sufficient' : 'insufficient_denominator',
    period: '2026-10',
    updated_at: '2026-12-16T00:00:00+00:00',
    caliber_version: '2026-12-OPT05-v2',
  };
}

function metricsReport(overrides: Partial<AutomationMetrics> = {}): AutomationMetrics {
  return {
    company_id: 'company-1',
    book_id: 'book-1',
    document_type: null,
    period: '2026-10',
    caliber_version: '2026-12-OPT05-v2',
    caliber_history: [
      { version: '2026-12-B8B9-v1', note: '初版指标' },
      { version: '2026-12-OPT05-v2', note: 'OPT05 口径' },
    ],
    window: {
      from: '2026-09-30T16:00:00+00:00',
      to: '2026-10-31T16:00:00+00:00',
      timezone: 'Asia/Shanghai',
      basis: '单据事件时间（UTC ISO8601），半开区间 [from, to)',
    },
    as_of: '2026-12-16T00:00:00+00:00',
    metrics: {
      straight_through_rate: {
        ...ratioMetric(
          'straight_through_rate',
          '自动直通率',
          1,
          3,
          'accounting_document_events / accounting_document_vouchers',
        ),
        numerator_definition: '系统来源且无人工改动、无异常/撤回/驳回、已批准且已记账的单据数',
        denominator_definition: '统计窗口内提交的单据数（固定包含失败、异常与转人工单据）',
      },
      automated_handling_rate: ratioMetric(
        'automated_handling_rate',
        '自动处理率（至强制复核前）',
        1,
        3,
        'accounting_document_events / ledger source rows',
      ),
      first_pass_rate: ratioMetric(
        'first_pass_rate',
        '一次通过率',
        2,
        3,
        'accounting_document_events / document_exception_records',
      ),
      formal_completion_rate: ratioMetric(
        'formal_completion_rate',
        '正式完成率',
        2,
        3,
        'accounting_document_vouchers',
      ),
      exception_rate: ratioMetric('exception_rate', '异常率', 0, 3, 'document_exception_records'),
      manual_change_rate: ratioMetric(
        'manual_change_rate',
        '人工改动率',
        0,
        3,
        'accounting_document_events / ledger source rows',
      ),
      rejection_rate: ratioMetric('rejection_rate', '驳回率', 1, 3, 'accounting_document_events'),
      process_elapsed_minutes: {
        code: 'process_elapsed_minutes',
        label: '流程历时（分钟）',
        value: 12.5,
        numerator: 750,
        denominator: 2,
        unit: 'minutes_total',
        display: '12.5 分钟',
        document_count: 2,
        is_labour_time: false,
        measure: 'process_elapsed',
        period: '2026-10',
        source: 'accounting_document_events',
        updated_at: '2026-12-16T00:00:00+00:00',
      },
      effective_work_minutes: {
        code: 'effective_work_minutes',
        label: '有效工时（分钟）',
        value: null,
        numerator: null,
        denominator: 0,
        unit: 'minutes_total',
        display: '—',
        data_status: 'insufficient_evidence',
        display_reason:
          '缺少任务开始/暂停/恢复/完成事件与人工抽样核对证据，有效工时留空，不以流程历时推算',
        waiting_seconds_by_category: { wait_queue: null },
        period: '2026-10',
        source: 'worktime_samples',
        updated_at: null,
        caliber_version: '2026-12-OPT05-v2',
      },
      manual_minutes: {
        code: 'manual_minutes',
        label: '人工处理分钟（历史名称，实为流程历时）',
        value: 12.5,
        numerator: 750,
        denominator: 2,
        unit: 'minutes_total',
        display: '12.5 分钟',
        document_count: 2,
        source: 'accounting_document_events',
        is_labour_time: false,
        deprecated: true,
        deprecated_alias_of: 'process_elapsed_minutes',
        period: '2026-10',
        updated_at: '2026-12-16T00:00:00+00:00',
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
    breakdown: {
      automated_handling: 1,
      first_pass: 2,
      formal_completion: 2,
      exception: 0,
      manual_change: 0,
      rejection: 1,
      straight_through: 1,
    },
    exclusions: {
      straight_through_rate: {
        excluded_documents: 2,
        reasons: { manual_source: 1, rejected: 1 },
        reason_labels: {
          manual_source: '人工全程录入（不计自动直通）',
          rejected: '曾被驳回',
        },
      },
    },
    sample_ledger: [
      {
        sample_id: 'doc-1',
        document_no: '记-202610-0001',
        company_id: 'company-1',
        book_id: 'book-1',
        document_type: 'income_confirmation',
        period: '2026-10',
        process_version: '未记录（单据未存流程定义版本，待样本台账补充）',
        process_version_recorded: false,
        source_kind: 'manual',
        flags: {
          automated_handling: false,
          first_pass: true,
          formal_completion: true,
          exception: false,
          manual_change: false,
          rejection: false,
          straight_through: false,
        },
        exclusion_reasons: ['manual_source'],
        submitted_at: '2026-10-15T01:00:00+00:00',
        approved_at: '2026-10-15T02:00:00+00:00',
        process_elapsed_seconds: 3600,
      },
    ],
    counts: {
      submitted_documents: 3,
      straight_through_documents: 1,
      automated_handling_documents: 1,
      first_pass_documents: 2,
      formal_completion_documents: 2,
      manual_change_documents: 0,
      rejection_documents: 1,
      exception_documents: 0,
      documents_in_scope: 5,
    },
    by_company: [
      {
        key: 'company-1',
        label: 'company-1',
        submitted_count: 3,
        straight_through_count: 1,
        straight_through_rate: 0.3333,
        straight_through_display: '33.3%',
        exception_document_count: 0,
        exception_rate: 0,
        exception_display: '0.0%',
        automated_handling_count: 1,
        automated_handling_display: '33.3%',
        first_pass_count: 2,
        first_pass_display: '66.7%',
        formal_completion_count: 2,
        formal_completion_display: '66.7%',
        manual_change_count: 0,
        manual_change_display: '0.0%',
        rejection_count: 1,
        rejection_display: '33.3%',
      },
    ],
    by_book: [],
    by_process_version: [],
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
        numerator:
          '窗口内提交、来源为系统生成（付款台账/计提计划/欠费档案）、未经人工草稿改动、未登记异常、未撤回凭证申请、未被驳回、已批准且生成凭证已记账的单据数',
        denominator:
          '统计窗口内提交的单据数（按 submitted 事件时间落入窗口的单据唯一标识去重，固定包含失败、异常与转人工单据）',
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
    expect(html).toContain('窗口内提交、来源为系统生成（付款台账/计提计划/欠费档案）');
    expect(html).toContain('人工全程录入即使零驳回也不计自动直通');
    expect(html).toContain('自动直通率');
    expect(html).toContain('一次通过率');
    expect(html).toContain('正式完成率');
    expect(html).toContain('流程历时（分钟）');
    expect(html).toContain('有效工时（分钟）');
    expect(html).toContain('缺少任务开始/暂停/恢复/完成事件与人工抽样核对证据');
    expect(html).toContain('期间：2026-10');
    expect(html).toContain('更新时间：2026-12-16T00:00:00+00:00');
    expect(html).toContain('自动直通排除原因');
    expect(html).toContain('人工全程录入（不计自动直通） 1 张');
    expect(html).toContain('按法人');
    expect(html).toContain('按账套');
    expect(html).toContain('按流程版本');
    expect(html).toContain('样本台账');
    expect(html).toContain('doc-1');
    expect(html).toContain('manual_source');
    expect(html).toContain('口径版本：2026-12-OPT05-v2');
    expect(html).toContain('历史指标');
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
        automated_handling_documents: 0,
        first_pass_documents: 0,
        formal_completion_documents: 0,
        manual_change_documents: 0,
        rejection_documents: 0,
      },
      by_document_type: [],
      by_period: [],
      by_company: [],
      by_book: [],
      by_process_version: [],
      sample_ledger: [],
      exclusions: {
        straight_through_rate: {
          excluded_documents: 0,
          reasons: {},
          reason_labels: {},
        },
      },
      metrics: {
        ...metricsReport().metrics,
        straight_through_rate: ratioMetric('straight_through_rate', '自动直通率', 0, 0, 'source'),
        automated_handling_rate: ratioMetric(
          'automated_handling_rate',
          '自动处理率（至强制复核前）',
          0,
          0,
          'source',
        ),
        first_pass_rate: ratioMetric('first_pass_rate', '一次通过率', 0, 0, 'source'),
        formal_completion_rate: ratioMetric('formal_completion_rate', '正式完成率', 0, 0, 'source'),
        exception_rate: ratioMetric('exception_rate', '异常率', 0, 0, 'source'),
        manual_change_rate: ratioMetric('manual_change_rate', '人工改动率', 0, 0, 'source'),
        rejection_rate: ratioMetric('rejection_rate', '驳回率', 0, 0, 'source'),
        process_elapsed_minutes: {
          ...metricsReport().metrics.process_elapsed_minutes,
          value: 0,
          numerator: 0,
          denominator: 0,
          document_count: 0,
          display: '0.0 分钟',
        },
        effective_work_minutes: {
          ...metricsReport().metrics.effective_work_minutes,
          data_status: 'insufficient_denominator',
          display_reason: '窗口内没有提交单据，有效工时无法计算',
        },
      },
    });
    const html = renderToStaticMarkup(createElement(AutomationMetricsReport, { report: empty }));
    expect(html).toContain('—');
    expect(html).toContain('窗口内暂无提交单据，比率按口径显示为“—”');
    expect(html).toContain('范围内暂无单据分组');
    expect(html).toContain('范围内暂无提交样本');
    expect(html).not.toContain('0.0%');
  });

  it('单据工作台导航包含异常池与自动化指标入口', () => {
    const html = renderToStaticMarkup(createElement(DocumentsWorkbench, { session }));
    expect(html).toContain('异常池');
    expect(html).toContain('自动化指标');
    expect(html).toContain('台账分区');
  });
});
