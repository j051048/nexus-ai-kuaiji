import { expect, test, type Page } from '@playwright/test';
import { seedBookId } from './seed-book';
import { openNavigation } from './ui-navigation';

// A page can finish rendering before the secondary book list returns.
// Let in-flight reads settle during teardown and ignore late interception
// errors, which cannot affect assertions that already passed.
test.afterEach(async ({ page }) => {
  await page.unrouteAll({ behavior: 'ignoreErrors' });
});

// Use the real local book and API, limiting just the list to the single-book
// scope seen on the shared-centre review screen.
async function oneBook(page: Page, id: string, writable = true) {
  await page.route('**/api/workbench?**', async (route) => {
    const response = await route.fetch();
    const payload = await response.json();
    const books = payload.books.filter((book: { id: string }) => book.id === id);
    if (!writable) for (const book of books) book.permissions.edit = false;
    await route.fulfill({
      response,
      json: { ...payload, books, pagination: { ...payload.pagination, has_more: false } },
    });
  });
}

async function menu(page: Page, name: string, group = '总账菜单') {
  await openNavigation(page);
  await page
    .getByRole('navigation', { name: group, exact: true })
    .getByRole('button', { name, exact: true })
    .click();
}

const picker = (page: Page) => page.getByLabel('选择单位、账套和月份', { exact: true });

for (const width of [1920, 390]) {
  test('批量复核未选账套时唯一账套直达资料导入和总账 ' + width, async ({ page, request }) => {
    test.setTimeout(90000);
    const id = await seedBookId(request);
    await page.setViewportSize({ width, height: 860 });
    await oneBook(page, id);
    await page.goto('/workspace/review');
    await expect(page.getByRole('heading', { name: /集中复核/ })).toBeVisible();
    await menu(page, '资料导入', '常用功能');
    await expect(page.getByLabel('办理账套')).toHaveValue(id);
    await expect(page.getByRole('heading', { name: '导入资料' })).toBeVisible();
    await expect(page).toHaveURL(/desk=import/);
    await page.goto('/workspace/review');
    await menu(page, '常用凭证');
    await expect(page.locator('h1', { hasText: '常用凭证' })).toBeVisible();
    await menu(page, '凭证管理');
    await expect(page.locator('h1', { hasText: '凭证管理' })).toBeVisible();
    await menu(page, '填制凭证');
    await expect(
      page.locator('details[open] > summary', { hasText: '手工凭证办理' }),
    ).toBeVisible();
    await menu(page, '现金流量分配');
    await expect(page.getByRole('heading', { name: '现金流量分配' })).toBeVisible();
    await menu(page, '期初余额');
    await expect(page.locator('h1', { hasText: '期初余额与差异核对' })).toBeVisible();
    for (const [name, tab] of [
      ['科目余额表', '科目余额表'],
      ['明细账', '科目明细账'],
      ['辅助余额表', '辅助账'],
    ]) {
      await menu(page, name);
      await expect(
        page.getByLabel('账簿类型').getByRole('button', { name: tab, exact: true }),
      ).toHaveAttribute('aria-pressed', 'true');
      await expect(page).toHaveURL(new RegExp('book=' + id));
    }
    await menu(page, '凭证审核');
    await expect(page.getByRole('heading', { name: /集中复核/ })).toBeVisible();
  });
}

test('资料导入返回我的工作后，同一菜单可再次进入', async ({ page, request }) => {
  const id = await seedBookId(request);
  await page.goto('/workspace/review?book=' + id);
  await expect(picker(page)).toHaveValue(id);
  await menu(page, '资料导入', '常用功能');
  const center = page.getByRole('region', { name: '资料导入中心' });
  await expect(page.getByLabel('办理账套')).toHaveValue(id);
  await center.getByRole('button', { name: '我的工作', exact: true }).click();
  await expect(center).toHaveCount(0);
  await expect(page).not.toHaveURL(/desk=import/);
  await menu(page, '资料导入', '常用功能');
  await expect(page.getByLabel('办理账套')).toHaveValue(id);
});

test('多账套明确选择，换菜单后只打开最后一次请求', async ({ page, request }) => {
  const id = await seedBookId(request);
  await page.goto('/workspace/review');
  await menu(page, '常用凭证');
  const prompt = page.getByRole('group', { name: '选择账套', exact: true });
  await expect(prompt).toBeInViewport();
  await expect(prompt).toContainText('常用凭证');
  await menu(page, '资料导入', '常用功能');
  await expect(prompt).toContainText('资料导入');
  await expect(page).toHaveURL(/workspace\/review/);
  await picker(page).selectOption(id);
  await expect(page.getByLabel('办理账套')).toHaveValue(id);
});

