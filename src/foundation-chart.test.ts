import { expect, it } from 'vitest';
import { chartRows, searchable, codeIssue } from './foundation-chart';
const rows = [
  { id: 'a', parent_account_id: null, name: '银行存款', code: '1002' },
  { id: 'b', parent_account_id: 'a', name: '成都银行', code: '1002001' },
  { id: 'c', parent_account_id: 'b', name: '一车队', code: '100200101' },
];
it('preserves all parents on child-only search and sorts by tree', () => {
  expect(chartRows([...rows].reverse(), '一车队').map((r) => r.id)).toEqual(['a', 'b', 'c']);
  expect(
    chartRows(rows, 'cdyh')
      .filter((r) => r.matched)
      .map((r) => r.id),
  ).toEqual(['b']);
  expect(searchable('成都银行', 'cdyh')).toBe(true);
  expect(searchable('应收账款', 'YSZK')).toBe(true);
});
it('checks width without rejecting dotted codes and leading zeros', () => {
  expect(codeIssue('0012001', '0012', 2, '4-3-2')).toBe('');
  expect(codeIssue('0012.01', '0012', 2, '4-2-2-2')).toBe('');
  expect(codeIssue('001201', '0012', 2, '4-3-2')).toBeTruthy();
  expect(codeIssue('1112001', '0012', 2, '4-3-2')).toBeTruthy();
});
it('does not omit a broken parent or loop silently', () => {
  expect(() => chartRows(rows.slice(1), '')).toThrow();
  expect(() => chartRows([{ ...rows[0], parent_account_id: 'a' }], '')).toThrow();
});
