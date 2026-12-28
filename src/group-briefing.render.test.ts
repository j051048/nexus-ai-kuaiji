import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { pendingForBriefing } from './group-briefing-data';
import GroupBriefing, { WorkSummary } from './GroupBriefing';
import type { Insights } from './FirmInsights';
import type { ComparisonRow } from './firm-comparison';
import type { Session } from './types';
import type { WorkloadCompany } from './efficiency-workload';

const period = '2026-11';
const matrix = {
  row_key: 'book:b',
  book_id: 'b',
  company_id: 'a',
  company_name: '合成甲',
  book_name: '一套',
  period,
  has_report: true,
  owner_name: '个人姓名不得投屏',
  top_blocker: '敏感备注',
  steps: { close: { status: 'done' } },
};
const data = {
  period,
  generated_on: '2026-12-03',
  financial: {
    known_books: 1,
    complete: true,
    totals_comparable: true,
    cash_closing_cents: 12500,
    revenue_cents: 20000,
    expenses_cents: 30000,
    profit_cents: -10000,
  },
  kpis: {
    companies: 1,
    books: 1,
    closed: 1,
    review_pending: 12,
    materials_pending: 4,
    overdue: 2,
    blocked: 2,
    exceptions: 3,
    notification_unknown: 1,
  },
  close_matrix: [matrix],
} as unknown as Insights;
const row = {
  book_id: 'b',
  company_id: 'a',
  company_name: '合成甲',
  known: true,
  report_version: 2,
  report_status: 'reviewed',
  ...data.financial,
} as unknown as ComparisonRow;

function render(overrides: Partial<Parameters<typeof GroupBriefing>[0]> = {}) {
  return renderToStaticMarkup(
    createElement(GroupBriefing, {
      data,
      rows: [row],
      session: { scope_key: 'demo' } as Session,
      ...overrides,
    }),
  );
}

