import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { expect, it } from 'vitest';
import { AuditPack } from './AuditPack';
import type { Book, Session } from './types';
import type { ArchiveView } from './archive-types';

const book = {
  id: 'book1',
  company_id: 'company1',
  period: '2026-12',
  permissions: { export: true },
} as Book;
const record = {
  id: 'arch1',
  book_id: 'book1',
  company_id: 'company1',
  period: '2026-12',
  is_current: true,
} as ArchiveView;

function html(archive: ArchiveView, selected = book) {
  return renderToStaticMarkup(
    createElement(AuditPack, { session: {} as Session, archive, book: selected }),
  );
}
it('本期归档只有先核对才出现迎检包下载', () => {
  expect(html(record)).toContain('检查迎检资料');
  expect(html(record)).not.toContain('下载迎检包');
});
it('跨单位、错期、无导出权或非最新归档不展示检查或下载', () => {
  expect(html({ ...record, is_current: false })).toBe('');
  expect(html({ ...record, company_id: 'second' })).toBe('');
  expect(html({ ...record, period: '2026-11' })).toBe('');
  expect(html({ ...record, book_id: 'second' })).toBe('');
  expect(
    html(record, { ...book, permissions: { ...book.permissions, export: false } } as Book),
  ).toBe('');
});
