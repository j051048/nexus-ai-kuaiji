import { expect, test } from '@playwright/test';
import { checked, formalFixture } from './formal-books-fixtures';
import { choosePersona } from './ui-navigation';

test('FIX05 反例 F：登记资产卡片收起再展开保留未保存输入', async ({ page, request }) => {
  test.setTimeout(120000);
  await page.setViewportSize({ width: 1366, height: 844 });
  const f = await formalFixture(request, true, 'FIX05资产草稿');
  const ledger = await checked(
    await request.get(`/api/books/${f.book.id}/ledger`, { headers: f.headers }),
    200,
  );
  for (const data of [
    { code: '6602', name: '折旧费用', category: 'expense', normal_balance: 'debit' },
    { code: '1602', name: '累计折旧', category: 'asset', normal_balance: 'credit' },
  ]) {
    await checked(
      await request.post('/api/opening/accounts', {
        headers: f.headers,
        data: {
          ...data,
          ledger_id: ledger.id,
          effective_from: '2026-01',
          reason: 'FIX05 合成科目',
        },
      }),
    );
  }

  await page.goto(
    `/workspace/formal-books?book=${f.book.id}&company=${f.company.id}&period=${f.book.period}`,
  );
  await page.getByText('往来与期末办理（账龄、资产及计提草稿）', { exact: true }).click();
  const panel = page.getByRole('region', { name: '往来与期末办理', exact: true });
  await panel.getByRole('button', { name: '资产与期末草稿', exact: true }).click();

  const summary = panel.locator('summary', { hasText: '登记资产卡片' });
  await summary.click();
  const nameInput = panel.getByLabel('资产名称', { exact: true });
  await expect(nameInput).toBeVisible();
  await nameInput.fill('FIX05防丢测试设备');

  // 收起后再展开，输入内容不得丢失
  await summary.click();
  await expect(nameInput).toBeHidden();
  await summary.click();
  await expect(nameInput).toBeVisible();
  await expect(nameInput).toHaveValue('FIX05防丢测试设备');
});

test('FIX05 反例 G：主管通过快捷搜索打开隐藏出侧栏去重清单的凭证审核入口不静默失效', async ({
  page,
}) => {
  test.setTimeout(90000);
  await page.setViewportSize({ width: 1366, height: 844 });
  await page.goto('/workspace/workbench');
  await expect(page.getByRole('navigation', { name: '财务模块' })).toBeVisible({ timeout: 30000 });
  await choosePersona(page, 'reviewer');
  await page.goto('/workspace/workbench');
  await expect(page.getByRole('navigation', { name: '财务模块' })).toBeVisible({ timeout: 30000 });

  await page.keyboard.press('Control+k');
  const dialog = page.getByRole('dialog');
  await expect(dialog).toBeVisible();
  await dialog.getByLabel('查找企业或工作入口').fill('凭证审核');
  const hit = dialog.getByRole('button', { name: /凭证审核/ }).first();
  await expect(hit).toBeVisible();
  const beforeUrl = page.url();
  await hit.click();

  // 必须有可见响应：直接跳往目标路径或弹出选账提示，绝不可静默无反应
  await expect
    .poll(
      async () => {
        if (page.url() !== beforeUrl) return true;
        if (await page.locator('.finance-book-prompt').isVisible()) return true;
        return false;
      },
      { timeout: 10000 },
    )
    .toBe(true);
});
