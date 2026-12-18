import { test, expect } from '@playwright/test';
import { pinPersona } from './n04-tax-fixtures';
for (const [persona, role, action] of [
  ['desk-author', '核算会计', '处理单据'],
  ['desk-cash', '出纳', '核对收付款'],
  ['reviewer', '财务主管', '核对待审单据'],
  ['desk-tax', '税务会计', '核对税费'],
  ['desk-archive', '档案员', '查验归档依据'],
]) {
  test('本地受限身份从根路径进入 ' + role, async ({ page }) => {
    await pinPersona(page, persona);
    await page.goto('/');
    const main = page.getByRole('main', { name: '我的工作' });
    await expect(main.locator('.rw-kicker')).toContainText(role);
    await expect(page.locator('.account-identity-role')).toHaveText(role);
    await expect(main.getByRole('button', { name: '管理层', exact: true })).toHaveCount(0);
    const button = main.locator('button.desk-primary');
    await expect(button).toHaveText(action);
    for (const width of [1440, 1093, 360]) {
      await page.setViewportSize({
        width,
        height: width === 360 ? 800 : width === 1093 ? 614 : 900,
      });
      expect(
        await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1),
      ).toBeTruthy();
      await expect(button).toBeInViewport();
      await page.screenshot({ path: 'tmp_test/t24-' + persona + '-' + width + '.png' });
    }
    await button.click();
    await expect(page).toHaveURL(/workspace\/documents/);
    await expect(page.locator('.dw-tabs')).toBeVisible();
  });
}
test('用旧名搜索只出现一个新入口', async ({ page }) => {
  await page.goto('/');
  await expect(page.getByRole('main', { name: '我的工作' })).toBeVisible();
  await page.keyboard.press('Control+k');
  const dialog = page.getByRole('dialog');
  await dialog.getByLabel('查找企业或工作入口').fill('经营驾驶舱');
  const hit = dialog.getByRole('button', { name: /数据看板/ });
  await expect(hit).toHaveCount(1);
  await hit.click();
  await expect(page.getByRole('heading', { name: '数据看板', exact: true })).toBeVisible();
});

for (const width of [1366, 390])
  test('主管仅查看授权账套进度 ' + width, async ({ page }) => {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 768 });
    await pinPersona(page, 'reviewer');
    const group: string[] = [];
    page.on('request', (req) => {
      if (new URL(req.url()).pathname.startsWith('/api/firm/observability/insights'))
        group.push(req.url());
    });
    await page.goto('/');
    await page.getByRole('main', { name: '我的工作' }).waitFor();
    await page.keyboard.press('Control+k');
    const dialog = page.getByRole('dialog');
    await dialog.getByLabel('查找企业或工作入口').fill('数据看板');
    await dialog.getByRole('button', { name: /数据看板/ }).click();
    await expect(page.getByText('仅显示有审核权限的账套')).toBeVisible();
    await expect(page.locator('.fb-sheet tbody tr').first()).toBeVisible();
    await expect(page.getByText('财务汇总', { exact: true })).toHaveCount(0);
    expect(group).toEqual([]);
    await page.screenshot({ path: 'tmp_test/t24-review-progress-' + width + '.png' });
  });
