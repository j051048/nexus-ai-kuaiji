import { expect, test, type APIRequestContext } from '@playwright/test';

async function createCompany(request: APIRequestContext, name: string, taxId: string) {
  const session = await request.get('/api/session?persona=accountant');
  expect(session.status()).toBe(200);
  const headers = { Authorization: `Bearer ${(await session.json()).token}` };
  const created = await request.post('/api/companies', {
    headers,
    data: { name, tax_id: taxId },
  });
  expect(created.status()).toBe(201);
  return (await created.json()) as { id: string; name: string };
}

test('P2 角色与权限：事务所、企业、账套三层视图与成员管理联动', async ({ page }) => {
  test.setTimeout(60_000);
  await page.setViewportSize({ width: 1440, height: 960 });
  await page.goto('/admin/roles');

  await expect(page.getByRole('heading', { name: '角色与权限', exact: true })).toBeVisible();
  const nav = page.getByRole('navigation', { name: '管理后台导航' });
  await expect(nav.getByRole('button', { name: '角色与权限', exact: true })).toHaveAttribute(
    'aria-current',
    'page',
  );
  await expect(page.locator('.admin-breadcrumb')).toContainText('角色与权限');
  await expect(page.locator('.admin-role-summary')).toContainText('本页是只读说明');
  await expect(page.locator('.admin-role-summary-stats dd')).toHaveText(['3', '12', '6']);

  const tabs = page.getByRole('tablist', { name: '角色范围', exact: true });
  await expect(tabs.getByRole('tab')).toHaveCount(3);
  await expect(page.locator('#admin-role-scope-tab-firm')).toHaveAttribute('aria-selected', 'true');
  await expect(page.locator('.admin-role-list-item')).toHaveCount(5);
  await expect(page.locator('.admin-role-matrix thead th')).toHaveCount(6);
  await expect(page.locator('.admin-role-duty-item')).toHaveCount(6);
  await expect(page.locator('.admin-role-principle-list > li')).toHaveCount(4);
  await page.screenshot({ path: 'tmp_test/admin-p2/roles-firm-desktop-fold.png' });

  await page.getByRole('button', { name: '查看复核会计角色', exact: true }).click();
  await expect(page.getByRole('article', { name: '复核会计角色详情', exact: true })).toContainText(
    '处理已分配账套的凭证复核',
  );
  await page.screenshot({ path: 'tmp_test/admin-p2/roles-firm-desktop.png', fullPage: true });

  await page.locator('#admin-role-scope-tab-company').click();
  await expect(page.locator('#admin-role-scope-tab-company')).toHaveAttribute(
    'aria-selected',
    'true',
  );
  await expect(page.locator('.admin-role-list-item')).toHaveCount(4);
  await page.getByRole('button', { name: '查看企业财务角色', exact: true }).click();
  await expect(page.getByRole('article', { name: '企业财务角色详情', exact: true })).toContainText(
    '核验本企业业务与票据',
  );
  await expect(page.locator('.admin-role-matrix thead th')).toHaveCount(5);
  await page.screenshot({ path: 'tmp_test/admin-p2/roles-company-desktop.png', fullPage: true });

  await page.locator('#admin-role-scope-tab-book').click();
  await expect(page.locator('#admin-role-scope-tab-book')).toHaveAttribute('aria-selected', 'true');
  await expect(page.locator('.admin-role-list-item')).toHaveCount(3);
  await expect(page.locator('#admin-role-scope-panel')).toContainText(
    '一本账套对应一个会计期间（账期）',
  );
  await page.getByRole('button', { name: '查看复核会计角色', exact: true }).click();
  await expect(page.getByRole('article', { name: '复核会计角色详情', exact: true })).toContainText(
    '未设档案管理岗时',
  );
  await expect(page.locator('.admin-role-matrix thead th')).toHaveCount(4);
  await page.screenshot({ path: 'tmp_test/admin-p2/roles-book-desktop.png', fullPage: true });

  await page.getByRole('button', { name: '管理成员', exact: true }).click();
  await expect(page).toHaveURL(/\/admin\/members$/);
  await expect(
    page.getByRole('heading', { name: '共享中心人员与岗位分工', exact: true }),
  ).toBeVisible();
  await page.getByRole('button', { name: '查看角色与权限', exact: true }).click();
  await expect(page).toHaveURL(/\/admin\/roles$/);
  await expect(page.getByRole('heading', { name: '角色与权限', exact: true })).toBeVisible();
});

