import { expect, test, type APIRequestContext, type Page } from '@playwright/test';
import { checked, formalFixture } from './formal-books-fixtures';
import { pinPersona } from './n04-tax-fixtures';

test.setTimeout(150_000);
test.use({ actionTimeout: 15_000 });

async function withDraft(request: APIRequestContext) {
  const f = await formalFixture(request);
  const period = f.book.period;
  const imported = await request.post(`/api/books/${f.book.id}/imports`, {
    headers: f.headers,
    data: {
      source_name: 'B02 上下文切换夹具',
      rows: [
        {
          external_id: 'b02-context-1',
          date: `${period}-03`,
          description: '办公用品（虚构）',
          counterparty: '虚构供应商甲',
          amount: '100.00',
          direction: 'expense',
          evidence_ref: '明确虚构的归档凭据 B02-1',
        },
      ],
    },
  });
  expect(imported.status(), await imported.text()).toBe(200);
  expect(
    (await request.post(`/api/books/${f.book.id}/suggestions`, { headers: f.headers })).status(),
  ).toBe(200);
  return f;
}

// 固定账套不能直接改月份。用同一单位的另一本账验证真实的期间切换。
async function nextMonth(request: APIRequestContext, f: Awaited<ReturnType<typeof withDraft>>) {
  return checked(
    await request.post('/api/books', {
      headers: f.headers,
      data: { company_id: f.company.id, name: f.company.name + '-2026-11', period: '2026-11' },
    }),
  );
}

const bookPicker = (page: Page) =>
  page.getByRole('combobox', { name: '选择单位、账套和月份', exact: true });
const periodBox = (page: Page) => page.getByLabel('当前会计期间', { exact: true });

test('B02 未保存编辑时切换期间：取消后原期间与表单内容都保留', async ({ page, request }) => {
  const f = await withDraft(request);
  const next = await nextMonth(request, f);
  await pinPersona(page, 'accountant');
  await page.goto(
    '/workspace/review?book=' + f.book.id + '&company=' + f.company.id + '&period=2026-10',
  );
  const picker = bookPicker(page);
  await expect(picker).toHaveValue(f.book.id);
  await expect(periodBox(page)).toHaveAttribute('readonly', '');

  await page.getByLabel('选择本页凭证', { exact: true }).check();
  await page.getByRole('button', { name: '查看证据', exact: true }).first().click();
  const drawer = page.getByRole('dialog', { name: '原件与凭证，一起核对', exact: true });
  const summary = drawer.getByLabel('同屏凭证摘要', { exact: true });
  await expect(summary).toBeVisible();
  await expect(page).toHaveURL(/review_book=/);
  await summary.fill('未保存的说明文字');
  await expect(picker).toBeDisabled();
  await expect(periodBox(page)).toHaveValue('2026-10');
  await page.goBack();
  const dialog = page.getByRole('dialog', { name: '当前工作尚未结束', exact: true });
  await expect(dialog).toBeVisible();
  await expect(dialog).toContainText('未保存');
  await dialog.getByRole('button', { name: '继续当前工作', exact: true }).click();
  await expect(picker).toHaveValue(f.book.id);
  await expect(periodBox(page)).toHaveValue('2026-10');
  await expect(summary).toHaveValue('未保存的说明文字');
  await page.goBack();
  await dialog.getByRole('button', { name: '放弃修改并离开', exact: true }).click();
  await expect(drawer).toHaveCount(0);
  await expect(picker).toBeEnabled();
  await expect(picker).toHaveValue(f.book.id);
  await picker.selectOption(next.id);
  await expect(picker).toHaveValue(next.id);
  await expect(periodBox(page)).toHaveValue('2026-11');
  await expect(page).toHaveURL(new RegExp('book=' + next.id));
});

