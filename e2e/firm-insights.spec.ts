import { expect, test } from '@playwright/test';

for (const viewport of [
  { width: 1366, height: 900 },
  { width: 390, height: 844 },
]) {
  test(`firm insights overview is readable and traceable ${viewport.width}`, async ({ page }) => {
    await page.setViewportSize(viewport);
    if (viewport.width > 640) {
      await page.goto('/workspace/accounting');
      await page.getByRole('button', { name: '经营驾驶舱' }).click();
      await expect(page).toHaveURL(/\/workspace\/insights/);
    } else {
      await page.goto('/workspace/insights');
    }
    await expect(page.getByRole('heading', { name: '集团经营驾驶舱', exact: true })).toBeVisible();
    if (viewport.width > 640)
      await expect(page.getByRole('button', { name: /经营驾驶舱/ }).first()).toBeVisible();
    const main = page.locator('main[aria-label="集团经营驾驶舱"]');
    await expect(main.getByText('集团本月总收入', { exact: true })).toBeVisible();
    await expect(main.getByText('资金与结账进度', { exact: true })).toBeVisible();
    await expect(main.getByText('月结阶段', { exact: true })).toBeVisible();
    await expect(main.getByText('近 6 个月经营走势', { exact: true })).toBeVisible();
    await main.getByRole('button', { name: '财务收支', exact: true }).click();
    await expect(main.getByRole('button', { name: '财务收支', exact: true })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    await page.screenshot({
      path: `tmp_test/firm-insights-finance-${viewport.width}.png`,
      fullPage: false,
    });
    await main.getByRole('button', { name: '月结进度', exact: true }).click();
    await expect(main.getByRole('heading', { name: '风险与卡点', exact: true })).toBeVisible();
    await expect(main.getByRole('heading', { name: '人员负荷', exact: true })).toBeVisible();
    await main.locator('.firm-insights-footnote > summary').click();
    await expect(main.locator('.firm-insights-footnote')).toContainText('只读');
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1)).toBe(true);
    await page.screenshot({ path: `tmp_test/firm-insights-${viewport.width}.png`, fullPage: true });
  });
}

test('firm insights phase two and three views are reachable 1366', async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 900 });
  await page.goto('/workspace/insights');
  const main = page.locator('main[aria-label="集团经营驾驶舱"]');
  await expect(main.getByRole('heading', { name: '集团经营驾驶舱', exact: true })).toBeVisible();

  await main.getByRole('button', { name: '子公司画像', exact: true }).click();
  await expect(main.locator('section[aria-label*="财务画像"] h2')).toBeVisible();
  await expect(main.getByText('资产负债结构', { exact: true })).toBeVisible();
  await expect(main.getByText('账龄', { exact: true })).toBeVisible();
  await page.screenshot({ path: 'tmp_test/firm-insights-company-1366.png', fullPage: true });

  await main.getByRole('button', { name: '横向对比表', exact: true }).click();
  await expect(main.getByRole('heading', { name: '企业对比', exact: true })).toBeVisible();
  await expect(main.getByRole('button', { name: '导出 CSV' })).toBeEnabled();
  await expect(main.locator('.firm-insights-compare tbody tr').first()).toBeVisible();
  const download = page.waitForEvent('download');
  await main.getByRole('button', { name: '导出 CSV' }).click();
  expect((await download).suggestedFilename()).toMatch(/firm-comparison-\d{4}-\d{2}\.csv/);
  await page.screenshot({ path: 'tmp_test/firm-insights-compare-1366.png', fullPage: true });

  await main.getByRole('button', { name: '月结时间线', exact: true }).click();
  await expect(main.getByRole('heading', { name: '交付时间线', exact: true })).toBeVisible();
  await expect(main.locator('.firm-insights-gantt-row').first()).toBeVisible();
  await page.screenshot({ path: 'tmp_test/firm-insights-timeline-1366.png', fullPage: true });
});

test('firm insights phase two and three views are readable 390', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/workspace/insights');
  const main = page.locator('main[aria-label="集团经营驾驶舱"]');
  await main.getByRole('button', { name: '子公司画像', exact: true }).click();
  await expect(main.getByText('资产负债结构', { exact: true })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1)).toBe(true);
  await page.screenshot({ path: 'tmp_test/firm-insights-company-390.png', fullPage: true });
  await main.getByRole('button', { name: '横向对比表', exact: true }).click();
  await expect(main.getByRole('heading', { name: '企业对比', exact: true })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1)).toBe(true);
  await main.getByRole('button', { name: '月结时间线', exact: true }).click();
  await expect(main.locator('.firm-insights-gantt-row').first()).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1)).toBe(true);
});
