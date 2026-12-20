import { test, expect } from '@playwright/test';
import { pinPersona } from './n04-tax-fixtures';
import { expectArchiveBook, seedBookId } from './seed-book';
import { checked } from './formal-books-fixtures';

for (const width of [1366, 390, 360, 1440]) {
  for (const [account, title, label] of [
    ['desk-cash', '出纳', '付款台账'],
    ['desk-tax', '税务会计', '税务工作台与政策库'],
    ['desk-archive', '档案', '主账设置与 T+ 交接'],
    ['reviewer', '财务主管', '业务单据'],
    ['accountant', '财务主管', '业务单据'],
    ['desk-author', '核算会计', '业务单据'],
  ]) {
    test(
      width + ' ' + title + ' 从根路径登录到本岗入口 ' + account,
      async ({ page, request }, info) => {
        await page.setViewportSize({
          width,
          height: width === 360 ? 800 : width === 390 ? 844 : width === 1440 ? 900 : 768,
        });
        await pinPersona(page, account);
        const bookId = await seedBookId(request);
        const tag = '月度规费核对 ' + width;
        if (account === 'desk-author') {
          const { token } = await checked(
            await request.get('/api/session?persona=desk-author'),
            200,
          );
          await checked(
            await request.post('/api/books/' + bookId + '/documents', {
              headers: { Authorization: 'Bearer ' + token },
              data: {
                document_type: 'income_confirmation',
                document_date: '2026-10-15',
                summary: tag,
                counterparty: '虚构车队',
                lines: [{ summary: '营运收入', account_code: '6001', amount: '1256000.00' }],
              },
            }),
          );
        }
        await page.goto('/');
        const desk = page.locator('.role-workbench');
        await expect(desk).toBeVisible({ timeout: 22000 });
        await expect(desk.locator('.rw-spin')).toHaveCount(0);
        await page.screenshot({ path: info.outputPath(account + '-' + width + '.png') });
        await expect(
          desk.getByRole('heading', { name: title + '工作台', exact: true }),
        ).toBeVisible();
        await expect(desk.getByRole('button', { name: '管理层', exact: true })).toHaveCount(0);
        expect(
          await page.evaluate(() => document.documentElement.scrollWidth - innerWidth),
        ).toBeLessThanOrEqual(1);
        const action = desk.getByRole('button', { name: '进入' + label, exact: true });
        await expect(action).toBeInViewport({ ratio: 1 });
        if (account === 'desk-author') {
          await expect.soft(desk.locator('.rw-kpi').first()).not.toHaveText('待我处理0');
          if (width === 360)
            expect
              .soft((await page.getByLabel('当前办理子公司').boundingBox())?.width)
              .toBeGreaterThan(90);
          const first = desk.getByRole('button', { name: '办理 ' + tag, exact: true });
          await expect(first).toBeInViewport({ ratio: 1 });
          await desk.getByLabel('搜索本岗事项').fill(tag);
          await desk.getByRole('button', { name: '查询', exact: true }).click();
          await expect(desk.locator('article.rw-task')).toHaveCount(1);
          await first.click();
          await expect(page.locator('.dw-detail')).toContainText(tag);
          await expect.soft(page.locator('.dw-detail')).toBeInViewport();

          await page.getByRole('button', { name: '返回岗位队列', exact: true }).click();
          await expect(first).toBeFocused();
          await expect(desk.getByLabel('搜索本岗事项')).toHaveValue(tag);
          if (width === 1366 || width === 360) {
            await first.click();
            await expect(page.locator('.dw-detail')).toContainText(tag);
            await expect(page).toHaveURL(/doc_version=\d/);
            const previous = page.url();
            await page.reload();
            await expect(page.locator('.dw-detail')).toContainText(tag);
            await page.getByRole('button', { name: '提交复核', exact: true }).click();
            await expect(page.locator('.dw-detail .dw-status').first()).toHaveText('待复核');
            await page.getByRole('button', { name: '返回岗位队列', exact: true }).click();
            await expect(desk.locator('.rw-spin')).toHaveCount(0);
            await expect(first).toHaveCount(0);
            await page.goto(previous);
            await expect(
              page.getByRole('alert').filter({ hasText: '单据版本或账套已变化' }),
            ).toBeVisible();
            await expect(page.locator('.dw-detail')).toHaveCount(0);
            await page.getByRole('button', { name: '返回岗位队列', exact: true }).click();
          }
        }
        await action.click();
        if (account === 'desk-archive') await expectArchiveBook(page, bookId);
        if (account === 'reviewer' || account === 'accountant') {
          const selected = page.locator('.dw-book select');
          await expect(selected).toBeEnabled();
          await expect(selected).toHaveValue('');
          await expect(page.getByRole('button', { name: '新建单据', exact: true })).toBeDisabled();
          await selected.selectOption(bookId);
          await expect(selected).toHaveValue(bookId);
        }
        await expect(
          page.locator('.dw-tabs').getByRole('button', { name: label, exact: true }),
        ).toHaveAttribute('aria-pressed', 'true');
        await expect(page.getByLabel('当前会计期间', { exact: true })).toHaveValue('2026-10');
        if (account === 'desk-tax')
          await expect(page.locator('.dw-tabs')).not.toContainText('付款台账');
      },
    );
  }
}

