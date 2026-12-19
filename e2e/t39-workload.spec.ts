import { expect, test } from '@playwright/test';
import { pinPersona } from './n04-tax-fixtures';

for (const width of [1366, 390]) {
  test('管理层按单位查阅五岗工作量并核对人工成本依据 ' + width, async ({ page }) => {
    await page.setViewportSize({ width, height: 850 });
    await pinPersona(page, 'accountant');
    const requests: string[] = [];
    page.on('request', (request) => {
      if (request.url().includes('/api/efficiency/workload?')) requests.push(request.url());
    });
    await page.goto('/workspace/insights?period=2026-10');
    const trigger = page.getByText('五岗工作量、自动化效率与人工成本', { exact: true });
    await expect(trigger).toBeVisible();
    expect(requests).toHaveLength(0);
    const response = page.waitForResponse(
      (res) => res.url().includes('/api/efficiency/workload?') && res.ok(),
    );
    await trigger.click();
    const { items } = await (await response).json();
    const panel = page.getByRole('region', { name: '五岗工作量' });
    await expect(panel).toBeVisible();
    expect(items.length).toBeGreaterThan(0);
    const company = items[0];
    await page.getByLabel('筛选单位', { exact: true }).selectOption(company.company_id);
    await expect
      .poll(() =>
        requests.some((url) => new URL(url).searchParams.get('company_id') === company.company_id),
      )
      .toBe(true);
    await expect(panel.getByRole('article')).toHaveCount(1);
    await expect(
      panel.getByRole('heading', { name: company.company_name, exact: true }),
    ).toBeVisible();
    for (const label of [
      '核算会计',
      '出纳',
      '税务会计',
      '财务主管',
      '档案员',
      '自动处理率',
      '首次通过率',
      '人工修改率',
    ]) {
      await expect(panel.getByText(label, { exact: true })).toBeVisible();
    }
    await panel.getByLabel('时薪（元/小时）').fill('60');
    await expect(panel.locator('output')).toHaveText(
      company.credited_seconds ? '缺费率依据' : '未采集工时',
    );
    await panel.getByLabel('费率来源').fill('合成工时试算依据');
    await expect(panel.locator('output')).toHaveText(
      company.credited_seconds
        ? '¥' + (Math.round((company.credited_seconds * 6000) / 3600) / 100).toFixed(2)
        : '未采集工时',
    );
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1),
    ).toBeTruthy();
    await page.screenshot({ path: 'tmp_test/t39-workload-' + width + '.png' });
  });
}
