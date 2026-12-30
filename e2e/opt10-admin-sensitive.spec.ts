import { expect, test } from '@playwright/test';

test('事务所负责人按需查看完整税号并写审计', async ({ page, request }) => {
  const session = await request.get('/api/session?persona=accountant');
  expect(session.status()).toBe(200);
  const headers = { Authorization: `Bearer ${(await session.json()).token}` };
  const name = `OPT10 敏感字段（虚构） ${crypto.randomUUID().slice(0, 8)}`;
  const fullTaxId = '91310000MA1TEST001X';
  const created = await request.post('/api/companies', {
    headers,
    data: { name, tax_id: fullTaxId },
  });
  expect(created.status()).toBe(201);
  const company = await created.json();
  const list = await request.get(`/api/admin/companies?search=${encodeURIComponent(name)}`, {
    headers,
  });
  expect(list.status()).toBe(200);
  const masked = (await list.json()).companies.find(
    (item: { id: string }) => item.id === company.id,
  );
  expect(masked?.tax_id).toContain('*');

  await page.goto('/admin/companies');
  await page.getByPlaceholder('搜索企业名称或税号').fill(name);
  // A company on the first unfiltered page must not make a missing search pass.
  const search = page.waitForResponse((response) => {
    const url = new URL(response.url());
    return url.pathname === '/api/admin/companies' && url.searchParams.get('search') === name;
  });
  await page
    .getByRole('search', { name: '筛选企业' })
    .getByRole('button', { name: '查询' })
    .click();
  const result = await search;
  expect(result.status()).toBe(200);
  expect((await result.json()).companies).toEqual([
    expect.objectContaining({ id: company.id, tax_id: masked.tax_id }),
  ]);
  await expect(page.locator('.admin-table-query')).toHaveText(`搜索“${name}”`);
  const card = page.locator('.admin-company-card').filter({ hasText: name });
  await expect(card).toHaveCount(1);
  await expect(card).toBeVisible();
  await card.click();
  await expect(page.locator('.admin-tax-value')).toHaveText(masked.tax_id);
  await page.getByRole('button', { name: '显示完整税号' }).click();
  await expect(page.locator('.admin-tax-value')).toHaveText(fullTaxId);
  await page.screenshot({
    path: 'tmp_test/opt10-admin-sensitive-revealed-1280.png',
    fullPage: true,
  });
  await page.getByRole('button', { name: '隐藏完整税号' }).click();
  await expect(page.locator('.admin-tax-value')).toHaveText(masked.tax_id);
  await page.screenshot({ path: 'tmp_test/opt10-admin-sensitive-1280.png', fullPage: true });

  await page.getByRole('tab', { name: '操作记录' }).click();
  await page.getByLabel('筛选操作类型').selectOption('security.sensitive.reveal');
  await page.getByRole('button', { name: '查询', exact: true }).click();
  const event = page.locator('.admin-audit-event');
  await expect(event).toHaveCount(1);
  await event.locator('summary').click();
  await expect(event).toContainText('查看完整税号');
  await expect(event).not.toContainText(fullTaxId);
});
