import { useEffect, useState, useRef } from 'react';
import { api } from '../api';
import { currentEpoch, isCurrentScope } from '../request-scope';
import type { Session } from '../types';
import { InvestigationCard, type Finding } from './InvestigationCard';

export type Summary = {
  goal?: string;
  id: string;
  book_id: string;
  company_id: string;
  book_name: string;
  company_name: string;
  period: string;
  state: string;
  version: number;
  created_ms: number;
};
export type Run = Summary & {
  inspection?: boolean;
  queue_timeout?: boolean;
  template?: { status: string; version?: number; versions?: number[] } | null;
  choice_labels?: Record<string, string>;
  handoff?: boolean;
  reads: number;
  mode: string;
  active_ms: number;
  packages: string[];
  package_versions: Record<string, number>;
  finding: Finding | null;
};
export type Progress = { seq: number; state: string; code: string; at_ms: number };
export const base = '/agent-runtime/runs';
const states: Record<string, string> = {
  queued: '排队中',
  running: '调查中',
  verifying: '核验证据',
  waiting_input: '请补充交付批次',
  completed: '核验结束',
  partial: '证据不完整',
  needs_review: '需要人工复核',
  cancelled: '已取消',
  taken_over: '已接管',
  stale: '依据已过期',
  revoked: '权限已变化',
  failed: '调查中止',
  needs_reconciliation: '费用待核对',
  cost_reconciled: '费用已核对，调查未完成',
};
const steps: Record<string, string> = {
  timeout: '调查处理超时，已停止',
  queue_timeout: '后台等待超时，未继续调用',
  failed: '调查未完成，请检查后台服务',
  'settlement.diff': '结算与到账差异',
  'tplus.receipt': 'T+ 交接回执',
  'tplus.report': 'T+ 双轨报告',
  'delivery.status': '交付及签收',
  'close.blockers': '月结预检',
  'voucher.status': '凭证状态',
  'review.pending': '待复核草稿',
};
export const active = (state: string) =>
  ['queued', 'running', 'verifying', 'waiting_input'].includes(state);

function Handoff({ session, row }: { session: Session; row: Run }) {
  const [failed, setFailed] = useState(false);
  const pending = useRef<AbortController | null>(null);
  useEffect(() => () => pending.current?.abort(), []);
  async function open() {
    if (pending.current) return;
    const epoch = currentEpoch(),
      c = new AbortController();
    pending.current = c;
    try {
      const { path } = await api<{ path: string }>(
        base + '/' + encodeURIComponent(row.id) + '/handoff?version=' + row.version,
        session,
        { signal: c.signal, force: true },
      );
      const url = new URL(path, location.origin);
      if (
        url.origin !== location.origin ||
        !/^\/workspace\/(settlement|review|formal-books|documents|delivery)$/.test(url.pathname) ||
        (url.pathname === '/workspace/formal-books' && url.hash !== '#formal-close') ||
        url.searchParams.get('book') !== row.book_id ||
        url.searchParams.get('company') !== row.company_id ||
        url.searchParams.get('period') !== row.period
      )
        throw Error();
      if (isCurrentScope(epoch) && !c.signal.aborted) window.location.assign(url.href);
    } catch {
      if (!c.signal.aborted && isCurrentScope(epoch)) setFailed(true);
    } finally {
      pending.current = null;
    }
  }
  return (
    <>
      <button type="button" className="button secondary" onClick={() => void open()}>
        核实后前往原业务页
      </button>
      {failed && <p role="alert">未能核实原业务范围，请刷新调查依据。</p>}
    </>
  );
}

