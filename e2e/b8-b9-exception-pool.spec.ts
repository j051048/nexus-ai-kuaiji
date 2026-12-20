import { expect, test, type Page } from '@playwright/test';
import { mkdirSync } from 'node:fs';
import { choosePersona } from './ui-navigation';
import { seedBookId, selectSeedBook } from './seed-book';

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

async function openDocumentsSection(page: Page) {
  await page
    .getByRole('navigation', { name: '台账分区', exact: true })
    .getByRole('button', { name: '业务单据', exact: true })
    .click();
  await expect(page.getByRole('heading', { name: '业务单据', exact: true })).toBeVisible({
    timeout: 30_000,
  });
  const book = page.locator('.dw-book select');
  await expect(book).toBeEnabled({ timeout: 30_000 });
  await expect(book.locator('option')).not.toHaveCount(0);
}

async function waitDocuments(page: Page) {
  await expect(page.getByRole('heading', { name: '业务单据', exact: true })).toBeVisible({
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
  await expect(page.locator('.ep-book-select select')).toBeEnabled({ timeout: 30_000 });
  await expect(page.locator('.ep-counts')).toContainText('统计时刻', { timeout: 30_000 });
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

interface PoolCounts {
  total: number;
  open: number;
  overdue: number;
  mine: number;
}

async function readPoolCounts(page: Page): Promise<PoolCounts> {
  await expect(page.locator('.ep-counts')).toContainText('统计时刻', { timeout: 30_000 });
  const text = await page.locator('.ep-counts').innerText();
  const match = text.match(/共 (\d+) 项 · 未解决 (\d+) · 已超期 (\d+) · 分派给我 (\d+)/);
  expect(match, `异常统计格式不符：${text}`).not.toBeNull();
  return {
    total: Number(match![1]),
    open: Number(match![2]),
    overdue: Number(match![3]),
    mine: Number(match![4]),
  };
}

async function syncPoolSources(page: Page) {
  await expect(page.locator('.ep-counts')).toContainText('统计时刻', { timeout: 30_000 });
  const synced = page.waitForResponse((response) => {
    const url = new URL(response.url());
    return response.request().method() === 'POST' && url.pathname.endsWith('/exception-pool/sync');
  });
  const refreshed = page.waitForResponse((response) => {
    const url = new URL(response.url());
    return response.request().method() === 'GET' && url.pathname.endsWith('/exception-pool');
  });
  await page.getByRole('button', { name: '同步异常来源', exact: true }).click();
  expect((await synced).ok()).toBe(true);
  expect((await refreshed).ok()).toBe(true);
  await expect(page.locator('.ep-panel > .dw-notice')).toContainText(/异常来源已同步/, {
    timeout: 30_000,
  });
  await expect(page.locator('.ep-counts')).toContainText('统计时刻', { timeout: 30_000 });
}

async function switchPoolBook(page: Page, bookId: string) {
  const select = page.locator('.ep-book-select select');
  if ((await select.inputValue()) === bookId) return;
  const refreshed = page.waitForResponse((response) => {
    const url = new URL(response.url());
    return response.request().method() === 'GET' && url.pathname.endsWith('/exception-pool');
  });
  await select.selectOption(bookId);
  expect((await refreshed).ok()).toBe(true);
  await expect(page.locator('.ep-counts')).toContainText('统计时刻', { timeout: 30_000 });
}

test('B8/B9 异常池：汇聚、分派、认领、处理、解决、重开与自动化指标口径展示', async ({
  page,
  request,
}) => {
  test.setTimeout(240_000);
  await page.setViewportSize({ width: 1366, height: 1000 });
  traceApi(page);
  mkdirSync(output, { recursive: true });
  const stamp = Date.now();
  const dueDate = new Date(stamp + 7 * 24 * 60 * 60 * 1000).toISOString().slice(0, 10);
  const summary = `B8 异常池来源 ${stamp}`;
  const exceptionReason = '金额或科目不一致，待核对';
  const manualTitle = `人工登记：银行回单缺失 ${stamp}`;

  await page.goto('/workspace/documents', { waitUntil: 'domcontentloaded' });
  await choosePersona(page, 'accountant');
  await waitDocuments(page);
  const seedBook = await seedBookId(request);
  await selectSeedBook(page, seedBook);

  // 0. 先同步并记录当前账套的既有异常池基线，同时记录另一企业账套的基线：
  //    同库前置用例（如 B4）可能已留下未解决异常，本用例只断言自身操作带来的精确增量，
  //    不依赖“池内只有本用例数据”，也不放宽跨企业/跨账套不可见的边界校验。
  await openPoolSection(page);
  await syncPoolSources(page);
  const baseline = await readPoolCounts(page);
  const bookSelect = page.locator('.ep-book-select select');
  const currentBookId = seedBook;
  const bookOptions = await bookSelect.locator('option').evaluateAll((nodes) =>
    nodes.map((node) => ({
      value: (node as HTMLOptionElement).value,
      label: (node.textContent ?? '').trim(),
    })),
  );
  const currentLabel = bookOptions.find((option) => option.value === currentBookId)?.label ?? '';
  const otherCompanyBook = bookOptions.find(
    (option) =>
      option.value !== currentBookId &&
      option.label.split(' · ')[0] !== currentLabel.split(' · ')[0],
  );
  expect(otherCompanyBook, '应存在另一企业的可访问账套以验证跨企业隔离').toBeTruthy();
  await switchPoolBook(page, otherCompanyBook!.value);
  const otherBaseline = await readPoolCounts(page);
  await switchPoolBook(page, currentBookId);
  expect(await readPoolCounts(page)).toEqual(baseline);
  await openDocumentsSection(page);
  await waitDocuments(page);
  await selectSeedBook(page, seedBook);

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
  await syncPoolSources(page);
  const row = poolRow(page, documentNo);
  await expect(row).toHaveCount(1, { timeout: 30_000 });
  await expect(row).toContainText('单据异常');
  await expect(row).toContainText('金额或科目不一致');
  await expect(row).toContainText('待处理');
  const afterOwnSync = await readPoolCounts(page);
  expect(afterOwnSync).toEqual({
    ...baseline,
    total: baseline.total + 1,
    open: baseline.open + 1,
  });
  await expect(page.locator('.ep-counts')).toContainText(`共 ${baseline.total + 1} 项`);
  await expect(page.locator('.ep-counts')).toContainText(`未解决 ${baseline.open + 1}`);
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
  await expect(page.getByRole('heading', { name: '业务单据', exact: true })).toBeVisible({
    timeout: 30_000,
  });
  await selectSeedBook(page, seedBook);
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
  await poolDetail.getByLabel('分派要求完成时间').fill(dueDate);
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
  await expect(poolRow(page, documentNo)).toContainText('待处理', { timeout: 30_000 });
  await expect.poll(async () => (await readPoolCounts(page)).open).toBe(afterOwnSync.open);
  const beforeManual = await readPoolCounts(page);
  expect(beforeManual).toEqual(afterOwnSync);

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
  await expect.poll(async () => (await readPoolCounts(page)).total).toBe(beforeManual.total + 1);
  const afterManual = await readPoolCounts(page);
  expect(afterManual).toEqual({
    ...beforeManual,
    total: beforeManual.total + 1,
    open: beforeManual.open + 1,
    overdue: beforeManual.overdue + 1,
  });
  await page.screenshot({ path: `${output}/06-manual-overdue.png`, fullPage: true });

  // 6. 自动化指标：v2 全部 11 张指标卡（7 个比率 + 流程历时 + 有效工时 + 待处理量 + 超时数）、
  //    每张比率卡的分子/分母/来源/更新时间、口径定义与埋点观测说明。
  await openMetricsSection(page);
  const meta = page.locator('.ep-metrics-meta');
  await expect(meta).toContainText('Asia/Shanghai', { timeout: 30_000 });
  await expect(meta).toContainText('统计窗口：');
  await expect(meta).toContainText('计算时刻');
  await expect(meta).toContainText('数据来源：单据事件与异常池事实');
  await expect(meta).toContainText('口径版本：');
  const cards = page.locator('.ep-metric-card');
  const expectedLabels = [
    '自动直通率',
    '自动处理率（至强制复核前）',
    '一次通过率',
    '正式完成率',
    '异常率',
    '人工改动率',
    '驳回率',
    '流程历时（分钟）',
    '有效工时（分钟）',
    '待处理量',
    '超时数',
  ];
  await expect(cards).toHaveCount(11);
  await expect(cards.locator('h4')).toHaveText(expectedLabels);
  for (let index = 0; index < 7; index += 1) {
    const card = cards.nth(index);
    await expect(card.locator('h4')).toHaveText(expectedLabels[index]);
    await expect(card).toContainText('分子');
    await expect(card).toContainText('分母');
    await expect(card).toContainText(/分子 \d+ \/ 分母 \d+/);
    await expect(card).toContainText('来源：');
    await expect(card).toContainText('更新时间：');
    await expect(card).not.toContainText('NaN');
    await expect(card).not.toContainText('Infinity');
    await expect(card).not.toContainText('undefined');
  }
  const processCard = cards.nth(7);
  await expect(processCard).toContainText('流程历时（分钟）');
  await expect(processCard).toContainText('覆盖');
  await expect(processCard).toContainText('含等待与隔夜，不等同人工有效工时');
  await expect(processCard).toContainText('来源：');
  await expect(processCard).toContainText('更新时间：');
  const effectiveCard = cards.nth(8);
  await expect(effectiveCard).toContainText('有效工时（分钟）');
  await expect(effectiveCard).toContainText(
    '缺少任务开始/暂停/恢复/完成事件与人工抽样核对证据，有效工时留空',
  );
  await expect(effectiveCard).toContainText('来源：worktime_samples');
  await expect(effectiveCard).toContainText('更新时间：—');
  const pendingCard = cards.nth(9);
  await expect(pendingCard).toContainText('待处理量');
  await expect(pendingCard).toContainText('异常池未解决');
  await expect(pendingCard).toContainText('待复核单据');
  await expect(pendingCard).toContainText('来源：exception_pool_items');
  const pendingText = await pendingCard.innerText();
  const poolOpenMatch = pendingText.match(/异常池未解决 (\d+)/);
  expect(poolOpenMatch).not.toBeNull();
  expect(Number(poolOpenMatch?.[1] ?? '-1')).toBe(afterManual.open);
  const overdueCard = cards.nth(10);
  await expect(overdueCard).toContainText('超时数');
  await expect(overdueCard).toContainText('异常池中已超期且未解决');
  await expect(overdueCard).toContainText('来源：exception_pool_items');
  const overdueText = await overdueCard.innerText();
  const poolOverdueMatch = overdueText.match(/异常池中已超期且未解决 (\d+) 项/);
  expect(poolOverdueMatch).not.toBeNull();
  expect(Number(poolOverdueMatch?.[1] ?? '-1')).toBe(afterManual.overdue);

  const panelText = await page.locator('.ep-panel').innerText();
  const submittedMatch = panelText.match(/窗口内提交 (\d+) 张/);
  expect(submittedMatch).not.toBeNull();
  expect(Number(submittedMatch?.[1] ?? '0')).toBeGreaterThanOrEqual(1);
  expect(panelText).toContain('自动处理');
  expect(panelText).toContain('一次通过');
  expect(panelText).toContain('正式完成');
  expect(panelText).toContain('人工改动');
  expect(panelText).toContain('驳回');
  expect(panelText).toContain('人工全程录入即使零驳回也不计自动直通');
  expect(panelText).toContain('单据事件时间（UTC ISO8601）');
  expect(panelText).toContain('直通率');
  expect(panelText).toContain('异常率');

  const definitions = page.getByRole('table', { name: '指标口径定义', exact: true });
  await expect(definitions).toBeVisible();
  for (const name of expectedLabels) {
    await expect(definitions).toContainText(name);
  }
  await expect(definitions).toContainText('固定包含失败、异常与转人工单据');
  await expect(definitions).toContainText('人工全程录入不算自动处理');
  await expect(definitions).toContainText('出现过 rejected 事件');
  await expect(definitions).toContainText('暂停等待、切后台/闲置超时、并行重叠不计');
  await expect(definitions).toContainText('缺少任务事件与抽样核对证据时留空');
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
  await expect(page.locator('.ep-metrics-meta')).toContainText('期间：全部');
  await expect(page.locator('.ep-metric-card')).toHaveCount(11);
  await expect(page.locator('.ep-metric-card').first()).toContainText(/分子 \d+ \/ 分母 \d+/);
  await expect(page.locator('.ep-panel')).toContainText('范围内单据');
  await page.screenshot({ path: `${output}/08-metrics-all-periods.png`, fullPage: true });

  // 8. 保持未解决的人工异常不会被静默关闭：重新进入异常池仍在列表中。
  await openPoolSection(page);
  await expect(poolRow(page, manualTitle)).toHaveCount(1, { timeout: 30_000 });
  await expect(poolRow(page, manualTitle)).toContainText('待处理');

  // 9. 跨企业/跨账套隔离：切到另一企业的可访问账套后，本用例登记的异常与新增均不可见。
  //    巡检会异步为该账套补充自己的发现，因此总数不要求与切换前的快照完全相等。
  await switchPoolBook(page, otherCompanyBook!.value);
  await expect(poolRow(page, documentNo)).toHaveCount(0);
  await expect(poolRow(page, manualTitle)).toHaveCount(0);
  expect((await readPoolCounts(page)).total).toBeGreaterThanOrEqual(otherBaseline.total);
  await switchPoolBook(page, currentBookId);
  await expect(poolRow(page, documentNo)).toHaveCount(1, { timeout: 30_000 });
  await expect(poolRow(page, manualTitle)).toHaveCount(1, { timeout: 30_000 });
});
