import { expect, test } from '@playwright/test';

for (const [width, height] of [
  [1366, 768],
  [1440, 900],
  [390, 844],
  [360, 800],
]) {
  test('T10 开通与候选复核 ' + width, async ({ page, request }, testInfo) => {
    await page.setViewportSize({ width, height });
    const session = await (await request.get('/api/session?persona=accountant')).json();
    const headers = { Authorization: 'Bearer ' + session.token };
    const period = '2026-12';
    const names = ['试点', '接收', '切换'].map((label) => label + crypto.randomUUID().slice(0, 8));
    const ids: string[] = [];
    const books: string[] = [];
    for (const name of names) {
      const company = await request.post('/api/companies', { headers, data: { name, tax_id: '' } });
      expect(company.ok()).toBeTruthy();
      const id = (await company.json()).id;
      ids.push(id);
      const book = await request.post('/api/books', {
        headers,
        data: { name, company_id: id, period },
      });
      expect(book.ok()).toBeTruthy();
      books.push((await book.json()).id);
    }
    const saved = await request.post('/api/books/' + books[0] + '/catalog/templates', {
      headers,
      data: {
        name: '原企业敏感说明',
        business_type: 'reimbursement',
        direction: 'expense',
        lines: [
          { account_code: '6602.03', side: 'debit' },
          { account_code: '1002', side: 'credit' },
        ],
      },
    });
    expect(saved.status()).toBe(201);
    await page.goto('/workspace/firm');
    await page.getByLabel('服务月份', { exact: true }).fill(period);
    await page.getByRole('button', { name: '新增客户', exact: true }).first().click();
    const panel = page.getByText('查看五岗试点安排', { exact: true });
    await panel.focus();
    await page.keyboard.press('Enter');
    await expect(page.getByText(/另需.*复核/)).toBeVisible();
    expect(
      await page
        .locator('.pilot-roster dd')
        .first()
        .evaluate((node) => parseFloat(getComputedStyle(node).fontSize)),
    ).toBeGreaterThanOrEqual(14);
    const target = page.getByRole('combobox', { name: '目标企业', exact: true });
    const source = page.getByLabel(/参考同类客户/);
    await target.selectOption(ids[1]);
    await source.selectOption(ids[0]);
    const copy = page.getByRole('button', { name: '复制为停用候选' });
    await expect(copy).toBeEnabled();
    await expect(page.getByText(/可参考记账模板 1/)).toBeVisible();
    await target.selectOption(ids[2]);
    await expect(page.getByLabel('复制范围')).toContainText(names[2]);
    await target.selectOption(ids[1]);
    await expect(page.getByLabel('复制范围')).toContainText(names[1]);
    let count = 0;
    await page.route('**/api/firm/onboarding/copy-templates', async (route) => {
      count++;
      await new Promise((resolve) => setTimeout(resolve, 300));
      await route.continue();
    });
    await copy.evaluate((el: HTMLButtonElement) => {
      el.click();
      el.click();
    });
    await expect(page.getByText(/新增 1 个停用候选/)).toBeVisible();
    expect(count).toBe(1);
    await expect(page.getByText('原企业敏感说明')).toHaveCount(0);
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1),
    ).toBeTruthy();
    if (width === 1440) {
      await page.addStyleTag({ content: 'html { font-size: 125% !important; }' });
      expect(
        await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1),
      ).toBeTruthy();
    }
    await page.screenshot({ path: testInfo.outputPath('onboarding.png'), fullPage: true });
    await page.reload();
    await expect(page.getByRole('heading', { name: '客户标准化开通', exact: true })).toBeVisible();
    await expect(page.getByText(/新增 1 个停用候选/)).toHaveCount(0);
    await page.goBack();
    await expect(page.getByRole('heading', { name: '各单位工作安排', exact: true })).toBeVisible();
    for (const i of [1, 2]) {
      const result = await request.get('/api/books/' + books[i] + '/catalog', { headers });
      const templates = (await result.json()).templates;
      expect(templates).toHaveLength(i === 1 ? 1 : 0);
      if (i === 1) expect(templates[0].active).toBe(false);
    }
  });
}
