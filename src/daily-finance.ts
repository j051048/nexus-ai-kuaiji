import type { WorkspaceTask } from './workspace-types';
import type { CloseMatrixRow } from './FirmCloseMatrix';

export function todayPlan(rows: WorkspaceTask[], company: string, valid: boolean) {
  if (!valid) return null;
  const eligible = rows.filter(
    (t) =>
      t.bucket === 'action' &&
      (!company || t.company_id === company) &&
      (!t.available_action || t.available_action === 'can_act'),
  );
  if (!eligible.length) return null;
  const overdue = eligible.filter((t) => t.overdue);
  return { total: eligible.length, overdue: overdue.length, first: overdue[0] ?? eligible[0] };
}
const sequence = ['book', 'sources', 'materials', 'review', 'report', 'close'] as const;
export function actionPlan(row: CloseMatrixRow) {
  const remaining = sequence.filter(
    (k) => (k === 'book' && !row.book_id) || row.steps[k].status !== 'done',
  );
  const key = !row.book_id
    ? 'book'
    : (remaining.find((k) => row.steps[k].status === 'blocked') ?? remaining[0] ?? null);
  return { key, done: sequence.length - remaining.length, remaining: remaining.length };
}
