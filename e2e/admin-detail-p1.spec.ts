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

test('P1 企业详情：概览聚合、信息表格化、危险操作独立且旧链接兼容', async ({ page, request }) => {
  test.setTimeout(60_000);
  const name = `P1 详情企业 ${crypto.randomUUID().slice(0, 8)}`;
  const fullTaxId = '91310000MA1P1TST01';
  const company = await createCompany(request, name, fullTaxId);

  await page.setViewportSize({ width: 1440, height: 960 });
  await page.goto(`/admin/organizations/${company.id}`);
  await expect(page.getByRole('heading', { name, exact: true })).toBeVisible();

  const tabs = page.getByRole('tablist', { name: '企业管理内容' });
  await expect(tabs.getByRole('tab')).toHaveCount(9);
  await expect(tabs.getByRole('tab', { name: '概览', exact: true })).toHaveAttribute(
    'aria-selected',
    'true',
  );
  for (const label of [
    '人员与权限',
    '部门与审批',
    '账套分工',
    '数据来源',
    '核算模板',
    '流程编排',
    '操作记录',
  ]) {
    await expect(tabs.getByRole('tab', { name: label, exact: true })).toBeVisible();
  }
  await expect(tabs.getByRole('tab', { name: /AI用量与控制|智能识别与隐私/ })).toBeVisible();
  await expect(page.getByRole('tab', { name: '开通清单', exact: true })).toHaveCount(0);
  await expect(page.getByRole('button', { name: '查看开通清单', exact: true })).toHaveCount(0);
  await expect(page.locator('.admin-summary')).toHaveCount(0);

  await expect(page.getByRole('heading', { name: '企业信息', exact: true })).toBeVisible();
  const facts = page.locator('table.admin-detail-facts-table');
  await expect(facts).toBeVisible();
  await expect(facts).toContainText(name);
  await expect(facts).toContainText('正常服务');
  await expect(facts.locator('.admin-tax-value')).toContainText('*');
  await expect(facts.locator('.admin-tax-value')).not.toHaveText(fullTaxId);
  await expect(facts).toContainText('位成员');
  await expect(facts).toContainText('个部门');
  await expect(facts).toContainText('个账套');

  await expect(
    page.getByRole('heading', { name: '把这家企业接入日常工作', exact: true }),
  ).toBeVisible();
  const onboarding = page.locator('section.onboarding-panel');
  await expect(onboarding).toBeVisible();
  await expect(onboarding.getByRole('table', { name: '企业开通清单' })).toBeVisible();
  await expect(onboarding.locator('table.admin-onboarding-table tbody tr').first()).toBeVisible();
  await expect(onboarding.locator('table.admin-onboarding-table thead')).toBeVisible();

  const header = page.locator('.admin-detail-header');
  const danger = page.locator('section.admin-danger-zone');
  await expect(danger).toBeVisible();
  await expect(danger.getByRole('heading', { name: '危险操作', exact: true })).toBeVisible();
  await expect(header.getByRole('button', { name: '暂停服务', exact: true })).toHaveCount(0);
  await expect(header.getByRole('button', { name: '归档企业', exact: true })).toHaveCount(0);
  await expect(danger.getByRole('button', { name: '暂停服务', exact: true })).toBeVisible();
  await expect(danger.getByRole('button', { name: '归档企业', exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: '修改企业资料', exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: '进入工作台', exact: true })).toBeVisible();

  await page.screenshot({
    path: 'tmp_test/admin-p1/detail-overview-desktop.png',
    fullPage: true,
  });

  await facts.getByRole('button', { name: '显示完整税号', exact: true }).click();
  await expect(facts.locator('.admin-tax-value')).toHaveText(fullTaxId);
  await facts.getByRole('button', { name: '隐藏完整税号', exact: true }).click();
  await expect(facts.locator('.admin-tax-value')).toContainText('*');
  await expect(facts.getByRole('button', { name: '显示完整税号', exact: true })).toBeVisible();

  await danger.getByRole('button', { name: '暂停服务', exact: true }).click();
  const dialog = page.getByRole('dialog', { name: '暂停企业服务', exact: true });
  await expect(dialog).toBeVisible();
  await dialog.getByRole('button', { name: '取消', exact: true }).click();
  await expect(dialog).toHaveCount(0);

  await tabs.getByRole('tab', { name: '人员与权限', exact: true }).click();
  await expect(page).toHaveURL(/\?tab=members$/);
  await expect(tabs.getByRole('tab', { name: '人员与权限', exact: true })).toHaveAttribute(
    'aria-selected',
    'true',
  );
  await tabs.getByRole('tab', { name: '概览', exact: true }).click();
  await expect(page).toHaveURL(/\?tab=overview$/);
  await expect(page.getByRole('heading', { name: '企业信息', exact: true })).toBeVisible();

  await page.goto(`/admin/organizations/${company.id}?tab=setup`);
  await expect(tabs.getByRole('tab', { name: '概览', exact: true })).toHaveAttribute(
    'aria-selected',
    'true',
  );
  await expect(
    page.getByRole('heading', { name: '把这家企业接入日常工作', exact: true }),
  ).toBeVisible();
  await expect(page.getByRole('tab', { name: '开通清单', exact: true })).toHaveCount(0);

  await page.goto(`/admin/organizations/${company.id}?tab=unknown`);
  await expect(tabs.getByRole('tab', { name: '概览', exact: true })).toHaveAttribute(
    'aria-selected',
    'true',
  );
  await expect(page.locator('table.admin-detail-facts-table')).toBeVisible();
});

