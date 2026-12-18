import { expect, test, type APIRequestContext, type Locator, type Page } from '@playwright/test';
import { mkdirSync } from 'node:fs';
import { choosePersona } from './ui-navigation';

test.setTimeout(300_000);
const output = 'tmp_test/b5-e2e';
const BOOK_LABEL = '宁波澄光精密科技有限公司 · 2026-10';

type Headers = { Authorization: string };

type ApiVoucherView = {
  attempt: number;
  status: string;
  request_version?: number;
  review_request_id?: string;
  withdrawn?: boolean;
  withdrawal_reason?: string | null;
};

type ApiDocumentDetail = {
  id: string;
  vouchers?: {
    generation?: ApiVoucherView | null;
    reversal?: ApiVoucherView | null;
  };
};

type ApiManualRequest = {
  id: string;
  status: string;
  withdrawn?: boolean;
  withdrawal_reason?: string | null;
  blocked_reason?: string | null;
};

type ApiVoucherRole = {
  role: string;
  state: string;
  user_name: string;
};

async function shot(page: Page, name: string) {
  await page.screenshot({ path: `${output}/${name}.png`, fullPage: true });
}

async function selectBook(page: Page) {
  const book = page.getByLabel('当前账套');
  await expect(book).toBeEnabled({ timeout: 30_000 });
  const option = book.locator('option').filter({ hasText: BOOK_LABEL });
  await expect(option).toHaveCount(1, { timeout: 30_000 });
  const value = await option.getAttribute('value');
  if ((await book.inputValue()) !== value) await book.selectOption(value ?? '');
  await expect(book.locator('option:checked')).toHaveText(BOOK_LABEL);
  return value ?? '';
}

async function openDocumentsFromNav(page: Page) {
  await page
    .getByRole('navigation', { name: '主导航', exact: true })
    .getByRole('button', { name: '单据工作台', exact: true })
    .click();
  await expect(page.getByRole('heading', { name: '单据工作台', exact: true })).toBeVisible({
    timeout: 30_000,
  });
}

async function selectDocument(page: Page, summary: string) {
  const row = page.locator('tr').filter({ hasText: summary });
  await expect(row).toBeVisible({ timeout: 20_000 });
  const view = row.getByRole('button', { name: '查看', exact: true });
  if (await view.count()) await view.click();
  await expect(row.getByRole('button', { name: '查看中', exact: true })).toBeVisible();
  await expect(page.locator('.dw-detail')).toBeVisible({ timeout: 20_000 });
  await expect(page.locator('.dw-detail .dw-no')).toBeVisible();
}

async function traceApi(page: Page) {
  page.on('response', (response) => {
    if (new URL(response.url()).pathname.startsWith('/api/') && response.status() >= 400) {
      console.log('[B5 api error]', response.status(), response.request().method(), response.url());
    }
  });
  page.on('console', (message) => {
    if (message.type() === 'error') console.log('[B5 console]', message.text());
  });
}

