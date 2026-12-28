import { expect, type APIRequestContext, type Page } from '@playwright/test';

/** 预置演示账套（正式、2026-10）的固定名称，使共享库 E2E 不再依赖“默认第一本账套”。 */
export const SEED_BOOK = {
  name: '宁波澄光精密科技有限公司',
  period: '2026-10',
} as const;

/** 巡检条数取决于账套登记过哪些原表。写入原表和验证空账套时使用独立账套。 */
export async function freshInspectionBook(
  request: APIRequestContext,
  name: string,
): Promise<string> {
  const session = await request.get('/api/session?persona=accountant');
  expect(session.ok()).toBe(true);
  const { token } = await session.json();
  const response = await request.post('/api/books', {
    headers: { Authorization: 'Bearer ' + token },
    data: { name: name + ' ' + crypto.randomUUID().slice(0, 8), period: SEED_BOOK.period },
  });
  expect(response.status()).toBe(201);
  return (await response.json()).id;
}

/**
 * 通过真实 API 分页找到预置演示账套。共享 E2E 数据库里前置用例会创建名称更靠前的
 * 账套，页面列表和各单位工作安排均按名称排序，因此不能依赖默认选中项。
 */
export async function seedBookId(request: APIRequestContext): Promise<string> {
  const session = await request.get('/api/session?persona=accountant');
  expect(session.ok(), '种子会计会话应可用').toBe(true);
  const { token } = (await session.json()) as { token: string };
  const headers = { Authorization: `Bearer ${token}` };
  let offset = 0;
  for (;;) {
    const response = await request.get(`/api/workbench?limit=100&offset=${offset}`, { headers });
    expect(response.ok(), '账套工作台应可分页读取').toBe(true);
    const payload = (await response.json()) as {
      books: Array<{ id: string; name?: string; period?: string }>;
      pagination?: { has_more?: boolean };
    };
    const book = payload.books.find(
      (entry) => entry.name === SEED_BOOK.name && entry.period === SEED_BOOK.period,
    );
    if (book) return book.id;
    if (!payload.pagination?.has_more || payload.books.length === 0) break;
    offset += payload.books.length;
  }
  throw new Error(`未找到预置演示账套：${SEED_BOOK.name} · ${SEED_BOOK.period}`);
}

/** 在页面的“当前账套”下拉中显式选中指定账套（必须先保证该选项已加载）。 */
export async function selectSeedBook(
  page: Page,
  bookId: string,
  label = '当前账套',
): Promise<void> {
  const book = page.getByLabel(label);
  await expect(book).toBeEnabled({ timeout: 30_000 });
  await expect(book.locator(`option[value="${bookId}"]`)).toHaveCount(1, { timeout: 30_000 });
  if ((await book.inputValue()) !== bookId) await book.selectOption(bookId);
  await expect(book).toHaveValue(bookId);
}

/** 单账套直接办理，多企业档案员须先明确选择，不能自动使用列表第一项。 */
export async function expectArchiveBook(page: Page, bookId: string) {
  const books = page.getByLabel('当前账套');
  const period = page.getByLabel('当前会计期间', { exact: true });
  await expect(books.locator(`option[value="${bookId}"]`)).toHaveCount(1);
  if ((await books.locator('option:not([value=""])').count()) > 1) {
    await expect(books).toHaveValue('');
    await expect(period).toHaveValue('');
    await expect(page.getByText('尚未选择账套，请先在上方选择可访问的账套。')).toBeVisible();
    await selectSeedBook(page, bookId);
  }
  await expect(books).toHaveValue(bookId);
  await expect(period).toHaveValue(SEED_BOOK.period);
}
