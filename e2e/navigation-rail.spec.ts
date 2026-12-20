import { expect, test, type Page } from '@playwright/test';

async function openRail(page: Page) {
  await page.setViewportSize({ width: 1440, height: 950 });
  await page.goto('/workspace/insights');
  await expect(page.getByRole('navigation', { name: '财务模块' })).toBeVisible({
    timeout: 30000,
  });
  const picker = page.getByLabel('选择单位、账套和月份');
  await expect(picker.locator('option').nth(1)).toBeAttached();
  return picker;
}

test('财务导航保留账套上下文并始终给出可见响应', async ({ page }) => {
  const picker = await openRail(page);

  // The finance ribbon must expose the same home link as the regular shell.
  const home = page.getByRole('link', { name: '衡账，返回工作台', exact: true });
  await expect(home).toBeVisible();
  await home.click();
  await expect(page).toHaveURL(/\/workspace\/home/);

  // With no book chosen, a book-required shortcut shows concrete choices.
  await page.goto('/workspace/insights');
  await expect(page.getByRole('navigation', { name: '财务模块' })).toBeVisible({
    timeout: 30000,
  });
  await page
    .getByRole('navigation', { name: '常用功能' })
    .getByRole('button', { name: '资料导入', exact: true })
    .click();
  await expect(page.locator('.finance-book-prompt')).toBeVisible();
  await expect(page.getByRole('status')).toContainText('请先选择账套，再打开资料导入');
  await page.locator('.finance-book-choices button').first().click();
  await expect(page).toHaveURL(/\/workspace\/workbench\?.*desk=import/);
  await expect(page.getByRole('status')).toHaveCount(0);

  // A book chosen from the ribbon remains visible and usable on company views.
  await page
    .getByRole('navigation', { name: '常用功能' })
    .getByRole('button', { name: '数据看板', exact: true })
    .click();
  await expect(page).toHaveURL(/\/workspace\/insights/);
  await expect(picker).not.toHaveValue('');
  const chosen = await picker.inputValue();
  await page
    .getByRole('navigation', { name: '常用功能' })
    .getByRole('button', { name: '资料导入', exact: true })
    .click();
  await expect(page).toHaveURL(/\/workspace\/workbench\?.*desk=import/);
  await expect(picker).toHaveValue(chosen);
});

test('财务侧栏每个菜单入口点击后都有可见结果', async ({ page }) => {
  test.setTimeout(240000);
  const failures: string[] = [];
  const pageErrors: string[] = [];
  page.on('pageerror', (error) => pageErrors.push(error.message));
  let checked = 0;

  async function expectResponse(action: () => Promise<void>, key: string) {
    const before = page.url();
    await action();
    const responded = await expect
      .poll(
        async () => {
          if (page.url() !== before) return true;
          if (await page.locator('.finance-book-prompt').isVisible()) return true;
          if (await page.getByRole('dialog').first().isVisible().catch(() => false)) return true;
          return false;
        },
        { timeout: 8000 },
      )
      .toBe(true)
      .then(() => true)
      .catch(() => false);
    if (!responded) failures.push(key);
    checked += 1;
  }

  // Common shortcuts.
  await openRail(page);
  const commonNames = await page
    .getByRole('navigation', { name: '常用功能' })
    .locator('button')
    .allTextContents();
  for (const name of commonNames) {
    // The page under test is already this active destination.
    if (name === '数据看板') continue;
    await openRail(page);
    const button = page
      .getByRole('navigation', { name: '常用功能' })
      .getByRole('button', { name, exact: true });
    if (await button.isDisabled()) continue;
    await expectResponse(() => button.click(), `常用功能/${name}`);
  }

  // Every accounting module section and each of its menu entries.
  await openRail(page);
  const modules = await page
    .getByRole('navigation', { name: '财务模块' })
    .locator('button')
    .allTextContents();
  for (const module of modules) {
    await openRail(page);
    const section = page
      .getByRole('navigation', { name: '财务模块' })
      .getByRole('button', { name: module, exact: true });
    if (await section.isDisabled()) continue;
    await section.click();
    await expect(section).toHaveAttribute('aria-pressed', 'true');
    const menu = page.getByRole('navigation', { name: `${module}菜单` });
    const names = await menu.locator('button').allTextContents();
    for (const name of names) {
      await openRail(page);
      await page
        .getByRole('navigation', { name: '财务模块' })
        .getByRole('button', { name: module, exact: true })
        .click();
      const button = page.getByRole('navigation', { name: `${module}菜单` }).getByRole('button', {
        name,
        exact: true,
      });
      if (await button.isDisabled()) continue;
      await expectResponse(() => button.click(), `${module}/${name}`);
    }
  }

  expect(checked, '应覆盖到侧栏菜单入口').toBeGreaterThan(20);
  expect(failures, `点击后没有可见响应的入口：${failures.join('、')}`).toEqual([]);
  expect(pageErrors).toEqual([]);
});
