import { test, expect } from '@playwright/test';
import { checked } from './formal-fixtures';
import { investigationBankFixture } from './investigation-bank-fixture';
import { pinPersona } from './n04-tax-fixtures';

for (const width of [1366, 390]) {
  test(`${width} V11 调查、预览、刷新和确认迟到均不能复活旧材料`, async ({ page, request }) => {
    test.setTimeout(180_000);
    await page.setViewportSize({ width, height: width === 390 ? 844 : 768 });
    const { f, receiptId } = await investigationBankFixture(request);
    await pinPersona(page, 'accountant');
    await page.goto('/workspace/documents');
    await page
      .getByRole('button', { name: 'Agent 评测与运营', exact: true })
      .click({ timeout: 18000 });
    await page.locator('.aev select[aria-label="选择账套"]').selectOption(f.book.id);
    await page.getByRole('button', { name: /发起业务调查/ }).click();
    const p = page.locator('.bi-panel');
    await p.getByLabel('调查类型').selectOption('bank_unmatched');
    const id = p.getByLabel('目标事项 ID');
    const start = p.locator('.bi-form button.primary');
    const preview = p.getByRole('button', { name: '预览写动作（不执行）' });
    const confirm = p.getByRole('button', { name: '人工确认并生成核销草稿单' });
    for (const stage of ['run', 'preview', 'refresh', 'confirm']) {
      await id.fill(receiptId);
      if (stage !== 'run') {
        await start.click();
        await expect(preview).toBeEnabled({ timeout: 22000 });
      }
      if (stage === 'confirm' || stage === 'refresh') {
        await preview.click();
        await expect(confirm).toBeDisabled();
        await p.getByRole('checkbox').check();
        await expect(confirm).toBeEnabled();
      }
      const url =
        stage === 'run'
          ? /\/api\/agent\/runs$/
          : stage === 'preview'
            ? /\/actions\/preview$/
            : stage === 'refresh'
              ? /\/agent\/runs\/[^/?]+$/
              : /\/actions\/[^/]+\/confirm$/;
      // Delay only delivery of the real server response. A confirmed draft may already exist.
      let release!: () => void;
      let observed!: (status: number) => void;
      let settled!: () => void;
      const ready = new Promise<number>((resolve) => {
        observed = resolve;
      });
      const hold = new Promise<void>((resolve) => {
        release = resolve;
      });
      const finished = new Promise<void>((resolve) => {
        settled = resolve;
      });
      await page.route(
        url,
        async (route) => {
          const response = await route.fetch();
          observed(response.status());
          await hold;
          try {
            await route.fulfill({ response });
          } finally {
            settled();
          }
        },
        { times: 1 },
      );
      await (
        stage === 'run'
          ? start
          : stage === 'preview'
            ? preview
            : stage === 'refresh'
              ? p.getByRole('button', { name: '刷新回查' })
              : confirm
      ).click();
      try {
        const status = await ready;
        expect(status).toBeGreaterThanOrEqual(200);
        expect(status).toBeLessThan(300);
        await id.fill('different-' + stage);
      } finally {
        release();
      }
      await finished;
      await expect(p.locator('.bi-run-meta,.bi-conclusion')).toHaveCount(0);
      await expect(confirm).toHaveCount(0);
      await expect(start).toBeEnabled();
      const actual = await checked(
        await request.get('/api/writeoff/overview?book_id=' + f.book.id, { headers: f.headers }),
        200,
      );
      expect(actual.orders).toHaveLength(stage === 'confirm' ? 1 : 0);
      if (stage === 'confirm') {
        expect(actual.orders[0].suggestion_status).toBe('pending');
        expect(actual.orders[0].writeoff_status).toBe('open');
      }
    }
  });
}
