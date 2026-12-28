import { expect, test } from 'vitest';
import { matchesInspectionSheet } from './OriginalSheet';

test('原表巡检拒绝串单位、账套、期间、批次和版本', () => {
  const book = { id: 'b', period: '2026-10', company_id: 'co' };
  const ref = { recipe: 'taxi', id: 's', fingerprint: 'sha' };
  const current = {
    book_id: 'b',
    company_id: 'co',
    period: '2026-10',
    recipe: 'taxi',
    verified: true,
    registration: { id: 's', fingerprint: 'sha' },
  };
  expect(matchesInspectionSheet(current, book, ref)).toBe(true);
  for (const change of [
    { company_id: 'else' },
    { book_id: 'c' },
    { period: '2026-11' },
    { recipe: 'media' },
    { verified: false },
    { registration: undefined },
    { registration: { id: 't', fingerprint: 'sha' } },
    { registration: { id: 's', fingerprint: 'changed' } },
  ])
    expect(matchesInspectionSheet({ ...current, ...change }, book, ref)).toBe(false);
});
