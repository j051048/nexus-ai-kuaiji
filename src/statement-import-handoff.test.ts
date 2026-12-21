import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';
import { BookWorkspaceShell, type BookWorkspaceShellProps } from './BookWorkspaceShell';
import { confirmedStatementReceipt } from './import-wizard-helpers';

// This test covers the import action. Do not mount the unrelated evidence panel.
vi.mock('./AnalysisEvidencePanel', () => ({ AnalysisEvidencePanel: () => null }));

function render(
  receipt: Record<string, unknown> | null = {},
  state: Partial<BookWorkspaceShellProps> = {},
  readOnly = false,
  closed = false,
) {
  const book = {
    id: 'b1',
    name: '演练甲',
    period: '2026-11',
    period_status: closed ? 'closed' : 'open',
    permissions: { edit: !readOnly, review: false, export: false, manage: false },
  };
  const generateSuggestions = vi.fn();
  const props = {
    session: { scope_key: 'f1:maker' },
    routeView: 'formal-books',
    bookView: createElement('section', null, '填制凭证'),
    bookId: book.id,
    workbench: { books: [book] },
    filteredBooks: [book],
    detail: { book, sources: [{ id: 's1' }] },
    statementImport: receipt && {
      scopeKey: 'f1:maker',
      book_id: 'b1',
      imported: 1,
      duplicates: 0,
      ...receipt,
    },
    filter: 'all',
    listTab: 'sources',
    notice: null,
    generateSuggestions,
    ...state,
  } as unknown as BookWorkspaceShellProps;
  const html = renderToStaticMarkup(createElement(BookWorkspaceShell, props));
  expect(generateSuggestions).not.toHaveBeenCalled();
  return html;
}

function actionAttributes(html: string, text: string) {
  const button = Array.from(html.matchAll(/<button\b([^>]*)>(.*?)<\/button>/gs)).find(
    ([, , content]) => content.includes(text),
  );
  expect(button).toBeDefined();
  return button![1];
}

describe('填制凭证导入流水后接续规则制单', () => {
  it('确认回执必须对应本次账套、预览和文件', () => {
    const result = {
      book_id: 'b1',
      preview_id: 'preview',
      file_id: 'f',
      imported: 1,
      duplicates: 0,
    };
    expect(confirmedStatementReceipt(result, 'b1', 'preview', 'f')).toBe(true);
    expect(confirmedStatementReceipt(result, 'b2', 'preview', 'f')).toBe(false);
    expect(confirmedStatementReceipt(result, 'b1', 'older', 'f')).toBe(false);
    expect(confirmedStatementReceipt(result, 'b1', 'preview', 'other')).toBe(false);
  });
  it('成功新增后在原页面明确提示处理整账套范围，须由会计发起', () => {
    const html = render();
    expect(html).toContain('填制凭证');
    expect(html).toContain('本账套全部未制单流水');
    expect(actionAttributes(html, '生成记账建议')).not.toContain('disabled');
    expect(html).toContain('独立审核');
  });

  it.each([
    null,
    { imported: 0, duplicates: 1 },
    { replayed: true },
    { book_id: 'b2' },
    { scopeKey: 'f2:maker' },
  ])('未新增、重放、切换单位或身份都不复用上次入口 %j', (receipt) => {
    expect(render(receipt)).not.toContain('生成记账建议');
  });

  it('只读和已关期不提供写入口', () => {
    expect(render({}, {}, true)).not.toContain('生成记账建议');
    expect(render({}, {}, false, true)).not.toContain('生成记账建议');
    expect(actionAttributes(render({}, {}, false, true), '导入流水')).toContain('disabled');
  });

  it.each([
    { busy: 'other' },
    { bookLoading: true },
    { reviewDirty: true },
    { bookViewDirty: true },
    { bookViewBusy: true },
  ])('正在处理或有未保存内容时不允许接续 %j', (state) => {
    expect(actionAttributes(render({}, state), '生成记账建议')).toContain('disabled');
  });
});
