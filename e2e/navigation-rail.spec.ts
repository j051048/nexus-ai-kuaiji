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

test('财务模式更多功能默认折叠，键盘展开后仍可发现低频入口', async ({ page }) => {
  await openRail(page);
  const more = page.locator('details.finance-more');
  const summary = more.locator(':scope > summary');

  await expect(summary).toHaveText('更多功能');
  await expect(more).not.toHaveAttribute('open', '');
  await expect(more.getByRole('button', { name: '我的工作', exact: true })).toBeHidden();

  await summary.focus();
  await page.keyboard.press('Enter');
  await expect(more).toHaveAttribute('open', '');
  await expect(
    page.locator('.agent-sidebar').getByRole('button', { name: '我的工作', exact: true }),
  ).toHaveCount(1);
  await expect(more.getByRole('navigation', { name: '主导航' })).toBeVisible();

  await summary.focus();
  await page.keyboard.press('Space');
  await expect(more).not.toHaveAttribute('open', '');
  await expect(more.getByRole('navigation', { name: '主导航' })).toBeHidden();
  await expect(
    page
      .getByRole('navigation', { name: '常用功能' })
      .getByRole('button', { name: '我的工作', exact: true }),
  ).toBeVisible();

  // One editable book/period picker owns this scope in the finance shell.
  await expect(page.locator('.finance-rail').getByRole('combobox')).toHaveCount(1);
});

test('手机宽度下财务导航可用键盘关闭并把焦点还给打开按钮', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/workspace/insights');
  const opener = page.getByRole('button', { name: '打开工作空间导航', exact: true });
  await expect(opener).toBeVisible({ timeout: 30000 });
  await opener.focus();
  await page.keyboard.press('Enter');
  const dialog = page.getByRole('dialog', { name: '工作空间导航', exact: true });
  await expect(dialog).toBeVisible();
  await expect(opener).toHaveAttribute('aria-expanded', 'true');
  await expect(page.locator('.finance-rail').getByRole('combobox')).toHaveCount(1);

  await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();
  await expect(opener).toHaveAttribute('aria-expanded', 'false');
  await expect(opener).toBeFocused();
});

test('手机导航打开时遮挡底层内容并可由遮罩关闭', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/workspace/insights');
  const opener = page.getByRole('button', { name: '打开工作空间导航', exact: true });
  await expect(opener).toBeVisible({ timeout: 30000 });
  await opener.click();
  const dialog = page.getByRole('dialog', { name: '工作空间导航', exact: true });
  await expect(dialog).toBeVisible();

  const overlay = await page.evaluate(() => {
    const element = document.elementFromPoint(370, 400);
    return {
      tag: element?.tagName,
      className: element?.className,
      inDialog: !!element?.closest('[role="dialog"]'),
      inScrim: !!element?.closest('.agent-nav-scrim'),
      bodyOverflow: document.body.style.overflow,
    };
  });
  expect(overlay.inDialog).toBe(false);
  expect(overlay.inScrim).toBe(true);
  expect(overlay.bodyOverflow).toBe('hidden');

  // 遮罩覆盖整个视口、面板盖在左侧；真实点击右侧露出的遮罩区域。
  await page.mouse.click(370, 400);
  await expect(dialog).toBeHidden();
  await expect(opener).toBeFocused();
});

test('手机展开更多功能后只保留一个可见的我的工作入口', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/workspace/insights');
  const opener = page.getByRole('button', { name: '打开工作空间导航', exact: true });
  await expect(opener).toBeVisible({ timeout: 30000 });
  await opener.click();
  const dialog = page.getByRole('dialog', { name: '工作空间导航', exact: true });
  await expect(dialog).toBeVisible();
  await dialog.locator('summary', { hasText: '更多功能' }).click();

  await expect(dialog.getByRole('button', { name: '我的工作', exact: true })).toHaveCount(1);
  const home = dialog
    .getByRole('navigation', { name: '常用功能' })
    .getByRole('button', { name: '我的工作', exact: true });
  await expect(home).toBeVisible();
  await home.click();
  await expect(page).toHaveURL(/\/workspace\/workbench/);
  await expect(dialog).toBeHidden();
  await expect(opener).toBeFocused();
});

test('等效 200% 放大后仍可只用键盘打开导航并进入我的工作', async ({ page }) => {
  // 1440×900 在浏览器 200% 缩放下的等效 CSS 视口；高度也必须足以露出打开按钮。
  await page.setViewportSize({ width: 720, height: 450 });
  await page.goto('/workspace/insights');
  const opener = page.getByRole('button', { name: '打开工作空间导航', exact: true });
  await expect(opener).toBeVisible({ timeout: 30000 });
  await expect(opener).toBeInViewport();
  await opener.focus();
  await page.keyboard.press('Enter');
  const dialog = page.getByRole('dialog', { name: '工作空间导航', exact: true });
  await expect(dialog).toBeVisible();
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1),
  ).toBeTruthy();

  const home = dialog
    .getByRole('navigation', { name: '常用功能' })
    .getByRole('button', { name: '我的工作', exact: true });
  let reachedByTab = false;
  for (let i = 0; i < 40; i++) {
    if (await home.evaluate((el) => el === document.activeElement)) {
      reachedByTab = true;
      break;
    }
    await page.keyboard.press('Tab');
  }
  expect(reachedByTab, '应能只用 Tab 到达我的工作').toBeTruthy();
  await expect(home).toBeFocused();
  await expect(home).toBeInViewport();
  await page.keyboard.press('Enter');
  await expect(page).toHaveURL(/\/workspace\/workbench/);
  await expect(dialog).toBeHidden();
  await expect(opener).toBeFocused();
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
          if (
            await page
              .getByRole('dialog')
              .first()
              .isVisible()
              .catch(() => false)
          )
            return true;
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
