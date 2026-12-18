import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { LedgersWorkbench } from './LedgersWorkbench';
import {
  buildQueryString,
  defaultAsOfDate,
  defaultPeriod,
  entryStatusTone,
  nextVersionFloor,
  parseAuxiliaryText,
  paymentEntryActionState,
  safeSourceUrl,
  type AccrualDictionary,
  type PaymentLedgerEntry,
} from './ledgers-types';
import type { Book, Session } from './types';

const session: Session = {
  token: 'token',
  mode: 'local',
  firm_name: '合成税务师事务所',
  user_name: '张丽敏',
  firm_id: 'firm-1',
  user_id: 'user-1',
  role: 'operator',
  scope_key: 'scope-1',
};

const book: Book = {
  id: 'book-1',
  name: '2026年10月账套',
  period: '2026-10',
  pending_count: 0,
  exception_count: 0,
  approved_count: 0,
  company_id: 'company-1',
  company_name: '合成租赁有限公司',
  permissions: {
    edit: true,
    review: false,
    export: true,
    manage: false,
    pay: true,
    approve_payment: false,
    voucher_prepare: true,
    voucher_review: false,
  },
};

function entry(overrides: Partial<PaymentLedgerEntry> = {}): PaymentLedgerEntry {
  return {
    id: 'entry-1',
    book_id: 'book-1',
    period: '2026-10',
    source_type: 'oa_paid_list',
    source_ref: 'OA-2026-10-001',
    supplier_name: '合成维保供应商',
    amount_cents: 12000,
    amount: '120.00',
    payment_date: '2026-10-08',
    version: 1,
    status: 'imported',
    account_code: '6602',
    counter_account_code: '1002',
    ...overrides,
  };
}

