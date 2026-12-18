import { mkdirSync } from 'node:fs';
import { expect, test, type APIRequestContext, type Locator, type Page } from '@playwright/test';
import { checked, formalFixture, reviewedManual } from './formal-fixtures';

const OUTPUT = 'tmp_test/fsc-opt/20261217-opt11-entrypoints';
mkdirSync(OUTPUT, { recursive: true });
test.describe.configure({ timeout: 240_000 });

type Fixture = Awaited<ReturnType<typeof formalFixture>>;

async function pinReviewer(page: Page) {
  await page.route(/\/api\/session(?:\?|$)/, async (route) => {
    const url = new URL(route.request().url());
    url.searchParams.set('persona', 'reviewer');
    await route.fulfill({ response: await route.fetch({ url: url.toString() }) });
  });
}

async function openDocuments(page: Page, f: Fixture) {
  await page.goto(
    `/workspace/documents?book=${encodeURIComponent(f.book.id)}&company=${encodeURIComponent(
      f.company.id,
    )}&period=2026-10`,
  );
  await expect(page.getByRole('heading', { name: '单据工作台', exact: true })).toBeVisible({
    timeout: 30_000,
  });
  const book = page.locator('.dw-book select');
  await expect(book).toBeEnabled({ timeout: 30_000 });
  await expect(book.locator(`option[value="${f.book.id}"]`)).toHaveCount(1, {
    timeout: 30_000,
  });
  await book.selectOption(f.book.id);
}

async function openSection(page: Page, label: string) {
  const button = page
    .getByRole('navigation', { name: '台账分区', exact: true })
    .getByRole('button', { name: label, exact: true });
  await expect(button).toBeVisible({ timeout: 30_000 });
  await button.click();
}

async function expectNoOverflow(page: Page) {
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1),
  ).toBe(true);
}

async function expectFinding(panel: Locator, conclusion: string, diffText: string) {
  const conclusionSection = panel.getByRole('region', { name: '调查结论' });
  await expect(conclusionSection.locator('.bi-badge').first()).toContainText(conclusion, {
    timeout: 30_000,
  });
  await expect(conclusionSection.locator('.bi-conclusion')).not.toHaveText('');
  const differences = panel.getByRole('region', { name: '差异' });
  if (diffText === '__nonempty__') {
    await expect(differences.locator('.bi-diff-list li').first()).toBeVisible();
  } else {
    await expect(differences).toContainText(diffText);
  }
  const evidence = panel.getByRole('region', { name: '证据' });
  await expect(evidence).toContainText('版本');
  await evidence.locator('.bi-evidence-button').first().click();
  const detail = evidence.locator('.bi-evidence-detail').first();
  await expect(detail).toBeVisible();
  await expect(detail).toContainText('版本');
  await expect(
    panel.getByRole('region', { name: '未检查范围' }).locator('li').first(),
  ).toBeVisible();
  const owner = panel.getByRole('region', { name: '责任人与下一步' });
  await expect(owner).toContainText('责任人');
  await expect(owner).toContainText('下一步');
  await expect(owner).toContainText('办理入口');
  await expect(panel.locator('.bi-run-meta')).toContainText('来源版本');
  const action = panel.getByRole('region', { name: '受控写入与人工确认' });
  await expect(action).toContainText('本调查没有可执行的写动作');
  await expect(action).not.toContainText('人工确认并生成核销草稿单');
}

async function clickReturn(panel: Locator) {
  await panel
    .locator('.bi-run-meta')
    .getByRole('button', { name: '返回原事项', exact: true })
    .click();
  await expect(panel).toHaveCount(0);
}

async function revokeOwnBookAccess(request: APIRequestContext, f: Fixture) {
  const response = await request.delete(`/api/books/${f.book.id}/members/local-reviewer`, {
    headers: f.headers,
  });
  expect(response.status(), await response.text()).toBe(200);
}

