import { test, expect } from '@playwright/test';
import { checked, identity } from './formal-books-fixtures';
import { seedBookId, selectSeedBook } from './seed-book';

test('标准台账：十二条真实授权单据，四档视口与键盘', async ({ page, request }, info) => {
  test.setTimeout(150000);
  const headers = await identity(request, 'accountant');
  const book = await seedBookId(request);
  for (let i = 1; i <= 12; i++)
    await checked(
      await request.post('/api/books/' + book + '/documents', {
        headers,
        data: {
          document_type: 'income_confirmation',
          document_date: '2026-10-15',
          summary: '车队收入确认 · ' + i,
          counterparty: '合成出租汽车有限公司第一分公司',
          lines: [{ summary: '营运收入', account_code: '6001', amount: '1256000.00' }],
        },
      }),
    );
  await page.goto('/workspace/documents');
  await selectSeedBook(page, book);
  const rows = page.locator('.dw-table tbody tr');
  await expect(rows.nth(11)).toBeVisible({ timeout: 15000 });
  for (const [width, height] of [
    [1366, 768],
    [1440, 900],
    [390, 844],
    [360, 800],
    [683, 768],
    [768, 1024],
  ]) {
    await page.setViewportSize({ width, height });
    await page.evaluate(() => document.fonts.ready);
    const data = await rows.evaluateAll((ns) => ns.map((n) => n.getBoundingClientRect().toJSON()));
    console.log(width, data[0].top, data.filter((n) => n.bottom <= height).length);
    await page.screenshot({ path: info.outputPath('ledger-' + width + '.png') });
    expect
      .soft(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth))
      .toBeLessThanOrEqual(1);
    // The business-document workbench now carries the task groups and filters
    // above the table; on narrow screens the real list begins below them.
    expect.soft(data[0].top).toBeLessThanOrEqual(width >= 1366 ? 460 : 900);
    if (width >= 1366)
      expect.soft(data.filter((n) => n.bottom <= height).length).toBeGreaterThanOrEqual(8);
    if (width < 400) {
      await rows.first().scrollIntoViewIfNeeded();
      await expect
        .soft(rows.first().getByRole('button', { name: '查看', exact: true }))
        .toBeInViewport({ ratio: 1 });
      expect
        .soft(
          (await rows.first().getByRole('button', { name: '查看', exact: true }).boundingBox())
            ?.height,
        )
        .toBeGreaterThanOrEqual(44);
    }
  }
  await expect.soft(page.locator('.workspace-context-bar')).toContainText('未锁期');
  await expect.soft(page.locator('.workspace-context-bar')).toContainText('智能在线');
  await page.setViewportSize({ width: 1366, height: 768 });
  await expect.soft(page.locator('.dw')).not.toContainText('部分实现');
  await expect.soft(page.locator('.dw-batch:visible')).toHaveCount(0);
  await expect.soft(page.locator('.dw')).not.toContainText('Demo 业务菜单');
  await expect.soft(page.getByLabel('当前会计期间', { exact: true })).toHaveValue('2026-10');
  await expect.soft(page.locator('.workspace-context-company')).toContainText('宁波澄光');
  await page.setViewportSize({ width: 1366, height: 768 });
  const first = rows.first().getByRole('button', { name: '查看', exact: true });
  await first.focus();
  await first.press('Enter');
  await expect(page.locator('.dw-detail')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.locator('.dw-detail')).toHaveCount(0);
  await expect(first).toBeFocused();
});
