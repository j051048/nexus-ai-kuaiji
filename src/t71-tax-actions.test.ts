import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { expect, it } from 'vitest';
import { TaxWorkbench } from './TaxWorkbench';
import {
  handlingLabel,
  isCurrentTaxScope,
  TaxStageAction,
  type TaxFactKind,
  type TaxFactStage,
  type TaxFacts,
} from './TaxHandling';

import type { Book, Session } from './types';

it('本期税务办理先说明检查范围，不把本地资料当作外部未申报', () => {
  const html = renderToStaticMarkup(
    createElement(TaxWorkbench, {
      session: { user_id: 'tax-user' } as Session,
      books: [{ id: 'book-t', period: '2026-10', permissions: { edit: true } } as Book],
      bookId: 'book-t',
      onBookChange() {},
    }),
  );
  expect(html).not.toContain('未报送');
  expect(html.match(/不连接电子税局/g)).toHaveLength(1);
  expect(html).toContain('本期税务办理');
  expect(html).not.toContain('E1');
});

function renderStage(review: boolean, permission = 'review', tab = 'filing', own = false) {
  return renderToStaticMarkup(
    createElement(TaxStageAction, {
      session: { user_id: 'C' } as Session,
      canEdit: true,
      canReview: review,
      openTax: () => {},
      stage: {
        key: tab === 'filing' ? 'manual_filing' : 'external_receipt',
        action: { tab, permission, label: tab === 'filing' ? '登记申报结果' : '核验申报回执' },
      } as TaxFactStage,
      fact: {
        kind: 'vat',
        local_confirmed: true,
        return_id: 'r1',
        receipts: [{ created_by: 'B', registered_by: own ? 'C' : 'A', receipt_type: 'filing' }],
      } as TaxFactKind,
    }),
  );
}
it('编辑岗获得交接指引，旧版提示也不能误导其进入正式登记', () => {
  for (const permission of ['review', 'edit']) {
    const editor = renderStage(false, permission);
    expect(editor).not.toContain('<button');
    expect(editor).toContain('请交有复核权限的人员登记申报结果');
  }
  expect(renderStage(true)).toContain('>登记申报结果</button>');
  expect(renderStage(true, 'review', 'receipt', true)).toContain('请交另一位复核人核验');
  expect(renderStage(true, 'review', 'unknown')).toBe('');
});

it('单位、账套和期间须全部匹配，不接受缺失的单位或跨期回执', () => {
  const facts = { book_id: 'b', company_id: 'c', period: '2026-10' } as TaxFacts;
  const book = { id: 'b', company_id: 'c', period: '2026-10' } as Book;
  expect(isCurrentTaxScope(facts, book)).toBe(true);
  expect(isCurrentTaxScope({ ...facts, period: '2026-11' }, book)).toBe(false);
  expect(isCurrentTaxScope({ ...facts, book_id: 'other' }, book)).toBe(false);
  expect(isCurrentTaxScope({ ...facts, company_id: 'other' }, book)).toBe(false);
  expect(isCurrentTaxScope({ ...facts, company_id: '' }, { ...book, company_id: '' })).toBe(false);
  expect(handlingLabel({ handling: 'verified' } as TaxFactKind)).toBe('未检查');
});
