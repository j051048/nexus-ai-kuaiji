import { mkdirSync } from 'node:fs';
import { expect, test } from '@playwright/test';
import { checked, formalFixture } from './formal-fixtures';

const ICBC_RECEIPT_HEADER =
  '回单编号,记账日期,业务类型,付款人户名,付款人账号,收款人户名,收款人账号,金额(小写),摘要,交易用途,合同编号';
const ICBC_STATEMENT_HEADER =
  '交易序号,交易日期,账户户名,账号,对方单位名称,对方账号,借贷标志,发生额,账户余额,摘要,附言,合同编号,关联回单号';

for (const [device, viewport] of [
  ['desktop', { width: 1365, height: 900 }],
  ['mobile', { width: 390, height: 844 }],
] as const) {
  test(`${device} 从银行未匹配回单发起业务调查、人工确认生成草稿单并返回原回单`, async ({
    page,
    request,
  }) => {
    test.setTimeout(180_000);
    await page.setViewportSize(viewport);
    const f = await formalFixture(request, false, '业务调查');
    const tag = crypto.randomUUID().replace(/-/g, '').slice(0, 8);
    const supplierName = `虚构调查供方-${tag}`;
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
        data: { kind: 'counterparty', code: `BI-${tag}`, name: supplierName },
      }),
    );
    const bank = await checked(
      await request.post('/api/subledger/bank-accounts', {
        headers: f.headers,
        data: {
          book_id: f.book.id,
          name: `虚构调查基本户-${tag}`,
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
    await checked(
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
          idempotency_key: `opt11-e2e-statement-${tag}`,
          reason: '本地浏览器虚构流水导入',
        },
      }),
      200,
    );
    const receiptResp = await checked(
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
          idempotency_key: `opt11-e2e-receipt-${tag}`,
          reason: '本地浏览器虚构回单导入',
        },
      }),
      200,
    );
    const receiptId = receiptResp.created.receipts[0] as string;
    expect(receiptId).toBeTruthy();

    await page.goto(
      `/workspace/writeoff?book=${encodeURIComponent(f.book.id)}&company=${encodeURIComponent(
        f.company.id,
      )}&period=2026-10`,
    );
    const row = page.locator(`[data-investigation-row="receipt:${receiptId}"]`);
    await expect(row).toBeVisible({ timeout: 20_000 });
    await row.getByRole('button', { name: '发起调查', exact: true }).click();
    const dialog = page.getByRole('dialog', { name: '业务调查', exact: true });
    await expect(dialog).toBeVisible();

    const conclusion = dialog.getByRole('region', { name: '调查结论' });
    await expect(conclusion).toContainText('可生成核销草稿单（待人工确认）', {
      timeout: 20_000,
    });
    await expect(conclusion).toContainText('不自动确认核销');
    await expect(dialog.getByRole('region', { name: '差异' })).toContainText('唯一候选匹配');
    await expect(dialog.getByRole('region', { name: '未检查范围' })).toContainText(
      '未检查线下合同',
    );
    const owner = dialog.getByRole('region', { name: '责任人与下一步' });
    await expect(owner).toContainText('责任');
    await expect(owner).toContainText('下一步');
    await expect(owner).toContainText('预览写动作并由人工明确确认');

    const evidence = dialog.getByRole('region', { name: '证据' });
    const evidenceButton = evidence.getByRole('button').first();
    await evidenceButton.click();
    await expect(evidence.locator('.bi-evidence-detail').first()).toBeVisible();
    await expect(evidence).toContainText('版本');

    // 调查本身只读：结论出现后核销单仍为 0，草稿只能在人工预览并明确确认后生成。
    const before = await checked(
      await request.get(`/api/writeoff/overview?book_id=${f.book.id}`, {
        headers: f.headers,
      }),
      200,
    );
    expect(before.orders).toHaveLength(0);
    expect(before.receipts.find((r: { id: string }) => r.id === receiptId).state).toBe('unmatched');

    await dialog.getByRole('button', { name: '预览写动作（不执行）' }).click();
    await expect(dialog.getByText('待生成核销草稿单（预览，不写账）')).toBeVisible({
      timeout: 15_000,
    });
    const confirmButton = dialog.getByRole('button', { name: '人工确认并生成核销草稿单' });
    await expect(confirmButton).toBeDisabled();
    await dialog.getByRole('checkbox').check();
    await expect(confirmButton).toBeEnabled();
    const afterPreview = await checked(
      await request.get(`/api/writeoff/overview?book_id=${f.book.id}`, {
        headers: f.headers,
      }),
      200,
    );
    expect(afterPreview.orders).toHaveLength(0);

    mkdirSync('tmp_test/fsc-opt/20261216-opt11-investigation/screenshots', { recursive: true });
    await page.screenshot({
      path: `tmp_test/fsc-opt/20261216-opt11-investigation/screenshots/opt11-${device}-preview.png`,
      fullPage: true,
    });

    const confirmResp = page.waitForResponse(
      (response) =>
        /\/api\/agent\/actions\/[^/]+\/confirm$/.test(new URL(response.url()).pathname) &&
        response.ok(),
    );
    await confirmButton.click();
    await confirmResp;
    await expect(dialog.getByLabel('执行回执')).toBeVisible({ timeout: 15_000 });
    await expect(dialog.getByLabel('执行回执')).toContainText('成功（幂等保存）');
    await expect(dialog.getByLabel('执行回执')).toContainText('建议 pending');
    await expect(dialog.getByLabel('执行回执')).toContainText('核销 open');
    await expect(dialog.getByLabel('执行回执')).toContainText('1200.00');

    const afterConfirm = await checked(
      await request.get(`/api/writeoff/overview?book_id=${f.book.id}`, {
        headers: f.headers,
      }),
      200,
    );
    expect(afterConfirm.orders).toHaveLength(1);
    expect(afterConfirm.orders[0].suggestion_status).toBe('pending');
    expect(afterConfirm.orders[0].writeoff_status).toBe('open');
    expect(afterConfirm.receipts.find((r: { id: string }) => r.id === receiptId).state).toBe(
      'unmatched',
    );
    const itemState = await checked(
      await request.get(`/api/subledger/items/${item.id}/workspace?book_id=${f.book.id}`, {
        headers: f.headers,
      }),
      200,
    );
    expect(itemState.item.remaining_cents).toBe(120000);

    await page.screenshot({
      path: `tmp_test/fsc-opt/20261216-opt11-investigation/screenshots/opt11-${device}-receipt.png`,
      fullPage: true,
    });

    await dialog.getByRole('button', { name: '返回原事项', exact: true }).first().click();
    await expect(dialog).toHaveCount(0);
    await expect(page).toHaveURL(/\/workspace\/writeoff/);
    await expect(row).toBeVisible();
    await expect(row).toBeFocused();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(
      true,
    );
    await page.screenshot({
      path: `tmp_test/fsc-opt/20261216-opt11-investigation/screenshots/opt11-${device}-return.png`,
      fullPage: true,
    });
  });
}
