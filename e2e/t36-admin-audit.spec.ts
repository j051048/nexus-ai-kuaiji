import { expect, test } from '@playwright/test';

for (const [device, width, height] of [
  ['desktop', 1440, 900],
  ['mobile', 390, 844],
] as const) {
  test(
    'T36 ' + device + ' 操作记录按单位查阅，前后对照不显示敏感原文',
    async ({ page, request }) => {
      const tag = crypto.randomUUID().slice(0, 8);
      const oldName = 'T36核对单位' + tag;
      const newName = 'T36更名单位' + tag;
      const tax = '9133' + tag + 'TX6701';
      const session = await request.get('/api/session?persona=accountant');
      const headers = { Authorization: 'Bearer ' + (await session.json()).token };
      const created = await request.post('/api/companies', {
        headers,
        data: { name: oldName, tax_id: tax },
      });
      expect(created.status()).toBe(201);
      const { id } = await created.json();
      const updated = await request.patch('/api/admin/companies/' + id, {
        headers,
        data: {
          name: newName,
          expected_version: 1,
          tax_id_action: 'keep',
          reason: '核对营业执照 ' + tax,
        },
      });
      expect(updated.ok()).toBeTruthy();

      await page.setViewportSize({ width, height });
      await page.goto('/admin/audit');
      const unit = page.getByLabel('筛选操作记录单位');
      await expect(unit).toBeVisible();
      await expect(page.locator('.admin-audit-list')).toBeVisible();
      const search = page.getByLabel('搜索操作记录单位');
      await expect.poll(async () => unit.locator('option').count()).toBeGreaterThan(1);
      if (await search.isVisible()) await search.fill(newName);
      await unit.selectOption(id);
      await page.getByLabel('筛选操作类别').selectOption('category.company');
      await page.getByRole('button', { name: '查询', exact: true }).click();
      const entries = page.locator('.admin-audit-event');
      await expect(entries).toHaveCount(2);
      const event = entries.filter({ hasText: '修改企业资料' });
      await expect(event).toContainText(newName);
      await expect(event).toContainText('核对营业执照');
      await event.locator('summary').click();
      const changes = event.getByRole('table', { name: '变更前后对照' });
      await expect(changes).toBeVisible();
      const nameRow = changes.getByRole('row').filter({ hasText: '企业名称' });
      await expect(nameRow.getByRole('cell')).toHaveText([oldName, newName]);
      await expect(event.locator('time')).toBeVisible();
      await expect(page.locator('.admin-audit-list')).not.toContainText(tax);
      await expect(page.locator('.admin-audit-list pre')).toHaveCount(0);
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
        width,
      );
      await page.screenshot({ path: 'tmp_test/t36-audit-' + device + '.png' });
      await page.getByLabel('筛选操作类型').selectOption('company.update');
      await page.getByRole('button', { name: '查询', exact: true }).click();
      await expect(entries).toHaveCount(1);
      await page.goto('/admin/organizations/' + id + '?tab=audit');
      await expect(page.getByLabel('筛选操作记录单位')).toHaveCount(0);
      await expect(entries.filter({ hasText: '修改企业资料' })).toContainText(newName);
    },
  );
}
