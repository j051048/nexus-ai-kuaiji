import type { Insights } from './FirmInsights';
import type { CloseMatrixRow } from './FirmCloseMatrix';
export type BoardFilter =
  'all' | 'drafts' | 'materials' | 'reported' | 'closed' | 'risk' | 'unreported';
export const boardAmount = (cents: number | null | undefined) =>
  cents == null || !Number.isSafeInteger(cents)
    ? '—'
    : (cents / 100).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
export function boardPeriodSelection<T extends { row: string }>(current: T) {
  return { ...current, row: '' };
}

export const boardCny = (cents: number | null) =>
  cents === null ? '暂无' : '¥' + boardAmount(cents);
export const closed = (r: CloseMatrixRow) => r.steps.close.status === 'done';
export function selectBooks(
  data: Pick<Insights, 'close_matrix'>,
  company: string,
  filter: BoardFilter,
) {
  return (data.close_matrix ?? [])
    .filter((r) => !company || r.company_id === company)
    .filter((r) => {
      switch (filter) {
        case 'drafts':
          return !!r.review_pending;
        case 'materials':
          return !!r.materials_pending;
        case 'reported':
          return r.has_report;
        case 'unreported':
          return !r.has_report;
        case 'closed':
          return closed(r);
        case 'risk':
          return r.has_risk;
        default:
          return true;
      }
    })
    .sort(
      (a, b) =>
        Number(a.has_report && closed(a)) - Number(b.has_report && closed(b)) ||
        Number(b.overdue) - Number(a.overdue),
    );
}
export function boardTrends(rows: Insights['trends'], money: boolean) {
  const valid = rows.filter((r) =>
    money
      ? (r.comparable ?? (r.reviewed_reports > 0 && !r.mixed_standards)) &&
        r.revenue_cents != null &&
        r.profit_cents != null
      : r.books > 0,
  );
  return valid.length >= 2 ? valid : [];
}
