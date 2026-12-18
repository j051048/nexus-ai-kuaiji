import { mkdirSync } from 'node:fs';
import { expect, test, type APIRequestContext, type Page, type Route } from '@playwright/test';
import { checked, formalFixture } from './formal-fixtures';
import { choosePersona } from './ui-navigation';

const SHOTS = 'tmp_test/fsc-opt/20261216-opt10-queue/screenshots';
const ICBC_RECEIPT_HEADER =
  '回单编号,记账日期,业务类型,付款人户名,付款人账号,收款人户名,收款人账号,金额(小写),摘要,交易用途,合同编号';
const ICBC_STATEMENT_HEADER =
  '交易序号,交易日期,账户户名,账号,对方单位名称,对方账号,借贷标志,发生额,账户余额,摘要,附言,合同编号,关联回单号';

type Fixture = Awaited<ReturnType<typeof formalFixture>>;

interface QueueContext {
  f: Fixture;
  tag: string;
  bank: { id: string };
  sequence: number;
}

interface QueueOrder {
  id: string;
  orderNo: string;
  supplierName: string;
}

async function activeTaskKey(page: Page) {
  return page.evaluate(() => {
    const active = document.activeElement as HTMLElement | null;
    return active?.closest('[data-task-key]')?.getAttribute('data-task-key') ?? '';
  });
}

async function noOverflow(page: Page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(
    true,
  );
}

async function setupWriteoff(request: APIRequestContext, prefix: string): Promise<QueueContext> {
  const f = await formalFixture(request, false, prefix);
  const tag = crypto.randomUUID().replace(/-/g, '').slice(0, 8);
  await checked(
    await request.post('/api/subledger/control-accounts', {
      headers: f.headers,
      data: {
        book_id: f.book.id,
        kind: 'payable',
        control_account_id: f.accounts[1].id,
        control_account_version: 1,
        effective_from: '2026-01',
        reason: '虚构应付控制科目配置',
      },
    }),
  );
  const bank = await checked(
    await request.post('/api/subledger/bank-accounts', {
      headers: f.headers,
      data: {
        book_id: f.book.id,
        name: `虚构基本户-${tag}`,
        currency: 'CNY',
        ledger_account_id: f.accounts[0].id,
        ledger_account_version: 1,
        aux: {},
        reason: '虚构银行账户映射',
      },
    }),
  );
  return { f, tag, bank, sequence: 0 };
}

