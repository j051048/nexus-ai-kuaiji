import { expect, test, type Page } from '@playwright/test';
import { mkdirSync } from 'node:fs';
import { choosePersona } from './ui-navigation';

test.setTimeout(240_000);
const output = 'tmp_test/b6-attachment-evidence';

async function openDocuments(page: Page) {
  await page.goto('/workspace/documents', { waitUntil: 'domcontentloaded' });
  await choosePersona(page, 'accountant');
  await expect(page.getByRole('heading', { name: '单据工作台', exact: true })).toBeVisible({
    timeout: 30_000,
  });
  const book = page.getByLabel('当前账套');
  await expect(book).toBeEnabled({ timeout: 30_000 });
  await expect(book.locator('option')).not.toHaveCount(0);
}

async function createDraft(page: Page, summary: string) {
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
}

function pdf(name: string) {
  return {
    name,
    mimeType: 'application/pdf' as const,
    buffer: Buffer.from(
      `%PDF-1.4\n1 0 obj\n<< /Type /Catalog /B6 ${name} >>\nendobj\ntrailer\n%%EOF\n`,
    ),
  };
}

test('B6 证据附件：批量上传逐项回执、撤回原因审计且原件留档、封存后不可撤回', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1366, height: 1000 });
  page.on('response', (response) => {
    if (new URL(response.url()).pathname.startsWith('/api/') && response.status() >= 400) {
      console.log('[B6 api error]', response.status(), response.request().method(), response.url());
    }
  });
  page.on('console', (message) => {
    if (message.type() === 'error') console.log('[B6 console]', message.text());
  });
  mkdirSync(output, { recursive: true });
  const stamp = Date.now();
  const summary = `B6 附件证据生命周期 ${stamp}`;
  const first = `B6-证据一-${stamp}.pdf`;
  const second = `B6-证据二-${stamp}.pdf`;
  const third = `B6-证据三-${stamp}.pdf`;

  await openDocuments(page);
  await createDraft(page, summary);
  const attachments = page.locator('.dw-attachments');
  await expect(attachments).toBeVisible();

  // 多选批量上传两个文件：逐项回执，全部成功。
  await page.getByLabel('选择证据附件').setInputFiles([pdf(first), pdf(second)]);
  await expect(attachments.getByText(`已选择 2 个文件`)).toBeVisible();
  await page.getByRole('button', { name: '上传证据', exact: true }).click();
  const receipts = attachments.getByRole('list', { name: '批量上传回执' }).locator('li');
  await expect(receipts).toHaveCount(2);
  await expect(receipts.nth(0)).toContainText(first);
  await expect(receipts.nth(0)).toContainText('成功');
  await expect(receipts.nth(1)).toContainText(second);
  await expect(receipts.nth(1)).toContainText('成功');
  await expect(attachments.getByRole('status')).toContainText('本批上传完成：成功 2 个');
  await expect(attachments.locator('.dw-attachment-row').filter({ hasText: first })).toBeVisible();
  await expect(attachments.locator('.dw-attachment-row').filter({ hasText: second })).toBeVisible();
  await page.screenshot({ path: `${output}/01-batch-uploaded.png`, fullPage: true });

  // 撤回：短原因被界面拦截，合法原因提交后进入已撤回列表并保留审计。
  await page.getByRole('button', { name: `撤回附件 ${first}`, exact: true }).click();
  const panel = attachments.getByRole('group', { name: '撤回证据附件' });
  await expect(panel).toBeVisible();
  await panel.getByLabel('撤回原因').fill('短');
  await panel.getByRole('button', { name: '确认撤回', exact: true }).click();
  await expect(panel.getByRole('alert')).toContainText('撤回原因须为 2–500 个字符。');
  await panel.getByLabel('撤回原因').fill('重复上传，撤回留档待查');
  await panel.getByRole('button', { name: '确认撤回', exact: true }).click();
  await expect(attachments.getByRole('status')).toContainText(`证据附件已撤回：${first}`);
  const withdrawnList = attachments.getByRole('list', { name: '已撤回证据附件', exact: true });
  await expect(withdrawnList.locator('li').filter({ hasText: first })).toBeVisible();
  await expect(withdrawnList).toContainText('撤回原因：重复上传，撤回留档待查');
  await expect(withdrawnList).toContainText('已撤回');
  await expect(
    attachments
      .getByRole('list', { name: '证据附件列表', exact: true })
      .locator('li')
      .filter({ hasText: first }),
  ).toHaveCount(0);
  await expect(attachments.locator('.dw-count')).toContainText('1 / 10');
  await page.screenshot({ path: `${output}/02-withdrawn-audit.png`, fullPage: true });

  // 混合批量：再次上传已存在的 second（重复）与新的 third（成功），回执逐项区分。
  await page.getByLabel('选择证据附件').setInputFiles([pdf(second), pdf(third)]);
  await page.getByRole('button', { name: '上传证据', exact: true }).click();
  await expect(receipts).toHaveCount(2);
  await expect(receipts.nth(0)).toContainText(second);
  await expect(receipts.nth(0)).toHaveAttribute('data-status', 'duplicate');
  await expect(receipts.nth(1)).toContainText(third);
  await expect(receipts.nth(1)).toHaveAttribute('data-status', 'success');
  await expect(attachments.getByRole('status')).toContainText(
    '本批上传完成：成功 1 个，重复 1 个，失败 0 个',
  );
  await expect(attachments.locator('.dw-count')).toContainText('2 / 10');
  await page.screenshot({ path: `${output}/03-mixed-receipts.png`, fullPage: true });

  // 提交复核后证据封存：不再出现撤回入口，已撤回附件仍可审计查看。
  await page.getByRole('button', { name: '提交复核', exact: true }).click();
  await expect(page.locator('.dw-notice')).toContainText('已提交复核');
  await expect(attachments.getByText('单据已离开草稿阶段，证据附件已封存。')).toBeVisible();
  await expect(
    attachments.getByRole('button', { name: `撤回附件 ${second}`, exact: true }),
  ).toHaveCount(0);
  await expect(attachments.getByRole('button', { name: '上传证据', exact: true })).toHaveCount(0);
  await expect(withdrawnList).toContainText('撤回原因：重复上传，撤回留档待查');
  await page.screenshot({ path: `${output}/04-sealed-after-submit.png`, fullPage: true });
});
