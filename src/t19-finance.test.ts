import { it, expect } from 'vitest';
import { workspaceViewLabels } from './workspace-labels';
import { navigationItem } from './workspace-navigation';
import { allowedPerspectives } from './work-perspectives';
it('T19: one name for the actual view, menu and role variants', () => {
  expect([
    workspaceViewLabels.insights,
    navigationItem('insights').label,
    navigationItem('insights', 'firm_owner').label,
  ]).toEqual(Array(3).fill('数据看板'));
});
it('T14: governance is not a sixth daily persona', () => {
  expect(
    allowedPerspectives('admin')
      .map((x) => x.label)
      .sort(),
  ).toEqual(['核算会计', '出纳', '财务主管', '税务会计', '档案员'].sort());
  expect(allowedPerspectives('accountant', [])).toEqual([]);
});
it('T19: 43 original terms, exact targets with capability filtering', async () => {
  const { financeItems, financeUrl } = await import('./finance-items');
  const all = {
    accounting: true,
    monthly: true,
    review: true,
    operations: true,
    quality: true,
    processing: true,
    business: true,
    admin: true,
    access: true,
  };
  const names = financeItems(all).map((i) => i.name);
  expect(names).toEqual(
    expect.arrayContaining([
      '会计科目',
      '辅助核算档案',
      '凭证字',
      '存货档案',
      '仓库档案',
      '填制凭证',
      '凭证管理',
      '常用凭证',
      '现金流量分配',
      '期初余额',
      '科目余额表',
      '明细账',
      '辅助余额表',
      '期间损益结转',
      '期末结账',
      '单据生凭证',
      '凭证模板',
      '收款单',
      '付款单',
      '银行对账',
      '资产类别',
      '卡片管理',
      '资产变动',
      '资产处置',
      '资产盘点',
      '工作量录入',
      '计提折旧与摊销',
      '折旧统计表',
      '与总账对账',
      '存货期初',
      '其他入库单',
      '其他出库单',
      '调拨单',
      '盘点单',
      '出库成本核算',
      '存货期末处理',
      '收发存汇总表',
      '存货与总账对账',
      '资产负债表',
      '利润表',
      '现金流量表',
      '选项',
      '用户与权限',
    ]),
  );
  expect(financeItems(all).find((i) => i.name === '工作量录入')?.unavailable).toBe(true);
  for (const [name, query] of [
    ['利润表', 'statement=profit'],
    ['资产负债表', 'statement=balance'],
    ['现金流量表', 'statement=cash'],
    ['期间损益结转', 'action=closing'],
  ]) {
    const url = financeUrl(
      financeItems(all).find((i) => i.name === name)!,
      { id: 'b', company_id: 'c', period: '2026-12' } as import('./types').Book,
    );
    const { workspaceRouteUrl, readWorkspaceRoute } = await import('./workspace-route');
    const ref = new URL(url, 'https://example.invalid');
    expect(
      workspaceRouteUrl(readWorkspaceRoute(ref.pathname, ref.search), {}, ref.search),
    ).toContain(query);
  }
  const { workspaceRouteUrl, readWorkspaceRoute } = await import('./workspace-route');
  const args = '?book=b&from=insights&period=2026-10&company=c';
  const entry = readWorkspaceRoute('/workspace/accounting', args);
  expect(workspaceRouteUrl({ ...entry, draftId: 'abc' }, {}, args)).toContain('from=insights');
  expect(workspaceRouteUrl({ ...entry, bookId: 'x' }, {}, args)).not.toContain('from=');
  expect(new Set(names).size).toBe(names.length);
  expect(
    financeItems({ ...all, access: false, operations: false, review: false }).some((i) =>
      ['数据看板', '用户与权限', '凭证审核'].includes(i.name),
    ),
  ).toBe(false);
});

it('财务主管只能打开分管进度，不能由此获得集团权限', async () => {
  const { financeItems } = await import('./finance-items');
  const caps = {
    accounting: true,
    monthly: true,
    review: true,
    operations: false,
    quality: true,
    processing: false,
    business: false,
    admin: false,
    access: false,
    reviewProgress: true,
  };
  expect(financeItems(caps).some((x) => x.name === '数据看板')).toBe(true);
  expect(financeItems({ ...caps, reviewProgress: false }).some((x) => x.name === '数据看板')).toBe(
    false,
  );
});
