import { useEffect, useRef, useState } from 'react';
import type { BookChoice, Session } from './types';
import { api, errorMessage } from './api';
import { yuan } from './intake-progress';
import { useScopedQuery } from './useScopedQuery';

type Preview = {
  recipe: string;
  book_id: string;
  company_id: string;
  period: string;
  verified: boolean;
  company_column: boolean;
  total_cents: number;
  detail_count: number;
  fingerprint: string;
  append: boolean;
  can_register: boolean;
  voucher_blocker?: string;
  registration?: { id: string };
  comparison: {
    kind: 'first' | 'additional' | 'revision' | 'ambiguous' | 'duplicate' | 'preview';
    matched?: string;
    history: boolean;
    added: number;
    removed: number;
    changed: number;
    unchanged: number;
    examples?: Record<string, string[]>;
  };
};
type Line = { file: File; result?: Preview; error?: string; saved?: string; uncertain?: boolean };
type RecordItem = {
  id: string;
  recipe: string;
  rows: number;
  phase: string;
  owner: string;
  problem?: string;
  automatic: boolean;
  authorization?: string;
  amount: number;
  intent?: string;
  pair?: string[];
};
const kinds = {
  first: '新资料',
  additional: '新增批次',
  duplicate: '已登记，不重复办理',
  revision: '有变动，请打开原批次核对后更正',
  ambiguous: '缺少稳定单号或涉及多批，请分开核对',
  preview: '仅供核对',
};
const eligible = (line: Line) =>
  line.result?.can_register &&
  !line.saved &&
  !line.uncertain &&
  !line.error &&
  !line.result.voucher_blocker;
const trouble = (line: Line) =>
  line.error ||
  line.result?.voucher_blocker ||
  (line.result &&
    (!line.result.verified || ['ambiguous', 'revision'].includes(line.result.comparison.kind)));

