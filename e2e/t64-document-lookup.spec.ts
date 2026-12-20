import { expect, test } from '@playwright/test';
import { pinPersona } from './n04-tax-fixtures';

for (const width of [1366, 390]) {
  test('T64 按单号查找、区分同号单位并直接核对原单 ' + width, async ({ page, request }, info) => {
    await page.setViewportSize({ width, height: 844 });
    const stamp = crypto.randomUUID().slice(0, 8);
    const session = await (await request.get('/api/session?persona=accountant')).json();
    const headers = { Authorization: 'Bearer ' + session.token };
    const items = [];
    for (const unit of ['甲', '乙']) {
      const name = '查单' + unit + stamp;
      const result = await request.post('/api/books', {
        headers,
        data: { name, period: '2029-02' },
      });
      expect(result.status(), await result.text()).toBe(201);
      const book = await result.json();
      const response = await request.post('/api/books/' + book.id + '/documents', {
        headers,
        data: {
          document_type: 'income_confirmation',
          document_date: '2029-02-12',
          summary: name + '待核对',
          counterparty: '查单客户',
          lines: [
            { summary: '应收', account_code: '1122', direction: 'debit', amount: '100.00' },
            { summary: '收入', account_code: '6001', direction: 'credit', amount: '100.00' },
          ],
        },
      });
      expect(response.status(), await response.text()).toBe(201);
      items.push({ name, book, doc: await response.json() });
    }
    expect(items[0].doc.document_no).toBe(items[1].doc.document_no);
    await pinPersona(page, 'accountant');
    await page.goto('/workspace/workbench');
    const open = page.getByRole('button', { name: '查找子公司与工作入口', exact: true });
    const palette = page.getByRole('dialog', { name: '快速进入工作' });
    const search = palette.getByLabel('查找企业或工作入口');
    const detail = page.getByRole('region', { name: '单据详情', exact: true });
    for (const item of items) {
      await open.click();
      await expect(search).toHaveValue('');
      await search.fill(item.doc.document_no);
      await expect(palette.getByRole('heading', { name: '授权单位的业务单据' })).toBeVisible();
      await expect(palette).not.toContainText('查单客户');
      await expect(palette).not.toContainText('待核对');
      await page.screenshot({ path: info.outputPath('lookup-' + width + '.png') });
      await palette.getByRole('button').filter({ hasText: item.name }).click();
      await expect(palette).toHaveCount(0);
      await expect(detail).toContainText(item.name + '待核对');
      await expect(detail.getByText(item.name, { exact: true })).toBeVisible();
      await expect(detail).toBeInViewport();
      await expect(detail.getByText(item.name, { exact: true })).toBeInViewport();
      await page.screenshot({ path: info.outputPath('detail-' + width + '.png') });
    }
    await open.click();
    await search.fill(items[0].doc.document_no);
    await expect(palette).toContainText(items[0].name);
    const before = items[0];
    const revision = await request.patch(
      '/api/books/' + before.book.id + '/documents/' + before.doc.id,
      {
        headers,
        data: { expected_version: before.doc.version, summary: before.name + '已改版' },
      },
    );
    expect(revision.ok(), await revision.text()).toBeTruthy();
    await palette.getByRole('button').filter({ hasText: before.name }).click();
    await expect(
      page.getByRole('alert').filter({ hasText: '单据版本或账套已变化，请重新查找' }),
    ).toBeInViewport();
    await expect(detail).toHaveCount(0);
    await open.click();
    await search.fill(before.doc.document_no);
    await palette.getByRole('button').filter({ hasText: before.name }).click();
    await expect(detail).toContainText(before.name + '已改版');
    await open.click();
    await search.fill(before.doc.document_no);
    await expect(palette).toContainText(items[0].name);
    await search.fill('2029');
    await expect(palette).not.toContainText('授权单位的业务单据');
    await search.fill(items[0].doc.document_no);
    await expect(palette).toContainText(items[0].name);
    await page.route('**/api/documents/lookup', (route) =>
      route.fulfill({ status: 403, json: { detail: '本次权限已撤回' } }),
    );
    await search.fill('202902-9999');
    await expect(palette).toHaveCount(0);
    await expect(detail).toHaveCount(0);
  });
}
