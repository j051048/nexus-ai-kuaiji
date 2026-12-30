import { expect, test } from '@playwright/test';
import { checked, formalFixture } from './formal-fixtures';
import { pinPersona } from './n04-tax-fixtures';

for (const width of [1366, 390]) {
  test('原表制单须明确车牌对应的项目档案并核对预览 ' + width, async ({ page, request }) => {
    await page.setViewportSize({ width, height: 844 });
    const { book, headers, reviewer } = await formalFixture(request, false, '虚构车辆辅助');
    const base = '/api/books/' + book.id;
    const chart = await checked(await request.get(base + '/catalog', { headers }), 200);
    const { version, ...account } = chart.accounts.find((a: { code: string }) => a.code === '1122');
    await checked(
      await request.put(base + '/catalog/accounts/1122', {
        headers,
        data: { ...account, expected_version: version, auxiliary_requirements: ['project'] },
      }),
      200,
    );
    const project = await checked(
      await request.post(base + '/ledger/entities', {
        headers,
        data: { kind: 'project', code: '川A12345', name: '虚构一车项目' },
      }),
    );
    const path = '/api/fsc/books/' + book.id + '/original-sheet';
    const upload = async (confirm_fingerprint = '') =>
      checked(
        await request.post(path, {
          headers,
          multipart: {
            recipe: 'taxi',
            confirm_fingerprint,
            file: {
              name: '合成收款.csv',
              mimeType: 'text/csv',
              buffer: Buffer.from(
                '月租收款表\n统计期间：2026-10,币种：人民币\n日期,单号,车牌号,金额\n2026-10-02,1,川A12345,10.01\n合计,,,10.01',
              ),
            },
          },
        }),
        200,
      );
    const record = (await upload((await upload()).fingerprint)).registration;
    await checked(
      await request.post('/api/fsc/imports/' + record.id + '/confirm', {
        headers: reviewer,
        data: { expected_version: 1, expected_fingerprint: record.fingerprint },
      }),
      200,
    );
    await pinPersona(page, 'accountant');
    await page.goto('/workspace/workbench?desk=import&book=' + book.id);
    await page.getByRole('button', { name: '原表核对', exact: true }).click();
    const panel = page.getByRole('region', { name: '行业原表核对' });
    await panel.getByLabel('表格类型').selectOption('taxi');
    await panel.getByRole('button', { name: '查看本月已登记原表' }).click();
    await panel.getByLabel('借方科目').selectOption('1002');
    await panel.getByLabel('贷方科目').selectOption('1122');
    const preview = panel.getByRole('button', { name: '预览汇总凭证' });
    await expect(preview).toBeDisabled();
    const source = panel.getByLabel('贷方项目来源');
    await source.selectOption('车牌号');
    await preview.click();
    await expect(panel.locator('.os-plan')).toContainText('虚构一车项目');
    await expect(panel.locator('.os-plan')).toContainText('10.01');
    await expect(panel.getByRole('button', { name: '生成汇总凭证草稿' })).toBeDisabled();
    await source.selectOption('');
    await expect(panel.locator('.os-plan')).toHaveCount(0);
    await expect(preview).toBeDisabled();
    expect(await panel.evaluate((node) => node.scrollWidth - node.clientWidth)).toBeLessThanOrEqual(
      1,
    );
    await source.selectOption('车牌号');
    await preview.click();
    await panel.getByLabel(/已核对各组科目/).check();
    await panel.getByRole('button', { name: '生成汇总凭证草稿' }).click();
    await expect(panel).toContainText('待审核 1 张');
    await checked(
      await request.put(base + '/ledger/entities/' + project.id, {
        headers,
        data: { expected_version: 1, name: '虚构一车新名称', active: true, reason: '演练档案改名' },
      }),
      200,
    );
    await panel.getByRole('button', { name: '核对第 1 组辅助档案' }).click();
    await expect(panel).toContainText('虚构一车项目 → 虚构一车新名称');
    await panel.getByRole('button', { name: '确认档案变更，交独立复核' }).click();
    await expect(panel.getByRole('button', { name: '确认档案变更，交独立复核' })).toHaveCount(0);
    await expect(panel).toContainText('待审核 1 张');
    await panel.getByRole('button', { name: '核对第 1 组辅助档案' }).click();
    await expect(panel).toContainText('辅助档案与当前依据一致');
  });
}
