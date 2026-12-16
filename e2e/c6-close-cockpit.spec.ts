import { expect, test, type Page } from '@playwright/test';
import { mkdirSync } from 'node:fs';
import { checked, identity } from './formal-books-fixtures';
import { choosePersona } from './ui-navigation';

test.setTimeout(180_000);
const output = 'tmp_test/c6-close-cockpit';

async function openCockpit(page: Page) {
  await expect(page.getByRole('heading', { name: '客户月度工作', exact: true })).toBeVisible({
    timeout: 30_000,
  });
  await page.getByRole('button', { name: '月结驾驶舱', exact: true }).click();
  await expect(page.getByLabel('驾驶舱公司筛选')).toBeVisible({ timeout: 20_000 });
}

test('C6 月结驾驶舱：真实进度汇总、公司/状态筛选、只读与跳转', async ({ page, request }) => {
  mkdirSync(output, { recursive: true });
  const headers = await identity(request, 'accountant');
  const tag = crypto.randomUUID().slice(0, 8);
  const companyName = `C6 驾驶舱合成企业 ${tag}`;
  const bookName = `C6 驾驶舱合成账套 ${tag}`;
  const company = await checked(
    await request.post('/api/companies', {
      headers,
      data: { name: companyName, tax_id: `SYNTHETIC-C6-${tag}` },
    }),
  );
  const book = await checked(
    await request.post('/api/books', {
      headers,
      data: { company_id: company.id, name: bookName, period: '2026-10' },
    }),
  );
  const summaryText = `C6 驾驶舱合成单据 ${tag}`;
  await checked(
    await request.post(`/api/books/${book.id}/documents`, {
      headers,
      data: {
        document_type: 'income_confirmation',
        document_date: '2026-10-15',
        summary: summaryText,
        counterparty: 'C6 虚构客户',
        lines: [
          { summary: '应收账款', account_code: '1122', amount: '100.00' },
          { summary: '主营收入', account_code: '6001', amount: '100.00' },
        ],
      },
    }),
  );

  await page.setViewportSize({ width: 1366, height: 1000 });
  await page.goto('/workspace/monthly?period=2026-10', { waitUntil: 'domcontentloaded' });
  await choosePersona(page, 'accountant');
  await openCockpit(page);

  const region = page.getByLabel('月结驾驶舱', { exact: true });
  const bookCard = region.locator('article.close-cockpit-book').filter({ hasText: companyName });
  await expect(bookCard).toBeVisible({ timeout: 30_000 });
  await expect(region).toContainText('只读汇总');
  await expect(region).toContainText('2026-10 月结进度');
  await expect(bookCard).toContainText(bookName);
  await expect(bookCard.locator('li[data-node="income"]')).toContainText('单据 1 张：草稿 1');
  await expect(bookCard.locator('li[data-node="voucher"]')).toContainText(
    '应生成 0 张 / 已入账 0 张；应红冲 0 张 / 已红冲 0 张',
  );
  await expect(bookCard.locator('li[data-node="archive"]')).toContainText('尚未生成交付归档包');
  await expect(bookCard.locator('li[data-node="report"]')).toContainText('尚无报表运行记录');
  await expect(bookCard.locator('li[data-node="tax"]')).toContainText(
    '底稿 未生成；增值税 未登记；附加税费 未登记',
  );
  await expect(bookCard.locator('li[data-node="arrears"]')).toContainText('本月暂无单据');
  await page.screenshot({ path: `${output}/01-cockpit.png`, fullPage: true });

  // 只读：驾驶舱打开后不应发出任何写入请求。
  const writes: string[] = [];
  const record = (request_: import('@playwright/test').Request) => {
    const url = new URL(request_.url());
    if (url.pathname.startsWith('/api/') && request_.method() !== 'GET') {
      writes.push(`${request_.method()} ${url.pathname}`);
    }
  };
  page.on('request', record);

  // 公司筛选：只显示所选公司的账套，并在服务端按 company_id 过滤。
  await Promise.all([
    page.waitForResponse(
      (response) =>
        new URL(response.url()).pathname === '/api/monthly/cockpit' &&
        new URL(response.url()).searchParams.get('company_id') === company.id &&
        response.ok(),
    ),
    page.getByLabel('驾驶舱公司筛选').selectOption(company.id),
  ]);
  await expect(region.locator('article.close-cockpit-book')).toHaveCount(1);
  await expect(bookCard).toBeVisible();

  // 状态筛选：先选“有异常”应无结果，再选“进行中”恢复当前账套。
  await Promise.all([
    page.waitForResponse(
      (response) =>
        new URL(response.url()).pathname === '/api/monthly/cockpit' &&
        new URL(response.url()).searchParams.get('status') === 'blocked' &&
        response.ok(),
    ),
    page.getByLabel('驾驶舱状态筛选').selectOption('blocked'),
  ]);
  await expect(region.locator('article.close-cockpit-book')).toHaveCount(0);
  await expect(region).toContainText('当前条件下没有可汇总的账套。');
  await Promise.all([
    page.waitForResponse(
      (response) =>
        new URL(response.url()).pathname === '/api/monthly/cockpit' &&
        new URL(response.url()).searchParams.get('status') === 'in_progress' &&
        response.ok(),
    ),
    page.getByLabel('驾驶舱状态筛选').selectOption('in_progress'),
  ]);
  await expect(bookCard).toBeVisible();

  // 期间筛选：切换到无账套的月份显示空态，再回到本月。
  await Promise.all([
    page.waitForResponse(
      (response) =>
        new URL(response.url()).pathname === '/api/monthly/cockpit' &&
        new URL(response.url()).searchParams.get('period') === '2026-09' &&
        response.ok(),
    ),
    page.getByLabel('驾驶舱期间').fill('2026-09'),
  ]);
  await expect(region).toContainText('当前条件下没有可汇总的账套。');
  await expect(page.getByLabel('驾驶舱期间')).toHaveValue('2026-09');
  await Promise.all([
    page.waitForResponse(
      (response) =>
        new URL(response.url()).pathname === '/api/monthly/cockpit' &&
        new URL(response.url()).searchParams.get('period') === '2026-10' &&
        response.ok(),
    ),
    page.getByLabel('驾驶舱期间').fill('2026-10'),
  ]);
  await expect(bookCard).toBeVisible();

  // 节点跳转：收入确认 → 单据工作台并预选收入确认单类型与对应账套。
  await Promise.all([
    page.waitForResponse(
      (response) =>
        /\/api\/books\/[^/]+\/documents/.test(new URL(response.url()).pathname) &&
        new URL(response.url()).searchParams.get('document_type') === 'income_confirmation' &&
        response.ok(),
    ),
    bookCard.locator('li[data-node="income"] button').click(),
  ]);
  await expect(page.getByRole('heading', { name: '单据工作台', exact: true })).toBeVisible({
    timeout: 30_000,
  });
  await expect(page.getByLabel('当前账套')).toHaveValue(book.id);
  await expect(
    page
      .getByRole('group', { name: '单据类型' })
      .getByRole('button', { name: '收入确认单', exact: true }),
  ).toHaveAttribute('aria-pressed', 'true');
  await expect(page.locator('.dw-table')).toContainText(summaryText);
  await page.screenshot({ path: `${output}/02-income-jump.png`, fullPage: true });
  expect(writes).toEqual([]);

  // 欠费台账跳转：定位到单据工作台的“欠费结算”分区。
  await page.goto('/workspace/monthly?period=2026-10', { waitUntil: 'domcontentloaded' });
  await openCockpit(page);
  await Promise.all([
    page.waitForResponse(
      (response) =>
        new URL(response.url()).pathname === '/api/monthly/cockpit' &&
        new URL(response.url()).searchParams.get('company_id') === company.id &&
        response.ok(),
    ),
    page.getByLabel('驾驶舱公司筛选').selectOption(company.id),
  ]);
  await page.locator(`li[data-node="arrears"] button`).click();
  await expect(page.getByRole('heading', { name: '单据工作台', exact: true })).toBeVisible({
    timeout: 30_000,
  });
  await expect(page.getByLabel('当前账套')).toHaveValue(book.id);
  await expect(
    page.getByRole('navigation', { name: '台账分区' }).getByRole('button', { name: '欠费结算', exact: true }),
  ).toHaveAttribute('aria-pressed', 'true');
  await page.screenshot({ path: `${output}/03-arrears-section.png`, fullPage: true });
});
