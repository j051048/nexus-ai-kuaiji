import { test, expect } from '@playwright/test';
import { createHash } from 'node:crypto';
import { execFileSync } from 'node:child_process';
import { openAccounting } from './ui-navigation';
import { pinPersona } from './n04-tax-fixtures';
for (const w of [1366, 390]) {
  test('GB18030 原始字节、交接与分工 ' + w, async ({ page, request }) => {
    test.setTimeout(90000);
    const name = '回单企业' + w;
    const csv = [
      '回单编号,交易日期,回单类型,付款人名称,付款人账号,收款人名称,收款人账号,金额,用途,摘要,关联合同号',
      'CD-' +
        w +
        ',2026-10-05,收款,合成驾驶员,622200001112,' +
        name +
        ',622200009999,387.15,规费,十月规费,HT-06',
    ].join('\r\n');
    const content = execFileSync(
      'python',
      [
        '-B',
        '-c',
        "import sys;sys.stdout.buffer.write(sys.stdin.buffer.read().decode('utf8').encode('gb18030'))",
      ],
      { input: csv },
    );
    const auth = await request.get('/api/session?persona=accountant');
    const headers = { Authorization: 'Bearer ' + (await auth.json()).token };
    const created = await request.post('/api/books', {
      headers,
      data: { name, period: '2026-10' },
    });
    expect(created.status()).toBe(201);
    const book = await created.json();
    await page.setViewportSize({ width: w, height: w === 390 ? 844 : 900 });
    await pinPersona(page, 'accountant');
    await page.goto('/');
    const home = page.getByRole('main', { name: '我的工作' });
    await home.getByText('按流程办理', { exact: true }).click();
    await home
      .getByRole('navigation', { name: '财务模块' })
      .getByRole('button', { name: '总账', exact: true })
      .click();
    await home.getByLabel('模块账套').selectOption(book.id);
    await home.getByRole('button', { name: '导入资料', exact: true }).click();
    const panel = page.getByRole('region', { name: '资料导入中心' });
    await panel.getByLabel('办理账套').selectOption(book.id);
    await panel
      .getByRole('navigation', { name: '选择资料类型' })
      .getByText('银行网银', { exact: true })
      .click();
    await panel.getByLabel('本方账号').fill('622200009999');
    await panel
      .getByLabel('选择银行文件')
      .setInputFiles({ name: '合成回单.csv', mimeType: 'text/csv', buffer: content });
    await expect(panel.getByLabel('粘贴表格')).toHaveValue(/合成驾驶员/);
    const res = page.waitForResponse((r) => r.url().endsWith('/writeoff/intake/preview'));
    await panel.getByText('一键检查', { exact: true }).click();
    const response = await res;
    expect(response.status()).toBe(200);
    const o = await response.json();
    expect(o.sha256).toBe(createHash('sha256').update(content).digest('hex'));
    expect(o.income).toBe(38715);
    expect(o.rows[0].status).toBe('ready');
    await expect(panel.getByRole('button', { name: '确认并交接' })).toBeEnabled();
    await expect(panel.getByText(/仅交接资料，不核销、不制单/)).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(
      true,
    );
    await page.screenshot({ path: test.info().outputPath('bank.png'), fullPage: true });
    await panel.getByRole('button', { name: '确认并交接' }).click();
    await expect(panel.getByText(/已交接，待核算岗确认回单/)).toBeVisible();
    await page.goto('/admin');
    const list = page.getByRole('region', { name: '本月开通检查' });
    await list.getByLabel('检查期间').fill('2026-10');
    await list.getByRole('button', { name: '查看岗位分工' }).click();
    await page.getByLabel('筛选单位').fill(name);
    const cases = page.getByRole('region', { name: '逐单办理资格' });
    await expect(cases).toContainText('银行回单登记');
    await expect(cases).toContainText(name);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(
      true,
    );
    await page.screenshot({ path: test.info().outputPath('staffing.png'), fullPage: true });
  });
  test('同批重复行核对 ' + w, async ({ page, request }) => {
    test.setTimeout(90000);
    const name = '重复对账' + w;
    const headers = {
      Authorization:
        'Bearer ' + (await (await request.get('/api/session?persona=accountant')).json()).token,
    };
    const created = await request.post('/api/books', {
      headers,
      data: { name, period: '2026-10' },
    });
    expect(created.status()).toBe(201);
    const book = await created.json();
    await page.goto('/');
    await openAccounting(page);
    await page.getByLabel('搜索企业名称').fill(name);
    await page.getByRole('listitem').filter({ hasText: name }).click();
    await page.getByRole('button', { name: '导入流水', exact: true }).click();
    const dialog = page.getByRole('dialog', { name: '导入原始流水', exact: true });
    await page.setViewportSize({ width: w, height: w === 390 ? 844 : 900 });
    const row = 'R-A,2026/10/01,合成办公收入,虚构文具店,100.00,收入,虚构发票';
    const csv = [
      '交易编号,交易日期,摘要,交易对方,金额,方向,凭据引用',
      row,
      row,
      row.replace('R-A', 'R-B'),
    ].join('\r\n');
    await page
      .getByLabel('选择银行流水文件')
      .setInputFiles({ name: '核对.csv', mimeType: 'text/csv', buffer: Buffer.from(csv) });
    await expect(dialog).toContainText('3条流水');
    await dialog.getByLabel('银行账号标识（脱敏）', { exact: true }).fill('测试账户-9999');
    await dialog.getByRole('button', { name: '确认字段', exact: true }).click();
    await dialog.getByRole('button', { name: '预览流水', exact: true }).click();
    await expect(dialog).toContainText(/新增 2 行，历史已登记 0 行，同批重复 1 行/);
    await expect(dialog).toContainText(/原表发生额.*300.00/);
    await expect(dialog).toContainText(/同批重复排除.*100.00/);
    await expect(dialog).toContainText(/有效流水（含历史）.*200.00/);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(
      true,
    );
    await page.screenshot({ path: test.info().outputPath('dup.png'), fullPage: true });
    await dialog
      .getByLabel('我已核对目标企业、月份、账号、字段和收入支出合计', { exact: true })
      .check();
    await dialog.getByRole('button', { name: '确认导入', exact: true }).click();
    await expect(dialog).toHaveCount(0);
    const detail = await (await request.get('/api/books/' + book.id, { headers })).json();
    expect(detail.sources).toHaveLength(2);
  });
}
