import { expect, test, type Page } from '@playwright/test';
import { mkdirSync } from 'node:fs';
import { choosePersona, openNavigation } from './ui-navigation';
import { seedBookId, selectSeedBook } from './seed-book';

test.setTimeout(90_000);
const output = 'tmp_test/p1-documents';

async function fillDraft(page: Page, summary: string) {
  await page.getByRole('button', { name: '新建单据', exact: true }).click();
  await expect(page.getByRole('heading', { name: '新建单据', exact: true })).toBeVisible();
  await page.getByLabel('单据摘要').fill(summary);
  await page.getByLabel('往来单位').fill('虚构华东客户有限公司');
  await page.getByLabel('第 1 行摘要').fill('收入确认');
  await page.getByLabel('第 1 行科目代码').fill('6001');
  await page.getByLabel('第 1 行金额').fill('100.00');
  await page.getByRole('button', { name: '保存草稿', exact: true }).click();
}

async function selectDocument(page: Page, summary: string) {
  const row = page.locator('tr').filter({ hasText: summary });
  await expect(row).toBeVisible();
  const view = row.getByRole('button', { name: '查看', exact: true });
  if (await view.count()) await view.click();
  await expect(row.getByRole('button', { name: '查看中', exact: true })).toBeVisible();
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

test('P1 业务单据：草稿编辑、提交、独立复核批准与驳回后作废', async ({ page, request }) => {
  await page.setViewportSize({ width: 1366, height: 900 });
  mkdirSync(output, { recursive: true });
  await page.goto('/workspace/documents', { waitUntil: 'domcontentloaded' });
  await choosePersona(page, 'accountant');
  await expect(page.getByRole('heading', { name: '业务单据', exact: true })).toBeVisible({
    timeout: 30_000,
  });
  const book = page.getByLabel('当前账套');
  await expect(book).toBeEnabled({ timeout: 30_000 });
  await expect(book.locator('option')).not.toHaveCount(0);
  const seedBook = await seedBookId(request);
  await selectSeedBook(page, seedBook);
  await expect(page.getByText('更多业务入口', { exact: true })).toBeVisible();
  await page.screenshot({ path: `${output}/documents-empty.png`, fullPage: true });

  const firstSummary = `E2E 收入确认 ${Date.now()}`;
  await fillDraft(page, firstSummary);
  await expect(page.getByRole('status')).toContainText('草稿已创建：记-');
  const firstNo = (await page.getByRole('status').innerText()).match(/记-\d{6}-\d{4}/)?.[0] ?? '';
  expect(firstNo).not.toBe('');

  await page.getByRole('button', { name: '编辑草稿', exact: true }).click();
  await page.getByLabel('单据摘要').fill(`${firstSummary}（修订）`);
  await page.getByLabel('第 1 行摘要').fill('收入确认修订');
  await page.getByRole('button', { name: '保存草稿', exact: true }).click();
  await expect(page.getByRole('status')).toContainText('草稿已保存，版本已更新');
  await page.getByRole('button', { name: '提交复核', exact: true }).click();
  await expect(page.getByRole('status')).toContainText('已提交复核');
  await expect(
    page
      .locator('.dw-table tr')
      .filter({ hasText: `${firstSummary}（修订）` })
      .locator('.dw-status'),
  ).toContainText('待复核');

  await choosePersona(page, 'reviewer');
  await openDocumentsFromNav(page);
  await expect(page.getByRole('heading', { name: '业务单据', exact: true })).toBeVisible({
    timeout: 30_000,
  });
  await selectSeedBook(page, seedBook);
  await selectDocument(page, `${firstSummary}（修订）`);
  await page.getByLabel('复核意见或作废原因').fill('独立复核通过');
  await page.getByRole('button', { name: '复核批准', exact: true }).click();
  await expect(page.getByRole('status')).toContainText('已复核批准');
  await expect(
    page
      .locator('.dw-table tr')
      .filter({ hasText: `${firstSummary}（修订）` })
      .locator('.dw-status'),
  ).toContainText('已批准');

  await choosePersona(page, 'accountant');
  await openDocumentsFromNav(page);
  await expect(page.getByRole('heading', { name: '业务单据', exact: true })).toBeVisible({
    timeout: 30_000,
  });
  await selectSeedBook(page, seedBook);
  const secondSummary = `E2E 收款核销 ${Date.now()}`;
  await fillDraft(page, secondSummary);
  await expect(page.getByRole('status')).toContainText('草稿已创建：记-');
  await page.getByRole('button', { name: '提交复核', exact: true }).click();
  await expect(page.getByRole('status')).toContainText('已提交复核');

  await choosePersona(page, 'reviewer');
  await openDocumentsFromNav(page);
  await expect(page.getByRole('heading', { name: '业务单据', exact: true })).toBeVisible({
    timeout: 30_000,
  });
  await selectSeedBook(page, seedBook);
  await selectDocument(page, secondSummary);
  await page.getByLabel('复核意见或作废原因').fill('资料不完整退回');
  await page.getByRole('button', { name: '驳回', exact: true }).click();
  await expect(page.getByRole('status')).toContainText('已驳回；修改后可重新提交');
  await page.getByLabel('复核意见或作废原因').fill('重复录入作废');
  await page.getByRole('button', { name: '作废', exact: true }).click();
  await expect(page.getByRole('status')).toContainText('单据已作废，全部记录保留');
  await expect(
    page.locator('.dw-table tr').filter({ hasText: secondSummary }).locator('.dw-status'),
  ).toContainText('已作废');
  await page.screenshot({ path: `${output}/documents-approved-and-cancelled.png`, fullPage: true });
});

test('P0 岗位视角：切换后导航与职责同步，默认可保留原工作台', async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 900 });
  mkdirSync(output, { recursive: true });
  await page.goto('/workspace/documents', { waitUntil: 'domcontentloaded' });
  await choosePersona(page, 'accountant');
  await expect(page.getByRole('heading', { name: '业务单据', exact: true })).toBeVisible({
    timeout: 30_000,
  });
  await openNavigation(page);
  await page
    .getByRole('navigation', { name: '常用功能', exact: true })
    .getByRole('button', { name: '我的工作', exact: true })
    .click();
  await expect(
    page.getByRole('heading', { name: '财务主管工作台', exact: true, level: 1 }),
  ).toBeVisible();
  const chip = page.getByRole('button', { name: '税务会计', exact: true });
  await chip.click();
  await expect(
    page.getByRole('heading', { name: '税务会计工作台', exact: true, level: 1 }),
  ).toBeVisible();
  await expect(page.getByRole('button', { name: '税务会计', exact: true })).toHaveAttribute(
    'aria-pressed',
    'true',
  );
  await expect(
    page.getByRole('navigation', { name: '主导航', exact: true }).getByRole('button', {
      name: '业务单据',
      exact: true,
    }),
  ).toBeVisible();
  await page.screenshot({ path: `${output}/perspective-tax.png`, fullPage: true });
});

