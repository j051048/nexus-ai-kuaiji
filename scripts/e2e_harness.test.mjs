import assert from 'node:assert/strict';
import { test } from 'node:test';
import { mkdtempSync, mkdirSync, writeFileSync, rmSync, existsSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { execFileSync } from 'node:child_process';
import { parseModes, sourceFingerprint, readRunResult, playwrightCLI } from './run_e2e.mjs';
import { testRecord, safeResults, buildFingerprint, sameBuild } from './e2e_reporter.mjs';
import { validateResults } from './e2e_gate.mjs';
import { createServer as httpServer, request } from 'node:http';
import { once } from 'node:events';
import { Socket } from 'node:net';
import { createServer as viteServer, loadConfigFromFile } from 'vite';

test('isolated Vite proxy reuses loopback API sockets without sharing request identity', async () => {
  const before = { ...process.env };
  const sockets = new Set();
  const api = httpServer((req, res) => {
    sockets.add(req.socket);
    res.writeHead(200, { 'content-type': 'application/json' });
    res.write('[');
    const finish = () => res.end(JSON.stringify(req.headers.authorization ?? null) + ']');
    if (req.url === '/api/slow') setTimeout(finish, 2300);
    else setImmediate(finish);
  });
  const config = async () =>
    (await loadConfigFromFile({ command: 'serve', mode: 'development' }, 'vite.config.ts')).config;
  let vite, proxy, agent;
  try {
    api.listen(0, '127.0.0.1');
    await once(api, 'listening');
    process.env.ACCOUNTING_API_PROXY = 'http://127.0.0.1:' + api.address().port;
    process.env.E2E_LOCAL_ISOLATION = '0';
    assert.equal((await config()).server.proxy['/api'].agent, undefined);
    process.env.E2E_LOCAL_ISOLATION = '1';
    const local = await config();
    agent = local.server.proxy['/api'].agent;
    process.env.ACCOUNTING_API_PROXY = 'http://127.0.0.1.invalid:1234';
    assert.equal((await config()).server.proxy['/api'].agent, undefined);
    vite = await viteServer({
      configFile: false,
      envDir: false,
      server: { ...local.server, middlewareMode: true, hmr: false },
      optimizeDeps: { noDiscovery: true },
    });
    proxy = httpServer(vite.middlewares);
    proxy.listen(0, '127.0.0.1');
    await once(proxy, 'listening');
    const probe = async (auth, path = 'probe') => {
      const url = 'http://127.0.0.1:' + proxy.address().port + '/api/' + path;
      const headers = auth ? { authorization: auth } : {};
      const req = request(url, { agent: false, headers });
      const response = once(req, 'response');
      req.end();
      const [res] = await response;
      assert.equal(res.statusCode, 200);
      let text = '';
      for await (const part of res) text += part;
      assert.deepEqual(JSON.parse(text), [auth]);
    };
    for (let i = 0; i < 20; i++) await probe(['test-A', 'test-B', null][i % 3]);
    assert.equal(sockets.size, 1);
    assert.equal(local.preview.proxy['/api'].agent, agent);

    // Uvicorn closes idle connections after 5s without a Keep-Alive hint.
    // Retire ours first, but never interrupt a slow in-flight response.
    await new Promise((resolve) => setTimeout(resolve, 2500));
    await probe(null, 'again');
    assert.equal(sockets.size, 2, 'idle connection was not retired ahead of upstream close');
    await probe('test-B', 'slow');
    assert.equal(sockets.size, 2);
  } finally {
    agent?.destroy();
    proxy?.close();
    await vite?.close();
    api.close();
    for (const key of ['ACCOUNTING_API_PROXY', 'E2E_LOCAL_ISOLATION']) {
      if (before[key] === undefined) delete process.env[key];
      else process.env[key] = before[key];
    }
  }
});

test('isolated proxy recovers only before connecting and never repeats a POST', async (t) => {
  const api = httpServer((req, res) => {
    deliveries.push(req.url);
    if (req.url === '/reset') req.socket.destroy();
    else res.end('ok');
  });
  const deliveries = [];
  const before = { ...process.env };
  let agent;
  try {
    api.listen(0, '127.0.0.1');
    await once(api, 'listening');
    const url = 'http://127.0.0.1:' + api.address().port;
    process.env.ACCOUNTING_API_PROXY = url;
    process.env.E2E_LOCAL_ISOLATION = '1';
    const file = await loadConfigFromFile(
      { command: 'serve', mode: 'development' },
      'vite.config.ts',
    );
    agent = file.config.server.proxy['/api'].agent;
    const connect = Socket.prototype.connect;
    let errors = ['EADDRINUSE'];
    const calls = t.mock.method(Socket.prototype, 'connect', function (...args) {
      const code = errors.shift();
      if (!code) return connect.apply(this, args);
      process.nextTick(() =>
        this.destroy(Object.assign(new Error(code), { code, syscall: 'connect' })),
      );
      return this;
    });
    const post = async (path) => {
      const req = request(url + path, { method: 'POST', agent, headers: { connection: 'close' } });
      const response = once(req, 'response');
      req.end('synthetic');
      const [res] = await response;
      res.resume();
      await once(res, 'end');
      assert.equal(res.statusCode, 200);
    };
    await post('/once');
    assert.equal(calls.mock.callCount(), 2);
    errors = ['EADDRINUSE', 'EADDRINUSE'];
    await assert.rejects(post('/occupied'), { code: 'EADDRINUSE' });
    assert.equal(calls.mock.callCount(), 4);
    errors = ['ECONNREFUSED'];
    await assert.rejects(post('/refused'), { code: 'ECONNREFUSED' });
    assert.equal(calls.mock.callCount(), 5);
    await assert.rejects(post('/reset'), { code: 'ECONNRESET' });
    assert.equal(calls.mock.callCount(), 6);
    assert.deepEqual(deliveries, ['/once', '/reset']);
    for (const code of ['ENOBUFS', 'EADDRNOTAVAIL']) {
      errors = [code];
      await post('/' + code);
    }
    assert.deepEqual(deliveries, ['/once', '/reset', '/ENOBUFS', '/EADDRNOTAVAIL']);
    assert.equal(file.config.server.hmr, false);
  } finally {
    agent?.destroy();
    api.close();
    for (const key of ['ACCOUNTING_API_PROXY', 'E2E_LOCAL_ISOLATION']) {
      if (before[key] === undefined) delete process.env[key];
      else process.env[key] = before[key];
    }
  }
});

test('preview must bind the same nonempty build before and after browser execution', () => {
  const dir = mkdtempSync(join(tmpdir(), 'v10-build-'));
  try {
    assert.throws(() => buildFingerprint(dir));
    mkdirSync(join(dir, 'dist'));
    writeFileSync(join(dir, 'dist', 'index.html'), '<script src="/app.js"></script>');
    writeFileSync(join(dir, 'dist', 'app.js'), 'first');
    const before = buildFingerprint(dir);
    assert.equal(sameBuild(before, buildFingerprint(dir)), true);
    writeFileSync(join(dir, 'dist', 'app.js'), 'replaced while testing');
    assert.equal(sameBuild(before, buildFingerprint(dir)), false);
    assert.equal(sameBuild(null, null), false);
    assert.equal(sameBuild('', ''), false);
  } finally {
    rmSync(dir, { recursive: true });
  }
});

test('real Playwright exit zero cannot hide expected failures, skipped tests or retry success', () => {
  mkdirSync('.codex', { recursive: true });
  const dir = mkdtempSync(join(process.cwd(), '.codex/v10-harness-'));
  mkdirSync(join(dir, 'e2e'));
  const reporter = join(process.cwd(), 'scripts/e2e_reporter.mjs').replaceAll('\\', '/');
  writeFileSync(
    join(dir, 'playwright.config.mjs'),
    `export default {
    testDir:'./e2e', workers:1, reporter:[[${JSON.stringify(reporter)}]], retries:0
  };`,
  );
  writeFileSync(
    join(dir, 'e2e/gate.spec.ts'),
    `import {test,expect} from '@playwright/test';
    test('good',()=>expect(true).toBe(true));
    test('expected failure',()=>{test.fail();expect(true).toBe(false);});
    test.skip('skipped',()=>{});
    test.describe('retry group',()=>{
      test.describe.configure({retries:1});
      test('retry success',({},info)=>expect(info.retry).toBe(1));
    });
  `,
  );
  const path = join(dir, 'result.json');
  // No page fixture, server, network or model: these are assertion-only tests.
  execFileSync(process.execPath, [playwrightCLI(), 'test'], {
    cwd: dir,
    stdio: 'pipe',
    env: {
      ...process.env,
      E2E_GATE_RESULT: path,
      E2E_GATE_RUN_ID: 'fixture',
      E2E_FRONTEND_MODE: 'dev',
    },
  });
  const loaded = readRunResult(path, 'fixture', 'dev');
  assert.equal(loaded.valid, true);
  const manifest = {
    version: 1,
    cases: ['good', 'expected failure', 'skipped', 'retry group › retry success'].map((title) => ({
      file: 'e2e/gate.spec.ts',
      title,
    })),
  };
  const checked = validateResults(manifest, loaded.report.results, {
    exitCode: 0,
    globalErrors: 0,
    sourceBefore: 'same',
    sourceAfter: 'same',
    runId: 'fixture',
    reportRunId: 'fixture',
  });
  assert.equal(checked.passed, false);
  assert.ok(checked.issues.some((x) => x.includes('EXPECTED_STATUS_NOT_PASSED')));
  assert.ok(checked.issues.some((x) => x.includes('OUTCOME_NOT_EXPECTED')));
  assert.ok(checked.issues.some((x) => x.includes('ATTEMPT_COUNT_NOT_ONE')));
});

test('installed Playwright CLI can be resolved without npx or network access', () => {
  assert.equal(existsSync(playwrightCLI()), true);
  assert.match(
    execFileSync(process.execPath, [playwrightCLI(), '--version']).toString(),
    /Version 1\./,
  );
});

test('only explicit dev, preview or both; no hidden selection overrides', () => {
  assert.deepEqual(parseModes(['--mode', 'both']), ['dev', 'preview']);
  assert.deepEqual(parseModes(['--mode', 'preview']), ['preview']);
  for (const args of [
    [],
    ['--mode', 'production'],
    ['--mode', 'dev', '--grep', 'foo'],
    ['--shard', '1/4'],
  ]) {
    assert.throws(() => parseModes(args));
  }
});

test('reporter retains describe identities and every attempt, but no data or error payload', () => {
  const fake = {
    title: 'task',
    location: { file: join(process.cwd(), 'e2e', 'example.spec.ts') },
    parent: {
      type: 'describe',
      title: 'scope',
      parent: { type: 'file', title: 'example.spec.ts' },
    },
    expectedStatus: 'failed',
    outcome: () => 'expected',
    results: [
      {
        status: 'failed',
        retry: 0,
        error: { message: 'synthetic-secret' },
        attachments: [{ body: 'document' }],
      },
    ],
  };
  const record = testRecord(fake, process.cwd());
  assert.equal(record.title, 'scope › task');
  assert.equal(record.file, 'e2e/example.spec.ts');
  assert.equal(record.expectedStatus, 'failed');
  assert.deepEqual(record.attempts, [{ status: 'failed', retry: 0 }]);
  assert.equal(JSON.stringify(record).includes('synthetic-secret'), false);
  assert.equal(JSON.stringify(record).includes('document'), false);
  const manifest = { version: 1, cases: [{ file: record.file, title: record.title }] };
  const projected = safeResults(manifest, [record, { file: 'secret-path', title: 'secret-body' }]);
  assert.equal(JSON.stringify(projected).includes('secret-'), false);
  assert.equal(projected.length, 1);
});

test('missing, damaged, foreign-run or malformed reports cannot be reused', () => {
  const dir = mkdtempSync(join(tmpdir(), 'v10-report-'));
  const path = join(dir, 'result.json');
  try {
    assert.equal(readRunResult(path, 'current', 'dev').valid, false);
    writeFileSync(path, '{');
    assert.equal(readRunResult(path, 'current', 'dev').valid, false);
    writeFileSync(
      path,
      JSON.stringify({ runId: 'old', mode: 'dev', globalErrors: 0, results: [] }),
    );
    assert.equal(readRunResult(path, 'current', 'dev').valid, false);
    writeFileSync(
      path,
      JSON.stringify({ runId: 'current', mode: 'preview', globalErrors: 0, results: [] }),
    );
    assert.equal(readRunResult(path, 'current', 'dev').valid, false);
    writeFileSync(
      path,
      JSON.stringify({ runId: 'current', mode: 'dev', globalErrors: 0, results: [] }),
    );
    assert.equal(readRunResult(path, 'current', 'dev').valid, true);
  } finally {
    rmSync(dir, { recursive: true });
  }
});

test('an embedded repository directory is bound without reading it as a file', () => {
  const dir = mkdtempSync(join(tmpdir(), 'v10-nested-'));
  const commit = (cwd, message) =>
    execFileSync(
      'git',
      ['-c', 'user.email=a@b.c', '-c', 'user.name=a', 'commit', '-qam', message],
      {
        cwd,
      },
    );
  try {
    execFileSync('git', ['init', '-q'], { cwd: dir });
    writeFileSync(join(dir, 'source.ts'), 'first');
    execFileSync('git', ['add', '.'], { cwd: dir });
    const nested = join(dir, 'scratch');
    mkdirSync(nested);
    execFileSync('git', ['init', '-q'], { cwd: nested });
    writeFileSync(join(nested, 'file.txt'), 'nested');
    execFileSync('git', ['add', '.'], { cwd: nested });
    commit(nested, 'nested one');
    // `git ls-files -o` reports the nested repository itself, not its files.
    const first = sourceFingerprint(dir);
    assert.equal(sourceFingerprint(dir), first);
    writeFileSync(join(nested, 'file.txt'), 'changed');
    commit(nested, 'nested two');
    assert.notEqual(sourceFingerprint(dir), first);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('candidate fingerprint includes uncommitted and new inputs, excludes ignored outputs', () => {
  const dir = mkdtempSync(join(tmpdir(), 'v10-source-'));
  try {
    execFileSync('git', ['init', '-q'], { cwd: dir });
    writeFileSync(join(dir, '.gitignore'), 'artifacts/\n');
    writeFileSync(join(dir, 'source.ts'), 'first');
    execFileSync('git', ['add', '.'], { cwd: dir });
    const before = sourceFingerprint(dir);
    mkdirSync(join(dir, 'artifacts'));
    writeFileSync(join(dir, 'artifacts', 'fake.db'), 'not-source');
    assert.equal(sourceFingerprint(dir), before);
    writeFileSync(join(dir, 'source.ts'), 'changed');
    assert.notEqual(sourceFingerprint(dir), before);
    const edited = sourceFingerprint(dir);
    writeFileSync(join(dir, 'new.spec.ts'), 'new test');
    assert.notEqual(sourceFingerprint(dir), edited);
  } finally {
    rmSync(dir, { recursive: true });
  }
});
