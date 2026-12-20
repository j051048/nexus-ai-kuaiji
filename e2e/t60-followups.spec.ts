import { expect, test } from '@playwright/test';

for (const width of [1366, 390]) {
  test('T60 发票导入后自动核对，无需二次启动 ' + width, async ({ page, request }, info) => {
    test.setTimeout(90000);
    await page.setViewportSize({ width, height: 844 });
    const { token } = await (await request.get('/api/session?persona=accountant')).json();
    const headers = { Authorization: 'Bearer ' + token };
    const suffix = Date.now().toString().slice(-8);
    const taxId = '91330100CK' + suffix;
    const company = await request.post('/api/companies', {
      headers,
      data: { name: '合成自动核对企业-' + suffix, tax_id: taxId },
    });
    expect(company.status()).toBe(201);
    const created = await request.post('/api/books', {
      headers,
      data: {
        company_id: (await company.json()).id,
        name: '合成自动核对账套-' + suffix,
        period: '2026-10',
      },
    });
    expect(created.status()).toBe(201);
    const book = await created.json();
    await page.goto('/');
    await page.getByRole('button', { name: '导入资料', exact: true }).click({ timeout: 25000 });
    const center = page.getByRole('region', { name: '资料导入中心' });
    await center.getByLabel('办理账套').selectOption(book.id);
    await expect(center.getByLabel('办理账套')).toHaveValue(book.id);
    await center.getByRole('button', { name: /发票清单/ }).click();
    const panel = page.locator('section.invoice-imports');
    const number = '2499200' + Date.now().toString().slice(-11);
    const row = [
      '数电票（增值税普通发票）',
      '',
      number,
      '2026-10-17',
      '合成销售方',
      '913201000000000002',
      '合成购方',
      '913201000000000003',
      '100.00',
      '13.00',
      '113.00',
      '正常',
    ].join(',');
    const csv =
      [
        '发票种类,发票代码,发票号码,开票日期,销方名称,销方纳税人识别号,购方名称,购方纳税人识别号,金额,税额,价税合计,发票状态',
        row,
        row,
        row
          .replace(number, number + '9')
          .replace('913201000000000002', taxId)
          .replace('13.00,113.00', '0.00,100.00'),
      ].join('\n') + '\n';
    await panel
      .getByLabel('选择发票导出表')
      .setInputFiles({ name: '合成自动核对.csv', mimeType: 'text/csv', buffer: Buffer.from(csv) });
    await panel.getByRole('button', { name: '预检文件', exact: true }).click();
    const precheck = panel.getByLabel('发票导入预检结果');
    await expect(precheck).toContainText('待确认');
    await precheck.getByRole('button', { name: '确认导入并勾稽', exact: true }).click();
    await expect(panel.locator('table')).toContainText(number);
    const status = panel.getByRole('status', { name: '本批自动核对' });
    await expect(status).toContainText('核对完成', { timeout: 15000 });
    await expect(status).toContainText('共 3 行');
    await expect(status).toContainText('制单建议 1');
    await expect(status).toContainText('其他未建议 1');
    const current = await request.get('/api/books/' + book.id, { headers });
    expect(current.status()).toBe(200);
    expect((await current.json()).drafts).toHaveLength(0);
    await expect(status).toContainText('重复 1');
    await expect(status).toContainText('未自动制单');
    await status.scrollIntoViewIfNeeded();
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth - innerWidth),
    ).toBeLessThanOrEqual(1);
    await page.screenshot({ path: info.outputPath('invoice-check.png') });
    await page.goto('/workspace/workbench');
    await page
      .getByRole('main', { name: '我的工作' })
      .getByRole('button', { name: '异常池', exact: true })
      .click();
    await page.locator('.ep-book-select select').selectOption(book.id);
    const inspect = page.getByRole('region', { name: '账套巡检' });
    await expect(inspect.locator('[data-inspection="invoice"]')).toContainText('待核对 1');
    await inspect.getByRole('button', { name: '立即复查', exact: true }).click();
    await expect(inspect).toContainText('复查完成');
    await inspect.getByRole('button', { name: '查看重复发票' }).click();
    const detail = page.locator('[aria-label="异常详情"]');
    await expect(detail).toContainText('重复发票');
    const compare = detail.getByRole('region', { name: '重复发票核对' });
    await expect(compare).toContainText('首次导入');
    await expect(compare).toContainText('重复导入');
    await expect(compare).toContainText(number);
    await expect(compare).toContainText('113.00');
    await detail.scrollIntoViewIfNeeded();
    await page.screenshot({ path: info.outputPath('recheck.png') });
    const itemId = await page
      .locator('[data-exception-id]')
      .filter({ hasText: '重复发票' })
      .first()
      .getAttribute('data-exception-id');
    expect(itemId).toBeTruthy();
    await page.goto('/workspace/workbench');
    const desk = page.getByRole('main', { name: '我的工作' });
    await desk.getByRole('button', { name: '税务会计', exact: true }).click();
    const actionRow = desk.locator('[data-desk-key="inspection:' + itemId + '"]');
    await expect(actionRow).toBeVisible({ timeout: 15000 });
    await actionRow.click();
    await expect(page.locator('.ep-book-select select')).toHaveValue(book.id);
    await expect(compare).toContainText(number);
    await expect(page.locator('[aria-label="异常详情"]')).toBeInViewport();
    await page.getByRole('button', { name: '返回岗位队列', exact: true }).click();
    await expect(actionRow).toBeVisible();
  });
}