export default function SheetIntakeBatch({
  session,
  book,
  labels,
  disabled,
  onBusy,
  onOpen,
}: {
  session: Session;
  book: BookChoice;
  labels: Record<string, readonly string[]>;
  disabled: boolean;
  onBusy: (v: boolean) => void;
  onOpen: (kind: string, id: string) => void;
}) {
  const [lines, setLines] = useState<Line[]>([]);
  const [notice, setNotice] = useState('');
  const [checked, setChecked] = useState(false);
  const [progress, setProgress] = useState([0, 0]);
  const [waiting, watch] = useState(false);
  const armed = useRef<AbortController | null>(null);
  const running = useRef<AbortController | null>(null);
  const path = '/fsc/books/' + encodeURIComponent(book.id) + '/original-sheet';
  const queue = useScopedQuery(
    async (signal) => {
      const r = await api<{ book_id: string; items: RecordItem[] }>(path + '/queue', session, {
        force: true,
        signal,
      });
      if (r.book_id !== book.id || !Array.isArray(r.items)) throw new Error('批次与当前账套不一致');
      return r.items;
    },
    JSON.stringify([session.scope_key, book.id, book.period]),
  );
  useEffect(
    () => () => {
      running.current?.abort();
      armed.current?.abort();
    },
    [],
  );
  // The authorization belongs to a specific, visible selection, never to
  // future uploads. A navigation or failed read cancels the waiting session.
  async function awaitConfirmation(rows: RecordItem[]) {
    if (!rows.length || running.current || armed.current || disabled) return;
    const ctrl = new AbortController();
    const signal = ctrl.signal;
    armed.current = ctrl;
    watch(true);
    const expires = Date.now() + 15 * 60 * 1000;
    const expected = new Map(rows.map((row) => [row.id, row.intent]));
    try {
      while (expected.size && !signal.aborted) {
        setNotice('等待复核主管核对 ' + expected.size + ' 份。仅本页、本批有效，15 分钟内可取消。');
        await new Promise<void>((resolve) => {
          const done = () => {
            clearTimeout(timer);
            signal.removeEventListener('abort', done);
            resolve();
          };
          const timer = setTimeout(done, 10000);
          signal.addEventListener('abort', done, { once: true });
        });
        if (signal.aborted) return;
        if (Date.now() >= expires) throw new Error('本次接续已到期');
        if (document.visibilityState !== 'visible') continue;
        const current = await api<{ book_id: string; items: RecordItem[] }>(
          path + '/queue',
          session,
          { signal, force: true },
        );
        if (current.book_id !== book.id) throw new Error('账套已变');
        for (const [id, intent] of expected) {
          const row = current.items.find((x) => x.id === id);
          if (!row || !intent || row.intent !== intent) throw new Error('原表、政策或科目已变化');
          if (!row.automatic || !row.authorization) continue;
          if (signal.aborted || document.visibilityState !== 'visible') break;
          expected.delete(id);
          onBusy(true);
          try {
            await api(path + '/' + encodeURIComponent(id) + '/continue', session, {
              method: 'POST',
              signal,
              body: { confirm_fingerprint: row.authorization },
            });
          } finally {
            if (!signal.aborted) onBusy(false);
          }
        }
      }
      if (!signal.aborted) setNotice('已生成凭证草稿，请交独立复核。');
    } catch (e) {
      if (!signal.aborted) setNotice(errorMessage(e) + ' 已停止接续，请先核实批次进度。');
    } finally {
      if (!signal.aborted) {
        watch(false);
        armed.current = null;
        queue.reload();
      }
    }
  }
  async function run(count: number, action: (i: number, signal: AbortSignal) => Promise<void>) {
    if (disabled || armed.current || running.current || !count) return;
    const ctrl = new AbortController();
    running.current = ctrl;
    onBusy(true);
    setNotice('');
    setProgress([0, count]);
    try {
      for (let i = 0; i < count && !ctrl.signal.aborted; i++) {
        await action(i, ctrl.signal);
        setProgress([i + 1, count]);
      }
    } catch (e) {
      if (!ctrl.signal.aborted) setNotice(errorMessage(e) + ' 请先核实本月进度，不自动重试。');
    } finally {
      if (!ctrl.signal.aborted) {
        running.current = null;
        onBusy(false);
        setChecked(false);
        queue.reload();
      }
    }
  }
  async function read(file: File, signal: AbortSignal, confirm?: Preview) {
    if (!file.size || file.size > 10 * 1024 * 1024) throw new Error('文件须非空且不超过 10 MB');
    const body = new FormData();
    body.set('file', file);
    body.set('recipe', confirm?.recipe ?? 'auto');
    if (confirm) {
      body.set('confirm_fingerprint', confirm.fingerprint);
      if (confirm.append) body.set('append', 'true');
    }
    const result = await api<Preview>(path, session, { method: 'POST', signal, body });
    if (
      result.book_id !== book.id ||
      result.company_id !== book.company_id ||
      result.period !== book.period ||
      !Object.prototype.hasOwnProperty.call(labels, result.recipe) ||
      (confirm
        ? !result.registration ||
          result.fingerprint !== confirm.fingerprint ||
          result.recipe !== confirm.recipe
        : !result.comparison)
    )
      throw new Error('单位、期间或核对结果不一致');
    return result;
  }
  function receive(files: File[], replace?: number) {
    if (disabled || armed.current || running.current || !files.length) return;
    if (files.length > 20) {
      setNotice('每次最多选择 20 份原表');
      return;
    }
    const rows = replace === undefined ? files.map((file) => ({ file }) as Line) : [...lines];
    setChecked(false);
    setLines(rows);
    void run(files.length, async (i, signal) => {
      const file = files[i],
        idx = replace ?? i;
      try {
        rows[idx] = { file, result: await read(file, signal) };
      } catch (e) {
        rows[idx] = { file, error: errorMessage(e) };
      }
      setLines([...rows]);
    });
  }
  const pending = (queue.data ?? []).filter((x) => x.intent && !x.automatic);
  const ready = lines.filter(eligible);
  function save() {
    if (!checked) return;
    const saved = new Set<string>();
    void run(ready.length, async (i, signal) => {
      const line = ready[i],
        r = line.result!;
      let update: Partial<Line>;
      let preview = r;
      if (saved.has(r.recipe)) {
        const fresh = await read(line.file, signal);
        if (!eligible({ file: line.file, result: fresh })) {
          setLines((old) => old.map((l) => (l === line ? { ...l, result: fresh } : l)));
          return;
        }
        preview = fresh;
      }
      try {
        const result = await read(line.file, signal, preview);
        update = { saved: result.registration!.id };
        saved.add(r.recipe);
      } catch (e) {
        update = { error: errorMessage(e) + ' 请核实本月登记记录。', uncertain: true };
      }
      setLines((old) => old.map((l) => (l === line ? { ...l, ...update } : l)));
      if (update.uncertain) throw new Error('登记结果待核实');
    });
  }
  const automatic = (queue.data ?? []).filter(
    (x) => x.automatic && x.authorization && x.pair?.length === 2,
  );
  const counted = lines.filter(
    (l) => l.result?.verified && !trouble(l) && l.result.comparison.kind !== 'duplicate',
  );
  return (
    <section aria-label="批次接收进度" style={{ overflowWrap: 'anywhere', minWidth: 0 }}>
      {!waiting && book.permissions.edit && (
        <>
          <p>
            仅核对 {book.company_name ?? book.name} · {book.period}{' '}
            的资料。每份单独核对，缺少单位列时请对照原件。
          </p>
          <label>
            同时选择多份原表
            <input
              type="file"
              accept=".xlsx,.csv"
              multiple
              disabled={disabled}
              style={{ maxWidth: '100%' }}
              onChange={(e) => {
                receive(Array.from(e.target.files ?? []));
                e.target.value = '';
              }}
            />
          </label>
          {lines.length > 0 && (
            <>
              <p role="status">
                本次进度 {progress[0]} / {progress[1]} · 核对相符{' '}
                {counted.reduce((n, l) => n + l.result!.detail_count, 0)} 笔 · 待处理{' '}
                {lines.filter(trouble).length} 份
              </p>
              <progress aria-label="本次处理进度" max={progress[1] || 1} value={progress[0]} />
              <ol>
                {lines.map(({ file, result: r, error, saved, uncertain }, i) => (
                  <li key={i}>
                    <strong>{file.name}</strong>{' '}
                    {r && (
                      <>
                        {labels[r.recipe][0]} · {r.detail_count} 笔 · {yuan(r.total_cents)} 元 ·{' '}
                        {r.comparison.history ? '已核对历史表头' : '标准表头'}
                        <div>
                          {saved ? '已登记，交复核主管确认' : kinds[r.comparison.kind]} ·{' '}
                          {r.company_column ? '单位列已核对' : '未提供单位列'}
                          {!r.verified ? ' · 合计未核实' : ''}
                        </div>
                        {r.comparison.kind === 'revision' && (
                          <div>
                            新增 {r.comparison.added} · 修改 {r.comparison.changed} · 原有未见{' '}
                            {r.comparison.removed} · 未变 {r.comparison.unchanged}。不删除历史记录。
                            {Object.entries(r.comparison.examples ?? {}).map(
                              ([k, v]) =>
                                v.length > 0 && (
                                  <span key={k}>
                                    {{ added: '新增', changed: '变动', removed: '未见' }[k]}单号{' '}
                                    {v.join('、')}{' '}
                                  </span>
                                ),
                            )}
                          </div>
                        )}
                        {r.voucher_blocker && <p>{r.voucher_blocker}</p>}
                        {r.comparison.matched && (
                          <button
                            className="rw-btn"
                            disabled={disabled}
                            onClick={() => onOpen(r.recipe, r.comparison.matched!)}
                          >
                            查看原批次
                          </button>
                        )}
                      </>
                    )}
                    {error && <p role="alert">{error}</p>}
                    {!uncertain &&
                      !saved &&
                      (error || r?.voucher_blocker || (r && !r.verified)) && (
                        <label>
                          更换{file.name}
                          <input
                            type="file"
                            accept=".xlsx,.csv"
                            style={{ maxWidth: '100%' }}
                            disabled={disabled}
                            onChange={(e) => {
                              receive(Array.from(e.target.files ?? []), i);
                              e.target.value = '';
                            }}
                          />
                        </label>
                      )}
                  </li>
                ))}
              </ol>
              {ready.length > 0 && (
                <>
                  <label>
                    <input
                      type="checkbox"
                      disabled={disabled}
                      checked={checked}
                      onChange={(e) => setChecked(e.target.checked)}
                    />
                    确认资料属于本单位和当前期间，已核对类型与合计
                  </label>
                  <button
                    type="button"
                    className="rw-action"
                    disabled={disabled || !checked}
                    onClick={save}
                  >
                    登记已核对原表（{ready.length}）
                  </button>
                </>
              )}
            </>
          )}
        </>
      )}
      {notice && <p role="alert">{notice}</p>}
      <h3>本月办理进度</h3>
      <button
        type="button"
        className="rw-btn"
        disabled={disabled || queue.loading}
        onClick={queue.reload}
      >
        刷新本月进度
      </button>
      {queue.error && <p role="alert">{queue.error}</p>}
      {queue.data?.map((item) => (
        <p key={item.id}>
          {labels[item.recipe]?.[0]} · 批次 {item.id.slice(0, 8)} · {item.rows} 笔 · {item.phase} ·{' '}
          {item.owner} {item.problem}
          {yuan(item.amount)} 元 ·{' '}
          {item.intent && <span>沿用已复核科目 {item.pair?.join(' / ')}</span>}
          <button
            className="rw-btn"
            disabled={disabled}
            onClick={() => onOpen(item.recipe, item.id)}
          >
            打开核对
          </button>
        </p>
      ))}
      {waiting ? (
        <button
          type="button"
          className="rw-btn"
          disabled={disabled}
          onClick={() => {
            armed.current?.abort();
            armed.current = null;
            watch(false);
            setNotice('已取消等待。已生成的草稿保留。');
            queue.reload();
          }}
        >
          取消等待
        </button>
      ) : (
        pending.length > 0 && (
          <button
            type="button"
            className="rw-btn"
            disabled={disabled || queue.loading || !!queue.error}
            onClick={() => void awaitConfirmation(pending)}
          >
            按以上科目，原表确认后自动生成草稿（{pending.length}），离开本页停止
          </button>
        )
      )}
      {!waiting && automatic.length > 0 && (
        <button
          className="rw-action"
          disabled={disabled || queue.loading || !!queue.error}
          onClick={() =>
            void run(automatic.length, async (i, signal) => {
              const entry = automatic[i];
              await api(path + '/' + encodeURIComponent(entry.id) + '/continue', session, {
                method: 'POST',
                signal,
                body: { confirm_fingerprint: entry.authorization },
              });
            })
          }
        >
          按已核对规则接续生成草稿（{automatic.length}），仍需独立复核
        </button>
      )}
    </section>
  );
}
