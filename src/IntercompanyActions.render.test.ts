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

it('内部往来差一分只核对双方凭证；对方退出后不显示依据和操作', () => {
  const row = {
    status: 'difference',
    label: '金额不符',
    right_cents: 99,
    difference_cents: 1,
    entries: [
      {
        company_id: 'a',
        voucher_no: '记-0088',
        amount_cents: 100,
        book_id: 'a1',
        voucher_id: 'v1',
        fingerprint: 'a'.repeat(64),
      },
    ],
  };
  expect(render(row)).toContain('核对原凭证');
  expect(render(row)).toContain('核对双方原单金额');
  expect(render(row)).not.toContain('生成抵销草稿');
  expect(render(row, ['a'])).not.toContain('记-0088');
});

it('相邻月凭证单列核查，不纳入本月金额，也不展示范围外编号', () => {
  const row = {
    status: 'wrong_period',
    match_id: null,
    other_months: ['2026-10'],
    adjacent_entries: [
      { company_id: 'b', period: '2026-10', voucher_no: '记-0066', amount_cents: 99 },
      { company_id: 'unknown', period: '2026-10', voucher_no: '私人', amount_cents: 99 },
    ],
  };
  const html = render(row);
  expect(html).toContain('记-0066');
  expect(html).toContain('不计入本月');
  expect(html).not.toContain('私人');
  expect(html).not.toContain('生成抵销草稿');
});
