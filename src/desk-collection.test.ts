import { expect, it } from 'vitest';
import { sourceMenu, monthBounds, checkCounts, modules, periodHoles } from './desk-collection';
it('six source groups and seven finance modules keep intake and posting separate', () => {
  expect(sourceMenu.map((s) => s.title)).toEqual([
    '出管系统',
    '泛微 OA',
    '银行网银',
    '税务数字账户',
    '计提摊销底稿',
    '资产与仓储记录',
  ]);
  expect(modules.map((m) => m.label)).toEqual([
    '基础设置',
    '总账',
    '往来现金',
    '固定资产',
    '存货核算',
    '财务报表',
    '系统管理',
  ]);
});
it('unknown rows never become checked, amounts do not determine identity', () => {
  expect(
    checkCounts(
      ['ready', 'duplicate', 'suggested', 'error', 'review', 'unexpected'].map((status) => ({
        status,
      })),
    ),
  ).toEqual({ passed: 2, duplicate: 1, problem: 2, pending: 1 });
  expect(monthBounds('2024-02')).toEqual({ date_from: '2024-02-01', date_to: '2024-02-29' });
  expect(
    periodHoles('2026-10-01', '2026-10-03', ['2026-10-01', '2026-10-03', '2026-10-03']),
  ).toEqual(['2026-10-02']);
});
