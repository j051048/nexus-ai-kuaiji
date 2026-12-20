import { expect, test } from 'vitest';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { partitionObservation, ObservedWork, OfflineEntry } from './ObservedWork';
import { parseEfficiencyPortfolio } from './efficiency-portfolio-contract';

test('T58 current company receives only its own validated observed groups', () => {
  const period = '2026-10',
    limit = 5,
    offset = 0;
  const counts = { session_count: 0, credited_seconds: null, draft_count: 0, reviewed_drafts: 0 };
  const sample = { active_ms: 2000, wait_ms: 100, offline_minutes: null };
  const group = {
    ...sample,
    book_id: 'book-a',
    source: 'bank',
    activity: 'prepare',
    complexity: 'standard',
    touches: 2,
  };
  const observed = { ...sample, groups: [group] };
  const read = () =>
    parseEfficiencyPortfolio(
      {
        period,
        measurement: 'explicit_book_sessions',
        notice: '已核对',
        pagination: { limit, offset, total: 1, has_more: false },
        items: [
          {
            company_id: 'a',
            company_name: '单位甲',
            period,
            ...counts,
            books: [{ book_id: 'book-a', name: '甲', ...counts }],
            observed,
          },
        ],
      },
      { period, limit, offset },
    );
  expect(read().items[0].observed).toEqual(observed);
  group.book_id = 'other';
  expect(read).toThrow();
  group.book_id = 'book-a';
  group.active_ms = 3500;
  expect(read).toThrow();
});

test('T58 visible, active input only, stop on idle and separate wait', () => {
  expect(partitionObservation(24_000, 32_000, 0, false, true)).toEqual({
    active_ms: 6_000,
    wait_ms: 0,
  });
  expect(partitionObservation(24_000, 32_000, 0, true, true)).toEqual({
    active_ms: 0,
    wait_ms: 6_000,
  });
  expect(partitionObservation(24_000, 32_000, 0, false, false)).toEqual({
    active_ms: 0,
    wait_ms: 0,
  });
  expect(partitionObservation(0, 450_000, 0, false, true)).toEqual({ active_ms: 0, wait_ms: 0 });
});

test('T58 missing samples stay unknown, offline basis is required', () => {
  const html = renderToStaticMarkup(
    createElement(ObservedWork, {
      observed: { active_ms: null, wait_ms: null, offline_minutes: null, groups: [] },
      onSave: async () => true,
    }),
  );
  expect(html).toContain('未采集');
  expect(html).toContain('补记线下时间');
  expect(html).toContain('补记依据');
  expect(html).toContain('required');
  expect(html).not.toContain('节省了');
});

test('T58 模板导入岗位可以直接补记当前来源，不展示他人的投入', () => {
  const html = renderToStaticMarkup(
    createElement(OfflineEntry, {
      source: 'oa',
      onSave: async () => true,
    }),
  );
  expect(html).toContain('补记依据');
  expect(html).toContain('value="oa" selected');
  expect(html).not.toContain('查看办理明细');
});
