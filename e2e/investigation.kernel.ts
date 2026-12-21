import { test, expect } from '@playwright/test';
import { choosePersona } from './ui-navigation';
import { pinPersona } from './n04-tax-fixtures';

for (const width of [1366, 390]) {
  test('无模型交付调查、只读回放和切换企业 ' + width, async ({ page, request }) => {
    test.setTimeout(85000);
    await page.setViewportSize({ width, height: 844 });
    const { token } = await (await request.get('/api/session?persona=accountant')).json();
    const headers = { Authorization: 'Bearer ' + token };
    async function create() {
      const name = 'K4-' + crypto.randomUUID().slice(0, 7);
      const response = await request.post('/api/books', {
        headers,
        data: { name, period: '2026-10' },
      });
      expect(response.status()).toBe(201);
      return response.json();
    }
    const a = await create(),
      b = await create();
    await page.goto('/');
    await choosePersona(page, 'accountant');
    await page.goto(
      '/workspace/delivery?book=' + a.id + '&company=' + a.company_id + '&period=2026-10',
    );
    const card = page.getByRole('region', { name: '交付阻断调查' }).first();
    await expect(card).toContainText(a.name, { timeout: 16000 });
    await card.getByRole('button', { name: '开始调查' }).click();
    await expect(card).toContainText('月结检查尚未核实', { timeout: 15000 });
    await card.getByRole('button', { name: '查看证据与回放' }).click();
    await expect(card).toContainText('模型费用 ¥0.00');
    await card.locator('summary').first().click();
    await expect(card).toContainText('证据版本');
    expect(await card.evaluate((el) => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1);
    await card.getByRole('button', { name: '返回调查结果' }).click();
    await card.getByRole('button', { name: '返回调查入口' }).click();
    await page.reload();
    await expect(card).toContainText(a.name, { timeout: 16000 });
    await card.getByRole('combobox', { name: /最近的交付调查/ }).selectOption({ index: 1 });
    await expect(card).toContainText('月结检查尚未核实');
    await card.getByRole('button', { name: '刷新调查依据' }).click();
    await expect(card).toContainText('未找到月结检查记录');
    await card.locator('.ki-other summary').click();
    await card.getByLabel('核查内容').selectOption('tplus_report');
    await expect(card.getByRole('link', { name: '前往迁移页' })).toHaveAttribute(
      'href',
      /workspace\/migration/,
    );
    await card.getByRole('button', { name: '核查选定来源' }).click();
    await expect(card).toContainText('本期双轨对账报告', { timeout: 12000 });
    await expect(card.getByRole('button', { name: '核实后前往原业务页' })).toBeVisible();
    await card.getByRole('button', { name: '返回调查入口' }).click();
    await page.getByRole('button', { name: '打开智能财税助手', exact: true }).click();
    const dialog = page.getByRole('dialog', { name: '智能财税助手', exact: true });
    const company = dialog.getByLabel('当前查询子公司', { exact: true });
    await company.selectOption(a.company_id);
    const panel = dialog.getByRole('region', { name: '交付阻断调查' });
    await expect(panel).toBeVisible();
    const selector = panel.getByLabel('调查账套与期间');
    if (await selector.count()) await selector.selectOption(a.id);
    let release!: () => void;
    const hold = new Promise<void>((resolve) => {
      release = resolve;
    });
    await page.route('**/api/agent-runtime/runs', async (route) => {
      const response = await route.fetch();
      await hold;
      await route.fulfill({ response }).catch(() => {});
    });
    const posted = page.waitForRequest(
      (r) => r.method() === 'POST' && r.url().endsWith('/agent-runtime/runs'),
    );
    await panel.getByRole('button', { name: '开始调查' }).click();
    await posted;
    await company.selectOption(b.company_id);
    release();
    await expect(panel).toContainText(b.name);
    await expect(panel).not.toContainText(a.name);
    await expect(panel.getByRole('button', { name: '开始调查' })).toBeVisible();
    const runs = await (
      await request.get('/api/agent-runtime/runs?book_id=' + a.id, { headers })
    ).json();
    expect(runs.items[0].book_id).toBe(a.id);
    expect(runs.items.some((r: { state: string }) => r.state === 'partial')).toBeTruthy();
  });

  test('合成多批次响应要求显式补选，过期后新建关联调查 ' + width, async ({ page, request }) => {
    await page.setViewportSize({ width, height: 844 });
    const { token } = await (await request.get('/api/session?persona=accountant')).json();
    const response = await request.post('/api/books', {
      headers: { Authorization: 'Bearer ' + token },
      data: { name: 'K4-batch-' + width, period: '2026-10' },
    });
    expect(response.status()).toBe(201);
    const book = await response.json();
    await page.goto('/');
    await choosePersona(page, 'accountant');
    const path = '/api/agent-runtime/runs';
    const row = {
      id: 'first',
      company_id: book.company_id,
      book_id: book.id,
      company_name: book.name,
      book_name: book.name,
      period: '2026-10',
      mode: 'rules',
      version: 2,
      reads: 1,
      state: 'waiting_input',
      packages: ['latest', 'previous'],
      package_versions: { latest: 12, previous: 9 },
      finding: null,
    };
    let selected = '',
      parent = '';
    await page.route('**/api/agent-runtime/runs**', async (route) => {
      const req = route.request(),
        url = new URL(req.url());
      if (url.pathname === path && req.method() === 'GET')
        return route.fulfill({ json: { items: [] } });
      if (url.pathname.endsWith('/events'))
        return route.fulfill({ json: { items: [{ code: 'delivery.status', seq: 2 }] } });
      if (url.pathname.endsWith('/input')) {
        const body = req.postDataJSON();
        expect(body.expected_version).toBe(2);
        selected = body.package_id;
        row.state = 'stale';
        row.version++;
      }
      if (url.pathname === path && req.method() === 'POST' && selected) {
        parent = req.postDataJSON().parent_run_id;
        row.id = 'second';
        row.state = 'queued';
        row.reads = 0;
      }
      return route.fulfill({ json: row });
    });
    await page.goto(
      '/workspace/delivery?book=' + book.id + '&company=' + book.company_id + '&period=2026-10',
    );
    const card = page.getByRole('region', { name: '交付阻断调查' }).first();
    await card.getByRole('button', { name: '开始调查' }).click();
    await expect(card.getByRole('button', { name: /12 版.*最新/ })).toBeVisible();
    expect(selected).toBe('');
    await card.getByRole('button', { name: /9 版/ }).click();
    await expect(card).toContainText('调查依据已变化');
    expect(selected).toBe('previous');
    await card.getByRole('button', { name: '重新调查' }).click();
    await expect(card).toContainText('排队中');
    expect(parent).toBe('first');
  });

  test('主动提醒按需核查交付 ' + width, async ({ page, request }) => {
    test.setTimeout(85000);
    await page.setViewportSize({ width, height: 844 });
    const { token } = await (await request.get('/api/session?persona=accountant')).json();
    const headers = { Authorization: 'Bearer ' + token },
      tag = crypto.randomUUID().slice(0, 8);
    const created = await request.post('/api/books', {
      headers,
      data: { name: 'K4-' + tag, period: '2026-10' },
    });
    expect(created.status()).toBe(201);
    const book = await created.json();
    const imported = await request.post('/api/books/' + book.id + '/imports', {
      headers,
      data: {
        source_name: '合成主动检查',
        rows: [
          {
            external_id: tag,
            date: '2026-10-03',
            description: '合成办公耗材',
            counterparty: '合成供应商',
            amount: '100.01',
            direction: 'expense',
            evidence_ref: '合成回单' + tag,
          },
        ],
      },
    });
    expect(imported.status()).toBe(200);
    const drafts = await request.post('/api/books/' + book.id + '/suggestions', { headers });
    expect(drafts.status()).toBe(200);
    await pinPersona(page, 'accountant');
    await page.goto('/workspace/workbench');
    await page
      .getByRole('main', { name: '我的工作' })
      .getByRole('button', { name: '异常池', exact: true })
      .click({ timeout: 20000 });
    await page.locator('.ep-book-select select').selectOption(book.id);
    const inspections = page.getByRole('region', { name: '账套巡检' });
    await inspections.getByRole('button', { name: '立即复查', exact: true }).click();
    await expect(inspections).toContainText('复查完成');
    const close = inspections.locator('[data-inspection="close"]');
    await close.getByRole('button', { name: '从提醒核查交付' }).click({ timeout: 12000 });
    await expect(close).toContainText('由主动检查提醒发起');
    await expect(close).toContainText('月结检查尚未核实', { timeout: 15000 });
    await close.getByRole('button', { name: '查看证据与回放' }).click();
    await expect(close).toContainText('模型费用 ¥0.00');
    expect(
      await close.locator('.ki-card').evaluate((card) => card.scrollWidth - card.clientWidth),
    ).toBeLessThanOrEqual(1);
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth - innerWidth),
    ).toBeLessThanOrEqual(1);
  });

  test('排队时可以取消和接管 ' + width, async ({ page, request }) => {
    await page.setViewportSize({ width, height: 844 });
    const { token } = await (await request.get('/api/session?persona=accountant')).json();
    const response = await request.post('/api/books', {
      headers: { Authorization: 'Bearer ' + token },
      data: { name: 'K4-hold-' + width, period: '2026-10' },
    });
    expect(response.status()).toBe(201);
    const book = await response.json();
    await page.goto('/');
    await choosePersona(page, 'accountant');
    await page.goto(
      '/workspace/delivery?book=' + book.id + '&company=' + book.company_id + '&period=2026-10',
    );
    const panel = page.getByRole('region', { name: '交付阻断调查' }).first();
    await panel.getByRole('button', { name: '开始调查' }).click();
    await panel.getByRole('button', { name: '取消调查' }).click();
    await expect(panel).toContainText('已取消');
    await panel.getByRole('button', { name: '返回调查入口' }).click();
    await panel.getByRole('button', { name: '开始调查' }).click();
    const take = panel.getByRole('button', { name: '人工接管' });
    await expect(take).toBeDisabled();
    await panel.getByLabel('接管理由').selectOption('来源有误');
    await take.click();
    await expect(panel).toContainText('已接管');
    await panel.getByRole('button', { name: '查看证据与回放' }).click();
    await expect(panel).toContainText('来源有误');
  });
}
