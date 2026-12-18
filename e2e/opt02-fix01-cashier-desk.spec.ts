import { expect, test } from '@playwright/test';
import { checked, formalFixture } from './formal-books-fixtures';
import { pinPersona } from './n04-tax-fixtures';

test.setTimeout(180_000);
test.use({ actionTimeout: 15_000 });

const url = (f: Awaited<ReturnType<typeof formalFixture>>) =>
  `/workspace/formal-books?book=${f.book.id}&company=${f.company.id}&period=${f.book.period}`;

async function openDesk(page: import('@playwright/test').Page) {
  await page.getByText('出纳付款审批（制单 / 资金审批 / 银行回执）', { exact: true }).click();
  const desk = page.getByRole('region', { name: '出纳付款审批台', exact: true });
  await expect(desk).toBeVisible();
  return desk;
}

async function prepareExplicitBook(request: import('@playwright/test').APIRequestContext) {
  const f = await formalFixture(request);
  await checked(
    await request.put(`/api/books/${f.book.id}/members/local-business-finance`, {
      headers: f.headers,
      data: { role: 'editor' },
    }),
    200,
  );
  const ref = `SQ-FIX01-${f.tag}`;
  const snapshot = await checked(
    await request.post(`/api/books/${f.book.id}/oa-snapshots`, {
      headers: f.headers,
      data: {
        oa_event_id: `OA-FIX01-${f.tag}`,
        oa_version: 1,
        period: f.book.period,
        title: '虚构 OA 维修费核准',
        approved_by: '虚构审批人',
        approved_at: '2026-10-10T09:00:00+08:00',
        lines: [{ account_code: '2202', amount_cents: 120000, description: '虚构维修费核准' }],
      },
    }),
    201,
  );
  await checked(
    await request.post(`/api/books/${f.book.id}/payment-ledger/import`, {
      headers: f.headers,
      data: {
        source_type: 'payment_request',
        rows: [
          {
            source_ref: ref,
            oa_snapshot_id: snapshot.id,
            oa_event_id: snapshot.oa_event_id,
            oa_line_no: 1,
            supplier_name: '虚构维修供应商',
            payee_account: '6222 0000 0000 0099',
            amount: '1200.00',
            payment_date: '2026-10-20',
            invoice_status: 'none',
            account_code: '2202',
            counter_account_code: '1002',
          },
        ],
      },
    }),
    201,
  );
  await checked(
    await request.put(`/api/treasury/funding/policy/${f.book.id}`, {
      headers: f.headers,
      data: { mode: 'explicit', reason: '本地虚构场景启用显式资金授权' },
    }),
    200,
  );
  await checked(
    await request.put(
      `/api/treasury/funding/authorizations/local-business-finance?book_id=${f.book.id}`,
      {
        headers: f.headers,
        data: { auth_role: 'payment_maker', reason: '本地虚构场景授予付款制单' },
      },
    ),
    200,
  );
  await checked(
    await request.put(
      `/api/treasury/funding/authorizations/local-accountant?book_id=${f.book.id}`,
      {
        headers: f.headers,
        data: { auth_role: 'payment_approver', reason: '本地虚构场景授予付款审批' },
      },
    ),
    200,
  );
  const sources = await checked(
    await request.get('/api/treasury/funding/sources', {
      headers: f.headers,
      params: { book_id: f.book.id },
    }),
    200,
  );
  const source = sources.items.find((item: { source_ref: string }) => item.source_ref === ref);
  expect(source, JSON.stringify(sources)).toBeTruthy();
  expect(source.approval_status).toBe('approved');
  expect(source.source_status).toBe('payable');
  expect(source.settlement_status).toBe('unpaid');
  return { f, source, ref };
}

