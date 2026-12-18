import { mkdirSync } from 'node:fs';
import { expect, test, type APIRequestContext, type Page } from '@playwright/test';
import { checked } from './formal-fixtures';
import { pinPersona, reviewTaxPaper, taxFullFixture, taxPaper } from './n04-tax-fixtures';

const OUTPUT = 'tmp_test/fsc-saas-v2/20261217-v2/fix04/browser';
mkdirSync(OUTPUT, { recursive: true });
test.describe.configure({ timeout: 180_000 });

type Fixture = Awaited<ReturnType<typeof taxFullFixture>>;

async function openTaxFacts(page: Page, f: Fixture) {
  await page.goto(
    `/workspace/documents?book=${encodeURIComponent(f.book.id)}&company=${encodeURIComponent(
      f.company.id,
    )}&period=2026-10`,
  );
  await expect(page.getByRole('heading', { name: '单据工作台', exact: true })).toBeVisible({
    timeout: 30_000,
  });
  const book = page.locator('.dw-book select');
  await expect(book).toBeEnabled({ timeout: 30_000 });
  await expect(book.locator(`option[value="${f.book.id}"]`)).toHaveCount(1, {
    timeout: 30_000,
  });
  await book.selectOption(f.book.id);
  await page
    .getByRole('navigation', { name: '台账分区', exact: true })
    .getByRole('button', { name: '税务工作台与政策库', exact: true })
    .click();
  const tabs = page.getByRole('group', { name: '税务工作台分区', exact: true });
  await expect(tabs).toBeVisible({ timeout: 30_000 });
  const epBook = page.locator('.ep-book-select select');
  await expect(epBook).toHaveCount(1, { timeout: 30_000 });
  await epBook.selectOption(f.book.id);
  await tabs.getByRole('button', { name: '税款事实', exact: true }).click();
  const vat = page.locator('[data-tax-fact-kind="vat"]');
  await expect(vat).toBeVisible({ timeout: 30_000 });
  return vat;
}

async function prepareTaxState(request: APIRequestContext) {
  const f = await taxFullFixture(request);
  const paper = await taxPaper(request, f);
  await reviewTaxPaper(request, f, paper);
  const template = await checked(
    await request.post('/api/tax-workbench/templates', {
      headers: f.headers,
      data: {
        book_id: f.book.id,
        template_key: `vat-fix04-${crypto.randomUUID().slice(0, 8)}`,
        tax_kind: 'vat',
        name: '增值税申报表（FIX04 合成模板）',
        effective_from: '2026-01',
        total_line_code: 'VAT-TOTAL',
        lines: [
          {
            code: 'OUTPUT-NET',
            label: '应征增值税不含税销售额（销项）',
            source: 'output_net',
            sign: 1,
          },
          { code: 'VAT-TOTAL', label: '本期应纳税额合计', source: 'tax', sign: 1 },
        ],
        citation: 'FIX04 合成测试模板，依据内部申报口径文档',
        reason: '建立 FIX04 合成增值税申报模板',
      },
    }),
  );
  await checked(
    await request.post('/api/tax-workbench/bases', {
      headers: f.headers,
      data: {
        book_id: f.book.id,
        tax_kind: 'vat',
        name: 'FIX04 增值税月报口径',
        filing_cycle: 'monthly',
        template_id: template.template.id,
        applicable_from: '2026-01',
        reason: 'FIX04 合成申报口径',
        policy_entry_ids: [],
      },
    }),
  );
  const draft = await checked(
    await request.post('/api/tax-workbench/returns', {
      headers: f.headers,
      data: { book_id: f.book.id, tax_kind: 'vat', reason: 'FIX04 生成申报表草稿' },
    }),
  );
  expect(draft.return.total_cents).toBe(3000);
  const confirmed = await checked(
    await request.post(`/api/tax-workbench/returns/${draft.return.id}/confirm`, {
      headers: f.reviewer,
      data: {
        book_id: f.book.id,
        expected_version: draft.return.version_no,
        confirmed: true,
        note: 'FIX04 独立确认申报表',
      },
    }),
    200,
  );
  const receipt = await checked(
    await request.post('/api/tax-workbench/receipts', {
      headers: f.headers,
      data: {
        book_id: f.book.id,
        return_id: confirmed.return.id,
        receipt_type: 'payment',
        external_ref: 'FIX04-UI-PAY-0001',
        occurred_at: confirmed.return.confirmed_at.slice(0, 10),
        amount: '15.00',
        note: 'FIX04 合成缴款回执',
        confirmed: true,
      },
    }),
  );
  await checked(
    await request.post('/api/tax-workbench/receipts/verify', {
      headers: f.reviewer,
      data: {
        book_id: f.book.id,
        receipt_id: receipt.receipt.id,
        decision: 'verified',
        confirmed: true,
        note: 'FIX04 独立核验缴款回执',
      },
    }),
    200,
  );
  const outflow = await checked(
    await request.post('/api/subledger/bank-lines', {
      headers: f.reviewer,
      data: {
        book_id: f.book.id,
        line_date: '2026-10-20',
        description: 'FIX04 合成缴款支出流水',
        amount: '-15.00',
      },
    }),
  );
  const inflow = await checked(
    await request.post('/api/subledger/bank-lines', {
      headers: f.reviewer,
      data: {
        book_id: f.book.id,
        line_date: '2026-10-19',
        description: 'FIX04 合成同额收入流水',
        amount: '15.00',
      },
    }),
  );
  const short = await checked(
    await request.post('/api/subledger/bank-lines', {
      headers: f.reviewer,
      data: {
        book_id: f.book.id,
        line_date: '2026-10-18',
        description: 'FIX04 合成金额不符支出流水',
        amount: '-8.00',
      },
    }),
  );
  return { ...f, receipt, outflow, inflow, short };
}

