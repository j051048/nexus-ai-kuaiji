import { describe, expect, it } from 'vitest';
import {
  buildCreatePayload,
  buildVoucherSpec,
  money,
  parseCents,
  receiptCreateForm,
  stageOf,
  validateCreateForm,
} from './writeoff-helpers';
import type { CreateContext, CreateForm } from './writeoff-helpers';
import type {
  WriteoffBankAccount,
  WriteoffOpenItem,
  WriteoffPostedVoucher,
  WriteoffReceipt,
  WriteoffStatementLine,
} from './writeoff-types';

const receipt = {
  id: 'r1',
  book_id: 'b1',
  bank: 'chengdu_bank',
  receipt_no: 'XCD20261216001',
  trade_date: '2026-12-16',
  direction: 'in',
  counterparty_name: '虚构付款方',
  counterparty_account: '622200009999',
  amount_cents: 120000,
  amount: '1200.00',
  contract_no: 'HT-2026-001',
  source_file_id: 'f1',
  source_row: 2,
  state: 'unmatched',
  created_at: '2026-12-16 09:00:00',
  candidates: [],
  candidate_count: 0,
  match_state: 'none',
} as WriteoffReceipt;

const item = (id: string, remaining: number, overrides: Partial<WriteoffOpenItem> = {}) =>
  ({
    id,
    kind: 'receivable',
    status: 'open',
    counterparty_id: 'p1',
    counterparty_name: '虚构付款方',
    control_account_id: '1122',
    control_account_version: 3,
    original_date: '2026-10-01',
    due_date: '2026-12-31',
    period: '2026-10',
    amount_cents: remaining,
    amount: money(remaining),
    allocated_cents: 0,
    remaining_cents: remaining,
    remaining: money(remaining),
    ...overrides,
  }) as WriteoffOpenItem;

const account = {
  id: 'a1',
  name: '虚构基本户',
  active: 1,
  ledger_account_id: '1002',
  ledger_account_version: 3,
} as WriteoffBankAccount;

const context = (overrides: Partial<CreateContext> = {}): CreateContext => ({
  bookId: 'b1',
  period: '2026-12',
  receipts: [receipt],
  statementLines: [],
  openItems: [item('i1', 70000), item('i2', 50000)],
  postedVouchers: [],
  accounts: [account],
  proposals: [],
  ...overrides,
});

const receiptForm = (ctx: CreateContext): CreateForm => {
  const form = receiptCreateForm(ctx, receipt);
  return {
    ...form,
    reason: '回款核销',
    allocations: [
      { itemId: 'i1', amount: '700.00' },
      { itemId: 'i2', amount: '500.00' },
    ],
  };
};

