import { test, expect } from '@playwright/test';

for (const width of [1440, 390]) {
  test(`T32 ${width} 从开通缺口定位到相应账套，按人试算不改变授权`, async ({ page, request }) => {
    const auth = await request.get('/api/session?persona=accountant');
    const headers = { Authorization: 'Bearer ' + (await auth.json()).token };
    const name = '分工试算 ' + crypto.randomUUID().slice(0, 8);
    const created = await request.post('/api/books', {
      headers,
      data: { name, period: '2026-10' },
    });
    expect(created.status()).toBe(201);
    const book = await created.json();
    const path = '/api/books/' + book.id;
    expect((await request.get('/api/session?persona=reviewer')).ok()).toBeTruthy();
    expect(
      (
        await request.put(path + '/members/local-reviewer', { headers, data: { role: 'viewer' } })
      ).ok(),
    ).toBeTruthy();
    const grant = await request.put(path + '/duty-roles/local-reviewer', {
      headers,
      data: { role: 'archive_manager', reason: '试点合成资料档案分工' },
    });
    expect(grant.ok(), await grant.text()).toBeTruthy();
    await page.setViewportSize({ width, height: width === 390 ? 844 : 950 });
    await page.goto('/admin');
    const region = page.getByRole('region', { name: '本月开通检查' });
    await region.getByLabel('检查期间').fill('2026-10');
    await expect(region.getByRole('button', { name: '查看岗位分工' })).toBeEnabled();
    await region.getByRole('button', { name: '查看岗位分工' }).click();
    const panel = page.getByRole('region', { name: '各单位岗位分工' });
    await expect(panel.getByLabel('检查期间')).toHaveValue('2026-10');
    await expect(panel.getByText('财务主管', { exact: true }).first()).toBeVisible();
    await expect(panel.getByText('档案管理', { exact: true }).first()).toBeVisible();
    await expect(panel.getByRole('button', { name: '检查分工' }).first()).toBeVisible();
    await panel.getByLabel('筛选单位').fill('没有这个单位');
    await expect(panel.getByText('未找到符合条件的单位。')).toBeVisible();
    await panel.getByLabel('筛选单位').clear();
    await expect(panel.getByLabel('请假人员')).toHaveValue('');
    await panel.getByLabel('筛选单位').fill(name);
    const member = panel.getByLabel('分管人员');
    await member.selectOption('local-reviewer');
    await expect(panel.getByRole('row').filter({ hasText: name })).toHaveCount(1);
    await panel.getByLabel('请假人员').selectOption('local-reviewer');
    await expect(panel.getByRole('status')).toContainText('请假试算');
    await expect(panel.locator('td[data-label="档案管理"]')).toContainText('缺岗');
    await panel.getByLabel('请假人员').selectOption('');
    await expect(panel.locator('td[data-label="档案管理"]')).toContainText('账套查看');
    await expect
      .poll(() => page.evaluate(() => document.documentElement.scrollWidth))
      .toBeLessThanOrEqual(width);
    await page.screenshot({ path: `tmp_test/t32-${width}.png`, fullPage: true });
    await panel.getByRole('button', { name: '检查分工' }).first().click();
    await expect(page).toHaveURL(/tab=books.*period=2026-10/);
    await expect(page.getByLabel('分工账套')).toHaveValue(book.id);
    await expect(page.getByText(/独立复核后由获授权人员导出/)).toBeVisible();
    await expect(page.getByText(/复核审核并导出/)).toHaveCount(0);
    const voucher = page
      .locator('details')
      .filter({ has: page.locator('summary').filter({ hasText: '单据凭证岗位授权' }) })
      .last();
    await voucher.locator('summary').click();
    const person = voucher.getByLabel('选择凭证岗位成员');
    await expect(person).toBeEnabled();
    await expect(person).toHaveValue('');
    await expect(voucher.getByRole('button', { name: '授予岗位' })).toBeDisabled();
    await expect(voucher).toContainText(name);
    await expect(voucher).toContainText('2026-10');
    await expect
      .poll(() => page.evaluate(() => document.documentElement.scrollWidth))
      .toBeLessThanOrEqual(width);
  });
}
