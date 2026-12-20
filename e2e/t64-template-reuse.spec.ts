import { expect, test } from '@playwright/test';
import { independentReviewer, pinReviewer } from './independent-review';

for (const width of [1366, 390]) {
  test('T64 按单位比较并由目标账套另一人审核 ' + width, async ({ page, request }, testInfo) => {
    test.setTimeout(85000);
    await page.setViewportSize({ width, height: width === 390 ? 844 : 768 });
    const { token } = await (await request.get('/api/session?persona=accountant')).json();
    const headers = { Authorization: 'Bearer ' + token };
    const period = '2026-12';
    const scope = async (name: string) => {
      name += crypto.randomUUID().slice(0, 8);
      const company = await request.post('/api/companies', { headers, data: { name, tax_id: '' } });
      expect(company.ok()).toBeTruthy();
      const id = (await company.json()).id;
      const book = await request.post('/api/books', {
        headers,
        data: { company_id: id, name, period },
      });
      expect(book.ok()).toBeTruthy();
      return { id, book: (await book.json()).id, name };
    };
    const source = await scope('出租公司');
    const target = await scope('物业公司');
    const extra = await request.post('/api/books', {
      headers,
      data: { name: target.name + '单独核算', company_id: target.id, period },
    });
    expect(extra.ok()).toBeTruthy();
    const extraId = (await extra.json()).id;
    const template = await request.post('/api/books/' + source.book + '/catalog/templates', {
      headers,
      data: {
        name: '私密名称不可随模板带入',
        business_type: 'reimbursement',
        direction: 'expense',
        category: 'travel',
        lines: [
          { side: 'debit', account_code: '6602.03' },
          { side: 'credit', account_code: '1002' },
        ],
      },
    });
    expect(template.status()).toBe(201);
    await independentReviewer(request, headers, target.book);
    await page.goto('/workspace/firm');
    await page.getByLabel('服务月份', { exact: true }).fill(period);
    await page.getByRole('button', { name: '新增客户', exact: true }).first().click();
    await page.getByRole('combobox', { name: '目标企业', exact: true }).selectOption(target.id);
    await page.getByLabel(/参考同类客户/).selectOption(source.id);
    await expect(page.getByRole('button', { name: '复制为停用候选' })).toBeDisabled();
    await page.getByRole('combobox', { name: '目标账套', exact: true }).selectOption(target.book);
    const diff = page.getByLabel('模板差异');
    await expect(diff).toContainText('6602.03');
    await expect(diff).toContainText('新增');
    await expect(diff).not.toContainText('私密名称');
    await page.screenshot({ path: testInfo.outputPath('compare.png'), fullPage: true });
    await page.getByRole('button', { name: '复制为停用候选' }).click();
    await expect(page.getByText(/新增 1 个停用候选/)).toBeVisible();
    const untouched = await request.get('/api/books/' + extraId + '/catalog', { headers });
    expect((await untouched.json()).templates).toEqual([]);
    const url =
      '/workspace/catalog?' +
      new URLSearchParams({ book: target.book, company: target.id, period, desk: 'templates' });
    await page.goto(url);
    await expect(page.getByText(/不能审核本人复制的模板/)).toBeVisible();
    await expect(page.getByRole('button', { name: '审核并启用' })).toHaveCount(0);
    await pinReviewer(page);
    await page.reload();
    const form = page.getByLabel('复用模板审核');
    await expect(form).toContainText('辅助核算');
    await expect(form).not.toContainText('私密名称');
    const approve = form.getByRole('button', { name: '审核并启用' });
    await expect(approve).toBeDisabled();
    await form.getByLabel('审核意见').fill('核对科目及辅助要求后同意启用');
    await expect(approve).toBeEnabled();
    await approve.scrollIntoViewIfNeeded();
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1),
    ).toBeTruthy();
    await page.screenshot({ path: testInfo.outputPath('review.png') });
    await approve.click();
    await expect(page.getByText('启用 · v2', { exact: true })).toBeVisible();
    const result = await request.get('/api/books/' + target.book + '/catalog', { headers });
    expect((await result.json()).templates).toMatchObject([
      { version: 2, active: true, category: 'travel' },
    ]);
  });
}
