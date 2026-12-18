export function progress(checked: number, total: number) {
  if (
    !Number.isSafeInteger(total) ||
    total <= 0 ||
    !Number.isSafeInteger(checked) ||
    checked < 0 ||
    checked > total
  )
    return null;
  return { percent: Math.round((checked * 100) / total), left: total - checked };
}
export function groups<T extends { status: string }>(rows: T[]) {
  const problems = rows.filter((r) => !['ready', 'duplicate', 'suggested'].includes(r.status));
  const duplicates = rows.filter((r) => r.status === 'duplicate');
  return {
    problems,
    duplicates,
    blocked: duplicates.length === rows.length || problems.some((r) => r.status !== 'review'),
  };
}
export function coverage(rows: { state: string; amount_cents: number }[]) {
  const matched = rows.filter((r) => r.state === 'matched');
  const sum = (list: typeof rows) => list.reduce((n, r) => n + r.amount_cents, 0);
  return {
    matched: matched.length,
    total: rows.length,
    other: rows.filter((r) => !['unmatched', 'matched', 'ambiguous'].includes(r.state)).length,
    cents: sum(rows),
    matchedCents: sum(matched),
  };
}
export const yuan = (n: number) =>
  (n / 100).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });

export function historyPage(offset: number, limit: number, total: number, rows: number) {
  if (
    ![offset, limit, total, rows].every((n) => Number.isSafeInteger(n) && n >= 0) ||
    !limit ||
    rows !== Math.min(limit, Math.max(0, total - offset))
  )
    throw new Error('记录数量已变，请刷新');
  return {
    first: rows ? offset + 1 : 0,
    last: rows ? offset + rows : 0,
    previous: offset ? Math.max(0, offset - limit) : null,
    next: offset + rows < total ? offset + rows : null,
  };
}
