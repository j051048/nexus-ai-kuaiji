import { expect, test } from '@playwright/test';
import { choosePersona } from './ui-navigation';

for (const width of [1366, 390]) {
  test('按单号筛选、翻页和选择第 41 条以后的来源 ' + width, async ({ page, request }) => {
    test.setTimeout(70000);
    await page.setViewportSize({ width, height: 844 });
    const { token } = await (await request.get('/api/session?persona=accountant')).json();
    const headers = { Authorization: 'Bearer ' + token };
    const tag = crypto.randomUUID().slice(0, 8);
    const created = await request.post('/api/books', {
      headers,
      data: { name: 'K4-page-' + tag, period: '2026-10' },
    });
    expect(created.status()).toBe(201);
    const book = await created.json();
    const response = await request.post('/api/books/' + book.id + '/imports', {
      headers,
      data: {
        source_name: '核对分页',
        rows: Array.from({ length: 42 }, (_, index) => ({
          external_id: tag + '-' + index,
          date: index === 41 ? '2026-10-01' : '2026-10-03',
          description: '合成业务',
          counterparty: '供应商',
          amount: index + 1 + '.01',
          direction: 'expense',
          evidence_ref: '合成回单' + index,
        })),
      },
    });
    expect(response.status()).toBe(200);
    await page.goto('/');
    await choosePersona(page, 'accountant');
    await page.goto(
      '/workspace/delivery?book=' + book.id + '&company=' + book.company_id + '&period=2026-10',
    );
    const card = page.getByRole('region', { name: '交付阻断调查' }).first();
    await card.locator('.ki-other summary').click({ timeout: 14000 });
    const select = card.getByRole('combobox', { name: '银行流水', exact: true });
    await expect(select.locator('option')).toHaveCount(41);
    await card.getByRole('button', { name: '银行流水下一页' }).click({ timeout: 3000 });
    await expect(select.locator('option')).toHaveCount(3);
    await expect(select).toContainText('42.01');
    await card.getByLabel('查找银行流水', { exact: true }).fill(tag + '-41');
    await card.getByRole('button', { name: '查询银行流水', exact: true }).click();
    await expect(select.locator('option')).toHaveCount(2);
    await select.selectOption({ index: 1 });
    await expect(select).toContainText('42.01');
    expect(await card.evaluate((el) => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1);
    await expect(select.locator('option:checked')).toContainText('42.01');
    await expect(card.getByRole('button', { name: '核查选定来源' })).toBeDisabled();
  });
}

for (const width of [1366, 390]) {
  test('合成历史补页、过期来源重选、等待超时仍可接管 ' + width, async ({ page, request }) => {
    await page.setViewportSize({ width, height: 844 });
    const { token } = await (await request.get('/api/session?persona=accountant')).json();
    const created = await request.post('/api/books', {
      headers: { Authorization: 'Bearer ' + token },
      data: { name: 'K4-history-' + crypto.randomUUID().slice(0, 8), period: '2026-10' },
    });
    expect(created.status()).toBe(201);
    const book = await created.json();
    const scope = { company_id: book.company_id, book_id: book.id, period: book.period };
    const row = {
      ...scope,
      company_name: '测试单位',
      book_name: book.name,
      id: 'original',
      state: 'stale',
      created_ms: 1000,
      mode: 'rules',
      goal: 'tplus_report',
      reads: 1,
      version: 2,
      packages: [],
      package_versions: {},
      finding: null,
    };
    const posts: Record<string, unknown>[] = [];
    await page.route('**/api/agent-runtime/options?**', (route) =>
      route.fulfill({
        json: {
          ...scope,
          handoff: true,
          options: {
            tplus_report: {
              items: [{ id: 'new-source', label: '本期双轨报告第 2 版' }],
              more: false,
            },
          },
        },
      }),
    );
    await page.route('**/api/agent-runtime/runs**', (route) => {
      const r = route.request(),
        url = new URL(r.url());
      if (url.pathname.endsWith('/events')) return route.fulfill({ json: { items: [] } });
      if (r.method() === 'POST') posts.push(r.postDataJSON());
      else if (url.pathname.endsWith('/runs')) {
        expect(url.searchParams.get('company_id')).toBe(book.company_id);
        const second = url.searchParams.get('offset') === '20';
        return route.fulfill({
          json: {
            items: second ? [row] : [{ ...row, id: 'one', state: 'cost_reconciled' }],
            more: !second,
          },
        });
      }
      return route.fulfill({
        json: posts.length ? { ...row, id: 'two', state: 'queued', queue_timeout: true } : row,
      });
    });
    await page.goto('/');
    await choosePersona(page, 'accountant');
    await page.goto(
      '/workspace/delivery?book=' + book.id + '&company=' + book.company_id + '&period=2026-10',
    );
    const card = page.locator('.ki-launch').first();
    const records = card.getByRole('combobox', { name: /最近的交付调查/ });
    await expect(records).toContainText('费用已核对，调查未完成', { timeout: 12000 });
    await card.getByRole('button', { name: '调查记录下一页' }).click();
    await expect(records).toContainText('依据已过期');
    await records.selectOption('original');
    await expect(card).toContainText('调查依据已变化');
    await card.getByRole('button', { name: '重新调查' }).click({ timeout: 3500 });
    const submit = card.getByRole('button', { name: '核查选定来源' });
    await expect(submit).toBeDisabled();
    expect(posts).toHaveLength(0);
    await card
      .getByRole('combobox', { name: '双轨报告', exact: true })
      .selectOption('new-source', { timeout: 4000 });
    await submit.click();
    await expect(card).toContainText('后台等待已超过');
    expect(posts).toHaveLength(1);
    expect(posts[0]).toMatchObject({
      parent_run_id: 'original',
      goal: 'tplus_report',
      selection: { source_id: 'new-source' },
    });
    await expect(card.getByRole('button', { name: '取消调查' })).toBeEnabled();
    await expect(card.getByRole('button', { name: '人工接管' })).toBeVisible();
  });
}
