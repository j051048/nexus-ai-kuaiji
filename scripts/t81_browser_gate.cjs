// Run once against a fresh p02_browser_server.py --t81 and isolated Vite.
// --akr targets the separate local AKR host. No business response is intercepted.
const path = require('node:path');
const fs = require('node:fs');
const { chromium, expect } = require('@playwright/test');
const host = fs.realpathSync(process.argv[2]);
const root = fs.realpathSync('tmp_test') + path.sep;
const akr = process.argv[3] === '--akr';
const baseURL = akr ? 'http://127.0.0.1:18981' : 'http://127.0.0.1:18180';
if (
  !host.startsWith(root) ||
  !fs.existsSync(path.join(host, 'ready.json')) ||
  fs.existsSync(path.join(host, 'stop'))
)
  throw Error('Expected running T81 host inside tmp_test');
const fixture = JSON.parse(fs.readFileSync(path.join(host, 'fixture-private.json'), 'utf8'));
const { books, live, accounts } = fixture.cases.t81;
const continuous = process.argv[3] === '--continuous';
if (
  akr &&
  (fixture.auth_origin !== 'https://c01-auth.example.test' ||
    fixture.auth_local_origin !== 'http://127.0.0.1:18982' ||
    !fs.existsSync(path.join(host, 'worker-ready')))
)
  throw Error('Expected an isolated AKR host and local C01 password grants');
if (
  new URL(fixture.auth_local_origin).hostname !== '127.0.0.1' ||
  (continuous ? !fixture.cases.t81.continuous || books.length !== 0 : books.length !== 10) ||
  live.length !== 5 ||
  new Set(live.map((b) => b.company_id)).size !== 5 ||
  new Set(Object.values(accounts).map((a) => a.user_id)).size !== 5 ||
  !['A', 'B', 'C', 'D', 'E'].every((k) => accounts[k].email.endsWith('@example.test'))
)
  throw Error('Expected synthetic T81 fixture');
const trial =
  process.argv[3] === '--trial'
    ? require('./t108_browser_trial.cjs')({ host, accounts, fixture, expect, baseURL, books, live })
    : null;
const sheetMode = process.argv[3] === '--sheet';
const industryMode = process.argv[3] === '--industry';
const auditMode = process.argv[3] === '--audit';
const directory = path.join(
  host,
  akr
    ? 'akr-browser'
    : sheetMode
      ? 'sheet-browser'
      : industryMode
        ? 'industry-browser'
        : continuous
          ? 'continuous-browser'
          : 't81-browser',
);
fs.mkdirSync(directory, { mode: 0o700 });
const out = path.join(directory, 'check');
const url = (name, b, append = '') =>
  '/workspace/' +
  name +
  '?company=' +
  b.company_id +
  '&period=' +
  b.period +
  '&book=' +
  b.id +
  append;