test('岗位首页从指定期间经侧栏进入单据时，不能改选其他期间', async ({ page }) => {
  await pinPersona(page, 'desk-author');
  await page.goto('/');
  await expect(page.getByRole('heading', { name: '核算会计工作台' })).toBeVisible();
  await page.getByLabel('当前会计期间', { exact: true }).fill('2023-02');
  await page
    .getByRole('navigation', { name: '总账菜单', exact: true })
    .getByRole('button', { name: '单据生凭证', exact: true })
    .click();
  await expect(page.getByText('请先选择账套，再打开单据生凭证')).toBeVisible();
  await expect(page.getByLabel('当前会计期间', { exact: true })).toHaveValue('2023-02');
  await page.getByRole('button', { name: '进入业务单据', exact: true }).click();
  await expect(page.getByText('指定账套或期间已不可用，请核对授权后重新选择。')).toBeVisible();
  await expect(page.getByLabel('当前账套', { exact: true })).toHaveValue('');
  await expect(page.getByRole('button', { name: '新建单据', exact: true })).toBeDisabled();
});
test('第二页办理后定位下一项，读取失败不冒充清空', async ({ page, request }) => {
  test.setTimeout(120000);
  const bookId = await seedBookId(request);
  const { token } = await checked(await request.get('/api/session?persona=desk-author'), 200);
  const headers = { Authorization: 'Bearer ' + token };
  for (let i = 0; i < 10; i++)
    await checked(
      await request.post('/api/books/' + bookId + '/documents', {
        headers,
        data: {
          document_type: 'income_confirmation',
          document_date: '2026-10-15',
          summary: '车队两页回归 ' + i,
          counterparty: '虚构车队',
          lines: [{ summary: '营运收入', account_code: '6001', amount: '21.00' }],
        },
      }),
    );
  await pinPersona(page, 'desk-author');
  await page.goto('/');
  const desk = page.locator('.role-workbench');
  await desk.locator('.rw-kpi').filter({ hasText: '业务单据' }).click();
  await desk.getByLabel('搜索本岗事项').fill('车队两页回归');
  await desk.getByRole('button', { name: '查询', exact: true }).click();
  await expect(desk.locator('.rw-queue-foot')).toContainText('1–8 / 10');
  await desk.getByRole('button', { name: '下一页' }).click();
  await expect(desk.locator('.rw-queue-foot')).toContainText('9–10 / 10');
  const work = desk.locator('[data-desk-key]');
  const next = await work.nth(1).getAttribute('data-desk-key');
  await work.first().click();
  await page.getByRole('button', { name: '提交复核', exact: true }).click();
  await expect(page.locator('.dw-detail .dw-status').first()).toHaveText('待复核');
  await page.getByRole('button', { name: '返回岗位队列' }).click();
  await expect(desk.locator('.rw-queue-foot')).toContainText('9–9 / 9');
  await expect(work).toHaveAttribute('data-desk-key', next!);
  await expect(work).toBeFocused();
  await page.route(
    '**/api/documents/todos?**',
    (route) => route.fulfill({ status: 503, json: { detail: '模拟读取异常' } }),
    { times: 1 },
  );
  await desk.getByRole('button', { name: '刷新岗位数据' }).click();
  await expect(desk.getByRole('alert')).toContainText('工作队列暂时无法读取');
  await expect(work).toHaveCount(0);
  await expect(desk.locator('.rw-empty')).toHaveCount(0);
  await desk.getByRole('button', { name: '重试' }).click();
  await expect(work).toHaveAttribute('data-desk-key', next!);
});
