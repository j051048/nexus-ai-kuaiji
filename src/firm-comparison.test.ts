import { expect, test } from 'vitest';
import { parseCsv } from './csv';
import { comparisonCsv, type ComparisonRow } from './firm-comparison';
const sample: ComparisonRow = {
  book_id: '1',
  company_id: 'company',
  book_name: '=账套',
  company_name: '华东,"一"\n分公司',
  report_status: 'reviewed',
  known: true,
  previous_known: true,
  assets_cents: 123456,
  liabilities_cents: 0,
  equity_cents: -40,
  revenue_cents: 110,
  expenses_cents: 200,
  profit_cents: -90,
  revenue_delta_cents: 111,
  profit_delta_cents: -222,
  cash_closing_cents: 333,
  receivables_cents: 444,
  payables_cents: 555,
};
test('对比表金额按元精确，缺报不写零，文本保留逗号引号换行并防公式', () => {
  const [header, known, missing, prior] = parseCsv(
    comparisonCsv('2026-12', [
      sample,
      { ...sample, known: false, report_status: 'missing' },
      { ...sample, previous_known: false },
    ]),
  );
  for (const row of [known, missing, prior]) expect(row).toHaveLength(header.length);
  expect(known[0]).toBe(sample.company_name);
  expect(known[header.indexOf('账套')]).toBe("'=账套");
  expect(known.slice(3, 14)).toEqual([
    '1234.56',
    '0.00',
    '-0.40',
    '1.10',
    '2.00',
    '-0.90',
    '1.11',
    '-2.22',
    '3.33',
    '4.44',
    '5.55',
  ]);
  expect(missing.slice(3, 14)).toEqual(Array(11).fill(''));
  expect(prior.slice(9, 11)).toEqual(['', '']);
});
