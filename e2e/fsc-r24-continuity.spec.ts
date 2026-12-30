import { expect, test, type APIRequestContext, type Page } from '@playwright/test';
import { checked, formalFixture } from './formal-fixtures';
import { pinPersona } from './n04-tax-fixtures';

type Fixture = Awaited<ReturnType<typeof formalFixture>>;

// CI 超时时保留最后一步和请求数，不输出原表、身份、单号或请求内容。
function observePool(page: Page, width: number) {
  const started = performance.now();
  const reads = { lists: 0, inspections: 0, details: 0, assignees: 0 };
  let writes = 0;
  let inspectionsAtRefresh: number | undefined;
  page.on('response', (response) => {
    if (
      response.request().method() === 'POST' &&
      new URL(response.url()).pathname === '/api/exception-pool/inspections' &&
      response.ok()
    )
      inspectionsAtRefresh = reads.inspections;
  });
  page.on('request', (request) => {
    const path = new URL(request.url()).pathname;
    if (request.method() === 'GET') {
      if (path === '/api/exception-pool') reads.lists++;
      if (path === '/api/exception-pool/inspections') reads.inspections++;
      if (path === '/api/exception-pool/assignees') reads.assignees++;
      if (/^\/api\/exception-pool\/items\/[^/]+$/.test(path)) reads.details++;
    }
    if (request.method() === 'POST' && path.endsWith('/resolve')) writes++;
  });
  return {
    mark(step: string) {
      console.info('[异常续办]', width, step, Math.round(performance.now() - started), {
        ...reads,
        writes,
      });
    },
    reads,
    inspectionsAtRefresh: () => inspectionsAtRefresh,
    writes: () => writes,
  };
}

async function register(request: APIRequestContext, f: Fixture, recipe: string, text: string) {
  const path = '/api/fsc/books/' + f.book.id + '/original-sheet';
  const send = async (confirm_fingerprint = '') =>
    checked(
      await request.post(path, {
        headers: f.headers,
        multipart: {
          recipe,
          confirm_fingerprint,
          file: { name: '虚构核对.csv', mimeType: 'text/csv', buffer: Buffer.from(text) },
        },
      }),
      200,
    );
  return (await send((await send()).fingerprint)).registration;
}

async function inspections(
  request: APIRequestContext,
  f: Fixture,
  page: Page,
  mark: (step: string) => void,
) {
  mark('登记水电');
  await register(
    request,
    f,
    'utilities',
    '日期,单号,小区,收费项目,收款方式,金额,退款,已解缴\n2026-10-01,W1,东,水费,现金,100,10,90.01\n合计,,,,,100,,',
  );
  mark('登记出租车');
  await register(
    request,
    f,
    'taxi_ledger',
    '日期,单号,车牌号,驾驶员编号,合同号,到期日,金额,实收,代付,押金,维修,保险,折旧\n2026-10-12,T01,川A12345,D01,C1,2026-08-01,100,55,5,20,7,8,9\n合计,,,,,,100,,,,,,',
  );
  mark('导入银行流水');
  const account = await checked(
    await request.post('/api/subledger/bank-accounts', {
      headers: f.headers,
      data: {
        book_id: f.book.id,
        name: '虚构收款户',
        currency: 'CNY',
        ledger_account_id: f.accounts[0].id,
        ledger_account_version: 1,
        aux: {},
        reason: '本地收款核对测试',
      },
    }),
  );
  await checked(
    await request.post('/api/writeoff/imports', {
      headers: f.reviewer,
      data: {
        book_id: f.book.id,
        bank: 'icbc',
        kind: 'bank_statement',
        filename: '虚构银行收款.csv',
        bank_account_id: account.id,
        idempotency_key: crypto.randomUUID(),
        reason: '连续核对虚构收款',
        content: [
          '交易序号,交易日期,账户户名,账号,对方单位名称,对方账号,借贷标志,发生额,账户余额,摘要,附言,合同编号,关联回单号',
          ...[1, 2].map(
            (n) =>
              'ST' +
              n +
              ',2026-10-20,' +
              f.company.name +
              ',622200001234,虚构客户,622200009999,贷,1200.00,8800.00,虚构租金,虚构收款,HT' +
              n +
              ',RC' +
              n,
          ),
        ].join('\n'),
      },
    }),
    200,
  );
  mark('打开异常池');
  await openPool(page, f);
  mark('巡检');
  const checks = page.getByRole('region', { name: '账套巡检' });
  await checks.getByRole('button', { name: '立即复查' }).click();
  await expect(checks).toContainText('复查完成');
  await page.getByLabel('异常状态', { exact: true }).selectOption('open');
}

