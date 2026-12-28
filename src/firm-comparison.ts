import type { SubsidiaryComparisonRow } from './firm-insights-subsidiaries';
import { formatCents } from './money';
import { csvCell } from './firm-csv';

export type ComparisonRow = SubsidiaryComparisonRow & {
  assets_cents: number;
  liabilities_cents: number;
  equity_cents: number;
  previous_known: boolean;
  comparison_reason?: string;
  report_id?: string | null;
  report_version?: number | null;
  previous_version?: number | null;
  receivables_cents: number;
  payables_cents: number;
  missing_fields?: string[];
};

export const amountColumns = [
  ['assets_cents', '资产'],
  ['liabilities_cents', '负债'],
  ['equity_cents', '权益'],
  ['revenue_cents', '收入'],
  ['expenses_cents', '费用'],
  ['profit_cents', '利润'],
  ['revenue_delta_cents', '收入环比'],
  ['profit_delta_cents', '利润环比'],
  ['cash_closing_cents', '期末现金'],
  ['receivables_cents', '应收'],
  ['payables_cents', '应付'],
] as const;
export function amountFor(row: ComparisonRow, key: (typeof amountColumns)[number][0]) {
  const value = row[key];
  if (
    !row.known ||
    row.missing_fields?.includes(key) ||
    (key.endsWith('_delta_cents') && !row.previous_known)
  )
    return null;
  return Number.isSafeInteger(value) ? value : null;
}
export const comparisonStatus = (row: ComparisonRow) =>
  row.known ? (row.report_status === 'published' ? '已发布' : '已复核') : '未复核';
export const comparisonNote = (row: ComparisonRow) =>
  row.known && row.previous_known
    ? '可比'
    : '不可比 · ' + (row.comparison_reason || '缺少可比报表');
export function comparisonCsv(period: string, rows: ComparisonRow[]) {
  const header = [
    '企业',
    '期间',
    '报表状态',
    ...amountColumns.map(([, label]) => label + '（元）'),
    '账套',
    '环比说明',
  ];
  const lines = rows.map((row) =>
    [
      csvCell(row.company_name),
      csvCell(period),
      csvCell(comparisonStatus(row)),
      ...amountColumns.map(([key]) => {
        const cents = amountFor(row, key);
        return cents === null ? '' : formatCents(BigInt(cents)).replace(/,/g, '');
      }),
      csvCell(row.book_name || row.book_id),
      csvCell(comparisonNote(row)),
    ].join(','),
  );
  return ['\uFEFF' + header.map(csvCell).join(','), ...lines].join('\r\n');
}