async function createWriteoffOrder(
  request: APIRequestContext,
  ctx: QueueContext,
  amount: string,
): Promise<QueueOrder> {
  ctx.sequence += 1;
  const serial = String(ctx.sequence).padStart(2, '0');
  const f = ctx.f;
  const supplierName = `虚构队列供方-${ctx.tag}-${serial}`;
  const contractNo = `HT-${ctx.tag}-${serial}`;
  const receiptNo = `RC-${ctx.tag}-${serial}`;
  const serialNo = `ST-${ctx.tag}-${serial}`;
  const supplier = await checked(
    await request.post(`/api/books/${f.book.id}/ledger/entities`, {
      headers: f.headers,
      data: { kind: 'counterparty', code: `WO-${ctx.tag}-${serial}`, name: supplierName },
    }),
  );
  const item = await checked(
    await request.post('/api/subledger/items', {
      headers: f.headers,
      data: {
        book_id: f.book.id,
        kind: 'payable',
        counterparty_id: supplier.id,
        control_account_id: f.accounts[1].id,
        control_account_version: 1,
        original_date: '2026-10-05',
        due_date: '2026-10-28',
        amount,
        reason: '虚构未结应付款项',
      },
    }),
  );
  const statement = await checked(
    await request.post('/api/writeoff/imports', {
      headers: f.reviewer,
      data: {
        book_id: f.book.id,
        bank: 'icbc',
        kind: 'bank_statement',
        filename: `icbc-statement-${ctx.tag}-${serial}.csv`,
        content: [
          ICBC_STATEMENT_HEADER,
          [
            serialNo,
            '2026-10-20',
            f.company.name,
            '622200001234',
            supplierName,
            '622200009999',
            '借',
            amount,
            '8800.00',
            '虚构货款',
            '虚构付款',
            contractNo,
            receiptNo,
          ].join(','),
        ].join('\n'),
        bank_account_id: ctx.bank.id,
        idempotency_key: `opt10-e2e-statement-${ctx.tag}-${serial}`,
        reason: '本地浏览器虚构流水导入',
      },
    }),
    200,
  );
  const receipt = await checked(
    await request.post('/api/writeoff/imports', {
      headers: f.headers,
      data: {
        book_id: f.book.id,
        bank: 'icbc',
        kind: 'bank_receipt',
        filename: `icbc-receipt-${ctx.tag}-${serial}.csv`,
        content: [
          ICBC_RECEIPT_HEADER,
          [
            receiptNo,
            '2026-10-20',
            '付款',
            f.company.name,
            '622200001234',
            supplierName,
            '622200009999',
            amount,
            '虚构货款',
            '虚构付款',
            contractNo,
          ].join(','),
        ].join('\n'),
        idempotency_key: `opt10-e2e-receipt-${ctx.tag}-${serial}`,
        reason: '本地浏览器虚构回单导入',
      },
    }),
    200,
  );
  const created = await checked(
    await request.post('/api/writeoff/orders', {
      headers: f.headers,
      data: {
        book_id: f.book.id,
        scenario: 'other',
        counterparty_name: supplierName,
        counterparty_id: supplier.id,
        contract_no: contractNo,
        source_type: 'receipt',
        receipt_id: receipt.created.receipts[0],
        bank_line_id: statement.created.statement_lines[0],
        total: amount,
        allocations: [{ item_id: item.id, amount }],
        voucher_spec: {
          voucher_date: '2026-10-20',
          voucher_type: '记',
          description: `虚构付款回单核销 ${receiptNo}`,
          lines: [
            {
              account_id: f.accounts[1].id,
              account_version: 1,
              debit: amount,
              credit: '0.00',
              source_ref: '回单核销',
            },
            {
              account_id: f.accounts[0].id,
              account_version: 1,
              debit: '0.00',
              credit: amount,
              source_ref: '回单核销',
            },
          ],
        },
        idempotency_key: `opt10-e2e-order-${ctx.tag}-${serial}`,
        reason: '本地浏览器虚构待办队列验证',
      },
    }),
    200,
  );
  expect(created.order.id).toBeTruthy();
  expect(created.order.unallocated).toBe('0.00');
  return {
    id: created.order.id as string,
    orderNo: created.order.order_no as string,
    supplierName,
  };
}

