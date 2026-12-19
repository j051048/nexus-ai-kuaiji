import { expect, test } from '@playwright/test';

for (const [device, width, height] of [
  ['desktop', 1440, 900],
  ['mobile', 390, 844],
] as const) {
  test(`T29 ${device} 改名保留税号，明确修改或清空，敏感查看留痕`, async ({ page, request }) => {
    const tag = crypto.randomUUID().slice(0, 8);
    const name = `T29合成企业${tag}`;
    const taxId = `9133${tag}TX6601`;
    const newTaxId = `9133${tag}TX7702`;
    const login = await request.get('/api/session?persona=accountant');
    const headers = { Authorization: `Bearer ${(await login.json()).token}` };
    const created = await request.post('/api/companies', {
      headers,
      data: { name, tax_id: taxId },
    });
    expect(created.status()).toBe(201);
    const { id } = await created.json();
    await page.setViewportSize({ width, height });
    await page.goto(`/admin/organizations/${id}`);
    const edit = page.getByRole('button', { name: '修改企业资料', exact: true });
    const field = page.locator('.admin-tax-value');
    const dialog = page.getByRole('dialog', { name: '修改企业资料' });
    const save = dialog.getByRole('button', { name: '保存修改' });
    await expect(field).toContainText('****');
    await page.getByRole('button', { name: '显示完整税号' }).click();
    await expect(field).toHaveText(taxId);
    await edit.click();
    await expect(dialog.getByLabel('税号处理')).toHaveValue('keep');
    await expect(dialog.getByLabel('统一社会信用代码／税号')).toHaveCount(0);
    await dialog.getByLabel('企业名称').fill(name + '更名');
    await dialog.getByLabel('修改原因').fill('核对营业执照');
    const patch = page.waitForRequest((req) => req.method() === 'PATCH' && req.url().endsWith(id));
    await save.click();
    expect((await patch).postDataJSON()).not.toHaveProperty('tax_id');
    await expect(dialog).toHaveCount(0);
    await expect(field).toContainText('****');
    await page.getByRole('button', { name: '显示完整税号' }).click();
    await expect(field).toHaveText(taxId);
    await edit.click();
    await dialog.getByLabel('税号处理').selectOption('replace');
    const value = dialog.getByLabel('统一社会信用代码／税号');
    await value.fill('9133*******6601');
    await dialog.getByLabel('修改原因').fill('税号按原件更正');
    await dialog.getByRole('checkbox').check();
    await expect(save).toBeDisabled();
    await value.fill(newTaxId);
    await expect(dialog.getByRole('checkbox')).not.toBeChecked();
    await expect(save).toBeDisabled();
    await dialog.getByRole('checkbox').check();
    await save.click();
    await expect(field).toContainText('7702');
    await page.getByRole('tab', { name: '操作记录' }).click();
    await page.getByLabel('筛选操作类型').selectOption('security.sensitive.reveal');
    await page.getByRole('button', { name: '查询', exact: true }).click();
    const events = page.locator('.admin-audit-event');
    await expect(events).toHaveCount(2);
    await events.first().locator('summary').click();
    await expect(events.first()).toContainText('查看完整税号');
    await expect(page.locator('.admin-audit-list')).not.toContainText(taxId);
    await expect(page.locator('.admin-audit-list')).not.toContainText(newTaxId);
    await page.screenshot({ path: `tmp_test/t29-audit-${device}.png` });
    await page.goto(`/admin/organizations/${id}`);
    await edit.click();
    await dialog.getByLabel('税号处理').selectOption('clear');
    await dialog.getByLabel('修改原因').fill('核实后清空');
    await expect(save).toBeDisabled();
    await dialog.getByRole('checkbox').check();
    await expect(save).toBeInViewport();
    await page.screenshot({ path: `tmp_test/t29-confirm-${device}.png` });
    await save.click();
    await expect(field).toHaveText('尚未填写');
    await page.reload();
    await expect(field).toHaveText('尚未填写');
    await page.goto('/admin/organizations/' + id + '?tab=workflow');
    await page.getByRole('button', { name: '保存并发布', exact: true }).click();
    await expect(page.getByText(/已发布新版本 v1/)).toBeVisible();
    await page.getByRole('button', { name: '查看操作记录', exact: true }).click();
    const types = page.getByLabel('筛选操作类型');
    await expect(types.locator('option[value="member.handover"]')).toHaveCount(0);
    await expect(types.locator('option[value="workflow.definition.publish"]')).toHaveText(
      '发布审批流程',
    );
    await types.selectOption('workflow.definition.publish');
    await page.getByRole('button', { name: '查询', exact: true }).click();
    await expect(events).toHaveCount(1);
    await expect(events.first()).toContainText('费用报销');
    await expect(events.first()).toContainText('第 1 版');
    await expect(events.first()).not.toContainText('content_fingerprint');
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
      width,
    );
  });
}
