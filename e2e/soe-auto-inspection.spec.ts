import { expect, test } from '@playwright/test';
import { pinPersona } from './n04-tax-fixtures';
import { freshInspectionBook } from './seed-book';

for (const width of [1366, 390]) {
  test('行业原表自动巡检与复查 ' + width, async ({ page, request }, info) => {
    const bookId = await freshInspectionBook(request, '原表巡检');
    await pinPersona(page, 'accountant');
    await page.setViewportSize({ width, height: 844 });
    await page.goto('/workspace/workbench?desk=import&book=' + bookId);
    const center = page.getByRole('region', { name: '资料导入中心' });
    await center.getByRole('button', { name: '原表核对', exact: true }).click();
    const panel = center.getByRole('region', { name: '行业原表核对' });
    await panel.getByLabel('表格类型').selectOption('taxi_ledger');
    await panel.getByLabel('上传原表').setInputFiles({
      name: '当月.csv',
      mimeType: 'text/csv',
      buffer: Buffer.from(
        '日期,单号,车牌号,驾驶员编号,合同号,到期日,金额,实收,代付,押金,维修,保险,折旧\n2026-10-12,T01,川A12345,D01,C1,2026-08-01,100,55,5,20,7,8,9\n合计,,,,,,100,,,,,,',
      ),
    });
    await panel.getByRole('button', { name: '登记核对草稿' }).click();
    await expect(panel).toContainText('已登记核对草稿');
    await panel.getByLabel('表格类型').selectOption('utilities');
    await panel.getByLabel('上传原表').setInputFiles({
      name: '代收.csv',
      mimeType: 'text/csv',
      buffer: Buffer.from(
        '日期,单号,小区,收费项目,收款方式,金额,退款,已解缴\n2026-10-01,W1,东,水费,现金,100,10,90.01\n合计,,,,,100,,',
      ),
    });
    await panel.getByRole('button', { name: '登记核对草稿' }).click();
    await expect(panel).toContainText('已登记核对草稿');
    await page.goto('/workspace/workbench');
    await page
      .getByRole('main', { name: '我的工作' })
      .getByRole('button', { name: '异常池', exact: true })
      .click();
    await page.locator('.ep-book-select select').selectOption(bookId);
    const checks = page.getByRole('region', { name: '账套巡检' });
    const check = checks.locator('[data-inspection="industry"]');
    await expect(check).toContainText('待核对 2');
    await expect(check).toContainText('单车收支');
    await expect(check).toContainText('逾期');
    await expect(check).not.toContainText('川A12345');
    await checks.getByRole('button', { name: '立即复查', exact: true }).click();
    await expect(checks).toContainText('复查完成');
    const open = check.getByRole('button', { name: /单车收支/ });
    await expect(open).toBeVisible();
    await open.scrollIntoViewIfNeeded();
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth - innerWidth),
    ).toBeLessThanOrEqual(1);
    await page.screenshot({ path: info.outputPath('industry-inspection.png') });
    await open.click();
    const detail = page.getByRole('region', { name: '异常详情' });
    await expect(detail).toContainText('代付');
    await detail.getByRole('button', { name: '查看原表明细' }).click();
    const original = page.getByRole('dialog').last();
    await expect(original).toContainText('川A12345');
    await expect(
      original.getByRole('button', { name: /登记核对草稿|确认原表|生成草稿/ }),
    ).toHaveCount(0);
    await original.getByRole('button', { name: '返回异常详情' }).click();
    await expect(detail).toContainText('代付');
    await check.getByRole('button', { name: /代收水电/ }).click();
    await expect(detail).toContainText('解缴');
    await expect(detail).not.toContainText('代付须核实');
  });
}
