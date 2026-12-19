import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import { expect, test } from '@playwright/test';
import { checked, formalFixture, reviewedManual } from './formal-books-fixtures';
import { pinPersona } from './n04-tax-fixtures';

for (const width of [1366, 390]) {
  test(`${width} 月末三表核对、凭证文件与逐项回执`, async ({ page, request }) => {
    test.setTimeout(120000);
    await page.setViewportSize({ width, height: width === 390 ? 844 : 768 });
    const f = await formalFixture(request, false, '凭证复核下载');
    await reviewedManual(request, f.headers, f.reviewer, {
      book_id: f.book.id,
      command_key: crypto.randomUUID(),
      voucher_date: '2026-10-16',
      description: '合成凭证第二笔，用于验证单行拒收',
      reason: '虚构资料独立复核记账',
      lines: f.accounts.map((account, index) => ({
        account_id: account.id,
        account_version: 1,
        debit: index === 0 ? '38.10' : '0.00',
        credit: index === 1 ? '38.10' : '0.00',
      })),
    });
    await pinPersona(page, 'reviewer');
    await page.goto('/workspace/documents');
    await page
      .getByRole('button', { name: '主账设置与 T+ 交接', exact: true })
      .click({ timeout: 20000 });
    await page.locator('.tp select').first().selectOption(f.book.id);
    await page.getByText('T+ 六表核对', { exact: true }).click();
    const panel = page.getByRole('region', { name: 'T+ 六表核对' });
    await expect(panel.getByText('尚未上传')).toBeVisible();
    const company = await panel.getByTestId('entity').innerText();
    const rows = [
      '资产合计',
      '负债合计',
      '权益合计',
      '营业收入',
      '成本费用',
      '利润',
      '期初现金',
      '现金净变动',
      '期末现金',
    ];
    const csv = [
      '企业,期间,表名,项目,单位,金额',
      ...rows.map((name, i) =>
        [
          company,
          f.book.period,
          ['资产负债表', '利润表', '现金流量表'][Math.floor(i / 3)],
          name,
          '元',
          '0.00',
        ].join(','),
      ),
    ].join('\n');
    const upload = async (data: string) => {
      await panel
        .locator('input[type=file]')
        .setInputFiles({ name: '三表.csv', mimeType: 'text/csv', buffer: Buffer.from(data) });
      await panel.getByRole('button', { name: '上传核对' }).click();
    };
    await upload(csv.replace('资产合计', '未知合计'));
    await expect(panel.getByText(/缺少 资产合计/)).toBeVisible();
    await upload(csv);
    await expect(panel.getByText('待补已发布内部报表')).toBeVisible();
    await expect(panel.getByText('期末现金', { exact: false }).first()).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
      width + 1,
    );
    await page.screenshot({ path: test.info().outputPath('readback.png'), fullPage: true });
    await page.locator('.tp').getByRole('button', { name: '导出批次', exact: true }).click();
    await page.getByRole('button', { name: '预览 T+ 导出' }).click({ timeout: 6000 });
    await expect(page.getByText(/预览核对.*借方/)).toBeVisible();
    const created = page.waitForResponse(
      (r) => r.url().endsWith('/api/tplus/export-batches') && r.request().method() === 'POST',
    );
    await page.getByRole('button', { name: '确认创建 T+ 导出批次' }).click();
    const batch = await checked(await created);

    await expect(page.getByLabel('导出文件内容')).toBeVisible();
    const button = page.getByRole('button', { name: '下载 CSV v1', exact: true });
    await expect(button).toBeVisible();
    const downloaded = page.waitForEvent('download');
    await button.click();
    const file = await downloaded;
    const bytes = await readFile(await file.path());
    expect(file.suggestedFilename()).toBe(batch.content.filename);
    expect(createHash('sha256').update(bytes).digest('hex')).toBe(batch.content.content_sha256);
    expect(bytes.toString('utf8')).toBe(batch.content.content);
    expect(bytes.toString('utf8')).toContain(
      '凭证日期,凭证类型,凭证字号,摘要,科目编码,科目名称,借方金额,贷方金额',
    );
    await page.getByRole('button', { name: '回执登记', exact: true }).click();
    await page.getByLabel('选择导出批次', { exact: false }).selectOption(batch.batch.id);
    await page.getByLabel('回执引用', { exact: true }).fill('合成回执一');
    const receipt = [
      '批次编号,批次版本,内容指纹,对象键,外部引用,借方金额,贷方金额,期末余额,回执状态,回执说明',
      ...batch.items.map(
        (r: { item_key: string; debit_cents: number; credit_cents: number }, i: number) =>
          [
            batch.batch.id,
            1,
            batch.content.content_sha256,
            r.item_key,
            '记-00' + (i + 1),
            (r.debit_cents / 100).toFixed(2),
            (r.credit_cents / 100).toFixed(2),
            '',
            '成功',
            '',
          ].join(','),
      ),
    ].join('\n');
    const [head, accepted, rejected] = receipt.split('\n');
    expect(batch.items).toHaveLength(2);
    await page
      .getByLabel('回执 CSV 内容', { exact: true })
      .fill([head, accepted, rejected.replace('记-002', '').replace('成功', '失败')].join('\n'));
    const saved = page.waitForResponse(
      (r) => r.url().includes('/receipts') && r.request().method() === 'POST',
    );
    await page.getByRole('button', { name: '提交回执（逐分核对）' }).click();
    const partial = await checked(await saved);
    expect(partial.batch.status).toBe('receipt_diff');
    expect(partial.receipt.diff_count).toBe(1);
    await expect(page.getByText(/差异 1 项已进入异常清单，不自动重推/)).toBeVisible();
    await page.screenshot({ path: test.info().outputPath('partial.png'), fullPage: true });
    await page.reload();
    await page
      .getByRole('button', { name: '主账设置与 T+ 交接', exact: true })
      .click({ timeout: 20000 });
    await page.locator('.tp select').first().selectOption(f.book.id);
    await page.getByRole('button', { name: '回执登记', exact: true }).click();
    await page.getByLabel('选择导出批次', { exact: false }).selectOption(batch.batch.id);
    await page.getByLabel('回执引用', { exact: true }).fill('合成仅补拒收行');
    await page.getByLabel('回执 CSV 内容', { exact: true }).fill([head, rejected].join('\n'));
    const corrected = page.waitForResponse(
      (r) => r.url().includes('/receipts') && r.request().method() === 'POST',
    );
    await page.getByRole('button', { name: '提交回执（逐分核对）' }).click();
    const complete = await checked(await corrected);
    expect(complete.receipt.matched_count).toBe(2);
    expect(complete.batch.external_posted).toBe(false);
    await expect(page.getByText('合成仅补拒收行', { exact: false }).first()).toBeVisible();
    await expect(page.getByText('合成回执一', { exact: false }).first()).toBeVisible();
    await page.locator('.tp').getByRole('button', { name: '导出批次', exact: true }).click();
    await page.locator('.tp').getByRole('button', { name: '查看详情', exact: true }).click();
    const trace = page.getByRole('region', { name: '凭证追溯' });
    await trace.getByLabel('回单号或凭证号').fill('记-001', { timeout: 7000 });
    await trace.locator('summary').filter({ hasText: '记-001' }).click();
    await expect(trace.getByText(/借方/).first()).toBeVisible();
    await expect(trace.getByText(/贷方/).first()).toBeVisible();
    // 使用核算登记岗上传，复核账号只负责签认。
    await checked(
      await request.put('/api/books/' + f.book.id + '/members/desk-registrar', {
        headers: f.headers,
        data: { role: 'editor' },
      }),
      200,
    );
    await checked(
      await request.put('/api/books/' + f.book.id + '/duty-roles/desk-registrar', {
        headers: f.headers,
        data: { role: 'accounting_operator', reason: '本地合成底稿登记' },
      }),
      200,
    );
    await pinPersona(page, 'desk-registrar');
    await page.goto('/workspace/documents');
    const ledger = page.getByRole('navigation', { name: '台账分区' });
    await ledger.getByRole('button', { name: '付款台账', exact: true }).click({ timeout: 10000 });
    await page.locator('.lw-book-select select').selectOption(f.book.id);
    await page.getByText('月初核对 OA 与出管已付清单', { exact: true }).click({ timeout: 10000 });
    await expect(page.getByText(/泛微 OA · 0 行待核对/)).toBeVisible();
    await ledger.getByRole('button', { name: '计提摊销', exact: true }).click();
    await page.locator('.lw-book-select select').selectOption(f.book.id);
    await page.getByText('月末底稿核对', { exact: true }).click();
    const sheets = page.getByRole('region', { name: '月末底稿核对' });
    const pair = execFileSync(
      'python',
      [
        '-c',
        "import sys;sys.path[:0]=['nexus_backend','nexus_backend/tests'];from month4_samples import sample;print(sample(code='2202',error=True).data);print(sample(code='2202').data)",
      ],
      { encoding: 'utf8' },
    )
      .trim()
      .split(/\r?\n/);
    for (const [i, encoded] of pair.entries()) {
      await sheets.locator('input[type=file]').setInputFiles({
        name: '合成.xlsx',
        mimeType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        buffer: Buffer.from(encoded, 'base64'),
      });
      await sheets.getByRole('button', { name: '上传核对' }).click();
      await expect(sheets.getByText(i === 0 ? /!F3/ : /待另一位复核/).first()).toBeVisible();
    }
    await expect(sheets.getByRole('button', { name: '复核并签认当前版本' })).toHaveCount(0);
    await page.screenshot({ path: test.info().outputPath('workbook.png'), fullPage: true });
    await pinPersona(page, 'reviewer');
    await page.goto('/workspace/documents');
    await page.getByLabel('当前账套', { exact: true }).selectOption(f.book.id);
    await expect(ledger.getByRole('button', { name: '付款台账', exact: true })).toHaveCount(0);
    await page.getByText('月末底稿核对', { exact: true }).click({ timeout: 12000 });
    await expect(sheets.locator('input[type=file]')).toHaveCount(0);
    await sheets.getByRole('button', { name: '复核并签认当前版本' }).click({ timeout: 10000 });
    await expect(sheets.getByText('已独立签认', { exact: true })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
      width + 1,
    );
    await page.screenshot({ path: test.info().outputPath('reviewer.png'), fullPage: true });
  });
}