async function runExplicitFlow(
  page: import('@playwright/test').Page,
  request: import('@playwright/test').APIRequestContext,
  viewport: { name: string; width: number; height: number },
) {
  const { f, source, ref } = await prepareExplicitBook(request);
  await page.setViewportSize({ width: viewport.width, height: viewport.height });
  await pinPersona(page, 'finance');
  await page.goto(url(f));
  let desk = await openDesk(page);

  // 显式资金授权：只有 payment_maker 能制单，来源表脱敏展示已付/占用/剩余。
  await expect(desk).toContainText('我的岗位：');
  await expect(desk).toContainText('制单可用');
  await expect(desk).toContainText('放款审批不可用');
  await expect(desk).toContainText('合格复核员');
  const sourcesRegion = desk.getByRole('region', { name: '核准来源（脱敏）' });
  await expect(sourcesRegion).toBeVisible();
  await expect(sourcesRegion).toContainText(ref);
  await expect(sourcesRegion).toContainText('虚构维修供应商');
  await expect(sourcesRegion).toContainText(source.payee_account_masked ?? '6222 **** **** 0099');
  await expect(sourcesRegion).toContainText('1,200.00');
  await expect(sourcesRegion).toContainText('0.00');

  const select = desk.getByLabel('发起来源', { exact: true });
  await expect(select).toBeVisible();
  const optionText = await select.locator(`option[value="${source.id}"]`).textContent();
  expect(optionText).toContain(ref);
  expect(optionText).toContain('1,200.00');

  // 不选来源时明确拦截，避免创建无来源付款指令。
  await desk.getByLabel('收款人', { exact: true }).fill('虚构维修供应商');
  await desk.getByLabel('收款账号', { exact: true }).fill('6222 0000 0000 0099');
  await desk.getByLabel('金额（元）', { exact: true }).fill('1200');
  await desk.getByRole('button', { name: '创建付款指令', exact: true }).click();
  await expect(desk.getByRole('alert')).toContainText('请选择已核准的付款来源');
  await expect(desk.getByLabel('收款人', { exact: true })).toHaveValue('虚构维修供应商');
  await expect(desk.getByLabel('收款账号', { exact: true })).toHaveValue('6222 0000 0000 0099');
  await expect(desk.getByLabel('金额（元）', { exact: true })).toHaveValue('1200');

  // 来源核准信息不一致：后端拒绝且前端保留已填现场（不泄露完整账号）。
  await select.selectOption(source.id);
  await desk.getByLabel('收款人', { exact: true }).fill('虚构错误收款人');
  await desk.getByRole('button', { name: '创建付款指令', exact: true }).click();
  await expect(desk.getByRole('alert')).toContainText('与核准来源不一致');
  await expect(desk.getByLabel('收款人', { exact: true })).toHaveValue('虚构错误收款人');
  await expect(desk.getByLabel('金额（元）', { exact: true })).toHaveValue('1200');
  await expect(desk).toContainText('本期还没有付款指令。');
  await expect(desk).not.toContainText('6222000000000099');
  await expect(desk).not.toContainText('6222 0000 0000 0099');

  // 按核准来源信息填写后成功创建，指令行展示脱敏来源。
  await desk.getByLabel('收款人', { exact: true }).fill('虚构维修供应商');
  await desk.getByLabel('收款账号', { exact: true }).fill('6222 0000 0000 0099');
  await desk.getByRole('button', { name: '创建付款指令', exact: true }).click();
  await expect(desk.getByRole('status')).toContainText('付款指令已创建');
  await expect(desk).toContainText('共 1 笔付款指令');
  const orderRow = desk.locator('table').last().locator('tbody tr').first();
  await expect(orderRow).toContainText('虚构维修供应商');
  await expect(orderRow).toContainText(ref);
  await expect(orderRow).toContainText('1,200.00');
  await expect(orderRow).toContainText('草稿');
  await expect(desk.getByLabel('收款人', { exact: true })).toHaveValue('');

  await desk.getByRole('button', { name: '提交审批', exact: true }).click();
  await expect(desk).toContainText('待审批');
  await page.screenshot({
    path: `tmp_test/fsc-saas-v2/20261217-v2/fix01/green/e2e/opt02-fix01-finance-${viewport.name}.png`,
    fullPage: true,
  });

  // 资金审批人（不同身份）放款。
  await pinPersona(page, 'accountant');
  await page.goto(url(f));
  desk = await openDesk(page);
  await expect(desk).toContainText('放款审批可用');
  await desk.getByRole('button', { name: '批准放款', exact: true }).click();
  await expect(desk).toContainText('已批准');
  await expect(desk).toContainText('制单人与审批人不是同一人');
  const orders = await checked(
    await request.get('/api/treasury/payment-orders', {
      headers: f.headers,
      params: { book_id: f.book.id },
    }),
    200,
  );
  expect(orders).toHaveLength(1);
  expect(orders[0].status).toBe('approved');
  expect(orders[0].amount_cents).toBe(120000);
  expect(orders[0].funding_source_id).toBe(source.id);
  expect(orders[0].maker_user_id).toBe('local-business-finance');
  expect(orders[0].approver_user_id).toBe('local-accountant');

  // 移除唯一非管理员复核员后，本机 owner 仍具复核权（真实接口返回）。
  const revoked = await request.delete(`/api/books/${f.book.id}/members/local-reviewer`, {
    headers: f.headers,
  });
  expect([200, 204], await revoked.text()).toContain(revoked.status());
  await pinPersona(page, 'finance');
  await page.reload();
  desk = await openDesk(page);
  await expect(desk).toContainText('合格复核员：张丽敏');

  // 本地模式无 MFA，无法通过接口开启「管理层复核分离」制造无复核员事务所；
  // 此处仅在真实 desk 响应上覆盖无复核员字段，验证前端缺岗提示与重检查点击。
  // 后端 reviewer_hint 真值由 tests/test_opt04_effective_conflict_gate.py 覆盖。
  let deskCalls = 0;
  await page.route('**/api/treasury/payment-desk**', async (route) => {
    deskCalls += 1;
    const response = await route.fetch();
    const json = await response.json();
    json.independent_reviewers = [];
    json.reviewer_hint =
      '当前账套没有合格复核员：请由事务所主管安排具备复核能力且无职责冲突的人员，并重新检查岗位授权与复核委托后再办理。';
    await route.fulfill({ response, json });
  });
  await page.reload();
  desk = await openDesk(page);
  await expect(desk).toContainText('当前账套没有合格复核员');
  await expect(desk).toContainText('事务所主管');
  const recheck = desk.getByRole('button', { name: '重新检查复核员', exact: true });
  await expect(recheck).toBeVisible();
  const callsBeforeRecheck = deskCalls;
  const refreshed = page.waitForResponse(
    (response) =>
      response.url().includes('/api/treasury/payment-desk') &&
      response.request().method() === 'GET' &&
      response.status() === 200,
  );
  await recheck.click();
  await refreshed;
  await expect.poll(() => deskCalls).toBeGreaterThan(callsBeforeRecheck);
  await expect(desk).toContainText('当前账套没有合格复核员');
  await page.unroute('**/api/treasury/payment-desk**');
  await page.screenshot({
    path: `tmp_test/fsc-saas-v2/20261217-v2/fix01/green/e2e/opt02-fix01-reviewer-hint-${viewport.name}.png`,
    fullPage: true,
  });
}

test('FIX01 出纳台显式资金授权：来源脱敏、失败现场保留、双人放款与无复核员提示（桌面）', async ({
  page,
  request,
}) => {
  await runExplicitFlow(page, request, { name: 'desktop', width: 1366, height: 900 });
});

test('FIX01 出纳台显式资金授权：来源脱敏、失败现场保留、双人放款与无复核员提示（手机）', async ({
  page,
  request,
}) => {
  await runExplicitFlow(page, request, { name: 'mobile', width: 390, height: 844 });
});
