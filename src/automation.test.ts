import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { AutomationWorkbench } from './AutomationWorkbench';
import {
  automationDocumentTypes,
  automationRateText,
  automationReasonText,
  automationSuggestionStatusTone,
  automationSuggestionsQuery,
  automationTaskTypes,
} from './automation-types';
import { ledgerSections } from './ledgers-types';
import { poolSourceLabels, poolSourceTypes } from './pool-types';
import type { Book, Session } from './types';

const session: Session = {
  token: 'offline-test',
  mode: 'local',
  firm_name: '虚构共享财务中心',
  user_name: '测试用户',
  firm_id: 'firm-1',
  user_id: 'user-1',
  role: 'reviewer',
  scope_key: 'firm-1:user-1',
};

const book: Book = {
  id: 'book-1',
  company_id: 'company-1',
  company_name: '虚构公司',
  name: '主账套',
  period: '2026-10',
  period_status: 'open',
  pending_count: 0,
  exception_count: 0,
  approved_count: 0,
  permissions: { edit: true, review: true, export: false, manage: false },
};

describe('C7/C8 自动化建议工作台', () => {
  it('在单据工作台登记“自动化建议”分区并保持三分区任务类型与已确认单据类型', () => {
    expect(ledgerSections.some((item) => item.id === 'automation')).toBe(true);
    expect(automationTaskTypes).toEqual([
      'document_classification',
      'bank_match',
      'invoice_voucher',
    ]);
    expect(automationDocumentTypes).toEqual([
      'income_confirmation',
      'receipt_settlement',
      'accrual_amortization',
      'arrears_settlement',
      'payment_ledger',
    ]);
    expect(poolSourceTypes).toContain('automation');
    expect(poolSourceLabels.automation).toBe('自动化建议');
  });

  it('建议查询串只包含明确参数并保留 book_id', () => {
    const query = automationSuggestionsQuery({
      book_id: 'book-1',
      task_type: 'bank_match',
      status: 'suggested',
      limit: 10,
      offset: 5,
    });
    expect(query).toContain('/automation/suggestions?');
    expect(query).toContain('book_id=book-1');
    expect(query).toContain('task_type=bank_match');
    expect(query).toContain('status=suggested');
    expect(query).toContain('limit=10');
    expect(query).toContain('offset=5');
  });

  it('依据文本与比率展示不隐藏不确定性；分母为 0 显示 — 而非 0%', () => {
    expect(
      automationReasonText({
        reasons: [
          { code: 'amount_ambiguous', message: '金额存在多个候选' },
          { code: 'counterparty_missing' },
        ],
      }),
    ).toBe('amount_ambiguous：金额存在多个候选；counterparty_missing');
    expect(automationReasonText({ auto_eligible: false, reasons: [] })).toBe('');
    expect(automationRateText(null)).toBe('—');
    expect(automationRateText(undefined)).toBe('—');
    expect(automationRateText(0.5)).toBe('50.0%');
    expect(automationSuggestionStatusTone.manual_review).toBe('warning');
    expect(automationSuggestionStatusTone.suggested).toBe('pending');
  });

  it('无账套时展示明确空态，不伪装已实现', () => {
    const html = renderToStaticMarkup(
      createElement(AutomationWorkbench, {
        session,
        books: [],
        bookId: '',
        onBookChange: () => undefined,
      }),
    );
    expect(html).toContain('自动化建议');
    expect(html).toContain('尚未选择账套');
    expect(html).toContain('不自动审批');
    expect(html).toContain('不自动核销');
    expect(html).toContain('不自动过账');
    expect(html).toContain('L3 白名单');
  });

  it('选定账套后可进入自动化建议分区并渲染运行入口', () => {
    const html = renderToStaticMarkup(
      createElement(AutomationWorkbench, {
        session,
        books: [book],
        bookId: 'book-1',
        onBookChange: () => undefined,
      }),
    );
    expect(html).toContain('运行单据分类（L2）');
    expect(html).toContain('运行银行流水精确匹配建议（L2）');
    expect(html).toContain('运行发票转凭证建议（L2）');
    expect(html).toContain('失败不自动重发');
  });
});
