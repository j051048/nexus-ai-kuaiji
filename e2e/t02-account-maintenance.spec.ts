import { openAccounting } from './ui-navigation';
import { expect, test } from '@playwright/test';

for (const width of [1440, 390]) {
  test('会计科目与辅助核算，无需手写配置 ' + width, async ({ page, request }) => {
    await page.setViewportSize({ width, height: 850 });
    const session = await (await request.get('/api/session?persona=accountant')).json();
    const name = '核算设置试验' + width;
    const created = await request.post('/api/books', {
      headers: { Authorization: 'Bearer ' + session.token },
      data: { name, period: '2026-11' },
    });
    expect(created.status()).toBe(201);
    await page.goto('/');
    await openAccounting(page);
    await page.getByLabel('搜索企业名称').fill(name);
    await page.getByRole('listitem').filter({ hasText: name }).click();
    await page.getByRole('button', { name: '会计科目与辅助核算', exact: true }).click();
    await page.getByRole('button', { name: '新增会计科目' }).click();
    const dlg = page.getByRole('dialog');
    await dlg.getByLabel('科目编码').fill('1122001');
    await dlg.getByLabel('科目名称').fill('车辆承包费');
    await dlg.getByLabel('交易对方').check();
    const save = dlg.getByRole('button', { name: '保存配置' });
    await expect(save).toBeDisabled();
    await dlg.getByRole('button', { name: '预览科目' }).click();
    await expect(save).toBeEnabled();
    await dlg.getByLabel('项目').check();
    await expect(save).toBeDisabled();
    await dlg.getByRole('button', { name: '预览科目' }).click();
    await save.click();
    await expect(dlg).not.toBeVisible();
    await page.getByLabel('查找会计科目').fill('承包费');
    const row = page.getByRole('row').filter({ hasText: '1122001' });
    await expect(row).toContainText('交易对方、项目');
    await row.getByRole('button', { name: '修改' }).click();
    await expect(dlg.getByLabel('科目编码')).toBeDisabled();
    await expect(dlg.getByLabel('项目')).toBeChecked();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
      true,
    );
  });
}
