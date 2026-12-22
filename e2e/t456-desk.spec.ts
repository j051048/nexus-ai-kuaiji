import { test, expect } from '@playwright/test';
import { pinPersona } from './n04-tax-fixtures';
import { seedBookId } from './seed-book';
for (const width of [1366, 390]) {
  test('本岗模块与六类采集 ' + width, async ({ page, request }) => {
    test.setTimeout(75000);
    await page.setViewportSize({ width, height: width === 390 ? 844 : 768 });
    const id = await seedBookId(request);
    await pinPersona(page, 'accountant');
    await page.goto('/');
    const home = page.getByRole('main', { name: '我的工作' });
    await home.getByText('按流程办理', { exact: true }).click();
    const menu = home.getByRole('navigation', { name: '财务模块' });
    await expect(menu.getByRole('button')).toHaveCount(7);
    await menu.getByRole('button', { name: '总账', exact: true }).click();
    await expect(home.getByLabel('模块办理入口')).toBeVisible();
    await expect(home.getByLabel('总账办理流程')).toBeVisible();
    await expect(home.getByLabel('总账办理流程').getByText(/审核已提交的凭证/)).toBeVisible();
    const steps = home.getByLabel('总账办理流程').getByRole('listitem');
    await expect(steps).toHaveCount(5);
    if (width === 390) {
      expect(
        await steps.evaluateAll((nodes) =>
          nodes.every((n) => n.clientWidth >= 270 && n.clientHeight <= 88),
        ),
      ).toBe(true);
    }
    await home.getByLabel('模块账套').selectOption(id);
    await expect(home.getByText(/账套待审核/)).toBeVisible();
    await page.screenshot({ path: 'tmp_test/t456-home-' + width + '.png' });
    await home.getByRole('button', { name: '导入资料', exact: true }).click();
    const panel = page.getByRole('region', { name: '资料导入中心' });
    await panel.getByLabel('办理账套').selectOption(id);
    const nav = panel.getByRole('navigation', { name: '选择资料类型' });
    await expect(nav.getByRole('button')).toHaveCount(5);
    await nav.getByText('计提摊销底稿', { exact: true }).click();
    await expect(panel.getByText('月末底稿核对', { exact: true })).toBeVisible();
    await panel
      .getByRole('navigation', { name: '后续办理' })
      .getByText('资产与仓储记录', { exact: true })
      .click();
    await expect(
      panel.getByText('在衡账登记资产卡片。库存请从仓库系统导出后按模板导入。'),
    ).toBeVisible();
    await expect(panel.getByText('配件收发存核对', { exact: true })).toBeVisible();
    await expect(panel.getByText('购置验收与资产变动', { exact: true })).toBeVisible();
    await nav.getByText('泛微 OA', { exact: true }).click();
    await expect(panel.getByText(/待提供样表，审批单不能作为实付依据/)).toBeVisible();
    await nav.getByText('出管系统', { exact: true }).click();
    await expect(panel.getByLabel('资料类别')).toHaveValue('');
    await panel.getByLabel('资料类别').selectOption('chuguan_contract');
    const csv =
      '合同编号,客户名称,合同名称,签订日期,开始日期,结束日期,合同金额,合同状态\nHT-' +
      width +
      ',张三,车辆合同,2026-10-06,2026-10-06,2026-12-31,800.00,有效';
    await panel.getByLabel('截止日期').fill('2026-10-05');
    await panel.getByLabel('粘贴 CSV 数据').fill(csv);
    await panel.getByText('一键检查', { exact: true }).click();
    await expect(panel.getByRole('button', { name: '确认登记' })).toBeDisabled();
    await expect(panel.getByText(/超出采集区间/)).toBeVisible();
    await panel.getByLabel('截止日期').fill('2026-10-07');
    await panel.getByText('一键检查', { exact: true }).click();
    await expect(panel.getByRole('button', { name: '确认登记' })).toBeEnabled();
    await expect(panel.getByText(/通过 1.*异常 0.*重复 0.*未处理 0/)).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
      true,
    );
    await page.screenshot({ path: 'tmp_test/t456-intake-' + width + '.png', fullPage: true });
    await panel.getByRole('button', { name: '确认登记' }).click();
    await expect(panel.getByText(/已登记 1 行/)).toBeVisible();
    await panel.getByRole('button', { name: '本月进度', exact: true }).click();
    await expect(panel.getByText(/已接收 1 行/).first()).toBeVisible();
    await expect(panel.getByText(/最近成功登记/).first()).toBeVisible();
    const intakeTable = panel.getByRole('table', { name: '本月资料汇总' });
    await expect(intakeTable.getByRole('row')).toHaveCount(7);
    await expect(intakeTable.getByRole('row', { name: /出管系统/ })).toContainText(/[1-9]/);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
      true,
    );
    await panel
      .getByText(/已接收 1 行/)
      .first()
      .click();
    await expect(panel.getByText(/本批未见记录/).first()).toBeVisible();
    await panel.getByRole('button', { name: '收款核销', exact: true }).click();
    await panel.getByText('代付核实与补证', { exact: true }).click();
    await expect(
      panel.getByText(
        /复核会计先关联回单、应收与已审核的代付原件。出纳核实后交核算会计办理，记账后扣减余额/,
      ),
    ).toBeVisible();
    await expect(panel.getByRole('button', { name: '确认代付依据' })).toHaveCount(0);
    await page.screenshot({ path: 'tmp_test/t456-proof-' + width + '.png', fullPage: true });
  });
}

