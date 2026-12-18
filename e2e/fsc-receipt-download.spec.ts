import { createHash } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import { expect, test } from '@playwright/test';
import { checked, formalFixture } from './formal-books-fixtures';
import { pinPersona } from './n04-tax-fixtures';

for (const width of [1366, 390]) {
  test(`${width} T+ 凭证快照下载逐字节核对并在拒绝时清空`, async ({ page, request }) => {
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
      .getByRole('button', { name: '账务权威与 T+ 导出', exact: true })
      .click({ timeout: 20000 });
    await page.locator('.tp select').first().selectOption(f.book.id);
    await page.locator('.tp').getByRole('button', { name: '导出批次', exact: true }).click();
    await page.locator('.tp').getByRole('button', { name: '查看详情', exact: true }).click();
    await expect(page.getByLabel('导出文件内容')).toBeVisible();
    const button = page.getByRole('button', { name: '下载 CSV v1', exact: true });
    await expect(button).toBeVisible();
    const downloaded = page.waitForEvent('download');
    await button.click();
    const file = await downloaded;
    const bytes = await readFile(await file.path());
    expect(file.suggestedFilename()).toBe(batch.content.filename);
    expect(createHash('sha256').update(bytes).digest('hex')).toBe(batch.content.content_sha256);
    expect(bytes.toString('utf8')).toBe(batch.content.content);
    await page.route('**/api/tplus/export-batches/' + batch.batch.id + '?version=1', (r) =>
      r.fulfill({ status: 403, json: { detail: '模拟下载前撤权' } }),
    );
    await button.click();
    await expect(page.getByLabel('导出文件内容')).toHaveCount(0);
    await expect(button).toHaveCount(0);
  });
}
