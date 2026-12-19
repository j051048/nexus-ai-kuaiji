import { expect, test } from '@playwright/test';

test('P0 管理后台：总览、侧栏导航、表格筛选与详情形成闭环', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 960 });
  await page.goto('/admin');

  await expect(page.getByRole('heading', { name: '管理总览', exact: true })).toBeVisible();
  const nav = page.getByRole('navigation', { name: '管理后台导航' });
  for (const label of [
    '总览工作台',
    '企业档案',
    '共享中心人员',
    '角色与权限',
    '业态与绿通规则',
    '操作记录',
  ]) {
    await expect(nav.getByRole('button', { name: label, exact: true })).toBeVisible();
  }
  await expect(nav.getByRole('button', { name: '总览工作台', exact: true })).toHaveAttribute(
    'aria-current',
    'page',
  );
  await expect(page.locator('.admin-breadcrumb')).toContainText('管理后台');
  await expect(page.locator('.admin-breadcrumb')).toContainText('总览');
  await expect(page.getByRole('region', { name: '当前登录身份', exact: true })).toBeVisible();
  await expect(page.getByRole('heading', { name: '企业服务', exact: true })).toBeVisible();
  await expect(page.getByRole('heading', { name: '服务状态分布', exact: true })).toBeVisible();
  await expect(page.getByRole('heading', { name: '常用操作', exact: true })).toBeVisible();
  await expect(page.locator('.admin-overview-company-row').first()).toBeVisible();

  const counts = await page
    .locator('.admin-metric-value')
    .evaluateAll((elements) => elements.map((element) => Number(element.textContent)));
  expect(counts).toHaveLength(4);
  expect(counts[0]).toBeGreaterThan(0);
  expect(counts[1] + counts[2] + counts[3]).toBe(counts[0]);

  await page.screenshot({ path: 'tmp_test/admin-p0/overview-desktop.png', fullPage: true });

  await page.locator('.admin-metric-green').click();
  await expect(page).toHaveURL(/\/admin\/companies\?status=active$/);
  await expect(page.getByRole('heading', { name: '企业管理', exact: true })).toBeVisible();
  await expect(nav.getByRole('button', { name: '企业档案', exact: true })).toHaveAttribute(
    'aria-current',
    'page',
  );
  await expect(page.locator('.admin-breadcrumb')).toContainText('企业档案');
  await expect(page.getByLabel('企业状态', { exact: true })).toHaveValue('active');
  const table = page.locator('table.admin-company-table');
  await expect(table).toBeVisible();
  const headers = table.locator('thead th');
  for (const label of ['企业名称', '服务状态', '成员', '账套']) {
    await expect(headers.filter({ hasText: label })).toHaveCount(1);
  }
  await expect(page.locator('.admin-company-card').first()).toBeVisible();
  await page.screenshot({ path: 'tmp_test/admin-p0/list-desktop.png', fullPage: true });

  await page.getByRole('button', { name: '重置', exact: true }).click();
  await expect(page).toHaveURL(/\/admin\/companies$/);
  const firstName = await page.locator('.admin-company-link').first().innerText();
  await page.getByLabel('搜索企业', { exact: true }).fill(firstName);
  await page.getByRole('button', { name: '查询', exact: true }).click();
  await expect(page).toHaveURL(/[?&]q=/);
  await expect(page.locator('.admin-company-card').first()).toContainText(firstName);
  for (const row of await page.locator('.admin-company-card').all()) {
    await expect(row).toContainText(firstName);
  }

  await page.locator('.admin-company-link').first().click();
  await expect(page).toHaveURL(/\/admin\/organizations\//);
  await expect(page.locator('.admin-breadcrumb')).toContainText('企业详情');
  await expect(nav.getByRole('button', { name: '企业档案', exact: true })).toHaveAttribute(
    'aria-current',
    'page',
  );
  await page
    .locator('.admin-breadcrumb')
    .getByRole('button', { name: '企业档案', exact: true })
    .click();
  await expect(page).toHaveURL(/\/admin\/companies$/);
  await expect(page.getByRole('heading', { name: '企业管理', exact: true })).toBeVisible();

  await nav.getByRole('button', { name: '总览工作台', exact: true }).click();
  await expect(page).toHaveURL(/\/admin$/);
  await page.locator('.admin-quick-link').filter({ hasText: '操作记录' }).click();
  await expect(page).toHaveURL(/\/admin\/audit$/);
  await expect(page.getByRole('heading', { name: '操作记录', exact: true })).toBeVisible();
  await expect(nav.getByRole('button', { name: '操作记录', exact: true })).toHaveAttribute(
    'aria-current',
    'page',
  );
});

