import { expect, it } from 'vitest';
import { progress, groups, coverage, historyPage } from './intake-progress';

it('核对进度只用真实分母，异常不混入重复', () => {
  expect(progress(180, 212)).toEqual({ percent: 85, left: 32 });
  expect(progress(0, 0)).toBeNull();
  const rows = ['suggested', 'review', 'duplicate', 'error'].flatMap((status, i) =>
    Array.from({ length: [198, 9, 3, 2][i] }, () => ({ status })),
  );
  const result = groups(rows);
  expect(result.problems).toHaveLength(11);
  expect(result.duplicates).toHaveLength(3);
  expect(result.blocked).toBe(true);
  expect(groups(rows.slice(0, 207)).blocked).toBe(false);
});
it('不把未知归为已匹配或已核销，笔数和金额各算各的', () => {
  const rows = ['matched', 'unmatched', 'unexplained'].flatMap((state, i) =>
    Array.from({ length: [1856, 23, 6][i] }, () => ({ state, amount_cents: i + 1 })),
  );
  expect(coverage(rows)).toEqual({
    matched: 1856,
    total: 1885,
    other: 6,
    cents: 1920,
    matchedCents: 1856,
  });
});

it('全月分母、末页和权限变化不混用', () => {
  expect(historyPage(0, 50, 52, 50)).toEqual({ first: 1, last: 50, previous: null, next: 50 });
  expect(historyPage(50, 50, 52, 2)).toEqual({ first: 51, last: 52, previous: 0, next: null });
  expect(historyPage(0, 50, 0, 0)).toEqual({ first: 0, last: 0, previous: null, next: null });
  expect(() => historyPage(50, 50, 52, 1)).toThrow();
  expect(() => historyPage(0, 0, 52, 0)).toThrow();
});
