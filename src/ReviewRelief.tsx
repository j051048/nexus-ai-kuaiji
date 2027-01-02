import { useEffect, useRef, useState } from 'react';
import { api, errorMessage } from './api';
import { currentEpoch, isCurrentScope } from './request-scope';
import type { Session } from './types';

type Relief = {
  book_id: string;
  candidates: { user_id: string; name: string }[];
  can_approve: boolean;
  as_of: string;
  items: {
    id: string;
    book_id: string;
    to_user_id: string;
    requested_by: string;
    starts_at: string;
    ends_at: string;
    status: string;
    reason: string;
    effective: boolean;
    can_approve: boolean;
    approval_blocker: string;
  }[];
};

function localTime(date: Date) {
  return new Date(+date - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}

export function ReviewRelief({ bookId, session }: { bookId: string; session: Session }) {
  const [open, setOpen] = useState(false);
  return (
    <section className="tp-relief" aria-label="复核岗位交接">
      <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}>
        请假替补
      </button>
      {open && (
        <ReliefForm
          key={JSON.stringify([session.scope_key, session.user_id, bookId])}
          bookId={bookId}
          session={session}
        />
      )}
    </section>
  );
}

function ReliefForm({ bookId, session }: { bookId: string; session: Session }) {
  const [data, setData] = useState<Relief | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [revision, refresh] = useState(0);
  const [start, setStart] = useState(() => localTime(new Date()));
  const [end, setEnd] = useState(() => localTime(new Date(Date.now() + 86400000)));
  const [person, setPerson] = useState('');
  const [reason, setReason] = useState('');
  const [revoke, setRevoke] = useState('');
  const pending = useRef<AbortController | null>(null);
  const base = '/books/' + encodeURIComponent(bookId) + '/review-delegations';
  useEffect(() => {
    const controller = new AbortController();
    const epoch = currentEpoch();
    setData(null);
    setError('');
    api<Relief>(base, session, { signal: controller.signal, force: true })
      .then((value) => {
        if (controller.signal.aborted || !isCurrentScope(epoch)) return;
        if (value.book_id !== bookId || value.items.some((item) => item.book_id !== bookId))
          throw new Error('账套已变化，请刷新');
        setData(value);
      })
      .catch((err) => {
        if (!controller.signal.aborted && isCurrentScope(epoch)) setError(errorMessage(err));
      });
    return () => {
      controller.abort();
      pending.current?.abort();
      pending.current = null;
    };
  }, [base, bookId, revision, session]);
  useEffect(() => {
    if (!data || busy) return;
    // Refresh at the first server-side transition. The browser clock may differ
    // from PostgreSQL, and a scheduled grant still needs a new eligibility read.
    const asOf = Date.parse(data.as_of);
    const waits = data.items
      .filter((row) => ['active', 'pending'].includes(row.status))
      .flatMap((row) => [Date.parse(row.starts_at) - asOf, Date.parse(row.ends_at) - asOf])
      .filter((wait) => wait > 0);
    if (!waits.length) return;
    const timer = window.setTimeout(() => refresh((n) => n + 1), Math.min(...waits, 86400000) + 1);
    return () => window.clearTimeout(timer);
  }, [data, busy]);
  async function submit(path: string, body: Record<string, string>) {
    if (pending.current) return;
    const controller = new AbortController();
    pending.current = controller;
    const epoch = currentEpoch();
    setBusy(true);
    setError('');
    try {
      await api(base + path, session, { method: 'POST', body, signal: controller.signal });
      if (controller.signal.aborted || !isCurrentScope(epoch)) return;
      setReason('');
      setRevoke('');
      setPerson('');
      setData(null);
      refresh((v) => v + 1);
    } catch (err) {
      if (!controller.signal.aborted && isCurrentScope(epoch)) setError(errorMessage(err));
    } finally {
      if (pending.current === controller) {
        pending.current = null;
        setBusy(false);
      }
    }
  }
  return (
    <>
      <p>请假前先申请，批准后再交接。须另一名管理员批准，仅限本账套，最长 31 天。</p>
      <p>替补仅办独立复核，不能代办付款审批、单据凭证复核或档案导出。缺人时暂停对应业务。</p>
      {error && <p role="alert">{error}</p>}
      {!data && !error && <p>正在核对替补资格…</p>}
      <button type="button" disabled={busy} onClick={() => refresh((v) => v + 1)}>
        刷新替补状态
      </button>
      {data && (
        <>
          {data.items.map((row) => {
            const mine = row.requested_by === session.user_id;
            const active =
              ['pending', 'active'].includes(row.status) &&
              Date.parse(row.ends_at) > Date.parse(data.as_of);
            const status =
              row.status === 'revoked'
                ? '已撤销'
                : !active
                  ? '已到期'
                  : row.status === 'pending'
                    ? '待批准'
                    : row.approval_blocker
                      ? '需重新安排'
                      : row.effective
                        ? '替补生效中'
                        : '待开始';
            const id = '/' + encodeURIComponent(row.id);
            return (
              <article key={row.id}>
                <strong>{status}</strong> ·{' '}
                {data.candidates.find((c) => c.user_id === row.to_user_id)?.name ?? '指定替补人'}
                <p>
                  {new Date(row.starts_at).toLocaleString()} 至{' '}
                  {new Date(row.ends_at).toLocaleString()} · {row.reason}
                </p>
                {active && row.approval_blocker && <p role="status">{row.approval_blocker}</p>}
                {active &&
                  row.can_approve &&
                  data.can_approve &&
                  !mine &&
                  row.status === 'pending' && (
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => submit(id + '/approve', {})}
                    >
                      批准替补
                    </button>
                  )}
                {active && (mine || data.can_approve) && (
                  <form
                    onSubmit={(e) => {
                      e.preventDefault();
                      void submit(id + '/revoke', { reason: revoke.trim() });
                    }}
                  >
                    <label>
                      撤销事由
                      <input
                        maxLength={500}
                        value={revoke}
                        onChange={(e) => setRevoke(e.target.value)}
                      />
                    </label>
                    <button disabled={busy || revoke.trim().length < 5}>撤销替补</button>
                  </form>
                )}
              </article>
            );
          })}
          {data.candidates.length ? (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                void submit('', {
                  to_user_id: person,
                  starts_at: new Date(start).toISOString(),
                  ends_at: new Date(end).toISOString(),
                  reason: reason.trim(),
                });
              }}
            >
              <label>
                替补复核人
                <select required value={person} onChange={(e) => setPerson(e.target.value)}>
                  <option value="">请选择</option>
                  {data.candidates.map((c) => (
                    <option key={c.user_id} value={c.user_id}>
                      {c.name}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                开始时间
                <input
                  type="datetime-local"
                  required
                  value={start}
                  onChange={(e) => setStart(e.target.value)}
                />
              </label>
              <label>
                结束时间
                <input
                  type="datetime-local"
                  required
                  value={end}
                  onChange={(e) => setEnd(e.target.value)}
                />
              </label>
              <label>
                替补事由
                <input
                  maxLength={500}
                  placeholder="至少五个字"
                  value={reason}
                  onChange={(e) => setReason(e.target.value)}
                />
              </label>
              <button
                disabled={busy || !person || !start || end <= start || reason.trim().length < 5}
              >
                提交替补申请
              </button>
            </form>
          ) : (
            <p>暂无可选替补。请先安排无冲突的独立复核人员，核对账套只读权限后刷新。</p>
          )}
        </>
      )}
    </>
  );
}
