import { it, expect } from 'vitest';
import { parseSheet, toSheet, headers } from './catalog-sheet';
import { templateText } from './catalog-helpers';

it('科目表格中文表头，按当前账套绑定版本，保留前导零，拒绝表头错位和公式', () => {
  const rows = JSON.stringify([
    {
      name: '原材料',
      code: '01403',
      category: 'asset',
      normal_balance: 'debit',
      active: true,
      auxiliary_requirements: ['project'],
      expected_version: 5,
    },
  ]);
  const csv = toSheet('accounts', rows);
  expect(csv).toContain('科目编码');
  expect(JSON.parse(parseSheet('accounts', csv, rows))).toEqual(JSON.parse(rows));
  expect(() => parseSheet('accounts', csv.replace('科目编码', '科目'), rows)).toThrow(/表头/);
  expect(() => parseSheet('accounts', csv.replace('原材料', '=1+1'), rows)).toThrow(/第 2 行/);
  expect(() => parseSheet('accounts', csv + '\n' + csv.trim().split('\n')[1], rows)).toThrow(
    /重复/,
  );
});
it('模板只用下拉项，按借贷行导入，拒绝混用模板及错金额类型', () => {
  const source = templateText();
  const csv = toSheet('template', source);
  expect(csv).toContain(headers.template[0]);
  expect(JSON.parse(parseSheet('template', csv, source))).toEqual(JSON.parse(source));
  expect(() => parseSheet('template', csv.replace('含税金额', '收入*9%'), source)).toThrow(
    /第 2 行/,
  );
  expect(() => parseSheet('template', csv.replace('已付款办公费用', '其他费用'), source)).toThrow(
    /同一模板/,
  );
});
