import { test, expect } from '@playwright/test';
import { openNavigation } from './ui-navigation';
import { pinPersona } from './n04-tax-fixtures';
import { seedBookId } from './seed-book';
for (const width of [1366, 390, 1440, 360]) {
  test('正式导航与账套直达 ' + width, async ({ page, request }) => {
    await page.setViewportSize({
      width,
      height: width === 390 ? 844 : width === 360 ? 800 : width === 1440 ? 900 : 768,
    });
    test.setTimeout(75000);
    const book = await seedBookId(request);
    await pinPersona(page, 'accountant');
    await page.goto('/');
    await expect(page.getByRole('main', { name: '我的工作' })).toBeVisible();
    await openNavigation(page);
    const nav = page.getByRole('navigation', { name: '财务模块' });
    await expect(nav.getByRole('button')).toHaveCount(7);
    await nav.getByText('基础设置', { exact: true }).click();
    await page.getByLabel('基础设置菜单').getByText('会计科目', { exact: true }).click();
    if (!page.url().includes('/catalog'))
      await page.getByLabel('选择单位、账套和月份').selectOption(book);
    await expect(page).toHaveURL(/workspace\/catalog/);
    await expect(page).toHaveURL(new RegExp('book=' + book));
    await expect(page.getByLabel('核算设置栏目')).toBeVisible();
    await page.screenshot({ path: 'tmp_test/t19-tree-' + width + '.png' });
    await openNavigation(page);
    await page.getByLabel('基础设置菜单').getByText('辅助核算档案', { exact: true }).click();
    await expect(page).toHaveURL(/desk=aux/);
    await page.reload();
    await expect(page.getByLabel('核算设置栏目')).toBeVisible();
    await expect(page).toHaveURL(/desk=aux/);
    await openNavigation(page);
    await page
      .getByRole('navigation', { name: '常用功能' })
      .getByText('资料导入', { exact: true })
      .click();
    await expect(page.getByLabel('办理账套')).toHaveValue(book);
    await page.screenshot({ path: 'tmp_test/t19-import-' + width + '.png' });
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1),
    ).toBeTruthy();
  });
  test('数据看板正式入口 ' + width, async ({ page }) => {
    await page.setViewportSize({
      width,
      height: width === 390 ? 844 : width === 360 ? 800 : width === 1440 ? 900 : 768,
    });
    await page.goto('/workspace/insights');
    await expect(page.getByRole('heading', { name: '数据看板', exact: true })).toBeVisible();
    const main = page.locator('main[aria-label="数据看板"]');
    await expect(main.getByRole('button', { name: /未审核草稿/ })).toBeVisible();
    await page.screenshot({ path: 'tmp_test/t19-board-' + width + '.png' });
    await main.getByRole('button', { name: /未审核草稿/ }).focus();
    await page.keyboard.press('Enter');
    await main.getByRole('button', { name: '核对草稿' }).first().click();
    await expect(page).toHaveURL(/filter=pending/);
    await expect(page.getByRole('tab', { name: /凭证草稿/ })).toBeVisible();
    await page.getByRole('tab', { name: '已记账凭证' }).click();
    await expect(page.getByLabel('已记账凭证查询')).toContainText(/当前条件下暂无|借方合计/);
    await page.screenshot({ path: 'tmp_test/t22-vouchers-' + width + '.png' });
    const strip = page.locator('.desk-strip');
    await expect(strip.locator('.account-identity-role')).toBeVisible();
    await expect(strip.locator('.workspace-context-role:visible')).toHaveCount(0);
    await expect(page.locator('.book-focus-selector:not([open]) .book-focus-current:visible')).toHaveCount(0);
    if(width > 1000) {
      await expect(page.getByLabel('选择单位、账套和月份')).toBeVisible();
      await expect(strip.locator('.workspace-context-company:visible')).toHaveCount(0);
      await expect(strip.locator('.workspace-context-period:visible')).toHaveCount(0);
      expect(await strip.evaluate((e)=>e.getBoundingClientRect().height)).toBeGreaterThan(20);
      expect(await strip.evaluate((e)=>e.getBoundingClientRect().height)).toBeLessThan(55);
    } else {
      await expect(strip.locator('.workspace-context-company')).toBeVisible();
      await expect(strip.getByLabel('当前会计期间')).toBeVisible();
    }
    await expect(page.getByRole('button', { name: '生成记账建议', exact: true })).toHaveCount(0);
    expect(
      await page.locator('.vr-list').evaluate((el) => el.getBoundingClientRect().top + scrollY),
    ).toBeLessThan(width > 1000 ? 390 : 700);
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1),
    ).toBeTruthy();
    await expect(page.getByRole('button', { name: '返回数据看板' })).toBeVisible();
    await page.getByRole('button', { name: '返回数据看板' }).click();
    await expect(main.getByRole('button', { name: /未审核草稿/ })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    await expect(main.locator('tr.fb-selected')).toHaveCount(1);
    await main.getByRole('button', { name: '财务汇总', exact: true }).click();
    await expect(main.getByLabel('财务汇总清单')).toBeVisible();
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1),
    ).toBeTruthy();
  });
}
