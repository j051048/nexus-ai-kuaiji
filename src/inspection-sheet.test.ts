import { expect, test } from 'vitest';
import { matchesInspectionSheet, postingCandidates } from './OriginalSheet';

test('冻结不等于记账，续办只取已审核、尚未记账的组，冲销不自动补记', () => {
  const pending = { status: 'approved', posted_id: null };
  const frozen = { status: 'exported', posted_id: null };
  expect(
    postingCandidates([
      pending,
      frozen,
      { status: 'draft', posted_id: null },
      { ...frozen, posted_id: 'v01' },
      { ...pending, posted_id: 'v02', reversal_id: 'v03' },
      { status: 'approved' },
    ]),
  ).toEqual([pending, frozen]);
});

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
