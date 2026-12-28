import { expect, test } from '@playwright/test';
import { readFile } from 'node:fs/promises';
import { checked } from './formal-books-fixtures';
import { frozenPackageFixture, openArchiveCenter } from './archive-fixtures';

for (const width of [1366, 390]) {
  test('审计迎检包在当前账套独立核对缺件并授权下载 ' + width, async ({ page, request }) => {
    test.setTimeout(200_000);
    const f = await frozenPackageFixture(request);
    const url = '/api/books/' + f.book.id + '/archive';
    const record = await checked(
      await request.post(url, {
        headers: f.headers,
        data: { idempotency_key: 'audit-p2-' + f.tag, reason: '本机核实锁期迎检资料' },
      }),
    );
    await page.setViewportSize({ width, height: 850 });
    const region = await openArchiveCenter(page, f.book.name);
    await region.getByRole('button').filter({ hasText: record.archive_no }).click();
    const action = region.getByRole('button', { name: /下载迎检包/ });
    await expect(action).toHaveCount(0);
    await region.getByRole('button', { name: '检查迎检资料' }).click();
    const preview = region.getByRole('region', { name: '审计迎检资料包' });
    await expect(preview).toContainText('2026-10');
    await expect(preview).toContainText('未登记');
    await expect(action).toHaveText('下载迎检包（含缺件清单）');
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBe(width);
    const [download] = await Promise.all([page.waitForEvent('download'), action.click()]);
    expect(download.suggestedFilename()).toContain(f.book.company_id);
    expect(download.suggestedFilename()).toContain('2026-10');
    const raw = await readFile(await download.path());
    expect(raw.toString('ascii', 0, 2)).toEqual('PK');
    for (const part of [
      'manifest.json',
      'missing.csv',
      'source/formal_books.json',
      'source/formal_vouchers.json',
    ])
      expect(raw.includes(Buffer.from(part))).toBe(true);
    expect(
      (await request.get(url + '/' + record.id + '/audit-pack', { headers: f.finance })).status(),
    ).toBe(403);
    await checked(
      await request.post(url, {
        headers: f.headers,
        data: { idempotency_key: 'audit-p2-next-' + f.tag, reason: '核实新版本拦截过期迎检包' },
      }),
    );
    await action.click();
    await expect(preview.getByRole('alert')).toContainText('最新归档');
    await expect(action).toHaveCount(0);
  });
}
