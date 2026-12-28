import { amountFor, type ComparisonRow } from './firm-comparison';
import type { Insights } from './FirmInsights';

export const pendingLabels = {
  books: '结账进度',
  review_pending: '待复核凭证',
  materials_pending: '待补件',
  exceptions: '未处理异常',
} as const;
export type PendingMetric = keyof typeof pendingLabels;

export function pendingForBriefing(data: Insights, metric: PendingMetric) {
  const rows = (data.close_matrix ?? []).filter((r) => r.book_id && r.period === data.period);
  if (rows.length !== data.kpis.books || new Set(rows.map((r) => r.book_id)).size !== rows.length)
    return null;
  if (metric === 'books') return rows;
  const field = metric === 'exceptions' ? 'open_cases' : metric;
  if (rows.some((r) => !Number.isSafeInteger(r[field]) || r[field]! < 0)) return null;
  if (rows.reduce((sum, r) => sum + r[field]!, 0) !== data.kpis[metric]) return null;
  return rows.filter((r) => r[field]);
}

export const measures = [
  ['cash_closing_cents', '期末现金'],
  ['revenue_cents', '本月收入'],
  ['expenses_cents', '成本费用'],
  ['profit_cents', '本月利润'],
] as const;

// 只沿当前检查表的法人和账套关联，比较表旧字段的占位零不能进入汇报。
export function briefingData(data: Insights, rows: ComparisonRow[]) {
  const { financial, period } = data;
  const comparison = new Map<string, ComparisonRow | null>();
  for (const row of rows) comparison.set(row.book_id, comparison.has(row.book_id) ? null : row);
  const sources =
    financial.included_companies &&
    new Map(financial.included_companies.map((row) => [row.book_id, row]));
  const lines = (data.close_matrix ?? [])
    .filter((r) => r.period === period)
    .map((record) => {
      const row = record.book_id ? comparison.get(record.book_id) : null;
      const source = row && sources?.get(row.book_id);
      const agrees =
        row &&
        (!sources ||
          (source &&
            source.company_id === row.company_id &&
            source.period === period &&
            measures.every(
              ([key]) =>
                source[key] === undefined ||
                amountFor(row, key) === null ||
                source[key] === row[key],
            )));
      const report =
        row && agrees && row.company_id === record.company_id && row.known && record.has_report
          ? row
          : null;
      return { record, report };
    });
  const reported = lines.flatMap(({ report }) => (report ? [report] : []));
  function total(key: (typeof measures)[number][0]) {
    if (
      !financial.known_books ||
      financial.mixed_standards ||
      !financial.totals_comparable ||
      reported.length !== financial.known_books ||
      new Set(reported.map((row) => row.book_id)).size !== reported.length
    )
      return null;
    let sum = 0;
    for (const row of reported) {
      const amount = amountFor(row, key);
      if (amount == null || !Number.isSafeInteger(sum + amount)) return null;
      sum += amount;
    }
    return sum === financial[key] ? sum : null;
  }
  const wallReady =
    financial.complete === true &&
    rows.length === reported.length &&
    measures.every(([key]) => total(key) !== null);
  return { lines, total, wallReady };
}
