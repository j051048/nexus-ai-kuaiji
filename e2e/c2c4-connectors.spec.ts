import { expect, test, type Page } from '@playwright/test';
import { mkdirSync } from 'node:fs';
import { seedBookId, selectSeedBook } from './seed-book';
import { choosePersona } from './ui-navigation';

test.setTimeout(240_000);
const output = 'tmp_test/c2c4-connectors';

function traceApi(page: Page) {
  page.on('response', (response) => {
    if (new URL(response.url()).pathname.startsWith('/api/') && response.status() >= 400) {
      console.log(
        '[C2C4 api error]',
        response.status(),
        response.request().method(),
        response.url(),
      );
    }
  });
  page.on('console', (message) => {
    if (message.type() === 'error') console.log('[C2C4 console]', message.text());
  });
}

async function openConnectors(page: Page) {
  await page.goto('/workspace/documents', { waitUntil: 'domcontentloaded' });
  await choosePersona(page, 'accountant');
  await expect(page.getByRole('heading', { name: '业务单据', exact: true })).toBeVisible({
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

function importForm(page: Page) {
  return page
    .locator('.lw-section')
    .filter({ has: page.getByRole('heading', { name: '登记导入任务', exact: true }) });
}

function importDetail(page: Page) {
  return page
    .locator('.lw-section')
    .filter({ has: page.getByRole('heading', { name: '导入任务详情', exact: true }) });
}

test('C2–C4 连接器业务联动：出管付款台账、银行回单精确匹配、泛微 OA 异常与异常池', async ({
  page,
  request,
}) => {
  test.setTimeout(240_000);
  await page.setViewportSize({ width: 1366, height: 1000 });
  traceApi(page);
  mkdirSync(output, { recursive: true });
  const stamp = Date.now();

  const paymentHeader =
    '付款单号,供应商名称,供应商编码,收款账户,付款金额,付款日期,发票状态,发票号码,发票金额,预算编码,预算金额,核算科目编码,对方科目编码,来源链接';
  const paymentOk = `FK-E2E-${stamp},合成供应商,SUP-1,6222 0001,100.00,2026-10-15,已核验,FP-001,100.00,YS-01,100.00,6602,1002,https://example.test/oa/fk-e2e`;
  const paymentMissingMapping = `FK-E2E-BAD-${stamp},合成供应商,,,50.00,2026-10-16,none,,,FP-002,,,,`;
  const statementHeader = '账号,流水号,交易日期,收付方向,发生金额,余额,对方户名,摘要';
  const statementSerial = `BS-E2E-${stamp}`;
  const statementRow = `62220001,${statementSerial},2026-10-15,收入,500.00,1000.00,合成客户甲,货款`;
  const receiptHeader = '账号,流水号,交易日期,收付方向,回单金额,对方户名,回单编号';
  const receiptExact = `62220001,${statementSerial},2026-10-15,收入,500.00,合成客户甲,HD-E2E-1`;
  const receiptManualSerial = `BS-E2E-999-${stamp}`;
  const receiptManual = `62220001,${receiptManualSerial},2026-10-16,支出,80.00,合成供应商乙,HD-E2E-2`;
  const approvalHeader = '审批单号,申请人,部门,审批金额,提交日期,审批日期,审批状态,事由';
  const approvalNo = `SP-E2E-${stamp}`;
  const approvalRow = `${approvalNo},张合成,财务部,100.00,2026-10-01,2026-10-02,已通过,付款审批`;
  const oaHeader =
    '付款单号,审批单号,供应商名称,供应商编码,收款账户,付款金额,付款日期,发票状态,发票号码,发票金额,预算编码,预算金额,核算科目编码,对方科目编码,来源链接';
  const oaMismatch = `FK-OA-MIS-${stamp},${approvalNo},合成供应商,SUP-1,,200.00,2026-10-15,none,,,YS-01,200.00,6602,1002,`;

  await openConnectors(page);
  // 共享库可能已有别的公司/期间账套；必须使用演示账套，才能保证会计有该账套复核权限。
  await selectSeedBook(page, await seedBookId(request));
  await expect(page.getByRole('heading', { name: '连接器', exact: true })).toBeVisible({
    timeout: 30_000,
  });

  // 1. 通道与概览：新增出管/银行/泛微 OA 通道卡片，全部为模板登记+业务联动模式，不虚构外部接口回执。
  await expect(page.locator('.cn-card').filter({ hasText: '出管合同' }).first()).toBeVisible({
    timeout: 30_000,
  });
  await expect(page.locator('.cn-card').filter({ hasText: '出管付款台账' }).first()).toBeVisible();
  await expect(page.locator('.cn-card').filter({ hasText: '银行流水' }).first()).toBeVisible();
  await expect(page.locator('.cn-card').filter({ hasText: '银行回单' }).first()).toBeVisible();
  await expect(
    page.locator('.cn-card').filter({ hasText: '泛微 OA 已付款清单' }).first(),
  ).toBeVisible();
  await expect(
    page.locator('.cn-card').filter({ hasText: '泛微 OA 审批结果' }).first(),
  ).toBeVisible();
  await page.screenshot({ path: `${output}/01-overview-channels.png`, fullPage: true });

  // 2. 出管付款台账导入：通道要求指定账套，导入 1 条合法行与 1 条缺科目映射行。
  await tab(page, '导入任务').click();
  const form = importForm(page);
  await expect(form).toBeVisible({ timeout: 30_000 });
  await form.getByLabel('通道', { exact: true }).selectOption('chuguan_payment');
  const bookSelect = form.getByLabel('账套', { exact: true });
  await expect(bookSelect).toBeVisible();
  await expect(bookSelect).not.toHaveValue('');
  await form.getByLabel('同步方式', { exact: true }).selectOption('incremental');
  await form.getByLabel('文件名（.csv）', { exact: true }).fill(`出管付款台账-${stamp}.csv`);
  await form.getByLabel(/^幂等键/).fill(`e2e-c2c4-payment-${stamp}`);
  await form
    .getByLabel(/^CSV 文本内容/)
    .fill([paymentHeader, paymentOk, paymentMissingMapping].join('\n'));
  await form.getByRole('button', { name: '登记导入任务', exact: true }).click();
  await expect(page.locator('.cn-panel .dw-notice')).toContainText(
    `导入任务已创建：出管付款台账-${stamp}.csv`,
    { timeout: 30_000 },
  );
  const payDetail = importDetail(page);
  await expect(payDetail).toContainText('同步方式');
  await expect(payDetail).toContainText('日增量');
  await expect(payDetail).toContainText('缺少核算科目映射');
  await expect(payDetail).not.toContainText('该导入任务的错误行');
  await page.screenshot({ path: `${output}/02-chuguan-payment-detail.png`, fullPage: true });

  // 3. 业务登记与匹配：出管付款台账行已关联付款台账（payment_ledger/linked）。
  await tab(page, '业务登记与匹配').click();
  await expect(page.getByRole('heading', { name: '业务登记记录', exact: true })).toBeVisible({
    timeout: 30_000,
  });
  const recordsSection = page
    .locator('.lw-section')
    .filter({ has: page.getByRole('heading', { name: '业务登记记录', exact: true }) });
  await recordsSection.getByLabel('通道', { exact: true }).selectOption('chuguan_payment');
  const paymentRow = recordsSection.locator('tbody tr').filter({ hasText: `FK-E2E-${stamp}` });
  await expect(paymentRow).toHaveCount(1, { timeout: 30_000 });
  await expect(paymentRow).toContainText('payment_ledger');
  await expect(paymentRow).toContainText('linked');
  await page.screenshot({ path: `${output}/03-payment-record-linked.png`, fullPage: true });

  // 4. 银行流水与回单：先落流水行，再导入精确匹配回单与未匹配回单。
  await tab(page, '导入任务').click();
  await expect(form).toBeVisible({ timeout: 30_000 });
  await form.getByLabel('通道', { exact: true }).selectOption('bank_statement');
  await expect(form.getByLabel('账套', { exact: true })).not.toHaveValue('');
  await form.getByLabel('文件名（.csv）', { exact: true }).fill(`银行流水-${stamp}.csv`);
  await form.getByLabel(/^幂等键/).fill(`e2e-c2c4-statement-${stamp}`);
  await form.getByLabel(/^CSV 文本内容/).fill([statementHeader, statementRow].join('\n'));
  const statementBook = await form.getByLabel('账套', { exact: true }).inputValue();
  await form.getByRole('button', { name: '登记导入任务', exact: true }).click();
  await expect(page.locator('.cn-panel .dw-notice')).toContainText(
    `导入任务已创建：银行流水-${stamp}.csv`,
    { timeout: 30_000 },
  );
  await expect(importDetail(page)).toContainText('银行流水');

  await form.getByLabel('通道', { exact: true }).selectOption('bank_receipt');
  // 共享 E2E 库可能有几十本账套；回单必须和流水落在同一账套，不能按选项序号猜。
  await form.getByLabel('账套', { exact: true }).selectOption(statementBook);
  await form.getByLabel('文件名（.csv）', { exact: true }).fill(`银行回单-${stamp}.csv`);
  await form.getByLabel(/^幂等键/).fill(`e2e-c2c4-receipt-${stamp}`);
  await form
    .getByLabel(/^CSV 文本内容/)
    .fill([receiptHeader, receiptExact, receiptManual].join('\n'));
  await form.getByRole('button', { name: '登记导入任务', exact: true }).click();
  await expect(page.locator('.cn-panel .dw-notice')).toContainText(
    `导入任务已创建：银行回单-${stamp}.csv`,
    { timeout: 30_000 },
  );
  const receiptDetail = importDetail(page);
  await expect(receiptDetail).toContainText('回单未能自动匹配');
  await expect(receiptDetail).toContainText('no_candidate');
  await page.screenshot({ path: `${output}/04-bank-receipt-detail.png`, fullPage: true });

  // 5. 银行回单匹配视图：五字段精确匹配标记为 matched，未匹配转人工并挂接异常池。
  await tab(page, '业务登记与匹配').click();
  await page
    .getByRole('group', { name: '业务登记与匹配', exact: true })
    .getByRole('button', { name: '银行回单匹配', exact: true })
    .click();
  const matchesSection = page
    .locator('.lw-section')
    .filter({ has: page.getByRole('heading', { name: '银行回单匹配', exact: true }) });
  await expect(matchesSection).toBeVisible({ timeout: 30_000 });
  const exactRow = matchesSection
    .locator('tbody tr')
    .filter({ hasText: `62220001|${statementSerial}` });
  await expect(exactRow).toHaveCount(1, { timeout: 30_000 });
  await expect(exactRow).toContainText('精确匹配', { timeout: 30_000 });
  await expect(exactRow).toContainText('500.00');
  const manualRow = matchesSection
    .locator('tbody tr')
    .filter({ hasText: `62220001|${receiptManualSerial}` });
  await expect(manualRow).toHaveCount(1, { timeout: 30_000 });
  await expect(manualRow).toContainText('待人工处理');
  await expect(manualRow).toContainText('no_candidate');
  await expect(manualRow.getByRole('button', { name: '查看异常处理', exact: true })).toBeVisible();
  await matchesSection.getByLabel('匹配状态', { exact: true }).selectOption('manual');
  await expect(
    matchesSection.locator('tbody tr').filter({ hasText: `62220001|${receiptManualSerial}` }),
  ).toHaveCount(1, { timeout: 30_000 });
  await expect(
    matchesSection.locator('tbody tr').filter({ hasText: `62220001|${statementSerial}` }),
  ).toHaveCount(0);
  await page.screenshot({ path: `${output}/05-bank-matches.png`, fullPage: true });

  // 6. 泛微 OA：审批结果导入后，已付款清单金额不一致进入异常池；缺审批单号行被拒绝并留错误回执。
  await tab(page, '导入任务').click();
  await expect(form).toBeVisible({ timeout: 30_000 });
  await form.getByLabel('通道', { exact: true }).selectOption('weaver_oa_approval');
  await form.getByLabel('文件名（.csv）', { exact: true }).fill(`OA审批-${stamp}.csv`);
  await form.getByLabel(/^幂等键/).fill(`e2e-c2c4-approval-${stamp}`);
  await form.getByLabel(/^CSV 文本内容/).fill([approvalHeader, approvalRow].join('\n'));
  await form.getByRole('button', { name: '登记导入任务', exact: true }).click();
  await expect(page.locator('.cn-panel .dw-notice')).toContainText(
    `导入任务已创建：OA审批-${stamp}.csv`,
    { timeout: 30_000 },
  );

  await form.getByLabel('通道', { exact: true }).selectOption('weaver_oa_paid');
  await expect(form.getByLabel('账套', { exact: true })).not.toHaveValue('');
  await form.getByLabel('文件名（.csv）', { exact: true }).fill(`OA已付款-${stamp}.csv`);
  await form.getByLabel(/^幂等键/).fill(`e2e-c2c4-oa-paid-${stamp}`);
  await form.getByLabel(/^CSV 文本内容/).fill([oaHeader, oaMismatch].join('\n'));
  await form.getByRole('button', { name: '登记导入任务', exact: true }).click();
  await expect(page.locator('.cn-panel .dw-notice')).toContainText(
    `导入任务已创建：OA已付款-${stamp}.csv`,
    { timeout: 30_000 },
  );
  const oaDetail = importDetail(page);
  await expect(oaDetail).toContainText('OA 审批金额');
  await expect(oaDetail).toContainText('不一致');
  await page.screenshot({ path: `${output}/06-oa-paid-mismatch.png`, fullPage: true });

  const oaMissingApproval = `FK-OA-NOAP-${stamp},,合成供应商,SUP-1,,100.00,2026-10-15,none,,,YS-01,100.00,6602,1002,`;
  await form.getByLabel('文件名（.csv）', { exact: true }).fill(`OA已付款缺审批-${stamp}.csv`);
  await form.getByLabel(/^幂等键/).fill(`e2e-c2c4-oa-paid-missing-${stamp}`);
  await form.getByLabel(/^CSV 文本内容/).fill([oaHeader, oaMissingApproval].join('\n'));
  await form.getByRole('button', { name: '登记导入任务', exact: true }).click();
  await expect(page.locator('.cn-panel .dw-notice')).toContainText(
    `导入任务已创建：OA已付款缺审批-${stamp}.csv`,
    { timeout: 30_000 },
  );
  const missingDetail = importDetail(page);
  await expect(missingDetail).toContainText('审批单号不能为空');
  await expect(missingDetail).toContainText('该导入任务的错误行（1）');
  await page.screenshot({ path: `${output}/07-oa-missing-approval.png`, fullPage: true });

  // 7. 异常池：来源异常均由连接器写入并保持未解决状态，未被静默关闭。
  await page
    .getByRole('navigation', { name: '台账分区', exact: true })
    .getByRole('button', { name: '异常池', exact: true })
    .click();
  await expect(page.getByRole('heading', { name: '异常池', exact: true })).toBeVisible({
    timeout: 30_000,
  });
  const pool = page.locator('.ep-panel');
  await expect(
    pool.locator('.ep-table tbody tr').filter({ hasText: '银行回单' }).first(),
  ).toBeVisible({
    timeout: 30_000,
  });
  await expect(
    pool.locator('.ep-table tbody tr').filter({ hasText: '泛微 OA 已付款清单' }).first(),
  ).toBeVisible();
  await expect(
    pool.locator('.ep-table tbody tr').filter({ hasText: '出管付款台账' }).first(),
  ).toBeVisible();
  await page.screenshot({
    path: `${output}/08-exception-pool-connector-items.png`,
    fullPage: true,
  });
});