export function RunDetail({
  session,
  id,
  bookId,
  period,
  company,
  restart,
  readOnly = false,
  fromHistory = false,
}: {
  session: Session;
  id: string;
  bookId: string;
  period: string;
  company: string;
  restart?: () => void;
  fromHistory?: boolean;
  readOnly?: boolean;
}) {
  const [row, setRow] = useState<Run>();
  const [events, setEvents] = useState<Progress[]>([]);
  const [failed, setFailed] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const [commandError, setCommandError] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    const epoch = currentEpoch();
    let timer: number | undefined;
    let after = 0;
    const path = base + '/' + encodeURIComponent(id);
    const current = () => isCurrentScope(epoch) && !controller.signal.aborted;
    async function update() {
      try {
        const opts = { signal: controller.signal, force: true };
        const r = await api<Run>(path, session, opts);
        if (!current()) return;
        if (r.id !== id || r.company_id !== company || r.book_id !== bookId || r.period !== period)
          throw new Error('scope');
        const page = await api<{ items: Progress[] }>(
          path + '/events?after=' + after,
          session,
          opts,
        );
        if (!current()) return;
        setRow(r);
        setFailed(false);
        const added = page.items.filter((event) => event.seq > after);
        if (added.length) {
          const initial = after === 0;
          setEvents((prev) =>
            initial ? added : [...prev.filter((e) => e.seq < added[0].seq), ...added],
          );
          after = added[added.length - 1].seq;
        }
        if (active(r.state) && !r.queue_timeout)
          timer = window.setTimeout(update, r.state === 'waiting_input' ? 5000 : 1100);
      } catch {
        if (current()) {
          setRow(undefined);
          setEvents([]);
          setFailed(true);
        }
      }
    }
    void update();
    const recheck = () => {
      if (current()) {
        setRow(undefined);
        setRefresh((v) => v + 1);
      }
    };
    window.addEventListener('focus', recheck);
    return () => {
      controller.abort();
      window.removeEventListener('focus', recheck);
      window.clearTimeout(timer);
    };
  }, [session, id, company, bookId, period, refresh]);
  if (failed)
    return (
      <p role="alert">
        此调查暂不可见。
        <button type="button" className="text-button" onClick={() => setRefresh((v) => v + 1)}>
          重试
        </button>
      </p>
    );
  if (
    !row ||
    row.id !== id ||
    row.company_id !== company ||
    row.book_id !== bookId ||
    row.period !== period
  )
    return <p role="status">正在核对调查范围…</p>;
  return (
    <InvestigationCard
      company={row.company_name}
      book={row.book_name}
      period={row.period}
      finding={row.finding}
    >
      {row.inspection && <p>由主动检查提醒发起 · 只核查交付，不处理原提醒</p>}
      {row.template && (
        <p>
          {row.template.status === 'conflict'
            ? '经验模板冲突，已停用建议并按标准顺序核查。'
            : '本次绑定调查模板第 ' + row.template.version + ' 版，仅适用于复核与凭证双重阻断。'}
        </p>
      )}
      <p>
        {row.state === 'waiting_input' && row.choice_labels && Object.keys(row.choice_labels).length
          ? '请补选来源'
          : states[row.state] || '状态待核实'}{' '}
        · 已查 {row.reads} / 6 步 · {row.mode === 'rules' ? '规则调查' : '受控规划'}
      </p>
      <ol>
        {events
          .filter((e) => steps[e.code])
          .map((e) => (
            <li key={e.seq}>{steps[e.code]}</li>
          ))}
      </ol>
      {row.queue_timeout && (
        <p role="alert">后台等待已超过 5 分钟，请刷新状态或联系管理员。可取消调查或人工接管。</p>
      )}
      {row.state === 'stale' && <p>调查依据已变化。请按当前版本重新核对。</p>}
      {commandError && <p role="alert">操作未确认，已重新读取当前状态。</p>}
      {!readOnly && row.handoff && <Handoff session={session} row={row} />}
      {!readOnly && active(row.state) && (
        <Commands
          session={session}
          row={row}
          reload={(error) => {
            setCommandError(error);
            setRow(undefined);
            setRefresh((v) => v + 1);
          }}
        />
      )}
      {(!active(row.state) || row.queue_timeout) && (
        <button
          type="button"
          className="text-button"
          onClick={() => {
            setRow(undefined);
            setRefresh((v) => v + 1);
          }}
        >
          刷新调查依据
        </button>
      )}
      {!active(row.state) && (
        <Replay
          key={row.id + ':' + row.version}
          session={session}
          row={row}
          unavailable={() => setFailed(true)}
        />
      )}
      {['stale', 'cancelled', 'failed'].includes(row.state) &&
        restart &&
        !readOnly &&
        !(fromHistory && row.inspection) && (
          <button type="button" className="button secondary" onClick={restart}>
            重新调查
          </button>
        )}
    </InvestigationCard>
  );
}

