import { expect, test } from '@playwright/test';
import { pinPersona } from './n04-tax-fixtures';
import { seedBookId } from './seed-book';

for (const width of [1366, 390]) {
  test('T61 导入错误行可接手并返回原筛选 ' + width, async ({ page, request }, info) => {
    await page.setViewportSize({ width, height: 844 });
    const bookId = await seedBookId(request);
    const auth = await request.get('/api/session?persona=accountant');
    const headers = { Authorization: 'Bearer ' + (await auth.json()).token };
    const result = await request.get('/api/workbench?limit=100', { headers });
    const book = (await result.json()).books.find((b: { id: string }) => b.id === bookId);
    const stamp = 'T61-' + width + '-' + Date.now();
    const created = await request.post('/api/connectors/imports', {
      headers,
      data: {
        company_id: book.company_id,
        book_id: book.id,
        channel: 'tax_invoice_list',
        filename: '差异.csv',
        idempotency_key: stamp,
        content:
          '发票代码,发票号码,开票日期,销方名称,购方名称,金额,税额,价税合计,发票状态\n310001,' +
          stamp +
          ',2026-10-17,合成销方,合成购方,abc,0.00,0.00,正常',
      },
    });
    expect(created.ok(), await created.text()).toBeTruthy();
    const error = (await created.json()).errors[0];
    await pinPersona(page, 'accountant');
    await page.goto('/workspace/workbench');
    const desk = page.getByRole('main', { name: '我的工作' });
    await desk.getByRole('button', { name: '异常池', exact: true }).click();
    await page.locator('.ep-book-select select').selectOption(bookId);
    const search = page.getByLabel('搜索异常');
    await search.fill('row:2');
    await page.locator('.ep-search').getByRole('button', { name: '搜索', exact: true }).click();
    const row = page.locator('[data-exception-id="' + error.exception_item_id + '"]');
    await row.getByRole('button', { name: '查看处理' }).click();
    await page.getByRole('button', { name: '核对导入错误行' }).click();
    const dialog = page.getByRole('dialog', { name: '核对导入错误行' });
    await expect(dialog).toContainText('第 2 行');
    await expect(dialog).toContainText(stamp);
    await expect(dialog.getByText('发票号码', { exact: true })).toBeVisible();
    await expect(dialog).not.toContainText('invoice_number');
    await dialog.getByRole('button', { name: '接管该错误' }).click();
    await expect(dialog).toContainText('已接管该错误行');
    const amount = dialog.getByLabel('更正金额', { exact: true });
    await expect(amount).toHaveValue('abc');
    await amount.fill('50.00');
    await dialog.getByLabel('更正价税合计', { exact: true }).fill('50.00');
    await dialog.getByRole('button', { name: '重试并更正' }).click();
    await expect(dialog).toContainText('更正成功并已登记');
    await page.screenshot({ path: info.outputPath('source-' + width + '.png') });
    await dialog.getByRole('button', { name: '返回并复查' }).click();
    await expect(dialog).toHaveCount(0);
    await expect(search).toHaveValue('row:2');
    await expect(row.getByRole('button', { name: '查看中' })).toBeVisible();
    await page.getByRole('button', { name: '返回岗位队列' }).click();
    await expect(desk).toBeVisible();
  });
}
