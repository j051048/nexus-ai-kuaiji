import { useEffect, useRef, useState } from 'react';
import { api, ApiError } from '../api';
import type { Session } from '../types';
import type { PoolBook } from '../PoolItemLink';
import { currentEpoch, isCurrentScope } from '../request-scope';
import { RunDetail, type Run } from './KernelHistory';

export function InspectionStart({
  session,
  book,
  ids,
}: {
  session: Session;
  book: PoolBook;
  ids: string[];
}) {
  const [enabled, show] = useState(false);
  const [id, choose] = useState(ids[0]);
  const [busy, setBusy] = useState(false);
  const [error, fail] = useState('');
  const [row, select] = useState<Run>();
  const request = useRef<AbortController | null>(null);
  const path = '/agent-runtime/books/' + encodeURIComponent(book.id) + '/inspections';
  useEffect(() => {
    const controller = new AbortController(),
      epoch = currentEpoch();
    void api<{ enabled: boolean }>(path, session, { signal: controller.signal, force: true })
      .then((r) => {
        if (!controller.signal.aborted && isCurrentScope(epoch)) show(r.enabled);
      })
      .catch(() => {
        if (!controller.signal.aborted) show(false);
      });
    return () => {
      controller.abort();
      request.current?.abort();
    };
  }, [session, path]);
  if (!enabled || !ids.includes(id)) return null;
  async function start() {
    if (request.current) return;
    const c = new AbortController(),
      epoch = currentEpoch();
    request.current = c;
    setBusy(true);
    fail('');
    try {
      const r = await api<Run>(path + '/' + encodeURIComponent(id), session, {
        method: 'POST',
        signal: c.signal,
      });
      if (c.signal.aborted || !isCurrentScope(epoch)) return;
      if (
        r.book_id !== book.id ||
        r.period !== book.period ||
        !r.inspection ||
        r.mode !== 'rules' ||
        (book.company_id && r.company_id !== book.company_id)
      )
        throw Error();
      select(r);
    } catch (e) {
      if (!c.signal.aborted && isCurrentScope(epoch))
        fail(
          e instanceof ApiError && e.status === 503
            ? '后台核查服务暂不可用，请稍后重试或联系管理员。'
            : '提醒状态或权限已变化，请复查。',
        );
    } finally {
      request.current = null;
      if (!c.signal.aborted && isCurrentScope(epoch)) setBusy(false);
    }
  }
  return (
    <div className="ki-other">
      {ids.length > 1 && (
        <select
          disabled={busy}
          aria-label="关联的检查提醒"
          value={id}
          onChange={(e) => {
            select(undefined);
            choose(e.target.value);
          }}
        >
          {ids.map((key, i) => (
            <option value={key} key={key}>
              第 {i + 1} 项 · {key.slice(-8)}
            </option>
          ))}
        </select>
      )}
      <button
        type="button"
        className="dw-button"
        disabled={busy}
        onClick={() => (row ? select(undefined) : void start())}
      >
        {row ? '收起调查' : '从提醒核查交付'}
      </button>
      {error && <p role="alert">{error}</p>}
      {row && (
        <RunDetail
          key={row.id}
          session={session}
          company={row.company_id}
          bookId={book.id}
          period={book.period}
          id={row.id}
          restart={() => void start()}
        />
      )}
    </div>
  );
}
