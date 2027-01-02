import { expect, test } from '@playwright/test';
import { pinPersona } from './n04-tax-fixtures';
import { checked, formalFixture } from './formal-fixtures';
import { readFile } from 'node:fs/promises';
import type { APIRequestContext } from '@playwright/test';

async function addExpensePayment(
  request: APIRequestContext,
  f: Awaited<ReturnType<typeof formalFixture>>,
) {
  const { headers, reviewer, book } = f;
  for (const account of f.accounts) {
    await checked(
      await request.post('/api/opening/mappings', {
        headers,
        data: {
          book_id: book.id,
          book_account_code: account.code,
          account_id: account.id,
          account_version: 1,
          reason: '集团核对已付费用，映射期初应付与存款',
        },
      }),
    );
  }
  const csv = Buffer.from(
    '日期,部门,关联方,金额\n2026-10-18,行政部,合成乙单位,8.01\n2026-10-19,行政部,合成乙单位,12.02\n合计,,,20.03',
  );
  const path = '/api/fsc/books/' + book.id + '/original-sheet';
  const upload = async (confirm_fingerprint = '') =>
    checked(
      await request.post(path, {
        headers,
        multipart: {
          recipe: 'management',
          confirm_fingerprint,
          file: { name: '管理费用.csv', mimeType: 'text/csv', buffer: csv },
        },
      }),
      200,
    );
  const { registration: r } = await upload((await upload()).fingerprint);
  await checked(
    await request.post('/api/fsc/imports/' + r.id + '/confirm', {
      headers: reviewer,
      data: { expected_version: 1, expected_fingerprint: r.fingerprint },
    }),
    200,
  );
  const prepare = async (confirm_fingerprint = '') =>
    checked(
      await request.post(path + '/' + r.id + '/drafts', {
        headers,
        data: { accounts: { debit: '2202', credit: '1002' }, confirm_fingerprint },
      }),
      200,
    );
  const batch = await prepare((await prepare()).fingerprint);
  expect(batch.items).toHaveLength(1);
  const draft = batch.items[0].draft_id;
  const review = await checked(
    await request.post('/api/review/previews', {
      headers: reviewer,
      data: { items: [{ book_id: book.id, draft_id: draft, expected_version: 1 }] },
    }),
  );
  const confirmation = await checked(
    await request.post('/api/review/previews/' + review.id + '/confirm', {
      headers: reviewer,
      data: { idempotency_key: 'review-' + r.id },
    }),
    200,
  );
  expect(confirmation.approved_count).toBe(1);
  const target = '/api/books/' + book.id + '/drafts/' + draft;
  const { version } = await checked(await request.get(target, { headers: reviewer }), 200);
  await checked(
    await request.post(target + '/post', {
      headers: reviewer,
      data: { command_key: 'post-' + r.id, expected_version: version, voucher_date: '2026-10-20' },
    }),
  );
  return csv;
}