async function openPool(page: Page, f: Fixture) {
  await pinPersona(page, 'accountant');
  await page.goto('/workspace/workbench');
  await page
    .getByRole('main', { name: '我的工作' })
    .getByRole('button', { name: '异常池', exact: true })
    .click();
  await page.locator('.ep-book-select select').selectOption(f.book.id);
}

for (const width of [1366, 390]) {
  test('核实改派冲突后不能带旧负责人、优先级和期限重新分派 ' + width, async ({ page, request }) => {
    await page.setViewportSize({ width, height: 844 });
    const f = await formalFixture(request, false, '改派冲突');
    const item = await checked(
      await request.post('/api/exception-pool/items', {
        headers: f.headers,
        data: {
          company_id: f.company.id,
          book_id: f.book.id,
          title: '回单待补',
          category: 'incomplete',
          assignee_id: 'local-accountant',
        },
      }),
    );
    await openPool(page, f);
    await page
      .locator('[data-exception-id="' + item.id + '"]')
      .getByRole('button', { name: '查看处理' })
      .click();
    const detail = page.getByRole('region', { name: '异常详情' });
    const assignee = detail.getByLabel('分派给');
    const priority = detail.getByLabel('分派优先级');
    const due = detail.getByLabel('分派要求完成时间');
    await expect(assignee).toHaveValue('local-accountant');
    await expect(priority).toHaveValue('normal');
    await due.fill('2027-01-05');
    const path = '/api/exception-pool/items/' + item.id;
    const reassigned = await checked(
      await request.post(path + '/assign', {
        headers: f.headers,
        data: { expected_version: item.version, assignee_id: 'local-reviewer', priority: 'urgent' },
      }),
      200,
    );
    await detail.getByLabel('解决说明').fill('虚构核查依据');
    const conflict = page.waitForResponse((r) => r.url().endsWith(path + '/resolve'));
    await detail.getByRole('button', { name: '解决异常', exact: true }).click();
    expect((await conflict).status()).toBe(409);
    await detail.getByRole('button', { name: '核实当前状态' }).click();
    await expect(detail.locator('.ep-meta')).toContainText(reassigned.assignee_name);
    await expect(assignee).toHaveValue('local-reviewer');
    await expect(priority).toHaveValue('urgent');
    await expect(due).toHaveValue('');
    await due.fill('2027-01-06');
    const updated = page.waitForResponse((r) => r.url().endsWith(path + '/assign'));
    await detail.getByRole('button', { name: '分派异常' }).click();
    expect(await (await updated).json()).toMatchObject({
      assignee_id: 'local-reviewer',
      priority: 'urgent',
      version: reassigned.version + 1,
    });
  });

  test(
    '原表与银行疑点核实后保留筛选续办，冲突和错误回执不切换 ' + width,
    async ({ page, request }) => {
      await page.setViewportSize({ width, height: 844 });
      const { mark, reads, writes: totalWrites, inspectionsAtRefresh } = observePool(page, width);
      mark('建账');
      const f = await formalFixture(request, false, '异常续办');
      await inspections(request, f, page, mark);
      const detail = page.getByRole('region', { name: '异常详情' });
      const search = page.getByLabel('搜索异常');
      for (const keyword of ['未匹配收款', '原表差异']) {
        mark(keyword + '筛选');
        await search.fill(keyword);
        await page.locator('.ep-search').getByRole('button', { name: '搜索' }).click();
        const rows = page.locator('tr[data-exception-id]');
        await expect(rows).toHaveCount(2);
        const next = await rows.nth(1).locator('strong').innerText();
        mark(keyword + '详情');
        const item = await rows.first().getAttribute('data-exception-id');
        expect(item).toBeTruthy();
        await rows.first().getByRole('button', { name: '查看处理', exact: true }).click();
        const heading = detail.locator('h4');
        await expect(heading).toContainText(keyword);
        if (keyword === '未匹配收款')
          expect(reads.inspections, '立即复查成功已带回报告，只需更新队列').toBe(
            inspectionsAtRefresh(),
          );
        const first = await heading.innerText();
        const note = detail.getByLabel('解决说明');
        await note.fill('虚构核查依据，已确认');
        const resolve = detail.getByRole('button', { name: '解决异常', exact: true });
        const verifyUnchanged = async () => {
          const before = { ...reads };
          const latest = page.waitForResponse((response) =>
            response.url().endsWith('/api/exception-pool/items/' + item),
          );
          await detail.getByRole('button', { name: '核实当前状态' }).click();
          expect((await latest).status()).toBe(200);
          await expect(resolve).toBeEnabled();
          expect(reads.details).toBe(before.details + 1);
          expect(reads.inspections, '本笔未变，不触发整账套巡检').toBe(before.inspections);
          expect(reads.lists, '本笔未变，不重复拉取队列').toBe(before.lists);
        };
        await page.route(
          '**/api/exception-pool/items/*/resolve',
          (r) => r.fulfill({ status: 409, json: { detail: '其他人员已更新，请重新核对' } }),
          { times: 1 },
        );
        await resolve.click();
        await expect(detail.getByRole('alert')).toBeVisible();
        await expect(heading).toHaveText(first);
        await expect(note).toHaveValue('虚构核查依据，已确认');
        await expect(resolve).toBeDisabled();
        mark(keyword + '冲突重读');
        await verifyUnchanged();
        await page.route(
          '**/api/exception-pool/items/*/resolve',
          (r) => r.fulfill({ json: { id: 'wrong', status: 'resolved', version: 2 } }),
          { times: 1 },
        );
        await resolve.click();
        await expect(detail.getByRole('alert')).toContainText('核实');
        await expect(heading).toHaveText(first);
        await expect(note).toHaveValue('虚构核查依据，已确认');
        await expect(resolve).toBeDisabled();
        mark(keyword + '错回执重读');
        await verifyUnchanged();
        await expect(detail.getByRole('checkbox', { name: /解决后打开下一笔/ })).toBeChecked();
        // Hold the actual list refresh so a follow-up write cannot race the automatic advance.
        let release!: () => void;
        const hold = new Promise<void>((done) => {
          release = done;
        });
        await page.route(
          (url) => url.pathname === '/api/exception-pool' && url.searchParams.get('q') === keyword,
          async (route) => {
            await hold;
            await route.continue();
          },
          { times: 1 },
        );
        mark(keyword + '解决回执');
        try {
          await resolve.click();
          await expect(detail.locator('.ep-meta')).toContainText('已解决');
          await expect(page.getByText('正在加载异常池…', { exact: true })).toBeVisible();
          await expect(detail.getByRole('button', { name: '重新打开异常' })).toBeDisabled();
          await expect(detail.getByRole('button', { name: '添加备注' })).toBeDisabled();
        } finally {
          release();
        }
        mark(keyword + '打开下一笔');
        await expect(heading).toHaveText(next);
        await expect(detail).toBeInViewport();
        await expect(note).toHaveValue('');
        await expect(page.getByLabel('异常状态', { exact: true })).toHaveValue('open');
        await expect(search).toHaveValue(keyword);
        await expect(rows).toHaveCount(1);
        await expect(detail.getByRole('status')).toContainText('已打开下一笔');
        await note.fill('复核第二笔资料');
        if (keyword === '未匹配收款') {
          let writes = 0;
          await page.route(
            '**/api/exception-pool/items/*/resolve',
            async (route) => {
              writes++;
              const result = await route.fetch();
              expect(result.status()).toBe(200);
              await route.fulfill({ status: 503, json: { code: 'result_unknown' } });
            },
            { times: 1 },
          );
          await resolve.click();
          await expect(detail.getByRole('alert')).toContainText('勿重复提交');
          await expect(resolve).toBeDisabled();
          await expect(detail.getByRole('button', { name: '添加备注' })).toBeDisabled();
          mark('503核实是否已生效');
          const before = { ...reads };
          await detail.getByRole('button', { name: '核实当前状态' }).click();
          await expect(detail.locator('.ep-meta')).toContainText('已解决');
          await expect(resolve).toHaveCount(0);
          expect(writes).toBe(1);
          await expect(rows).toHaveCount(0);
          expect(reads.lists).toBe(before.lists + 1);
          expect(reads.inspections).toBe(before.inspections + 1);
          expect(reads.assignees, '已解决时不再读取原分派人选').toBe(before.assignees);
        } else {
          await page.route(
            '**/api/exception-pool/items/*/resolve',
            (r) => r.fulfill({ status: 404, json: { detail: '异常不存在或已无权查看' } }),
            { times: 1 },
          );
          await resolve.click();
          await expect(detail.getByRole('alert')).toContainText('已无权查看');
          await expect(heading).toHaveCount(0);
          await expect(note).toHaveCount(0);
        }
        await detail.getByRole('button', { name: '关闭详情' }).click();
        mark(keyword + '完成');
      }
      expect(totalWrites()).toBe(8);
    },
  );

  test('原表凭证同批连续核对，保留选择且不代替审核 ' + width, async ({ page, request }) => {
    await page.setViewportSize({ width, height: 844 });
    const f = await formalFixture(request, false, '证据续看');
    for (const account of f.accounts) {
      await checked(
        await request.post('/api/opening/mappings', {
          headers: f.headers,
          data: {
            book_id: f.book.id,
            book_account_code: account.code,
            account_id: account.id,
            account_version: 1,
            reason: '连续核对原表凭证',
          },
        }),
      );
    }
    const record = await register(
      request,
      f,
      'management',
      '日期,部门,关联方,金额\n2026-10-18,行政部,合成甲方,8.01\n2026-10-19,财务部,合成乙方,12.02\n合计,,,20.03',
    );
    await checked(
      await request.post('/api/fsc/imports/' + record.id + '/confirm', {
        headers: f.reviewer,
        data: { expected_version: 1, expected_fingerprint: record.fingerprint },
      }),
      200,
    );
    const prepare = async (confirm_fingerprint = '') =>
      checked(
        await request.post(
          '/api/fsc/books/' + f.book.id + '/original-sheet/' + record.id + '/drafts',
          {
            headers: f.headers,
            data: { accounts: { debit: '2202', credit: '1002' }, confirm_fingerprint },
          },
        ),
        200,
      );
    expect((await prepare((await prepare()).fingerprint)).items).toHaveLength(2);
    await pinPersona(page, 'reviewer');
    await page.goto(
      '/workspace/review?review_book=' + f.book.id + '&review_company=' + f.company.id,
    );
    const rows = page.locator('[data-review-sheet]');
    await expect(rows).toHaveCount(2);
    const first = rows.filter({ hasText: '第 1 组' });
    await first.getByRole('checkbox').check();
    await first.getByRole('button', { name: /查看原表明细/ }).click();
    const modal = page.getByRole('dialog', { name: '原表明细' });
    await expect(modal).toContainText('第 1 组');
    const before = await modal.locator('strong').last().innerText();
    await modal.getByRole('button', { name: '下一组' }).click();
    await expect(modal).toContainText('第 2 组');
    await expect(modal).not.toContainText(before);
    await expect(modal.getByRole('button', { name: '下一组' })).toBeDisabled();
    await modal.getByRole('button', { name: '上一组' }).click();
    await expect(modal).toContainText(before);
    await page.keyboard.press('Escape');
    await expect(first.getByRole('checkbox')).toBeChecked();
    await expect(rows.filter({ hasText: '第 2 组' }).getByRole('checkbox')).not.toBeChecked();
    await expect(page.getByRole('button', { name: '确认批量复核' })).toHaveCount(0);
  });
}