test('P1 移动端：企业详情表格响应式、页签可滚动且无横向溢出', async ({ page, request }) => {
  test.setTimeout(60_000);
  const name = `P1 移动端企业 ${crypto.randomUUID().slice(0, 8)}`;
  const company = await createCompany(request, name, '91310000MA1P1MOB01');

  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(`/admin/organizations/${company.id}`);
  await expect(page.getByRole('heading', { name, exact: true })).toBeVisible();

  const facts = page.locator('table.admin-detail-facts-table');
  const onboarding = page.locator('section.onboarding-panel');
  const danger = page.locator('section.admin-danger-zone');
  await expect(facts).toBeVisible();
  await expect(page.getByRole('table', { name: '企业开通清单' })).toBeVisible();
  await expect(onboarding).toBeVisible();
  await expect(danger).toBeVisible();
  await expect(onboarding.locator('thead')).toBeHidden();

  await expect
    .poll(() => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1))
    .toBe(true);
  const bounds = await page.evaluate(() =>
    [
      '.admin-detail-header',
      '.admin-detail-tabs',
      '.admin-detail-facts',
      '.onboarding-panel',
      '.admin-danger-zone',
    ].map((selector) => {
      const element = document.querySelector(selector);
      if (!element) return { selector, missing: true, left: 0, right: 0 };
      const rect = element.getBoundingClientRect();
      return { selector, missing: false, left: rect.left, right: rect.right };
    }),
  );
  for (const item of bounds) {
    expect(item.missing, item.selector).toBe(false);
    expect(item.left, item.selector).toBeGreaterThanOrEqual(0);
    expect(item.right, item.selector).toBeLessThanOrEqual(390);
  }

  await page.screenshot({
    path: 'tmp_test/admin-p1/detail-overview-mobile.png',
    fullPage: true,
  });

  const tabs = page.getByRole('tablist', { name: '企业管理内容' });
  await tabs.getByRole('tab', { name: '操作记录', exact: true }).click();
  await expect(page).toHaveURL(/\?tab=audit$/);
  await expect(tabs.getByRole('tab', { name: '操作记录', exact: true })).toHaveAttribute(
    'aria-selected',
    'true',
  );
  await expect
    .poll(() => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1))
    .toBe(true);
  await page.screenshot({
    path: 'tmp_test/admin-p1/detail-audit-mobile.png',
    fullPage: true,
  });
});
