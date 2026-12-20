import { expect, test, type Page, type Locator } from '@playwright/test';
import { readFile } from 'node:fs/promises';

const companies = /\/api\/firm\/observability\/insights\/companies\?period=/;
async function open(page: Page, width: number) {
  await page.setViewportSize({ width, height: width === 390 ? 844 : 768 });
  await page.goto('/workspace/insights');
  const main = page.locator('main[aria-label="数据看板"]');
  await expect(main.getByLabel('选择会计期间', { exact: true }).first()).toHaveValue(
    /^\d{4}-\d{2}$/,
  );
  await expect(main.locator('.fb-sheet tbody tr').first()).toBeVisible();
  return main;
}
async function download(page: Page, main: Locator) {
  const [file] = await Promise.all([
    page.waitForEvent('download'),
    main.getByRole('button', { name: '导出 CSV' }).click(),
  ]);
  const csv = await readFile(await file.path(), 'utf8');
  expect(csv.startsWith('\uFEFF')).toBeTruthy();
  // These fixtures have single-line names without commas. See unit tests for CSV quoting.
  return csv
    .slice(1)
    .trimEnd()
    .split(/\r?\n/)
    .map((line) => line.split(',').map((s) => s.replace(/^"|"$/g, '')));
}

async function openCompanyDetail(main: Locator, title: Locator) {
  const detailTab = main.getByRole('button', { name: '单位明细', exact: true });
  // A wrapped <label> includes its <option> text, so exact matching fails once the company
  // has more than one book; use the unique label prefix instead.
  const bookPicker = main.getByLabel('选择账套');
  await expect(async () => {
    await detailTab.click();
    await expect(title.or(bookPicker)).toBeVisible({ timeout: 5_000 });
  }).toPass({ timeout: 60_000, intervals: [1_000, 3_000] });
  if (await bookPicker.isVisible().catch(() => false)) {
    const option = bookPicker.locator('option:not([disabled])').first();
    const value = await option.getAttribute('value');
    if (value) await bookPicker.selectOption(value);
  }
  await expect(title).toBeVisible({ timeout: 30_000 });
}

