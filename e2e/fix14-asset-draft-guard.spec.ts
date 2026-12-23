import { test, expect } from '@playwright/test';
import { pinPersona } from './n04-tax-fixtures';
import { formalFixture } from './formal-books-fixtures';

test('FIX14: 资产卡片填写未保存草稿后切换菜单须弹出确认，取消留在原页且草稿不丢，确认后才离开', async ({
  page,
  request,
}) => {
  test.setTimeout(90_000);
  const f = await formalFixture(request, true, 'FIX14草稿保护');
  const id = f.book.id;
  await pinPersona(page, 'accountant');
  await page.goto('/');
  const home = page.getByRole('main', { name: '我的工作' });
  await home.getByText('按流程办理', { exact: true }).click();
  await home
    .getByRole('navigation', { name: '财务模块' })
    .getByRole('button', { name: '固定资产', exact: true })
    .click();
  await home.getByLabel('模块账套').selectOption(id);
  await home.getByRole('button', { name: '资产卡片与折旧', exact: true }).click();

  const register = page
    .locator('details.period-register')
    .filter({ hasText: '购置验收与资产变动' });
  await expect(register).toBeVisible();
  if (!(await register.getAttribute('open'))) {
    await register.locator('summary').first().click();
  }

  const numInput = register.getByLabel('资产编号', { exact: true });
  const nameInput = register.getByLabel('卡片名称', { exact: true });
  await expect(numInput).toBeVisible();
  await numInput.fill('CA-DRAFT-01');
  await nameInput.fill('未保存营运车辆');

  // 1) 折叠再展开：草稿保留不清空
  await register.locator('summary').first().click();
  await register.locator('summary').first().click();
  await expect(numInput).toHaveValue('CA-DRAFT-01');
  await expect(nameInput).toHaveValue('未保存营运车辆');

  // 2) 切换到同页「往来账龄」页签：须弹确认，点击取消后留在当前且草稿保留
  const beforeUrl = page.url();
  await page.getByRole('button', { name: '往来账龄', exact: true }).click();
  const dialog1 = page.getByRole('alertdialog').or(page.getByRole('dialog'));
  await expect(dialog1).toBeVisible({ timeout: 5000 });
  await dialog1.getByRole('button', { name: /留在当前/ }).click();
  await expect(numInput).toHaveValue('CA-DRAFT-01');
  await expect(nameInput).toHaveValue('未保存营运车辆');

  // 3) 点击左侧财务菜单切到「总账 → 凭证管理」：须弹确认，点击取消后留在资产页且草稿保留
  const rail = page.locator('.finance-rail');
  await rail.getByRole('button', { name: '总账', exact: true }).click();
  await rail.getByRole('button', { name: '凭证管理', exact: true }).click();
  const dialog2 = page.getByRole('alertdialog').or(page.getByRole('dialog'));
  await expect(dialog2).toBeVisible({ timeout: 5000 });
  await dialog2.getByRole('button', { name: /留在当前/ }).click();
  expect(page.url()).toBe(beforeUrl);
  await expect(numInput).toHaveValue('CA-DRAFT-01');
  await expect(nameInput).toHaveValue('未保存营运车辆');

  // 4) 再次点击「凭证管理」并确认放弃草稿 -> 成功离开
  await rail.getByRole('button', { name: '凭证管理', exact: true }).click();
  const dialog3 = page.getByRole('alertdialog').or(page.getByRole('dialog'));
  await expect(dialog3).toBeVisible({ timeout: 5000 });
  await dialog3.getByRole('button', { name: /放弃草稿并离开/ }).click();
  await expect(page).not.toHaveURL(/item=asset-cards/);
});
