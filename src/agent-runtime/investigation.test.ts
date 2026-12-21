import { expect, test } from 'vitest';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { InvestigationCard, type Finding } from './InvestigationCard';

const scope = { company: '第一客户企业', book: '第一账套', period: '2026-10' };
const render = (finding?: Finding) =>
  renderToStaticMarkup(createElement(InvestigationCard, { ...scope, finding }));
const blocked = {
  headline: '仍有待复核草稿',
  owner: '会计复核岗',
  next: '在凭证管理核对',
  checked: ['待复核草稿 2 张'],
  missing: ['签收记录'],
  signed: false,
};

test('shows the scope, blocker, owner and separate verified and missing facts', () => {
  const page = render(blocked);
  for (const label of [
    ...Object.values(scope),
    blocked.headline,
    blocked.owner,
    blocked.next,
    '已核实',
    '未查明',
    '签收记录',
  ])
    expect(page).toContain(label);
});
test('absence, partial coverage and notifications cannot be marked signed', () => {
  for (const page of [
    render(),
    render(blocked),
    render({ ...blocked, signed: true }),
    render({ ...blocked, checked: [], missing: [], signed: true }),
  ])
    expect(page).toContain('data-verified="false"');
  expect(
    render({
      ...blocked,
      headline: '客户已签收',
      checked: ['本版签收回执'],
      missing: [],
      signed: true,
    }),
  ).toContain('data-verified="true"');
});
