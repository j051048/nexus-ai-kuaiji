import { expect, it } from 'vitest';
import { progress, groups, coverage } from './intake-progress';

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
