import { readFileSync } from 'node:fs';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { AnalyticsWorkbench } from './AnalyticsWorkbench';
import {
  analyticsAgingLabels,
  analyticsDimensionLabels,
  analyticsDimensions,
  analyticsMonthBounds,
  analyticsQuery,
  analyticsReadOnlyNotice,
  analyticsTabs,
  dailyCheckLabels,
  isAnalyticsDate,
  isAnalyticsPeriod,
  operatingCheckLabels,
  operatingDrilldownCheckLabels,
  reimbursementCategories,
  reimbursementCategoryLabels,
  reimbursementCheckLabels,
  reimbursementTypeLabels,
  revenueCategoryLabels,
  revenueCheckLabels,
  revenuePairKeys,
  revenuePairLabels,
  revenueStatusLabels,
  revenueTypeLabels,
} from './analytics-types';
import { ledgerSections } from './ledgers-types';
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
  company_name: '合成客运有限公司',
  permissions: {
    edit: true,
    review: true,
    export: true,
    manage: true,
    pay: false,
  },
};

describe('E2/E3/E5 只读比对与经营分析类型与边界文案', () => {
  it('四个分区、四个维度与只读提示完整', () => {
    expect(analyticsTabs.map((item) => item.id)).toEqual([
      'reimbursement',
      'revenue',
      'operating',
      'daily',
    ]);
    expect(analyticsTabs.map((item) => item.label)).toEqual([
      '发票比对',
      '收入四方比对',
      '经营分析',
      '经营日报',
    ]);
    expect(analyticsDimensions).toEqual(['vehicle', 'driver', 'department', 'project']);
    expect(analyticsDimensionLabels.vehicle).toBe('单车');
    expect(analyticsDimensionLabels.driver).toBe('驾驶员');
    expect(analyticsDimensionLabels.department).toBe('部门');
    expect(analyticsDimensionLabels.project).toBe('项目');
    expect(analyticsReadOnlyNotice).toContain('只读');
    expect(analyticsReadOnlyNotice).toContain('不修改');
    expect(analyticsReadOnlyNotice).toContain('模型不计算税额');
  });

  it('查询参数工具跳过空值并正确编码', () => {
    expect(
      analyticsQuery({
        book_id: 'book-1',
        period: '2026-10',
        as_of: '',
        dimension: undefined,
        batch_id: null,
      }),
    ).toBe('book_id=book-1&period=2026-10');
    expect(analyticsQuery({ book_id: 'book 1', dimension: 'vehicle' })).toBe(
      'book_id=book+1&dimension=vehicle',
    );
  });

  it('期间与日期校验、月度边界确定', () => {
    expect(isAnalyticsPeriod('2026-10')).toBe(true);
    expect(isAnalyticsPeriod('2026-13')).toBe(false);
    expect(isAnalyticsPeriod('2026-1')).toBe(false);
    expect(isAnalyticsDate('2026-10-31')).toBe(true);
    expect(isAnalyticsDate('2026-10-3')).toBe(false);
    expect(analyticsMonthBounds('2026-10')).toEqual({ from: '2026-10-01', to: '2026-10-31' });
    expect(analyticsMonthBounds('2026-02')).toEqual({ from: '2026-02-01', to: '2026-02-28' });
    expect(analyticsMonthBounds('2024-02')).toEqual({ from: '2024-02-01', to: '2024-02-29' });
    expect(analyticsMonthBounds('bad')).toEqual({ from: '', to: '' });
  });

  it('差异类别、差异类型与核对项标签齐全', () => {
    expect(reimbursementCategories).toEqual([
      'duplicate',
      'unreimbursed',
      'unbooked',
      'amount_mismatch',
      'invoice_missing',
      'ambiguous',
    ]);
    for (const key of reimbursementCategories) {
      expect(reimbursementCategoryLabels[key]).toBeTruthy();
    }
    expect(reimbursementTypeLabels.duplicate_invoice).toBe('重复进项发票');
    expect(reimbursementTypeLabels.record_amount_mismatch).toContain('与发票不符');
    expect(reimbursementTypeLabels.record_without_invoice).toContain('缺少发票');
    expect(reimbursementCheckLabels.differences_have_ids).toContain('唯一编号');
    expect(reimbursementCheckLabels.active_plus_excluded).toContain('有效发票');
    expect(analyticsAgingLabels.days_31_60).toBe('31–60 天');
    expect(analyticsAgingLabels.over_90).toBe('90 天以上');
    expect(revenuePairKeys).toEqual([
      'business_vs_book',
      'business_vs_invoice',
      'business_vs_declared',
      'book_vs_invoice',
      'book_vs_declared',
      'invoiced_vs_declared',
    ]);
    for (const key of revenuePairKeys) {
      expect(revenuePairLabels[key]).toBeTruthy();
    }
    expect(revenueCategoryLabels.timing).toBe('时间性差异');
    expect(revenueCategoryLabels.omission).toBe('漏记');
    expect(revenueStatusLabels.matched).toBe('一致');
    expect(revenueStatusLabels.unavailable).toBe('不可用');
    expect(revenueTypeLabels.duplicate_invoice).toBe('重复销项发票');
    expect(revenueTypeLabels.aggregate_pair_diff).toBe('口径汇总差异');
    expect(revenueCheckLabels.pair_diff_arithmetic).toContain('差异');
    expect(operatingCheckLabels.gross_is_revenue_minus_cost_expense).toContain('毛利');
    expect(operatingDrilldownCheckLabels.revenue_reconciles).toContain('汇总收入');
    expect(dailyCheckLabels.days_sum_matches_totals).toContain('每日合计');
  });
});

