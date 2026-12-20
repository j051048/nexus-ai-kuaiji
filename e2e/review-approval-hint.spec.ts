import { expect, test, type APIRequestContext, type Page } from '@playwright/test';
import { independentReviewer, pinReviewer } from './independent-review';

test.setTimeout(120_000);

async function bindAccountant(page: Page) {
  await page.route('**/api/session', async (route) => {
    const url = new URL(route.request().url());
    url.searchParams.set('persona', 'accountant');
    await route.fulfill({ response: await route.fetch({ url: url.toString() }) });
  });
}

async function ownerSession(request: APIRequestContext) {
  const session = await (await request.get('/api/session?persona=accountant')).json();
  return { Authorization: `Bearer ${session.token}` };
}

for (const width of [1440, 390]) {
  test(`同屏复核在禁用按钮旁解释自审限制，切换到独立复核后可审核 ${width}`, async ({
    page,
    request,
  }) => {
    const headers = await ownerSession(request);
    const tag = crypto.randomUUID().slice(0, 8);
    const created = await request.post('/api/books', {
      headers,
      data: { name: `复核提示验证企业 ${tag}`, period: '2026-10' },
    });
    expect(created.status(), await created.text()).toBe(201);
    const book = await created.json();
    const imported = await request.post(`/api/books/${book.id}/imports`, {
      headers,
      data: {
        source_name: '虚构自审提示流水',
        rows: [
          {
            external_id: `${tag}-1`,
            date: '2026-10-05',
            description: `项目服务收入 ${tag}`,
            counterparty: `虚构客户 ${tag}`,
            amount: '18000.00',
            direction: 'income',
            evidence_ref: '示例服务合同 DEMO-003',
          },
        ],
      },
    });
    expect(imported.status(), await imported.text()).toBe(200);
    const suggested = await request.post(`/api/books/${book.id}/suggestions`, { headers });
    expect(suggested.status(), await suggested.text()).toBe(200);

    await page.setViewportSize({ width, height: width === 390 ? 844 : 960 });
    await bindAccountant(page);
    await page.goto(`/workspace/review?book=${book.id}`);
    await page.getByLabel('选择本页凭证', { exact: true }).check();
    await page.getByRole('button', { name: '查看证据', exact: true }).first().click();
    const drawer = page.getByRole('dialog', { name: '原件与凭证，一起核对', exact: true });
    await expect(drawer).toBeVisible();
    const reason = drawer.locator('.inline-review-approval-reason');
    await expect(reason).toContainText('本版本由你制单，独立复核下不能自审');
    await expect(reason).toContainText('切换验证身份');
    const approve = drawer.getByRole('button', { name: '确认审核', exact: true });
    await expect(approve).toBeDisabled();
    await expect(approve).toHaveAttribute(
      'aria-describedby',
      (await reason.getAttribute('id')) as string,
    );
    await drawer.getByLabel('我已核对同屏原件与分录', { exact: true }).check();
    await expect(approve).toBeDisabled();
    await expect(reason).toContainText('请切换为另一位有复核权限的会计');
    await page.screenshot({
      path: `artifacts/review-approval-hint-${width}.png`,
      fullPage: false,
    });
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(
      true,
    );

    const reviewer = await independentReviewer(request, headers, book.id);
    expect(reviewer.Authorization).toContain('Bearer ');
    await pinReviewer(page);
    await page.reload();
    const reviewerDrawer = page.getByRole('dialog', { name: '原件与凭证，一起核对', exact: true });
    await expect(reviewerDrawer).toBeVisible();
    await reviewerDrawer.getByLabel('我已核对同屏原件与分录', { exact: true }).check();
    await expect(
      reviewerDrawer.getByRole('button', { name: '确认审核', exact: true }),
    ).toBeEnabled();
    await expect(reviewerDrawer.locator('.inline-review-approval-reason')).toHaveCount(0);
  });
}
