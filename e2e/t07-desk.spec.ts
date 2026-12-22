import { execFileSync } from 'node:child_process';
import { test, expect } from '@playwright/test';
import { pinPersona } from './n04-tax-fixtures';
import { checked, formalFixture } from './formal-books-fixtures';
for (const width of [1366, 390]) {
  test('底稿、仓库和卡片入口 ' + width, async ({ page, request }) => {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 768 });
    test.setTimeout(90000);
    const f = await formalFixture(request, true, '配件核对');
    const id = f.book.id;
    const ledger = await checked(
      await request.get('/api/books/' + id + '/ledger', { headers: f.headers }),
      200,
    );
    for (const [code, name, category, normal] of [
      ['6602', '折旧费用', 'expense', 'debit'],
      ['1602', '累计折旧', 'asset', 'credit'],
      ['1403', '原材料', 'asset', 'debit'],
      ['1601', '固定资产', 'asset', 'debit'],
    ])
      await checked(
        await request.post('/api/opening/accounts', {
          headers: f.headers,
          data: {
            ledger_id: ledger.id,
            code,
            name,
            category,
            normal_balance: normal,
            effective_from: '2026-01',
            reason: '合成计价测试',
          },
        }),
      );
    await pinPersona(page, 'accountant');
    await page.goto('/');
    const home = page.getByRole('main', { name: '我的工作' });
    await home.getByText('按流程办理', { exact: true }).click();
    await home
      .getByRole('navigation', { name: '财务模块' })
      .getByRole('button', { name: '总账', exact: true })
      .click();
    await home.getByLabel('模块账套').selectOption(id);
    await home.getByRole('button', { name: '导入资料', exact: true }).click();
    const panel = page.getByRole('region', { name: '资料导入中心' });
    const selectedBook = panel.getByLabel('办理账套');
    await selectedBook.selectOption(id);
    const strip = page.getByRole('region', { name: '当前子公司、岗位与会计期间' });
    await expect.soft(strip.getByText('未选择账套')).toBeHidden();
    await expect.soft(strip.getByLabel('当前办理子公司')).toBeHidden();
    await selectedBook.selectOption('');
    await expect(strip.getByLabel('当前办理子公司')).toBeVisible();
    await selectedBook.selectOption(id);
    await expect(selectedBook).toHaveValue(id);
    const nav = panel.getByRole('navigation', { name: '选择资料类型' });
    await panel
      .getByRole('navigation', { name: '后续办理' })
      .getByText('资产与仓储记录', { exact: true })
      .click();
    await panel.getByText('配件收发存核对', { exact: true }).click();
    const download = page.waitForEvent('download');
    await panel.getByText('下载收发存模板', { exact: true }).click();
    expect((await download).suggestedFilename()).toMatch(/csv$/);
    await panel.getByLabel('原仓库收发存文件').setInputFiles({
      name: 'bad.csv',
      mimeType: 'text/csv',
      buffer: Buffer.from('企业,日期\n其他单位,2026-01-01'),
    });
    await expect(panel.getByText(/表头不符/)).toBeVisible();
    await expect(panel.getByText('提交核对', { exact: true })).toBeDisabled();
    const csv = [
      '企业,日期,顺序,单据行号,仓库,物料,单位,类型,数量,金额,车辆,工单,原单或批准单',
      ...[
        '2026-10-01,1,I1,主库,轮胎,件,入库,10,1000.00,,,',
        '2026-10-01,2,O1,主库,轮胎,件,领用,5,500.00,车1,工1,',
        '2026-10-01,3,I2,主库,轮胎,件,入库,10,2000.00,,,',
        '2026-10-02,4,O2,主库,轮胎,件,领用,5,833.33,车2,工2,',
        '2026-10-31,5,E,主库,轮胎,件,结存,10,1666.67,,,',
      ].map((row) => f.tag + ',' + row),
    ].join('\n');
    await panel
      .getByLabel('原仓库收发存文件')
      .setInputFiles({ name: 'parts.csv', mimeType: 'text/csv', buffer: Buffer.from(csv) });
    await panel.getByLabel('库存明细科目').selectOption({ label: '1403 原材料' });
    await panel.getByLabel('移动平均核定依据').fill('库管核定202610');
    await panel.getByText('复算成本', { exact: true }).click();
    await expect(panel.getByRole('cell', { name: '833.33', exact: true })).toBeVisible();
    await panel.getByText('提交核对', { exact: true }).click();
    await expect(panel.getByText(/第 1 版 · 待确认/)).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
      width + 1,
    );
    const stock = panel.getByRole('region', { name: '收发存汇总表' });
    await expect(stock.getByText('主库 · 轮胎')).toBeVisible();
    await expect(stock.getByText('核定前不计入合计')).toBeVisible();
    const diff = stock.getByRole('region', { name: '各科目与总账差额' });
    await expect(diff).toContainText('1,666.67');
    await expect(diff).toContainText('3,000.00');
    await expect(diff).toContainText('1,333.33');
    await stock.getByLabel('查仓库或物料').fill('不存在的仓库');
    await expect(stock.getByText('没有匹配的物料')).toBeVisible();
    await stock.getByLabel('查仓库或物料').fill('轮胎');
    await stock.getByRole('button', { name: '主库 · 轮胎' }).click();
    await expect(stock.getByText(/车2.*工2/)).toBeVisible();
    await expect(stock.getByText('收入与总账相差 3,000.00 元', { exact: true })).toBeVisible();
    await expect(stock.getByText('结存与总账相差 1,666.67 元', { exact: true })).toBeVisible();
    await page.screenshot({ path: 'tmp_test/t07-stock-' + width + '.png', fullPage: true });
    await nav.getByText('计提摊销底稿', { exact: true }).click();
    await panel.getByText('月末底稿核对', { exact: true }).click();
    await expect(panel.getByText(/签认后按凭证块/)).toBeVisible();
    const sheet = panel.getByRole('region', { name: '月末底稿核对' });
    const encoded = execFileSync(
      'python',
      [
        '-c',
        "import sys;sys.path[:0]=['nexus_backend','nexus_backend/tests'];from month4_samples import sample;print(sample(code='6602').data)",
      ],
      { encoding: 'utf8' },
    ).trim();
    await sheet.getByLabel('选择核对文件').setInputFiles({
      name: '摊销.xlsx',
      mimeType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
      buffer: Buffer.from(encoded, 'base64'),
    });
    await sheet.getByRole('button', { name: '上传核对' }).click();
    await expect(sheet.getByText(/差额 0.00 元/)).toBeVisible();
    await checked(
      await request.post('/api/books/' + id + '/month-evidence/workbook/1/sign', {
        headers: f.reviewer,
      }),
      200,
    );
    await sheet.getByRole('button', { name: '重新读取' }).click();
    await sheet.getByRole('button', { name: '按底稿生成草稿' }).click();
    await expect(sheet.getByText(/月末底稿 A1:001 · 待复核/)).toBeVisible();
    await page.screenshot({ path: 'tmp_test/t07-workbook-' + width + '.png', fullPage: true });
    await page.goto('/');
    await home.getByText('按流程办理', { exact: true }).click();
    await home
      .getByRole('navigation', { name: '财务模块' })
      .getByRole('button', { name: '固定资产', exact: true })
      .click();
    await home.getByLabel('模块账套').selectOption(id);
    await home.getByRole('button', { name: '资产卡片与折旧', exact: true }).click();
    await page.getByText('购置验收与资产变动', { exact: true }).click();
    await expect(page.getByLabel('资产编号', { exact: true })).toBeVisible();
    await expect(page.getByText('提交建卡', { exact: true })).toBeDisabled();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
      width + 1,
    );
    for (const [key, value] of Object.entries({
      资产编号: 'CA-001',
      卡片名称: '营运车辆',
      验收单行号: '验收001',
      '购置原值（元）': '120000.00',
      '年限平均法（月数）': '60',
      起提月份: '2026-10',
      责任部门: '车队',
      '车牌（车辆必填）': '川A01',
      购置审批单号: '购置 A01',
    }))
      await page.getByLabel(key, { exact: true }).fill(value);
    for (const [key, label] of [
      ['原值科目', '1601 固定资产'],
      ['费用科目', '6602 折旧费用'],
      ['累计折旧科目', '1602 累计折旧'],
    ])
      await page
        .getByRole('combobox', { name: key, exact: true })
        .selectOption({ label }, { timeout: 6000 });
    await page.getByText('提交建卡', { exact: true }).click();
    await expect(page.getByText(/CA-001 · 待确认/)).toBeVisible();
    const path = '/api/periodic/register/' + id;
    const reg = await checked(await request.get(path, { headers: f.reviewer }), 200);
    await checked(
      await request.post(path + '/decision/' + reg.cards[0].latest.id + '?approve=true', {
        headers: f.reviewer,
      }),
      200,
    );
    const confirmed = await checked(await request.get(path, { headers: f.headers }), 200);
    expect(confirmed.cards[0].monthly).toBe(200000);
    const register = page
      .locator('details.period-register')
      .filter({ hasText: '购置验收与资产变动' });
    await register.locator('summary').first().click();
    await register.locator('summary').first().click();
    const stats = register.getByRole('region', { name: '折旧统计表' });
    await expect(stats).toContainText('2,000.00');
    await expect(stats).toContainText('营运车辆');
    await stats.getByLabel('按责任部门筛选').selectOption({ index: 1 });
    await expect(stats).toContainText('合计 1 张');
    const counts = register.getByRole('region', { name: '资产盘点' });
    await expect(counts.getByText('未盘点', { exact: true })).toBeVisible();
    await counts.getByLabel('CA-001 盘点结果').selectOption('count');
    await expect(counts.getByRole('button', { name: '提交盘点' })).toBeDisabled();
    await counts.getByLabel('盘点表编号').fill('PD-1001');
    await counts.getByRole('button', { name: '提交盘点' }).click();
    await expect(counts.getByText('待复核', { exact: true })).toBeVisible();
    const counted = await checked(await request.get(path, { headers: f.reviewer }), 200);
    expect(counted.counts[0].evidence).toBe('PD-1001');
    expect(counted.cards[0].latest.step).toBe('submit');
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
      width + 1,
    );
    await expect.soft(page.locator('.selected-book-title:visible')).toHaveCount(0);
    await expect.soft(register.locator('legend:visible')).toHaveCount(0);
    const heading = page.locator('.formal-books-heading p').last();
    expect.soft((await heading.innerText()).match(/2026-10/g)).toHaveLength(1);
    await expect.soft(register.locator('.pr-fields:visible')).toHaveCount(0);
    await page.screenshot({ path: 'tmp_test/t07-assets-' + width + '.png', fullPage: true });
    await register.getByText('新增卡片或登记变动', { exact: true }).click({ timeout: 5000 });
    await expect(register.getByLabel('资产编号', { exact: true })).toBeVisible();
  });
}