const info = async (p, id) => {
  await p.evaluate(() => document.fonts.ready.then(() => true));
  const txt = await p.locator('body').innerText();
  fs.writeFileSync(out + '-' + id + '.txt', txt.replace(/[\w.-]+@[\w.-]+/g, '测试账号'));
  console.log(
    id,
    new URL(p.url()).pathname,
    txt.length,
    await p.evaluate(() => [innerWidth, document.documentElement.scrollWidth]),
  );
  await p.screenshot({ path: out + '-' + id + '.png' });
};
const run = async (fn) => {
  const browser = await chromium.launch({ args: ['--disable-background-networking'] });
  try {
    async function open(k, w = 1400, path = '/') {
      const customer =
        continuous && k.startsWith('contact-') ? fixture.cases.t81.recipients[k.slice(8)] : null;
      if (
        customer &&
        (!customer.email.endsWith('@example.test') ||
          Object.values(accounts).some((a) => a.user_id === customer.user_id))
      )
        throw Error('Expected independent synthetic recipient');
      const account = customer || accounts[k];
      const c = await browser.newContext({
        viewport: { width: w, height: w < 500 ? 844 : 910 },
        baseURL,
        serviceWorkers: 'block',
      });
      let authenticated = false;
      await c.route('**/*', async (r) => {
        const x = new URL(r.request().url());
        if (x.origin === fixture.auth_origin) {
          x.protocol = 'http:';
          x.hostname = '127.0.0.1';
          x.port = new URL(fixture.auth_local_origin).port;
          if (!akr) x.pathname = x.pathname.replace(/^\/auth\/v1/, '') || '/';
          const response = await r.fetch({ url: x.toString(), maxRedirects: 0 });
          if (akr && x.pathname === '/auth/v1/token' && response.ok()) {
            const body = await response.json();
            if (body.user?.id !== accounts[k].user_id || !body.access_token) return r.abort();
            authenticated = true;
            // The SDK requires a refresh field. C01 issues only a short-lived
            // access token and rejects refresh grants. No token is persisted.
            return r.fulfill({
              status: 200,
              json: { ...body, refresh_token: require('node:crypto').randomUUID() },
            });
          }
          return r.fulfill({ response });
        }
        if (x.origin === baseURL || ['blob:', 'data:'].includes(x.protocol)) return r.continue();
        return r.abort();
      });
      const p = await c.newPage();
      p.setDefaultTimeout(12000);
      p.on('pageerror', (e) => {
        console.log('page error', e.name);
        process.exitCode = 1;
      });
      p.on('response', (r) => {
        if (r.status() >= 400) console.log(k, r.status(), new URL(r.url()).pathname.slice(0, 55));
      });
      if (akr || trial) {
        p.on('request', (r) => {
          const h = r.headers();
          if (r.url().startsWith(baseURL + '/api/') && h.authorization && h['x-firm-id'])
            p.testHeaders = { Authorization: h.authorization, 'X-Firm-Id': h['x-firm-id'] };
        });
      }
      const start = Date.now();
      p.on('requestfailed', (r) => {
        if (new URL(r.url()).pathname.endsWith('/review-progress'))
          console.log('progress read interrupted', k, w, Date.now() - start);
      });
      await p.goto(path);
      await p.getByLabel('工作邮箱', { exact: true }).fill(account.email);
      await p.getByLabel('密码', { exact: true }).fill(account.password);
      await p.getByRole('button', { name: '登录工作空间', exact: true }).click();
      await expect(p.getByLabel('工作邮箱', { exact: true })).toHaveCount(0, { timeout: 18000 });
      if (akr && !authenticated) throw Error('No verified C01 password grant');
      if (customer) return p;
      const duty = {
        A: '档案员',
        B: '核算会计',
        C: '税务会计',
        D: '出纳',
        E: '财务主管',
        F: '财务主管',
      }[k];
      const desk = p.getByLabel('工作岗位', { exact: true });
      await expect(desk.locator('option:checked')).toHaveText(duty);
      await expect(p.getByLabel('切换验证身份')).toHaveCount(0);
      console.log('signed in', k, w, duty, Date.now() - start, 'ms');
      if (trial) await trial.signedIn(p, k, w, Date.now() - start);
      return p;
    }
    await fn({ open, url, books, live, expect, info, out });
  } catch (e) {
    console.log(
      String(e)
        .replace(/([\w.-]+@|Bearer )\S+/g, '…')
        .slice(0, 470),
    );
    process.exitCode = 1;
  } finally {
    await browser.close();
  }
};