test('P1 业务单据：手机视口无横向溢出', async ({ page }) => {
  mkdirSync(output, { recursive: true });
  await page.goto('/workspace/documents', { waitUntil: 'domcontentloaded' });
  await choosePersona(page, 'accountant');
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/workspace/documents', { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('heading', { name: '业务单据', exact: true })).toBeVisible({
    timeout: 30_000,
  });
  await expect(page.getByLabel('当前账套')).toBeEnabled({ timeout: 30_000 });
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth,
  );
  expect(overflow).toBeLessThanOrEqual(1);
  await page.screenshot({ path: `${output}/documents-mobile.png`, fullPage: true });
});

test('P1 单据证据附件：上传、展示、下载与封存', async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 950 });
  mkdirSync(output, { recursive: true });
  await page.goto('/workspace/documents', { waitUntil: 'domcontentloaded' });
  await choosePersona(page, 'accountant');
  await expect(page.getByRole('heading', { name: '业务单据', exact: true })).toBeVisible({
    timeout: 30_000,
  });
  const book = page.getByLabel('当前账套');
  await expect(book).toBeEnabled({ timeout: 30_000 });

  const summary = `E2E 证据附件 ${Date.now()}`;
  await fillDraft(page, summary);
  await expect(page.getByRole('status')).toContainText('草稿已创建');

  const filename = `E2E-证据-${Date.now()}.pdf`;
  await page.getByLabel('选择证据附件').setInputFiles({
    name: filename,
    mimeType: 'application/pdf',
    buffer: Buffer.from('%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n'),
  });
  await expect(page.getByText(`已选择：${filename}`)).toBeVisible();
  await page.getByRole('button', { name: '上传证据', exact: true }).click();
  const attachments = page.locator('.dw-attachments');
  await expect(attachments.getByRole('status')).toContainText('证据附件已上传');
  await expect(
    attachments.locator('.dw-attachment-row').filter({ hasText: filename }),
  ).toBeVisible();

  const downloadPromise = page.waitForEvent('download');
  await page.getByRole('button', { name: `下载附件 ${filename}`, exact: true }).click();
  const download = await downloadPromise;
  expect(download.suggestedFilename()).toBe(filename);

  await page.getByRole('button', { name: '提交复核', exact: true }).click();
  await expect(page.getByRole('status')).toContainText('已提交复核');
  await expect(attachments.getByText('单据已离开草稿阶段，证据附件已封存。')).toBeVisible();
  await page.screenshot({ path: `${output}/documents-evidence-attachments.png`, fullPage: true });
});

