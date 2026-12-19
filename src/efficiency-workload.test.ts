import { describe, expect, it } from 'vitest';
import { laborCostCents, parseWorkload, ratioText, roleKeys } from './efficiency-workload';

describe('管理看板人工投入', () => {
  it('仅有明确时薪依据和已确认工时才估算，精确到分', () => {
    expect(laborCostCents(1800, '100.01', '已批工时表')).toBe(5001);
    expect(laborCostCents(10, '90', '合同')).toBe(25);
    expect(laborCostCents(null, '50', '合同')).toBeNull();
    expect(laborCostCents(0, '50', '合同')).toBeNull();
    expect(laborCostCents(300, '50', '  ')).toBeNull();
    for (const input of ['', '0', '-1', '1e3', '2.003', 'Infinity', '1,000']) {
      expect(laborCostCents(300, input, '合同')).toBeNull();
    }
  });
  it('拒绝越界单位、跨月数据与不一致的汇总数', () => {
    const stats = {
      session_count: 0,
      credited_seconds: null,
      draft_count: 0,
      reviewed_drafts: 0,
      pending: 1,
      overdue: 0,
      roles: Object.fromEntries(roleKeys.map((key) => [key, { volume: 1, pending: 1 }])),
      automation: {
        submitted: 2,
        first_pass: 1,
        manual_change: 0,
        automated_handling: 1,
        rejection: 0,
      },
    };
    const period = '2026-10';
    const page = {
      period,
      measurement: 'explicit_book_sessions',
      notice: '仅含已确认计时',
      pagination: { limit: 5, offset: 0, total: 1, has_more: false },
      items: [
        {
          ...stats,
          period,
          company_id: 'a',
          company_name: '甲单位',
          as_of: '2026-10-01T00:00:00Z',
          books: [{ ...stats, book_id: 'book1', name: '甲账套' }],
        },
      ],
    };
    expect(parseWorkload(page, period, 'a', 0).items).toHaveLength(1);
    expect(() => parseWorkload(page, period, 'b', 0)).toThrow();
    expect(() => parseWorkload(page, '2026-09', 'a', 0)).toThrow();
    page.items[0].automation = { ...stats.automation, submitted: 3 };
    expect(() => parseWorkload(page, period, 'a', 0)).toThrow();
  });
  it('零分母保留为空，无自动处理与未采集可区分', () => {
    expect(ratioText(0, 0)).toBe('无提交样本');
    expect(ratioText(0, 5)).toBe('0.0% · 0/5');
    expect(ratioText(2, 3)).toBe('66.7% · 2/3');
  });
});