for (const viewport of [
  { width: 1366, height: 900, name: 'desktop' },
  { width: 390, height: 844, name: 'mobile' },
]) {
  test(`FIX04 ${viewport.name} 从缴款差异直达原流水核对方向并返回清单`, async ({
    page,
    request,
  }) => {
    test.setTimeout(180_000);
    await pinPersona(page, 'reviewer');
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
    const f = await prepareTaxState(request);
    const errors: string[] = [];
    page.on('pageerror', (error) => errors.push(error.message));
    const vat = await openTaxFacts(page, f);
    await expect(vat).toContainText('已核验缴款 0 分');
    const receiptRow = vat.locator('li.tw-row').filter({ hasText: 'FIX04-UI-PAY-0001' });
    await expect(receiptRow).toBeVisible();
    await page.screenshot({ path: `${OUTPUT}/${viewport.name}-01-facts.png`, fullPage: true });

    const bankInput = receiptRow.getByLabel('银行流水行编号', { exact: true });
    await bankInput.fill(f.inflow.id);
    await receiptRow.getByRole('button', { name: '核验资金到账', exact: true }).click();
    await expect(page.locator('.dw-notice.tw-danger[role="alert"]').first()).toContainText(
      '收入方向（正数）',
    );
    await expect(vat).toContainText('已核验缴款 0 分');

    await receiptRow.getByRole('button', { name: '核对原流水（直达）', exact: true }).click();
    const source = page.getByLabel('缴款资金原流水核对', { exact: true });
    await expect(source).toBeVisible({ timeout: 30_000 });
    await expect(source).toContainText('收入方向（正数）不能证明缴款');
    const inflowRow = source.locator(`[data-bank-line-id="${f.inflow.id}"]`);
    await expect(inflowRow).toContainText('收入方向（正数），不能证明缴款');
    await expect(inflowRow.getByRole('button', { name: '采用该流水并返回清单' })).toBeDisabled();
    const shortRow = source.locator(`[data-bank-line-id="${f.short.id}"]`);
    await expect(shortRow).toContainText('与缴款回执金额差');
    await expect(shortRow.getByRole('button', { name: '采用该流水并返回清单' })).toBeDisabled();
    const outflowRow = source.locator(`[data-bank-line-id="${f.outflow.id}"]`);
    await expect(outflowRow).toContainText('支出（流出）');
    await expect(outflowRow.getByRole('button', { name: '采用该流水并返回清单' })).toBeEnabled();
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1),
    ).toBe(true);
    await page.screenshot({
      path: `${OUTPUT}/${viewport.name}-02-source-lines.png`,
      fullPage: true,
    });
    await outflowRow.getByRole('button', { name: '采用该流水并返回清单', exact: true }).click();
    await expect(source).toBeHidden();
    await expect(receiptRow).toContainText(`已选流水：${f.outflow.id}`);
    const verifyButton = receiptRow.getByRole('button', { name: '核验资金到账', exact: true });
    await expect(verifyButton).toBeEnabled();
    const verified = page.waitForResponse(
      (r) =>
        r.url().includes('/api/tax-workbench/receipts/verify-fund') &&
        r.request().method() === 'POST',
    );
    await verifyButton.click();
    expect((await verified).status()).toBe(200);
    await expect(vat).toContainText('已核验缴款 1500 分');
    await expect(page.locator('.dw-notice.tw-ok').first()).toContainText('已记录');
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1),
    ).toBe(true);
    await page.screenshot({
      path: `${OUTPUT}/${viewport.name}-03-verified.png`,
      fullPage: true,
    });
    expect(errors).toEqual([]);
  });
}
