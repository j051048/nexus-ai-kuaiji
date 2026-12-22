import { test, expect } from '@playwright/test';
import { pinPersona } from './n04-tax-fixtures';
import { openNavigation } from './ui-navigation';
import { seedBookId } from './seed-book';

for (const width of [1366, 390]) {
  test('工作岗位与演示账号分开，切换不变更登录身份 ' + width, async ({ page }) => {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 768 });
    await pinPersona(page, 'accountant');
    await page.goto('/');
    await openNavigation(page);
    const role = page.getByLabel('工作岗位', { exact: true });
    await expect(role).toBeVisible();
    await expect(role.locator('option')).toHaveText([
      '出纳',
      '核算会计',
      '税务会计',
      '财务主管',
      '档案员',
    ]);
    const account = page.getByLabel('切换验证身份');
    await expect(account).toHaveValue('accountant');
    await expect(account.locator('option:checked')).toHaveText('张丽敏');
    await role.selectOption('cashier');
    await expect(page.getByRole('heading', { name: '出纳工作台', exact: true })).toBeVisible();
    await openNavigation(page);
    await expect(role).toHaveValue('cashier');
    await expect(account).toHaveValue('accountant');
    await role.scrollIntoViewIfNeeded();
    await expect(role).toBeInViewport();
    await page.screenshot({ path: test.info().outputPath('t103-role-' + width + '.png') });
  });
  test('切换账套保留总账明细账且清除上一单位的选择 ' + width, async ({ page, request }) => {
    const id = await seedBookId(request);
    await page.setViewportSize({ width, height: width === 390 ? 844 : 768 });
    await pinPersona(page, 'accountant');
    await page.goto('/workspace/formal-books?desk=detail&book=' + id);
    await openNavigation(page);
    const picker = page.getByLabel('选择单位、账套和月份', { exact: true });
    await expect(picker).toHaveValue(id);
    const other = await picker
      .locator('option')
      .evaluateAll(
        (opts, id) => opts.map((o) => (o as HTMLOptionElement).value).find((v) => v && v !== id),
        id,
      );
    expect(other).toBeTruthy();
    await picker.selectOption(other!);
    await expect(page).toHaveURL(/formal-books.*desk=detail/);
    const query = new URL(page.url()).searchParams;
    expect(query.get('book')).toBe(other);
    expect(query.get('company')).toBeTruthy();
    expect(query.get('period')).toMatch(/^20\d\d-\d\d$/);
    await expect(
      page.getByLabel('账簿类型').getByRole('button', { name: '科目明细账', exact: true }),
    ).toHaveAttribute('aria-pressed', 'true');
  });
}

test('由旧导入链接换账套仍在资料导入且不继承旧单据', async ({ page, request }) => {
  const id = await seedBookId(request);
  await pinPersona(page, 'accountant');
  await page.goto('/workspace/workbench?desk=import&book=' + id + '&document=previous');
  const picker = page.getByLabel('选择单位、账套和月份', { exact: true });
  await expect(picker).toHaveValue(id);
  const other = await picker
    .locator('option')
    .evaluateAll(
      (opts, id) => opts.map((o) => (o as HTMLOptionElement).value).find((v) => v && v !== id),
      id,
    );
  expect(other).toBeTruthy();
  await picker.selectOption(other!);
  await expect(page).toHaveURL(new RegExp('book=' + other));
  expect(new URL(page.url()).searchParams.get('desk')).toBe('import');
  expect(page.url()).not.toContain('previous');
  await expect(page.getByLabel('办理账套', { exact: true })).toHaveValue(other!);
});
