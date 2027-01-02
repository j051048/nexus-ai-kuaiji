import { expect, test } from '@playwright/test';
import { pinPersona } from './n04-tax-fixtures';
import { freshInspectionBook } from './seed-book';

for (const width of [1366, 390]) {
  test('原表核对 · 差一分拦截，核对原行后登记草稿 ' + width, async ({ page, request }) => {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 768 });
    const book = await freshInspectionBook(request, '原表核对');
    await pinPersona(page, 'accountant');
    await page.goto('/workspace/workbench?desk=import&book=' + book);
    const center = page.getByRole('region', { name: '资料导入中心' });
    await center.getByRole('button', { name: '原表核对', exact: true }).click();
    const panel = center.getByRole('region', { name: '行业原表核对' });
    const strip = page.getByRole('region', { name: '当前子公司、岗位与会计期间' });
    await expect(strip.getByLabel('当前会计期间')).toHaveValue('2026-10');
    await expect(strip.locator('.workspace-context-lock')).toHaveText(/^(已锁期|未锁期)$/);
    await expect(strip.locator('.workspace-context-company')).not.toContainText('未选择');
    await panel.getByLabel('表格类型').selectOption('taxi');
    const attach = (total: string) =>
      panel.getByLabel('上传原表').setInputFiles({
        name: '收租清单.csv',
        mimeType: 'text/csv',
        buffer: Buffer.from(
          '月租收款表\n日期,单号,车牌号,金额\n2026-10-02,1,川A12345,10.01\n2026-10-03,2,川A12345,8.02\n合计,,,' +
            total,
        ),
      });
    await attach('18.02');
    await expect(panel.getByRole('alert')).toContainText('第 5 行');
    await expect(panel.getByText('登记核对草稿')).toHaveCount(0);
    await panel.getByLabel('上传原表').setInputFiles({
      name: '含税.csv',
      mimeType: 'text/csv',
      buffer: Buffer.from(
        '日期,单号,车牌号,金额,税额\n2026-10-02,1,川A12345,10.01,1.00\n合计,,,10.01,',
      ),
    });
    await expect(panel.getByText('原表合计相符')).toBeVisible();
    await expect(panel.getByRole('alert')).toContainText('未映射');
    await expect(panel.getByRole('alert')).toContainText('不可汇总制单');
    await attach('18.03');
    await expect(panel.getByRole('alert')).toHaveCount(0);
    await expect(panel.getByText('原表合计相符')).toBeVisible();
    await panel.getByText('川A12345').click();
    await expect(panel.getByText('第 4 行', { exact: true })).toBeVisible();
    await expect(panel.getByText('8.02', { exact: true })).toBeVisible();
    await page.evaluate(() => window.scrollTo(0, 0));
    await page.screenshot({
      path: 'tmp_test/fsc-sheets-1227/original-' + width + '.png',
      fullPage: true,
    });
    expect(await panel.evaluate((node) => node.scrollWidth - node.clientWidth)).toBeLessThanOrEqual(
      1,
    );
    // Hold the real write until the pending state is observable. The history
    // button also says “已登记” and must never be taken for a save receipt.
    const endpoint = '/api/fsc/books/' + book + '/original-sheet';
    let resume!: () => void;
    const held = new Promise<void>((resolve) => {
      resume = resolve;
    });
    await page.route(
      '**' + endpoint,
      async (route) => {
        await held;
        await route.continue();
      },
      { times: 1 },
    );
    const saved = page.waitForResponse(
      (response) =>
        new URL(response.url()).pathname === endpoint && response.request().method() === 'POST',
    );
    try {
      await panel.getByRole('button', { name: '登记核对草稿' }).click();
      await expect(panel.getByRole('status').filter({ hasText: '正在登记草稿' })).toBeVisible();
      await expect(panel.getByText(/已登记|已登记过/)).toHaveCount(0);
      await expect(panel.getByRole('button', { name: '登记核对草稿' })).toBeDisabled();
    } finally {
      resume();
    }
    const response = await saved;
    expect(response.ok()).toBeTruthy();
    const receipt = await response.json();
    expect(receipt).toMatchObject({
      book_id: book,
      period: '2026-10',
      total_cents: 1803,
      detail_count: 2,
      registration: { replayed: false, status: 'draft' },
    });
    await expect(panel.getByRole('status').filter({ hasText: '已登记核对草稿' })).toBeVisible();
    await page.reload();
    await center.getByRole('button', { name: '原表核对', exact: true }).click();
    await panel.getByLabel('表格类型').selectOption('taxi');
    const opened = page.waitForResponse(
      (response) =>
        new URL(response.url()).pathname === endpoint && response.request().method() === 'GET',
    );
    await panel.getByRole('button', { name: '查看本月已登记原表' }).click();
    expect(await (await opened).json()).toMatchObject({
      book_id: book,
      period: '2026-10',
      total_cents: 1803,
      registration: { id: receipt.registration.id },
    });
    await expect(panel.getByText('川A12345')).toBeVisible();
    await expect(panel.getByRole('button', { name: '确认原表核对结果' })).toHaveCount(0);
    await expect(panel.getByText(/请另一位有复核权限的会计确认/)).toBeVisible();
    const download = page.waitForEvent('download');
    await panel.getByRole('button', { name: '下载登记原表' }).click();
    const csv = await download;
    const original = await (await import('node:fs/promises')).readFile(await csv.path(), 'utf-8');
    expect(original).toContain('合计,,,18.03');
    expect(original).toContain('2026-10-03,2,川A12345,8.02');
    await panel.getByLabel('查找分组或单号').fill('川A99999');
    await expect(panel.getByText('未找到对应明细')).toBeVisible();
    await panel.getByLabel('查找分组或单号').fill('川A12345');
    await expect(panel.getByText('川A12345')).toBeVisible();
    await panel.getByLabel('表格类型').selectOption('property');
    await expect(panel.getByText('川A12345')).toHaveCount(0);
    await expect(panel.getByText('登记核对草稿')).toHaveCount(0);
  });
}

