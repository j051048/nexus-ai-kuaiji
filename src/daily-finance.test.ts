import { expect, it } from 'vitest';
import { parseEntries, entryDistance } from './journal-paste';
import { actionPlan, todayPlan } from './daily-finance';
const accounts = [
  { code: '1002', name: '银行存款' },
  { code: '1122', name: '应收账款', auxiliary_requirements: '["counterparty"]' },
  { code: '6001', name: '主营业务收入' },
  { code: '601', name: '上级', is_leaf: false },
];
it('复制多行分录按分验证，不覆盖辅助档案，不接受公式', () => {
  const rows = parseEntries(
    '科目编码\t借方\t贷方\r\n1002\t1,201.03\t\r\n6001\t\t1201.03\r\n',
    accounts,
  );
  expect(rows).toEqual([
    { account_code: '1002', debit: '1201.03', credit: '0.00' },
    { account_code: '6001', credit: '1201.03', debit: '0.00' },
  ]);
  for (const text of [
    '1002\t23.006\t',
    '1122\t1\t',
    '1002\t=12\t',
    '1002\t12\t3',
    '601\t12\t',
    '1002\t-1\t',
    '1002\t1,23\t',
    '1002\t1\t\t12',
    '1002\t1\t\n6001\t\t1.01',
  ])
    expect(() => parseEntries(text, accounts)).toThrow();
  expect(entryDistance('1201.03', 120103n, 120103n, false)).toBe(0n);
  expect(entryDistance('1201.03', 120102n, 120102n, false)).toBe(-1n);
  expect(entryDistance(undefined, 0n, 0n, false)).toBeNull();
  expect(entryDistance('1.00', 100n, 100n, true)).toBeNull();
});
it('未锁账和缺资料不误报已就绪，展示负责节点', () => {
  const done = { status: 'done', label: '已完成' } as const;
  const r = {
    book_id: 'a',
    steps: {
      book: done,
      sources: done,
      materials: done,
      review: done,
      report: done,
      close: { status: 'pending', label: '待锁账' },
    },
  };
  expect(actionPlan(r as never)).toMatchObject({ done: 5, key: 'close', remaining: 1 });
  expect(
    actionPlan({
      ...r,
      steps: { ...r.steps, materials: { status: 'blocked', label: '缺件' } },
    } as never),
  ).toMatchObject({ key: 'materials', remaining: 2 });
  expect(actionPlan({ ...r, book_id: null } as never).key).toBe('book');
});
it('待办仅从当前返回页选取，等待、已切换范围和其他公司不可进入', () => {
  const rows = [
    { company_id: 'a', bucket: 'waiting', overdue: true },
    { company_id: 'b', bucket: 'action', overdue: true },
    { company_id: 'a', bucket: 'action', overdue: false },
    { company_id: 'a', bucket: 'action', overdue: true },
  ];
  expect(todayPlan([{ ...rows[3], available_action: 'read_only' }] as never, 'a', true)).toBeNull();
  expect(todayPlan(rows as never, 'a', false)).toBeNull();
  expect(todayPlan(rows as never, 'a', true)).toMatchObject({
    total: 2,
    overdue: 1,
    first: rows[3],
  });
});