test('B02 旧期间延迟响应绝不覆盖新期间的锁期状态', async ({ page, request }) => {
  const f = await withDraft(request);
  await pinPersona(page, 'accountant');
  const next = await nextMonth(request, f);
  let markStaleStarted!: () => void;
  const staleStarted = new Promise<void>((resolve) => {
    markStaleStarted = resolve;
  });
  let releaseOld!: () => void;
  const release = new Promise<void>((resolve) => {
    releaseOld = resolve;
  });
  let markFinished!: () => void;
  const finished = new Promise<void>((resolve) => {
    markFinished = resolve;
  });
  const calls: string[] = [];
  await page.route('**/api/b04-close?**', async (route) => {
    const url = new URL(route.request().url());
    const pair = url.searchParams.get('book_id') + '/' + url.searchParams.get('period');
    calls.push(pair);
    if (pair === f.book.id + '/2026-10') {
      markStaleStarted();
      await release;
      await route.fulfill({
        json: { runs: [{ id: 'stale-close', period: '2026-10', status: 'locked', version: 1 }] },
      });
      markFinished();
      return;
    }
    await route.fulfill({ json: { runs: [] } });
  });
  await page.goto(
    `/workspace/formal-books?book=${f.book.id}&company=${f.company.id}&period=2026-10`,
  );
  const lock = page.locator('.workspace-context-lock');
  await staleStarted;
  try {
    await bookPicker(page).selectOption(next.id);
    await expect(bookPicker(page)).toHaveValue(next.id);
    await expect(periodBox(page)).toHaveValue('2026-11');
    await expect.poll(() => calls).toContain(next.id + '/2026-11');
    await expect(lock).toHaveText('未锁期');
  } finally {
    releaseOld();
  }
  await finished;
  await expect(bookPicker(page)).toHaveValue(next.id);
  await expect(periodBox(page)).toHaveValue('2026-11');
  await expect(lock).not.toHaveText('已锁期');
  await expect(lock).toHaveText('未锁期');
});

/** 造到「预检已独立复核、可锁期」为止（不执行锁期），供不可逆二次输入用例使用。 */
async function preLockableClose(request: APIRequestContext) {
  const f = await formalFixture(request, true);
  await checked(
    await request.post('/api/subledger/control-applicability', {
      headers: f.headers,
      data: {
        book_id: f.book.id,
        status: 'not_applicable',
        effective_from: '2026-10',
        effective_to: '2026-10',
        reason: '虚构企业本月无往来余额、无历史事项与控制科目配置',
      },
    }),
  );
  const report = await checked(
    await request.post('/api/reports', {
      headers: f.headers,
      data: { book_id: f.book.id, period: f.book.period },
    }),
  );
  await checked(
    await request.post(`/api/reports/${report.report.id}/validate`, { headers: f.headers }),
    200,
  );
  const command = { expected_version: 1, reason: '本地虚构无业务月结独立复核' };
  await checked(
    await request.post(`/api/reports/${report.report.id}/review`, {
      headers: f.reviewer,
      data: command,
    }),
    200,
  );
  const close = await checked(
    await request.post('/api/b04-close/preflight', {
      headers: f.headers,
      data: {
        book_id: f.book.id,
        period: f.book.period,
        report_id: report.report.id,
        idempotency_key: `b02-close-${crypto.randomUUID()}`,
        reason: '本地虚构零业务月结预检',
      },
    }),
  );
  expect(close.close.status, JSON.stringify(close.checks)).toBe('preflight_passed');
  await checked(
    await request.post(`/api/b04-close/${close.close.id}/review`, {
      headers: f.reviewer,
      data: command,
    }),
    200,
  );
  return f;
}

test('B02 不可逆锁期必须二次输入期间：输错禁用、输对放行', async ({ page, request }) => {
  const f = await preLockableClose(request);
  await pinPersona(page, 'accountant');
  await page.goto(
    `/workspace/formal-books?book=${f.book.id}&company=${f.company.id}&period=${f.book.period}`,
  );
  await page.getByText('正式月结与报表发布（对账、独立复核、锁期）', { exact: true }).click();
  await page.getByLabel('办理说明（至少 3 字）').fill('本地虚构锁期二次输入验收');
  await page.getByLabel('本次报表版本').selectOption({ index: 1 });
  const lockButton = page.getByRole('button', { name: '确认正式锁期', exact: true });
  await expect(lockButton).toBeVisible({ timeout: 30_000 });
  await lockButton.click();

  const dialog = page.getByRole('dialog', { name: '确认正式锁期', exact: true });
  await expect(dialog).toBeVisible();
  await expect(dialog).toContainText('不支持重开');
  const typed = dialog.locator('.confirm-phrase input');
  const confirm = dialog.getByRole('button', { name: '确认正式锁期', exact: true });
  await expect(confirm).toBeDisabled();
  await typed.fill('2026-13');
  await expect(confirm).toBeDisabled();
  await typed.fill('2026-10');
  await expect(confirm).toBeEnabled();
  await confirm.click();
  await expect(page.getByText(/本月已正式锁期/)).toBeVisible();
});
