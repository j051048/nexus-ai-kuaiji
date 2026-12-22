import { test, expect } from '@playwright/test';
import { pinPersona } from './n04-tax-fixtures';
for (const width of [1366, 390]) {
  test('T44 出纳按授权试导入，通用模板与银行专用格式分开 ' + width, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 844 });
    await pinPersona(page, 'desk-cash');
    await page.goto('/');
    await page.getByRole('button', { name: '导入资料', exact: true }).click({ timeout: 20000 });
    const p = page.getByRole('region', { name: '资料导入中心' });
    // The full five-role run also grants access to settlement books.
    const scope = p.getByLabel('办理账套');
    const target = '2026-10 · 宁波澄光精密科技有限公司';
    await scope.selectOption({ label: target });
    await expect(scope.locator('option:checked')).toHaveText(target);
    await p.getByRole('button', { name: /出管与已付清单/ }).click();
    const choices = p.getByLabel('资料类别').locator('option');
    await expect(choices).toHaveText(['请选择资料类别', '出管实收', '出管付款']);
    await expect(p.getByRole('button', { name: '到核算岗核对收入确认单' })).toHaveCount(0, {
      timeout: 1500,
    });
    await p.getByRole('button', { name: /泛微 OA/ }).click();
    await expect(choices).toHaveText(['请选择资料类别', '已付清单', '审批结果']);
    await expect(p.getByText(/待提供样表，审批单不能作为实付依据/)).toBeVisible();
    await p.getByRole('button', { name: /银行网银/ }).click();
    await expect(p.getByLabel('选择银行文件')).toHaveCount(1);
    await p.getByRole('button', { name: '按单位模板导入' }).click();
    await expect(p.getByLabel('选择银行文件')).toHaveCount(0);
    await expect(choices).toHaveText(['请选择资料类别', '银行流水', '银行回单']);
    await p.getByLabel('资料类别').selectOption('bank_statement');
    await p
      .getByLabel('粘贴 CSV 数据')
      .fill(
        '账号,流水号,交易日期,收付方向,发生金额,余额,对方户名,摘要\n62220001,BS-044,2026-10-15,收入,500.00,1000.00,合成客户甲,货款',
      );
    await p.getByRole('button', { name: '一键检查', exact: true }).click();
    await expect(p.getByRole('region', { name: '核对结果' })).toContainText('银行专用格式');
    await expect(p.getByRole('button', { name: '确认登记' })).toHaveCount(0);
    await expect(p.getByRole('region', { name: '核对结果' })).toContainText('出纳核对');
    await page.screenshot({ path: info.outputPath('bank-preview.png'), fullPage: true });
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth - innerWidth),
    ).toBeLessThanOrEqual(1);
  });
}
