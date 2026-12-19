import { test, expect } from '@playwright/test';
for (const width of [1366, 390]) {
  test(
    'T34 T35 T38 单位来源配置、模板差异与双人审批 ' + width,
    async ({ page, request }, testInfo) => {
      test.setTimeout(95000);
      await page.setViewportSize({ width, height: 820 });
      const login = await request.get('/api/session?persona=accountant');
      const headers = { Authorization: 'Bearer ' + (await login.json()).token };
      const name = '核算设置 ' + crypto.randomUUID().slice(0, 7);
      const company = await request.post('/api/companies', { headers, data: { name } });
      expect(company.status()).toBe(201);
      const { id } = await company.json();
      const check = async (label: string) => {
        expect(
          await page.evaluate(() => document.documentElement.scrollWidth - innerWidth),
        ).toBeLessThanOrEqual(1);
        await page.screenshot({ path: testInfo.outputPath(label + '.png'), fullPage: true });
      };
      await page.goto('/admin');
      await expect(page.getByRole('region', { name: '管理首页快捷办理' })).toBeVisible();
      await expect(page.getByRole('button', { name: /系统运行情况.*需核对/ })).toBeVisible();
      await check('home');
      await page.goto('/admin/organizations/' + id + '?tab=sources&period=2026-11');
      const panel = page.getByRole('tabpanel');
      await panel.getByRole('button', { name: '银行网银' }).click();
      await panel.getByLabel('接入方式').selectOption('mixed');
      await panel.getByLabel('修改原因').fill('按日核对银行流水');
      await panel.getByRole('button', { name: '保存来源设置' }).click();
      await expect(panel.getByText('来源设置已保存')).toBeVisible();
      await page.reload();
      await panel.getByRole('button', { name: '银行网银' }).click();
      await expect(panel.getByLabel('接入方式')).toHaveValue('mixed');
      await check('sources');
      await page.getByRole('tab', { name: '核算模板' }).click();
      await panel.getByLabel('行业模板').selectOption('taxi');
      await expect(panel.getByText('凭证字', { exact: true })).toBeVisible();
      await panel.getByLabel('变更原因').fill('按本单位收入业务确定核算口径');
      await panel.getByRole('button', { name: '生成规则草稿' }).click();
      await expect(panel.getByText('待试算', { exact: true })).toBeVisible();
      await panel.getByLabel('样本单据号').fill('TX-001');
      await panel.getByLabel('样本金额（元）').fill('36.50');
      await panel.getByLabel('样本经办人').fill('经办甲');
      await panel.getByLabel('样本复核人').fill('复核乙');
      await panel.getByLabel('已核对所需依据').check();
      await panel.getByRole('button', { name: '开始试算' }).click();
      await expect(panel.getByText('待另一人确认', { exact: true })).toBeVisible();
      await expect(panel.getByRole('button', { name: '确认规则' })).toHaveCount(0);
      await expect(panel.getByText(/TX-001.*36\.50/)).toBeVisible();
      await check('presets');
    },
  );
}
