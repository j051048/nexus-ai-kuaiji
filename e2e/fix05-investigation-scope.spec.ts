import { mkdirSync } from 'node:fs';
import { expect, test, type Route, type Page } from '@playwright/test';
import { checked, formalFixture } from './formal-fixtures';

const OUTPUT = 'tmp_test/fsc-saas-v2/20261217-v2/fix05';
mkdirSync(OUTPUT, { recursive: true });
test.describe.configure({ timeout: 240_000 });

type Fixture = Awaited<ReturnType<typeof formalFixture>>;

async function pinReviewer(page: Page) {
  await page.route(/\/api\/session(?:\?|$)/, async (route) => {
    const url = new URL(route.request().url());
    url.searchParams.set('persona', 'reviewer');
    await route.fulfill({ response: await route.fetch({ url: url.toString() }) });
  });
}

async function createPoolItem(
  request: Parameters<typeof formalFixture>[0],
  f: Fixture,
  title: string,
  key: string,
) {
  return checked(
    await request.post('/api/exception-pool/items', {
      headers: f.headers,
      data: {
        company_id: f.company.id,
        book_id: f.book.id,
        title,
        category: 'incomplete',
        severity: 'warning',
        priority: 'normal',
        source_ref: `FIX05 虚构原始发票-${key}`,
        detail: 'FIX05 作用域切换与人工接管合成事项',
        idempotency_key: key,
      },
    }),
  );
}

