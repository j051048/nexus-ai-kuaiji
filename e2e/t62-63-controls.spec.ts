import { expect, test } from '@playwright/test';
import { pinPersona } from './n04-tax-fixtures';
import { freshInspectionBook, seedBookId } from './seed-book';

for (const width of [1366, 390]) {
  test('T62 主管从自动化指标查看启用范围 ' + width, async ({ page, request }, info) => {
    await page.setViewportSize({ width, height: 844 });
    await pinPersona(page, 'accountant');
    await page.goto('/workspace/documents');
    await page
      .getByRole('navigation', { name: '台账分区' })
      .getByRole('button', { name: '自动化指标', exact: true })
      .click({ timeout: 20000 });
    await page.locator('.ep-book-select select').selectOption(await seedBookId(request));
    const controls = page.getByRole('region', { name: '自动草稿核对' });
    await expect(controls).toContainText('收入确认单');
    await expect(controls).toContainText('计提摊销单');
    await expect(controls).toContainText('待对照');
    await expect(controls.getByRole('button', { name: /批准启用/ })).toHaveCount(0);
    await controls.scrollIntoViewIfNeeded();
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth - innerWidth),
    ).toBeLessThanOrEqual(1);
    await page.screenshot({ path: info.outputPath('review.png') });
  });
  test('T63 自动巡检与复查 ' + width, async ({ page, request }, info) => {
    const bookId = await freshInspectionBook(request, '基础巡检');
    await page.setViewportSize({ width, height: 844 });
    await pinPersona(page, 'accountant');
    await page.goto('/workspace/workbench');
    await page
      .getByRole('main', { name: '我的工作' })
      .getByRole('button', { name: '异常池', exact: true })
      .click({ timeout: 20000 });
    await page.locator('.ep-book-select select').selectOption(bookId);
    const inspections = page.getByRole('region', { name: '账套巡检' });
    await expect(inspections).toContainText('重复发票');
    await inspections.getByRole('button', { name: '立即复查', exact: true }).click();
    await expect(inspections).toContainText('复查完成');
    await expect(inspections.locator('[data-inspection]')).toHaveCount(5);
    await inspections.scrollIntoViewIfNeeded();
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth - innerWidth),
    ).toBeLessThanOrEqual(1);
    await page.screenshot({ path: info.outputPath('inspections.png') });
  });
}
