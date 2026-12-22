import { test, expect } from '@playwright/test';
import { checked, formalFixture } from './formal-fixtures';
import { pinPersona } from './n04-tax-fixtures';
for (const width of [1366, 390]) {
  test('T104 工作台真实尺寸可见任务 ' + width, async ({ page }) => {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 768 });
    await pinPersona(page, 'accountant');
    await page.route('**/api/workspace/tasks?*', async (route) => {
      const response = await route.fetch();
      const original = await response.json();
      const tasks = Array.from({ length: 8 }, (_, i) => ({
        key: 'b' + i,
        kind: 'case',
        company_name: '示例出租汽车公司',
        period: '2026-10',
        title: '核对车辆维修发票与支付明细 ' + (3100 + i),
        state: 'pending',
        responsible: '核算会计',
        amount: '1290.56',
        bucket: 'action',
        due_on: '2026-11-03',
        action_label: '去核对',
      }));
      await route.fulfill({
        response,
        json: {
          ...original,
          tasks,
          counts: { ...original.counts, action: 8 },
          pagination: { ...original.pagination, total: 8 },
        },
      });
    });
    await page.goto('/');
    const rows = page.locator('.rw-task').filter({ has: page.locator('[data-desk-key^="b"]') });
    await expect(rows).toHaveCount(8);
    await page.screenshot({ path: test.info().outputPath('desk.png') });
    await expect(rows.nth(width === 390 ? 0 : 5)).toBeInViewport({ ratio: 1 });
    await expect(rows.first().getByRole('button', { name: '去核对' })).toBeEnabled();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
      width + 1,
    );
  });
  test('T105 同月两批只处理当前回单并返回原批 ' + width, async ({ page, request }) => {
    const f = await formalFixture(request, false, '分批回单');
    const id = crypto.randomUUID().slice(0, 8);
    for (const prefix of ['ONE', 'TWO']) {
      await checked(
        await request.post('/api/writeoff/imports', {
          headers: f.headers,
          data: {
            book_id: f.book.id,
            bank: 'icbc',
            kind: 'bank_receipt',
            filename: prefix + '.csv',
            content: [
              '回单编号,记账日期,业务类型,付款人户名,付款人账号,收款人户名,收款人账号,金额(小写),摘要,交易用途,合同编号',
              ...[1, 2, 3].map((n) =>
                [
                  prefix + id + n,
                  '2026-10-20',
                  '付款',
                  f.company.name,
                  '622200001234',
                  '合成供应商',
                  '622200009999',
                  1200 + n + (prefix === 'ONE' ? 0 : 10),
                  '虚构货款',
                  '虚构付款',
                  'HT-' + id + n,
                ].join(','),
              ),
            ].join('\n'),
            idempotency_key: 'batch-' + prefix + '-' + id,
            reason: '本机测试合成回单',
          },
        }),
        200,
      );
    }
    await page.setViewportSize({ width, height: width === 390 ? 844 : 768 });
    await pinPersona(page, 'accountant');
    await page.goto('/workspace/workbench?desk=import&book=' + f.book.id);
    const center = page.getByRole('region', { name: '资料导入中心' });
    await expect(
      center.getByRole('navigation', { name: '选择资料类型' }).getByRole('button'),
    ).toHaveCount(5);
    await center.getByRole('button', { name: '本月进度', exact: true }).click();
    await center.locator('summary').filter({ hasText: 'ONE.csv' }).click();
    const action = center.getByRole('button', { name: '处理本批 3 笔待核对' });
    await action.click();
    const scope = center.locator('.writeoff-workbench');
    await expect(scope.locator('tbody tr')).toHaveCount(3);
    await expect(scope).toContainText('ONE' + id);
    await expect(scope).not.toContainText('TWO' + id);
    await page.screenshot({ path: test.info().outputPath('batch.png') });
    await center.getByRole('button', { name: '返回原批次' }).click();
    await expect(action).toBeVisible();
    await expect(center.locator('summary').filter({ hasText: 'ONE.csv' })).toBeFocused();
  });
}
