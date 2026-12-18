import { mkdirSync } from 'node:fs';
import { expect, test } from '@playwright/test';
import { checked } from './formal-fixtures';
import { investigationBankFixture } from './investigation-bank-fixture';

for (const [device, viewport] of [
  ['desktop', { width: 1365, height: 900 }],
  ['mobile', { width: 390, height: 844 }],
] as const) {
  test(`${device} 从银行未匹配回单发起业务调查、人工确认生成草稿单并返回原回单`, async ({
    page,
    request,
  }) => {
    test.setTimeout(180_000);
    await page.setViewportSize(viewport);
    const { f, receiptId, item } = await investigationBankFixture(request);

    await page.goto(
      `/workspace/writeoff?book=${encodeURIComponent(f.book.id)}&company=${encodeURIComponent(
        f.company.id,
      )}&period=2026-10`,
    );
    const row = page.locator(`[data-investigation-row="receipt:${receiptId}"]`);
    await expect(row).toBeVisible({ timeout: 20_000 });
    await row.getByRole('button', { name: '发起调查', exact: true }).click();
    const dialog = page.getByRole('dialog', { name: '业务调查', exact: true });
    await expect(dialog).toBeVisible();

    const conclusion = dialog.getByRole('region', { name: '调查结论' });
    await expect(conclusion).toContainText('可生成核销草稿单（待人工确认）', {
      timeout: 20_000,
    });
    await expect(conclusion).toContainText('不自动确认核销');
    await expect(dialog.getByRole('region', { name: '差异' })).toContainText('唯一候选匹配');
    await expect(dialog.getByRole('region', { name: '未检查范围' })).toContainText(
      '未检查线下合同',
    );
    const owner = dialog.getByRole('region', { name: '责任人与下一步' });
    await expect(owner).toContainText('责任');
    await expect(owner).toContainText('下一步');
    await expect(owner).toContainText('预览写动作并由人工明确确认');

    const evidence = dialog.getByRole('region', { name: '证据' });
    const evidenceButton = evidence.getByRole('button').first();
    await evidenceButton.click();
    await expect(evidence.locator('.bi-evidence-detail').first()).toBeVisible();
    await expect(evidence).toContainText('版本');

    // 调查本身只读：结论出现后核销单仍为 0，草稿只能在人工预览并明确确认后生成。
    const before = await checked(
      await request.get(`/api/writeoff/overview?book_id=${f.book.id}`, {
        headers: f.headers,
      }),
      200,
    );
    expect(before.orders).toHaveLength(0);
    expect(before.receipts.find((r: { id: string }) => r.id === receiptId).state).toBe('unmatched');

    await dialog.getByRole('button', { name: '预览写动作（不执行）' }).click();
    await expect(dialog.getByText('待生成核销草稿单（预览，不写账）')).toBeVisible({
      timeout: 15_000,
    });
    const confirmButton = dialog.getByRole('button', { name: '人工确认并生成核销草稿单' });
    await expect(confirmButton).toBeDisabled();
    await dialog.getByRole('checkbox').check();
    await expect(confirmButton).toBeEnabled();
    const afterPreview = await checked(
      await request.get(`/api/writeoff/overview?book_id=${f.book.id}`, {
        headers: f.headers,
      }),
      200,
    );
    expect(afterPreview.orders).toHaveLength(0);

    mkdirSync('tmp_test/fsc-opt/20261216-opt11-investigation/screenshots', { recursive: true });
    await page.screenshot({
      path: `tmp_test/fsc-opt/20261216-opt11-investigation/screenshots/opt11-${device}-preview.png`,
      fullPage: true,
    });

    const confirmResp = page.waitForResponse(
      (response) =>
        /\/api\/agent\/actions\/[^/]+\/confirm$/.test(new URL(response.url()).pathname) &&
        response.ok(),
    );
    await confirmButton.click();
    await confirmResp;
    await expect(dialog.getByLabel('执行回执')).toBeVisible({ timeout: 15_000 });
    await expect(dialog.getByLabel('执行回执')).toContainText('成功（幂等保存）');
    await expect(dialog.getByLabel('执行回执')).toContainText('建议 pending');
    await expect(dialog.getByLabel('执行回执')).toContainText('核销 open');
    await expect(dialog.getByLabel('执行回执')).toContainText('1200.00');

    const afterConfirm = await checked(
      await request.get(`/api/writeoff/overview?book_id=${f.book.id}`, {
        headers: f.headers,
      }),
      200,
    );
    expect(afterConfirm.orders).toHaveLength(1);
    expect(afterConfirm.orders[0].suggestion_status).toBe('pending');
    expect(afterConfirm.orders[0].writeoff_status).toBe('open');
    expect(afterConfirm.receipts.find((r: { id: string }) => r.id === receiptId).state).toBe(
      'unmatched',
    );
    const itemState = await checked(
      await request.get(`/api/subledger/items/${item.id}/workspace?book_id=${f.book.id}`, {
        headers: f.headers,
      }),
      200,
    );
    expect(itemState.item.remaining_cents).toBe(120000);

    await page.screenshot({
      path: `tmp_test/fsc-opt/20261216-opt11-investigation/screenshots/opt11-${device}-receipt.png`,
      fullPage: true,
    });

    await dialog.getByRole('button', { name: '返回原事项', exact: true }).first().click();
    await expect(dialog).toHaveCount(0);
    await expect(page).toHaveURL(/\/workspace\/writeoff/);
    await expect(row).toBeVisible();
    await expect(row).toBeFocused();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(
      true,
    );
    await page.screenshot({
      path: `tmp_test/fsc-opt/20261216-opt11-investigation/screenshots/opt11-${device}-return.png`,
      fullPage: true,
    });
  });
}
