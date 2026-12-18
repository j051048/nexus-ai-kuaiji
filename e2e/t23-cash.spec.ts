import { test, expect } from '@playwright/test';
import { formalFixture, checked } from './formal-books-fixtures';
import { pinPersona } from './n04-tax-fixtures';

for (const width of [1366, 390]) {
  test(width + ' 现金流量逐分分配和独立复核', async ({ request, page }) => {
    test.setTimeout(120000);
    const f = await formalFixture(request, false, '现金流量分配');
    await page.setViewportSize({ width, height: 844 });
    const url =
      '/workspace/formal-books?' +
      new URLSearchParams({
        book: f.book.id,
        company: f.company.id,
        period: f.book.period,
        desk: 'cash',
      });
    await pinPersona(page, 'accountant');
    await page.goto(url);
    const section = page.getByRole('region', { name: '现金流量分配' });
    await expect(section.getByText(f.tag, { exact: false }).first()).toBeVisible({
      timeout: 20000,
    });
    const first = section.getByRole('textbox', { name: /行经营活动/ });
    await first.fill('99.99');
    const submit = section.getByRole('button', { name: '提交分配，交他人复核' });
    await section.getByLabel('分配依据').fill('按原始合同区分投资款');
    await expect(submit).toBeDisabled();
    await section.getByRole('textbox', { name: /行投资活动/ }).fill('0.01');
    await expect(submit).toBeEnabled();
    const pending = page.waitForResponse(
      (r) => r.url().includes('cash-allocation') && r.request().method() === 'POST',
    );
    await submit.click();
    const body = await checked(await pending, 200);
    expect(body.rows[0].stage).toBe('pending');
    await expect(section.getByRole('button', { name: '确认复核通过' })).toHaveCount(0);
    await pinPersona(page, 'reviewer');
    await page.goto(url);
    const verify = section.getByRole('button', { name: '确认复核通过' });
    await section.getByLabel('复核意见').fill('原始凭据和金额均相符');
    const review = page.waitForResponse(
      (r) => r.url().includes('cash-allocation') && r.request().method() === 'POST',
    );
    await verify.click();
    expect((await checked(await review, 200)).rows[0].stage).toBe('reviewed');
    await expect(section.getByText('已复核', { exact: true })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
      width + 1,
    );
    await page.screenshot({ path: 'tmp_test/t23-cash-' + width + '.png' });
  });
}
