import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { expect, it } from 'vitest';
import { CheckStatus } from './BookChecks';

it('只读档案岗仅显示已登记提醒，未检与零条分别表述', () => {
  const text = (count: number | null) =>
    renderToStaticMarkup(createElement(CheckStatus, { count, checked: 0, summary_only: true }));
  expect(text(null)).toContain('未检查');
  expect(text(0)).toContain('待核对 0 项');
  expect(text(2)).toContain('待核对 2 项');
  expect(renderToStaticMarkup(createElement(CheckStatus, { count: 0, checked: 5 }))).toContain(
    '已查 5',
  );
});
