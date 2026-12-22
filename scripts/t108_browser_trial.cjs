// Optional local T81 extension. Counts actions, never field values or tokens.
const fs = require('node:fs');
const path = require('node:path');

module.exports = ({ host, accounts, fixture, expect, baseURL, books, live }) => {
  const reserve = fixture.cases.t81.reserve;
  if (
    !reserve?.email.endsWith('@example.test') ||
    Object.values(accounts).some((a) => a.user_id === reserve.user_id)
  )
    throw Error('Fresh T81 --trial fixture required');
  accounts.F = reserve;
  const result = path.join(host, 'actions.jsonl');
  const save = (row) => fs.appendFileSync(result, JSON.stringify(row) + '\n');
  let stage = 'setup';
  const phase = (name) => {
    stage = name;
    fs.writeFileSync(path.join(host, 'trial-phase'), name);
  };
  const clock = () => Math.round(performance.now());
  async function signedIn(p, k, w, ms) {
    save({ stage, k, w, event: 'login', ms });
    if (k === 'A')
      p.on('request', (r) => {
        if (
          r.url().startsWith(baseURL + '/api/books/' + books[7].id + '/archive/') &&
          r.url().endsWith('/download')
        )
          p.zipPath = new URL(r.url()).pathname;
      });
    // Arm measurements only after successful login. Persist just totals.
    await p.evaluate(() => {
      const counters = { click: 0, change: 0, enter: 0, fields: 0 };
      const fields = new WeakSet();
      for (const name of ['click', 'change', 'keydown', 'input'])
        document.addEventListener(
          name,
          (e) => {
            const el = e.target;
            if (
              // Playwright selectOption/setInputFiles dispatch untrusted change events.
              (!e.isTrusted && name !== 'change') ||
              !(el instanceof Element) ||
              el.closest('input[type=password], input[type=email]')
            )
              return;
            if (name === 'click') counters.click++;
            if (name === 'change' && el.matches('select,input[type=file]')) counters.change++;
            if (name === 'keydown' && e.key === 'Enter' && !e.isComposing && !e.repeat)
              counters.enter++;
            if (
              name === 'input' &&
              el.matches('input:not([type=file],[type=checkbox],[type=radio]),textarea') &&
              !fields.has(el)
            ) {
              fields.add(el);
              counters.fields++;
            }
          },
          true,
        );
      window.trialCounts = counters;
    });
    // A context teardown can sever a small observation request mid-body.
    // Count response failures and let submissions settle after the measured task.
    const samples = new Set();
    const failed = [];
    p.on('request', (r) => {
      if (r.url().endsWith('/efficiency/observations') && r.method() === 'POST') samples.add(r);
    });
    p.on('response', (r) => {
      if (samples.delete(r.request()) && !r.ok()) failed.push(r.status());
    });
    p.observationsSettled = async () => {
      await expect.poll(() => samples.size).toBe(0);
      expect(failed).toEqual([]);
    };
    p.markStart = clock();
    p.trialMark = async (event) => {
      save({
        stage,
        k,
        w,
        event,
        ms: clock() - p.markStart,
        ...(await p.evaluate(() => window.trialCounts)),
      });
    };
  }
  async function preview(p, n = 5000) {
    let company = (await p.locator('body').innerText()).match(/OPT15合成法人\d+-[\da-f]+/)[0];
    const head =
      '回单编号,交易日期,回单类型,付款人名称,付款人账号,收款人名称,收款人账号,金额,用途,摘要,关联合同号\n';
    const body = Array.from(
      { length: n },
      (_, i) =>
        'P108-' +
        i +
        ',2026-11-03,收款,模拟驾驶员甲,7400000000000002,' +
        company +
        ',7400000000000001,' +
        (i + 1) +
        '.35,承包费,模拟收款,T74-HT001',
    ).join('\n');
    await p.getByLabel('本方账号').fill('7400000000000001');
    await p
      .getByLabel('选择银行文件')
      .setInputFiles({ name: 'P108.csv', mimeType: 'text/csv', buffer: Buffer.from(head + body) });
    const start = Date.now();
    const [resp] = await Promise.all([
      p.waitForResponse((r) => r.url().endsWith('intake/preview')),
      p.getByRole('button', { name: '一键检查' }).click(),
    ]);
    if (!resp.ok()) throw Error('preview failed ' + resp.status());
    await expect(p.getByLabel('核对结果').first()).toContainText('已核对 ' + n + ' 笔');
    const delta = Date.now() - start;
    await expect(p.getByRole('button', { name: '确认并交接' })).toBeEnabled();
    const result = await resp.json();
    expect(result.rows.length).toBe(n);
    expect(
      result.rows.every((r, i) => r.status === 'ready' && r.amount === (i + 1) * 100 + 35),
    ).toBe(true);
    return delta;
  }
  const home = async (open, k, w, extra = false) => {
    const start = clock(),
      p = await open(k, w);
    const btn = p.locator('.rw-head-actions .desk-primary');
    await expect(btn).toBeEnabled({ timeout: 12000 });
    save({ stage, k, w, event: 'ready', ms: clock() - start });
    if (extra) {
      await btn.click();
      if (k === 'C') {
        await p.locator('.tw-panel select').first().selectOption(books[7].id);
        await expect(p.getByText(/最新申报表.*2027-01/)).toBeVisible({ timeout: 18000 });
        const refresh = p.getByRole('button', { name: '刷新办理状态' });
        expect(
          await refresh.evaluate((e) => e.closest('[data-work-source]')?.dataset.workSource),
        ).toBe('tax');
        await p.trialMark('taxCheck');
        const logged = p.waitForResponse(
          (r) =>
            r.url().endsWith('/efficiency/observations') &&
            r.request().postDataJSON()?.source === 'tax',
        );
        await p.getByRole('button', { name: '查看进度', exact: true }).first().click();
        await expect(p.getByText(/本期尚无已确认的本地申报表/).first()).toBeVisible();
        expect((await logged).status()).toBe(200);
        await p.trialMark('taxMissing');
      } else if (k === 'A') {
        await p.locator('.tp select').first().selectOption(books[7].id);
        await expect(p.getByText(/本次签认已领取，回执已核对/)).toBeVisible();
        await expect(p.getByRole('button', { name: '领取已复核凭证' })).toBeDisabled();
        await p.getByRole('button', { name: '查看原批次和回执' }).click();
        await expect(p.getByText(/批次详情 · /).first()).toBeVisible();
        await p.trialMark('duplicatePickup');
      } else if (k === 'E') {
        await expect(p.getByText('原件与凭证，一起核对', { exact: true })).toBeVisible();
        await expect(p.locator('.inline-review-backdrop[data-work-book]')).toBeVisible();
        await p.trialMark('reviewDetail');
      }
    }
    await p.observationsSettled();
    await p.context().close();
  };
  async function before(open, url) {
    for (const [name, people] of [
      ['normal', 'ABCDE'],
      ['backup', 'ABCDEF'],
    ]) {
      phase(name);
      for (const w of [1400, 390]) {
        await Promise.all(
          [...people].map((k) => home(open, k, w, name === 'normal' && 'ACE'.includes(k))),
        );
        console.log('Trial desk ready', name, w);
      }
    }
    phase('month');
    // Five simultaneous interactive reads, each against its own signed-in account.
    const paths = {
      A: url('archive', books[7]),
      B: url('accounting', live[1]),
      C: url('monthly', books[7]),
      D: url('workbench', live[0], '&desk=import'),
      E: url('insights', live[1]),
    };
    for (const w of [1400, 390])
      await Promise.all(
        Object.entries(paths).map(async ([k, route]) => {
          const start = clock(),
            p = await open(k, w, route);
          await {
            A: p.locator('.ar-archive-row'),
            B: p.locator('.draft-title'),
            C: p.getByText(/本页已锁期 5 \/ 5 家/),
            D: p.getByLabel('本方账号'),
            E: p.getByLabel('筛选单位'),
          }[k]
            .first()
            .waitFor();
          const ms = clock() - start;
          if (k === 'D') {
            const reads = await p.evaluate(() => {
              const paths = performance.getEntriesByType('resource').map((r) => new URL(r.name));
              return {
                lists: paths.filter((u) => u.pathname === '/api/workbench').length,
                choices: paths.filter(
                  (u) =>
                    u.pathname === '/api/workbench' &&
                    u.searchParams.get('choices_only') === 'true',
                ).length,
                hidden: paths.filter((u) =>
                  ['/api/workspace/tasks', '/api/documents/todos'].includes(u.pathname),
                ).length,
              };
            });
            expect(reads).toEqual({ lists: 1, choices: 1, hidden: 0 });
          }
          save({ stage, k, w, event: 'ready', ms });
          await p.context().close();
        }),
      );
    phase('large');
    for (const w of [1400, 390]) {
      const p = await open('D', w, url('workbench', live[0], '&desk=import'));
      await p.getByLabel('本方账号').waitFor();
      const ms = await preview(p);
      save({ stage, k: 'D', w, event: 'preview5000', ms });
      console.log('Trial preview 5000', w, ms);
      await p.context().close();
    }
    phase('tasks');
  }
  async function absence(open, url, zipPath, selectDraft) {
    if (!zipPath) throw Error('Original authorized download URL missing');
    phase('revoked');
    const e = await open('E', 1400, url('accounting', live[0]));
    await e.locator('.draft-title').first().waitFor();
    const a = await open('A', 390, url('archive', books[7]));
    await a.locator('.ar-archive-row').waitFor();
    const read = async (p, path) => {
      if (!p.testHeaders) throw Error('Scoped credentials required');
      const r = await p.request.get(path, { headers: p.testHeaders, maxRedirects: 0 });
      return r.status();
    };
    // This is a live draft book, with no frozen opening balance.
    const book = '/api/books/' + live[0].id;
    const ref = 'T74-1-11-049';
    await selectDraft(e, ref);
    await expect(
      e.locator('.review-panel').getByRole('button', { name: '确认审核', exact: true }),
    ).toBeEnabled();
    expect(await read(e, book)).toBe(200);
    expect(await read(a, zipPath)).toBe(200);
    fs.writeFileSync(path.join(host, 'run-absence'), 'T109', { flag: 'wx' });
    await expect.poll(() => fs.existsSync(path.join(host, 'absence-complete'))).toBe(true);
    for (const [p, route] of [
      [a, zipPath],
      [e, zipPath],
      [e, book],
    ])
      expect([403, 404]).toContain(await read(p, route));
    const f = await open('F', 390, url('accounting', live[0]));
    await f.locator('.draft-title').first().waitFor();
    expect(await read(f, book)).toBe(200);
    await selectDraft(f, ref);
    const panel = f.locator('.review-panel');
    await panel.getByRole('button', { name: '确认审核', exact: true }).click();
    await expect(panel).toContainText('已独立复核');
    await expect(panel).toContainText('已审核，尚未导出');
    await f.trialMark('reserveReview');
    expect([403, 404]).toContain(await read(f, zipPath));
    await Promise.all([e, a, f].map((p) => p.context().close()));
    console.log('E absence, A revocation, reserve handoff and download boundaries passed');
  }
  return { signedIn, before, absence };
};
