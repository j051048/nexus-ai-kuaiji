import { expect, test, type Page } from '@playwright/test';
import { mkdirSync } from 'node:fs';
import { choosePersona, openNavigation } from './ui-navigation';
import { seedBookId, selectSeedBook } from './seed-book';

test.setTimeout(240_000);
const output = 'tmp_test/b4-documents-workbench';

function traceApi(page: Page) {
  page.on('response', (response) => {
    if (new URL(response.url()).pathname.startsWith('/api/') && response.status() >= 400) {
      console.log('[B4 api error]', response.status(), response.request().method(), response.url());
    }
  });
  page.on('console', (message) => {
    if (message.type() === 'error') console.log('[B4 console]', message.text());
  });
}

async function openDocumentsFromNav(page: Page) {
  await openNavigation(page);
  await page
    .getByRole('navigation', { name: '主导航', exact: true })
    .getByRole('button', { name: '业务单据', exact: true })
    .click();
  await expect(page.getByRole('heading', { name: '业务单据', exact: true })).toBeVisible({
    timeout: 30_000,
  });
}

async function waitDocuments(page: Page) {
  await expect(page.getByRole('heading', { name: '业务单据', exact: true })).toBeVisible({
    timeout: 30_000,
  });
  const book = page.getByLabel('当前账套');
  await expect(book).toBeEnabled({ timeout: 30_000 });
  await expect(book.locator('option')).not.toHaveCount(0);
}

async function switchToDocuments(page: Page, persona: string, bookId: string) {
  await choosePersona(page, persona);
  await openDocumentsFromNav(page);
  await waitDocuments(page);
  await selectSeedBook(page, bookId);
}

async function switchPerspective(page: Page, label: string) {
  await page.goto('/workspace/workbench', { waitUntil: 'domcontentloaded' });
  const group = page.getByRole('group', { name: '切换岗位视角', exact: true });
  await expect(group).toBeVisible({ timeout: 30_000 });
  const button = group.getByRole('button', { name: label, exact: true });
  await button.click();
  await expect(button).toHaveAttribute('aria-pressed', 'true');
  await openNavigation(page);
}

async function createDraft(page: Page, summary: string): Promise<string> {
  await page.getByRole('button', { name: '新建单据', exact: true }).click();
  await expect(page.getByRole('heading', { name: '新建单据', exact: true })).toBeVisible();
  await page.getByLabel('单据摘要').fill(summary);
  await page.getByLabel('往来单位').fill('虚构华东客户有限公司');
  await page.getByLabel('第 1 行摘要').fill('收入确认');
  await page.getByLabel('第 1 行科目代码').fill('6001');
  await page.getByLabel('第 1 行金额').fill('100.00');
  await page.getByRole('button', { name: '保存草稿', exact: true }).click();
  const notice = page.locator('.dw-notice');
  await expect(notice).toContainText('草稿已创建：记-');
  const documentNo = (await notice.innerText()).match(/记-\d{6}-\d{4}/)?.[0] ?? '';
  expect(documentNo).not.toBe('');
  return documentNo;
}

async function submitCurrentDraft(page: Page) {
  await page.getByRole('button', { name: '提交复核', exact: true }).click();
  await expect(page.locator('.dw-notice')).toContainText('已提交复核');
}

function todoRow(page: Page, summary: string) {
  return page.locator('.dw-table tr').filter({ hasText: summary });
}

async function selectRow(page: Page, summary: string) {
  const row = page.locator('tr').filter({ hasText: summary });
  await expect(row).toBeVisible({ timeout: 20_000 });
  const view = row.getByRole('button', { name: '查看', exact: true });
  if (await view.count()) await view.click();
  await expect(row.getByRole('button', { name: '查看中', exact: true })).toBeVisible();
  await expect(page.locator('.dw-detail')).toBeVisible({ timeout: 20_000 });
}

