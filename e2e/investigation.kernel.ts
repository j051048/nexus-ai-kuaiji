import { test, expect } from '@playwright/test';
import { choosePersona } from './ui-navigation';
import { pinPersona } from './n04-tax-fixtures';
import { checked, formalFixture } from './formal-books-fixtures';

for (const width of [1366, 390]) {
  test('调查直达原业务内容 指定交接批次与双轨报告 ' + width, async ({ page, request }) => {
    test.setTimeout(150000);
    await page.setViewportSize({ width, height: 844 });
    const { headers, reviewer, book, company } = await formalFixture(request, false, 'K4-target');
    const { batch } = await checked(
      await request.post('/api/tplus/export-batches', {
        headers: reviewer,
        data: { book_id: book.id, dataset: 'vouchers', idempotency_key: crypto.randomUUID() },
      }),
    );
    const task = await checked(
      await request.post('/api/tplus-recon/tasks', {
        headers,
        data: { book_id: book.id, frequency: 'monthly', source_type: 'tplus_report' },
      }),
    );
    const balance = await checked(
      await request.get('/api/books/' + book.id + '/trial-balance', { headers }),
      200,
    );
    const csv = [
      '科目编码,科目名称,期初余额,借方发生额,贷方发生额,期末余额',
      ...balance.rows.map((r: Record<string, string | number>) =>
        [
          r.code,
          r.name,
          ...['opening', 'debit', 'credit', 'closing'].map((k) =>
            (Number(r[k + '_cents']) / 100).toFixed(2),
          ),
        ].join(','),
      ),
    ].join('\r\n');
    const report = await checked(
      await request.post('/api/tplus-recon/tasks/' + task.id + '/runs', {
        headers,
        data: {
          expected_version: task.version,
          idempotency_key: crypto.randomUUID(),
          source_name: '合成对账',
          source_content: csv,
        },
      }),
    );
    await pinPersona(page, 'accountant');
    for (const [goal, label, id] of [
      ['tplus_receipt', '交接批次', batch.id],
      ['tplus_report', '双轨报告', report.id],
    ]) {
      await page.goto(
        '/workspace/delivery?book=' + book.id + '&company=' + company.id + '&period=2026-10',
      );
      const card = page.getByRole('region', { name: '交付阻断调查' }).first();
      await expect(card).toContainText(book.name, { timeout: 16000 });
      await card.locator('.ki-other summary').click();
      await card.getByLabel('核查内容').selectOption(goal);
      await card.getByRole('combobox', { name: new RegExp(label) }).selectOption(id);
      await card.getByRole('button', { name: '核查选定来源' }).click();
      await card.getByRole('button', { name: '核实后前往原业务页' }).click();
      if (goal === 'tplus_receipt') {
        await expect(page.getByLabel('选择导出批次')).toHaveValue(batch.id, { timeout: 15000 });
        await expect(page.getByText('匹配版本', { exact: true })).toBeVisible();
      } else {
        await expect(
          page.getByText('最新对账运行 v' + report.version_no, { exact: true }),
        ).toBeVisible({ timeout: 15000 });
      }
      const url = new URL(page.url());
      expect(url.searchParams.get('tplus_id')).toBe(id);
      url.searchParams.set('tplus_version', '999');
      await page.goto(url.href);
      await expect(page.getByText(/已变化，请返回重新核查/)).toBeVisible({ timeout: 15000 });
    }
  });

  for (const goal of ['tplus_report', 'tplus_receipt', 'delivery_blocker']) {
    test('调查直达原业务内容 ' + goal + ' ' + width, async ({ page, request }) => {
      test.setTimeout(75000);
      await page.setViewportSize({ width, height: 844 });
      const { token } = await (await request.get('/api/session?persona=accountant')).json();
      const response = await request.post('/api/books', {
        headers: { Authorization: 'Bearer ' + token },
        data: { name: 'K4-handoff-' + crypto.randomUUID().slice(0, 6), period: '2026-10' },
      });
      expect(response.status()).toBe(201);
      const a = await response.json();
      await page.goto('/');
      await choosePersona(page, 'accountant');
      await page.goto(
        '/workspace/delivery?book=' + a.id + '&company=' + a.company_id + '&period=2026-10',
      );
      const card = page.getByRole('region', { name: '交付阻断调查' }).first();
      await expect(card).toContainText(a.name, { timeout: 16000 });
      if (goal === 'delivery_blocker') {
        await card.getByRole('button', { name: '开始调查' }).click();
        await expect(card).toContainText('月结检查尚未核实', { timeout: 15000 });
      } else {
        await card.locator('.ki-other summary').click();
        await card.getByLabel('核查内容').selectOption(goal);
        await card.getByRole('button', { name: '核查选定来源' }).click();
      }
      await card.getByRole('button', { name: '核实后前往原业务页' }).click();
      if (goal === 'delivery_blocker') {
        await expect(page.locator('#formal-close')).toBeVisible({ timeout: 15000 });
      } else {
        const group = page.getByRole('group', { name: '主账设置与 T+ 交接分区' });
        const name = goal === 'tplus_report' ? '双轨对账' : '回执登记';
        await expect(group.getByRole('button', { name })).toHaveAttribute('aria-pressed', 'true', {
          timeout: 15000,
        });
        await expect(page.locator('[data-work-source="tplus"]')).toHaveAttribute(
          'data-work-book',
          a.id,
        );
      }
      const url = new URL(page.url());
      expect(url.searchParams.get('book')).toBe(a.id);
      expect(url.searchParams.get('company')).toBe(a.company_id);
      expect(url.searchParams.get('period')).toBe('2026-10');
    });
  }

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
    let accepted!: (id: string) => void;
    const receipt = new Promise<string>((resolve) => {
      accepted = resolve;
    });
    await page.route('**/api/agent-runtime/runs', async (route) => {
      const response = await route.fetch();
      expect(response.status()).toBe(202);
      const row = await response.json();
      expect(row.book_id).toBe(a.id);
      expect(row.id).toBeTruthy();
      accepted(row.id);
      await hold;
      // The old view cancels its fetch on unmount. No other error is expected.
      await route.fulfill({ response });
    });
    await panel.getByRole('button', { name: '开始调查' }).click();
    const posted = await receipt;
    try {
      await company.selectOption(b.company_id);
      await expect(panel).toContainText(b.name);
    } finally {
      release();
    }
    await page.unrouteAll({ behavior: 'wait' });
    await expect
      .poll(
        async () => {
          const runs = await (
            await request.get('/api/agent-runtime/runs?book_id=' + a.id, { headers })
          ).json();
          const run = runs.items.find((r: { id: string }) => r.id === posted);
          return [run?.book_id, run?.state];
        },
        { timeout: 15000 },
      )
      .toEqual([a.id, 'partial']);
    await expect(panel).toContainText(b.name);
    await expect(panel).not.toContainText(a.name);
    await expect(panel.getByRole('button', { name: '开始调查' })).toBeVisible();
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