test('P0 移动端：总览双列指标、抽屉导航与表格卡片化无横向溢出', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/admin');

  await expect(page.getByRole('heading', { name: '管理总览', exact: true })).toBeVisible();
  await expect(page.getByRole('region', { name: '当前登录身份', exact: true })).toBeVisible();
  await expect(page.locator('.admin-metric-value')).toHaveCount(4);
  await expect(page.locator('.admin-overview-company-row').first()).toBeVisible();
  await expect(page.locator('.admin-quick-link')).toHaveCount(4);
  const columns = await page
    .locator('.admin-metric-grid')
    .evaluate((element) => getComputedStyle(element).gridTemplateColumns.split(' ').length);
  expect(columns).toBe(2);
  await expect
    .poll(() => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1))
    .toBe(true);
  await page.screenshot({ path: 'tmp_test/admin-p0/overview-mobile.png', fullPage: true });

  const menu = page.getByRole('button', { name: '打开导航菜单', exact: true });
  await expect(menu).toBeVisible();
  await expect(page.locator('.admin-sidebar')).not.toHaveClass(/is-open/);
  await menu.click();
  await expect(page.locator('.admin-sidebar')).toHaveClass(/is-open/);
  const nav = page.getByRole('navigation', { name: '管理后台导航' });
  await expect(nav.getByRole('button', { name: '企业档案', exact: true })).toBeInViewport();
  await nav.getByRole('button', { name: '企业档案', exact: true }).click();
  await expect(page).toHaveURL(/\/admin\/companies$/);
  await expect(page.getByRole('heading', { name: '企业管理', exact: true })).toBeVisible();
  await expect(page.locator('.admin-sidebar')).not.toHaveClass(/is-open/);
  await expect(page.locator('table.admin-company-table thead')).toBeHidden();
  await expect(page.locator('.admin-company-card').first()).toBeVisible();
  await expect
    .poll(() =>
      page.evaluate(() => {
        const row = document.querySelector('.admin-company-card')?.getBoundingClientRect();
        return (
          document.documentElement.scrollWidth <= window.innerWidth + 1 &&
          !!row &&
          row.left >= 0 &&
          row.right <= window.innerWidth
        );
      }),
    )
    .toBe(true);
  await page.screenshot({ path: 'tmp_test/admin-p0/list-mobile.png', fullPage: true });
});

test('P0 管理后台：总览新建企业后直接进入详情，不误触发离开守卫', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 960 });
  const name = `P0总览企业-${crypto.randomUUID().slice(0, 8)}`;
  await page.goto('/admin');
  await expect(page.getByRole('heading', { name: '管理总览', exact: true })).toBeVisible();
  await page
    .locator('.admin-inline-actions')
    .getByRole('button', { name: '新建企业', exact: true })
    .click();
  const dialog = page.getByRole('dialog', { name: '新建企业', exact: true });
  await dialog.getByLabel('企业名称', { exact: true }).fill(name);
  await dialog.getByRole('button', { name: '创建企业', exact: true }).click();
  await expect(dialog).toHaveCount(0);
  await expect(page.getByRole('dialog', { name: '当前工作尚未结束', exact: true })).toHaveCount(0);
  await expect(page).toHaveURL(/\/admin\/organizations\/[^/]+\?tab=overview$/);
  await expect(page.getByRole('heading', { name, exact: true })).toBeVisible();
  await expect(
    page.getByRole('navigation', { name: '管理后台导航' }).getByRole('button', {
      name: '企业档案',
      exact: true,
    }),
  ).toHaveAttribute('aria-current', 'page');
  await expect(page.locator('.admin-breadcrumb')).toContainText('企业详情');
});
