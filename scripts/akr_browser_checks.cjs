// Optional T81 extension. See nexus_backend/tests/akr_browser_server.py.
const fs = require('node:fs');
module.exports = async function verifyKernel({
  open,
  url,
  books,
  live,
  expect,
  info,
  out,
  approval,
  importFile,
}) {
  const widths = [1366, 390];
  const failures = [];
  const evidence = [];
  const downloads = new Map();
  const receiptRuns = new Map();
  const expected = {
    A: ['tplus_receipt'],
    B: ['settlement'],
    C: [],
    D: ['settlement'],
    E: ['delivery_blocker', 'settlement', 'tplus_receipt', 'tplus_report'],
  };
  async function get(p, target) {
    return p.request.get('/api/agent-runtime/' + target, {
      headers: p.testHeaders,
      maxRedirects: 0,
    });
  }
  const checks = async (p, k, w, b) => {
    await expect.poll(() => !!p.testHeaders).toBe(true);
    const caps = await get(p, 'capabilities?company_id=' + b.company_id + '&book_id=' + b.id);
    expect(caps.status()).toBe(200);
    const items = (await caps.json()).items;
    const goals = items[0]?.goals || [];
    console.log('capabilities', k, w, goals);
    expect(items.length).toBe(k === 'C' ? 0 : 1);
    if (items.length) expect(items[0].book_id).toBe(b.id);
    expect(goals).toEqual(expected[k]);
    if (k !== 'E') {
      const blocked = await p.request.post('/api/agent-runtime/runs', {
        headers: p.testHeaders,
        maxRedirects: 0,
        data: {
          book_id: b.id,
          period: b.period,
          goal: 'delivery_blocker',
          idempotency_key: require('node:crypto').randomUUID(),
        },
      });
      console.log('outside role rejected', k, w, blocked.status());
      expect(blocked.status()).toBe(403);
    }
    if (k === 'C') {
      const forbidden = await get(p, 'options?book_id=' + b.id + '&period=' + b.period);
      expect(forbidden.status()).toBe(403);
    }
    if (k === 'E' && downloads.has(w)) {
      const blocked = await p.request.get(downloads.get(w), {
        headers: p.testHeaders,
        maxRedirects: 0,
      });
      expect(blocked.status()).toBe(403);
      console.log('reviewer may not export', w, blocked.status());
    }
    if (k !== 'A' && receiptRuns.has(w)) {
      const blocked = await get(p, 'runs/' + receiptRuns.get(w));
      expect(blocked.status()).toBe(404);
      console.log('cannot view A run', k, w, blocked.status());
    }
    const mismatched = await get(
      p,
      'capabilities?company_id=' + books[0].company_id + '&book_id=' + b.id,
    );
    expect((await mismatched.json()).items).toEqual([]);
    const visibility = p.waitForResponse((r) => {
      const target = new URL(r.url());
      return (
        target.pathname === '/api/agent-runtime/capabilities' &&
        target.searchParams.get('company_id') === b.company_id &&
        r.status() === 200
      );
    });
    await p.getByRole('button', { name: '打开智能财税助手', exact: true }).click();
    const dialog = p.getByRole('dialog', { name: '智能财税助手', exact: true });
    const companies = dialog.getByLabel('当前查询子公司', { exact: true });
    await expect(companies).toBeVisible();
    if ((await companies.inputValue()) !== b.company_id) await companies.selectOption(b.company_id);
    const allowed = await (await visibility).json();
    const region = dialog.getByRole('region', { name: /业务资料核查|交付阻断调查/ });
    if (k === 'C') {
      expect(allowed.items).toEqual([]);
      await expect(companies).toHaveValue(b.company_id);
      await expect(region).toHaveCount(0);
      await info(p, 'C-assistant-' + w);
      return { goals, hidden: true };
    }
    expect(allowed.items.find((x) => x.book_id === b.id)?.goals).toEqual(goals);
    await expect(region).toBeVisible({ timeout: 8000 });
    await expect(region).toHaveAttribute('aria-label', k === 'E' ? '交付阻断调查' : '业务资料核查');
    if (k !== 'E') await expect(region.getByRole('button', { name: '开始调查' })).toHaveCount(0);
    const selector = region.getByLabel('调查账套与期间');
    if (await selector.count()) await selector.selectOption(b.id);
    const goal = k === 'A' || k === 'E' ? 'tplus_receipt' : 'settlement';
    if (k === 'E') await region.getByText('其他只读调查', { exact: true }).click();
    const choose = region.getByLabel('核查内容');
    await expect(choose).toBeVisible();
    await choose.selectOption(goal);
    const choices = await choose
      .locator('option')
      .evaluateAll((list) => list.map((el) => el.value));
    expect(choices.sort()).toEqual(goals.filter((g) => g !== 'delivery_blocker'));
    if (goal === 'settlement') {
      const business = region.getByRole('combobox', { name: /结算单/ });
      const bank = region.getByRole('combobox', { name: /银行流水/ });
      await business.selectOption({ index: 1 });
      const match = await bank
        .locator('option')
        .evaluateAll((list) => list.find((el) => el.textContent.includes('268.10'))?.value);
      expect(match).toBeTruthy();
      await bank.selectOption(match);
    } else {
      const batches = region.getByRole('combobox', { name: /交接批次/ });
      await batches.selectOption({ index: 1 });
    }
    await info(p, 'before-' + k + '-' + w);
    const [post] = await Promise.all([
      p.waitForResponse(
        (r) => r.url().endsWith('/api/agent-runtime/runs') && r.request().method() === 'POST',
      ),
      region.getByRole('button', { name: '核查选定来源' }).click(),
    ]);
    expect(post.status()).toBe(202);
    const started = await post.json();
    expect(started.book_id).toBe(b.id);
    expect(started.goal).toBe(goal);
    if (k === 'A') receiptRuns.set(w, started.id);
    const replay = region.getByRole('button', { name: '查看证据与回放' });
    await expect(replay).toBeVisible({ timeout: 20000 });
    const row = await (await get(p, 'runs/' + started.id)).json();
    console.log('terminal', k, w, row.goal, row.state, row.finding?.code);
    expect(row.mode).toBe('rules');
    expect(row.finding).toBeTruthy();
    if (k === 'A') expect(row.finding.code).toBe('receipt_only');
    if (k === 'E') expect(row.finding.code).toBe('receipt_summary');
    if (k === 'B' || k === 'D') expect(row.finding.code).toBe('balanced');
    await expect(region).toContainText(row.finding.headline);
    await replay.click();
    await expect(region).toContainText('模型费用 ¥0.00');
    await expect(region).toContainText('模型请求记录 0 条');
    await region.locator('.ki-trace summary').first().click();
    await expect(region).toContainText('证据版本');
    expect(await region.evaluate((e) => e.scrollWidth - e.clientWidth)).toBeLessThanOrEqual(1);
    await info(p, 'after-' + k + '-' + w);
    await region.getByRole('button', { name: '返回调查结果' }).click();
    await region.getByRole('button', { name: '返回调查入口' }).click();
    const history = region.getByRole('region', { name: '最近的交付调查' });
    await history.getByRole('combobox').selectOption(started.id);
    await expect(history).toContainText(row.finding.headline);
    await history.getByRole('button', { name: '查看证据与回放' }).click();
    await expect(history.locator('.ki-trace')).toContainText(started.id);
    await expect(history).toContainText('模型请求记录 0 条');
    const unchanged = await (await get(p, 'runs/' + started.id)).json();
    expect(unchanged.version).toBe(row.version);
    expect(unchanged.state).toBe(row.state);
    await info(p, 'history-' + k + '-' + w);
    return { goals, goal, state: row.state, code: row.finding.code, id: row.id, cost: 0 };
  };
  for (const w of widths) {
    const liveIndex = w === 1366 ? 0 : 1;
    const b = books[7];
    await approval(w, liveIndex);
    for (const k of 'ABCDE') {
      let p;
      try {
        const first = {
          A: url('formal-books', b, '&desk=reports'),
          B: url('documents', b, '&ledger_tab=business'),
          C: url('documents', b, '&ledger_tab=tax'),
          D: url('workbench', live[liveIndex], '&desk=import'),
          E: url('documents', b, '&ledger_tab=tplus'),
        }[k];
        p = await open(k, w, first);
        if (k === 'A') {
          const button = p.getByRole('button', { name: /下载 Excel.*已发布快照/ });
          await button.waitFor();
          await expect(p.getByText(/勾稽通过/)).toHaveCount(3);
          const [file, resp] = await Promise.all([
            p.waitForEvent('download'),
            p.waitForResponse((r) => new URL(r.url()).pathname.endsWith('/export.xlsx')),
            button.click(),
          ]);
          expect(resp.status()).toBe(200);
          downloads.set(w, new URL(resp.url()).pathname);
          await file.saveAs(out + '-' + w + '.xlsx');
          expect(
            fs
              .readFileSync(out + '-' + w + '.xlsx')
              .slice(0, 2)
              .toString(),
          ).toBe('PK');
          await info(p, 'report-' + w);
          await p.context().close();
          p = await open(k, w, url('documents', b, '&ledger_tab=tplus'));
          await p.getByRole('button', { name: '导出批次', exact: true }).click();
          await expect(p.getByText('回执逐项匹配', { exact: true }).first()).toBeVisible();
          await expect(p.getByText(/本次签认已领取，回执已核对/)).toBeVisible();
          await expect(p.getByRole('button', { name: '领取已复核凭证' })).toBeDisabled();
        }
        if (k === 'C')
          await expect(p.getByText(/最新申报表.*2027-01/)).toBeVisible({ timeout: 18000 });
        if (k === 'D') {
          await p.getByLabel('本方账号').waitFor();
          await importFile(p, 'AKR-BANK-' + w, '268.10', '05');
          await expect(p.getByRole('button', { name: '确认并交接' })).toBeEnabled();
        }
        if (k === 'B' || k === 'E')
          await expect(
            p.getByText('查看审计依据与流转规则', { exact: true }).first(),
          ).toBeVisible();
        await info(p, k + '-business-' + w);
        if (k === 'D') {
          await p.context().close();
          p = await open(k, w, url('documents', b, '&ledger_tab=business'));
          await expect(
            p.getByRole('button', { name: '打开智能财税助手', exact: true }),
          ).toBeEnabled();
        }
        const r = await checks(p, k, w, b);
        evidence.push({ role: k, width: w, ...r });
        console.log('passed', k, w);
      } catch (err) {
        failures.push(k + w);
        console.log(
          'FAIL',
          k,
          w,
          String(err.stack || err)
            .replace(/([\w.-]+@|Bearer )\S+/g, '…')
            .slice(0, 1100),
        );
        if (p) await info(p, 'failed-' + k + '-' + w).catch(() => {});
      } finally {
        if (p) await p.context().close();
      }
    }
  }
  fs.writeFileSync(out + '-report.json', JSON.stringify({ evidence, failures }, null, 2));
  console.log('FINISHED', evidence.length, failures);
  if (failures.length || evidence.length !== 10) throw Error('AKR role / viewport checks failed');
};
