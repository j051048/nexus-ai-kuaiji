import { it, expect } from 'vitest';
import { boardAmount, boardTrends, selectBooks } from './finance-board-data';
import type { Insights } from './FirmInsights';
it('金额按分显示，未覆盖和实际零、负数均有区别', () => {
  expect(boardAmount(32860000)).toBe('328,600.00');
  expect(boardAmount(-1)).toBe('-0.01');
  expect(boardAmount(0)).toBe('0.00');
  expect(boardAmount(null)).toBe('—');
});
it('13 套与未开账单位不混算，不按预览截断，单位条件失效不回退到全部', () => {
  const close_matrix = Array.from({ length: 14 }, (_, i) => ({
    row_key: 'r' + i,
    company_id: 'c' + Math.floor(i / 2),
    book_id: i === 13 ? null : 'b' + i,
    has_report: i === 0,
    has_risk: i < 13,
    review_pending: i === 12 ? 3 : 0,
    steps: { close: { status: 'pending' } },
  }));
  const data = { close_matrix } as unknown as Insights;
  expect(selectBooks(data, '', 'risk').length).toBe(13);
  expect(selectBooks(data, 'c0', 'reported').length).toBe(1);
  expect(selectBooks(data, 'c0', 'all').length).toBe(2);
  expect(selectBooks(data, 'c6', 'drafts')[0].book_id).toBe('b12');
  expect(selectBooks(data, 'c8', 'all')).toEqual([]);
});
it('跨年没有数据的月份留空，一个有效月不画趋势，不混进账套数', () => {
  const rows = [
    { period: '2026-12', books: 2, reviewed_reports: 0, comparable: false },
    { period: '2027-01', books: 0, reviewed_reports: 0 },
    {
      period: '2027-02',
      books: 3,
      reviewed_reports: 1,
      revenue_cents: 0,
      profit_cents: -2,
      comparable: true,
    },
  ] as Insights['trends'];
  expect(boardTrends(rows, true)).toEqual([]);
  expect(boardTrends(rows, false).map((t) => t.period)).toEqual(['2026-12', '2027-02']);
});