function Commands({
  session,
  row,
  reload,
}: {
  session: Session;
  row: Run;
  reload: (error: boolean) => void;
}) {
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const pending = useRef<AbortController | null>(null);
  useEffect(() => () => pending.current?.abort(), []);
  async function send(op: string, package_id?: string) {
    if (pending.current) return;
    const controller = new AbortController(),
      epoch = currentEpoch();
    pending.current = controller;
    setBusy(true);
    let error = false;
    try {
      await api(base + '/' + encodeURIComponent(row.id) + '/' + op, session, {
        method: 'POST',
        signal: controller.signal,
        body: {
          expected_version: row.version,
          idempotency_key: crypto.randomUUID(),
          package_id,
          reason: op === 'takeover' ? reason : undefined,
        },
      });
    } catch {
      error = true;
    } finally {
      if (!controller.signal.aborted && isCurrentScope(epoch)) reload(error);
    }
  }
  return (
    <div className="ki-actions">
      {row.state === 'waiting_input' &&
        row.packages.map((id, index) => (
          <button
            type="button"
            className="button secondary"
            disabled={busy}
            onClick={() => void send('input', id)}
            key={id}
          >
            {row.choice_labels?.[id] ||
              '核查第 ' + row.package_versions[id] + ' 版' + (index === 0 ? '（最新）' : '')}
          </button>
        ))}
      <select
        aria-label="接管理由"
        value={reason}
        disabled={busy}
        onChange={(e) => setReason(e.target.value)}
      >
        <option value="">选择接管理由</option>
        {['来源有误', '需要线下核对', '客户已反馈'].map((r) => (
          <option key={r}>{r}</option>
        ))}
      </select>
      <button
        type="button"
        className="button secondary"
        disabled={busy || !reason}
        onClick={() => void send('takeover')}
      >
        人工接管
      </button>
      <button
        type="button"
        className="text-button"
        disabled={busy}
        onClick={() => void send('cancel')}
      >
        取消调查
      </button>
    </div>
  );
}

const reasons: Record<string, string> = {
  source_issue: '来源有误',
  offline_review: '需要线下核对',
  client_feedback: '客户已反馈',
  takeover: '人工接管',
  handoff: '规划未能继续或请求人工介入',
  conflict: '来源或范围不一致',
  limit: '时间或步骤达到上限',
  unchecked: '缺少有效月结检查',
  unsigned: '本版未签收',
  signed: '本版已签收',
  no_package: '无交付包',
  blocked: '月结阻断',
  pending_review: '草稿待复核',
  cancel: '用户取消',
};
type Trace = Pick<Run, 'id' | 'book_id' | 'period' | 'version' | 'active_ms' | 'state'> & {
  policy: string;
  reason: string;
  steps: { seq: number; tool: string; version: number; duration_ms: number }[];
  references: { seq: number; version: string; fields: string[]; object_id?: string }[];
  attempts: {
    seq: number;
    state: string;
    period: string;
    amount: number;
    input_tokens: number | null;
    output_tokens: number | null;
  }[];
};
function Replay({
  session,
  row,
  unavailable,
}: {
  session: Session;
  row: Run;
  unavailable: () => void;
}) {
  const [trace, setTrace] = useState<Trace>();
  const [busy, setBusy] = useState(false);
  const pending = useRef<AbortController | null>(null);
  useEffect(() => () => pending.current?.abort(), []);
  async function load() {
    if (trace) {
      setTrace(undefined);
      return;
    }
    if (pending.current) return;
    const c = new AbortController(),
      epoch = currentEpoch();
    pending.current = c;
    setBusy(true);
    try {
      const t = await api<Trace>(base + '/' + encodeURIComponent(row.id) + '/replay', session, {
        signal: c.signal,
        force: true,
      });
      if (c.signal.aborted || !isCurrentScope(epoch)) return;
      if (
        t.id !== row.id ||
        t.book_id !== row.book_id ||
        t.period !== row.period ||
        t.version !== row.version
      )
        throw Error();
      setTrace(t);
    } catch {
      if (!c.signal.aborted && isCurrentScope(epoch)) unavailable();
    } finally {
      pending.current = null;
      if (!c.signal.aborted && isCurrentScope(epoch)) setBusy(false);
    }
  }
  return (
    <>
      <button
        type="button"
        className="text-button"
        aria-expanded={!!trace}
        disabled={busy}
        onClick={() => void load()}
      >
        {trace ? '返回调查结果' : '查看证据与回放'}
      </button>
      {trace && (
        <div className="ki-trace">
          <strong>运行时快照 · {reasons[trace.reason] || states[trace.state] || '待核对'}</strong>
          <p>
            历史记录仅供追溯。运行 {trace.id} · 策略 {trace.policy}
          </p>
          <p>
            读取 {trace.steps.length} 次 · 耗时 {trace.active_ms} 毫秒 · 模型请求记录{' '}
            {trace.attempts.length} 条
          </p>
          {trace.attempts.length === 0 && <p>模型费用 ¥0.00</p>}
          {trace.attempts.map((a) => (
            <p key={a.seq}>
              {a.period} 第 {a.seq} 次 · 输入 {a.input_tokens ?? '待核'} / 输出{' '}
              {a.output_tokens ?? '待核'} ·
              {['uncertain', 'sent', 'reserved'].includes(a.state)
                ? '待核预留'
                : a.state === 'released'
                  ? '已释放'
                  : '记账费用'}{' '}
              ¥{(a.amount / 1000000).toFixed(6)}
            </p>
          ))}
          {trace.steps.map((s) => (
            <details key={s.seq}>
              <summary>
                第 {s.seq} 步 · {steps[s.tool]} v{s.version} · {s.duration_ms} 毫秒
              </summary>
              {trace.references
                .filter((r) => r.seq === s.seq)
                .map((r) => (
                  <p key={r.version + r.object_id}>
                    {r.object_id && (
                      <>
                        来源 {r.object_id}
                        <br />
                      </>
                    )}
                    证据版本 {r.version}
                    <br />
                    字段 {r.fields.join('、') || '无可核实字段'}
                  </p>
                ))}
            </details>
          ))}
        </div>
      )}
    </>
  );
}

