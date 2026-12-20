import { expect, test, type Locator, type Page } from '@playwright/test';
import { mkdirSync } from 'node:fs';
import { choosePersona } from './ui-navigation';

test.setTimeout(240_000);
const output = 'tmp_test/a2-formal-voucher-e2e';
const BOOK_LABEL = '宁波澄光精密科技有限公司 · 2026-10';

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
}

async function openDocumentsFromNav(page: Page) {
  await page
    .getByRole('navigation', { name: '主导航', exact: true })
    .getByRole('button', { name: '业务单据', exact: true })
    .click();
  await expect(page.getByRole('heading', { name: '业务单据', exact: true })).toBeVisible({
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
      console.log('[A2 api error]', response.status(), response.request().method(), response.url());
    }
  });
  page.on('console', (message) => {
    if (message.type() === 'error') console.log('[A2 console]', message.text());
  });
}

/**
 * 周敏（企业财务，账套 editor）没有「业务单据」主导航项；本地验证身份在整页刷新时
 * 会回落到默认账号。这里在应用内切换到已授权的单据路由（等价于深链进入、不刷新页面、
 * 不更换身份），走真实的路由守卫与权限校验，不绕过任何后端岗位校验。
 */
async function enterDocumentsAsFinance(page: Page) {
  await choosePersona(page, 'finance');
  await expect(page.locator('.client-portal')).toBeVisible({ timeout: 30_000 });
  await expect(page).toHaveURL(/\/workspace\/home(?:[?#]|$)/, { timeout: 30_000 });
  await page.evaluate(() => {
    const current = (window.history.state ?? {}) as { idx?: number };
    const index = typeof current.idx === 'number' ? current.idx : 0;
    window.history.pushState(
      { ...current, idx: index + 1, key: `a2-e2e-${Date.now()}`, usr: null },
      '',
      '/workspace/documents',
    );
    window.dispatchEvent(new PopStateEvent('popstate'));
  });
  await expect(page.getByRole('heading', { name: '业务单据', exact: true })).toBeVisible({
    timeout: 30_000,
  });
  await selectBook(page);
}

function detailStatus(page: Page): Locator {
  return page.locator('.dw-detail .dw-panel-head .dw-status');
}

test('A2 正式账套凭证全链路：草稿→独立复核→生成凭证→复核入账→红冲→已红冲', async ({ page }) => {
  test.setTimeout(300_000);
  await page.setViewportSize({ width: 1366, height: 1000 });
  await traceApi(page);
  mkdirSync(output, { recursive: true });
  const stamp = Date.now();
  const summary = `A2 正式凭证全链路 ${stamp}`;
  const filename = `A2-验收证据-${stamp}.pdf`;

  // ---------------------------------------------------------------- 张丽敏：制单草稿 + 证据附件
  await page.goto('/workspace/documents', { waitUntil: 'domcontentloaded' });
  await choosePersona(page, 'accountant');
  await expect(page.getByRole('heading', { name: '业务单据', exact: true })).toBeVisible({
    timeout: 30_000,
  });
  await selectBook(page);
  await shot(page, '01-accountant-documents');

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

  await page.getByLabel('选择证据附件').setInputFiles({
    name: filename,
    mimeType: 'application/pdf',
    buffer: Buffer.from('%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n%%EOF\n'),
  });
  await expect(page.getByText(`已选择：${filename}`)).toBeVisible();
  await page.getByRole('button', { name: '上传证据', exact: true }).click();
  const attachments = page.locator('.dw-attachments');
  await expect(attachments.getByRole('status')).toContainText('证据附件已上传');
  await expect(
    attachments.locator('.dw-attachment-row').filter({ hasText: filename }),
  ).toBeVisible();

  await page.getByRole('button', { name: '提交复核', exact: true }).click();
  await expect(notice).toContainText('已提交复核');
  await expect(detailStatus(page)).toHaveText('待复核');
  await expect(attachments.getByText('单据已离开草稿阶段，证据附件已封存。')).toBeVisible();
  await shot(page, '02-accountant-submitted');

  // ---------------------------------------------------------------- 吴倩：独立复核批准
  await choosePersona(page, 'reviewer');
  await openDocumentsFromNav(page);
  await selectBook(page);
  await selectDocument(page, summary);
  await page.getByLabel('复核意见或作废原因').fill('A2 验收：独立复核批准');
  await page.getByRole('button', { name: '复核批准', exact: true }).click();
  await expect(notice).toContainText('已复核批准');
  await expect(detailStatus(page)).toHaveText('已批准');
  // 复核人只有复核权，不是制单岗：界面不出现制单动作，且尚未生成凭证。
  await expect(page.getByRole('button', { name: '申请生成凭证', exact: true })).toHaveCount(0);
  await expect(page.locator('.dw-vouchers .dw-voucher-empty')).toBeVisible();
  await shot(page, '03-reviewer-approved');

  // ---------------------------------------------------------------- 周敏（未授权）：岗位拦截
  await enterDocumentsAsFinance(page);
  await selectDocument(page, summary);
  await expect(detailStatus(page)).toHaveText('已批准');
  await expect(page.locator('.dw-vouchers .dw-voucher-empty')).toBeVisible();
  await expect(page.locator('.dw-voucher-wait')).toContainText(
    '当前账号未获得相应单据凭证岗位，相关动作已隐藏',
  );
  await expect(page.getByRole('button', { name: '申请生成凭证', exact: true })).toHaveCount(0);
  await expect(page.getByRole('button', { name: '申请红冲', exact: true })).toHaveCount(0);
  await expect(page.getByRole('button', { name: '复核并入账', exact: true })).toHaveCount(0);
  await shot(page, '04-finance-role-blocked');

  // ---------------------------------------------------------------- 张丽敏：授予两个独立凭证岗位
  await choosePersona(page, 'accountant');
  await openDocumentsFromNav(page);
  await selectBook(page);
  const roles = page.locator('details.dw-roles');
  await expect(roles).toBeVisible();
  await roles.locator('> summary').click();
  const member = roles.getByLabel('选择凭证岗位成员');
  await expect(member).toBeEnabled({ timeout: 30_000 });

  await member.selectOption({ label: '周敏（editor）' });
  await roles.getByLabel('选择授予的凭证岗位').selectOption('voucher_maker');
  await roles.getByLabel('岗位授权理由').fill('A2 验收：授予周敏凭证制单岗位');
  await roles.getByRole('button', { name: '授予岗位', exact: true }).click();
  await expect(roles.getByRole('status')).toContainText('已授予单据凭证制单岗岗位');
  await expect(
    roles.locator('.dw-role').filter({ hasText: '周敏' }).filter({ hasText: '生效中' }),
  ).toBeVisible();

  await member.selectOption({ label: '吴倩（reviewer）' });
  await roles.getByLabel('选择授予的凭证岗位').selectOption('voucher_reviewer');
  await roles.getByLabel('岗位授权理由').fill('A2 验收：授予吴倩凭证复核岗位');
  await roles.getByRole('button', { name: '授予岗位', exact: true }).click();
  await expect(roles.getByRole('status')).toContainText('已授予单据凭证复核岗岗位');
  await expect(
    roles.locator('.dw-role').filter({ hasText: '吴倩' }).filter({ hasText: '生效中' }),
  ).toBeVisible();
  await shot(page, '05-accountant-granted-roles');

  // ---------------------------------------------------------------- 周敏（制单岗）：申请生成凭证
  await enterDocumentsAsFinance(page);
  await selectDocument(page, summary);
  await expect(detailStatus(page)).toHaveText('已批准');
  await expect(page.getByRole('button', { name: '申请生成凭证', exact: true })).toBeVisible();
  // 制单岗没有复核权：不得出现复核按钮。
  await expect(page.getByRole('button', { name: '复核并入账', exact: true })).toHaveCount(0);
  await page.getByRole('button', { name: '申请生成凭证', exact: true }).click();
  await expect(notice).toContainText('已提交生成凭证申请，等待另一位有复核权限的会计复核并入账。');
  const generationCard = page.locator('.dw-voucher-card').filter({ hasText: '生成凭证' });
  await expect(generationCard).toHaveClass(/is-pending/);
  await expect(generationCard.locator('.dw-voucher-status')).toHaveText('待复核');
  await expect(generationCard.locator('.dw-voucher-meta')).toContainText('制单：周敏');
  await expect(generationCard.locator('.dw-voucher-preview')).toContainText('收入确认单');
  const previewLines = generationCard.locator('.dw-voucher-lines li');
  await expect(previewLines).toHaveCount(2);
  await expect(previewLines.nth(0)).toContainText('借');
  await expect(previewLines.nth(0)).toContainText('1122 应收账款');
  await expect(previewLines.nth(0)).toContainText('¥100.00');
  await expect(previewLines.nth(1)).toContainText('贷');
  await expect(previewLines.nth(1)).toContainText('6001 主营业务收入');
  await expect(previewLines.nth(1)).toContainText('¥100.00');
  // 待复核状态下制单岗不能复核，也不显示复核按钮。
  await expect(page.getByRole('button', { name: '复核并入账', exact: true })).toHaveCount(0);
  await shot(page, '06-finance-generation-pending');

  // ---------------------------------------------------------------- 吴倩（复核岗）：复核并入账
  await choosePersona(page, 'reviewer');
  await openDocumentsFromNav(page);
  await selectBook(page);
  await selectDocument(page, summary);
  await expect(page.locator('.dw-voucher-card.is-pending')).toBeVisible();
  // 复核岗没有制单权：不得出现申请生成凭证/申请红冲按钮。
  await expect(page.getByRole('button', { name: '申请生成凭证', exact: true })).toHaveCount(0);
  await expect(page.getByRole('button', { name: '申请红冲', exact: true })).toHaveCount(0);
  await page.getByLabel('凭证复核意见或红冲原因').fill('A2 验收：凭证复核通过');
  await page.getByRole('button', { name: '复核并入账', exact: true }).click();
  await expect(notice).toContainText('凭证已复核并入账：记字');
  const generationVoucherNo = (await notice.innerText()).match(/记字\d+号/)?.[0] ?? '';
  expect(generationVoucherNo).not.toBe('');
  const postedGeneration = page
    .locator('.dw-voucher-card.is-posted')
    .filter({ hasText: '生成凭证' });
  await expect(postedGeneration.locator('.dw-voucher-status')).toHaveText('已记账');
  await expect(postedGeneration.locator('.dw-voucher-no')).toContainText(generationVoucherNo);
  await expect(postedGeneration.locator('.dw-voucher-no')).toContainText('¥100.00');
  await expect(postedGeneration.locator('.dw-voucher-meta')).toContainText('制单：周敏');
  await expect(postedGeneration.locator('.dw-voucher-meta')).toContainText('复核：吴倩');
  await expect(postedGeneration.locator('.dw-voucher-meta')).toContainText(
    '意见：A2 验收：凭证复核通过',
  );
  await expect(postedGeneration.locator('.dw-voucher-lines li').nth(0)).toContainText(
    '1122 应收账款',
  );
  await expect(postedGeneration.locator('.dw-voucher-lines li').nth(1)).toContainText(
    '6001 主营业务收入',
  );
  // 生成凭证入账不改变单据状态，仍为已批准。
  await expect(detailStatus(page)).toHaveText('已批准');
  await shot(page, '07-reviewer-generation-posted');

  // ---------------------------------------------------------------- 周敏（制单岗）：申请红冲
  await enterDocumentsAsFinance(page);
  await selectDocument(page, summary);
  await expect(page.locator('.dw-voucher-card.is-posted')).toBeVisible();
  await expect(page.getByRole('button', { name: '申请红冲', exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: '复核红冲并入账', exact: true })).toHaveCount(0);
  // 红冲原因不足 3 个字：界面拦截，不发请求。
  await page.getByLabel('凭证复核意见或红冲原因').fill('x');
  await page.getByRole('button', { name: '申请红冲', exact: true }).click();
  await expect(page.locator('.dw-vouchers .dw-form-error')).toContainText(
    '申请红冲需要填写不少于 3 个字的原因。',
  );
  const reversalReason = 'A2 验收：更正业务金额红冲';
  await page.getByLabel('凭证复核意见或红冲原因').fill(reversalReason);
  await page.getByRole('button', { name: '申请红冲', exact: true }).click();
  await expect(notice).toContainText('已提交红冲申请，等待另一位有复核权限的会计复核并入账。');
  await expect(page.locator('.dw-voucher-card')).toHaveCount(2);
  const reversalCard = page.locator('.dw-voucher-card').filter({ hasText: '红冲凭证' });
  await expect(reversalCard).toHaveClass(/is-pending/);
  await expect(reversalCard.locator('.dw-voucher-status')).toHaveText('待复核');
  await expect(reversalCard.locator('.dw-voucher-origin')).toContainText(
    `原凭证：${generationVoucherNo} · 原因：${reversalReason}`,
  );
  const reversalLines = reversalCard.locator('.dw-voucher-lines li');
  await expect(reversalLines).toHaveCount(2);
  // 红冲分录方向与金额与原凭证相反。
  await expect(reversalLines.nth(0)).toContainText('贷');
  await expect(reversalLines.nth(0)).toContainText('1122 应收账款');
  await expect(reversalLines.nth(0)).toContainText('¥100.00');
  await expect(reversalLines.nth(1)).toContainText('借');
  await expect(reversalLines.nth(1)).toContainText('6001 主营业务收入');
  await expect(reversalLines.nth(1)).toContainText('¥100.00');
  await shot(page, '08-finance-reversal-pending');

  // ---------------------------------------------------------------- 吴倩（复核岗）：复核红冲并入账
  await choosePersona(page, 'reviewer');
  await openDocumentsFromNav(page);
  await selectBook(page);
  await selectDocument(page, summary);
  await expect(page.getByRole('button', { name: '复核红冲并入账', exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: '申请红冲', exact: true })).toHaveCount(0);
  await page.getByLabel('凭证复核意见或红冲原因').fill('A2 验收：红冲复核通过');
  await page.getByRole('button', { name: '复核红冲并入账', exact: true }).click();
  await expect(notice).toContainText('红冲凭证已复核并入账，单据状态已更新为已红冲。');
  await expect(detailStatus(page)).toHaveText('已红冲');
  const tableRow = page.locator('tr').filter({ hasText: summary });
  await expect(tableRow.locator('.dw-status')).toHaveText('已红冲');
  await expect(page.locator('.dw-vouchers .dw-voucher-hint')).toContainText(
    '单据已红冲，原凭证与红冲凭证均保留。',
  );
  await expect(page.locator('.dw-voucher-card')).toHaveCount(2);
  const finalReversal = page.locator('.dw-voucher-card.is-posted').filter({ hasText: '红冲凭证' });
  await expect(finalReversal.locator('.dw-voucher-status')).toHaveText('已记账');
  const reversalVoucherNoText = (await finalReversal.locator('.dw-voucher-no').innerText()).trim();
  const reversalVoucherNo = reversalVoucherNoText.match(/记字\d+号/)?.[0] ?? '';
  expect(reversalVoucherNo).not.toBe('');
  expect(reversalVoucherNo).not.toBe(generationVoucherNo);
  await expect(finalReversal.locator('.dw-voucher-no')).toContainText('¥100.00');
  await expect(finalReversal.locator('.dw-voucher-meta')).toContainText('制单：周敏');
  await expect(finalReversal.locator('.dw-voucher-meta')).toContainText('复核：吴倩');
  await expect(finalReversal.locator('.dw-voucher-meta')).toContainText(
    '意见：A2 验收：红冲复核通过',
  );
  const finalGeneration = page
    .locator('.dw-voucher-card.is-posted')
    .filter({ hasText: '生成凭证' });
  await expect(finalGeneration.locator('.dw-voucher-no')).toContainText(generationVoucherNo);
  await expect(finalGeneration.locator('.dw-voucher-no')).toContainText('¥100.00');
  // 事件留痕：提交、复核批准、红冲记录均可读。
  const events = page.locator('.dw-events');
  await expect(events).toContainText('提交复核');
  await expect(events).toContainText('复核批准');
  await expect(events).toContainText('已批准 → 已红冲');
  await expect(events).toContainText(`红冲凭证 ${reversalVoucherNo}：${reversalReason}`);
  // 证据附件仍随单据保留并封存。
  await expect(page.locator('.dw-attachments')).toContainText(filename);
  await expect(page.locator('.dw-attachments')).toContainText(
    '单据已离开草稿阶段，证据附件已封存。',
  );
  await shot(page, '09-reviewer-reversed');
  await page.locator('.dw-detail').screenshot({ path: `${output}/10-final-reversed-detail.png` });
});
