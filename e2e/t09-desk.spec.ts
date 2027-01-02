import { monthlyFixture } from './formal-fixtures';
import { readFile } from 'node:fs/promises';
import { expect, test } from '@playwright/test';
import { checked, formalFixture } from './formal-books-fixtures';
import { pinPersona } from './n04-tax-fixtures';

for (const width of [1366, 390]) {
  test(`${width} T+ 凭证接收与记账分开核对`, async ({ page, request }) => {
    test.setTimeout(120000);
    await page.setViewportSize({ width, height: width === 390 ? 844 : 768 });
    const f = await formalFixture(request, false, '凭证复核下载');
    const batch = await checked(
      await request.post('/api/tplus/export-batches', {
        headers: f.reviewer,
        data: { book_id: f.book.id, dataset: 'vouchers', idempotency_key: crypto.randomUUID() },
      }),
    );
    await pinPersona(page, 'reviewer');
    await page.goto('/workspace/documents');
    await page
      .getByRole('button', { name: '主账设置与 T+ 交接', exact: true })
      .click({ timeout: 20000 });
    await page.locator('.tp select').first().selectOption(f.book.id);
    const relief = page.getByRole('region', { name: '复核岗位交接' });
    await relief.getByRole('button', { name: '请假替补' }).click();
    await expect(relief).toContainText('请假前先申请，批准后再交接');
    await expect(relief).toContainText('不能代办付款审批、单据凭证复核或档案导出');
    await expect(relief.getByRole('alert')).toHaveCount(0);
    await expect(relief.getByText('正在核对替补资格…')).toHaveCount(0);
    await expect(relief.getByRole('button', { name: '批准替补' })).toHaveCount(0);
    await relief.getByRole('button', { name: '请假替补' }).click();
    await page.getByRole('button', { name: '回执登记', exact: true }).click();
    await page.getByLabel('选择导出批次', { exact: false }).selectOption(batch.batch.id);
    await page.getByLabel('回执引用', { exact: true }).fill('合成回执一');
    const receipt = [
      '批次编号,批次版本,内容指纹,对象键,外部引用,借方金额,贷方金额,期末余额,回执状态,回执说明',
      ...batch.items.map(
        (r: { item_key: string; debit_cents: number; credit_cents: number }, i: number) =>
          [
            batch.batch.id,
            1,
            batch.content.content_sha256,
            r.item_key,
            '记-00' + (i + 1),
            (r.debit_cents / 100).toFixed(2),
            (r.credit_cents / 100).toFixed(2),
            '',
            '成功',
            '',
          ].join(','),
      ),
    ].join('\n');

    const panel = page.getByRole('region', { name: '凭证交接进度' });
    await expect(panel.getByText('已导出', { exact: true }).first()).toBeVisible();
    for (const state of ['已接收', '已记账']) {
      await page.getByLabel('回执引用', { exact: true }).fill('本机核对' + state);
      await page.getByLabel('选择回执文件').setInputFiles({
        name: 'receipt.csv',
        mimeType: 'text/csv',
        buffer: Buffer.from(receipt.replaceAll('成功', state)),
      });
      await expect(page.getByLabel('回执 CSV 内容', { exact: true })).toHaveValue(
        new RegExp(state),
      );
      const saved = page.waitForResponse(
        (r) => r.url().includes('/receipts') && r.request().method() === 'POST',
      );
      await page.getByRole('button', { name: '提交回执（逐分核对）' }).click();
      await checked(await saved);
      await expect(panel.getByText(state, { exact: true })).toHaveCount(batch.items.length);
    }
    await panel.scrollIntoViewIfNeeded();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
      width + 1,
    );
    await page.screenshot({ path: 'tmp_test/t09-' + width + '.png' });
  });
}

for (const width of [1366, 390]) {
  test(String(width) + ' 账表读回空白模板与一分钱差异', async ({ page, request }) => {
    test.setTimeout(120000);
    const f = await monthlyFixture(request);
    await page.setViewportSize({ width, height: 844 });
    await pinPersona(page, 'accountant');
    await page.goto('/workspace/documents');
    await page
      .getByRole('button', { name: '主账设置与 T+ 交接', exact: true })
      .click({ timeout: 20000 });
    await page.locator('.tp select').first().selectOption(f.book.id);
    await page.getByText('T+ 六表核对', { exact: true }).click();
    const panel = page.getByRole('region', { name: 'T+ 六表核对' });
    const file = page.waitForEvent('download');
    await panel.getByRole('button', { name: '下载六表核对模板' }).click();
    const data = await readFile(await (await file).path(), 'utf8');
    const lines = data.trim().split(/\r?\n/);
    expect(lines.length).toBeGreaterThan(15);
    expect(lines.slice(1).every((x) => x.endsWith(','))).toBe(true);
    await panel.getByLabel('选择核对文件').setInputFiles({
      name: '读回.csv',
      mimeType: 'text/csv',
      buffer: Buffer.from(
        lines.map((l, i) => (i === 0 ? l : l + (i === 1 ? '0.01' : '0.00'))).join('\n'),
      ),
    });
    await panel.getByRole('button', { name: '上传核对' }).click();
    await expect(panel.getByText(/第2行 科目余额表 .*差额/).first()).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
      width + 1,
    );
    await panel.locator('.me-result').scrollIntoViewIfNeeded();
    await page.screenshot({ path: 'tmp_test/t09-check-' + width + '.png' });
  });
}