test('B4 业务单据：我的待办筛选、权限隔离与批量复核/退回部分失败回显', async ({
  page,
  context,
  request,
}) => {
  test.setTimeout(240_000);
  await page.setViewportSize({ width: 1366, height: 1000 });
  traceApi(page);
  mkdirSync(output, { recursive: true });
  const stamp = Date.now();
  const summaryA = `B4 批量批准 A ${stamp}`;
  const summaryB = `B4 批量批准 B ${stamp}`;
  const summaryC = `B4 制单草稿 C ${stamp}`;
  const summaryD = `B4 批量退回 D ${stamp}`;

  await page.goto('/workspace/documents', { waitUntil: 'domcontentloaded' });
  await choosePersona(page, 'accountant');
  // 会计复核默认是财务主管视角；本用例要验证来源跳转到付款台账，切到核算会计视角。
  await switchPerspective(page, '核算会计');
  await openDocumentsFromNav(page);
  await waitDocuments(page);
  const seedBook = await seedBookId(request);
  await selectSeedBook(page, seedBook);

  const noA = await createDraft(page, summaryA);
  await submitCurrentDraft(page);
  const noB = await createDraft(page, summaryB);
  await submitCurrentDraft(page);
  await createDraft(page, summaryC);
  const period = `${noA.slice(2, 6)}-${noA.slice(6, 8)}`;

  // 制单人（会计）只能看到自己待完善的草稿，待复核为 0（服务端按实时权限与制单分离返回）。
  await page
    .getByRole('group', { name: '单据列表范围' })
    .getByRole('button', { name: '我的待办', exact: true })
    .click();
  await expect(page.locator('.dw-list-head')).toContainText('待我复核 0');
  await expect(todoRow(page, summaryC)).toBeVisible();
  await expect(todoRow(page, summaryA)).toHaveCount(0);
  await expect(todoRow(page, summaryB)).toHaveCount(0);
  await expect(todoRow(page, summaryC).getByRole('checkbox')).toBeDisabled();
  await page.screenshot({ path: `${output}/01-accountant-todos.png`, fullPage: true });

  // 独立复核人：我的待办只显示其有权复核的待复核单据。
  await switchToDocuments(page, 'reviewer', seedBook);
  await page
    .getByRole('group', { name: '单据列表范围' })
    .getByRole('button', { name: '我的待办', exact: true })
    .click();
  await expect(todoRow(page, summaryA)).toBeVisible();
  await expect(todoRow(page, summaryB)).toBeVisible();
  await expect(todoRow(page, summaryC)).toHaveCount(0);
  await expect(page.locator('.dw-list-head')).toContainText('待我复核');

  // 期间、状态、待办类型筛选。
  await page.getByLabel('待办筛选期间').fill('2026-13');
  await expect(page.getByText('期间格式应为 YYYY-MM', { exact: true })).toBeVisible();
  await Promise.all([
    page.waitForResponse(
      (response) =>
        new URL(response.url()).pathname.endsWith('/documents/todos') &&
        new URL(response.url()).searchParams.get('period') === period &&
        response.ok(),
    ),
    page.getByLabel('待办筛选期间').fill(period),
  ]);
  await expect(todoRow(page, summaryA)).toBeVisible();
  await Promise.all([
    page.waitForResponse(
      (response) =>
        new URL(response.url()).pathname.endsWith('/documents/todos') &&
        new URL(response.url()).searchParams.get('status') === 'submitted' &&
        new URL(response.url()).searchParams.get('kind') === 'review' &&
        response.ok(),
    ),
    (async () => {
      await page.getByLabel('待办筛选状态').selectOption('submitted');
      await page.getByLabel('待办类型').selectOption('review');
    })(),
  ]);
  await expect(todoRow(page, summaryA)).toBeVisible();
  await expect(todoRow(page, summaryB)).toBeVisible();
  const company = (
    await todoRow(page, summaryA).locator('td[data-label="公司 / 账套"] strong').innerText()
  ).trim();
  await Promise.all([
    page.waitForResponse(
      (response) =>
        new URL(response.url()).pathname.endsWith('/documents/todos') &&
        !!new URL(response.url()).searchParams.get('company_id') &&
        response.ok(),
    ),
    page.getByLabel('待办筛选公司').selectOption({ label: company }),
  ]);
  await expect(todoRow(page, summaryA)).toBeVisible();
  await page.screenshot({ path: `${output}/02-reviewer-todos-filtered.png`, fullPage: true });
  await page.getByLabel('待办筛选公司').selectOption('');
  await page.getByLabel('待办筛选期间').fill('');
  await page.getByLabel('待办筛选状态').selectOption('all');
  await page.getByLabel('待办类型').selectOption('all');
  await expect(todoRow(page, summaryA)).toBeVisible();

  // 勾选 A、B 两张待复核单据；另一个会话（同一位复核人）先行批准 A，造成 B4 页面的 A 版本过期。
  await todoRow(page, summaryA).getByRole('checkbox').check();
  await todoRow(page, summaryB).getByRole('checkbox').check();
  await expect(page.locator('.dw-batch-head')).toContainText('已选 2 张');

  const page2 = await context.newPage();
  page2.setViewportSize({ width: 1366, height: 1000 });
  traceApi(page2);
  await page2.goto('/workspace/documents', { waitUntil: 'domcontentloaded' });
  await switchToDocuments(page2, 'reviewer', seedBook);
  await selectRow(page2, summaryA);
  await page2.getByLabel('复核意见或作废原因').fill('另一会话先行复核通过');
  await page2.getByRole('button', { name: '复核批准', exact: true }).click();
  await expect(page2.locator('.dw-notice')).toContainText('已复核批准');
  await page2.close();

  // 批量复核批准：两张单据逐项校验；A 版本过期失败并回显当前已批准状态，B 成功。
  await page.getByRole('button', { name: '批量复核批准', exact: true }).click();
  const batchResult = page.getByRole('status', { name: '批量结果' });
  await expect(batchResult).toBeVisible({ timeout: 30_000 });
  await expect(batchResult).toContainText('成功 1 张，失败 1 张');
  const failedItem = batchResult.locator('li.is-fail');
  await expect(failedItem).toHaveCount(1);
  await expect(failedItem).toContainText(noA);
  await expect(failedItem).toContainText('409');
  await expect(failedItem).toContainText('单据已被更新，请刷新后重试');
  await expect(failedItem).toContainText('已批准');
  await expect(batchResult.locator('li.is-ok')).toHaveCount(1);
  await expect(batchResult.locator('li.is-ok')).toContainText(noB);
  await expect(batchResult.locator('li.is-ok')).toContainText('已批准');
  await page.screenshot({ path: `${output}/03-batch-partial-failure.png`, fullPage: true });

  // 批量退回：先验证退回意见必填，再填写意见退回。
  await switchToDocuments(page, 'accountant', seedBook);
  await page.getByRole('button', { name: '全部单据', exact: true }).click();
  const noD = await createDraft(page, summaryD);
  await submitCurrentDraft(page);
  await switchToDocuments(page, 'reviewer', seedBook);
  await page
    .getByRole('group', { name: '单据列表范围' })
    .getByRole('button', { name: '我的待办', exact: true })
    .click();
  await expect(todoRow(page, summaryD)).toBeVisible();
  await todoRow(page, summaryD).getByRole('checkbox').check();
  await page.getByRole('button', { name: '批量退回', exact: true }).click();
  await expect(
    page.getByRole('alert').filter({ hasText: '批量退回需要填写不少于 2 个字的退回意见。' }),
  ).toBeVisible();
  await page.getByLabel('批量退回意见').fill('附件不清晰，退回补充');
  await page.getByRole('button', { name: '批量退回', exact: true }).click();
  await expect(batchResult).toContainText('成功 1 张，失败 0 张');
  await expect(batchResult.locator('li.is-ok')).toContainText(noD);
  await expect(batchResult.locator('li.is-ok')).toContainText('已驳回');
  await page.screenshot({ path: `${output}/04-batch-rejected.png`, fullPage: true });

  // 制单人待办中出现被退回的单据，可继续完善后重新提交。
  await switchToDocuments(page, 'accountant', seedBook);
  await page
    .getByRole('group', { name: '单据列表范围' })
    .getByRole('button', { name: '我的待办', exact: true })
    .click();
  await expect(todoRow(page, summaryD)).toBeVisible();
  await expect(todoRow(page, summaryD).locator('.dw-status')).toContainText('已驳回');
  await expect(todoRow(page, summaryC)).toBeVisible();
});

