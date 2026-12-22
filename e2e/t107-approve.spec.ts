import { test, expect } from '@playwright/test';
import { independentReviewer, pinReviewer } from './independent-review';
for (const width of [1366, 390]) {
  test('T107 独立复核 20 笔，不重复审核且跳过已办和改版 ' + width, async ({ page, request }) => {
    const tag = crypto.randomUUID().slice(0, 8);
    const session = await (await request.get('/api/session?persona=accountant')).json();
    const headers = { Authorization: 'Bearer ' + session.token };
    const created = await request.post('/api/books', {
      headers,
      data: { name: '连续核对' + tag, period: '2026-10' },
    });
    expect(created.status()).toBe(201);
    const book = await created.json();
    const rows = Array.from({ length: 20 }, (_, i) => ({
      external_id: tag + '-' + i,
      date: '2026-10-05',
      description: '项目服务收入 ' + tag + '-' + i,
      counterparty: '虚构客户 ' + tag,
      amount: String(1800 + i) + '.00',
      direction: 'income',
      evidence_ref: '示例服务合同 DEMO-003',
    }));
    expect(
      (
        await request.post('/api/books/' + book.id + '/imports', {
          headers,
          data: { source_name: '合成复核凭证', rows },
        })
      ).status(),
    ).toBe(200);
    expect(
      (await request.post('/api/books/' + book.id + '/suggestions', { headers })).status(),
    ).toBe(200);
    await independentReviewer(request, headers, book.id);
    await pinReviewer(page);
    await page.setViewportSize({ width, height: width === 390 ? 844 : 768 });
    await page.goto('/workspace/review');
    await page.getByLabel('复核企业', { exact: true }).selectOption(book.company_id);
    const buttons = page.getByRole('button', { name: '查看证据', exact: true });
    await expect(buttons).toHaveCount(20);
    await buttons.first().click();
    const dlg = page.getByRole('dialog', { name: '原件与凭证，一起核对' });
    const tick = dlg.getByLabel('我已核对同屏原件与分录');
    const next = dlg.getByRole('button', { name: '审核并下一笔' });
    await tick.check();
    await expect(next).toBeEnabled();
    let calls = 0;
    await page.route('**/api/books/*/drafts/*/approve', async (route) => {
      calls++;
      if (calls === 1) await route.abort('timedout');
      else await route.continue();
    });
    await page.evaluate(() => {
      for (const flags of [{ repeat: true }, { isComposing: true }, { keyCode: 229 }])
        window.dispatchEvent(new KeyboardEvent('keydown', { key: 'A', shiftKey: true, ...flags }));
    });
    expect(calls).toBe(0);
    await next.click();
    await expect(dlg).toContainText('审核结果未确认');
    await expect(next).toBeDisabled();
    expect(calls).toBe(1);
    await dlg.getByText('重新读取', { exact: true }).click();
    await tick.check();
    await page.route('**/api/review/drafts?*', async (route) => {
      const res = await route.fetch();
      const payload = await res.json();
      payload.items.shift();
      payload.items[0].expected_version++;
      await route.fulfill({ response: res, json: payload });
    });
    await next.click();
    await expect(dlg).toContainText('4 / 20');
    await expect(tick).not.toBeChecked();
    expect(calls).toBe(2);
    await page.screenshot({ path: test.info().outputPath('review.png') });
  });
}
