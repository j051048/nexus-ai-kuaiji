import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { expect, test } from 'vitest';
import { CopyReview, CopyDifferences } from './TemplateReuse';

test('复制人和无权人看不到审核按钮', () => {
  const html = renderToStaticMarkup(
    createElement(CopyReview, {
      review: { can_review: false, status: 'pending', own: true, accounts: [], issues: [] },
      busy: false,
      onDecide: () => {},
    }),
  );
  expect(html).toContain('不能审核本人复制的模板');
  expect(html).not.toContain('审核并启用');
});
test('阻断原因与目标科目直接显示', () => {
  const html = renderToStaticMarkup(
    createElement(CopyDifferences, {
      rows: [
        {
          business_type: 'reimbursement',
          direction: 'expense',
          category: null,
          payment_status: null,
          status: 'blocked',
          codes: ['6602.03'],
          issues: ['辅助核算要求不同'],
        },
      ],
    }),
  );
  expect(html).toContain('6602.03');
  expect(html).toContain('辅助核算要求不同');
  expect(html).toContain('员工报销');
});