describe('B1–B3 台账前端纯函数', () => {
  it('账龄截止日取账套期间最后一天，非法期间不臆造', () => {
    expect(defaultAsOfDate('2026-10')).toBe('2026-10-31');
    expect(defaultAsOfDate('2026-02')).toBe('2026-02-28');
    expect(defaultAsOfDate('2024-02')).toBe('2024-02-29');
    expect(defaultAsOfDate('2026-12')).toBe('2026-12-31');
    expect(defaultAsOfDate('bad')).toMatch(/^\d{4}-\d{2}-\d{2}$/);
    expect(defaultPeriod('2026-10')).toBe('2026-10');
    expect(defaultPeriod('2026-13')).toBe('');
    expect(defaultPeriod('')).toBe('');
  });

  it('查询串跳过空值与未勾选布尔，不把空条件发给服务端', () => {
    expect(
      buildQueryString({
        as_of: '2026-10-31',
        customer: '',
        bucket: undefined,
        exception_only: true,
        limit: 20,
        flag: false,
      }),
    ).toBe('as_of=2026-10-31&exception_only=true&limit=20');
    expect(buildQueryString({ period: '2026-10', supplier: '合成', status: null })).toBe(
      'period=2026-10&supplier=%E5%90%88%E6%88%90',
    );
  });

  it('辅助核算文本只接受 JSON 对象，空文本视为空对象', () => {
    expect(parseAuxiliaryText('')).toEqual({ ok: true, value: {} });
    expect(parseAuxiliaryText('  {"dept":"运营"}  ')).toEqual({
      ok: true,
      value: { dept: '运营' },
    });
    const arrayResult = parseAuxiliaryText('[1,2]');
    expect(arrayResult.ok).toBe(false);
    if (!arrayResult.ok) expect(arrayResult.message).toContain('JSON 对象');
    const broken = parseAuxiliaryText('not json');
    expect(broken.ok).toBe(false);
    if (!broken.ok) expect(broken.message).toContain('有效');
  });

  it('OA 链接只允许 http/https，拒绝脚本与其他协议', () => {
    expect(safeSourceUrl('https://oa.example.com/record/1')).toBe(
      'https://oa.example.com/record/1',
    );
    expect(safeSourceUrl(' http://oa.example.com/record/2 ')).toBe(
      'http://oa.example.com/record/2',
    );
    expect(safeSourceUrl('javascript:alert(1)')).toBe('');
    expect(safeSourceUrl('data:text/html,<script>alert(1)</script>')).toBe('');
    expect(safeSourceUrl('https://oa.example.com/a b')).toBe('');
    expect(safeSourceUrl(null)).toBe('');
    expect(safeSourceUrl(undefined)).toBe('');
  });

  it('付款台账动作状态映射制单、复核与付款职责分离', () => {
    const full = { edit: true, pay: true, approve_payment: true };
    const base = paymentEntryActionState(entry(), full);
    expect(base.canEdit).toBe(true);
    expect(base.canCreateDocument).toBe(true);
    expect(base.canCreatePaymentOrder).toBe(false);
    expect(base.canApprovePayment).toBe(false);
    expect(base.blockedReason).toBe('');

    const missingMapping = paymentEntryActionState(
      entry({ account_code: '', counter_account_code: '' }),
      full,
    );
    expect(missingMapping.canCreateDocument).toBe(false);
    expect(missingMapping.blockedReason).toContain('科目映射');

    const exception = paymentEntryActionState(
      entry({ status: 'exception', exception_reason: '已核验发票金额与付款金额不一致' }),
      full,
    );
    expect(exception.canCreateDocument).toBe(false);
    expect(exception.blockedReason).toContain('异常行');

    const duplicate = paymentEntryActionState(
      entry({ status: 'exception', duplicate_of: 'entry-0', exception_reason: '疑似重复' }),
      full,
    );
    expect(duplicate.canCreateDocument).toBe(false);
    expect(duplicate.blockedReason).toContain('重复');

    const batchDuplicate = paymentEntryActionState(
      entry({ status: 'exception', exception_reason: '疑似重复：与本次导入第 1 行相同' }),
      full,
    );
    expect(batchDuplicate.canCreateDocument).toBe(false);

    const submittedDoc = paymentEntryActionState(
      entry({
        status: 'document_created',
        document_id: 'doc-1',
        document: { id: 'doc-1', document_no: '记-1', status: 'submitted' },
      }),
      full,
    );
    expect(submittedDoc.canEdit).toBe(false);
    expect(submittedDoc.canCreatePaymentOrder).toBe(false);
    expect(submittedDoc.blockedReason).toContain('复核批准');

    const paid = paymentEntryActionState(
      entry({
        source_type: 'oa_paid_list',
        status: 'document_created',
        document_id: 'doc-1',
        document: { id: 'doc-1', document_no: '记-1', status: 'approved' },
      }),
      full,
    );
    expect(paid.canCreatePaymentOrder).toBe(false);
    const approvedDoc = paymentEntryActionState(
      entry({
        source_type: 'payment_request',
        status: 'document_created',
        document_id: 'doc-1',
        document: { id: 'doc-1', document_no: '记-1', status: 'approved' },
      }),
      full,
    );
    expect(approvedDoc.canCreatePaymentOrder).toBe(true);

    const noPayRight = paymentEntryActionState(
      entry({
        status: 'document_created',
        document_id: 'doc-1',
        document: { id: 'doc-1', document_no: '记-1', status: 'approved' },
      }),
      { edit: true, pay: false, approve_payment: false },
    );
    expect(noPayRight.canCreatePaymentOrder).toBe(false);

    const pendingOrder = paymentEntryActionState(
      entry({
        status: 'payment_created',
        document_id: 'doc-1',
        payment_order_id: 'order-1',
        payment_order: {
          id: 'order-1',
          status: 'pending_approval',
          payee: '合成维保供应商',
          amount_cents: 12000,
          maker_user_id: 'user-2',
        },
      }),
      full,
    );
    expect(pendingOrder.canCreatePaymentOrder).toBe(false);
    expect(pendingOrder.canApprovePayment).toBe(true);

    const noApproveRight = paymentEntryActionState(
      entry({
        status: 'payment_created',
        document_id: 'doc-1',
        payment_order_id: 'order-1',
        payment_order: {
          id: 'order-1',
          status: 'pending_approval',
          payee: '合成维保供应商',
          amount_cents: 12000,
          maker_user_id: 'user-2',
        },
      }),
      { edit: true, pay: true, approve_payment: false },
    );
    expect(noApproveRight.canApprovePayment).toBe(false);

    const observer = paymentEntryActionState(entry(), {
      edit: false,
      pay: false,
      approve_payment: false,
    });
    expect(observer.canEdit).toBe(false);
    expect(observer.canCreateDocument).toBe(false);
    expect(observer.canCreatePaymentOrder).toBe(false);
    expect(observer.canApprovePayment).toBe(false);

    const closed = paymentEntryActionState(entry({ status: 'closed' }), full);
    expect(closed.canEdit).toBe(false);
    expect(closed.canCreateDocument).toBe(false);
    expect(closed.blockedReason).toContain('关闭');
  });

  it('台账状态色与版本下限按后端约定输出', () => {
    expect(entryStatusTone('exception')).toBe('danger');
    expect(entryStatusTone('imported')).toBe('ok');
    expect(entryStatusTone('document_created')).toBe('pending');
    expect(entryStatusTone('payment_created')).toBe('ok');
    expect(entryStatusTone('closed')).toBe('muted');
    expect(entryStatusTone('unknown')).toBe('muted');

    const dictionary = {
      versions: [{ effective_from: '2026-10', effective_to: '2026-12' }],
    } as unknown as AccrualDictionary;
    expect(nextVersionFloor(dictionary)).toBe('2026-12');
    expect(nextVersionFloor({ versions: [] } as unknown as AccrualDictionary)).toBe('');
  });
});