for (const width of [1366, 390]) {
  test('单位明细、单位对比和刷新保持所选单位 ' + width, async ({ page }) => {
    test.setTimeout(120_000);
    const main = await open(page, width);
    const picked = '宁波澄光精密科技有限公司';
    await main.getByLabel('选择会计期间', { exact: true }).fill('2026-10');
    await expect(main.getByLabel('选择会计期间', { exact: true })).toHaveValue('2026-10');
    await expect(
      main.locator('.fb-sheet tbody tr').filter({ hasText: picked }).first(),
    ).toBeVisible();
    const picker = main.getByRole('combobox', { name: '筛选单位' });
    const names = await picker.locator('option').allTextContents();
    expect(names.length).toBeGreaterThan(2);
    await picker.selectOption({ label: picked });
    await expect(main.locator('.fb-sheet tbody')).toContainText(picked);
    // The demo company can acquire extra books over a shared CI database; count the selected
    // company's books in this period instead of assuming a single-book fixture.
    const companyBookCount = await main
      .locator('.fb-sheet tbody tr')
      .filter({ hasText: picked })
      .count();
    expect(companyBookCount).toBeGreaterThan(0);
    const title = main.locator('section[aria-label*="财务情况"] h2');
    await openCompanyDetail(main, title);
    await expect(title).toHaveText(picked, { timeout: 30_000 });
    const details = page.waitForResponse(/insights\/company\?book_id=/);
    await main.getByRole('button', { name: '刷新', exact: true }).first().click();
    await details;
    await expect(title).toHaveText(picked, { timeout: 30_000 });
    await main.getByRole('button', { name: '单位对比', exact: true }).click();
    const rows = main.locator('.firm-insights-compare tbody tr');
    await expect(rows).toHaveCount(companyBookCount);
    await expect(rows.first()).toContainText(picked);
    const csv = await download(page, main);
    expect(csv).toHaveLength(companyBookCount + 1);
    expect(csv[1][0]).toBe(picked);
    await main.getByRole('button', { name: '结账进度', exact: true }).click();
    await main.getByRole('button', { name: /未审核草稿/ }).click();
    await main.getByRole('button', { name: '核对草稿' }).first().click();
    await expect(page).toHaveURL(/filter=pending/);
    await expect(page.getByRole('button', { name: '返回数据看板' })).toBeVisible();
    await page.goBack();
    await expect(picker.locator('option:checked')).toHaveText(picked);
    await expect(main.getByRole('button', { name: /未审核草稿/ })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    await openCompanyDetail(main, title);
    await expect(title).toHaveText(picked, { timeout: 30_000 });
  });
  test('真实接口下载未复核单位不能填零 ' + width, async ({ page }) => {
    const main = await open(page, width);
    await main.getByRole('button', { name: '单位对比', exact: true }).click();
    const pending = main
      .locator('.firm-insights-compare tbody tr')
      .filter({ hasText: '未复核' })
      .first();
    await expect(pending).toBeVisible();
    const label = await pending.locator('td').first().textContent();
    const [header, ...rows] = await download(page, main);
    const row = rows.find((r) => r[0] === label)!;
    expect(row).toBeTruthy();
    expect.soft(row.length).toBe(header.length);
    expect.soft(row[3]).toBe('');
    expect(header).toContain('账套');
    expect(header).toContain('期末现金（元）');
    expect(row[header.indexOf('账套')]).toBeTruthy();
  });
}
test('已复核转未复核时刷新、导出和拒绝下载一致', async ({ page }) => {
  let state = 'reviewed',
    requests = 0;
  await page.route(companies, async (route) => {
    requests++;
    const period = new URL(route.request().url()).searchParams.get('period');
    const known = state === 'reviewed';
    if (state === 'denied')
      return route.fulfill({ status: 403, json: { detail: '无法导出本单位报表' } });
    await route.fulfill({
      json: {
        period,
        rows: [
          {
            company_id: 'local-a',
            book_id: 'book-a',
            book_name: '本地账套',
            company_name: '本地对照单位',
            known,
            report_status: known ? 'reviewed' : 'missing',
            report_version: 1,
            previous_known: true,
            liabilities_cents: 456,
            equity_cents: 123000,
            revenue_cents: 400,
            expenses_cents: 50,
            profit_cents: 350,
            assets_cents: known ? 123456 : 0,
            revenue_delta_cents: 111,
            profit_delta_cents: -222,
            cash_closing_cents: 333,
            receivables_cents: 444,
            payables_cents: 555,
          },
        ],
      },
    });
  });
  const main = await open(page, 1366);
  await main.getByRole('button', { name: '单位对比', exact: true }).click();
  const tr = main.locator('.firm-insights-compare tbody tr').first();
  await expect(tr).toContainText('已复核');
  const before = requests;
  const [header, data] = await download(page, main);
  expect.soft(requests).toBe(before + 1);
  expect.soft(data[3]).toBe('1234.56');
  expect.soft(data[header.indexOf('期末现金（元）')]).toBe('3.33');
  expect.soft(data[header.indexOf('利润环比（元）')]).toBe('-2.22');
  state = 'missing';
  const [resp] = await Promise.all([
    page.waitForResponse(companies),
    main.getByRole('button', { name: '刷新', exact: true }).first().click(),
  ]);
  expect((await resp.json()).rows[0].known).toBe(false);
  await expect.soft(tr).toContainText('未复核');
  const after = await download(page, main);
  expect.soft(after[1][3]).toBe('');
  state = 'denied';
  let downloaded = false;
  page.on('download', () => {
    downloaded = true;
  });
  await main.getByRole('button', { name: '导出 CSV' }).click();
  await expect(main.getByRole('alert').first()).toBeVisible();
  expect(downloaded).toBeFalsy();
  await expect(main.getByRole('button', { name: '导出 CSV' })).toHaveCount(0);
  await expect(main.locator('.firm-insights-compare tbody tr')).toHaveCount(0);
});

test('同名单位按编号筛选，多账套待选，无账套不回退到其他单位', async ({ page }) => {
  let targetCompany = '';
  await page.route(/\/firm\/observability\/insights\?period=/, async (route) => {
    const response = await route.fetch();
    const data = await response.json();
    const row = data.close_matrix.find((r: { book_id: string }) => r.book_id);
    targetCompany = row.company_id;
    data.close_matrix.push({ ...row, book_id: 'fake-book', book_name: '另一套正式账' });
    data.close_matrix.push({ ...row, company_id: 'unopened', book_id: null, book_name: null });
    await route.fulfill({ response, json: data });
  });
  const main = await open(page, 1366);
  const unit = main.getByRole('combobox', { name: '筛选单位' });
  const labels = await unit.locator('option').allTextContents();
  expect(new Set(labels).size).toBe(labels.length);
  // 共享数据库里单位很多；要选被我们注入“第二账套”的那家，而不是第二个选项。
  await unit.selectOption(targetCompany);
  await main.getByRole('button', { name: '单位明细', exact: true }).click();
  const picker = main.getByRole('combobox', { name: '选择账套' });
  await expect(picker).toHaveValue('');
  await expect(picker.locator('option')).toHaveCount(3);
  await picker.selectOption({ index: 1 });
  const title = main.locator('section[aria-label*="财务情况"] h2');
  await expect(title).toBeVisible();
  await main.getByRole('button', { name: '结账进度', exact: true }).click();
  await unit.selectOption('unopened');
  await main.getByRole('button', { name: '单位明细', exact: true }).click();
  await expect(main.getByRole('status').filter({ hasText: '本期无可查看的账套' })).toBeVisible();
  await expect(title).toHaveCount(0);
});
test('下载前报表版本已变，拒绝旧文件并清空旧数据', async ({ page }) => {
  await page.route(companies, async (route) => {
    const response = await route.fetch();
    const data = await response.json();
    if (route.request().url().includes('export=true')) data.rows[0].report_version = 999;
    await route.fulfill({ response, json: data });
  });
  const main = await open(page, 1366);
  await main.getByRole('button', { name: '单位对比', exact: true }).click();
  let files = 0;
  page.on('download', () => files++);
  await main.getByRole('button', { name: '导出 CSV' }).click();
  await expect(main.getByRole('alert')).toContainText('已变动');
  await expect(main.locator('.firm-insights-compare')).toHaveCount(0);
  expect(files).toBe(0);
});