test('B4 业务单据：异常原因审计、附件跳转、来源/凭证跳转与详情加载失败可见', async ({
  page,
  request,
}) => {
  test.setTimeout(180_000);
  await page.setViewportSize({ width: 1366, height: 1000 });
  traceApi(page);
  mkdirSync(output, { recursive: true });
  const stamp = Date.now();
  const summaryE = `B4 异常登记 E ${stamp}`;

  await page.goto('/workspace/documents', { waitUntil: 'domcontentloaded' });
  await choosePersona(page, 'accountant');
  await switchPerspective(page, '核算会计');
  await openDocumentsFromNav(page);
  await waitDocuments(page);
  const seedBook = await seedBookId(request);
  await selectSeedBook(page, seedBook);
  await createDraft(page, summaryE);
  await expect(page.locator('.dw-detail')).toBeVisible();

  // 手工单据的原始来源提示与附件证据跳转。
  const sourceBlock = page.getByLabel('原始来源');
  await expect(sourceBlock.locator('.dw-type-badge')).toContainText('工作台手工制单');
  await expect(sourceBlock.getByRole('link')).toHaveCount(0);
  await expect(
    sourceBlock.getByRole('button', { name: '跳转到付款台账', exact: true }),
  ).toHaveCount(0);
  await sourceBlock.getByRole('button', { name: '跳转到附件证据', exact: true }).click();
  await expect
    .poll(async () =>
      page.locator('#dw-attachments').evaluate((node) => {
        const rect = node.getBoundingClientRect();
        return rect.top < window.innerHeight && rect.bottom > 0;
      }),
    )
    .toBe(true);

  // 异常原因：短原因被拒，合法原因写入异常记录与只追加的流转记录。
  const exceptionBlock = page.locator('#dw-exceptions');
  await exceptionBlock.getByLabel('异常类别').selectOption('incomplete');
  await exceptionBlock.getByLabel('异常原因').fill('缺');
  await exceptionBlock.getByRole('button', { name: '登记异常原因', exact: true }).click();
  await expect(exceptionBlock.getByRole('alert')).toContainText('异常原因不能少于 2 个字。');
  const reason = '缺少发票复印件，待补充';
  await exceptionBlock.getByLabel('异常原因').fill(reason);
  await exceptionBlock.getByRole('button', { name: '登记异常原因', exact: true }).click();
  await expect(exceptionBlock.getByRole('status')).toContainText(
    '异常原因已登记，并写入单据流转记录。',
  );
  await expect(exceptionBlock.locator('.dw-exception-list')).toContainText('资料不完整');
  await expect(exceptionBlock.locator('.dw-exception-list')).toContainText(reason);
  await expect(page.locator('.dw-events')).toContainText('登记异常');
  await expect(page.locator('.dw-events')).toContainText(reason);
  await expect(page.locator('.dw-detail .dw-status').first()).toContainText('草稿');
  await page.screenshot({ path: `${output}/05-exception-and-attachments.png`, fullPage: true });

  // 重新加载后异常记录仍可追溯（持久化到服务端）。
  await page.getByRole('button', { name: '刷新', exact: true }).click();
  await selectRow(page, summaryE);
  await expect(page.locator('#dw-exceptions .dw-exception-list')).toContainText(reason);

  // 以下跳转以受控详情响应验证前端契约：真实来源关联与凭证/红冲数据由后端测试覆盖。
  const detailPattern = /\/api\/books\/[^/]+\/documents\/[^/?]+(?:\?.*)?$/;
  let failDetail = false;
  let enrich = false;
  await page.route(detailPattern, async (route) => {
    const request = route.request();
    const isDetailGet =
      request.method() === 'GET' &&
      /\/documents\/[^/?]+(?:\?|$)/.test(new URL(request.url()).pathname);
    if (!isDetailGet) {
      await route.continue();
      return;
    }
    if (failDetail) {
      await route.fulfill({
        status: 500,
        contentType: 'application/json',
        body: JSON.stringify({ detail: '测试注入：详情服务暂时不可用' }),
      });
      return;
    }
    if (enrich) {
      const response = await route.fetch();
      const payload = await response.json();
      if (payload && typeof payload === 'object' && 'document_no' in payload) {
        payload.source = {
          kind: 'payment_ledger',
          kind_label: '付款台账',
          record_id: 'ple-e2e-0001',
          source_ref: 'OA-PAY-E2E-0001',
          source_url: 'https://oa.example.invalid/paid/OA-PAY-E2E-0001',
          ledger_section: 'payment',
          detail: '受控响应：B4 前端跳转契约测试',
        };
        payload.vouchers = {
          generation: {
            kind: 'generation',
            kind_label: '生成凭证',
            review_request_id: 'vr-e2e-0001',
            status: 'posted',
            status_label: '已入账',
            voucher: {
              id: 'v-e2e-0001',
              voucher_type: '记',
              voucher_no: 'E2E-0001',
              voucher_no_label: '记字E2E-0001号',
              amount: '100.00',
            },
          },
        };
      }
      await route.fulfill({
        status: response.status(),
        contentType: 'application/json',
        body: JSON.stringify(payload),
      });
      return;
    }
    await route.continue();
  });

  // 详情加载失败：重新进入工作台后（详情为空）选择单据触发 500，验证错误态可达且可通过重试恢复。
  failDetail = true;
  enrich = true;
  await page.reload({ waitUntil: 'domcontentloaded' });
  await choosePersona(page, 'accountant');
  await openDocumentsFromNav(page);
  await waitDocuments(page);
  await selectSeedBook(page, seedBook);
  const listRow = page.locator('.dw-table tr').filter({ hasText: summaryE });
  await expect(listRow).toBeVisible({ timeout: 20_000 });
  // 刷新会按网址中的单据和版本自动重取详情。失败时仍可重新选择该行。
  await expect(listRow.getByRole('button', { name: '查看中', exact: true })).toBeVisible();
  await listRow.getByRole('button', { name: '查看中', exact: true }).click();
  await expect(page.getByRole('heading', { name: '单据详情加载失败', exact: true })).toBeVisible({
    timeout: 20_000,
  });
  await expect(page.getByRole('alert').filter({ hasText: '服务暂时不可用' })).toBeVisible();
  await page.screenshot({ path: `${output}/06-detail-load-failure.png`, fullPage: true });

  failDetail = false;
  await page.getByRole('button', { name: '重试加载', exact: true }).click();
  await expect(page.locator('.dw-detail')).toBeVisible({ timeout: 20_000 });
  await expect(page.getByRole('heading', { name: '单据详情加载失败', exact: true })).toHaveCount(0);

  // 来源跳转：台账分区、外部来源链接（新窗口 + 安全属性）与来源说明。
  await expect(page.getByLabel('原始来源')).toContainText('付款台账');
  await expect(page.getByLabel('原始来源')).toContainText('OA-PAY-E2E-0001');
  await expect(page.getByLabel('原始来源')).toContainText('受控响应：B4 前端跳转契约测试');
  const external = page.getByRole('link', { name: '打开来源系统记录', exact: true });
  await expect(external).toHaveAttribute('href', 'https://oa.example.invalid/paid/OA-PAY-E2E-0001');
  await expect(external).toHaveAttribute('target', '_blank');
  await expect(external).toHaveAttribute('rel', 'noreferrer');

  // 凭证跳转：按钮可见并实际切换到总账与凭证视图。
  const voucherCard = page.locator('.dw-vouchers');
  await expect(voucherCard).toContainText('记字E2E-0001号');
  await voucherCard.getByRole('button', { name: '在总账与凭证中查看凭证', exact: true }).click();
  await expect(page.getByRole('heading', { name: '业务单据', exact: true })).not.toBeVisible({
    timeout: 30_000,
  });
  await page.screenshot({ path: `${output}/07-voucher-jump.png`, fullPage: true });

  // 回到业务单据：来源台账跳转把用户带到付款台账分区。
  await openDocumentsFromNav(page);
  await waitDocuments(page);
  await selectSeedBook(page, seedBook);
  await selectRow(page, summaryE);
  await page.getByRole('button', { name: '跳转到付款台账', exact: true }).click();
  await expect(page.getByRole('heading', { name: '付款台账', exact: true })).toBeVisible({
    timeout: 30_000,
  });
  await page.screenshot({ path: `${output}/08-source-ledger-jump.png`, fullPage: true });
});
