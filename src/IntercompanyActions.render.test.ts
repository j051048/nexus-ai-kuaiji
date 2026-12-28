import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { expect, it } from 'vitest';
import IntercompanyActions, { type CheckSheet } from './IntercompanyActions';
import type { Session } from './types';

type Row = NonNullable<CheckSheet['reconciliation']>[number];
const pair = { company_id: 'a', counterparty_company_id: 'b' };
function render(row: Partial<Row> = {}, companies = ['a', 'b']) {
  return renderToStaticMarkup(
    createElement(IntercompanyActions, {
      session: {} as Session,
      refresh: () => {},
      sheet: {
        included_companies: companies.map((company_id) => ({
          company_id,
          name: company_id + '单位',
        })),
        period: '2026-11',
        party_links: [{ ...pair, party_code: 'A-001', party_key: 'stable-id' }],
        reconciliation: [
          {
            ...pair,
            kind_label: '应收',
            reference: 'IC-005',
            status: 'exact',
            label: '已核对',
            match_id: 'fingerprint',
            left_cents: 100,
            right_cents: 100,
            difference_cents: 0,
            other_months: [],
            entries: [],
            ...row,
          },
        ],
      },
    }),
  );
}

it('显示双方往来档案，并允许同号同额的唯一业务生成草稿', () => {
  const html = render();
  expect(html).toContain('A-001');
  expect(html).toContain('stable-id');
  expect(html).toContain('生成抵销草稿');
  expect(html).not.toContain('fingerprint');
  expect(render({ status: 'difference' })).not.toContain('生成抵销草稿');
});
it('当前单位范围外的业务不显示编号、档案及操作', () => {
  const html = render({}, ['a']);
  for (const content of ['IC-005', 'A-001', 'stable-id', '生成抵销草稿'])
    expect(html).not.toContain(content);
});
it('抵销草稿必须独立核准', () => {
  const decision = { id: 'item', own: false, status: 'pending' as const };
  expect(render({ decision })).toContain('核准抵销');
  const html = render({ decision: { ...decision, own: true } });
  expect(html).not.toContain('核准抵销');
  expect(html).not.toContain('退回草稿');
});