async function expectRevocationDenied(page: Page, panel: Locator) {
  const runPromise = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === '/api/agent/runs' &&
      response.request().method() === 'POST',
  );
  await panel
    .locator('.bi-run-meta')
    .getByRole('button', { name: '重新调查', exact: true })
    .click();
  const denied = await runPromise;
  // Book-level authorization failures deliberately use 404 to avoid book
  // existence enumeration; the UI must still surface the missing access.
  expect(denied.status()).toBe(404);
  await expect
    .poll(
      async () =>
        (await page.locator('body').innerText()).match(/权限|无权|授权|403|404/)?.[0] ?? '',
      { timeout: 15_000 },
    )
    .not.toBe('');
}

for (const [device, viewport] of [
  ['desktop', { width: 1365, height: 900 }],
  ['mobile', { width: 390, height: 844 }],
] as const) {
  test(`${device} 专用入口：异常池发票异常调查（成功、已办结冲突、撤权）`, async ({
    page,
    request,
  }) => {
    test.setTimeout(180_000);
    await pinReviewer(page);
    await page.setViewportSize(viewport);
    const f = await formalFixture(request, true, 'OPT11异常池入口');
    const tag = crypto.randomUUID().replaceAll('-', '').slice(0, 8);
    const titleA = `发票缺件待核对-${tag}`;
    const titleB = `发票已办结-${tag}`;
    await checked(
      await request.post('/api/exception-pool/items', {
        headers: f.headers,
        data: {
          company_id: f.company.id,
          book_id: f.book.id,
          title: titleA,
          category: 'incomplete',
          severity: 'warning',
          priority: 'normal',
          source_ref: `虚构原始发票扫描件-${tag}`,
          detail: '虚构发票缺少复核签字，需人工核对来源',
          idempotency_key: `opt11-${tag}-A`,
        },
      }),
    );
    const itemB = await checked(
      await request.post('/api/exception-pool/items', {
        headers: f.headers,
        data: {
          company_id: f.company.id,
          book_id: f.book.id,
          title: titleB,
          category: 'amount_mismatch',
          severity: 'blocking',
          priority: 'normal',
          source_ref: `虚构原始发票扫描件-${tag}-B`,
          detail: '虚构金额不一致事项，已人工更正',
          idempotency_key: `opt11-${tag}-B`,
        },
      }),
    );
    await checked(
      await request.post(`/api/exception-pool/items/${itemB.id}/resolve`, {
        headers: f.headers,
        data: {
          expected_version: itemB.version,
          resolution_code: 'fixed',
          resolution_note: '虚构已人工补正并复核',
          note: '',
        },
      }),
      200,
    );

    await openDocuments(page, f);
    await openSection(page, '异常池');
    await expect(page.getByRole('heading', { name: '异常池', exact: true })).toBeVisible({
      timeout: 30_000,
    });
    const epBook = page.locator('.ep-book-select select');
    await expect(epBook).toBeEnabled({ timeout: 30_000 });
    await expect(epBook.locator(`option[value="${f.book.id}"]`)).toHaveCount(1, {
      timeout: 30_000,
    });
    await epBook.selectOption(f.book.id);

    const rowA = page.locator('.ep-table tbody tr').filter({ hasText: titleA });
    await expect(rowA).toHaveCount(1, { timeout: 30_000 });
    await rowA.getByRole('button', { name: '发起调查（发票异常）', exact: true }).click();
    const panel = page.locator('.bi-panel[aria-label="业务调查"]');
    await expect(panel).toBeVisible({ timeout: 30_000 });
    await expectFinding(panel, '事实已核对（无自动写动作）', '发票异常（incomplete）');
    await page.screenshot({ path: `${OUTPUT}/${device}-invoice-success.png`, fullPage: true });
    await clickReturn(panel);
    await expect(page.locator('.ep-detail')).toContainText(titleA);

    const rowB = page.locator('.ep-table tbody tr').filter({ hasText: titleB });
    await expect(rowB).toHaveCount(1, { timeout: 30_000 });
    await rowB.getByRole('button', { name: '发起调查（发票异常）', exact: true }).click();
    const conflictPanel = page.locator('.bi-panel[aria-label="业务调查"]');
    await expect(conflictPanel).toBeVisible({ timeout: 30_000 });
    await expectFinding(conflictPanel, '事项已办结', '事项已办结');
    await page.screenshot({ path: `${OUTPUT}/${device}-invoice-conflict.png`, fullPage: true });
    await clickReturn(conflictPanel);
    await expect(page.locator('.ep-detail')).toContainText(titleB);

    await rowA.getByRole('button', { name: '发起调查（发票异常）', exact: true }).click();
    const retryPanel = page.locator('.bi-panel[aria-label="业务调查"]');
    await expect(retryPanel).toBeVisible({ timeout: 30_000 });
    await expect(
      retryPanel.getByRole('region', { name: '调查结论' }).locator('.bi-badge').first(),
    ).toContainText('事实已核对（无自动写动作）', { timeout: 30_000 });
    await revokeOwnBookAccess(request, f);
    await expectRevocationDenied(page, retryPanel);
    await expectNoOverflow(page);
    await page.screenshot({ path: `${OUTPUT}/${device}-invoice-revoked.png`, fullPage: true });
  });

  test(`${device} 专用入口：收入异常调查（成功、差异冲突、撤权）`, async ({ page, request }) => {
    test.setTimeout(180_000);
    await pinReviewer(page);
    await page.setViewportSize(viewport);
    const f = await formalFixture(request, true, 'OPT11收入入口');

    await openDocuments(page, f);
    await openSection(page, '对账与经营分析');
    await expect(page.getByRole('heading', { name: '对账与经营分析', exact: true })).toBeVisible({
      timeout: 30_000,
    });
    const epBook = page.locator('.ep-book-select select');
    await expect(epBook).toHaveCount(1, { timeout: 30_000 });
    await epBook.selectOption(f.book.id);
    await expect(epBook).toHaveValue(f.book.id);
    const tabs = page.getByRole('group', { name: '对账与经营分析分区', exact: true });
    await tabs.getByRole('button', { name: '收入四方比对', exact: true }).click();
    const entry = page.getByRole('region', { name: '收入异常调查入口' });
    await expect(entry).toBeVisible({ timeout: 30_000 });

    await entry.getByRole('button', { name: '发起收入异常调查', exact: true }).click();
    let panel = entry.locator('.bi-panel');
    await expect(panel).toBeVisible({ timeout: 30_000 });
    await expectFinding(panel, '未发现收入差异', '未发现差异字段');
    await page.screenshot({ path: `${OUTPUT}/${device}-revenue-success.png`, fullPage: true });
    await clickReturn(panel);

    const revenue = await checked(
      await request.post('/api/opening/accounts', {
        headers: f.headers,
        data: {
          ledger_id: f.ledger.id,
          code: '6001',
          name: '虚构主营业务收入',
          category: 'income',
          normal_balance: 'credit',
          effective_from: '2026-01',
          effective_to: '2026-12',
          reason: '虚构收入差异调查入口验证',
        },
      }),
    );
    await reviewedManual(request, f.headers, f.reviewer, {
      book_id: f.book.id,
      command_key: `opt11-revenue-${crypto.randomUUID()}`,
      voucher_date: '2026-10-15',
      description: '虚构账面收入，无业务与开票支持',
      reason: '用于收入差异调查入口验证',
      lines: [
        {
          account_id: f.accounts[0].id,
          account_version: 1,
          debit: '3550.00',
          credit: '0.00',
        },
        { account_id: revenue.id, account_version: 1, debit: '0.00', credit: '3550.00' },
      ],
    });

    await page.locator('.an-filters').getByRole('button', { name: '重新查询' }).click();
    const pair = page.locator('.an-section tr').filter({ hasText: '虚构主营业务收入' }).first();
    await pair.locator('summary').click();
    await expect(pair.getByText(/3550.00 元/).first()).toBeVisible();
    await expect(pair.getByText('未找到本期来源行')).toBeVisible();
    await pair.locator('summary').click();
    await entry.getByRole('button', { name: '发起收入异常调查', exact: true }).click();
    panel = entry.locator('.bi-panel');
    await expect(panel).toBeVisible({ timeout: 30_000 });
    await expectFinding(panel, '收入对账存在差异', '__nonempty__');
    await page.screenshot({ path: `${OUTPUT}/${device}-revenue-conflict.png`, fullPage: true });
    await revokeOwnBookAccess(request, f);
    await expectRevocationDenied(page, panel);
    await expectNoOverflow(page);
    await page.screenshot({ path: `${OUTPUT}/${device}-revenue-revoked.png`, fullPage: true });
  });

  test(`${device} 专用入口：月结阻断调查（未复核冲突、复核后成功、撤权）`, async ({
    page,
    request,
  }) => {
    test.setTimeout(180_000);
    await pinReviewer(page);
    await page.setViewportSize(viewport);
    const f = await formalFixture(request, true, 'OPT11月结入口');
    await checked(
      await request.post('/api/subledger/control-applicability', {
        headers: f.headers,
        data: {
          book_id: f.book.id,
          status: 'not_applicable',
          effective_from: '2026-10',
          effective_to: '2026-10',
          reason: '虚构零业务企业本月无往来余额与控制科目配置',
        },
      }),
    );
    const report = await checked(
      await request.post('/api/reports', {
        headers: f.headers,
        data: { book_id: f.book.id, period: '2026-10' },
      }),
    );
    await checked(
      await request.post(`/api/reports/${report.report.id}/validate`, { headers: f.headers }),
      200,
    );
    const command = { expected_version: 1, reason: '虚构零业务月结独立复核' };
    await checked(
      await request.post(`/api/reports/${report.report.id}/review`, {
        headers: f.reviewer,
        data: command,
      }),
      200,
    );
    const preflight = await checked(
      await request.post('/api/b04-close/preflight', {
        headers: f.headers,
        data: {
          book_id: f.book.id,
          period: '2026-10',
          report_id: report.report.id,
          idempotency_key: `opt11-close-${crypto.randomUUID()}`,
          reason: '虚构零业务月结预检',
        },
      }),
    );
    expect(preflight.close.status, JSON.stringify(preflight.checks)).toBe('preflight_passed');

    await page.goto(
      `/workspace/formal-books?book=${encodeURIComponent(f.book.id)}&company=${encodeURIComponent(
        f.company.id,
      )}&period=2026-10`,
    );
    const opener = page.getByText('正式月结与报表发布（对账、独立复核、锁期）', { exact: true });
    await expect(opener).toBeVisible({ timeout: 30_000 });
    await opener.click();
    const reportSelect = page.getByLabel('本次报表版本');
    await expect(reportSelect.locator(`option[value="${report.report.id}"]`)).toHaveCount(1, {
      timeout: 30_000,
    });
    await reportSelect.selectOption(report.report.id);
    const entry = page.locator('.formal-close-investigation');
    await expect(entry).toBeVisible({ timeout: 30_000 });
    await entry.getByRole('button', { name: '发起月结阻断调查', exact: true }).click();
    const panel = entry.locator('.bi-panel');
    await expect(panel).toBeVisible({ timeout: 30_000 });
    await expectFinding(panel, '报告未复核/发布', '月结报告状态');
    await page.screenshot({ path: `${OUTPUT}/${device}-close-conflict.png`, fullPage: true });

    await checked(
      await request.post(`/api/b04-close/${preflight.close.id}/review`, {
        headers: f.reviewer,
        data: command,
      }),
      200,
    );
    await panel
      .locator('.bi-run-meta')
      .getByRole('button', { name: '重新调查', exact: true })
      .click();
    await expect(
      panel.getByRole('region', { name: '调查结论' }).locator('.bi-badge').first(),
    ).toContainText('未发现阻断项', { timeout: 30_000 });
    await expect(panel.getByRole('region', { name: '差异' })).toContainText('未发现差异字段');
    const evidence = panel.getByRole('region', { name: '证据' });
    await evidence.locator('.bi-evidence-button').first().click();
    await expect(evidence.locator('.bi-evidence-detail').first()).toContainText('状态 reviewed');
    await expect(
      panel.getByRole('region', { name: '未检查范围' }).locator('li').first(),
    ).toBeVisible();
    await expect(panel.locator('.bi-run-meta')).toContainText('来源版本');
    await page.screenshot({ path: `${OUTPUT}/${device}-close-success.png`, fullPage: true });
    await revokeOwnBookAccess(request, f);
    await expectRevocationDenied(page, panel);
    await expectNoOverflow(page);
    await page.screenshot({ path: `${OUTPUT}/${device}-close-revoked.png`, fullPage: true });
  });

  test(`${device} 专用入口：税务缺件调查（外部回执冲突、不支持转人工、撤权）`, async ({
    page,
    request,
  }) => {
    test.setTimeout(180_000);
    await pinReviewer(page);
    await page.setViewportSize(viewport);
    const f = await formalFixture(request, true, 'OPT11税务入口');

    await openDocuments(page, f);
    await openSection(page, '税务工作台与政策库');
    const tabs = page.getByRole('group', { name: '税务工作台分区', exact: true });
    await expect(tabs).toBeVisible({ timeout: 30_000 });
    const epBook = page.locator('.ep-book-select select');
    await expect(epBook).toHaveCount(1, { timeout: 30_000 });
    await epBook.selectOption(f.book.id);
    await tabs.getByRole('button', { name: '税款事实', exact: true }).click();
    const vatCard = page.locator('[data-tax-fact-kind="vat"]');
    await expect(vatCard).toBeVisible({ timeout: 30_000 });
    await vatCard.getByRole('button', { name: '发起增值税缺件调查', exact: true }).click();
    const panel = vatCard.locator('.bi-panel');
    await expect(panel).toBeVisible({ timeout: 30_000 });
    await expectFinding(panel, '外部回执未核验/缺件', '外部申报回执');
    await page.screenshot({ path: `${OUTPUT}/${device}-tax-conflict.png`, fullPage: true });
    await clickReturn(panel);

    const citCard = page.locator('[data-tax-fact-kind="cit"]');
    await expect(citCard).toBeVisible();
    await citCard.getByRole('button', { name: '发起企业所得税预缴缺件调查', exact: true }).click();
    const citPanel = citCard.locator('.bi-panel');
    await expect(citPanel).toBeVisible({ timeout: 30_000 });
    await expectFinding(citPanel, '暂不支持自动投影', '外部申报回执');
    await page.screenshot({ path: `${OUTPUT}/${device}-tax-unsupported.png`, fullPage: true });
    await clickReturn(citPanel);

    await vatCard.getByRole('button', { name: '发起增值税缺件调查', exact: true }).click();
    const retryPanel = vatCard.locator('.bi-panel');
    await expect(retryPanel).toBeVisible({ timeout: 30_000 });
    await expect(
      retryPanel.getByRole('region', { name: '调查结论' }).locator('.bi-badge').first(),
    ).toContainText('外部回执未核验/缺件', { timeout: 30_000 });
    await revokeOwnBookAccess(request, f);
    await expectRevocationDenied(page, retryPanel);
    await expectNoOverflow(page);
    await page.screenshot({ path: `${OUTPUT}/${device}-tax-revoked.png`, fullPage: true });
  });
}