for (const width of [1366, 390]) {
  test('选账套直达科目 ' + width, async ({ page, request }) => {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 768 });
    const id = await seedBookId(request);
    await pinPersona(page, 'accountant');
    await page.goto('/');
    const home = page.getByRole('main', { name: '我的工作' });
    await home.getByText('按流程办理', { exact: true }).click();
    await home
      .getByRole('navigation', { name: '财务模块' })
      .getByRole('button', { name: '基础设置' })
      .click();
    const entry = home.getByLabel('模块办理入口');
    await expect(entry.getByLabel('模块账套')).toBeVisible();
    await entry.getByLabel('模块账套').selectOption(id);
    await entry.getByRole('button', { name: '会计科目与辅助核算', exact: true }).click();
    await expect(page.getByLabel('核算设置栏目')).toBeVisible();
    expect(new URL(page.url()).search).toContain(id);
  });
}

for (const [moduleName, label] of [
  ['总账', '业务单据'],
  ['总账', '批量复核'],
  ['固定资产', '资产卡片与折旧'],
  ['财务报表', '月结与报表发布'],
]) {
  for (const width of [1366, 390])
    test(width + ' 模块选择账套后保留企业和月份 ' + label, async ({ page, request }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 768 });
      const id = await seedBookId(request);
      await pinPersona(page, 'accountant');
      await page.goto('/');
      const home = page.getByRole('main', { name: '我的工作' });
      await home.getByText('按流程办理', { exact: true }).click();
      await home
        .getByRole('navigation', { name: '财务模块' })
        .getByRole('button', { name: moduleName, exact: true })
        .click();
      const entry = home.getByLabel('模块办理入口');
      await entry.getByLabel('模块账套').selectOption(id);
      await entry.getByRole('button', { name: label, exact: true }).click();
      if (label === '业务单据')
        await expect(page.getByLabel('当前账套', { exact: true })).toHaveValue(id);
      if (label === '批量复核')
        await expect(page.getByText(/当前仅复核链接指定的账套/)).toBeVisible();
      if (moduleName === '固定资产')
        await expect(page.getByRole('button', { name: '资产与期末草稿' })).toHaveAttribute(
          'aria-pressed',
          'true',
        );
      if (moduleName === '财务报表')
        await expect(page.getByRole('region', { name: '正式月结与报表发布' })).toBeVisible();
      await expect.poll(() => new URL(page.url()).searchParams.get('book')).toBe(id);
      expect(new URL(page.url()).searchParams.get('period')).toBe('2026-10');
    });
}
