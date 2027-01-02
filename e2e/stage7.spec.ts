import { independentReviewer, pinReviewer } from './independent-review';
import { openAccounting, openBookSettings } from './ui-navigation';
import { expect, test } from '@playwright/test';

test('第七阶段真实客户配置：科目预览导入、固定模板演算与版本修订', async ({ page, request }) => {
  const session = await (await request.get('/api/session?persona=accountant')).json();
  const headers = { Authorization: `Bearer ${session.token}` };
  const created = await request.post('/api/books', {
    headers,
    data: { name: '第七阶段配置验证（虚构企业）', period: '2026-10' },
  });
  expect(created.status()).toBe(201);
  const book = await created.json();
  await page.goto('/');
  const selected = page.getByLabel('选择单位、账套和月份', { exact: true });
  // The unscoped workbench deliberately keeps book choices lazy. A real user
  // first focuses or clicks the picker; mirror that interaction before looking
  // for its options instead of requiring a first-paint prefetch.
  await expect(selected).toBeEnabled();
  await selected.focus();
  await expect(selected.locator('option:not([value=""])').first()).toBeAttached();
  await selected.selectOption(book.id);
  await expect(selected).toHaveValue(book.id);
  await page
    .getByRole('navigation', { name: '总账菜单' })
    .getByRole('button', { name: '凭证模板', exact: true })
    .click();
  await expect(page.getByRole('navigation', { name: '核算设置栏目' })).toBeVisible();
  await page.getByRole('button', { name: '导入 / 维护科目', exact: true }).click();
  const chartDialog = page.getByRole('dialog', { name: '维护客户科目', exact: true });
  await chartDialog.getByLabel('导入科目表格', { exact: true }).setInputFiles({
    name: '科目.csv',
    mimeType: 'text/csv',
    buffer: Buffer.from(
      '科目编码,科目名称,科目类型,余额方向,状态,辅助核算\n6401.01,试点企业服务成本,成本,借方,启用,交易对方',
    ),
  });
  await expect(chartDialog.getByLabel('第 1 行科目编码', { exact: true })).toHaveValue('6401.01');
  await expect(chartDialog.getByRole('button', { name: '保存配置', exact: true })).toBeDisabled();
  await chartDialog.getByRole('button', { name: '预览整批科目', exact: true }).click();
  await expect(
    chartDialog.getByText('整批有效：新增 1 项，更新 0 项。保存时再次核对权限、期间与版本。', {
      exact: true,
    }),
  ).toBeVisible();
  const before = await (await request.get(`/api/books/${book.id}/catalog`, { headers })).json();
  expect(before.accounts.some((item: { code: string }) => item.code === '6401.01')).toBe(false);
  await chartDialog.getByRole('button', { name: '保存配置', exact: true }).click();
  await expect(chartDialog).toHaveCount(0);
  const accountRow = page.getByRole('row').filter({ hasText: '6401.01' });
  await expect(accountRow).toContainText('试点企业服务成本');
  await expect(accountRow).toContainText('交易对方');

  await page.getByRole('button', { name: '配置模板', exact: true }).click();
  const templateDialog = page.getByRole('dialog', { name: '配置固定记账模板', exact: true });
  await templateDialog.getByLabel('导入模板表格', { exact: true }).setInputFiles({
    name: '模板.csv',
    mimeType: 'text/csv',
    buffer: Buffer.from(
      '模板名称,业务类型,收支方向,费用分类,付款状态,状态,科目编码,借贷方向,金额字段\n试点企业采购服务费用,采购 / 费用,支出,办公,已付款,启用,6401.01,借方,含税金额\n试点企业采购服务费用,采购 / 费用,支出,办公,已付款,启用,1002,贷方,含税金额',
    ),
  });
  await expect(templateDialog.getByLabel('模板名称', { exact: true })).toHaveValue(
    '试点企业采购服务费用',
  );
  await expect(
    templateDialog.getByRole('button', { name: '保存配置', exact: true }),
  ).toBeDisabled();
  await templateDialog.getByRole('button', { name: '演算示例', exact: true }).click();
  await expect(templateDialog.getByText('借 113.00 / 贷 0.00', { exact: true })).toBeVisible();
  await templateDialog.getByRole('button', { name: '保存配置', exact: true }).click();
  await expect(templateDialog).toHaveCount(0);
  await expect(page.getByText('试点企业采购服务费用', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: '查看并修订模板', exact: true }).click();
  await templateDialog
    .getByLabel('模板名称', { exact: true })
    .fill('试点企业采购服务费用（第二版）');
  await expect(
    templateDialog.getByRole('button', { name: '保存配置', exact: true }),
  ).toBeDisabled();
  await templateDialog.getByRole('button', { name: '演算示例', exact: true }).click();
  await templateDialog.getByRole('button', { name: '保存配置', exact: true }).click();
  await expect(templateDialog).toHaveCount(0);
  const saved = await (await request.get(`/api/books/${book.id}/catalog`, { headers })).json();
  expect(saved.templates).toHaveLength(1);
  expect(saved.templates[0].version).toBe(2);
  await page.screenshot({ path: 'artifacts/stage7-catalog-mvp.png', fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1),
  ).toBe(true);
  await page.setViewportSize({ width: 1440, height: 1100 });
  await page.screenshot({ path: 'artifacts/stage7-client-catalog.png', fullPage: true });
  await page
    .getByRole('navigation', { name: '核算设置栏目' })
    .getByRole('button', { name: '辅助核算档案' })
    .click();
  await page.getByText('车辆、驾驶员与合同对照', { exact: true }).click();
  const transport = page.getByRole('region', { name: '运输主数据' });
  await expect(transport.getByText(/未核定/)).toBeVisible();
  await expect(transport.getByLabel('生效日期', { exact: true }).first()).toHaveValue('2026-10-01');
  await expect(transport.getByLabel('失效日期', { exact: true }).first()).toBeVisible();
});

