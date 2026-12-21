import { expect, it } from 'vitest';
import { archiveFileName, archiveScope, archiveCreateBlocker } from './archive-types';
import { boardPeriodSelection } from './finance-board-data';
import { handoffMessage } from './tplus-types';

const company = {
  id: 'property-11',
  company_id: '2',
  company_name: '云庭物业',
  name: '物业',
  period: '2026-11',
};
const taxi = {
  id: 'taxi-12',
  company_id: '1',
  company_name: '云途出租车',
  name: '出租车',
  period: '2026-12',
};

it('T75 物业11月严格按三元组定位，缺失、撤权、不一致时不选择其他账套', () => {
  expect(archiveScope([taxi, company], company.id, '2', '2026-11')).toBe(company.id);
  expect(archiveScope([taxi], company.id, '2', '2026-11')).toBe('');
  expect(archiveScope([taxi, company], taxi.id, '2', '2026-11')).toBe('');
  expect(archiveScope([taxi, company], '', '2', '2026-11')).toBe(company.id);
  expect(archiveScope([taxi, company, { ...company, id: 'copy' }], '', '2', '2026-11')).toBe('');
});
it('T79 变更期间保留单位，清空上期明细', () => {
  expect(boardPeriodSelection({ company: '2', row: 'property-11', filter: 'all' })).toEqual({
    company: '2',
    row: '',
    filter: 'all',
  });
});
it('T80 归档文件名区分同名单位、同月同编号版本并去掉路径符', () => {
  const archive = { archive_no: 'ARC-202611-0001', version: 2 };
  const file = archiveFileName({ ...company, company_name: '云/庭物业' }, archive);
  expect(file).not.toMatch(/[/\\]/);
  expect(file).toContain('2026-11');
  expect(file).toContain('V2');
  expect(archiveFileName({ ...company, company_id: '3' }, archive)).not.toBe(
    archiveFileName(company, archive),
  );
});
it('T80 演练限制优先于权限不足', () => {
  expect(
    archiveCreateBlocker({
      rehearsal: true,
      canArchive: false,
      hasPackage: false,
      hasBlockers: true,
      reason: '',
      confirmed: false,
    }),
  ).toContain('演练');
});
it('T80 历史匹配和当前授权分开，不能误导重复交接', () => {
  expect(handoffMessage(false, [{ dataset: 'vouchers', status: 'receipt_matched' }])).toContain(
    '已核对',
  );
  expect(handoffMessage(false, [{ dataset: 'vouchers', status: 'receipt_diff' }])).toContain(
    '差异',
  );
  expect(
    handoffMessage(false, [{ dataset: 'trial_balance', status: 'receipt_matched' }]),
  ).toContain('等待');
  expect(handoffMessage(true, [])).toContain('签认');
  expect(
    handoffMessage(
      true,
      [{ dataset: 'vouchers', status: 'receipt_matched', idempotency_key: 'grant' }],
      'grant',
    ),
  ).toContain('已核对');
  expect(
    handoffMessage(
      true,
      [{ dataset: 'vouchers', status: 'receipt_matched', idempotency_key: 'old' }],
      'new',
    ),
  ).toContain('签认');
});
