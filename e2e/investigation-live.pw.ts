import { test, expect } from '@playwright/test';
import { checked, formalFixture } from './formal-fixtures';

for (const width of [1366, 390]) {
  for (const mode of ['takeover', 'edit', 'refresh']) {
    const takeover = mode === 'takeover';
    test(`${width} ${takeover ? 'V10 在途接手' : mode === 'edit' ? 'V11 切换目标清空' : 'V11 刷新拒绝清空'}`, async ({
      page,
      request,
    }, testInfo) => {
      test.setTimeout(100000);
      await page.setViewportSize({ width, height: width === 390 ? 844 : 768 });
      const f = await formalFixture(request, true, '在途核验');
      const title = '待核验异常' + crypto.randomUUID().slice(0, 6);
      const item = await checked(
        await request.post('/api/exception-pool/items', {
          headers: f.headers,
          data: {
            company_id: f.company.id,
            book_id: f.book.id,
            title,
            category: 'incomplete',
            severity: 'warning',
            priority: 'normal',
            source_ref: '本地合成单据',
            detail: '真实接手核验',
            idempotency_key: crypto.randomUUID(),
          },
        }),
      );
      await page.route(/\/api\/session(?:\?|$)/, async (route) => {
        const url = new URL(route.request().url());
        url.searchParams.set('persona', 'accountant');
        await route.fulfill({ response: await route.fetch({ url: String(url) }) });
      });
      await page.goto('/workspace/documents');
      await page
        .getByRole('button', { name: 'Agent 评测与运营', exact: true })
        .click({ timeout: 18000 });
      await page.locator('.aev select[aria-label="选择账套"]').selectOption(f.book.id);
      await page.getByRole('button', { name: /发起业务调查/ }).click();
      const p = page.locator('.bi-panel');
      await p.getByLabel('目标事项 ID').fill(item.id);
      const completed = page
        .waitForResponse((r) => r.request().method() === 'POST' && r.url().endsWith('/agent/runs'))
        .catch(() => null);
      await p.locator('.bi-form button.primary').click();
      if (takeover) {
        await p.getByRole('button', { name: '人工接管', exact: true }).click({ timeout: 8000 });
        await p.getByLabel('接管原因').fill('转交人工核对');
        const taken = page.waitForResponse((r) => r.url().endsWith('/takeover'));
        await p.getByRole('button', { name: '确认人工接管' }).click();
        const result = await (await taken).json();
        expect(result.run.status).toBe('taken_over');
        await expect(p).toContainText('已人工接管');
        await expect(p.locator('.bi-conclusion')).toHaveCount(0);
        await page.waitForTimeout(5400);
        const fresh = await checked(
          await request.get('/api/agent/runs/' + result.run.id, { headers: f.headers }),
          200,
        );
        expect(fresh.run.status).toBe('taken_over');
        expect(fresh.findings).toHaveLength(0);
      } else {
        expect((await completed)?.status()).toBeLessThan(300);
        await expect(p.locator('.bi-conclusion')).toContainText(title);
        if (mode === 'refresh') {
          await page.route(/\/api\/agent\/runs\/[^/]+$/, (route) =>
            route.fulfill({ status: 403, json: { detail: '模拟权限撤销' } }),
          );
          await p.getByRole('button', { name: '刷新回查' }).click();
        } else {
          await p.getByLabel('期望来源版本').fill('version-2');
        }
        await expect(p.locator('.bi-conclusion')).toHaveCount(0);
        await expect(p).not.toContainText(title);
      }
      await page.screenshot({ path: testInfo.outputPath('result.png'), fullPage: true });
    });
  }
}