describe('集团汇报只读视图', () => {
  it('正式账已锁期仍显示未完成的资料关期，不把两类状态混用', () => {
    const html = render({
      data: {
        ...data,
        kpis: { ...data.kpis, closed: 0, overdue: 1 },
        close_matrix: [
          {
            ...matrix,
            internal_locked: true,
            overdue: true,
            steps: { close: { status: 'pending' } },
          },
        ] as unknown as Insights['close_matrix'],
      },
    });
    expect(html).toContain('正式账已锁期 1 套');
    expect(html).toContain('资料关期 0 / 1 套');
    expect(html).toContain('已锁期 · 资料逾期');
  });
  it('只展示与汇总核对一致的当期账套，不把缺少数字的单位算成零', () => {
    const sample = { ...matrix, open_cases: 3 };
    const rows = (...list: unknown[]) =>
      pendingForBriefing({ ...data, close_matrix: list } as Insights, 'exceptions');
    expect(rows(sample, { ...sample, period: '2025-11' })).toEqual([sample]);
    expect(rows(matrix)).toBeNull();
    expect(rows(sample, sample)).toBeNull();
    expect(rows({ ...sample, open_cases: 2 })).toBeNull();
    expect(rows({ ...sample, book_id: null })).toBeNull();
  });
  it('工作视图从待办数字查看单位明细，投屏隐藏，通知不冒充本月数据', () => {
    const html = render({ onInspect: () => {} });
    for (const label of ['待复核凭证', '待补件', '未处理异常', '结账进度']) {
      expect(html).toContain('按单位查看' + label);
    }
    expect(html).toContain('通知结果待核对（全部期间）');
    expect(render()).not.toContain('按单位查看');
  });
  it('只有有版本和编号的报表可点金额看凭证，投屏与旧报表无入口', () => {
    const rows = [{ ...row, report_id: 'current-report' }];
    const html = render({ onInspect: () => {}, rows });
    expect(html).toContain('查看本月收入明细');
    expect(html).toContain('查看成本费用明细');
    expect(render({ rows })).not.toContain('查看本月收入明细');
    expect(render({ onInspect: () => {} })).not.toContain('查看本月收入明细');
  });

  it('单位和账套同名只展示一次，异名仍可分辨', () => {
    expect(render()).toContain('一套');
    const html = render({
      data: {
        ...data,
        close_matrix: [
          { ...matrix, book_name: matrix.company_name },
        ] as unknown as Insights['close_matrix'],
      },
    });
    expect(html).not.toContain('<small>合成甲</small>');
  });
  it('区分报表日与实时余额，投屏默认不渲染人员、备注、原件或明细按钮', () => {
    const html = render();
    for (const term of [
      '期末现金',
      '125.00',
      '-100.00',
      '2026-11',
      '2026-12-03',
      '待复核',
      '待补件',
      '结账进度',
      '工时',
    ])
      expect(html).toContain(term);
    expect(html).not.toMatch(/实时|个人姓名|敏感备注|<button|原件|节省|已减员/);
  });

  it('查依据仅限同单位同账套，未开账、同名其他企业和越期记录不可操作', () => {
    const onInspect = () => {};
    expect(render({ onInspect })).toContain('查看依据');
    for (const invalid of [
      { ...matrix, company_id: 'other' },
      { ...matrix, period: '2026-10' },
      { ...matrix, book_id: null },
    ]) {
      const html = render({
        data: { ...data, close_matrix: [invalid] as unknown as Insights['close_matrix'] },
        onInspect,
      });
      expect(html).not.toMatch(/查看依据|125\.00/);
    }
  });

  it('未出表、缺字段、金额不一致、接口失败时不把金额补零或误作完整汇总', () => {
    for (const rows of [
      [],
      [{ ...row, known: false }],
      [{ ...row, cash_closing_cents: 0, missing_fields: ['cash_closing_cents'] }],
    ]) {
      const html = render({ rows });
      expect(html).not.toContain('125.00');
      expect(html).not.toMatch(/>0\.00</);
    }
    expect(render({ rows: [{ ...row, cash_closing_cents: 100 }] })).not.toContain('125.00');
    expect(render({ unavailable: true })).not.toContain('125.00');
    expect(
      render({ data: { ...data, financial: { ...data.financial, complete: false } } }),
    ).toContain('部分');
    const mixed = render({
      data: { ...data, financial: { ...data.financial, mixed_standards: true } },
    });
    expect(mixed).toContain('准则');
    expect(mixed.match(/125\.00/g)).toHaveLength(1);
  });

  it('工作量按单据加权，自动和手动计时分列，不补足缺失样本', () => {
    const work = (submitted: number, automated: number, seconds: number | null) =>
      ({
        credited_seconds: seconds,
        observed: { active_ms: seconds ? 64000 : null },
        automation: { submitted, automated_handling: automated },
      }) as unknown as WorkloadCompany;
    const show = (...items: WorkloadCompany[]) =>
      renderToStaticMarkup(createElement(WorkSummary, { items }));
    const full = show(work(1, 1, 90), work(3, 0, null));
    for (const term of ['25.0%', '1/4', '1分钟4秒', '1分钟30秒', '1/2'])
      expect(full).toContain(term);
    expect(show(work(0, 0, null))).toContain('未采集');
    expect(show(work(0, 0, null))).not.toMatch(/0%|0秒|节省/);
  });
  it('同月不同接口的报表明细发生变化，不能把旧金额混入新汇总，重复账套也不放行', async () => {
    const source = { company_id: 'a', book_id: 'b', period, cash_closing_cents: 12501 };
    const changed = {
      ...data,
      financial: {
        ...data.financial,
        included_companies: [source] as Insights['financial']['included_companies'],
      },
    };
    const html = render({ data: changed });
    expect(html).not.toContain('125.00');
    const { briefingData } = await import('./group-briefing-data');
    expect(briefingData(data, [row]).wallReady).toBe(true);
    expect(briefingData(changed, [row]).wallReady).toBe(false);
    expect(briefingData(data, [row, row]).wallReady).toBe(false);
    expect(briefingData(data, [{ ...row, missing_fields: ['cash_closing_cents'] }]).wallReady).toBe(
      false,
    );
    expect(
      briefingData({ ...data, financial: { ...data.financial, mixed_standards: true } }, [row])
        .wallReady,
    ).toBe(false);
  });
});
