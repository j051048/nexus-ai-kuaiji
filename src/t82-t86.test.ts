import { it, expect } from 'vitest';
import { caseMatchesScope } from './case-types';
import { handoffMessage, pickupNotice } from './tplus-types';
import { bankImportKinds } from './writeoff-types';

it('T82 只允许当前账套和月份的补件，不把缺失范围当作匹配', () => {
  const task = { company_id: 'taxi', period: '2026-11', book_id: 't' };
  expect(caseMatchesScope(task, 'taxi', 't', '2026-11')).toBe(true);
  expect(caseMatchesScope(task, 'property', '', '')).toBe(false);
  expect(caseMatchesScope(task, 'taxi', 'x', '2026-11')).toBe(false);
  expect(caseMatchesScope(task, 'taxi', 't', '2026-12')).toBe(false);
  expect(caseMatchesScope({ company_id: 'taxi' }, 'taxi', '', '2026-12')).toBe(false);
});

it('T85 重签且已领取的原批次不在当前页，仍指向原回执', () => {
  const old = { id: 'b', status: 'receipt_matched', claimed: true } as const;
  expect(handoffMessage(true, [], 'new', old)).toContain('已领取，回执已核对');
  expect(handoffMessage(true, [], 'new', { ...old, claimed: false })).toContain('原批次');
  for (const state of ['receipt_matched', 'receipt_diff', 'exported'] as const) {
    expect(pickupNotice(state, true)).toContain('勿重复导入');
    expect(pickupNotice(state, true)).not.toContain('导入后请登记');
  }
});

it('T86 两个银行导入入口采用同一份按文件类型区分的授权', () => {
  expect(
    bankImportKinds({ edit: true, review: true, register_bank: false, import_statement: true }),
  ).toEqual(['bank_statement']);
  expect(
    bankImportKinds({ edit: true, review: false, register_bank: true, import_statement: false }),
  ).toEqual(['bank_receipt']);
  expect(bankImportKinds({ edit: true, review: false, register_bank: false })).toEqual([]);
  expect(bankImportKinds(undefined)).toEqual([]);
});