test('P2 移动端：角色页无页面横向溢出，账套分工标签统一为“选择账套”', async ({ page, request }) => {
  test.setTimeout(60_000);
  const name = `P2 术语企业 ${crypto.randomUUID().slice(0, 8)}`;
  const company = await createCompany(request, name, '91310000MA1P2RST01');

  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/admin/roles?scope=book');
  await expect(page.getByRole('heading', { name: '角色与权限', exact: true })).toBeVisible();
  await expect(page.locator('#admin-role-scope-tab-book')).toHaveAttribute('aria-selected', 'true');
  await expect(page.locator('.admin-role-list-item')).toHaveCount(3);

  const tabsFit = await page.locator('.admin-role-scope-tabs').evaluate((element) => {
    const rect = element.getBoundingClientRect();
    return rect.left >= 0 && rect.right <= window.innerWidth + 1;
  });
  expect(tabsFit).toBe(true);

  await page.getByRole('button', { name: '查看复核会计角色', exact: true }).click();
  const detail = page.getByRole('article', { name: '复核会计角色详情', exact: true });
  await expect(detail).toBeVisible();
  await expect(detail).toContainText('未设档案管理岗时');
  await expect
    .poll(() => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1))
    .toBe(true);
  const matrix = await page.locator('.admin-role-matrix-scroll').evaluate((element) => {
    const style = getComputedStyle(element);
    return {
      scrollable: element.scrollWidth > element.clientWidth + 20,
      contained: element.getBoundingClientRect().right <= window.innerWidth + 1,
      overflowX: style.overflowX,
    };
  });
  expect(matrix.scrollable).toBe(true);
  expect(matrix.contained).toBe(true);
  expect(['auto', 'scroll']).toContain(matrix.overflowX);
  await page.evaluate(() => window.scrollTo(0, 0));
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBe(0);
  await page.screenshot({ path: 'tmp_test/admin-p2/roles-book-mobile-fold.png' });
  await page.screenshot({ path: 'tmp_test/admin-p2/roles-book-mobile.png', fullPage: true });

  await page.goto(`/admin/organizations/${company.id}?tab=books`);
  await expect(page.getByRole('heading', { name, exact: true })).toBeVisible();
  const month = page.getByLabel('分工月份');
  await expect(month).toBeVisible();
  const period = await month.inputValue();
  await expect(page.getByRole('heading', { name: period + ' 尚未开账' })).toBeVisible();
  await expect(page.getByLabel('分工账套')).toHaveCount(0);
  await page.getByRole('button', { name: '新建账套', exact: true }).click();
  const modal = page.getByRole('dialog');
  await expect(modal.locator('#book-company')).toHaveValue(company.id);
  await expect(modal.locator('#book-period')).toHaveValue(period);
  await modal.locator('#book-name').fill(name + ' 账套');
  await modal.getByRole('button', { name: '创建账套' }).click();
  const bookSelect = page.locator('label.admin-book-select');
  await expect(bookSelect).toBeVisible();
  await expect(bookSelect).toContainText('选择账套');
  await expect(bookSelect).toContainText('账套是授权与核算的边界');
  await expect(bookSelect).not.toContainText('选择账期');
  await expect
    .poll(() => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1))
    .toBe(true);
  await page.screenshot({ path: 'tmp_test/admin-p2/detail-books-mobile.png', fullPage: true });
});
