import { expect, test } from '@playwright/test';
import {
  changeFormalSource,
  openTax,
  reviewTaxPaper,
  taxFullFixture,
  taxPaper,
} from './n04-tax-fixtures';

test.setTimeout(120_000);
test.use({ actionTimeout: 15000 });

for (const width of [1366, 390]) {
  test(`T42 登记后补原件、独立更正、故障不误报未申报 ${width}`, async ({ request, page }, info) => {
    const f = await taxFullFixture(request);
    const paper = await taxPaper(request, f);
    await reviewTaxPaper(request, f, paper);
    await page.setViewportSize({ width, height: 850 });
    const load = () =>
      page.waitForResponse(
        (r) => r.url().includes('/api/tax/filings?') && r.request().method() === 'GET',
      );
    const [loaded, panel] = await Promise.all([load(), openTax(page, f)]);
    expect(loaded.status()).toBe(200);
    const records = panel.getByRole('region', { name: '外部办理记录' });
    const row = records.locator('li').filter({ hasText: 'T42-001' });
    const pdf = (name: string) => ({
      name,
      mimeType: 'application/pdf',
      buffer: Buffer.from('%PDF-1.4\n' + name + '\n%%EOF'),
    });
    const submitted: string[] = [];
    page.on('request', (r) => {
      if (r.url().endsWith('/api/tax/filings') && r.method() === 'POST')
        submitted.push(r.postDataJSON().external_ref);
    });
    await expect(records).toContainText('尚未登记外部办理结果');
    await records.getByLabel('回执或流水号').fill('T42-001');
    await records.getByLabel('办理日期').fill('2026-10-20');
    await records.getByLabel('缴款金额（元）').fill('30.00');
    await records.locator('form input[type=file]').setInputFiles(pdf('first.pdf'));
    await page.route(
      '**/api/tax/filings/*/attachments',
      (route) => route.fulfill({ status: 503, json: { detail: '本地模拟提交附件失败' } }),
      { times: 1 },
    );
    const saved = () =>
      page.waitForResponse(
        (r) => r.url().endsWith('/api/tax/filings') && r.request().method() === 'POST',
      );
    const attached = () =>
      page.waitForResponse(
        (r) => r.url().endsWith('/attachments') && r.request().method() === 'POST',
      );
    // Hold the read-back while the attachment result is uncertain. The write
    // acknowledgement must remain visible, with no stale rows or submit form.
    let release!: () => void;
    const gate = new Promise<void>((resolve) => (release = resolve));
    await page.route(
      '**/api/tax/filings?*',
      async (route) => {
        await gate;
        await route.continue();
      },
      { times: 1 },
    );
    const [registered, interrupted] = await Promise.all([
      saved(),
      attached(),
      records.getByRole('button', { name: /登记.*结果/ }).click(),
    ]);
    expect(registered.status()).toBe(201);
    expect(interrupted.status()).toBe(503);
    await Promise.all([
      expect(row).toContainText('T42-001'),
      (async () => {
        try {
          await expect(records).toContainText('正在读取办理记录');
          const [notice] = await records.getByRole('alert').allTextContents();
          expect(notice).toContain('回执 T42-001 已登记');
          expect(notice).toContain('原件绑定结果待核实');
          await expect(records.locator('form, li')).toHaveCount(0);
          expect(submitted).toEqual(['T42-001']);
        } finally {
          release();
        }
      })(),
    ]);
    await expect(records.getByRole('alert')).toContainText('已登记');
    await expect(row).toContainText('待补原件');
    await records.getByLabel('回执或流水号').fill('T42-001');
    await expect(records.getByRole('button', { name: '登记办理结果' })).toBeDisabled();
    await expect(records).toContainText('同一回执已登记');
    await row.locator('input[type=file]').setInputFiles(pdf('second.pdf'));
    const [supplement] = await Promise.all([
      attached(),
      row.getByRole('button', { name: '补传原件' }).click(),
    ]);
    expect(supplement.status()).toBe(201);
    expect((await supplement.json()).filing_id).toBe((await registered.json()).id);
    await expect(row).toContainText('下载原件 second.pdf');
    expect(submitted).toEqual(['T42-001']);
    await row.getByRole('button', { name: '更正此回执' }).click();
    await records.getByLabel('回执或流水号').fill('T42-002');
    await records.getByLabel('办理日期').fill('2026-10-21');
    await records.getByLabel(/更正原因/).fill('按外部说明更正');
    await records.locator('form input[type=file]').setInputFiles(pdf('corrected.pdf'));
    const [changed, second] = await Promise.all([
      saved(),
      attached(),
      records.getByRole('button', { name: '登记更正结果' }).click(),
    ]);
    expect(changed.status()).toBe(201);
    expect(second.status()).toBe(201);
    const corrected = records.locator('li').filter({ hasText: 'T42-002' });
    await expect(corrected).toContainText('下载原件 corrected.pdf');
    await expect(row).toContainText('历史');
    await expect(row).toContainText('second.pdf');
    await expect(row.getByRole('button', { name: '更正此回执' })).toHaveCount(0);
    expect(submitted).toEqual(['T42-001', 'T42-002']);
    await changeFormalSource(request, f);
    await page.route(
      '**/api/tax/filings?*',
      (route) => route.fulfill({ status: 503, json: { detail: '本地模拟读取失败' } }),
      { times: 1 },
    );
    const [unavailable] = await Promise.all([load(), page.reload()]);
    expect(unavailable.status()).toBe(503);
    const retry = records.getByRole('button', { name: '重新读取办理记录' });
    await expect(retry).toBeVisible();
    await expect(records).not.toContainText(/未申报|尚未登记|T42-002/);
    await expect(records.locator('form')).toHaveCount(0);
    await records.screenshot({ path: info.outputPath('t42-read-error.png') });
    const getFilings = '**/api/tax/filings?*';
    await page.route(getFilings, (route) => route.abort('timedout'), { times: 1 });
    const [timeout] = await Promise.all([
      page.waitForEvent('requestfailed', (r) => r.url().includes('/api/tax/filings?')),
      retry.click(),
    ]);
    expect(timeout.failure()?.errorText).toMatch(/timed.?out/i);
    await expect(retry).toBeVisible();
    await expect(records).not.toContainText(/未申报|尚未登记|T42-002/);
    await expect(records.locator('form')).toHaveCount(0);
    for (const json of [
      { book_id: 'other', period: '2026-10', filings: [] },
      { book_id: f.book.id, period: '2026-10', filings: [{}] },
    ]) {
      await page.route(getFilings, (route) => route.fulfill({ status: 200, json }), { times: 1 });
      const [malformed] = await Promise.all([load(), retry.click()]);
      expect(await malformed.json()).toEqual(json);
      await expect(retry).toBeVisible();
      await expect(records).not.toContainText(/未申报|尚未登记|T42-002/);
      await expect(records.locator('form')).toHaveCount(0);
    }
    const [recovered] = await Promise.all([load(), retry.click()]);
    expect(recovered.status()).toBe(200);
    await expect(corrected).toContainText('下载原件 corrected.pdf');
    await expect(corrected).toContainText('底稿来源已变化');
    const dateLines = await corrected.getByText('2026-10-21', { exact: true }).evaluate((date) => {
      const range = document.createRange();
      range.selectNodeContents(date);
      return range.getClientRects().length;
    });
    expect(dateLines).toBe(1);
    await expect(records).not.toContainText('未申报');
    await expect
      .poll(() => page.evaluate(() => document.documentElement.scrollWidth))
      .toBeLessThanOrEqual(width);
    await records.screenshot({ path: info.outputPath('t42-evidence.png') });
    expect(submitted).toEqual(['T42-001', 'T42-002']);
  });
}