describe('E2/E3/E5 对账与经营分析挂载与渲染', () => {
  it('单据工作台分区包含对账与经营分析，且挂载 AnalyticsWorkbench', () => {
    const ids = ledgerSections.map((item) => item.id);
    expect(ids).toContain('analytics');
    expect(ledgerSections.find((item) => item.id === 'analytics')?.label).toBe('对账与经营分析');
    expect(ledgerSections.find((item) => item.id === 'analytics')?.hint).toContain('只读');
    const source = readFileSync(new URL('./DocumentsWorkbench.tsx', import.meta.url), 'utf8');
    expect(source).toContain("import { AnalyticsWorkbench } from './AnalyticsWorkbench'");
    expect(source).toContain("section === 'analytics'");
    expect(source).toContain('<AnalyticsWorkbench');
  });

  it('静态渲染包含分区入口、只读提示与账套选择，不出现 undefined', () => {
    const emptyHtml = renderToStaticMarkup(
      createElement(AnalyticsWorkbench, {
        session,
        books: [],
        bookId: '',
        onBookChange: () => {},
      }),
    );
    expect(emptyHtml).toContain('对账与经营分析');
    expect(emptyHtml).toContain('请选择账套后使用对账与经营分析');
    expect(emptyHtml).toContain('只读分析');
    expect(emptyHtml).toContain('不修改发票');
    expect(emptyHtml).not.toContain('undefined');

    const html = renderToStaticMarkup(
      createElement(AnalyticsWorkbench, {
        session,
        books: [book],
        bookId: book.id,
        onBookChange: () => {},
      }),
    );
    expect(html).toContain('对账与经营分析');
    expect(html).toContain('发票比对');
    expect(html).toContain('收入四方比对');
    expect(html).toContain('经营分析');
    expect(html).toContain('经营日报');
    expect(html).toContain('2026年10月账套');
    expect(html).toContain('2026-10');
    expect(html).toContain('只读分析');
    expect(html).toContain('不修改发票');
    expect(html).toContain('模型不计算税额');
    expect(html).not.toContain('undefined');
  });

  it('工作台只使用只读 GET 查询并覆盖五条分析接口', () => {
    const source = readFileSync(new URL('./AnalyticsWorkbench.tsx', import.meta.url), 'utf8');
    expect(source).toContain('/analytics/reimbursement?');
    expect(source).toContain('/analytics/revenue?');
    expect(source).toContain('/analytics/operating?');
    expect(source).toContain('/analytics/operating/${dimension}/');
    expect(source).toContain('/analytics/daily?');
    expect(source).not.toContain("method: 'POST'");
    expect(source).not.toContain("method: 'PUT'");
    expect(source).not.toContain("method: 'DELETE'");
    expect(source).toContain('打开原件');
    expect(source).toContain('下钻');
    expect(source).toContain('不计算');
    expect(source).toContain('口径说明');
  });
});