export function KernelHistory(props: HistoryProps) {
  return (
    <HistoryPage
      key={JSON.stringify([
        props.session.scope_key,
        props.session.user_id,
        props.company,
        props.bookId,
      ])}
      {...props}
    />
  );
}
type HistoryProps = {
  session: Session;
  company: string;
  revision: number;
  retryRun?: (parent: string, goal: string) => void;
  bookId?: string;
  readOnly?: boolean;
};
function HistoryPage({ session, company, revision, bookId, readOnly, retryRun }: HistoryProps) {
  const [offset, setOffset] = useState(0);
  const [more, setMore] = useState(false);
  const [rows, setRows] = useState<Summary[]>([]);
  const [id, select] = useState('');
  useEffect(() => {
    const c = new AbortController(),
      epoch = currentEpoch();
    const q = new URLSearchParams();
    if (bookId) q.set('book_id', bookId);
    if (company) q.set('company_id', company);
    if (offset) q.set('offset', String(offset));
    const target = q.size ? base + '?' + q : base;
    void api<{ items: Summary[]; more?: boolean }>(target, session, {
      signal: c.signal,
      force: true,
    })
      .then((data) => {
        if (!c.signal.aborted && isCurrentScope(epoch)) {
          setRows(data.items);
          setMore(!!data.more);
        }
      })
      .catch(() => {
        if (!c.signal.aborted) setRows([]);
      });
    return () => c.abort();
  }, [session, revision, bookId, company, offset]);
  const shown = rows.filter(
    (r) => (!company || company === r.company_id) && (!bookId || bookId === r.book_id),
  );
  const current = shown.find((r) => r.id === id);
  function flip(page: number) {
    select('');
    setRows([]);
    setOffset(page);
    setMore(false);
  }
  if (!shown.length && !offset && !more) return null;
  return (
    <section className="ki-card" aria-label="最近的交付调查">
      <label>
        最近的交付调查{' '}
        <select value={current?.id || ''} onChange={(e) => select(e.target.value)}>
          <option value="">选择调查记录</option>
          {shown.map((r) => (
            <option key={r.id} value={r.id}>
              {r.goal === 'settlement'
                ? '结算'
                : r.goal === 'tplus_receipt'
                  ? 'T+ 回执'
                  : r.goal === 'tplus_report'
                    ? '双轨报告'
                    : '交付'}{' '}
              · {r.company_name} · {r.book_name} · {r.period} ·{' '}
              {new Date(r.created_ms).toLocaleString('zh-CN')} · {states[r.state] || '状态待核实'}
            </option>
          ))}
        </select>
      </label>
      {(offset > 0 || more) && (
        <div className="ki-actions">
          <button
            type="button"
            className="text-button"
            aria-label="调查记录上一页"
            disabled={!offset}
            onClick={() => flip(offset - 20)}
          >
            上一页
          </button>
          <span>第 {offset / 20 + 1} 页</span>
          <button
            type="button"
            className="text-button"
            aria-label="调查记录下一页"
            disabled={!more}
            onClick={() => flip(offset + 20)}
          >
            下一页
          </button>
        </div>
      )}
      {current && (
        <RunDetail
          key={current.id}
          session={session}
          id={current.id}
          company={current.company_id}
          readOnly={readOnly}
          fromHistory
          restart={
            retryRun ? () => retryRun(current.id, current.goal || 'delivery_blocker') : undefined
          }
          bookId={current.book_id}
          period={current.period}
        />
      )}
    </section>
  );
}
