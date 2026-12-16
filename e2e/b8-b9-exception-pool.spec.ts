import { expect, test, type Page } from '@playwright/test';
import { mkdirSync } from 'node:fs';
import { choosePersona } from './ui-navigation';

test.setTimeout(240_000);
const output = 'tmp_test/b8-b9-exception-pool';

function traceApi(page: Page) {
  page.on('response', (response) => {
    if (new URL(response.url()).pathname.startsWith('/api/') && response.status() >= 400) {
      console.log(
        '[B8B9 api error]',
        response.status(),
        response.request().method(),
        response.url(),
      );
    }
  });
  page.on('console', (message) => {
    if (message.type() === 'error') console.log('[B8B9 console]', message.text());
  });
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

async function waitDocuments(page: Page) {
  await expect(page.getByRole('heading', { name: '单据工作台', exact: true })).toBeVisible({
    timeout: 30_000,
  });
  const book = page.getByLabel('当前账套');
  await expect(book).toBeEnabled({ timeout: 30_000 });
  await expect(book.locator('option')).not.toHaveCount(0);
}

async function createDraftWithException(page: Page, summary: string): Promise<string> {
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
  await expect(page.locator('.dw-detail')).toBeVisible();
  return documentNo;
}

async function openPoolSection(page: Page) {
  await page
    .getByRole('navigation', { name: '台账分区', exact: true })
    .getByRole('button', { name: '异常池', exact: true })
    .click();
  await expect(page.getByRole('heading', { name: '异常池', exact: true })).toBeVisible({
    timeout: 30_000,
  });
}

async function openMetricsSection(page: Page) {
  await page
    .getByRole('navigation', { name: '台账分区', exact: true })
    .getByRole('button', { name: '自动化指标', exact: true })
    .click();
  await expect(page.getByRole('heading', { name: '自动化指标', exact: true })).toBeVisible({
    timeout: 30_000,
  });
}

function poolRow(page: Page, text: string) {
  return page.locator('.ep-table tbody tr').filter({ hasText: text });
}

test('B8/B9 异常池：汇聚、分派、认领、处理、解决、重开与自动化指标口径展示', async ({ page }) => {
  test.setTimeout(240_000);
  await page.setViewportSize({ width: 1366, height: 1000 });
  traceApi(page);
  mkdirSync(output, { recursive: true });
  const stamp = Date.now();
  const summary = `B8 异常池来源 ${stamp}`;
  const exceptionReason = '金额或科目不一致，待核对';
  const manualTitle = `人工登记：银行回单缺失 ${stamp}`;

  await page.goto('/workspace/documents', { waitUntil: 'domcontentloaded' });
  await choosePersona(page, 'accountant');
  await waitDocuments(page);

  // 1. 真实单据异常：新建草稿并登记异常原因，再提交复核（提供 submitted 事件与异常记录两类事实）。
  const documentNo = await createDraftWithException(page, summary);
  const exceptionBlock = page.locator('#dw-exceptions');
  await exceptionBlock.getByLabel('异常类别').selectOption('amount_mismatch');
  await exceptionBlock.getByLabel('异常原因').fill(exceptionReason);
  await exceptionBlock.getByRole('button', { name: '登记异常原因', exact: true }).click();
  await expect(exceptionBlock.getByRole('status')).toContainText('异常原因已登记');
  await page.getByRole('button', { name: '提交复核', exact: true }).click();
  await expect(page.locator('.dw-notice').filter({ hasText: '已提交复核' })).toBeVisible({
    timeout: 30_000,
  });

  // 2. 异常池：同步汇聚单据异常来源。
  await openPoolSection(page);
  await page.getByRole('button', { name: '同步异常来源', exact: true }).click();
  await expect(page.locator('.ep-panel > .dw-notice')).toContainText(
    /异常来源已同步：新增 \d+ 项/,
    { timeout: 30_000 },
  );
  const row = poolRow(page, documentNo);
  await expect(row).toHaveCount(1, { timeout: 30_000 });
  await expect(row).toContainText('单据异常');
  await expect(row).toContainText('金额或科目不一致');
  await expect(row).toContainText('待处理');
  await expect(page.locator('.ep-counts')).toContainText('未解决 1');
  await page.screenshot({ path: `${output}/01-pool-list.png`, fullPage: true });

  // 3. 详情可追溯到原单据。
  await row.getByRole('button', { name: '查看处理', exact: true }).click();
  const detail = page.locator('.ep-detail');
  await expect(detail).toBeVisible({ timeout: 30_000 });
  await expect(detail.getByRole('heading', { name: '异常详情', exact: true })).toBeVisible();
  await expect(detail).toContainText(`单据异常：金额或科目不一致（${documentNo}）`);
  await expect(detail).toContainText('单据异常记录');
  await expect(detail.locator('.ep-traces')).toContainText(documentNo);
  await expect(detail.locator('.ep-sources')).toContainText(exceptionReason);
  await page.screenshot({ path: `${output}/02-pool-detail.png`, fullPage: true });

  await detail.getByRole('button', { name: '打开原单据', exact: true }).click();
  await expect(page.getByRole('heading', { name: '单据工作台', exact: true })).toBeVisible({
    timeout: 30_000,
  });
  const sourceDetail = page.locator('.dw-detail');
  await expect(sourceDetail).toContainText(summary, { timeout: 30_000 });
  await expect(sourceDetail).toContainText(documentNo);
  await expect(page.locator('.dw-events')).toContainText('登记异常');
  await page.screenshot({ path: `${output}/03-original-document.png`, fullPage: true });

  // 4. 回到异常池：认领 → 分派 → 开始处理 → 备注 → 解决 → 重新打开，全程显式审计。
  await openPoolSection(page);
  const rowAgain = poolRow(page, documentNo);
  await expect(rowAgain).toHaveCount(1, { timeout: 30_000 });
  await rowAgain.getByRole('button', { name: '查看处理', exact: true }).click();
  const poolDetail = page.locator('.ep-detail');
  await expect(poolDetail).toContainText('异常详情');
  await expect(poolDetail.getByRole('button', { name: '认领异常', exact: true })).toBeVisible({
    timeout: 30_000,
  });

  await poolDetail.getByRole('button', { name: '认领异常', exact: true }).click();
  await expect(poolDetail.locator('.dw-notice')).toContainText('已认领异常');
  await expect(poolDetail.locator('.ep-meta')).toContainText('已认领');

  const assigneeSelect = poolDetail.getByLabel('分派给');
  const assigneeName = (await assigneeSelect.locator('option').nth(1).innerText()).trim();
  expect(assigneeName).not.toBe('');
  await assigneeSelect.selectOption({ index: 1 });
  await poolDetail.getByLabel('分派优先级').selectOption('high');
  await poolDetail.getByLabel('分派要求完成时间').fill('2026-12-20');
  await poolDetail.getByRole('button', { name: '分派异常', exact: true }).click();
  await expect(poolDetail.locator('.dw-notice')).toContainText('已分派异常');
  await expect(poolDetail.locator('.ep-meta')).toContainText(assigneeName);
  await expect(poolDetail.locator('.ep-meta')).toContainText('高');
  await page.screenshot({ path: `${output}/04-assigned.png`, fullPage: true });

  await poolDetail.getByRole('button', { name: '开始处理', exact: true }).click();
  await expect(poolDetail.locator('.dw-notice')).toContainText('已开始处理异常');
  await expect(poolDetail.locator('.ep-meta')).toContainText('处理中');

  await poolDetail.getByLabel('处理备注').fill('已联系业务补开发票并核对金额');
  await poolDetail.getByRole('button', { name: '添加备注', exact: true }).click();
  await expect(poolDetail.locator('.dw-notice')).toContainText('处理备注已添加');
  await expect(poolDetail.locator('.ep-events')).toContainText('已联系业务补开发票并核对金额');

  await poolDetail.getByLabel('解决代码').selectOption('fixed');
  await poolDetail.getByLabel('解决说明').fill('发票已补齐，金额核对一致');
  await poolDetail.getByRole('button', { name: '解决异常', exact: true }).click();
  await expect(poolDetail.locator('.dw-notice')).toContainText('异常已解决');
  await expect(poolDetail.locator('.ep-meta')).toContainText('已解决');
  await expect(poolDetail.locator('.ep-meta')).toContainText('已修复');
  await expect(poolDetail.locator('.ep-meta')).toContainText('发票已补齐，金额核对一致');
  await page.screenshot({ path: `${output}/05-resolved.png`, fullPage: true });

  await poolDetail.getByLabel('重新打开原因').fill('复核发现附件仍缺失');
  await poolDetail.getByRole('button', { name: '重新打开异常', exact: true }).click();
  await expect(poolDetail.locator('.dw-notice')).toContainText('异常已重新打开');
  await expect(poolDetail.locator('.ep-meta')).toContainText('待处理');
  await expect(poolDetail.locator('.ep-events')).toContainText('复核发现附件仍缺失');

  // 5. 人工登记：过去的要求完成时间触发超时（SLA 逾期），未解决项保留在池中。
  const manual = page.getByRole('region', { name: '人工登记异常', exact: true });
  await manual.getByLabel('异常标题').fill(manualTitle);
  await manual.getByLabel('异常分类').selectOption('source_missing');
  await manual.getByLabel('严重程度').selectOption('blocking');
  await manual.getByLabel('优先级').selectOption('high');
  await manual.getByLabel('要求完成时间').fill('2020-01-01');
  await manual.getByLabel('来源说明').fill('银行回单核对（合成测试数据）');
  await manual.getByLabel('异常说明').fill('回单缺失，待补录');
  await manual.getByRole('button', { name: '登记异常', exact: true }).click();
  await expect(page.locator('.ep-panel > .dw-notice')).toContainText(`异常已登记：${manualTitle}`);
  await expect(poolDetail.locator('h4')).toContainText(manualTitle);
  await expect(poolDetail.locator('.ep-meta')).toContainText('已超期');
  await expect(poolDetail).toContainText('人工登记');
  const manualRow = poolRow(page, manualTitle);
  await expect(manualRow).toHaveCount(1, { timeout: 30_000 });
  await expect(manualRow).toContainText('已超期');
  await expect(manualRow).toContainText('阻断');
  await expect(page.locator('.ep-counts')).toContainText(/已超期 [1-9]/);
  await page.screenshot({ path: `${output}/06-manual-overdue.png`, fullPage: true });

  // 6. 自动化指标：五类固定口径、分组、口径定义与埋点观测说明。
  await openMetricsSection(page);
  await expect(page.locator('.ep-metrics-meta')).toContainText('Asia/Shanghai', {
    timeout: 30_000,
  });
  const cards = page.locator('.ep-metric-card');
  await expect(cards).toHaveCount(5);
  await expect(cards.filter({ hasText: '直通率' })).toContainText('分子');
  await expect(cards.filter({ hasText: '直通率' })).toContainText('分母');
  await expect(cards.filter({ hasText: '异常率' })).toContainText('分子');
  await expect(cards.filter({ hasText: '人工处理分钟' })).toContainText('覆盖');
  await expect(cards.filter({ hasText: '待处理量' })).toContainText('异常池未解决');
  await expect(cards.filter({ hasText: '超时数' })).toContainText('已超期且未解决');

  const panelText = await page.locator('.ep-panel').innerText();
  const submittedMatch = panelText.match(/窗口内提交 (\d+) 张/);
  expect(submittedMatch).not.toBeNull();
  expect(Number(submittedMatch?.[1] ?? '0')).toBeGreaterThanOrEqual(1);
  expect(panelText).toContain('单据事件时间（UTC ISO8601）');
  expect(panelText).toContain('直通率');
  expect(panelText).toContain('异常率');

  await expect(page.getByRole('table', { name: '指标口径定义', exact: true })).toBeVisible();
  await expect(page.getByRole('table', { name: '指标口径定义', exact: true })).toContainText(
    '统计窗口内提交且未经驳回',
  );
  await expect(page.locator('.ep-telemetry')).toContainText('埋点观测（不参与指标计算）');
  await expect(page.locator('.ep-telemetry')).toContainText('窗口内埋点事件数：');
  await expect(page.locator('.ep-telemetry')).toContainText('埋点缺失或失败不影响指标与业务');
  await expect(
    page.locator('.ep-panel .ep-group-block').filter({ hasText: '按期间' }),
  ).toBeVisible();
  await page.screenshot({ path: `${output}/07-metrics.png`, fullPage: true });

  // 7. 期间筛选可清空，全期间下仍然只展示服务端返回值。
  await page.getByLabel('指标期间').fill('');
  await page.getByRole('button', { name: '查询指标', exact: true }).click();
  await expect(page.locator('.ep-metrics-meta')).toBeVisible();
  await expect(page.locator('.ep-metric-card')).toHaveCount(5);
  await expect(page.locator('.ep-panel')).toContainText('范围内单据');
  await page.screenshot({ path: `${output}/08-metrics-all-periods.png`, fullPage: true });

  // 8. 保持未解决的人工异常不会被静默关闭：重新进入异常池仍在列表中。
  await openPoolSection(page);
  await expect(poolRow(page, manualTitle)).toHaveCount(1, { timeout: 30_000 });
  await expect(poolRow(page, manualTitle)).toContainText('待处理');
});
