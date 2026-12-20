import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { DraftLines } from './DraftPaths';
import { inspectionCaption } from './pool-types';
import { AutomationWorkbench } from './AutomationWorkbench';
import {
  automationDocumentTypes,
  automationRateText,
  suggestionHeading,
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
  it('同名单位与账套只展示一次，异名账套保留名称', () => {
    const title = (name: string) =>
      renderToStaticMarkup(
        createElement(AutomationWorkbench, {
          session,
          books: [{ ...book, name }],
          bookId: book.id,
          onBookChange: () => undefined,
        }),
      );
    expect(title('虚构公司')).toContain('虚构公司 · 2026-10');
    expect(title('虚构公司')).not.toContain('虚构公司 · 虚构公司');
    expect(title('主账套')).toContain('虚构公司 · 主账套 · 2026-10');
  });
  it('含税收入建议标题说明价税合计和不含税金额，不把原提示的净额当作应收', () => {
    const title = '收入确认单草稿建议：合成甲 1000.00';
    const document = { document_type: 'income_confirmation', counterparty: '合成甲' };
    const fields = { amount_cents: 100000, tax_cents: 13000, total_cents: 113000 };
    expect(suggestionHeading({ title, payload: { document, fields } })).toBe(
      '收入确认单草稿建议：合成甲 · 价税合计 ¥1130.00（不含税 ¥1000.00，税额 ¥130.00）',
    );
    expect(
      suggestionHeading({ title, payload: { document, fields: { ...fields, total_cents: null } } }),
    ).not.toContain('¥');
    expect(suggestionHeading({ title: '请人工核对', payload: { document: null, fields } })).toBe(
      '请人工核对',
    );
  });
  it('确认建议前可以直接复核借贷科目和金额，不补造异常行', () => {
    const html = renderToStaticMarkup(
      createElement(DraftLines, {
        document: {
          lines: [
            { direction: 'debit', account_code: '1122', amount: '100.00' },
            { direction: 'credit', account_code: '6001', amount: '100.00' },
            { direction: 'other', account_code: '0000', amount: '0.00' },
          ],
        },
      }),
    );
    expect(html).toContain('借方 1122');
    expect(html).toContain('贷方 6001');
    expect(html.match(/100.00/g)).toHaveLength(2);
    expect(html).not.toContain('0000');
  });
  it('巡检标题保留行号与批次尾号，普通来源按原样显示', () => {
    const raw = '第 3 行 · 批次 0123456789abcdef0123456789abcdef，发票代码与号码重复';
    expect(inspectionCaption('主动检查', raw)).toBe(
      '第 3 行 · 批次尾号 89abcdef，发票代码与号码重复',
    );
    expect(inspectionCaption('人工登记', raw)).toBe(raw);
  });
  it('在业务单据登记“自动化建议”分区并保持三分区任务类型与已确认单据类型', () => {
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
    expect(html).toContain('来源单号');
    expect(html).toContain('核对单据并生成建议');
    expect(html).toContain('运行银行流水精确匹配建议（L2）');
    expect(html).toContain('运行发票转凭证建议（L2）');
    expect(html).toContain('选择发票批次');
    expect(html).not.toContain('发票导入批次 ID');
    expect(html).toContain('失败不自动重发');
  });
});
