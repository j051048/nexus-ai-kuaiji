import { expect, test } from '@playwright/test';

test('账套详情返回时点击数据看板，旧账套不会覆盖导航', async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 900 });
  await page.addInitScript(() => {
    // Hold the real result until the menu click, without changing any API data.
    const release = new Promise<void>((resolve) =>
      window.addEventListener('release-book', () => resolve(), { once: true }),
    );
    const read = Response.prototype.json;
    Response.prototype.json = async function () {
      const value = await read.call(this);
      if (this.url.includes('/api/books/') && this.url.includes('summaries=true')) {
        document.documentElement.dataset.pendingBook = '1';
        await release;
      }
      return value;
    };
  });
  await page.goto('/workspace/accounting');
  await page.waitForFunction(() => document.documentElement.dataset.pendingBook === '1');
  const menu = page.getByRole('button', { name: '数据看板' });
  await expect(menu).toBeVisible();
  await expect(menu).toBeEnabled();
  await menu.evaluate((button: HTMLButtonElement) => {
    button.click();
    window.dispatchEvent(new Event('release-book'));
  });
  await expect(page.getByRole('heading', { name: '数据看板', exact: true })).toBeVisible();
  await expect(page).toHaveURL(/\/workspace\/insights/);
});

for (const viewport of [
  { width: 1366, height: 900 },
  { width: 390, height: 844 },
]) {
  test(`firm insights overview is readable and traceable ${viewport.width}`, async ({ page }) => {
    await page.setViewportSize(viewport);
    if (viewport.width > 640) {
      await page.goto('/workspace/accounting');
      await page.getByRole('button', { name: '数据看板' }).click();
      await expect(page).toHaveURL(/\/workspace\/insights/);
    } else {
      await page.goto('/workspace/insights');
    }
    await expect(page.getByRole('heading', { name: '数据看板', exact: true })).toBeVisible();
    if (viewport.width > 640)
      await expect(page.getByRole('button', { name: /数据看板/ }).first()).toBeVisible();
    const main = page.locator('main[aria-label="数据看板"]');
    await expect(main.getByLabel('结账进度清单')).toBeVisible();
    const counts = main.locator('.fb-metrics button');
    await expect(counts).toHaveCount(4);
    await expect(counts.last()).toContainText(/报表已复核.*\d+ \/ \d+/);
    await expect(main.locator('.fb-sheet tbody tr').first()).toBeVisible();
    await main.getByRole('button', { name: '财务汇总', exact: true }).click();
    await expect(main.getByRole('button', { name: '财务汇总', exact: true })).toHaveAttribute(
      'aria-current',
      'page',
    );
    await expect(main.getByLabel('财务汇总清单')).toContainText('已纳入');
    await page.screenshot({
      path: `tmp_test/firm-insights-finance-${viewport.width}.png`,
      fullPage: false,
    });
    await main.getByRole('button', { name: '结账进度', exact: true }).click();
    await main
      .locator('.fb-advanced > summary')
      .filter({ hasText: /^查看集团报表依据、内部往来和人员待办$/ })
      .click();
    await expect(main.getByRole('heading', { name: '待处理事项', exact: true })).toBeVisible();
    await expect(main.getByRole('heading', { name: '人员负荷', exact: true })).toBeVisible();
    await main.locator('.firm-insights-footnote > summary').click();
    await expect(main.locator('.firm-insights-footnote')).toContainText('仅供查看');
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1),
    ).toBe(true);
    await page.screenshot({ path: `tmp_test/firm-insights-${viewport.width}.png`, fullPage: true });
  });
}

test('firm insights phase two and three views are reachable 1366', async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 900 });
  await page.goto('/workspace/insights');
  const main = page.locator('main[aria-label="数据看板"]');
  await expect(main.getByRole('heading', { name: '数据看板', exact: true })).toBeVisible();

  await main.getByRole('button', { name: '单位明细', exact: true }).click();
  await expect(main.locator('section[aria-label*="财务情况"] h2')).toBeVisible();
  await expect(main.getByText('资产负债结构', { exact: true })).toBeVisible();
  await expect(main.getByText('账龄', { exact: true })).toBeVisible();
  await page.screenshot({ path: 'tmp_test/firm-insights-company-1366.png', fullPage: true });

  await main.getByRole('button', { name: '单位对比', exact: true }).click();
  await expect(main.getByRole('heading', { name: '企业对比', exact: true })).toBeVisible();
  await expect(main.getByRole('button', { name: '导出 CSV' })).toBeEnabled();
  await expect(main.locator('.firm-insights-compare tbody tr').first()).toBeVisible();
  const download = page.waitForEvent('download');
  await main.getByRole('button', { name: '导出 CSV' }).click();
  expect((await download).suggestedFilename()).toMatch(/firm-comparison-\d{4}-\d{2}\.csv/);
  await page.screenshot({ path: 'tmp_test/firm-insights-compare-1366.png', fullPage: true });

  await main.getByRole('button', { name: '结账记录', exact: true }).click();
  await expect(main.getByRole('heading', { name: '交付时间线', exact: true })).toBeVisible();
  await expect(main.locator('.firm-insights-gantt-row').first()).toBeVisible();
  await page.screenshot({ path: 'tmp_test/firm-insights-timeline-1366.png', fullPage: true });
});

test('firm insights phase two and three views are readable 390', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/workspace/insights');
  const main = page.locator('main[aria-label="数据看板"]');
  await main.getByRole('button', { name: '单位明细', exact: true }).click();
  await expect(main.getByText('资产负债结构', { exact: true })).toBeVisible();
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1),
  ).toBe(true);
  await page.screenshot({ path: 'tmp_test/firm-insights-company-390.png', fullPage: true });
  await main.getByRole('button', { name: '单位对比', exact: true }).click();
  await expect(main.getByRole('heading', { name: '企业对比', exact: true })).toBeVisible();
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1),
  ).toBe(true);
  await main.getByRole('button', { name: '结账记录', exact: true }).click();
  await expect(main.locator('.firm-insights-gantt-row').first()).toBeVisible();
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1),
  ).toBe(true);
});