for (const [device, viewport] of [
  ['desktop', { width: 1365, height: 900 }],
  ['mobile', { width: 390, height: 844 }],
] as const) {
  test(`${device} 待办失败重试直达、独立复核办结返回并继续下一条`, async ({ page, request }) => {
    test.setTimeout(240_000);
    await page.setViewportSize(viewport);
    const ctx = await setupWriteoff(request, '待办直达');
    const firstCreated = await createWriteoffOrder(request, ctx, '1200.00');
    const secondCreated = await createWriteoffOrder(request, ctx, '300.00');

    await page.goto('/workspace/home');
    await page.getByLabel('筛选待办类型').selectOption('writeoff');
    await page.getByLabel('搜索工作事项').fill(ctx.tag);
    const rows = page.locator('[data-task-key^="writeoff:"]');
    await expect(rows).toHaveCount(2);
    const firstKey = await rows.first().getAttribute('data-task-key');
    expect(firstKey).toBeTruthy();
    const firstId = firstKey!.slice('writeoff:'.length);
    const first = [firstCreated, secondCreated].find((order) => order.id === firstId)!;
    const other = first.id === firstCreated.id ? secondCreated : firstCreated;
    const firstRow = page.locator(`[data-task-key="writeoff:${first.id}"]`);
    const openButton = firstRow.locator('.task-open-button');
    await expect(openButton).toContainText('办理回单核销');

    // 读取失败：显示可重试错误且不离开队列；点击重试后重新核验并直达真实对象。
    let failed = false;
    const failOnce = async (route: Route) => {
      if (failed) {
        await route.continue();
        return;
      }
      failed = true;
      await route.fulfill({
        status: 503,
        contentType: 'application/json',
        body: JSON.stringify({ detail: '虚构待办服务暂不可用' }),
      });
    };
    await page.route('**/api/workspace/tasks/writeoff/*', failOnce);
    await openButton.click();
    await expect(page.locator('.workspace-load-error')).toBeVisible();
    await expect(page.getByRole('button', { name: '重新读取待办', exact: true })).toBeVisible();
    await expect(page).toHaveURL(/\/workspace\/home/);
    await page.unroute('**/api/workspace/tasks/writeoff/*');
    await page.getByRole('button', { name: '重新读取待办', exact: true }).click();
    await expect(page).toHaveURL(/\/workspace\/writeoff/);
    await expect(page.getByRole('button', { name: '接受建议', exact: true })).toBeVisible();
    await noOverflow(page);

    // 接受建议不等于确认；确认核销只生成待独立复核的手工凭证草稿。
    const accept = page.waitForResponse(
      (response) =>
        response.url().endsWith(`/api/writeoff/orders/${first.id}/accept`) && response.ok(),
    );
    await page.getByRole('button', { name: '接受建议', exact: true }).click();
    await accept;
    await expect(page.getByText('已接受建议', { exact: false }).first()).toBeVisible();
    await page.getByRole('button', { name: '确认核销', exact: true }).click();
    const confirmDialog = page.getByRole('dialog', { name: '确认核销', exact: true });
    await expect(confirmDialog).toBeVisible();
    await confirmDialog.locator('textarea').fill('虚构回单、流水与未结应付款项核对一致');
    const confirm = page.waitForResponse(
      (response) =>
        response.url().endsWith(`/api/writeoff/orders/${first.id}/confirm`) && response.ok(),
    );
    await confirmDialog.getByRole('button', { name: '确认核销', exact: true }).click();
    await confirm;
    await expect(confirmDialog).toHaveCount(0);

    // 独立复核人从同一待办直达，完成复核与过账。
    await choosePersona(page, 'reviewer');
    await expect(page).toHaveURL(/\/workspace\/home(?:[?#]|$)/);
    await page.getByLabel('筛选待办类型').selectOption('writeoff');
    await page.getByLabel('搜索工作事项').fill(ctx.tag);
    const reviewRow = page.locator(`[data-task-key="writeoff:${first.id}"]`);
    await expect(reviewRow).toBeVisible();
    await reviewRow.locator('.task-open-button').click();
    await expect(page).toHaveURL(/\/workspace\/writeoff/);
    await page.getByRole('button', { name: '凭证复核', exact: true }).click();
    const reviewDialog = page.getByRole('dialog', { name: '凭证复核', exact: true });
    await expect(reviewDialog).toBeVisible();
    await reviewDialog.locator('textarea').fill('虚构凭证分录、回单与流水逐项核对一致');
    const review = page.waitForResponse(
      (response) =>
        response.url().endsWith(`/api/writeoff/orders/${first.id}/review`) && response.ok(),
    );
    await reviewDialog.getByRole('button', { name: '通过复核', exact: true }).click();
    await review;
    await expect(reviewDialog).toHaveCount(0);
    const postButton = page.getByRole('button', { name: '过账并核销', exact: true });
    await expect(postButton).toBeEnabled();
    await postButton.click();
    const postDialog = page.getByRole('dialog', { name: '过账并核销', exact: true });
    await expect(postDialog).toBeVisible();
    const post = page.waitForResponse(
      (response) =>
        response.url().endsWith(`/api/writeoff/orders/${first.id}/post`) && response.ok(),
    );
    await postDialog.getByRole('button', { name: '确认过账并核销', exact: true }).click();
    await post;
    await expect(postDialog).toHaveCount(0);
    await expect(page.getByText('已过账', { exact: false }).first()).toBeVisible();

    // 办结后返回原队列：筛选保留、原行消失、提示下一条且不会自动确认。
    await page.getByRole('button', { name: '返回待办', exact: true }).click();
    await expect(page).toHaveURL(/\/workspace\/home/);
    await expect(page.getByLabel('筛选待办类型')).toHaveValue('writeoff');
    await expect(page.getByLabel('搜索工作事项')).toHaveValue(ctx.tag);
    await expect(page.getByText('正在读取待办…')).toHaveCount(0);
    await expect(page.locator(`[data-task-key="writeoff:${first.id}"]`)).toHaveCount(0);
    await expect(page.locator(`[data-task-key="writeoff:${other.id}"]`)).toHaveCount(1);
    await expect(
      page.locator(`[data-task-key="writeoff:${other.id}"] .task-open-button`),
    ).toBeFocused();
    const banner = page.locator('.workspace-continue-banner');
    await expect(banner).toBeVisible();
    await expect(banner).toContainText(other.orderNo);
    await expect(banner).toContainText('不会自动确认');
    await expect(banner.getByRole('button', { name: '继续下一条', exact: true })).toBeVisible();
    await noOverflow(page);
    mkdirSync(SHOTS, { recursive: true });
    await page.screenshot({
      path: `${SHOTS}/opt10-${device}-home-continue.png`,
      fullPage: true,
    });

    await banner.getByRole('button', { name: '继续下一条', exact: true }).click();
    await expect(page).toHaveURL(/\/workspace\/writeoff/);
    await expect(
      page.locator('.writeoff-badge').filter({ hasText: '待接受建议' }).first(),
    ).toBeVisible();
    await expect(page.getByText('已接受建议', { exact: false })).toHaveCount(0);
    const untouched = await checked(
      await request.get(`/api/writeoff/orders/${other.id}`, { headers: ctx.f.headers }),
      200,
    );
    expect(untouched.suggestion_status).toBe('pending');
    expect(untouched.writeoff_status).toBe('open');

    // 最后一条：返回后不再提示继续，仅保留普通办理入口。
    await page.getByRole('button', { name: '返回待办', exact: true }).click();
    await expect(page).toHaveURL(/\/workspace\/home/);
    await expect(page.getByLabel('筛选待办类型')).toHaveValue('writeoff');
    await expect(page.getByLabel('搜索工作事项')).toHaveValue(ctx.tag);
    await expect(page.locator(`[data-task-key="writeoff:${other.id}"]`)).toHaveCount(1);
    await expect(
      page.locator(`[data-task-key="writeoff:${other.id}"] .task-open-button`),
    ).toBeFocused();
    await expect(page.locator('.workspace-continue-banner')).toHaveCount(0);
    await expect(page.getByRole('button', { name: '处理下一项', exact: true })).toBeVisible();
    await noOverflow(page);
    await page.screenshot({ path: `${SHOTS}/opt10-${device}-home-last.png`, fullPage: true });
  });

  test(`${device} 收件箱待办展示未完成事项、J/K 直达、返回保留页签焦点并可暂不继续`, async ({
    page,
    request,
  }) => {
    test.setTimeout(240_000);
    await page.setViewportSize(viewport);
    const ctx = await setupWriteoff(request, '待办队列');

    // 空队列：筛选与搜索没有匹配时明确说明，不留下空白区域。
    await page.goto('/workspace/home');
    await page.getByLabel('筛选待办类型').selectOption('writeoff');
    await page.getByLabel('搜索工作事项').fill(`不存在的待办-${ctx.tag}`);
    await expect(page.getByText('当前筛选下没有待处理事项')).toBeVisible();

    const firstCreated = await createWriteoffOrder(request, ctx, '1200.00');
    const secondCreated = await createWriteoffOrder(request, ctx, '300.00');
    await page.goto('/workspace/inbox');
    await page.getByRole('tab', { name: /^今天/ }).click();
    await expect(page.getByRole('tab', { name: /^今天/ })).toHaveAttribute('aria-selected', 'true');
    const myRows = [firstCreated, secondCreated].map((order) =>
      page.locator(`[data-task-key="writeoff:${order.id}"]`),
    );
    for (const row of myRows) await expect(row).toBeVisible();
    await expect(myRows[0].locator('.firm-inbox-facts')).toContainText('金额');
    await expect(myRows[0].locator('.firm-inbox-facts')).toContainText('负责人');
    await expect(myRows[0].locator('.firm-inbox-next-step')).toContainText('未完成事项');
    await expect(myRows[0].locator('.firm-inbox-next-step')).toContainText('下一步');

    const rows = page.locator('[data-task-key^="writeoff:"]');
    const keys = await rows.evaluateAll((nodes) =>
      nodes.map((node) => node.getAttribute('data-task-key') ?? ''),
    );
    expect(keys).toContain(`writeoff:${firstCreated.id}`);
    expect(keys).toContain(`writeoff:${secondCreated.id}`);
    expect(keys.length).toBeGreaterThanOrEqual(2);

    // 标题处无输入焦点：J 进入队列，J/K 移动真实焦点，Enter 打开聚焦行对应对象。
    await page.locator('.firm-inbox h1').click();
    await page.keyboard.press('j');
    await expect.poll(() => activeTaskKey(page)).toBe(keys[0]);
    await page.keyboard.press('j');
    await expect.poll(() => activeTaskKey(page)).toBe(keys[1]);
    await page.keyboard.press('k');
    await expect.poll(() => activeTaskKey(page)).toBe(keys[0]);
    await page.keyboard.press('Enter');
    await expect(page).toHaveURL(/\/workspace\/writeoff/);
    await expect(page.getByRole('button', { name: '返回事务所待办', exact: true })).toBeVisible();

    // 返回事务所待办：今天页签、行与焦点保留，出现下一条入口。
    await page.getByRole('button', { name: '返回事务所待办', exact: true }).click();
    await expect(page).toHaveURL(/\/workspace\/inbox/);
    await expect(page.getByRole('tab', { name: /^今天/ })).toHaveAttribute('aria-selected', 'true');
    await expect(rows.first()).toBeVisible();
    const inboxContinue = page.locator('.firm-inbox-continue');
    await expect(inboxContinue).toBeVisible();
    await expect(inboxContinue).toContainText('下一条');
    await expect.poll(() => activeTaskKey(page)).toBe(keys[0]);
    await noOverflow(page);
    await page.screenshot({
      path: `${SHOTS}/opt10-${device}-inbox-return.png`,
      fullPage: true,
    });

    // 暂不继续：仅关闭本次提示，不自动打开任何事项。
    await inboxContinue.getByRole('button', { name: '暂不继续', exact: true }).click();
    await expect(inboxContinue).toHaveCount(0);
    const keyHint = page.locator('.firm-inbox-list > .task-key-hint');
    if (device === 'desktop') await expect(keyHint).toBeVisible();
    else await expect(keyHint).toBeHidden();

    // 指派他人后行内显示责任人，并只在授权范围内提供催办。
    const assigned = await request.post('/api/firm/tasks/assign', {
      headers: ctx.f.headers,
      data: {
        tasks: [{ kind: 'writeoff', ref: firstCreated.id }],
        assignee_id: 'local-reviewer',
        due_on: null,
        note: '虚构待办转交',
      },
    });
    expect(assigned.status(), await assigned.text()).toBe(200);
    await page.getByRole('button', { name: '刷新', exact: true }).click();
    const assignedRow = page.locator(`[data-task-key="writeoff:${firstCreated.id}"]`);
    await expect(assignedRow).toContainText('吴倩 处理中');
    const remindButton = assignedRow.getByRole('button', { name: '催办', exact: true });
    await expect(remindButton).toBeVisible();
    await remindButton.click();
    await expect(page.getByRole('status').filter({ hasText: '已向 吴倩 发送催办' })).toBeVisible();

    // 转交他人：在备注里输入 J/K 只进入输入框，不会触发队列快捷键。
    await assignedRow.getByRole('button', { name: '转交他人', exact: true }).click();
    const bulk = page.locator('.firm-inbox-bulk');
    await expect(bulk).toBeVisible();
    const note = bulk.getByLabel('备注', { exact: true });
    await note.click();
    await page.keyboard.type('jk');
    await expect(note).toHaveValue('jk');
    expect(await page.evaluate(() => (document.activeElement as HTMLElement | null)?.tagName)).toBe(
      'INPUT',
    );
    await expect.poll(() => activeTaskKey(page)).toBe('');
    await noOverflow(page);
    await page.screenshot({
      path: `${SHOTS}/opt10-${device}-inbox-assign.png`,
      fullPage: true,
    });
  });
}
