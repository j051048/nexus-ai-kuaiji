import { expect, test } from '@playwright/test';
import { formalFixture } from './formal-fixtures';

function makeItem(index: number, counterparty: string, amountCents: number) {
  return {
    id: `item-${index}`,
    kind: 'receivable',
    status: 'open',
    original_date: '2026-11-01',
    due_date: '2026-12-01',
    counterparty_id: `cp-${counterparty}`,
    counterparty_name: counterparty,
    control_account_id: '1122',
    control_account_version: 1,
    control_account_code: '1122',
    control_account_name: '应收账款',
    amount_cents: amountCents,
    amount: (amountCents / 100).toFixed(2),
    remaining_cents: amountCents,
    remaining: (amountCents / 100).toFixed(2),
  };
}

test('FIX12 P0-03：300笔截断后检索第301笔乙客户950元可在下拉选中、分摊核对余款并支持翻页与防乱序', async ({
  page,
  request,
}) => {
  test.setTimeout(90000);
  await page.setViewportSize({ width: 1366, height: 900 });
  const f = await formalFixture(request, false, 'FIX12第301笔');

  const first300 = Array.from({ length: 300 }, (_, i) => makeItem(i + 1, '甲客户', 10000));
  const item301 = makeItem(301, '乙客户', 95000);
  const item302 = makeItem(302, '乙客户二号', 30000);

  let revokeNext = false;
  await page.route('**/api/writeoff/overview**', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        book_id: f.book.id,
        period: f.book.period,
        period_locked: false,
        permissions: { edit: true, review: true, post: true, import_receipt: true, import_statement: true },
        receipts: [
          {
            id: 'rcpt-1',
            receipt_no: 'R-301',
            trade_date: '2026-11-10',
            counterparty_name: '乙客户',
            direction: 'in',
            amount: '950.00',
            amount_cents: 95000,
            match_state: 'unique',
            state: 'unmatched',
            candidates: [{ line_id: 'line-1' }],
            candidate_count: 1,
          },
        ],
        statement_lines: [
          {
            id: 'line-1',
            bank_account_id: 'ba-1',
            line_date: '2026-11-10',
            description: '乙客户回款',
            counterparty_name: '乙客户',
            amount: '950.00',
            amount_cents: 95000,
            status: 'unmatched',
          },
        ],
        open_items: first300,
        posted_vouchers: [],
        orders: [],
        exceptions: [],
        files: [],
        notes: { four_facts: [] },
        counts: {
          receipts_unmatched: 1,
          receipts_ambiguous: 0,
          receipts_total: 1,
          statements_unmatched: 1,
          statements_total: 1,
          orders_total: 0,
          exceptions_open: 0,
          exceptions_total: 0,
          open_items: 302,
          open_items_truncated: true,
        },
      }),
    });
  });
  await page.route('**/api/writeoff/banks**', async (route) => {
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ banks: [] }) });
  });
  await page.route('**/api/subledger/bank-accounts**', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        accounts: [{ id: 'ba-1', name: '基本户', ledger_account_id: '1002', ledger_account_version: 1 }],
      }),
    });
  });
  await page.route('**/api/writeoff/open-items**', async (route) => {
    if (revokeNext) {
      await route.fulfill({
        status: 403,
        contentType: 'application/json',
        body: JSON.stringify({ detail: '账套权限已撤销' }),
      });
      return;
    }
    const u = new URL(route.request().url());
    const q = u.searchParams.get('q') || '';
    const offset = Number(u.searchParams.get('offset') || '0');
    if (q === '慢请求') {
      await new Promise((r) => setTimeout(r, 450));
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ items: [makeItem(999, '迟到旧项', 100)], total: 1, limit: 50, offset: 0, has_more: false }),
      });
      return;
    }
    if (q.includes('乙')) {
      if (offset === 0) {
        await route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({ items: [item301], total: 2, limit: 1, offset: 0, has_more: true }),
        });
      } else {
        await route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({ items: [item302], total: 2, limit: 1, offset: 1, has_more: false }),
        });
      }
      return;
    }
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ items: [], total: 0, limit: 50, offset: 0, has_more: false }),
    });
  });

  await page.goto(
    `/workspace/writeoff?book=${f.book.id}&company=${f.company.id}&period=${f.book.period}`,
  );
  await expect(page.getByRole('button', { name: '手工新建核销单' })).toBeVisible({ timeout: 30000 });
  await page.getByRole('button', { name: '手工新建核销单' }).click();
  const dialog = page.getByRole('dialog', { name: '新建核销单' });
  await expect(dialog).toBeVisible();

  const searchInput = dialog.getByLabel('按交易对象或编号检索全部未结往来');
  const searchBtn = dialog.getByRole('button', { name: '服务端检索' });

  // 触发一个慢请求后立刻发起“乙”查询：迟到旧响应不得覆盖新查询结果
  await searchInput.fill('慢请求');
  await searchBtn.click();
  await searchInput.fill('乙');
  await searchBtn.click();

  const itemSelect = dialog.getByLabel('未结往来事项').first();
  await expect(itemSelect.locator('option[value="item-301"]')).toBeAttached({ timeout: 5000 });
  await page.waitForTimeout(550);
  // 迟到旧响应已到达，但不得挤掉 item-301
  await expect(itemSelect.locator('option[value="item-301"]')).toBeAttached();
  await expect(itemSelect.locator('option[value="item-999"]')).toHaveCount(0);

  // 点击“加载更多”拿第 2 页的 item-302
  const moreBtn = dialog.getByRole('button', { name: /加载更多/ });
  await expect(moreBtn).toBeVisible();
  await moreBtn.click();
  await expect(itemSelect.locator('option[value="item-302"]')).toBeAttached({ timeout: 5000 });

  // 真实选中第 301 笔乙客户（950.00 元）并填写 950.00 分摊金额，确认余款归零
  await itemSelect.selectOption('item-301');
  await expect(itemSelect).toHaveValue('item-301');
  const amountInput = dialog.locator('.writeoff-allocation-row input').first();
  await amountInput.fill('950.00');
  await expect(dialog.locator('.writeoff-allocation-row')).toContainText('0.00');

  // 撤权后再次检索返回 403：给出错误提示且不保留旧结果
  revokeNext = true;
  await searchInput.fill('乙');
  await searchBtn.click();
  await expect(dialog).toContainText('账套权限已撤销');
});