/** 周敏（企业财务，账套 editor）没有「单据工作台」主导航项，等价于深链进入已授权的单据路由（不刷新、不换身份）。 */
async function enterDocumentsAsFinance(page: Page) {
  await choosePersona(page, 'finance');
  await expect(page.locator('.client-portal')).toBeVisible({ timeout: 30_000 });
  await expect(page).toHaveURL(/\/workspace\/home(?:[?#]|$)/, { timeout: 30_000 });
  await page.evaluate(() => {
    const current = (window.history.state ?? {}) as { idx?: number };
    const index = typeof current.idx === 'number' ? current.idx : 0;
    window.history.pushState(
      { ...current, idx: index + 1, key: `b5-e2e-${Date.now()}`, usr: null },
      '',
      '/workspace/documents',
    );
    window.dispatchEvent(new PopStateEvent('popstate'));
  });
  await expect(page.getByRole('heading', { name: '单据工作台', exact: true })).toBeVisible({
    timeout: 30_000,
  });
  await selectBook(page);
}

function detailStatus(page: Page): Locator {
  return page.locator('.dw-detail .dw-panel-head .dw-status');
}

async function apiHeaders(request: APIRequestContext, persona: string): Promise<Headers> {
  const response = await request.get(`/api/session?persona=${persona}`);
  const text = await response.text();
  expect(response.status(), text).toBe(200);
  const { token } = JSON.parse(text) as { token: string };
  return { Authorization: `Bearer ${token}` };
}

async function findDocumentId(
  request: APIRequestContext,
  bookId: string,
  headers: Headers,
  summary: string,
): Promise<string> {
  const response = await request.get(`/api/books/${bookId}/documents?limit=100`, { headers });
  const text = await response.text();
  expect(response.status(), text).toBe(200);
  const data = JSON.parse(text) as { items?: { id?: string; summary?: string }[] };
  const match = (data.items ?? []).find((item) => item.summary === summary);
  expect(match?.id, `应能按摘要找到刚创建的单据：${summary}`).toBeTruthy();
  return match?.id ?? '';
}

async function documentDetail(
  request: APIRequestContext,
  bookId: string,
  headers: Headers,
  documentId: string,
): Promise<ApiDocumentDetail> {
  const response = await request.get(`/api/books/${bookId}/documents/${documentId}`, { headers });
  const text = await response.text();
  expect(response.status(), text).toBe(200);
  return JSON.parse(text) as ApiDocumentDetail;
}

async function manualRequests(
  request: APIRequestContext,
  bookId: string,
  headers: Headers,
): Promise<ApiManualRequest[]> {
  const response = await request.get(`/api/books/${bookId}/manual-review-requests`, { headers });
  const text = await response.text();
  expect(response.status(), text).toBe(200);
  const data = JSON.parse(text) as { requests?: ApiManualRequest[] };
  return data.requests ?? [];
}

async function voucherRoles(
  request: APIRequestContext,
  bookId: string,
  headers: Headers,
): Promise<ApiVoucherRole[]> {
  const response = await request.get(`/api/books/${bookId}/document-voucher-roles`, { headers });
  const text = await response.text();
  expect(response.status(), text).toBe(200);
  const data = JSON.parse(text) as { roles?: ApiVoucherRole[] };
  return data.roles ?? [];
}

async function withdrawAttempt(
  request: APIRequestContext,
  bookId: string,
  documentId: string,
  headers: Headers,
  payload: { request_version: number; reason: string },
) {
  const response = await request.post(
    `/api/books/${bookId}/documents/${documentId}/voucher/withdraw`,
    { headers, data: payload },
  );
  return { status: response.status(), text: await response.text() };
}

test('B5 凭证申请撤回入口：真实浏览器全链路（申请→非制单人被拒→撤回→重提→入账后不可撤回）', async ({
  page,
  request,
}) => {
  await page.setViewportSize({ width: 1366, height: 1000 });
  await traceApi(page);
  mkdirSync(output, { recursive: true });
  const stamp = Date.now();
  const summary = `B5 凭证申请撤回验收 ${stamp}`;
  const withdrawReason = 'B5 验收：科目选错，撤回后重新提交';
  const reapplyReviewReason = 'B5 验收：撤回后重新申请复核通过';

  const accountantHeaders = await apiHeaders(request, 'accountant');
  const financeHeaders = await apiHeaders(request, 'finance');
  const reviewerHeaders = await apiHeaders(request, 'reviewer');
  const employeeHeaders = await apiHeaders(request, 'employee');

  // ---------------------------------------------------------------- 张丽敏：制单草稿
  await page.goto('/workspace/documents', { waitUntil: 'domcontentloaded' });
  await choosePersona(page, 'accountant');
  await expect(page.getByRole('heading', { name: '单据工作台', exact: true })).toBeVisible({
    timeout: 30_000,
  });
  const bookId = await selectBook(page);
  expect(bookId).not.toBe('');

  await page.getByRole('button', { name: '新建单据', exact: true }).click();
  await expect(page.getByRole('heading', { name: '新建单据', exact: true })).toBeVisible();
  await page.getByLabel('单据摘要').fill(summary);
  await page.getByLabel('往来单位').fill('虚构华东客户有限公司');
  await page.getByLabel('第 1 行摘要').fill('确认应收账款');
  await page.getByLabel('第 1 行方向').selectOption('debit');
  await page.getByLabel('第 1 行科目代码').fill('1122');
  await page.getByLabel('第 1 行金额').fill('100.00');
  await page.getByRole('button', { name: '添加行', exact: true }).click();
  await page.getByLabel('第 2 行摘要').fill('确认主营业务收入');
  await page.getByLabel('第 2 行方向').selectOption('credit');
  await page.getByLabel('第 2 行科目代码').fill('6001');
  await page.getByLabel('第 2 行金额').fill('100.00');
  await expect(page.locator('.dw-line-total .dw-balance')).toHaveText('借贷平衡');
  await page.getByRole('button', { name: '保存草稿', exact: true }).click();
  const notice = page.locator('.dw-notice');
  await expect(notice).toContainText('草稿已创建：记-');
  const documentNo = (await notice.innerText()).match(/记-\d{6}-\d{4}/)?.[0] ?? '';
  expect(documentNo).not.toBe('');
  await shot(page, '01-accountant-draft-created');

  // ---------------------------------------------------------------- 张丽敏：授予独立凭证岗位（缺什么授什么）
  const activeRoles = await voucherRoles(request, bookId, accountantHeaders);
  const isActive = (name: string, role: string) =>
    activeRoles.some(
      (item) => item.state === 'active' && item.role === role && item.user_name === name,
    );
  if (!isActive('周敏', 'voucher_maker') || !isActive('吴倩', 'voucher_reviewer')) {
    const rolesPanel = page.locator('details.dw-roles');
    await expect(rolesPanel).toBeVisible({ timeout: 30_000 });
    if ((await rolesPanel.getAttribute('open')) === null) {
      await rolesPanel.locator('> summary').click();
    }
    const member = rolesPanel.getByLabel('选择凭证岗位成员');
    await expect(member).toBeEnabled({ timeout: 30_000 });
    if (!isActive('周敏', 'voucher_maker')) {
      await member.selectOption({ label: '周敏（editor）' });
      await rolesPanel.getByLabel('选择授予的凭证岗位').selectOption('voucher_maker');
      await rolesPanel.getByLabel('岗位授权理由').fill('B5 验收：授予周敏凭证制单岗位');
      await rolesPanel.getByRole('button', { name: '授予岗位', exact: true }).click();
      await expect(rolesPanel.getByRole('status')).toContainText('已授予单据凭证制单岗岗位');
      await expect(
        rolesPanel.locator('.dw-role').filter({ hasText: '周敏' }).filter({ hasText: '生效中' }),
      ).toBeVisible();
    }
    if (!isActive('吴倩', 'voucher_reviewer')) {
      await member.selectOption({ label: '吴倩（reviewer）' });
      await rolesPanel.getByLabel('选择授予的凭证岗位').selectOption('voucher_reviewer');
      await rolesPanel.getByLabel('岗位授权理由').fill('B5 验收：授予吴倩凭证复核岗位');
      await rolesPanel.getByRole('button', { name: '授予岗位', exact: true }).click();
      await expect(rolesPanel.getByRole('status')).toContainText('已授予单据凭证复核岗岗位');
      await expect(
        rolesPanel.locator('.dw-role').filter({ hasText: '吴倩' }).filter({ hasText: '生效中' }),
      ).toBeVisible();
    }
    await shot(page, '02-accountant-voucher-roles');
  }

  await page.getByRole('button', { name: '提交复核', exact: true }).click();
  await expect(notice).toContainText('已提交复核');
  await expect(detailStatus(page)).toHaveText('待复核');

  // ---------------------------------------------------------------- 吴倩：独立复核批准
  await choosePersona(page, 'reviewer');
  await openDocumentsFromNav(page);
  await selectBook(page);
  await selectDocument(page, summary);
  await page.getByLabel('复核意见或作废原因').fill('B5 验收：独立复核批准');
  await page.getByRole('button', { name: '复核批准', exact: true }).click();
  await expect(notice).toContainText('已复核批准');
  await expect(detailStatus(page)).toHaveText('已批准');

  // ---------------------------------------------------------------- 周敏（凭证制单岗）：申请生成凭证
  await enterDocumentsAsFinance(page);
  await selectDocument(page, summary);
  await expect(detailStatus(page)).toHaveText('已批准');
  const pick=page.locator('.dw-table tbody tr').filter({hasText:summary}).getByRole('checkbox');
  const batch=page.locator('.dw-voucher-batch');
  await expect(batch).toHaveCount(0);
  await pick.check();
  await expect(batch).toBeVisible();
  for(const label of ['批量凭证申请','批量申请生成凭证','批量类型：生成凭证','批量类型：红冲','批量申请红冲','不自动复核或入账']){
    await expect(batch).toContainText(label);
  }
  await pick.uncheck();
  await expect(batch).toHaveCount(0);
  await page.getByRole('button', { name: '申请生成凭证', exact: true }).click();
  await expect(notice).toContainText('已提交生成凭证申请，等待另一位有复核权限的会计复核并入账。');
  const generationCard = page.locator('.dw-voucher-card').filter({ hasText: '生成凭证' });
  await expect(generationCard).toHaveClass(/is-pending/);
  await expect(generationCard.locator('.dw-voucher-status')).toHaveText('待复核');
  await expect(page.locator('.dw-voucher-withdraw')).toBeVisible();
  await expect(
    page.getByRole('button', { name: '撤回生成凭证申请', exact: true }),
  ).toBeVisible();
  await shot(page, '03-finance-generation-pending-withdraw-entry');

  const documentId = await findDocumentId(request, bookId, accountantHeaders, summary);
  const pendingDetail = await documentDetail(request, bookId, accountantHeaders, documentId);
  const pendingView = pendingDetail.vouchers?.generation;
  expect(pendingView?.status).toBe('pending');
  expect(pendingView?.attempt).toBe(1);
  expect(pendingView?.withdrawn).toBe(false);
  const requestVersion = pendingView?.request_version ?? 1;
  const originalRequestId = pendingView?.review_request_id ?? '';
  expect(originalRequestId).not.toBe('');

  // ---------------------------------------------------------------- 非制单人 / 无权限账号：不能撤回，错误信息可见
  // 张丽敏是账套编辑者但不是本次凭证申请的制单人（申请人为周敏）：服务端拒绝并返回可读错误。
  const accountantAttempt = await withdrawAttempt(
    request,
    bookId,
    documentId,
    accountantHeaders,
    { request_version: requestVersion, reason: 'B5 验收：非制单人尝试撤回凭证申请' },
  );
  expect(accountantAttempt.status, accountantAttempt.text).toBe(403);
  expect(accountantAttempt.text).toContain('只有当前待审版本的制单责任人可以撤回');
  console.log('[B5 e2e] 非制单人撤回被拒：', accountantAttempt.text);

  // 吴倩仅有复核岗（无编辑权）：拒绝撤回。
  const reviewerAttempt = await withdrawAttempt(request, bookId, documentId, reviewerHeaders, {
    request_version: requestVersion,
    reason: 'B5 验收：复核岗尝试撤回凭证申请',
  });
  expect(reviewerAttempt.status, reviewerAttempt.text).toBe(403);
  expect(reviewerAttempt.text.trim()).not.toBe('');
  console.log('[B5 e2e] 复核岗撤回被拒：', reviewerAttempt.text);

  // employee 无该账套访问权：拒绝撤回。
  const employeeAttempt = await withdrawAttempt(request, bookId, documentId, employeeHeaders, {
    request_version: requestVersion,
    reason: 'B5 验收：无权限账号尝试撤回凭证申请',
  });
  expect([403, 404]).toContain(employeeAttempt.status);
  expect(employeeAttempt.text.trim()).not.toBe('');
  console.log('[B5 e2e] 无权限账号撤回被拒：', employeeAttempt.text);

  // 吴倩（复核岗）在详情界面同样看不到撤回入口，待复核申请保持不变。
  await choosePersona(page, 'reviewer');
  await openDocumentsFromNav(page);
  await selectBook(page);
  await selectDocument(page, summary);
  await expect(page.locator('.dw-voucher-card.is-pending')).toBeVisible();
  await expect(page.locator('.dw-voucher-withdraw')).toHaveCount(0);
  await expect(
    page.getByRole('button', { name: '撤回生成凭证申请', exact: true }),
  ).toHaveCount(0);
  await expect(
    page.getByRole('button', { name: '撤回红冲申请', exact: true }),
  ).toHaveCount(0);
  await shot(page, '04-reviewer-no-withdraw-entry');
  const stillPending = await documentDetail(request, bookId, accountantHeaders, documentId);
  expect(stillPending.vouchers?.generation?.status).toBe('pending');
  expect(stillPending.vouchers?.generation?.withdrawn).toBe(false);

  // ---------------------------------------------------------------- 周敏（制单人）：短原因界面拦截，再撤回待复核申请
  await enterDocumentsAsFinance(page);
  await selectDocument(page, summary);
  await expect(page.locator('.dw-voucher-withdraw')).toBeVisible();
  await page.getByRole('button', { name: '撤回生成凭证申请', exact: true }).click();
  const withdrawForm = page.locator('.dw-voucher-withdraw-form');
  await expect(withdrawForm).toBeVisible();
  await page.getByLabel('撤回申请原因').fill('x');
  await page.getByRole('button', { name: '确认撤回', exact: true }).click();
  await expect(page.locator('.dw-voucher-withdraw .dw-form-error')).toBeVisible();
  await expect(page.locator('.dw-voucher-withdraw .dw-form-error')).toContainText(
    '撤回原因不能少于 3 个字。',
  );
  await expect(notice).toHaveCount(0);
  await shot(page, '05-finance-withdraw-short-reason-error');

  await page.getByLabel('撤回申请原因').fill(withdrawReason);
  await page.getByRole('button', { name: '确认撤回', exact: true }).click();
  await expect(notice).toContainText('已撤回生成凭证申请；历史申请记录保留，可重新申请生成凭证。');
  const withdrawnCard = page
    .locator('.dw-voucher-card.is-withdrawn')
    .filter({ hasText: '生成凭证' });
  await expect(withdrawnCard).toBeVisible();
  await expect(withdrawnCard.locator('.dw-voucher-status')).toHaveText('已撤回');
  await expect(withdrawnCard.locator('.dw-voucher-meta').filter({ hasText: '撤回原因' })).toContainText(`撤回原因：${withdrawReason}`);
  await expect(page.locator('.dw-voucher-withdraw')).toHaveCount(0);
  await expect(page.getByLabel('撤回申请原因')).toHaveCount(0);
  await shot(page, '06-finance-generation-withdrawn');

  // 详情接口与手工凭证复核历史/对账报表均保留原请求与撤回记录（审计可追溯）。
  const withdrawnDetail = await documentDetail(request, bookId, accountantHeaders, documentId);
  const withdrawnView = withdrawnDetail.vouchers?.generation;
  expect(withdrawnView?.status).toBe('withdrawn');
  expect(withdrawnView?.withdrawn).toBe(true);
  expect(withdrawnView?.withdrawal_reason).toBe(withdrawReason);
  expect(withdrawnView?.attempt).toBe(1);
  expect(withdrawnView?.review_request_id).toBe(originalRequestId);
  const historyAfterWithdraw = await manualRequests(request, bookId, accountantHeaders);
  const originalRecord = historyAfterWithdraw.find((item) => item.id === originalRequestId);
  expect(originalRecord, '撤回后原手工凭证申请记录仍应保留').toBeTruthy();
  expect(originalRecord?.withdrawn).toBe(true);
  expect(originalRecord?.withdrawal_reason).toBe(withdrawReason);
  expect(originalRecord?.blocked_reason ?? '').toContain('撤回');

  // 只读对账报表同样展示撤回记录。
  await page.getByRole('group', { name: '单据列表范围' }).getByRole('button', { name: '凭证对账', exact: true }).click();
  const reconcileTable = page.getByRole('table', { name: '凭证对账清单' });
  await expect(reconcileTable).toBeVisible({ timeout: 20_000 });
  const reconcileRow = reconcileTable.locator('tr').filter({ hasText: summary });
  await expect(reconcileRow).toBeVisible({ timeout: 20_000 });
  await expect(reconcileRow.locator('.dw-voucher-cell.is-withdrawn')).toContainText(
    `撤回原因：${withdrawReason}`,
  );
  await shot(page, '07-finance-reconcile-withdrawn-reason');
  await page
    .getByRole('group', { name: '单据列表范围' })
    .getByRole('button', { name: '全部单据', exact: true })
    .click();
  await expect(page.locator('.dw-detail')).toBeVisible();

  // ---------------------------------------------------------------- 周敏：再次申请生成凭证（第 2 次申请）
  await page.getByRole('button', { name: '申请生成凭证', exact: true }).click();
  await expect(notice).toContainText('已提交生成凭证申请，等待另一位有复核权限的会计复核并入账。');
  const reattemptCard = page.locator('.dw-voucher-card.is-pending').filter({ hasText: '生成凭证' });
  await expect(reattemptCard).toBeVisible();
  await expect(reattemptCard.locator('.dw-voucher-status')).toHaveText('待复核');
  await expect(reattemptCard.locator('.dw-voucher-meta').filter({ hasText: '第 2 次申请' })).toContainText('制单：周敏');
  await expect(page.locator('.dw-voucher-withdraw')).toBeVisible();
  await shot(page, '08-finance-generation-reattempt');

  const reattemptDetail = await documentDetail(request, bookId, accountantHeaders, documentId);
  const reattemptView = reattemptDetail.vouchers?.generation;
  expect(reattemptView?.status).toBe('pending');
  expect(reattemptView?.attempt).toBe(2);
  expect(reattemptView?.withdrawn).toBe(false);
  expect(reattemptView?.review_request_id).toBeTruthy();
  expect(reattemptView?.review_request_id).not.toBe(originalRequestId);
  const historyAfterReattempt = await manualRequests(request, bookId, accountantHeaders);
  expect(
    historyAfterReattempt.find((item) => item.id === originalRequestId)?.withdrawn,
    '重新申请后原撤回记录仍应保留',
  ).toBe(true);
  expect(
    historyAfterReattempt.find((item) => item.id === reattemptView?.review_request_id),
    '新的待审申请记录应可查询',
  ).toBeTruthy();

  // ---------------------------------------------------------------- 吴倩（凭证复核岗）：复核并入账
  await choosePersona(page, 'reviewer');
  await openDocumentsFromNav(page);
  await selectBook(page);
  await selectDocument(page, summary);
  await expect(page.locator('.dw-voucher-card.is-pending')).toBeVisible();
  await page.getByLabel('凭证复核意见或红冲原因').fill(reapplyReviewReason);
  await page.getByRole('button', { name: '复核并入账', exact: true }).click();
  await expect(notice).toContainText('凭证已复核并入账：记字');
  const postedCard = page.locator('.dw-voucher-card.is-posted').filter({ hasText: '生成凭证' });
  await expect(postedCard).toBeVisible();
  await expect(postedCard.locator('.dw-voucher-status')).toHaveText('已记账');
  await expect(postedCard.locator('.dw-voucher-meta')).toContainText('复核：吴倩');
  await expect(detailStatus(page)).toHaveText('已批准');
  await shot(page, '09-reviewer-posted');

  // ---------------------------------------------------------------- 周敏：已入账凭证不能撤回（界面无入口 + 接口 409）
  await enterDocumentsAsFinance(page);
  await selectDocument(page, summary);
  await expect(page.locator('.dw-voucher-card.is-posted')).toBeVisible();
  await expect(page.locator('.dw-voucher-withdraw')).toHaveCount(0);
  await expect(
    page.getByRole('button', { name: '撤回生成凭证申请', exact: true }),
  ).toHaveCount(0);
  const postedDetail = await documentDetail(request, bookId, accountantHeaders, documentId);
  const postedView = postedDetail.vouchers?.generation;
  expect(postedView?.status).toBe('posted');
  expect(postedView?.withdrawn).toBe(false);
  const postedAttempt = await withdrawAttempt(request, bookId, documentId, financeHeaders, {
    request_version: postedView?.request_version ?? 1,
    reason: 'B5 验收：入账后尝试撤回凭证申请',
  });
  expect(postedAttempt.status, postedAttempt.text).toBe(409);
  expect(postedAttempt.text).toContain('只能撤回未审核的当前版本，已审凭证请走冲销或调整');
  console.log('[B5 e2e] 已入账凭证撤回被拒：', postedAttempt.text);
  await shot(page, '10-finance-posted-no-withdraw');

  // 原凭证与撤回历史均保留，单据仍为已批准。
  const finalDetail = await documentDetail(request, bookId, accountantHeaders, documentId);
  expect(finalDetail.vouchers?.generation?.status).toBe('posted');
  const finalHistory = await manualRequests(request, bookId, accountantHeaders);
  const finalOriginal = finalHistory.find((item) => item.id === originalRequestId);
  expect(finalOriginal?.withdrawn).toBe(true);
  expect(finalOriginal?.withdrawal_reason).toBe(withdrawReason);
  expect(documentNo).not.toBe('');
  await page.locator('.dw-detail').screenshot({ path: `${output}/11-final-detail.png` });
});
