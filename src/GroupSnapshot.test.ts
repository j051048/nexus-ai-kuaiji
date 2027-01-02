import { expect, it } from 'vitest';
import { checkedSnapshot } from './GroupSnapshot';

const values = { cash_cents: 1200, profit_cents: 80, revenue_cents: 230 };
const baseline = {
  through: '2026-09-30',
  change: { delta_cents: 30, base_cents: 200, top: [{ cents: 30 }], other_cents: 0 },
};
const data = {
  period: '2026-10',
  through: '2026-10-31',
  generated_on: '2026-11-02',
  books: 1,
  companies: 1,
  locked_books: 1,
  locked_companies: 1,
  posted_companies: 1,
  official_companies: 0,
  covered_companies: 1,
  posted: values,
  official: null,
  checked: 0,
  pending: 0,
  measured_books: 0,
  work_companies: 0,
  budget: null,
  previous: baseline,
  year: { through: '2025-10-31', change: null },
};
it('投屏只接受本期汇总，拒绝单位列表、金额越界和覆盖不齐的合计', () => {
  const read = (extra: Record<string, unknown>) =>
    checkedSnapshot({ ...data, ...extra }, data.period, false);
  expect(read({}).posted).toEqual(values);
  for (const extra of [
    { period: '2025-10' },
    { units: [] },
    { official: values },
    { posted_companies: 0 },
    { posted: { ...values, profit_cents: Number.MAX_SAFE_INTEGER + 1 } },
    { through: '2026-09-30' },
  ])
    expect(() => read(extra)).toThrow();
});
it('贡献项、基期和总变化均须逐分核对，投屏不接收单位编号', () => {
  for (const delta of [
    { delta_cents: 31 },
    { base_cents: 201 },
    { other_cents: 1 },
    { top: [{ company_id: 'a', cents: 30 }] },
  ]) {
    expect(() =>
      checkedSnapshot(
        { ...data, previous: { ...baseline, change: { ...baseline.change, ...delta } } },
        data.period,
        false,
      ),
    ).toThrow();
  }
});

it('同号重复返回、错误基期和越月日历均不能展示', () => {
  const read = (extra: Record<string, unknown>) =>
    checkedSnapshot({ ...data, ...extra }, data.period, false);
  for (const extra of [
    { through: '2026-10-32' },
    { previous: { ...baseline, through: '2026-08-31' } },
    { year: { through: '2026-09-30', change: null } },
    { checked: 0, pending: 1 },
    { measured_books: 1, work_companies: 0 },
  ])
    expect(() => read(extra)).toThrow();
  const row = {
    company_id: 'one',
    name: '一',
    books: 1,
    locked: 1,
    posted: values,
    official: null,
    reports: [],
  };
  expect(() =>
    checkedSnapshot({ ...data, companies: 2, units: [row, row] }, data.period, true),
  ).toThrow();
});

it('分析的范围、基期、分项变动和贡献金额均需核对，不能混入未授权账套', () => {
  const row = {
    company_id: 'a',
    name: '甲',
    books: 1,
    locked: 1,
    posted: values,
    official: null,
    reports: [],
  };
  const shift = (n: number) => ({
    ...baseline.change,
    base_cents: n - 30,
    top: [{ company_id: 'a', cents: 30 }],
  });
  const previous = {
    revenue: shift(230),
    cash: shift(1200),
    expense: shift(150),
    profit: { ...shift(110), top: [{ company_id: 'a', cents: 0 }], delta_cents: 0 },
  };
  const info = {
    period: data.period,
    through: data.through,
    weekly: { start: '2026-10-25', amounts: null },
    previous,
    year: null,
    ledgers: [],
  };
  const check = (analysis: unknown) =>
    checkedSnapshot(
      { ...data, units: [row], previous: { ...baseline, change: previous.revenue }, analysis },
      data.period,
      true,
    );
  expect(check(info).analysis).toEqual(info);
  for (const bad of [
    { period: '2026-09' },
    { through: '2026-10-09' },
    { previous: { ...previous, expense: shift(151) } },
    { ledgers: [{ book_id: 'x', company_id: 'b' }] },
    { previous: { ...previous, profit: { ...previous.profit, other_cents: 1 } } },
  ])
    expect(() => check({ ...info, ...bad })).toThrow();
});