test('第七阶段真实分页与辅助核算：二十五笔待办按需读取，缺辅助值阻断审核', async ({
  page,
  request,
}) => {
  test.setTimeout(90_000);
  const session = await (await request.get('/api/session?persona=accountant')).json();
  const headers = { Authorization: `Bearer ${session.token}` };
  const created = await request.post('/api/books', {
    headers,
    data: { name: '第七阶段分页验证（虚构企业）', period: '2026-10' },
  });
  expect(created.status()).toBe(201);
  const book = await created.json();
  const account = await request.post(`/api/books/${book.id}/catalog/accounts`, {
    headers,
    data: {
      code: '6401.02',
      name: '有项目核算的成本',
      category: 'cost',
      normal_balance: 'debit',
      active: true,
      auxiliary_requirements: ['project'],
    },
  });
  expect(account.status()).toBe(201);
  const rows = Array.from({ length: 25 }, (_, index) => ({
    external_id: `stage7-page:${index}`,
    date: '2026-10-01',
    description: `办公用品分页验证 ${String(index + 1).padStart(2, '0')}`,
    counterparty: '虚构供应商',
    amount: '113.00',
    direction: 'expense',
    evidence_ref: `归档票据-${index}`,
  }));
  const imported = await request.post(`/api/books/${book.id}/imports`, {
    headers,
    data: { source_name: '第七阶段虚构流水验证', rows },
  });
  expect(imported.status()).toBe(200);
  const suggestions = await request.post(`/api/books/${book.id}/suggestions`, { headers });
  expect(suggestions.status()).toBe(200);
  expect((await suggestions.json()).created).toBe(25);
  await page.goto('/');
  await openAccounting(page);
  await page.getByLabel('搜索企业名称').fill('第七阶段分页验证');
  await page.getByRole('listitem').filter({ hasText: book.name }).click();
  const pagination = page.getByLabel('凭证待办分页', { exact: true });
  await expect(pagination).toContainText('共 25 项 · 第 1 页');
  await expect(page.getByRole('button', { name: /^复核 办公用品分页验证/ })).toHaveCount(20);
  await pagination.getByRole('button', { name: '下一页', exact: true }).click();
  await expect(pagination).toContainText('第 2 页');
  await expect(page.getByRole('button', { name: /^复核 办公用品分页验证/ })).toHaveCount(5);
  await page
    .getByRole('button', { name: /^复核 办公用品分页验证/ })
    .first()
    .click();
  const accountPicker = page.getByLabel('第 1 行会计科目', { exact: true });
  const paste = page.getByRole('button', { name: '粘贴分录', exact: true });
  await expect(paste).toBeVisible();
  await accountPicker.click();
  await expect(page.getByRole('listbox', { name: '第 1 行会计科目候选' })).toBeVisible();
  await accountPicker.fill('6401');
  await expect(page.getByRole('option', { name: /6401\.02/ })).toBeVisible();
  await page.screenshot({ path: 'tmp_test/opt08-account-picker.png' });
  await accountPicker.fill('6401.02');
  await accountPicker.press('Enter');
  await expect(page.getByLabel('第 1 行project辅助核算', { exact: true })).toBeVisible();
  await page.setViewportSize({ width: 390, height: 844 });
  await accountPicker.click();
  await accountPicker.fill('6401');
  const mobileMenu = page.getByRole('listbox', { name: '第 1 行会计科目候选' });
  await expect(mobileMenu).toBeVisible();
  const mobileMenuBox = await mobileMenu.boundingBox();
  expect(mobileMenuBox).not.toBeNull();
  expect(mobileMenuBox!.x).toBeGreaterThanOrEqual(0);
  expect(mobileMenuBox!.x + mobileMenuBox!.width).toBeLessThanOrEqual(390);
  await page.screenshot({ path: 'tmp_test/opt08-account-picker-mobile.png' });
  await page.keyboard.press('Escape');
  await page.setViewportSize({ width: 1280, height: 720 });
  await expect(page.getByRole('button', { name: '粘贴分录', exact: true })).toBeDisabled();
  const beforeAdd = await page.locator('tr.journal-grid-line').count();
  await accountPicker.press('Alt+Enter');
  await expect(page.locator('tr.journal-grid-line')).toHaveCount(beforeAdd + 1);
  await page
    .getByRole('button', { name: new RegExp(`^(同屏)?删除第 ${beforeAdd + 1} 行`) })
    .click();
  await expect(page.locator('tr.journal-grid-line')).toHaveCount(beforeAdd);
  await accountPicker.press('Control+Enter');
  await expect(page.getByLabel('待处理问题', { exact: true })).toContainText('项目');
  await expect(page.getByRole('button', { name: '确认审核', exact: true })).toBeDisabled();
  await page.getByLabel('第 1 行project辅助核算', { exact: true }).fill('MVP 验证项目');
  await page.getByRole('button', { name: '保存草稿', exact: true }).click();
  await expect(page.getByRole('status')).toContainText('草稿已保存');
  await independentReviewer(request, headers, book.id);
  await pinReviewer(page);
  await page.reload();
  await expect(pagination).toContainText('第 2 页');
  await page
    .getByRole('button', { name: /^复核 办公用品分页验证/ })
    .first()
    .click();
  await expect(page.getByRole('button', { name: '确认审核', exact: true })).toBeEnabled();
  await page.getByRole('button', { name: '确认审核', exact: true }).click();
  await expect(page.getByLabel('第 1 行project辅助核算', { exact: true })).toBeDisabled();
});

