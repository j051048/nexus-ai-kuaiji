import { test, expect } from '@playwright/test';
import { pinPersona } from './n04-tax-fixtures';
import { checked } from './formal-books-fixtures';
import { expectArchiveBook, seedBookId, selectSeedBook } from './seed-book';
for (const [persona, role, action] of [
  ['desk-author', '核算会计', '处理单据'],
  ['desk-cash', '出纳', '核对付款'],
  ['reviewer', '财务主管', '复核凭证'],
  ['desk-tax', '税务会计', '核对税费'],
  ['desk-archive', '档案员', '核对交接批次'],
]) {
  test('本地受限身份从根路径进入 ' + role, async ({ page, request }, info) => {
    await pinPersona(page, persona);
    await page.goto('/');
    const main = page.getByRole('main', { name: '我的工作' });
    await expect(main.locator('.rw-kicker')).toContainText(role);
    await expect(page.locator('.account-identity-role')).toHaveText(role);
    await expect(main.getByRole('button', { name: '管理层', exact: true })).toHaveCount(0);
    const primary = main.locator('button.desk-primary');
    await expect(primary).toBeEnabled();
    const button =
      persona === 'reviewer'
        ? primary
        : main.locator('.rw-head-actions button').filter({ hasText: action });
    // Other desk flows legitimately add drafts. Count only this reviewer's authorized queue.
    let expectedAction = action;
    if (persona === 'reviewer') {
      const { token } = await checked(await request.get('/api/session?persona=reviewer'), 200);
      const reviews = await checked(
        await request.get(
          '/api/workspace/tasks?perspective=reviewer&bucket=action&kind=review&limit=1',
          {
            headers: { Authorization: 'Bearer ' + token },
          },
        ),
        200,
      );
      expect(reviews.pagination.total).toBeGreaterThan(0);
      expect(reviews.review_count).toBe(reviews.pagination.total);
      expect(reviews.tasks[0].kind).toBe('review');
      expectedAction = action + ' ' + reviews.pagination.total + ' 项';
    }
    await expect(button).toHaveText(expectedAction);
    await expect(primary).toBeVisible();
    for (const width of [1440, 1093, 360]) {
      await page.setViewportSize({
        width,
        height: width === 360 ? 800 : width === 1093 ? 614 : 900,
      });
      expect(
        await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1),
      ).toBeTruthy();
      await expect(button).toBeInViewport();
      await expect(primary).toBeInViewport({ ratio: 1 });
      expect(
        await button.evaluate((b) => parseFloat(getComputedStyle(b).fontSize)),
      ).toBeGreaterThanOrEqual(12);
      await page.screenshot({ path: info.outputPath('t24-' + persona + '-' + width + '.png') });
    }
    if (persona === 'desk-cash') {
      await expect(main.getByRole('button', { name: '核对收款' })).toBeVisible();
      await main.getByRole('button', { name: '核对收款' }).click();
      const bookId = await seedBookId(request);
      const books = page.getByLabel('办理账套');
      await expect(books.locator(`option[value="${bookId}"]`)).toHaveCount(1);
      if ((await books.locator('option:not([value=""])').count()) > 1) {
        await expect(books).toHaveValue('');
        await expect(page.getByRole('tablist', { name: '核销工作区' })).toHaveCount(0);
        await selectSeedBook(page, bookId, '办理账套');
      }
      await expect(books).toHaveValue(bookId);
      await expect(page.getByRole('button', { name: '收款核销', exact: true })).toHaveAttribute(
        'aria-pressed',
        'true',
      );
      await expect(page.getByRole('tablist', { name: '核销工作区' })).toBeVisible();
      await page
        .getByRole('region', { name: '资料导入中心' })
        .getByRole('button', { name: '我的工作', exact: true })
        .click();
    }
    const key =
      persona === 'reviewer'
        ? await main.locator('.rw-task [data-desk-key]').first().getAttribute('data-desk-key')
        : null;
    const inspected =
      persona === 'reviewer'
        ? page.waitForResponse((r) => new URL(r.url()).searchParams.has('focus_draft_id'))
        : null;
    await button.click();
    if (persona === 'reviewer') {
      const response = await inspected!;
      const record = await response.json();
      expect(key).toBe('review:' + new URL(response.url()).searchParams.get('focus_draft_id'));
      expect(key).toBe('review:' + record.drafts[0].id);
      expect(record.drafts[0].status).toBe('draft');
      expect(record.drafts[0].version).toBeGreaterThan(0);
      expect(key).toBeTruthy();
      await expect(page.getByRole('dialog', { name: '原件与凭证，一起核对' })).toContainText(
        '来源金额',
      );
      await expect(page.getByLabel('我已核对同屏原件与分录')).not.toBeChecked();
      return;
    }
    await expect(page).toHaveURL(/workspace\/documents/);
    await expect(page.locator('.dw-tabs')).toBeVisible();
    if (persona === 'desk-archive') {
      await expectArchiveBook(page, await seedBookId(request));
      await expect(page.getByRole('button', { name: '导出批次', exact: true })).toHaveAttribute(
        'aria-pressed',
        'true',
      );
    }
  });
}
test('用旧名搜索只出现一个新入口', async ({ page }) => {
  await page.goto('/');
  await expect(page.getByRole('main', { name: '我的工作' })).toBeVisible();
  await page.keyboard.press('Control+k');
  const dialog = page.getByRole('dialog');
  await dialog.getByLabel('查找企业或工作入口').fill('经营驾驶舱');
  const hit = dialog.getByRole('button', { name: /数据看板/ });
  await expect(hit).toHaveCount(1);
  await hit.click();
  await expect(page.getByRole('heading', { name: '数据看板', exact: true })).toBeVisible();
});

for (const width of [1366, 390])
  test('主管仅查看授权账套进度 ' + width, async ({ page }) => {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 768 });
    await pinPersona(page, 'reviewer');
    const group: string[] = [];
    page.on('request', (req) => {
      if (new URL(req.url()).pathname.startsWith('/api/firm/observability/insights'))
        group.push(req.url());
    });
    await page.goto('/');
    await page.getByRole('main', { name: '我的工作' }).waitFor();
    await page.keyboard.press('Control+k');
    const dialog = page.getByRole('dialog');
    await dialog.getByLabel('查找企业或工作入口').fill('数据看板');
    await dialog.getByRole('button', { name: /数据看板/ }).click();
    await expect(page.getByText('仅显示有审核权限的账套')).toBeVisible();
    await expect(page.locator('.fb-sheet tbody tr').first()).toBeVisible();
    await expect(page.getByText('财务汇总', { exact: true })).toHaveCount(0);
    expect(group).toEqual([]);
    await page.screenshot({ path: 'tmp_test/t24-review-progress-' + width + '.png' });
  });