test('P1 单据凭证岗位：授予与撤销记录保留', async ({ page, request }) => {
  await page.setViewportSize({ width: 1366, height: 1000 });
  mkdirSync(output, { recursive: true });
  await page.goto('/workspace/documents', { waitUntil: 'domcontentloaded' });
  await choosePersona(page, 'accountant');
  await expect(page.getByRole('heading', { name: '业务单据', exact: true })).toBeVisible({
    timeout: 30_000,
  });
  await expect(page.getByLabel('当前账套')).toBeEnabled({ timeout: 30_000 });
  const seedBook = await seedBookId(request);
  await selectSeedBook(page, seedBook);

  const panel = page.locator('details.dw-roles');
  await expect(panel).toBeVisible();
  await panel.locator('> summary').click();
  const member = panel.getByLabel('选择凭证岗位成员');
  await expect(member).toBeEnabled({ timeout: 30_000 });
  await member.selectOption({ label: '周敏（editor）' });
  await panel.getByLabel('选择授予的凭证岗位').selectOption('voucher_maker');
  await panel.getByLabel('岗位授权理由').fill('E2E 授予单据凭证制单岗位');
  await panel.getByRole('button', { name: '授予岗位', exact: true }).click();
  await expect(panel.getByRole('status')).toContainText('已授予单据凭证制单岗岗位');
  await expect(
    panel.locator('.dw-role').filter({ hasText: '周敏' }).filter({ hasText: '生效中' }),
  ).toBeVisible();

  await panel.getByLabel('撤销岗位理由').fill('E2E 撤销单据凭证制单岗位');
  await panel.getByRole('button', { name: '撤销 周敏 的 凭证制单岗位', exact: true }).click();
  await expect(panel.getByRole('status')).toContainText('已撤销周敏的凭证制单岗位');
  await expect(
    panel.locator('.dw-role').filter({ hasText: '周敏' }).filter({ hasText: '已撤销' }),
  ).toBeVisible();
  await page.screenshot({ path: `${output}/documents-voucher-roles.png`, fullPage: true });
});
