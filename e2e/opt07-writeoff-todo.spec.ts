import { mkdirSync } from 'node:fs';
import { expect, test } from '@playwright/test';
import { checked, formalFixture } from './formal-fixtures';
import { choosePersona } from './ui-navigation';

const ICBC_RECEIPT_HEADER =
  '回单编号,记账日期,业务类型,付款人户名,付款人账号,收款人户名,收款人账号,金额(小写),摘要,交易用途,合同编号';
const ICBC_STATEMENT_HEADER =
  '交易序号,交易日期,账户户名,账号,对方单位名称,对方账号,借贷标志,发生额,账户余额,摘要,附言,合同编号,关联回单号';

for (const [device, viewport] of [
  ['desktop', { width: 1365, height: 900 }],
  ['mobile', { width: 390, height: 844 }],
] as const) {
  test(`${device} 从回单核销待办完成确认、独立复核、过账并返回原队列`, async ({
    page,
    request,
  }) => {
    test.setTimeout(180_000);
    await page.setViewportSize(viewport);
    const f = await formalFixture(request, false, '回单核销待办');
    const tag = crypto.randomUUID().replace(/-/g, '').slice(0, 8);
    const supplierName = `虚构核销供方-${tag}`;
    const contractNo = `HT-${tag}`;
    const receiptNo = `RC-${tag}`;
    const serialNo = `ST-${tag}`;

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
    const supplier = await checked(
      await request.post(`/api/books/${f.book.id}/ledger/entities`, {
        headers: f.headers,
        data: { kind: 'counterparty', code: `WO-${tag}`, name: supplierName },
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
          amount: '1200.00',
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
          filename: `icbc-statement-${tag}.csv`,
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
              '1200.00',
              '8800.00',
              '虚构货款',
              '虚构付款',
              contractNo,
              receiptNo,
            ].join(','),
          ].join('\n'),
          bank_account_id: bank.id,
          idempotency_key: `opt07-e2e-statement-${tag}`,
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
          filename: `icbc-receipt-${tag}.csv`,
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
              '1200.00',
              '虚构货款',
              '虚构付款',
              contractNo,
            ].join(','),
          ].join('\n'),
          idempotency_key: `opt07-e2e-receipt-${tag}`,
          reason: '本地浏览器虚构回单导入',
        },
      }),
      200,
    );
    await page.goto(
      `/workspace/writeoff?book=${f.book.id}&company=${f.company.id}&period=${f.book.period}`,
    );
    const origin = page.locator(
      `[data-investigation-row="receipt:${receipt.created.receipts[0]}"]`,
    );
    await origin.getByRole('button', { name: '核对候选流水' }).click();
    const match = page.getByRole('dialog', { name: '核对候选流水' });
    await expect(match).toContainText(serialNo);
    await expect(match).toContainText('合同号一致');
    await expect(match.getByRole('button', { name: '均不匹配' })).toBeVisible();
    await match.getByRole('button', { name: '关闭弹窗' }).click();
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
          total: '1200.00',
          allocations: [{ item_id: item.id, amount: '1200.00' }],
          voucher_spec: {
            voucher_date: '2026-10-20',
            voucher_type: '记',
            description: `虚构付款回单核销 ${receiptNo}`,
            lines: [
              {
                account_id: f.accounts[1].id,
                account_version: 1,
                debit: '1200.00',
                credit: '0.00',
                source_ref: '回单核销',
              },
              {
                account_id: f.accounts[0].id,
                account_version: 1,
                debit: '0.00',
                credit: '1200.00',
                source_ref: '回单核销',
              },
            ],
          },
          idempotency_key: `opt07-e2e-order-${tag}`,
          reason: '本地浏览器虚构回单核销待办验证',
        },
      }),
      200,
    );
    expect(created.order.id).toBeTruthy();
    expect(created.order.unallocated).toBe('0.00');
    const orderId = created.order.id as string;

    await page.goto('/workspace/home');
    await page.getByLabel('筛选待办类型').selectOption('writeoff');
    const row = page.locator(`[data-task-key="writeoff:${orderId}"]`);
    await expect(row).toBeVisible();
    await expect(row).toContainText('待办理回单核销');
    await row.getByRole('button', { name: '办理回单核销', exact: true }).click();
    await expect(page).toHaveURL(/\/workspace\/writeoff/);
    await expect(page.getByRole('button', { name: '接受建议', exact: true })).toBeVisible();

    const accept = page.waitForResponse(
      (response) =>
        response.url().endsWith(`/api/writeoff/orders/${orderId}/accept`) && response.ok(),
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
        response.url().endsWith(`/api/writeoff/orders/${orderId}/confirm`) && response.ok(),
    );
    await confirmDialog.getByRole('button', { name: '确认核销', exact: true }).click();
    await confirm;
    await expect(confirmDialog).toHaveCount(0);
    await expect(page.getByText('待复核', { exact: false }).first()).toBeVisible();

    await choosePersona(page, 'reviewer');
    // 切换验证身份会清空工作台并按新身份回到我的待办；此处不能再整页刷新，
    // 否则本地演示会话会恢复默认的制单身份，独立复核将被正确拒绝。
    await expect(page).toHaveURL(/\/workspace\/home(?:[?#]|$)/);
    await page.getByLabel('筛选待办类型').selectOption('writeoff');
    const reviewRow = page.locator(`[data-task-key="writeoff:${orderId}"]`);
    await expect(reviewRow).toBeVisible();
    await reviewRow.getByRole('button', { name: '办理回单核销', exact: true }).click();
    await expect(page).toHaveURL(/\/workspace\/writeoff/);

    await page.getByRole('button', { name: '凭证复核', exact: true }).click();
    const reviewDialog = page.getByRole('dialog', { name: '凭证复核', exact: true });
    await expect(reviewDialog).toBeVisible();
    await reviewDialog.locator('textarea').fill('虚构凭证分录、回单与流水逐项核对一致');
    const review = page.waitForResponse(
      (response) =>
        response.url().endsWith(`/api/writeoff/orders/${orderId}/review`) && response.ok(),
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
        response.url().endsWith(`/api/writeoff/orders/${orderId}/post`) && response.ok(),
    );
    await postDialog.getByRole('button', { name: '确认过账并核销', exact: true }).click();
    await post;
    await expect(postDialog).toHaveCount(0);
    await expect(page.getByText('已过账', { exact: false }).first()).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(
      true,
    );

    mkdirSync('tmp_test/fsc-opt/20261216-opt07-writeoff/screenshots', { recursive: true });
    await page.screenshot({
      path: `tmp_test/fsc-opt/20261216-opt07-writeoff/screenshots/writeoff-${device}-order.png`,
      fullPage: true,
    });

    const itemState = await checked(
      await request.get(`/api/subledger/items/${item.id}/workspace?book_id=${f.book.id}`, {
        headers: f.headers,
      }),
      200,
    );
    expect(itemState.item.remaining_cents).toBe(0);

    await page.getByRole('button', { name: '返回待办', exact: true }).click();
    await expect(page).toHaveURL(/\/workspace\/home/);
    await expect(page.getByLabel('筛选待办类型')).toHaveValue('writeoff');
    await expect(page.getByText('正在读取待办…')).toHaveCount(0);
    await expect(page.locator(`[data-task-key="writeoff:${orderId}"]`)).toHaveCount(0);
    await expect(page.getByText('当前筛选下没有待处理事项')).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(
      true,
    );
    await page.screenshot({
      path: `tmp_test/fsc-opt/20261216-opt07-writeoff/screenshots/writeoff-${device}-queue.png`,
      fullPage: true,
    });
  });
}
