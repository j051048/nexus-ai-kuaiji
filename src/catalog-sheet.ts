import {
  auxiliaryLabels,
  businessTypeLabels,
  categoryLabels,
  parseAccountImport,
  parseTemplate,
} from './catalog-helpers';
import { parseCsv } from './csv';

export const headers = {
  accounts: ['科目编码', '科目名称', '科目类型', '余额方向', '状态', '辅助核算'],
  template: [
    '模板名称',
    '业务类型',
    '收支方向',
    '费用分类',
    '付款状态',
    '状态',
    '科目编码',
    '借贷方向',
    '金额字段',
  ],
};
export type SheetKind = keyof typeof headers;
const side = { debit: '借方', credit: '贷方' };
const status = { true: '启用', false: '停用' };
const amount = { gross: '含税金额', net: '不含税金额', tax: '税额' };
const direction = { expense: '支出', income: '收入' };
const category = {
  office: '办公',
  travel: '差旅',
  rent: '租金',
  communication: '通讯',
  other: '其他',
  any: '不限',
};
const payment = { paid: '已付款', unpaid: '未付款', any: '不限' };
const columnOptions: Record<string, Record<string, string>> = {
  科目类型: categoryLabels,
  余额方向: side,
  借贷方向: side,
  状态: status,
  业务类型: businessTypeLabels,
  收支方向: direction,
  费用分类: category,
  付款状态: payment,
  金额字段: amount,
};
export function sheetOptions(column: string) {
  return Object.values(columnOptions[column] ?? {});
}
const unsafe = /^[\s\uFEFF]*[=+@-]/u;
export function encodeSheet(rows: string[][]) {
  return rows
    .map((row) => row.map((cell) => '"' + cell.replace(/"/g, '""') + '"').join(','))
    .join('\r\n');
}
export function sheetRows(kind: SheetKind, text: string): string[][] {
  if (kind === 'accounts') {
    return text.trim() === '[]'
      ? []
      : parseAccountImport(text).map((a) => [
          a.code,
          a.name,
          categoryLabels[a.category],
          side[a.normal_balance],
          a.active ? '启用' : '停用',
          a.auxiliary_requirements.map((k) => auxiliaryLabels[k]).join('、'),
        ]);
  }
  const t = parseTemplate(text);
  return t.lines.map((line) => [
    t.name,
    businessTypeLabels[t.business_type],
    direction[t.direction],
    category[t.category ?? 'any'],
    payment[t.payment_status ?? 'any'],
    t.active ? '启用' : '停用',
    line.account_code,
    side[line.side],
    amount[line.amount_field],
  ]);
}
export function toSheet(kind: SheetKind, text: string) {
  const rows = sheetRows(kind, text);
  return encodeSheet([
    headers[kind],
    ...rows.map((row) => row.map((cell) => (unsafe.test(cell) ? "'" + cell : cell))),
  ]);
}
export function parseSheet(kind: SheetKind, csv: string, initial: string) {
  const [head, ...raw] = parseCsv(csv);
  if (
    head?.length !== headers[kind].length ||
    head.some((column, i) => column.trim() !== headers[kind][i])
  )
    throw new Error('表头不符，请下载本页表格，按原顺序填写。');
  if (!raw.length) throw new Error('请至少填写一行。');
  const versions = new Map(
    kind === 'accounts' && initial.trim() !== '[]'
      ? parseAccountImport(initial).map((a) => [a.code, a.expected_version])
      : [],
  );
  const rows = raw.map((row) => row.map((cell) => cell.trim()));
  const result = rows.map((row, i) => {
    const prefix = '第 ' + (i + 2) + ' 行';
    if (row.length !== head.length) throw new Error(prefix + '列数与表头不符。');
    if (row.some((cell) => unsafe.test(cell))) throw new Error(prefix + '不能填写公式或表达式。');
    function find(table: Record<string, string>, value: string, index: number) {
      const key = Object.keys(table).find((k) => table[k] === value);
      if (!key)
        throw new Error(
          prefix + '“' + headers[kind][index] + '”应填写 ' + Object.values(table).join('、') + '。',
        );
      return key;
    }
    if (kind === 'accounts') {
      const dims = row[5]
        ? row[5].split(/[、，,]/u).map((v) => find(auxiliaryLabels, v.trim(), 5))
        : [];
      if (new Set(dims).size !== dims.length) throw new Error(prefix + '辅助核算项重复。');
      return {
        code: row[0],
        name: row[1],
        category: find(categoryLabels, row[2], 2),
        normal_balance: find(side, row[3], 3),
        active: find(status, row[4], 4) === 'true',
        auxiliary_requirements: dims,
        expected_version: versions.get(row[0]),
      };
    }
    if (row.slice(0, 6).some((cell, n) => cell !== rows[0][n]))
      throw new Error(prefix + '与首行不属同一模板，请按模板分开导入。');
    const c = find(category, row[3], 3);
    const p = find(payment, row[4], 4);
    return {
      name: row[0],
      business_type: find(businessTypeLabels, row[1], 1),
      direction: find(direction, row[2], 2),
      category: c === 'any' ? null : c,
      payment_status: p === 'any' ? null : p,
      active: find(status, row[5], 5) === 'true',
      line: {
        account_code: row[6],
        side: find(side, row[7], 7),
        amount_field: find(amount, row[8], 8),
      },
    };
  });
  if (kind === 'accounts') return JSON.stringify(parseAccountImport(JSON.stringify(result)));
  const { line: _, ...shared } = result[0] as Extract<(typeof result)[number], { line: object }>;
  return JSON.stringify(
    parseTemplate(JSON.stringify({ ...shared, lines: result.map((row) => row.line) })),
  );
}
