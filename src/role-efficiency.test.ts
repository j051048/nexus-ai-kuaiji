import { describe, expect, it } from 'vitest';
import { parseWorkload, roleKeys } from './efficiency-workload';

function sample() {
  const stats = {
    session_count: 1,
    credited_seconds: 37,
    draft_count: 5,
    reviewed_drafts: 4,
    pending: 1,
    overdue: 0,
    roles: Object.fromEntries(roleKeys.map((role) => [role, { volume: 1, pending: 0 }])),
    automation: {
      submitted: 0,
      first_pass: 0,
      manual_change: 0,
      automated_handling: 0,
      rejection: 0,
    },
  };
  const period = '2026-10';
  const empty = {
    operators: 0,
    sample_books: 0,
    active_ms: null,
    wait_ms: null,
    credited_seconds: null,
    offline_minutes: null,
  };
  const supervisor = { ...empty, operators: 1, sample_books: 1, credited_seconds: 37 };
  const usage = {
    ...Object.fromEntries(roleKeys.map((role) => [role, { ...empty }])),
    supervisor,
    unassigned: { ...empty },
    total: { ...supervisor },
  };
  return {
    period,
    measurement: 'explicit_book_sessions',
    notice: '仅含确认工时',
    pagination: { limit: 5, offset: 0, total: 1, has_more: false },
    role_measurement: structuredClone(usage),
    items: [
      {
        ...stats,
        period,
        company_id: 'a',
        company_name: '甲单位',
        as_of: '2026-10-01T00:00:00Z',
        books: [{ ...stats, book_id: 'book1', name: '甲账套' }],
        role_measurement: usage,
      },
    ],
  };
}

describe('五岗实测工时', () => {
  const read = (raw: unknown) => parseWorkload(raw, '2026-10', 'a', 0);
  it('岗位总秒数与计时来源不符时不得混入看板', () => {
    const raw = sample();
    expect(read(raw).role_measurement?.total.operators).toBe(1);
    raw.items[0].role_measurement.supervisor.credited_seconds = 38;
    expect(() => read(raw)).toThrow();
  });
  it('拒绝虚增人数、账套覆盖或未采集的假零', () => {
    for (const patch of [{ operators: 2 }, { sample_books: 2 }, { active_ms: 0 }]) {
      const raw = sample();
      Object.assign(raw.role_measurement.total, patch);
      expect(() => read(raw)).toThrow();
    }
  });
});
