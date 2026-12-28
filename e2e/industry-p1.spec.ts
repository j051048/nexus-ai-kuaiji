import { expect, test } from '@playwright/test';
import { pinPersona } from './n04-tax-fixtures';
import { seedBookId } from './seed-book';
for (const width of [1366, 390]) {
  test('物业摊销、退款阻断、医保拒付与单车台账 ' + width, async ({ page, request }) => {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 768 });
    const book = await seedBookId(request);
    await pinPersona(page, 'accountant');
    await page.goto('/workspace/workbench?desk=import&book=' + book);
    const center = page.getByRole('region', { name: '资料导入中心' });
    await center.getByRole('button', { name: '原表核对', exact: true }).click();
    const panel = center.getByRole('region', { name: '行业原表核对' });
    const box = panel.getByRole('region', { name: '行业核算明细' });
    const upload = async (kind: string, text: string) => {
      const select = panel.getByLabel('表格类型');
      await expect(select.locator('option[value="' + kind + '"]')).toHaveCount(1);
      await select.selectOption(kind);
      await panel
        .getByLabel('上传原表')
        .setInputFiles({ name: '当月.csv', mimeType: 'text/csv', buffer: Buffer.from(text) });
    };
    const prop =
      '日期,单号,小区,收费项目,收款方式,合同号,开始月份,结束月份,金额,退款\n2026-10-05,S1,西区,物业费,转账,C001,2026-09,2026-11,100.00,0\n合计,,,,,,,,100.00,';
    await upload('property_prepaid', prop);
    await expect(box).toContainText('33.33');
    await box.getByRole('button', { name: /西区/ }).click();
    await expect(box).toContainText('33.34');
    await expect(box).toContainText('C001');
    await upload('property_prepaid', prop.replace('100.00,0', '100.00,5'));
    await expect(panel.getByRole('alert')).toContainText('退款');
    await expect(box).not.toContainText('33.33');
    await upload(
      'hospital_check',
      '日期,科室,就诊类型,结算类型,金额,自费到账,医保申报,医保拨付,医保拒付\n2026-10-12,内科,门诊,医保,150,50,100,70,20\n合计,,,,150,,,,',
    );
    await expect(box).toContainText('20.00');
    await expect(box).toContainText('拒付');
    await expect(panel.getByText('登记核对草稿')).toHaveCount(0);
    await upload(
      'taxi_ledger',
      '日期,单号,车牌号,驾驶员编号,合同号,到期日,金额,实收,代付,押金,维修,保险,折旧\n2026-10-12,T01,川A12345,D01,C1,2026-08-01,100,55,5,20,7,8,9\n合计,,,,,,100,,,,,,',
    );
    await expect(box).toContainText('45.00');
    await box.getByRole('button', { name: /川A12345/ }).click();
    await expect(box).toContainText('D01');
    await expect(box.getByText('本期成本', { exact: true })).toHaveCount(1);
    const openSearch = panel.getByRole('button', { name: '跨单位查数', exact: true });
    await expect(openSearch).toBeVisible();
    await openSearch.click();
    const search = panel.getByRole('region', { name: '跨单位查数' });
    await search.getByLabel('查找内容').fill('SAMPLE-D01');
    await search.getByRole('button', { name: '查询', exact: true }).click();
    await expect(search).toContainText('未找到符合条件的记录');
    await expect(box).toBeHidden();
    expect(await panel.evaluate((node) => node.scrollWidth - node.clientWidth)).toBeLessThanOrEqual(
      1,
    );
    await panel.getByRole('button', { name: '收起查数' }).click();
    await expect(box).toContainText('D01');
    await expect(box).toBeVisible();
    await openSearch.click();
    await expect(search.getByLabel('查找内容')).toHaveValue('');
    await panel.getByRole('button', { name: '收起查数' }).click();
    expect(await panel.evaluate((node) => node.scrollWidth - node.clientWidth)).toBeLessThanOrEqual(
      1,
    );
    await page.screenshot({ path: 'tmp_test/soe-p1-1227/taxi-' + width + '.png', fullPage: true });
  });
}
