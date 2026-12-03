import { expect, test } from '@playwright/test';
import { choosePersona } from './ui-navigation';

test.setTimeout(90_000);

test('UX02/UX05 角色入口、助手范围与桌面手机截图', async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto('/', { waitUntil: 'domcontentloaded' });
  await choosePersona(page, 'accountant');
  const nav = page.getByRole('navigation', { name: '主导航' });
  const primary = nav.locator(':scope > button');
  await expect(primary.first()).toBeVisible();
  expect(await primary.count()).toBeLessThanOrEqual(6);
  await expect(nav.getByRole('button', { name: '批量复核', exact: true })).toBeHidden();
  await nav
    .locator('summary')
    .filter({ hasText: /^总账与凭证快捷入口$/ })
    .click();
  await expect(nav.getByRole('button', { name: '批量复核', exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: '打开智能财税副驾', exact: true })).toBeVisible();
  await page.screenshot({ path: testInfo.outputPath('accounting-desktop.png'), fullPage: true });

  await page.setViewportSize({ width: 375, height: 812 });
  await page.screenshot({ path: testInfo.outputPath('accounting-mobile.png'), fullPage: true });
  const body = await page
    .locator('body')
    .evaluate((node) => node.scrollWidth <= node.clientWidth + 1);
  expect(body).toBe(true);

  await choosePersona(page, 'employee');
  await expect(page.getByRole('navigation', { name: '子公司财税服务' })).toBeVisible();
  await expect(page.getByRole('button', { name: '我要报销', exact: true })).toBeVisible();
  await page.screenshot({ path: testInfo.outputPath('client-mobile.png'), fullPage: true });
});