run(async ({ open, url, books, live, expect, info, out }) => {
  if (continuous) return require('./fsc_continuous.cjs')({ open, url, live, expect, info, out });
  if (industryMode) {
    return require('./soe_industry_browser.cjs')({ open, url, books, live, expect, info, out });
  }
  if (sheetMode) {
    return require('./soe_sheet_browser.cjs')({ open, url, books, live, expect, info, out });
  }
  const selectDraft = async (p, ref) => {
    const item = p.locator('.draft-title').filter({ hasText: ref });
    await p.locator('.draft-title').first().waitFor();
    // Draft IDs are random. A matching line can be on any of the three pages.
    const pages = p.getByLabel('凭证待办分页');
    await expect(pages).toBeVisible();
    const next = pages.getByRole('button', { name: '下一页' });
    for (let page = 1; page < 50 && !(await item.count()); page++) {
      await expect(next).toBeEnabled();
      await next.click();
      await expect(pages).toContainText('第 ' + (page + 1) + ' 页');
    }
    await item.click();
    await expect(p.locator('.review-panel')).toContainText(ref);
    return item;
  };
  const focus = async (w) => {
    const p = await open('B', w, url('accounting', live[1]));
    const item = await selectDraft(p, 'T74-2-11-022');
    await expect(
      p.locator('.review-panel').getByRole('button', { name: '确认审核', exact: true }),
    ).toBeDisabled();
    if (w < 600) {
      await expect(p.locator('.review-panel')).toBeInViewport();
      await p.getByRole('button', { name: '返回凭证列表', exact: true }).click();
      await expect(item).toBeFocused();
      await expect(item).toBeInViewport();
    }
    await info(p, 'focus' + w);
    await p.context().close();
  };
  const importFile = async (p, ref, amount, day) => {
    await p.getByLabel('本方账号').fill('7400000000000001');
    const file =
      '回单编号,交易日期,回单类型,付款人名称,付款人账号,收款人名称,收款人账号,金额,用途,摘要,关联合同号\n' +
      ref +
      ',2026-11-' +
      day +
      ',收款,模拟驾驶员甲,7400000000000002,' +
      (await p.locator('body').innerText()).match(/OPT15合成法人\d+-[\da-f]+/)[0] +
      ',7400000000000001,' +
      amount +
      ',承包费,模拟收款,T74-HT001\n';
    await p
      .locator('input[type=file]')
      .last()
      .setInputFiles({ name: ref + '.csv', mimeType: 'text/csv', buffer: Buffer.from(file) });
    await p.getByRole('button', { name: '一键检查' }).click();
  };
  const hand = async (w, ref, amount, day) => {
    const p = await open('D', w, trial ? '/' : url('workbench', live[0], '&desk=import'));
    if (trial) {
      await p.getByRole('button', { name: '导入资料', exact: true }).click();
      await p.getByLabel('办理账套').selectOption(live[0].id);
    }
    await p.getByLabel('本方账号').waitFor();
    await importFile(p, ref, amount, day);
    await expect(p.getByRole('button', { name: '确认并交接' })).toBeEnabled();
    await p.getByRole('button', { name: '确认并交接' }).click();
    await expect(p.getByText(/已交接，待核算岗/).first()).toBeVisible();
    await p.trialMark?.('bankHandoff');
    await info(p, 'D' + w);
    await p.context().close();
  };
  const register = async (w, ref) => {
    const p = await open('B', w, trial ? '/' : url('workbench', live[0]));
    const key = p.locator('.rw-task').getByRole('button', { name: /核对登记/ });
    await expect(key).toHaveCount(1, { timeout: 12000 });
    await key.click();
    await expect(p.getByText(ref + '.csv', { exact: false }).first()).toBeVisible();
    await p.getByRole('button', { name: '确认登记', exact: true }).click();
    await expect(p.getByText(/已登记，尚未核销/).first()).toBeVisible({ timeout: 15000 });
    if (w <= 740) {
      const next = p.getByRole('button', { name: /处理本批.*待核对/ });
      await next.click({ trial: true });
      const banner = p.locator('.toast');
      if (await banner.isVisible()) {
        const message = await banner.boundingBox();
        const action = await next.boundingBox();
        if (message && action)
          expect(
            message.y + message.height <= action.y || action.y + action.height <= message.y,
          ).toBe(true);
      }
    }
    await p.trialMark?.('bankRegister');
    await info(p, 'registered' + w);
    await p.context().close();
  };
  const create = async (w, suffix) => {
    const p = await open('E', w, url('accounting', live[0]));
    await selectDraft(p, 'T74-1-11-' + suffix);
    await p.getByRole('button', { name: /指派异常/ }).click();
    await p.getByLabel('异常任务标题').fill('代付核对' + suffix);
    await p.getByLabel('创建任务依据').fill('请核对原票依据并补充维修费用说明' + suffix);
    await p.getByLabel('创建任务期限').fill('2026-12-27');
    await p.getByRole('button', { name: '创建处理任务' }).click();
    await expect(p.getByLabel('异常处理操作')).toHaveValue('assign');
    return p;
  };
  const assign = async (p) => {
    const s = p.getByLabel('异常责任人');
    await expect(s.locator('option').filter({ hasText: /-b-/ })).toHaveCount(1);
    await s.selectOption({
      label: await s.locator('option').filter({ hasText: /-b-/ }).innerText(),
    });
    await expect(p.getByLabel('异常处理依据')).toHaveValue('');
    await p.getByRole('button', { name: '请补充驾驶员代付依据', exact: true }).click();
    await expect(p.getByLabel('异常处理依据')).toHaveValue('请补充驾驶员代付依据');
    await p.getByRole('button', { name: '确认指派', exact: true }).click();
    await expect(p.getByText(/版本 2/).first()).toBeVisible();
    if (trial)
      expect(
        await p
          .getByLabel('异常处理依据')
          .evaluate((el) => el.closest('[data-work-source]')?.dataset.workSource),
      ).toBe('exception');
    await p.trialMark?.('assign');
    await info(p, 'assigned' + p.viewportSize().width);
    await p.context().close();
  };
  const fromTask = async (w, suffix, go = false) => {
    const p = await open('B', w, url('workbench', live[0]));
    await p.locator('.rw-task').getByRole('button', { name: '打开处理任务' }).first().click();
    await expect(p.getByText(new RegExp('T74-1-11-' + suffix)).first()).toBeVisible();
    await expect(
      p.getByText('请核对原票依据并补充维修费用说明' + suffix, { exact: true }),
    ).toHaveCount(0);
    await expect(p.locator('.case-request')).toHaveText('请补充驾驶员代付依据');
    if (go) {
      await p.getByRole('button', { name: '查看原凭证草稿' }).click();
      await expect(p.locator('.review-panel')).toContainText('T74-1-11-' + suffix);
      await info(p, 'fromtask' + w);
      await p.context().close();
      return;
    }
    await p.getByLabel('异常处理依据').fill('模拟驾驶员代付说明，交核算人员复查');
    await p.getByRole('button', { name: '提交补件核验', exact: true }).click();
    await expect(p.getByText('已提交 · 待核验', { exact: true })).toBeVisible();
    await p.trialMark?.('supplement');
    await info(p, 'sent' + w);
    await p.context().close();
  };
  const closeException = async (w, suffix) => {
    const p = await open('E', w, url('workbench', live[0]));
    await p.getByLabel('搜索本岗事项').fill('处理会计异常');
    await p.getByLabel('搜索本岗事项').press('Enter');
    await p.locator('.rw-task').getByRole('button', { name: '打开处理任务' }).click();
    await expect(p.getByText('代付核对' + suffix, { exact: true }).first()).toBeVisible();
    const op = p.getByLabel('异常处理操作');
    await expect(op).toHaveValue('verify');
    await expect(p.getByRole('button', { name: '接受补件并更新证据版本' })).toBeDisabled();
    await p.getByLabel('异常处理依据').fill('模拟依据已核对，单独核验凭证');
    await p.getByRole('button', { name: '接受补件并更新证据版本' }).click();
    await expect(p.getByText(/版本 4/).first()).toBeVisible();
    await expect(op).toHaveValue('close');
    await expect(p.getByLabel('异常处理依据')).toHaveValue('');
    await p.getByLabel('异常处理依据').fill('关闭补件任务，草稿仍须借贷平衡且独立审核');
    await p.getByRole('button', { name: '确认关闭任务' }).click();
    await expect(p.getByText(/版本 5/).first()).toBeVisible();
    await p.trialMark?.('acceptSupplement');
    await info(p, 'closed' + w);
    await p.context().close();
  };
  const noRegistration = async (w) => {
    const p = await open('C', w, url('workbench', live[0], '&desk=import'));
    await expect(p.getByText(/待核算岗登记/).first()).toBeVisible({ timeout: 16000 });
    await expect(p.getByRole('button', { name: '确认登记', exact: true })).toHaveCount(0);
    await info(p, 'unavailable' + w);
    await p.context().close();
  };
  const bank = async (w) => {
    const desktop = w > 600;
    const ref = desktop ? 'T74-BANK-01' : 'T74-BANK-02';
    await hand(w, ref, desktop ? '1130.00' : '387.15', desktop ? '04' : '05');
    await noRegistration(w);
    await register(w, ref);
  };
  const checkScope = async (w, suffix) => {
    const p = await open('B', w, '/workspace/workbench?period=2026-11');
    const search = p.getByLabel('搜索本岗事项');
    await search.fill('处理会计异常');
    await search.press('Enter');
    await p.locator('.rw-task').getByRole('button', { name: '打开处理任务' }).first().click();
    const ref = p.getByText(new RegExp('T74-1-11-' + suffix));
    const submit = p.getByRole('button', { name: '提交补件核验', exact: true });
    await expect(ref.first()).toBeVisible();
    await expect(submit).toBeVisible();
    const company = p.getByLabel('当前办理子公司', { exact: true });
    await expect(company).toHaveValue(/\S/);
    await expect(company).toHaveAttribute('readonly', '');
    await info(p, 'original-company' + w);
    // T113: 财务导航是唯一可编辑的“单位、账套、月份”入口，常驻条只读展示单位事实。
    // 手机宽屏（<=740）下导航抽屉默认折叠，须先展开抽屉再操作账套选择器。
    const scopeSwitcher = p.getByLabel('选择单位、账套和月份', { exact: true });
    if (w <= 740 && !(await scopeSwitcher.isVisible())) {
      await p.getByRole('button', { name: '打开工作空间导航', exact: true }).click();
    }
    await expect(scopeSwitcher).toBeVisible();
    await expect(scopeSwitcher).toBeEnabled();
    await scopeSwitcher.selectOption(live[1].id);
    await expect.poll(() => new URL(p.url()).searchParams.get('company')).toBe(live[1].company_id);
    await expect(submit).toHaveCount(0);
    await expect(ref).toHaveCount(0);
    await expect(p.getByLabel('补件原件', { exact: true })).toHaveCount(0);
    // Workspace authentication is memory-only. Reopen the selected URL in a new session.
    const changed = new URL(p.url());
    await info(p, 'changed-company' + w);
    await p.context().close();
    const fresh = await open('B', w, changed.pathname + changed.search);
    const freshSwitcher = fresh.getByLabel('选择单位、账套和月份', { exact: true });
    if (w <= 740 && !(await freshSwitcher.isVisible())) {
      await fresh.getByRole('button', { name: '打开工作空间导航', exact: true }).click();
    }
    await expect(freshSwitcher).toHaveValue(live[1].id);
    await expect(fresh.getByLabel('当前办理子公司', { exact: true })).toHaveCount(0);
    await expect(fresh.getByRole('button', { name: '提交补件核验', exact: true })).toHaveCount(0);
    await expect(fresh.getByText(new RegExp('T74-1-11-' + suffix))).toHaveCount(0);
    await info(fresh, 'reopened-company' + w);
    await fresh.context().close();
  };
  const checkInputs = async (w) => {
    const p = await open('E', w, url('cases', live[0]));
    await p.getByRole('button', { name: '创建处理任务', exact: true }).first().click();
    await p.getByLabel('异常任务来源').selectOption('draft');
    const select = p.getByLabel('异常任务账套');
    await expect(select).toBeEnabled();
    await expect(select.locator('option:not([value=""])')).toHaveCount(1);
    await expect(select.locator('option:not([value=""])')).toHaveAttribute('value', live[0].id);
    await info(p, 'one-book' + w);
    await p.context().close();
    for (const [role, kind] of [
      ['B', 'bank_receipt'],
      ['E', 'bank_statement'],
      ['C', null],
    ]) {
      const page = await open(role, w, url('writeoff', live[0]));
      const importButton = page.getByRole('button', { name: '导入银行文件', exact: true });
      await expect(importButton).toBeVisible();
      if (kind) {
        await expect(importButton).toBeEnabled();
        await importButton.click();
        const types = page.getByLabel('文件类型', { exact: true });
        await expect(types).toHaveValue(kind);
        await expect(types.locator('option')).toHaveCount(1);
      } else {
        await expect(importButton).toBeDisabled();
      }
      await info(page, role + '-bank-types' + w);
      await page.context().close();
    }
  };
  const cases = async (w) => {
    const suffix = w > 600 ? '012' : '013';
    await assign(await create(w, suffix));
    await checkScope(w, suffix);
    await fromTask(w, suffix, true);
    await fromTask(w, suffix);
    await closeException(w, suffix);
  };
  const approval = async (w, index) => {
    const ref = 'T74-' + (index + 1) + '-11-050';
    const b = await open('B', w, url('accounting', live[index]));
    await selectDraft(b, ref);
    await expect(
      b.locator('.review-panel').getByRole('button', { name: '确认审核', exact: true }),
    ).toBeDisabled();
    await b.context().close();
    const p = await open('E', w, url('accounting', live[index]));
    await selectDraft(p, ref);
    const btn = p.locator('.review-panel').getByRole('button', { name: '确认审核', exact: true });
    await info(p, 'beforeapproval' + w);
    await btn.click();
    await expect(p.locator('.review-panel')).toContainText('已审核，尚未导出', { timeout: 15000 });
    await expect(p.locator('.review-panel')).toContainText('已独立复核');
    await expect(p.locator('.review-panel')).toContainText('版本 2 · 制单责任');
    await p.trialMark?.('approved');
    await info(p, 'approval' + w);
    await p.context().close();
  };
  let zipPath;
  const archives = async (w, slots) => {
    const p = await open('A', w, url('archive', books[slots[0]]));
    const names = new Set();
    for (const i of slots) {
      const b = books[i];
      const changed = Date.now();
      if (i !== slots[0]) await p.locator('button.ar-book').filter({ hasText: b.name }).click();
      const row = p.locator('.ar-archive-row');
      await expect(p.locator('.ar-main')).toContainText(b.name, { timeout: 16000 });
      await expect(row).toHaveCount(1, { timeout: 15000 });
      if (trial && i !== slots[0]) console.log('book-switch', w, Date.now() - changed);
      const selected = Date.now();
      await row.click();
      const btn = p.getByRole('button', { name: /下载归档包/ });
      await btn.waitFor();
      if (trial) console.log('download-ready', w, Date.now() - selected);
      await expect(p.getByText('已锁期', { exact: true }).first()).toBeVisible();
      if (w < 600) {
        for (const width of [360, 390, 430]) {
          await p.setViewportSize({ width, height: 844 });
          await expect
            .poll(() => p.evaluate(() => document.documentElement.scrollWidth))
            .toBe(width);
        }
      }
      if (w < 600) await p.setViewportSize({ width: w, height: 844 });
      const initiated = Date.now();
      const [dl] = await Promise.all([p.waitForEvent('download'), btn.click()]);
      const name = dl.suggestedFilename();
      expect(name).toContain(b.period);
      expect(name).toMatch(/V\d+\.zip$/);
      expect(name).toContain(b.company_id);
      expect(names.has(name)).toBe(false);
      names.add(name);
      await dl.saveAs(out + '-' + w + '-' + i + '.zip');
      if (auditMode) {
        const region = p.locator('.ar-main');
        const submit = region.getByRole('button', { name: /下载迎检包/ });
        await expect(submit).toHaveCount(0);
        await region.getByRole('button', { name: '检查迎检资料' }).click();
        const pack = region.getByRole('region', { name: '审计迎检资料包' });
        await expect(pack).toContainText(b.period);
        await expect(submit).toBeEnabled();
        await expect.poll(() => p.evaluate(() => document.documentElement.scrollWidth)).toBe(w);
        if (i === slots[0]) await info(p, 'audit' + w);
        const [zip] = await Promise.all([p.waitForEvent('download'), submit.click()]);
        expect(zip.suggestedFilename()).toContain(b.company_id);
        expect(zip.suggestedFilename()).toContain(b.period);
        await zip.saveAs(out + '-audit-' + w + '-' + i + '.zip');
      }
      if (trial) {
        console.log('zip-received', w, Date.now() - initiated);
        if (i === 7) {
          zipPath = p.zipPath;
          await p.trialMark('archive');
        }
      }
      console.log('archive', w, i, b.period);
      if (i === slots[0]) await info(p, 'zip' + w);
      await row.click();
    }
    await p.context().close();
  };
  const board = async (w) => {
    const p = await open('E', w, url('insights', live[1]));
    const started = Date.now();
    const scope = p.getByLabel('筛选单位');
    await expect(scope).toHaveValue(live[1].company_id, { timeout: 12000 });
    console.log('board ready after sign-in', w, Date.now() - started, 'ms');
    await expect(p.locator('.finance-board')).toContainText('50');
    const month = p.locator('main input[type=month]').last();
    for (const period of ['2026-12', '2026-11']) {
      await month.fill(period);
      await expect(scope).toHaveValue(live[1].company_id, { timeout: 12000 });
      await expect(p.locator('.finance-board')).toContainText(
        period === '2026-11' ? '云庭物业' : period,
      );
      await expect(p.locator('.finance-board tbody tr')).toHaveCount(1);
      await info(p, 'board' + w + period);
    }
    await p.context().close();
  };

  const months = async (w) => {
    for (const b of [books[0], books[7]]) {
      const p = await open('C', w, url('monthly', b));
      await expect(p.getByText(/本页已锁期 5 \/ 5 家/)).toBeVisible({ timeout: 18000 });
      await expect(p.getByText('已锁期', { exact: true }).first()).toBeVisible();
      await expect(p.getByLabel('客户进度月份')).toHaveValue(b.period);
      await info(p, 'month' + w + b.period);
      await p.context().close();
    }
    const tax = await open('C', w, url('documents', books[7], '&ledger_tab=tax'));
    await expect(tax.getByText(/最新申报表.*2027-01/)).toBeVisible({ timeout: 18000 });
    await info(tax, 'tax' + w);
    await tax.context().close();
  };
  const statements = async (w) => {
    const p = await open('A', w, url('formal-books', books[7], '&desk=reports'));
    const button = p.getByRole('button', { name: /下载 Excel.*已发布快照/ });
    await button.waitFor();
    await expect(p.getByText(/勾稽通过/)).toHaveCount(3);
    const [file] = await Promise.all([p.waitForEvent('download'), button.click()]);
    await file.saveAs(out + '-' + w + '.xlsx');
    await info(p, 'report' + w);
    await p.context().close();
  };
  const pickup = async (w) => {
    const p = await open('A', w, url('documents', books[7], '&ledger_tab=tplus'));
    await p.getByRole('button', { name: '导出批次', exact: true }).click();
    await expect(p.getByText('回执逐项匹配', { exact: true }).first()).toBeVisible();
    await info(p, 'pickup' + w);
    await expect(p.getByText(/本次签认已领取，回执已核对/)).toBeVisible();
    await expect(p.getByRole('button', { name: '领取已复核凭证' })).toBeDisabled();
    await p.getByRole('button', { name: '查看原批次和回执' }).click();
    await expect(p.getByText(/批次详情 · /).first()).toBeVisible();
    await info(p, 'original-batch' + w);
    await p.context().close();
  };
  const cash = async (w) => {
    const p = await open('D', w, url('workbench', live[0]));
    const tasks = p.locator('.rw-task').filter({ hasText: '未匹配收款' });
    await expect(tasks).toHaveCount(2, { timeout: 15000 });
    await tasks.first().getByRole('button').first().click();
    await p.getByText('原单据 / 凭证 / 证据追溯', { exact: true }).first().waitFor();
    await info(p, 'cash' + w);
    await expect(
      p
        .getByRole('row')
        .filter({ hasText: /月末关账条件|未匹配收款/ })
        .getByRole('button', { name: '发起调查（发票异常）' }),
    ).toHaveCount(0);
    const btn = p.getByRole('button', { name: '打开银行核销', exact: true });
    await expect(btn).toBeVisible();
    await btn.click();
    await expect.poll(() => new URL(p.url()).pathname).toContain('writeoff');
    await expect.poll(() => new URL(p.url()).searchParams.get('book')).toBe(live[0].id);
    await expect(p.getByText(/T74-BANK-0[12]/)).toHaveCount(2, { timeout: 16000 });
    await expect(p.getByText(/核销单 0/).first()).toBeVisible();
    await p.trialMark?.('unmatched');
    await info(p, 'bank' + w);
    await p.context().close();
  };
  if (akr) {
    const verifyKernel = require('./akr_browser_checks.cjs');
    return verifyKernel({ open, url, books, live, expect, info, out, approval, importFile });
  }
  await trial?.before(open, url);
  const widths = [1400, 390];
  for (const w of widths) {
    await checkInputs(w);
    await board(w);
    await focus(w);
    await bank(w);
    await cases(w);
    await approval(w, w === 1400 ? 0 : 1);
  }
  fs.writeFileSync(path.join(host, 'run-bank-jobs'), 'T81', { flag: 'wx' });
  await expect
    .poll(() => fs.existsSync(path.join(host, 'bank-jobs-complete')), { timeout: 60000 })
    .toBe(true);
  for (const w of widths) {
    await cash(w);
    await months(w);
    await pickup(w);
    await statements(w);
    await archives(w, [7, 5, 3, 1, 9, 0, 2, 4, 6, 8]);
  }
  await trial?.absence(open, url, zipPath, selectDraft);
  console.log('T81 five-role desktop and mobile browser steps passed');
});
