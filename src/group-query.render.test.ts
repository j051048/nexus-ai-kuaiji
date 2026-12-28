import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { expect, it } from 'vitest';
import GroupQuery, { toCents } from './GroupQuery';
import type { Session } from './types';

it('明确账套授权范围和检索字段，不在打开时自动显示账务记录', () => {
  const html = renderToStaticMarkup(
    createElement(GroupQuery, { session: {} as Session, period: '2026-10' }),
  );
  for (const label of ['仅查有制单或复核权限的账套', '供应商', '发票号', '车牌', '金额', '2026-10'])
    expect(html).toContain(label);
  expect(html).not.toContain('查到 0');
});

it('金额精确到分，不截断多余位数或接受科学计数', () => {
  expect(toCents('0.29')).toBe(29);
  expect(toCents('9.1')).toBe(910);
  expect(toCents('0')).toBe(0);
  expect(toCents(' ')).toBeUndefined();
  for (const bad of ['1.209', '-1', '1e3', '9007199254740993'])
    expect(() => toCents(bad)).toThrow();
});
