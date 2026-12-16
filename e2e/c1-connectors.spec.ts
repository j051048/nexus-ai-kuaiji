import { expect, test, type Page } from '@playwright/test';
import { mkdirSync } from 'node:fs';
import { choosePersona } from './ui-navigation';

test.setTimeout(240_000);
const output = 'tmp_test/c1-connectors';

function traceApi(page: Page) {
  page.on('response', (response) => {
    if (new URL(response.url()).pathname.startsWith('/api/') && response.status() >= 400) {
      console.log(
        '[C1 api error]',
        response.status(),
        response.request().method(),
        response.url(),
      );
    }
  });
  page.on('console', (message) => {
    if (message.type() === 'error') console.log('[C1 console]', message.text());
  });
}

async function openConnectors(page: Page) {
  await page.goto('/workspace/documents', { waitUntil: 'domcontentloaded' });
  await choosePersona(page, 'accountant');
  await expect(page.getByRole('heading', { name: '单据工作台', exact: true })).toBeVisible({
    timeout: 30_000,
  });
  await page
    .getByRole('navigation', { name: '台账分区', exact: true })
    .getByRole('button', { name: '连接器', exact: true })
    .click();
  await expect(page.getByRole('heading', { name: '连接器', exact: true })).toBeVisible({
    timeout: 30_000,
  });
  await expect(page.getByLabel('当前账套')).toBeEnabled({ timeout: 30_000 });
}

function tab(page: Page, name: string) {
  return page
    .getByRole('group', { name: '连接器分区', exact: true })
    .getByRole('button', { name, exact: true });
}

