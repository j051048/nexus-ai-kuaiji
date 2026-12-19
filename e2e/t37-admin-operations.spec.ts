import { test, expect } from '@playwright/test';

for (const width of [1440, 390]) {
  test('T37 管理员按单位和月份查看任务与费用 ' + width, async ({ page, request }) => {
    const auth = await request.get('/api/session?persona=accountant');
    const headers = { Authorization: 'Bearer ' + (await auth.json()).token };
    const tag = crypto.randomUUID().slice(0, 8);
    const name = '运行监控 ' + tag;
    const created = await request.post('/api/books', {
      headers,
      data: { name, period: '2026-10' },
    });
    expect(created.status()).toBe(201);
    const book = await created.json();
    const path = '/api/books/' + book.id;
    const imported = await request.post(path + '/imports', {
      headers,
      data: {
        source_name: '合成资料',
        rows: [
          {
            external_id: tag,
            date: '2026-10-05',
            description: '办公用品',
            counterparty: '合成供应商',
            amount: '20.00',
            direction: 'expense',
            evidence_ref: '合成凭据',
          },
        ],
      },
    });
    expect(imported.ok(), await imported.text()).toBeTruthy();
    expect((await request.post(path + '/suggestions', { headers })).ok()).toBeTruthy();
    const url = '/api/admin/operations?period=2026-10&company_id=' + book.company_id;
    const reader = await request.get('/api/session?persona=reviewer');
    expect(
      (
        await request.get(url, {
          headers: { Authorization: 'Bearer ' + (await reader.json()).token },
        })
      ).status(),
    ).toBe(403);
    expect((await request.get(url.replace('2026-10', '2026-13'), { headers })).status()).toBe(422);
    expect((await request.get(url + '-other', { headers })).status()).toBe(404);
    await page.setViewportSize({ width, height: width === 390 ? 844 : 950 });
    await page.goto('/admin/operations?period=2026-10');
    const panel = page.getByRole('region', { name: '自动化任务管理' });
    await panel.getByLabel('查询单位').selectOption(book.company_id);
    const table = panel.getByRole('table', { name: '任务状态' });
    await expect(table.getByText('待审核', { exact: true })).toBeVisible();
    await expect(table).toContainText(name);
    await expect(table).toContainText('T+ 回执');
    await expect(panel.getByRole('button', { name: /重试|重发|直接办理/ })).toHaveCount(0);
    await panel.getByLabel('只看异常').check();
    await expect(panel).toContainText('当前范围暂无异常记录');
    await panel.getByLabel('只看异常').uncheck();
    await panel.getByLabel('查询月份').fill('2026-11');
    await expect(panel).toContainText('本月暂无账套');
    await panel.getByLabel('查询月份').fill('2026-10');
    const ai = page.getByRole('region', { name: 'AI 用量与费用' });
    await expect(ai.getByText('费用未知 0 笔')).toBeVisible();
    await expect
      .poll(() => page.evaluate(() => document.documentElement.scrollWidth))
      .toBeLessThanOrEqual(width);
    await page.screenshot({ path: 'tmp_test/t37-' + width + '.png', fullPage: true });
    await ai.getByRole('button', { name: '查看用量与预算' }).click();
    await expect(page.getByLabel('AI用量统计月份')).toHaveValue('2026-10');
    await expect(page).toHaveURL(/tab=ai.*period=2026-10/);
  });
}
