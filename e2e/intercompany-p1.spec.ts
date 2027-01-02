import { expect, test } from '@playwright/test';

for (const width of [1366, 390]) {
  test('集团逐笔核对和总部分摊试算 ' + width, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    await page.goto('/workspace/insights');
    const main = page.locator('main[aria-label="数据看板"]');
    await main.getByRole('button', { name: '财务汇总', exact: true }).click();
    await main
      .locator('summary')
      .filter({ hasText: /^查看集团报表依据、内部往来和人员待办$/ })
      .click();
    await main
      .locator('summary')
      .filter({ hasText: /^内部往来核对与集团合并试算底稿/ })
      .click();
    await expect(main.getByRole('heading', { name: '按业务编号核对' })).toBeVisible();
    const form = main.getByRole('form', { name: '总部费用分摊试算' });
    await form.getByLabel('费用所属单位').selectOption({ index: 1 });
    await form.getByLabel('待分摊金额（元）').fill('1.01');
    const weights = form.getByLabel(/分摊权重：/);
    await weights.nth(0).fill('1');
    await weights.nth(1).fill('2');
    const submit = form.getByRole('button', { name: '试算分摊' });
    await submit.click();
    await expect(form.getByRole('status')).toContainText('尾差 1 分');
    await expect(form.getByRole('status')).toContainText('0.34');
    await expect(form.getByRole('status')).toContainText('0.67');
    expect(await form.evaluate((el) => el.getBoundingClientRect().right)).toBeLessThanOrEqual(
      width + 1,
    );
    await form.screenshot({ path: 'tmp_test/p1ic/allocation-' + width + '.png' });
    await form.getByRole('button', { name: '核对分摊单' }).click();
    await expect(form.getByRole('region', { name: '跨单位分摊确认' })).toContainText('已独立确认');
    await expect(form.getByRole('button', { name: '发起分摊确认' })).toBeDisabled();
    await weights.nth(0).fill('2');
    await expect(form.getByRole('status')).toHaveCount(0);
    await form.getByLabel('待分摊金额（元）').fill('1.009');
    await expect(submit).toBeDisabled();
  });
}
