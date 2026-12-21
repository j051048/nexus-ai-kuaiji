import { useEffect, useRef, useState } from 'react';
import { api } from '../api';
import { currentEpoch, isCurrentScope } from '../request-scope';
import type { Session } from '../types';
import { CaseStart, type CaseRequest } from './CaseStart';
import { base, RunDetail, KernelHistory, type Run, type Summary } from './KernelHistory';

type Scope = Pick<Summary, 'book_id' | 'period' | 'company_id' | 'book_name' | 'company_name'>;
type Props = { session: Session; company: string; bookId?: string; period?: string };
export function StartInvestigation(props: Props) {
  const { session, company, bookId, period } = props;
  if (!company) return null;
  return (
    <Launcher
      key={JSON.stringify([session.scope_key, session.user_id, company, bookId, period])}
      {...props}
    />
  );
}
function Launcher({ session, company, bookId, period }: Props) {
  const [choices, setChoices] = useState<Scope[]>([]);
  const [selected, select] = useState(bookId || '');
  const [rid, setRid] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  const pending = useRef<AbortController | null>(null);
  const request = useRef('');
  const previous = useRef<CaseRequest>({ goal: 'delivery_blocker' });
  useEffect(() => {
    const check = new AbortController(),
      epoch = currentEpoch();
    const q = new URLSearchParams({ company_id: company });
    if (bookId) q.set('book_id', bookId);
    void api<{ items: Scope[] }>('/agent-runtime/capabilities?' + q.toString(), session, {
      signal: check.signal,
      force: true,
    })
      .then(({ items }) => {
        if (!check.signal.aborted && isCurrentScope(epoch))
          setChoices(
            items.filter(
              (b) =>
                b.company_id === company &&
                (!bookId || b.book_id === bookId) &&
                (!period || b.period === period),
            ),
          );
      })
      .catch(() => {
        if (!check.signal.aborted) setChoices([]);
      });
    return () => {
      check.abort();
      pending.current?.abort();
    };
  }, [session, company, bookId, period]);
  const scope = choices.find((b) => b.book_id === selected);
  if (!choices.length) return null;
  async function start(
    parent?: string,
    body: CaseRequest = parent ? previous.current : { goal: 'delivery_blocker' },
  ) {
    if (!scope || busy || pending.current) return;
    setBusy(true);
    setError(false);
    const controller = new AbortController(),
      epoch = currentEpoch();
    pending.current = controller;
    if (JSON.stringify(body) !== JSON.stringify(previous.current)) request.current = '';
    previous.current = body;
    request.current ||= crypto.randomUUID();
    try {
      const row = await api<Run>(base, session, {
        method: 'POST',
        body: {
          book_id: scope.book_id,
          period: scope.period,
          idempotency_key: request.current,
          parent_run_id: parent,
          ...body,
        },
        signal: controller.signal,
      });
      if (controller.signal.aborted || !isCurrentScope(epoch)) return;
      if (
        row.book_id !== scope.book_id ||
        row.company_id !== company ||
        row.period !== scope.period ||
        (row.goal ?? 'delivery_blocker') !== body.goal ||
        !row.id
      )
        throw Error();
      request.current = '';
      setRid(row.id);
    } catch {
      if (!controller.signal.aborted && isCurrentScope(epoch)) setError(true);
    } finally {
      pending.current = null;
      if (!controller.signal.aborted && isCurrentScope(epoch)) setBusy(false);
    }
  }
  return (
    <section aria-label="交付阻断调查" className="ki-launch">
      {rid && scope ? (
        <>
          <button
            className="text-button"
            type="button"
            onClick={() => {
              setRid('');
              setError(false);
              request.current = '';
            }}
            disabled={busy}
          >
            返回调查入口
          </button>
          <RunDetail
            key={rid}
            id={rid}
            bookId={scope.book_id}
            company={company}
            period={scope.period}
            session={session}
            restart={() => void start(rid)}
          />
        </>
      ) : (
        <>
          <div>
            <strong>交付为什么卡住了？</strong>
            <small>只读调查 · 不执行记账或签收</small>
          </div>
          {bookId && scope ? (
            <span>
              {scope.company_name} · {scope.book_name} · {scope.period}
            </span>
          ) : (
            <select
              aria-label="调查账套与期间"
              value={selected}
              disabled={busy}
              onChange={(e) => {
                select(e.target.value);
                request.current = '';
                setError(false);
              }}
            >
              <option value="">选择一个账套与期间</option>
              {choices.map((b) => (
                <option key={b.book_id} value={b.book_id}>
                  {b.company_name} · {b.book_name} · {b.period}
                </option>
              ))}
            </select>
          )}
          <button
            type="button"
            className="button secondary"
            disabled={!scope || busy}
            onClick={() => void start()}
          >
            {busy ? '提交中…' : '开始调查'}
          </button>
          {scope && (
            <CaseStart
              key={scope.book_id}
              scope={scope}
              session={session}
              busy={busy}
              start={(body) => void start(undefined, body)}
            />
          )}
          {scope && (
            <KernelHistory
              key={scope.book_id}
              company={company}
              bookId={scope.book_id}
              session={session}
              revision={0}
            />
          )}
        </>
      )}
      {error && <span role="alert">未能确认调查，请重试或查看活动记录。</span>}
    </section>
  );
}