for (const width of [1366, 390]) {
  test(
    '集团汇报按已复核金额追到正式凭证，退出后投屏不展示明细 ' + width,
    async ({ page, request }) => {
      test.setTimeout(90_000);
      await page.setViewportSize({ width, height: 844 });
      await pinPersona(page, 'accountant');
      const f = await formalFixture(request, false, '汇报凭证核对');
      const csv = await addExpensePayment(request, f);
      const { report } = await checked(
        await request.post('/api/reports', {
          headers: f.headers,
          data: { book_id: f.book.id, period: '2026-10' },
        }),
      );
      await checked(
        await request.post('/api/reports/' + report.id + '/validate', { headers: f.headers }),
        200,
      );
      await checked(
        await request.post('/api/reports/' + report.id + '/review', {
          headers: f.reviewer,
          data: { expected_version: report.version, reason: '独立确认集团汇报测试金额' },
        }),
        200,
      );
      await page.goto('/workspace/insights?period=2026-10');
      const main = page.locator('main[aria-label="数据看板"]');
      await main.getByRole('button', { name: '集团汇报', exact: true }).click();
      const briefing = main.getByLabel('集团汇报数据');
      const row = briefing.getByRole('row').filter({ hasText: f.tag });
      const open = row.getByRole('button', { name: /查看期末现金明细/ });
      await open.click();
      const detail = page.getByRole('dialog', { name: '期末现金明细' });
      await expect(detail).toContainText('10,079.97');
      await expect(detail).toContainText('10,000.00');
      const filter = detail.getByLabel('筛选明细分组');
      await expect(filter).toBeVisible();
      await filter.selectOption({ index: 1 });
      await expect(detail).toContainText('所选科目');
      await detail.getByLabel('汇总方式').selectOption('project');
      await filter.selectOption({ label: '未列项目' });
      await expect(detail).toContainText('所选项目');
      await expect(detail).toContainText('79.97');
      await detail.getByLabel('汇总方式').selectOption('original');
      await expect(detail.getByRole('group', { name: '本期发生额按原表分组汇总' })).toBeVisible();
      const size = await detail.getByLabel('汇总方式').evaluate((el: HTMLSelectElement) => {
        const style = getComputedStyle(el);
        const canvas = document.createElement('canvas').getContext('2d')!;
        canvas.font = style.fontSize + ' ' + style.fontFamily;
        return {
          space:
            el.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight) - 18,
          label: canvas.measureText(el.selectedOptions[0].text).width,
        };
      });
      expect(size.space).toBeGreaterThanOrEqual(Math.ceil(size.label));
      await detail
        .getByRole('group', { name: '本期发生额按原表分组汇总' })
        .getByRole('button', { name: /管理费用 · 行政部 \/ 合成乙单位/ })
        .click();
      await expect(detail).toContainText('所选原表分组');
      await expect(detail).toContainText('-20.03');
      await filter.selectOption({ value: '' });
      await expect(detail.getByText('所选原表分组', { exact: false })).toHaveCount(0);
      await detail.getByRole('button', { name: /真实接口正式凭证/ }).click();
      const entries = detail.getByLabel('已记账凭证');
      await expect(entries).toContainText(f.tag);
      await expect(entries).toContainText('未关联可查原件');
      await detail.getByRole('button', { name: /管理费用.*查看凭证/ }).click();
      const saving = page.waitForEvent('download');
      await entries.getByRole('button', { name: /下载行业原表/ }).click();
      const saved = await saving;
      expect(saved.suggestedFilename()).toBe('management-2026-10.csv');
      expect(await readFile(await saved.path())).toEqual(csv);
      expect(await detail.evaluate((el) => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
      await page.screenshot({ path: 'tmp_test/group-briefing-P0/trace-' + width + '.png' });
      await detail.getByRole('button', { name: '关闭弹窗' }).click();
      await expect(detail).toHaveCount(0);
      await main.getByRole('button', { name: '全屏展示', exact: true }).click();
      await expect(main.getByLabel('全屏展示控制')).toBeVisible();
      await expect(briefing.getByRole('button')).toHaveCount(0);
      await expect(main).not.toContainText('真实接口正式凭证');
    },
  );

  test('集团汇报与投屏只展示授权范围的汇总 ' + width, async ({ page }) => {
    await page.setViewportSize({ width, height: 850 });
    await pinPersona(page, 'accountant');
    const profiles: string[] = [];
    page.on('request', (request) => {
      if (request.url().includes('/api/firm/observability/insights/company?'))
        profiles.push(request.url());
    });
    const overview = page.waitForResponse(
      (res) => res.url().includes('/api/firm/observability/insights?period=2026-10') && res.ok(),
    );
    await page.goto('/workspace/insights?period=2026-10');
    const main = page.locator('main[aria-label="数据看板"]');
    const names = (
      (await (await overview).json()).staff as { name: string; user_id: string | null }[]
    )
      .filter((person) => person.user_id)
      .map((person) => person.name);
    const workload = page.waitForResponse(
      (res) => res.url().includes('/api/efficiency/workload?period=2026-10') && res.ok(),
    );
    await main.getByRole('button', { name: '集团汇报', exact: true }).click();
    const briefing = main.getByLabel('集团汇报数据');
    await expect(briefing).toContainText('2026-10 集团财务简报');
    await briefing.getByRole('button', { name: '查看变动与资金安排' }).click();
    const analysis = briefing.getByRole('region', { name: '经营分析与汇报草稿' });
    await expect(analysis).toContainText('13 周');
    await expect(analysis).toContainText('月报草稿');
    await analysis.getByRole('button', { name: '周报草稿' }).click();
    await expect(analysis.getByRole('textbox', { name: '汇报内容' })).toHaveValue(/周报.*待核对/);
    expect(await analysis.evaluate((el) => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
    await briefing.getByRole('button', { name: '收起变动与资金安排' }).click();
    await expect(analysis).toHaveCount(0);
    await workload;
    await expect(briefing).toContainText('期末现金');
    await expect(briefing).toContainText('风险与待办');
    await expect(briefing).toContainText('单据与工时');
    await expect(briefing).not.toContainText('正在读取工时');
    await briefing.getByRole('button', { name: '按单位查看结账进度' }).click();
    const summary = page.getByRole('dialog', { name: '结账进度' });
    await expect(summary).toContainText('当前环节');
    await summary.getByRole('button', { name: '关闭弹窗' }).click();
    await expect(briefing.locator('tbody tr').first()).toBeVisible();
    await expect(
      main.locator('.firm-insights-head').getByRole('button', { name: '返回工作视图' }),
    ).toBeVisible();
    expect(
      await briefing
        .locator('dt')
        .first()
        .evaluate((node) => parseFloat(getComputedStyle(node).fontSize)),
    ).toBeGreaterThanOrEqual(13);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(
      true,
    );
    await page.screenshot({ path: 'tmp_test/group-briefing-' + width + '.png' });
    await main.getByRole('button', { name: '全屏展示', exact: true }).click();
    await expect(main.getByLabel('全屏展示控制')).toBeVisible();
    await expect(briefing).toBeVisible();
    const screens = main.getByRole('tab', { name: /切换到第/ });
    const count = await screens.count();
    expect(count).toBeGreaterThanOrEqual(2);
    for (let index = 0; index < count; index += 1) {
      await screens.nth(index).click();
      await expect(screens.nth(index)).toHaveAttribute('aria-selected', 'true');
      await expect(main.locator('.firm-insights-staff, .company-drilldown-drawer')).toHaveCount(0);
      await expect(main).not.toContainText(/查看依据|原件下载|实时余额|深度明细抽屉/);
      for (const name of names) await expect(main).not.toContainText(name);
    }
    expect(profiles).toHaveLength(0);
    await main.getByRole('button', { name: '退出大屏' }).click();
    await expect(briefing).toBeVisible();
    await main.getByRole('button', { name: '返回工作视图' }).click();
    await expect(main.getByLabel('结账进度清单')).toBeVisible();
  });
}

for (const width of [1600, 3840])
  test('汇报只在个人页取单位明细，投屏重读最小汇总，退出再验权 ' + width, async ({ page }) => {
    await page.setViewportSize({ width, height: (width * 9) / 16 });
    await pinPersona(page, 'accountant');
    await page.goto('/workspace/insights?period=2026-10');
    const main = page.locator('main[aria-label="数据看板"]');
    await main.getByRole('button', { name: '集团汇报', exact: true }).click();
    const board = main.getByLabel('财务快报');
    await expect(board).toContainText('账面资金余额');
    await expect(board).toContainText('已发布并经 T+ 核对');
    const requests: string[] = [];
    page.on('request', (r) => {
      if (/\/api\/(firm\/observability|efficiency|reports)\//.test(r.url())) requests.push(r.url());
    });
    await main.getByRole('button', { name: '全屏展示', exact: true }).click();
    const wall = main.getByLabel('集团汇报数据');
    await expect(wall).toContainText('账面资金余额');
    await expect(wall).toContainText('待处理差异');
    await expect(main).not.toContainText('当前会计期间没有可显示');
    const number = wall.locator('.gs-counters dd').first();
    expect(
      await number.evaluate((el) => parseFloat(getComputedStyle(el).fontSize)),
    ).toBeGreaterThanOrEqual(width * 0.018);
    {
      await expect
        .poll(() =>
          wall.evaluate(
            (el) =>
              el.getBoundingClientRect().bottom <= innerHeight + 1 &&
              el.scrollWidth <= el.clientWidth + 1,
          ),
        )
        .toBe(true);
      await page.screenshot({ path: 'tmp_test/financial-projection-' + width + '.png' });
    }
    await main.getByRole('tab', { name: /切换到第 2/ }).click();
    await expect(wall).toContainText('同比');
    await expect(wall).toContainText('预算');
    await expect(wall.getByRole('button')).toHaveCount(0);
    await expect
      .poll(() =>
        wall.evaluate(
          (el) =>
            el.getBoundingClientRect().bottom <= innerHeight + 1 &&
            el.scrollWidth <= el.clientWidth + 1,
        ),
      )
      .toBe(true);
    expect(requests.length).toBeGreaterThan(0);
    expect(requests.every((url) => url.endsWith('/group-snapshot?period=2026-10'))).toBe(true);
    const reloaded = page.waitForResponse(
      (r) => r.url().includes('/insights/companies?period=2026-10') && r.ok(),
    );
    await main.getByRole('button', { name: '退出大屏' }).click();
    await reloaded;
    await expect(board).toContainText('账面资金余额');
  });

test('切换月中凭证截止日后，投屏和返回均保留原日期', async ({ page }) => {
  await pinPersona(page, 'accountant');
  await page.goto('/workspace/insights?period=2026-10');
  const main = page.locator('main[aria-label="数据看板"]');
  await main.getByRole('button', { name: '集团汇报', exact: true }).click();
  const calendar = main.getByLabel('凭证日期截至');
  await calendar.fill('2026-10-15');
  await expect(main.getByLabel('财务快报')).toContainText('2026-10-15');
  await main.getByRole('button', { name: '全屏展示', exact: true }).click();
  await expect(main.getByLabel('财务快报')).toContainText('账面截至 2026-10-15');
  await main.getByRole('button', { name: '退出大屏' }).click();
  await expect(calendar).toHaveValue('2026-10-15');
});
