import { parseYuanToCents, centsToApiString, MAX_CENTS } from './money';
import type { BookDetail, JournalLine } from './types';

export function entryDistance(
  amount: string | undefined,
  debit: bigint,
  credit: bigint,
  invalid: boolean,
) {
  const total = amount ? parseYuanToCents(amount) : null;
  return invalid || total === null || debit !== credit || debit <= 0n ? null : debit - total;
}

// Parse the clipboard as plain text. Never evaluate formulas or assume an auxiliary dimension.
export function parseEntries(text: string, accounts: BookDetail['accounts']): JournalLine[] {
  if (text.length > 6000) throw Error('粘贴内容过长，请检查行数和列数。');
  const lines = text.replace(/\r\n?/g, '\n').replace(/\n$/, '').split('\n');
  const header = /^科目编码\t借方(金额)?\t贷方(金额)?$/.test(lines[0]);
  if (header) lines.shift();
  if (lines.length < 2 || lines.length > 20) throw Error('每次请粘贴 2 至 20 行完整分录。');
  let debit = 0n,
    credit = 0n;
  const result = lines.map((line, i) => {
    const row = '第 ' + (i + (header ? 2 : 1)) + ' 行';
    const cols = line.split('\t').map((v) => v.trim());
    if (cols.length !== 3) throw Error(row + '应为科目编码、借方、贷方三列。');
    const [code, d, c] = cols;
    const matches = accounts.filter((item) => item.code === code);
    const item = matches[0];
    if (!code || matches.length !== 1 || item.is_leaf === false || item.mapping_valid === false)
      throw Error(row + '请使用当前账套有效的末级科目编码。');
    if (item.auxiliary_requirements && !/^\[\s*\]$/.test(item.auxiliary_requirements))
      throw Error(row + '涉及辅助核算，请逐行选择辅助档案。');
    const dr = parseYuanToCents(d || '0'),
      cr = parseYuanToCents(c || '0');
    if (dr === null || cr === null || (dr === 0n) === (cr === 0n))
      throw Error(row + '请在借贷一方填写正数，最多两位小数，不支持公式。');
    debit += dr;
    credit += cr;
    return { account_code: code, debit: centsToApiString(dr), credit: centsToApiString(cr) };
  });
  if (debit !== credit || debit > MAX_CENTS) throw Error('借贷合计不平或超出金额范围。');
  return result;
}
