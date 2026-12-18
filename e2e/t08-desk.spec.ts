import { expect, test } from '@playwright/test';
import { formalFixture } from './formal-books-fixtures';
import { setClosing } from './t08-profile';

for (const width of [1366, 390]) {
  test('T08 期间办理方与过期回执 ' + width, async ({ page, request }) => {
    test.setTimeout(120000);
    const f = await formalFixture(request, true, '期末核对');
    await page.setViewportSize({ width, height: width === 390 ? 844 : 768 });
    await page.goto(
      '/workspace/formal-books?book=' +
        f.book.id +
        '&company=' +
        f.company.id +
        '&period=' +
        f.book.period,
    );
    await page.getByText('往来与期末办理（账龄、资产及计提草稿）', { exact: true }).click();
    const panel = page.getByRole('region', { name: '往来与期末办理', exact: true });
    await panel.getByRole('button', { name: '资产与期末草稿', exact: true }).click();
    await expect(panel).toContainText('待核定结转方式');
    await expect(panel.getByText('生成期末结转草稿')).toHaveCount(0);
    await setClosing(request, f, 0, 'tplus_voucher');
    await panel.getByText('重新读取办理结果').click();
    const external = panel.getByRole('region', { name: '外部结转核对' });
    await external.getByText('查看结转依据与回执').click();
    await expect(panel.getByText('生成期末结转草稿')).toHaveCount(0);
    await external.getByLabel('外部编号').fill('记-0038');
    await external.getByLabel('金额（元）').fill('23.90');
    await setClosing(request, f, 1, 'hybrid');
    await external.getByRole('button', { name: '登记外部证据', exact: true }).click();
    await expect(external).toContainText('已变化');
    await panel.getByText('重新读取办理结果').click();
    await expect(external).toContainText('混合核对');
    await external.locator('details:not([open]) summary').first().click();
    await expect(external.getByLabel('外部编号')).toHaveValue('');
    await external.getByLabel('外部编号').fill('记-0039');
    await external.getByLabel('金额（元）').fill('23.90');
    await external.getByRole('button', { name: '登记外部证据', exact: true }).click();
    await expect(external).toContainText('待核实过账');
    await expect(external.getByRole('table')).toContainText('记-0039');
    await expect(external.getByRole('table')).not.toContainText('记-0038');
    if (width === 390) await expect(external.locator('thead')).toBeHidden();
    await expect(external.getByText('¥23.90', { exact: true })).toBeVisible();
    await external.evaluate((e) => e.scrollIntoView({ block: 'start' }));
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(
      true,
    );
    await page.screenshot({ path: 'tmp_test/t08-' + width + '.png' });
  });
}
