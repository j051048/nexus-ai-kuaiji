import { expect, test } from '@playwright/test';
for (const width of [1366, 390]) {
  test('未开通服务时只能添加已有账号，状态读取失败允许重试 ' + width, async ({ page, request }) => {
    await page.setViewportSize({ width, height: 844 });
    const { token } = await (await request.get('/api/session?persona=accountant')).json();
    const res = await request.post('/api/companies', {
      headers: { Authorization: 'Bearer ' + token },
      data: { name: 'T57合成单位' + crypto.randomUUID().slice(0, 8) },
    });
    expect(res.status()).toBe(201);
    const { id } = await res.json();
    let fail = true;
    await page.route('**/api/admin/account-requests?**', (r) =>
      fail ? r.fulfill({ status: 503, json: { detail: '服务状态读取失败' } }) : r.continue(),
    );
    await page.goto('/admin/organizations/' + id + '?tab=members');
    const create = page.getByRole('button', { name: '开通账号', exact: true });
    await expect(page.getByRole('alert').filter({ hasText: /服务暂时不可用/ })).toBeVisible();
    await expect(create).toBeDisabled();
    fail = false;
    await page.getByRole('button', { name: '重新检查账号服务' }).click();
    await expect(page.getByText(/当前环境尚未配置账号开通服务/)).toBeVisible();
    await expect(create).toBeDisabled();
    await page.getByRole('button', { name: '添加已有成员', exact: true }).click();
    await expect(page.getByRole('dialog')).toBeVisible();
  });
}