test('第七阶段真实关闭期间：配置只读，科目与模板 API 不能写入', async ({ page, request }) => {
  const session = await (await request.get('/api/session?persona=accountant')).json();
  const headers = { Authorization: `Bearer ${session.token}` };
  const created = await request.post('/api/books', {
    headers,
    data: { name: '第七阶段关闭期间验证（虚构企业）', period: '2026-10' },
  });
  expect(created.status()).toBe(201);
  const book = await created.json();
  const oldClose = await request.post(`/api/books/${book.id}/periods/2026-10/close`, { headers });
  expect(oldClose.status()).toBe(409);
  const preflight = await request.post(`/api/books/${book.id}/closing/preflights`, {
    headers,
    data: { idempotency_key: crypto.randomUUID() },
  });
  expect(preflight.status()).toBe(201);
  const snapshot = await preflight.json();
  expect(snapshot.report.passed).toBe(true);
  const reviewed = await request.post(
    `/api/books/${book.id}/closing/snapshots/${snapshot.id}/review`,
    {
      headers,
      data: { reason: '虚构空账套本期资料及银行流水完整性已核对', materials_confirmed: true },
    },
  );
  expect(reviewed.status()).toBe(200);
  const closed = await request.post(`/api/books/${book.id}/closing/close`, {
    headers,
    data: { snapshot_id: snapshot.id, reason: '依据当前复核快照锁定期间' },
  });
  expect(closed.status()).toBe(200);
  const rejected = await request.post(`/api/books/${book.id}/catalog/accounts`, {
    headers,
    data: { code: '9999', name: '关闭期间不得建立' },
  });
  expect(rejected.status()).toBe(403);
  await page.goto('/');
  await openAccounting(page);
  await page.getByLabel('搜索企业名称').fill('第七阶段关闭期间验证');
  await page.getByRole('listitem').filter({ hasText: book.name }).click();
  await openBookSettings(page);
  await page.getByRole('button', { name: '科目与模板', exact: true }).click();
  await expect(page.getByRole('heading', { name: '企业科目', exact: false })).toBeVisible();
  await expect(page.getByRole('button', { name: '导入 / 维护科目', exact: true })).toHaveCount(0);
  await expect(page.getByRole('button', { name: '配置模板', exact: true })).toHaveCount(0);
});