for (const [device, viewport] of [
  ['desktop', { width: 1365, height: 900 }],
  ['mobile', { width: 390, height: 844 }],
] as const) {
  test(`${device} A→B 切换丢弃迟到调查响应，人工接管后不提供预览/确认`, async ({
    page,
    request,
  }) => {
    await pinReviewer(page);
    await page.setViewportSize(viewport);
    const token = crypto.randomUUID().replaceAll('-', '').slice(0, 8);
    const a = await formalFixture(request, true, 'FIX05甲企业');
    const b = await formalFixture(request, true, 'FIX05乙企业');
    const titleA = `甲企业迟到调查-${token}`;
    const titleB = `乙企业接管调查-${token}`;
    await createPoolItem(request, a, titleA, `fix05-${token}-a`);
    await createPoolItem(request, b, titleB, `fix05-${token}-b`);

    await page.goto(
      `/workspace/documents?book=${encodeURIComponent(a.book.id)}&company=${encodeURIComponent(
        a.company.id,
      )}&period=2026-10`,
    );
    await expect(page.getByRole('heading', { name: '单据工作台', exact: true })).toBeVisible({
      timeout: 30_000,
    });
    await page
      .getByRole('navigation', { name: '台账分区', exact: true })
      .getByRole('button', { name: '异常池', exact: true })
      .click();
    await expect(page.getByRole('heading', { name: '异常池', exact: true })).toBeVisible({
      timeout: 30_000,
    });
    const epBook = page.locator('.ep-book-select select');
    await expect(epBook).toBeEnabled({ timeout: 30_000 });
    await expect(epBook.locator(`option[value="${b.book.id}"]`)).toHaveCount(1, {
      timeout: 30_000,
    });
    await epBook.selectOption(a.book.id);

    let heldRoute: Route | null = null;
    let releaseHeld: ((route: Route) => void) | null = null;
    const heldPromise = new Promise<Route>((resolve) => {
      releaseHeld = resolve;
    });
    let holdNext = true;
    await page.route('**/api/agent/runs', async (route) => {
      if (route.request().method() === 'POST' && holdNext) {
        holdNext = false;
        heldRoute = route;
        releaseHeld?.(route);
        return;
      }
      await route.continue();
    });

    const rowA = page.locator('.ep-table tbody tr').filter({ hasText: titleA });
    await expect(rowA).toHaveCount(1, { timeout: 30_000 });
    await rowA.getByRole('button', { name: '发起调查（发票异常）', exact: true }).click();
    const panelA = page.locator('.bi-panel[aria-label="业务调查"]');
    await expect(panelA).toBeVisible({ timeout: 30_000 });
    const pendingRoute = await heldPromise;
    expect(heldRoute).not.toBeNull();

    // 调查响应尚未回来时，切到乙企业账套：旧面板/详情必须当帧消失，旧响应随后才放行。
    await epBook.selectOption(b.book.id);
    await expect(page.locator('.ep-table tbody tr').filter({ hasText: titleB })).toHaveCount(1, {
      timeout: 30_000,
    });
    await expect(panelA).toHaveCount(0);
    await expect(page.locator('.ep-table tbody tr').filter({ hasText: titleA })).toHaveCount(0);
    await page.waitForTimeout(250);
    await pendingRoute.continue();
    await page.waitForTimeout(800);
    await expect(panelA).toHaveCount(0);
    expect(await page.locator('body').innerText()).not.toContain(titleA);
    expect(await page.locator('body').innerText()).not.toContain('已核对异常池记录与来源引用');

    // 乙企业入口可在新作用域正常发起调查。
    const rowB = page.locator('.ep-table tbody tr').filter({ hasText: titleB });
    await rowB.getByRole('button', { name: '发起调查（发票异常）', exact: true }).click();
    const panelB = page.locator('.bi-panel[aria-label="业务调查"]');
    await expect(panelB).toBeVisible({ timeout: 30_000 });
    await expect(panelB.locator('.bi-conclusion')).toContainText('已核对异常池记录与来源引用', {
      timeout: 30_000,
    });
    await expect(panelB).toContainText(titleB);
    expect(await page.locator('body').innerText()).not.toContain(titleA);
    await page.screenshot({ path: `${OUTPUT}/${device}-scope-b.png`, fullPage: true });

    // 新一轮调查响应改写为 running 以展示接管入口；接管本身调用真实服务端接口。
    await page.unroute('**/api/agent/runs');
    let takeoverRunId = '';
    let rewriteNext = true;
    await page.route('**/api/agent/runs', async (route) => {
      if (route.request().method() === 'POST' && rewriteNext) {
        rewriteNext = false;
        const response = await route.fetch();
        const data = await response.json();
        if (data.run) {
          data.run.status = 'running';
          data.run.finished_at = null;
          takeoverRunId = data.run.id;
          if (data.permissions) data.permissions.can_takeover = true;
        }
        await route.fulfill({ response, json: data });
        return;
      }
      await route.continue();
    });
    await panelB
      .locator('.bi-run-meta')
      .getByRole('button', { name: '重新调查', exact: true })
      .click();
    const takeoverButton = panelB.getByRole('button', { name: '人工接管', exact: true });
    await expect(takeoverButton).toBeVisible({ timeout: 30_000 });
    // Live discovery can render the button before this fixture receives the POST response.
    await expect.poll(() => takeoverRunId, { timeout: 30_000 }).not.toBe('');
    await takeoverButton.click();
    const takeoverBox = panelB.getByRole('group', { name: '人工接管运行' });
    await expect(takeoverBox).toBeVisible();
    await takeoverBox.getByLabel('接管原因').fill('FIX05 人工核对原事项后立即接管');
    const takeoverResponse = page.waitForResponse(
      (response) =>
        response.request().method() === 'POST' &&
        /\/api\/agent\/runs\/[^/]+\/takeover$/.test(new URL(response.url()).pathname),
    );
    await takeoverBox.getByRole('button', { name: '确认人工接管', exact: true }).click();
    expect((await takeoverResponse).status()).toBe(200);
    await expect(panelB.getByText('运行已人工接管：接管人')).toBeVisible({ timeout: 30_000 });
    await expect(takeoverButton).toHaveCount(0);
    await expect(panelB.getByRole('region', { name: '受控写入与人工确认' })).toContainText(
      '运行已人工接管，当前不提供写动作预览或确认',
    );
    await expect(panelB.getByRole('button', { name: '预览写动作（不执行）' })).toHaveCount(0);
    await expect(panelB.getByRole('button', { name: '人工确认并生成核销草稿单' })).toHaveCount(0);
    const detail = await checked(
      await request.get(`/api/agent/runs/${encodeURIComponent(takeoverRunId)}`, {
        headers: b.reviewer,
      }),
      200,
    );
    expect(detail.run.status).toBe('taken_over');
    expect(detail.run.takeover_reason).toBe('FIX05 人工核对原事项后立即接管');
    expect(detail.permissions.can_takeover).toBe(false);
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1),
    ).toBe(true);
    await page.screenshot({ path: `${OUTPUT}/${device}-takeover.png`, fullPage: true });
  });
}
