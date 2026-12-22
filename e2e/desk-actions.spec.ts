import { expect, test, type Page } from '@playwright/test';
import { pinPersona } from './n04-tax-fixtures';

async function start(page: Page, width: number, bank = false, submitted = false) {
  await page.setViewportSize({ width, height: 844 });
  await pinPersona(page, 'accountant');
  const task = {
    key: 'assigned-ex',
    ref: 'exception-test',
    kind: bank ? 'bank_intake' : 'case',
    book_id: bank ? 'bank-book' : undefined,
    company_id: 'test-company',
    company_name: '合成出租车公司',
    period: '2026-10',
    title: '核对原票',
    state: bank ? 'bank_receipt' : 'open',
    responsible: '核算会计',
    bucket: 'action',
    action_label: '查补件',
  };
  await page.route('**/api/workspace/tasks?*', async (route) => {
    if (new URL(route.request().url()).searchParams.has('company_id')) return route.continue();
    const response = await route.fetch();
    const data = await response.json();
    await route.fulfill({
      response,
      json: {
        ...data,
        tasks: [task],
        pagination: { ...data.pagination, total: 1 },
        counts: { ...data.counts, action: 1 },
      },
    });
  });
  await page.route(/\/api\/cases\/exception-test(?:\?|$)/, (route) =>
    route.fulfill({
      json: {
        id: task.ref,
        title: task.title,
        period: task.period,
        company_name: task.company_name,
        company_id: task.company_id,
        kind: 'exception',
        state: submitted ? 'response_submitted' : 'open',
        request_reason: '仅供内部核对',
        required_fields: [],
        version: 1,
        permissions: { manage: true, respond: false, upload: false },
        priority: 'normal',
      },
    }),
  );
  await page.route(/\/api\/cases\/exception-test\/assignees/, (route) =>
    route.fulfill({ json: { assignees: [{ user_id: 'B', name: '核算员' }] } }),
  );
  await page.goto('/workspace/workbench');
  const row = page.locator('[data-desk-key="assigned-ex"]');
  await expect(row).toBeVisible();
  return row;
}

test('未指定账套的岗位首页不抢读全量账套统计，主动选账仍能读取', async ({ page }) => {
  const workbench: string[] = [];
  page.on('request', (req) => {
    if (new URL(req.url()).pathname === '/api/workbench') workbench.push(req.url());
  });
  await start(page, 1366);
  expect(workbench).toHaveLength(0);
  const picker = page.getByLabel('选择单位、账套和月份', { exact: true });
  await picker.focus();
  await expect(picker.locator('option:not([value=""])').first()).toBeAttached();
  expect(workbench).toHaveLength(1);
});

for (const width of [390, 1366]) {
  test('异常直达时预选唯一人选，不复用内部说明 ' + width, async ({ page }) => {
    await (await start(page, width)).click();
    await expect(page.getByLabel('异常处理操作')).toHaveValue('assign');
    await expect(page.getByLabel('异常责任人')).toHaveValue('B');
    await expect(page.getByLabel('异常处理依据')).toHaveValue('');
    await expect(page.getByRole('button', { name: '确认指派', exact: true })).toBeDisabled();
    await page.getByLabel('异常处理操作').selectOption('comment');
    await page.getByLabel('异常处理依据').fill('内部核对内容不得带出');
    await page.getByLabel('异常处理操作').selectOption('assign');
    await expect(page.getByLabel('异常处理依据')).toHaveValue('');
    await page.getByRole('button', { name: '请补充驾驶员代付依据', exact: true }).click();
    await expect(page.getByLabel('异常处理依据')).toHaveValue('请补充驾驶员代付依据');
    await expect(page.getByRole('button', { name: '确认指派', exact: true })).toBeEnabled();
  });
}
test('手机从待办进入回单登记时切换提示独占一行、可关闭', async ({ page }) => {
  await (await start(page, 390, true)).click();
  const message = page.locator('.toast');
  await expect(message).toContainText('已切换到');
  expect(await message.evaluate((el) => getComputedStyle(el).position)).toBe('static');
  await expect(message).toBeInViewport();
  await message.getByRole('button', { name: '关闭消息' }).click();
  await expect(message).toHaveCount(0);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(391);
});

test('退回补件与接受互斥，必须填依据并带上当前版本', async ({ page }) => {
  const requests: { expected_version: number; decision: string; reason: string }[] = [];
  await page.route('**/api/cases/exception-test/review-response**', async (route) => {
    requests.push(route.request().postDataJSON());
    await route.fulfill({ status: 409, json: { detail: '任务已更新，请刷新' } });
  });
  await (await start(page, 390, false, true)).click();
  const reject = page.getByRole('button', { name: '退回补件', exact: true });
  await expect(reject).toBeDisabled();
  await expect(page.getByRole('button', { name: '接受补件并更新证据版本' })).toBeDisabled();
  await page.getByLabel('异常处理依据').fill('请提供代付流水');
  await reject.click();
  await expect(page.locator('.case-request')).toBeVisible();
  await expect.poll(() => requests.length).toBe(1);
  expect(requests[0]).toMatchObject({
    expected_version: 1,
    reason: '请提供代付流水',
    decision: 'return',
  });
  await expect(page.getByRole('button', { name: '确认关闭任务' })).toHaveCount(0);
});
for (const [view, title] of [
  ['review', /集中复核/],
  ['cases', /异常与补件/],
] as const) {
  test('从工作链接直达不预取会计页的账套明细 ' + view, async ({ page }) => {
    await pinPersona(page, 'accountant');
    const accounting: string[] = [];
    page.on('request', (req) => {
      const u = new URL(req.url());
      if (
        u.pathname === '/api/workbench' &&
        u.searchParams.get('limit') === '20' &&
        u.searchParams.has('filter')
      )
        accounting.push(u.pathname + u.search);
    });
    await page.goto('/workspace/' + view);
    await expect(page.getByRole('heading', { name: title }).first()).toBeVisible();
    await expect(
      page.getByLabel('选择单位、账套和月份', { exact: true }).locator('option').nth(1),
    ).toBeAttached();
    expect(accounting).toHaveLength(0);
  });
}