for (const width of [1366, 390]) {
  test('多表接收 · 只补失败文件并接续当前账套 ' + width, async ({ page, request }) => {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 768 });
    const book = await freshInspectionBook(request, '多表接收');
    await pinPersona(page, 'accountant');
    await page.goto('/workspace/workbench?desk=import&book=' + book);
    await page
      .getByRole('region', { name: '资料导入中心' })
      .getByRole('button', { name: '原表核对', exact: true })
      .click();
    await page.getByRole('button', { name: '多表接收与接续' }).click();
    const panel = page.getByRole('region', { name: '批次接收进度' });
    const sheet = (name: string, data: string) => ({
      name,
      mimeType: 'text/csv',
      buffer: Buffer.from(data),
    });
    const uploads: string[] = [];
    page.on('request', (req) => {
      if (req.method() === 'POST' && req.url().endsWith('/original-sheet')) uploads.push(req.url());
    });
    const fixed = sheet(
      '费用.csv',
      '日期,部门,关联方,金额\n2026-10-04,财务部,乙单位,12.04\n合计,,,12.04',
    );
    await panel
      .getByLabel('同时选择多份原表')
      .setInputFiles([
        sheet('车辆.csv', '日期,单号,车牌号,金额\n2026-10-02,1,川A12345,10.01\n合计,,,10.01'),
        sheet('费用.csv', '日期,部门,关联方,金额\n2026-10-04,财务部,乙单位,12.04\n合计,,,12.05'),
      ]);
    await expect(panel.getByText(/待处理 1 份/)).toBeVisible();
    await expect(panel.getByText(/第 3 行/)).toBeVisible();
    await panel.getByLabel('更换费用.csv').setInputFiles(fixed);
    await expect(panel.getByText(/核对相符 2 笔/)).toBeVisible();
    expect(uploads).toHaveLength(3);
    await expect(panel.getByText(/管理费用/).first()).toBeVisible();
    await panel.getByRole('checkbox', { name: /确认资料属于/ }).check();
    await panel.getByRole('button', { name: '登记已核对原表（2）' }).click();
    await expect(panel.getByText(/待确认原表/).first()).toBeVisible();
    await expect(panel.getByRole('button', { name: /打开核对/ })).toHaveCount(2);
    expect(uploads).toHaveLength(5);
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1),
    ).toBeTruthy();
  });
}