test('C1 连接器底座：通道概览、模板登记、CSV 导入、错误更正重试与审计', async ({ page }) => {
  test.setTimeout(240_000);
  await page.setViewportSize({ width: 1366, height: 1000 });
  traceApi(page);
  mkdirSync(output, { recursive: true });
  const stamp = Date.now();
  const templateName = `E2E 定制发票模板 ${stamp}`;
  const validNumber = `INV${stamp}`;
  const badNumber = `BAD${stamp}`;
  const filename = `合成发票清单-${stamp}.csv`;
  const idempotency = `e2e-c1-${stamp}`;
  const csv = [
    '发票代码,发票号码,开票日期,销方名称,购方名称,金额,税额,价税合计,发票状态',
    `0001,${validNumber},2026-10-15,虚构销方有限公司,虚构购方有限公司,100.00,13.00,113.00,正常`,
    `0001,${badNumber},2026-13-40,虚构销方有限公司,虚构购方有限公司,50.00,0,50.00,正常`,
  ].join('\n');

  await openConnectors(page);

  // 1. 通道与概览：适配器契约、模板登记模式说明与空事实基线（新建库无伪造数值）。
  await expect(
    page.locator('.cn-card').filter({ hasText: '税务发票清单' }).first(),
  ).toBeVisible({ timeout: 30_000 });
  await expect(page.locator('.cn-card').filter({ hasText: 'T+ 期初' }).first()).toBeVisible();
  await expect(page.getByRole('heading', { name: '导入与错误概览', exact: true })).toBeVisible();
  await expect(page.getByText('模板登记模式，不连接外部系统，不虚构接口回执')).toBeVisible();
  const metricCard = (name: string) =>
    page.locator('.ep-metric-card').filter({
      has: page.getByRole('heading', { name, exact: true }),
    });
  await expect(metricCard('导入任务')).toContainText('0');
  await expect(metricCard('待处理错误')).toContainText('0');
  await page.screenshot({ path: `${output}/01-overview.png`, fullPage: true });

  // 2. 模板登记：登记一个自定义版本的发票模板并出现在版本列表。
  await tab(page, '模板登记').click();
  await expect(page.getByRole('heading', { name: '登记模板版本', exact: true })).toBeVisible({
    timeout: 30_000,
  });
  const templateForm = page
    .locator('.lw-section')
    .filter({ has: page.getByRole('heading', { name: '登记模板版本', exact: true }) });
  await templateForm.getByLabel('模板名称', { exact: true }).fill(templateName);
  await templateForm.getByRole('button', { name: '登记模板版本', exact: true }).click();
  await expect(page.locator('.cn-panel .dw-notice')).toContainText(
    `模板版本已登记：${templateName}`,
    { timeout: 30_000 },
  );
  await expect(page.locator('.cn-card').filter({ hasText: templateName })).toContainText('v1');
  await page.screenshot({ path: `${output}/02-template-created.png`, fullPage: true });

  // 3. CSV 导入：选择刚登记的模板版本，一行合法、一行日期非法，立即处理。
  await tab(page, '导入任务').click();
  const importForm = page
    .locator('.lw-section')
    .filter({ has: page.getByRole('heading', { name: '登记导入任务', exact: true }) });
  await expect(importForm).toBeVisible({ timeout: 30_000 });
  await importForm.getByLabel('通道', { exact: true }).selectOption('tax_invoice_list');
  await importForm.getByLabel('模板版本', { exact: true }).selectOption({
    label: `${templateName} · v1`,
  });
  await importForm.getByLabel('文件名（.csv）', { exact: true }).fill(filename);
  await importForm.getByLabel(/^幂等键/).fill(idempotency);
  await importForm.getByLabel(/^CSV 文本内容/).fill(csv);
  await importForm.getByRole('button', { name: '登记导入任务', exact: true }).click();
  await expect(page.locator('.cn-panel .dw-notice')).toContainText(
    `导入任务已创建：${filename}`,
    { timeout: 30_000 },
  );
  const importDetail = page
    .locator('.lw-section')
    .filter({ has: page.getByRole('heading', { name: '导入任务详情', exact: true }) });
  await expect(importDetail).toContainText('文件 SHA-256');
  await expect(importDetail).toContainText(`幂等键`);
  await expect(importDetail).toContainText(idempotency);
  await expect(importDetail).toContainText(`0001:${validNumber}`);
  await expect(importDetail).toContainText('日期不正确，请核对月份和日是否存在');
  await expect(importDetail).toContainText('该导入任务的错误行（1）');
  await page.screenshot({ path: `${output}/03-import-detail.png`, fullPage: true });

  // 4. 错误处理：查看错误行，按适配器契约更正开票日期并重试登记成功。
  await tab(page, '错误处理').click();
  const errorRow = page
    .locator('.lw-table tbody tr')
    .filter({ hasText: '日期不正确，请核对月份和日是否存在' });
  await expect(errorRow).toHaveCount(1, { timeout: 30_000 });
  await errorRow.getByRole('button', { name: '查看并处理', exact: true }).click();
  const errorDetail = page
    .locator('.lw-section')
    .filter({ has: page.getByRole('heading', { name: '错误处理', exact: true }) });
  await expect(errorDetail).toContainText('错误代码 / 信息');
  await errorDetail.getByLabel('更正值（JSON 对象）', { exact: true }).fill(
    '{"invoice_date":"2026-10-16"}',
  );
  await errorDetail.getByRole('button', { name: '重试并更正', exact: true }).click();
  await expect(page.locator('.cn-panel .dw-notice')).toContainText(
    /更正成功并已登记（第 2 次尝试）/,
    { timeout: 30_000 },
  );
  await expect(errorDetail).toContainText('已解决');
  await expect(errorDetail).not.toContainText('未解决（原始文件、原始行数据与错误信息保留）');
  await page.screenshot({ path: `${output}/04-error-retried.png`, fullPage: true });

  // 5. 审计日志：模板登记、导入创建与完成、错误重试事件均可追溯。
  await tab(page, '审计日志').click();
  const audit = page
    .locator('.lw-section')
    .filter({ has: page.getByRole('heading', { name: '连接器审计日志', exact: true }) });
  const auditSection = (await audit.count())
    ? audit
    : page.locator('.lw-section').filter({ hasText: '只追加审计事件' });
  await expect(auditSection).toContainText('登记模板版本', { timeout: 30_000 });
  await expect(auditSection).toContainText('创建导入任务');
  await expect(auditSection).toContainText('重试错误行');
  await page.screenshot({ path: `${output}/05-audit.png`, fullPage: true });

  // 6. 概览回看：错误已解决、导入行计数与服务端事实一致。
  await tab(page, '通道与概览').click();
  await expect(page.getByRole('heading', { name: '导入与错误概览', exact: true })).toBeVisible({
    timeout: 30_000,
  });
  await expect(metricCard('待处理错误')).toContainText('0');
  await expect(metricCard('导入任务')).toContainText('1');
  await page.screenshot({ path: `${output}/06-overview-after.png`, fullPage: true });
});