describe('writeoff deterministic helpers', () => {
  it('keeps exact integer cents and rejects sub-cent input', () => {
    expect(parseCents('1200.00')).toBe(120000);
    expect(parseCents('0.01')).toBe(1);
    expect(parseCents('1.005')).toBeNull();
    expect(parseCents('-1.00')).toBeNull();
    expect(parseCents('abc')).toBeNull();
    expect(money(120000)).toBe('1200.00');
  });

  it('requires full allocation for receipt-sourced writeoffs and enforces remaining balance', () => {
    const ctx = context();
    const form = receiptForm(ctx);
    expect(validateCreateForm(form, ctx)).toBe('');

    const partial = {
      ...form,
      allocations: [{ itemId: 'i1', amount: '700.00' }],
    };
    expect(validateCreateForm(partial, ctx)).toContain('必须全额分配');

    const over = {
      ...form,
      allocations: [
        { itemId: 'i1', amount: '700.01' },
        { itemId: 'i2', amount: '499.99' },
      ],
    };
    expect(validateCreateForm(over, ctx)).toContain('超过当前余额');

    const otherParty = {
      ...form,
      allocations: [
        { itemId: 'i1', amount: '700.00' },
        {
          itemId: 'i2',
          amount: '500.00',
        },
      ],
      counterpartyId: 'p1',
    };
    const ctxOther = context({
      openItems: [item('i1', 70000), item('i2', 50000, { counterparty_id: 'p2' })],
    });
    expect(validateCreateForm(otherParty, ctxOther)).toContain('同一核销单只能核销同一交易对象');
  });

  it('builds a balanced voucher draft that conserves every cent', () => {
    const ctx = context();
    const spec = buildVoucherSpec(receiptForm(ctx), ctx);
    expect(spec).not.toBeNull();
    if (!spec) return;
    const debit = spec.lines.reduce((sum, line) => sum + (parseCents(line.debit) ?? 0), 0);
    const credit = spec.lines.reduce((sum, line) => sum + (parseCents(line.credit) ?? 0), 0);
    expect(debit).toBe(120000);
    expect(credit).toBe(120000);
    expect(spec.lines).toHaveLength(2);
    const bank = spec.lines.find((line) => line.account_id === '1002');
    expect(bank?.debit).toBe('1200.00');
    expect(bank?.credit).toBe('0.00');
    const itemLines = spec.lines.filter((line) => line.account_id === '1122');
    expect(itemLines.map((line) => line.credit)).toEqual(['1200.00']);
    expect(itemLines.every((line) => line.debit === '0.00')).toBe(true);
    expect(spec.voucher_date).toBe('2026-12-16');
    expect(spec.description).toContain('回单 XCD20261216001');
    const payload = buildCreatePayload(receiptForm(ctx), ctx);
    expect(payload.voucher_spec).toEqual(spec);
    expect(payload).not.toHaveProperty('existing_voucher_id');
    expect(payload.allocations).toEqual([
      { item_id: 'i1', amount: '700.00' },
      { item_id: 'i2', amount: '500.00' },
    ]);
  });

  it('keeps cross-period voucher dates inside the open period', () => {
    const ctx = context({ period: '2026-12' });
    const form = receiptForm({
      ...ctx,
      receipts: [{ ...receipt, trade_date: '2026-11-30' }],
    });
    const spec = buildVoucherSpec(form, {
      ...ctx,
      receipts: [{ ...receipt, trade_date: '2026-11-30' }],
    });
    expect(spec?.voucher_date).toBe('2026-12-01');
  });

  it('links an existing posted voucher without creating a draft voucher', () => {
    const line = {
      id: 'l1',
      line_id: 'l1',
      book_id: 'b1',
      period: '2026-12',
      line_date: '2026-12-16',
      description: '虚构流水',
      amount_cents: 120000,
      amount: '1200.00',
      status: 'unmatched',
      source: 'bank_statement',
      bank: 'chengdu_bank',
      serial_no: 'XLS20261216001',
      trade_date: '2026-12-16',
      direction: 'in',
      counterparty_name: '虚构付款方',
      counterparty_account: '622200009999',
      summary: '虚构摘要',
      contract_no: 'HT-2026-001',
      receipt_ref: 'XCD20261216001',
    } as WriteoffStatementLine;
    const voucher = {
      id: 'v1',
      voucher_no: '记-001',
      voucher_type: '记',
      voucher_date: '2026-12-16',
      description: '既有凭证',
      bank_lines: [
        {
          id: 'vl1',
          line_no: 1,
          code: '1002',
          name: '银行存款',
          debit_cents: 120000,
          credit_cents: 0,
          amount_cents: 120000,
          amount: '1200.00',
        },
      ],
    } as WriteoffPostedVoucher;
    const ctx = context({
      statementLines: [line],
      postedVouchers: [voucher],
      receipts: [
        {
          ...receipt,
          candidates: [{ line_id: 'l1', score: 5 } as never],
          candidate_count: 1,
          match_state: 'unique',
        },
      ],
    });
    const form = {
      ...receiptForm(ctx),
      voucherMode: 'existing' as const,
      existingVoucherId: 'v1',
    };
    expect(validateCreateForm(form, ctx)).toBe('');
    const payload = buildCreatePayload(form, ctx);
    expect(payload.existing_voucher_id).toBe('v1');
    expect(payload).not.toHaveProperty('voucher_spec');
    const mismatched = {
      ...form,
      existingVoucherId: 'v-missing',
    };
    expect(validateCreateForm(mismatched, ctx)).toContain('所选既有凭证不在当前已过账凭证列表中');
  });

  it('keeps four independent facts and stages visible', () => {
    expect(
      stageOf({ writeoff_status: 'open', suggestion_status: 'pending', voucher_status: 'none' }),
    ).toBe('suggested');
    expect(
      stageOf({
        writeoff_status: 'open',
        suggestion_status: 'accepted',
        voucher_status: 'pending_review',
      }),
    ).toBe('review');
    expect(
      stageOf({
        writeoff_status: 'open',
        suggestion_status: 'accepted',
        voucher_status: 'approved',
      }),
    ).toBe('post');
    expect(
      stageOf({
        writeoff_status: 'confirmed',
        suggestion_status: 'accepted',
        voucher_status: 'posted',
      }),
    ).toBe('confirmed');
  });
});
