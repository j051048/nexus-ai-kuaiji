import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { DocumentsWorkbench } from './DocumentsWorkbench';
import {
  batchItemsForTodos,
  batchResultLine,
  batchResultSummary,
  documentExceptionCategories,
  documentExceptionCategoryLabel,
  isBatchReviewable,
  isDocumentExceptionCategory,
  ledgerSectionLabel,
  safeSourceUrl,
  sourceLedgerSection,
  todoQueryString,
  type DocumentBatchResult,
  type DocumentTodoItem,
} from './documents-types';
import type { Session } from './types';

const session: Session = {
  token: 'offline-test',
  mode: 'local',
  firm_id: 'firm-1',
  firm_name: '虚构共享财务中心',
  user_id: 'user-1',
  user_name: '测试用户',
  role: 'reviewer',
  scope_key: 'firm-1:user-1',
};

function todo(overrides: Partial<DocumentTodoItem> = {}): DocumentTodoItem {
  return {
    id: 'doc-1',
    book_id: 'book-1',
    document_type: 'income_confirmation',
    document_no: '记-202612-0001',
    period: '2026-12',
    document_date: '2026-12-15',
    summary: '虚构收入确认',
    counterparty: '虚构客户甲',
    total_amount: '100.00',
    status: 'submitted',
    version: 3,
    todo_kind: 'review',
    can_review: true,
    can_edit: false,
    ...overrides,
  };
}

describe('B4 待办查询串', () => {
  it('只发送有效期间并映射筛选字段', () => {
    const query = new URLSearchParams(
      todoQueryString({
        companyId: 'company-1',
        period: '2026-12',
        status: 'submitted',
        kind: 'review',
        limit: 10,
        offset: 20,
      }),
    );
    expect(query.get('company_id')).toBe('company-1');
    expect(query.get('period')).toBe('2026-12');
    expect(query.get('status')).toBe('submitted');
    expect(query.get('kind')).toBe('review');
    expect(query.get('limit')).toBe('10');
    expect(query.get('offset')).toBe('20');
  });

  it('非法期间和 all 筛选不写入查询串', () => {
    const query = new URLSearchParams(
      todoQueryString({
        period: '2026-13',
        status: 'all',
        kind: 'all',
        limit: 10,
        offset: 0,
      }),
    );
    expect(query.has('period')).toBe(false);
    expect(query.has('status')).toBe(false);
    expect(query.has('kind')).toBe(false);
  });
});

describe('B4 批量复核', () => {
  it('只有待我复核且服务端允许的条目可勾选', () => {
    expect(isBatchReviewable(todo())).toBe(true);
    expect(isBatchReviewable(todo({ can_review: false }))).toBe(false);
    expect(isBatchReviewable(todo({ todo_kind: 'author' }))).toBe(false);
    expect(isBatchReviewable(todo({ status: 'approved' }))).toBe(false);
  });

  it('批量请求逐项携带列表加载时的版本号', () => {
    const items = batchItemsForTodos([
      todo({ id: 'doc-1', version: 3 }),
      todo({ id: 'doc-2', version: 7 }),
    ]);
    expect(items).toEqual([
      { document_id: 'doc-1', expected_version: 3 },
      { document_id: 'doc-2', expected_version: 7 },
    ]);
  });

  it('部分失败结果逐项回显并带出当前状态', () => {
    const response = {
      action: 'approve' as const,
      book_id: 'book-1',
      total: 2,
      succeeded: 1,
      failed: 1,
      results: [
        {
          document_id: 'doc-1',
          expected_version: 3,
          success: true,
          status_code: 200,
          error: '',
          document_no: '记-202612-0001',
          status: 'approved',
          status_label: '已批准',
          version: 4,
        },
        {
          document_id: 'doc-2',
          expected_version: 7,
          success: false,
          status_code: 409,
          error: '单据版本已变化，请刷新后再操作',
          document_no: '记-202612-0002',
          status: 'submitted',
          status_label: '待复核',
          version: 8,
        },
      ],
    };
    expect(batchResultSummary(response)).toBe('批量复核批准完成：共 2 张，成功 1 张，失败 1 张。');
    const [ok, failed] = response.results as DocumentBatchResult[];
    expect(batchResultLine(ok, 'doc-1')).toBe('记-202612-0001：成功（已批准，v4）');
    expect(batchResultLine(failed, 'doc-2')).toContain('失败（409');
    expect(batchResultLine(failed, 'doc-2')).toContain('当前 待复核 v8');
  });
});

describe('B4 异常原因与跳转', () => {
  it('异常类别与校验函数保持一致', () => {
    expect(documentExceptionCategories.map((item) => item.id)).toEqual([
      'incomplete',
      'amount_mismatch',
      'source_missing',
      'approval_missing',
      'other',
    ]);
    expect(isDocumentExceptionCategory('amount_mismatch')).toBe(true);
    expect(isDocumentExceptionCategory('unknown')).toBe(false);
    expect(documentExceptionCategoryLabel('amount_mismatch')).toBe('金额或科目不一致');
    expect(documentExceptionCategoryLabel('unknown')).toBe('unknown');
  });

  it('来源链接只接受 http/https', () => {
    expect(safeSourceUrl('https://oa.example.test/flow/1')).toBe('https://oa.example.test/flow/1');
    expect(safeSourceUrl('http://oa.example.test/flow/1')).toBe('http://oa.example.test/flow/1');
    expect(safeSourceUrl('javascript:alert(1)')).toBe('');
    expect(safeSourceUrl('data:text/html,hi')).toBe('');
    expect(safeSourceUrl('')).toBe('');
    expect(safeSourceUrl(null)).toBe('');
  });

  it('台账分区映射只接受已知分区', () => {
    expect(sourceLedgerSection('payment')).toBe('payment');
    expect(sourceLedgerSection('arrears')).toBe('arrears');
    expect(sourceLedgerSection('accrual')).toBe('accrual');
    expect(sourceLedgerSection('documents')).toBeNull();
    expect(sourceLedgerSection(null)).toBeNull();
    expect(ledgerSectionLabel('payment')).toBe('付款台账');
    expect(ledgerSectionLabel('arrears')).toBe('欠费结算');
    expect(ledgerSectionLabel('accrual')).toBe('计提摊销');
  });
});

describe('B4 工作台渲染', () => {
  it('渲染待办入口与异常相关表单静态骨架', () => {
    const html = renderToStaticMarkup(createElement(DocumentsWorkbench, { session }));
    expect(html).toContain('单据工作台');
    expect(html).toContain('全部单据');
    expect(html).toContain('我的待办');
  });
});