test('账套读取失败时说明缺项和下一步，重试后继续原菜单', async ({ page }) => {
  let calls = 0;
  await page.route('**/api/workbench?**', async (route) => {
    calls += 1;
    if (calls === 1) {
      await route.fulfill({ status: 503, json: { detail: '合成账套读取故障' } });
      return;
    }
    await route.fallback();
  });
  await page.goto('/workspace/review');
  await menu(page, '常用凭证');
  const failure = page.getByRole('alert');
  await expect(failure).toContainText('账套读取失败');
  await expect(failure).toContainText('常用凭证');
  await expect(failure).toContainText('缺项');
  await expect(failure).toContainText('责任岗');
  await expect(failure).toContainText('下一步');
  await failure.getByRole('button', { name: '重新读取账套', exact: true }).click();
  const prompt = page.getByRole('group', { name: '选择账套', exact: true });
  await expect(prompt).toContainText('请先选择账套，再打开常用凭证');
  await prompt
    .getByRole('button', { name: /2026-10/ })
    .first()
    .click();
  await expect(page.locator('h1', { hasText: '常用凭证' })).toBeVisible();
});

test('单账套只有只读权时不自动打开资料导入', async ({ page, request }) => {
  const id = await seedBookId(request);
  await oneBook(page, id, false);
  await page.goto('/workspace/review');
  await menu(page, '资料导入', '常用功能');
  await expect(page.getByText('没有可编辑的账套', { exact: true })).toBeVisible();
  await expect(page).toHaveURL(/workspace\/review/);
});

test('指定的账套已不可见时，不自动改用唯一的其他账套', async ({ page, request }) => {
  const id = await seedBookId(request);
  await oneBook(page, id);
  await page.goto('/workspace/review?book=book-unavailable');
  await menu(page, '常用凭证');
  const prompt = page.getByRole('group', { name: '选择账套', exact: true });
  await expect(prompt.getByRole('button', { name: /2026-10/ })).toBeInViewport();
  await expect(page).toHaveURL(/book=book-unavailable/);
  await prompt.getByRole('button', { name: /2026-10/ }).click();
  await expect(page.locator('h1', { hasText: '常用凭证' })).toBeVisible();
  await expect(page).toHaveURL(new RegExp('book=' + id));
});

test('单账套读取中改点其他功能，不会被旧请求带回', async ({ page, request }) => {
  const id = await seedBookId(request);
  await oneBook(page, id);
  let release!: () => void;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route('**/api/workbench?**', async (route) => {
    await gate;
    await route.fallback();
  });
  try {
    await page.goto('/workspace/review');
    await menu(page, '常用凭证');
    await expect(picker(page)).toBeDisabled();
    await menu(page, '数据看板', '常用功能');
    await expect(page).toHaveURL(/workspace\/insights/);
  } finally {
    release();
  }
  await expect(picker(page).locator('option').nth(1)).toBeAttached();
  await expect(page.getByRole('heading', { name: '数据看板', exact: true })).toBeVisible();
  await expect(page).toHaveURL(/workspace\/insights/);
});

for (const manual of [true, false]) {
  test(
    '总账重复点同一菜单恢复目标内容 ' + (manual ? '填制凭证' : '科目余额表'),
    async ({ page, request }) => {
      const id = await seedBookId(request);
      const title = manual ? '填制凭证' : '科目余额表';
      const manualSummary = page.locator('details[open] > summary', { hasText: '手工凭证办理' });
      const tabs = page.getByLabel('账簿类型');
      const trial = tabs.getByRole('button', { name: '科目余额表', exact: true });
      await page.goto('/workspace/review?book=' + id);
      await expect(picker(page)).toHaveValue(id);
      await menu(page, title);
      if (manual) {
        await expect(manualSummary).toBeVisible();
        await page.getByRole('button', { name: '返回账簿（保留筛选）' }).click();
        await expect(manualSummary).toHaveCount(0);
      } else {
        await expect(trial).toHaveAttribute('aria-pressed', 'true');
        await tabs.getByRole('button', { name: '辅助账', exact: true }).click();
        await expect(trial).toHaveAttribute('aria-pressed', 'false');
      }
      await menu(page, title);
      if (manual) await expect(manualSummary).toBeVisible();
      else await expect(trial).toHaveAttribute('aria-pressed', 'true');
      await expect(picker(page)).toHaveValue(id);
    },
  );
}
