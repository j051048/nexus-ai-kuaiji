import { expect, it } from 'vitest';
import { accountChoices, isLeafAccount } from './account-picker';
import { parsePeriodic } from './finance-operations';

it('keeps all ancestors for a three-digit intermediate account, even when only a grandchild matched', () => {
  const chart = ['1122', '1122001', '112200101'].map((code, i) => ({
    code,
    name: ['应收', '承包费', '一车队'][i],
  }));
  expect(accountChoices(chart, '一车队').map((a) => [a.code, a.selectable])).toEqual([
    ['1122', false],
    ['1122001', false],
    ['112200101', true],
  ]);
});
it('honours formal leaf flags even when neighbours have misleading prefixes or children are absent', () => {
  const chart = [
    { code: '1122', name: '往来', is_leaf: true },
    { code: '112201', name: '非末级', is_leaf: false },
  ];
  expect(isLeafAccount('1122', chart)).toBe(true);
  expect(isLeafAccount('112201', chart)).toBe(false);
  expect(accountChoices(chart, '非末级').map((a) => a.code)).toEqual(['112201']);
});
const e = { firmId: 'f', companyId: 'c', bookId: 'b', period: '2026-10' };
const data = {
  scope: { firm_id: 'f', company_id: 'c', book_id: 'b', period: '2026-10' },
  assets: [],
  accounts: [],
  drafts: [],
  can_generate: true,
  locked: false,
};
it.each(['hybrid', 'tplus_voucher', 'internal', 'unconfirmed'] as const)(
  'separates %s closing from ordinary asset drafts',
  (closing_mode) => {
    const result = parsePeriodic(
      { ...data, closing_mode, closing_basis: 'a'.repeat(64), can_generate_closing: true },
      e,
    );
    expect(result.can_generate).toBe(true);
    expect(result.can_generate_closing).toBe(closing_mode === 'internal');
    expect(result.closing_mode).toBe(closing_mode);
  },
);
it('missing mode never grants a closing action', () => {
  expect(parsePeriodic(data, e).can_generate_closing).toBe(false);
  expect(() => parsePeriodic({ ...data, closing_mode: 'unknown' }, e)).toThrow();
});

it('never infers closing permission from the asset action or a stale response', () => {
  const x = { ...data, closing_mode: 'internal', closing_basis: 'b'.repeat(64) };
  expect(parsePeriodic(x, e).can_generate_closing).toBe(false);
  expect(parsePeriodic({ ...x, can_generate_closing: false }, e).can_generate_closing).toBe(false);
  expect(
    parsePeriodic({ ...x, closing_basis: undefined, can_generate_closing: true }, e)
      .can_generate_closing,
  ).toBe(false);
});
