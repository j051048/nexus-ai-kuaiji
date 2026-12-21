import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { expect, it } from 'vitest';
import { SheetResult, missingCsv, type SheetCheck } from './TplusSheetCheck';

const sheet: SheetCheck = {
  period: '2026-09',
  lines: 4,
  vouchers: 2,
  max_lines: 2,
  accounts: 2,
  with_auxiliary: 1,
  negative: 1,
  zero_net: 1,
  balanced: 2,
  footer: true,
  debit: '5.31',
  credit: '5.31',
  missing: ['原凭证 ID', '原凭证状态'],
  issues: [],
  groups: [
    {
      word: '记',
      number: '0001',
      start: 2,
      end: 3,
      lines: 2,
      debit: '5.31',
      credit: '5.31',
      balanced: true,
    },
  ],
};
it('keeps source gaps distinct from balanced voucher groups', () => {
  const html = renderToStaticMarkup(createElement(SheetResult, { check: sheet }));
  for (const label of ['仅供核对', '原凭证状态', '原凭证 ID', '记-0001', '5.31', '下载缺项清单'])
    expect(html).toContain(label);
  expect(html).not.toContain('已审核');
});
it('never exports source details in the missing fields checklist', () => {
  const csv = missingCsv({ ...sheet, issues: ['=模拟,行号'] });
  expect(csv).toContain('原凭证 ID');
  expect(csv).not.toContain('0001');
  expect(csv).not.toContain('"=模拟');
});
it('does not imply balanced means valid or footer verified when missing', () => {
  const html = renderToStaticMarkup(
    createElement(SheetResult, { check: { ...sheet, footer: false, issues: ['借贷不平'] } }),
  );
  expect(html).toContain('借贷不平');
  expect(html).toContain('无合计行');
});
