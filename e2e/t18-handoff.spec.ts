import { test, expect } from '@playwright/test';
import { checked } from './formal-books-fixtures';
import { pinPersona } from './n04-tax-fixtures';
import { monthlyFixture } from './formal-fixtures';

for (const width of [1366, 390]) {
  test(width + ' 集团 OA 线下资料交接与个人签收分开', async ({ page, request }) => {
    test.setTimeout(120000);
    const f = await monthlyFixture(request);
    await page.setViewportSize({ width, height: 844 });
    const url =
      '/workspace/documents?' +
      new URLSearchParams({
        book: f.book.id,
        company: f.company.id,
        period: f.book.period,
        desk: 'tplus',
        ledger_tab: 'tplus',
      });
    const panel = page.getByRole('region', { name: '对外资料交接', exact: true });
    async function open(role: string) {
      await pinPersona(page, role);
      await page.goto(url);
      await page.locator('.tp select').first().selectOption(f.book.id, { timeout: 18000 });
      await page
        .getByRole('button', { name: '对外资料交接', exact: true })
        .click({ timeout: 15000 });
    }
    async function submit(action: string) {
      const done = page.waitForResponse(
        (r) => r.url().endsWith('/delivery/external-transfer') && r.request().method() === 'POST',
      );
      await panel.getByRole('button', { name: action, exact: true }).click();
      return checked(await done, 200);
    }
    await open('reviewer');
    await panel.getByLabel('交接渠道').fill('集团 OA');
    await panel.getByLabel('接收单位').fill('集团资料处');
    await panel.getByLabel('业务编号').fill('OA-202610');
    await panel.getByLabel('办理说明').fill('集团文件归档');
    expect((await submit('完成归档并授权交接')).stage).toBe('archive');
    await open('accountant');
    const file = page.waitForEvent('download');
    await panel.getByRole('button', { name: '下载已授权报表' }).click();
    expect((await file).suggestedFilename()).toMatch(/xlsx$/);
    await panel.getByLabel('办理说明').fill('对方状态待核实');
    expect((await submit('登记结果待核实')).stage).toBe('unknown');
    await expect(panel.getByRole('button', { name: '下载已授权报表' })).toHaveCount(0);
    for (const stage of ['交接', '回执']) {
      await panel.getByLabel('外部流水号').fill('OA-' + stage);
      await panel.getByLabel(stage + '时间').fill('2025-11-04T14:30');
      await panel
        .getByLabel('凭据原件')
        .setInputFiles({
          name: 'sample.csv',
          mimeType: 'text/csv',
          buffer: Buffer.from('编号,状态\nOA-202610,' + stage),
        });
      await panel.getByLabel('办理说明').fill('已核实原始依据');
      expect((await submit(stage === '交接' ? '登记交接' : '登记外部回执')).complete).toBe(false);
    }
    await open('reviewer');
    await panel.getByLabel('原件核对意见').fill('核实接收单位与编号');
    const result = await submit('确认回执已核实');
    expect(result.complete).toBe(true);
    await expect(panel.getByRole('heading', { name: /外部回执已核实.*已办结/ })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
      width + 1,
    );
    await page.screenshot({ path: 'tmp_test/t18-transfer-' + width + '.png' });
  });
}
