import { describe, expect, it } from 'vitest';
import { canApprove, canSubmit, orderStatus, payableSources } from './CashierPaymentDesk';
import type { PaymentDesk } from './CashierPaymentDesk';

const order = {
  id: 'po-1',
  payee: '供应商甲',
  payee_account: '6222',
  amount_cents: 120_000,
  status: 'pending_approval',
  maker_user_id: 'local-reviewer',
  approver_user_id: null,
  escalated: 0,
  reason: '',
  created_at: '2026-10-10T00:00:00+00:00',
};

const desk = (pay: boolean, approve: boolean, roles: string[] = []): PaymentDesk => ({
  book_id: 'book-1',
  period: '2026-10',
  roles,
  permissions: { pay, approve_payment: approve },
  orders: [order],
  separation: '制单人与资金审批人必须是不同的人',
});

describe('cashier payment desk gates', () => {
  it("an approver can release someone else's pending order", () => {
    expect(canApprove(desk(false, true), order, 'local-accountant')).toBe(true);
  });

  it('the maker can never approve their own order, even with the approver duty', () => {
    expect(canApprove(desk(false, true), order, 'local-reviewer')).toBe(false);
  });

  it('a cashier without the approver duty cannot approve', () => {
    expect(canApprove(desk(true, false), order, 'local-accountant')).toBe(false);
    expect(canApprove(null, order, 'local-accountant')).toBe(false);
  });

  it('only the maker submits their own draft, and only with the cashier duty', () => {
    const draft = { ...order, status: 'draft' };
    expect(canSubmit(desk(true, false), draft, 'local-reviewer')).toBe(true);
    expect(canSubmit(desk(true, false), draft, 'local-accountant')).toBe(false);
    expect(canSubmit(desk(false, false), draft, 'local-reviewer')).toBe(false);
  });

  it('unknown status is shown verbatim rather than guessed', () => {
    expect(orderStatus({ ...order, status: 'frozen_by_bank' })).toBe('frozen_by_bank');
    expect(orderStatus(order)).toBe('待审批');
  });

  it('only approved, unblocked sources with remaining balance can start a payment', () => {
    const base = {
      id: 'src-1',
      source_key: 'ref:SP-1',
      source_type: 'oa_paid_list',
      source_ref: 'SP-1',
      supplier_name: '合成供应商甲',
      payee_account_masked: '6222 **** **** 0009',
      approval_status: 'approved',
      source_status: 'payable',
      settlement_status: 'unpaid',
      approved_amount_cents: 30_000,
      paid_amount_cents: 0,
      reserved_cents: 0,
      available_cents: 30_000,
      review_reason: '',
      blocked_reason: '',
      payable: true,
    };
    const sources = [
      base,
      {
        ...base,
        id: 'src-2',
        source_status: 'manual_review',
        payable: false,
        blocked_reason: '待核查',
      },
      {
        ...base,
        id: 'src-3',
        source_status: 'already_paid',
        payable: false,
        blocked_reason: '已付',
      },
      { ...base, id: 'src-4', available_cents: 0, payable: false, blocked_reason: '余额为 0' },
    ];
    expect(payableSources(sources).map((source) => source.id)).toEqual(['src-1']);
    expect(payableSources(undefined)).toEqual([]);
  });
});