describe('B1–B3 台账工作台首屏', () => {
  function render(
    section: 'arrears' | 'payment' | 'accrual',
    bookId = book.id,
    books: Book[] = [book],
  ): string {
    return renderToStaticMarkup(
      createElement(LedgersWorkbench, {
        section,
        session,
        books,
        bookId,
        onBookChange: () => {},
        onOpenDocument: () => {},
      }),
    );
  }

  it('欠费结算单分区呈现账龄、来源与生成表单', () => {
    const html = render('arrears');
    expect(html).toContain('账龄与欠费来源');
    expect(html).toContain('生成欠费结算单');
    expect(html).toContain('账龄截止日');
    expect(html).toContain('费用应收');
    expect(html).toContain('催收记录');
    expect(html).toContain('当前账套');
    expect(html).toContain('合成租赁有限公司');
  });

  it('付款台账分区呈现查询、OA 承接与查重入口', () => {
    const html = render('payment');
    expect(html).toContain('查询付款台账');
    expect(html).toContain('承接 OA 已付款清单 / 付款申请');
    expect(html).toContain('导入并查重');
    expect(html).toContain('仅查重预览');
    expect(html).toContain('按公司（跨账套只读）');
    expect(html).toContain('仅看异常行');
  });

  it('计提摊销分区呈现概览、字典、映射模板与计划导入', () => {
    const html = render('accrual');
    expect(html).toContain('计提摊销概览');
    expect(html).toContain('计提摊销字典');
    expect(html).toContain('映射模板（科目 / 辅助核算）');
    expect(html).toContain('计提计划与单据生成');
    expect(html).toContain('从租赁 / 资产引擎对接计划');
    expect(html).toContain('新建计提字典');
    expect(html).toContain('新建映射模板');
  });

  it('未选择或不可见账套时给出空态而不是编造数据', () => {
    const html = render('arrears', 'missing-book');
    expect(html).toContain('尚未选择账套');
    expect(html).not.toContain('账龄与欠费来源');
    expect(html).not.toContain('lw-panel');
  });
});
