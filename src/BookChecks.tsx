import { useEffect, useRef, useState } from 'react';
import { api, errorMessage } from './api';
import { InspectionStart } from './agent-runtime/InspectionStart';
import type { Session } from './types';
import type { PoolBook } from './PoolItemLink';
import { poolTimeText } from './pool-types';
import './draft-paths.css';

type Check = {
  code: string;
  label: string;
  owner_role: string;
  next_action: string;
  checked: number;
  count: number | null;
  summary_only?: boolean;
  resolved: number;
  pool_ids: string[];
  observations?: { id: string | null; text: string }[];
  unexamined: string | null;
};
export function CheckStatus({
  count,
  checked,
  summary_only,
}: Pick<Check, 'count' | 'checked' | 'summary_only'>) {
  const text = summary_only
    ? count == null
      ? '未检查'
      : '待核对 ' + count + ' 项'
    : count
      ? '待核对 ' + count
      : checked
        ? '已查 ' + checked
        : '未检查';
  return <span data-alert={(count ?? 0) > 0}>{text}</span>;
}

const scheduling = {
  not_registered: '尚未登记，复查后定时检查',
  scheduled: '已登记定时检查',
  pending: '等待后台检查',
  attention: '后台暂停，请核对权限后复查',
};
const receiptLabels = {
  missing: '应到未到',
  zero: '已确认无发生',
  review: '已收待核',
  failed: '导入或核对失败',
  accepted: '已验收',
  not_applicable: '已确认不适用',
  returned: '已退回补件',
  waiting: '未到截止日',
};
type Receipts = {
  checked_on: string;
  resolved: number;
  until: string;
  due_soon: number;
  remaining: number;
  open_at_end: number | null;
  in_month: number;
  items: {
    id: string;
    source: string;
    due_on: string;
    mode: string | null;
    last_received: string | null;
    state: keyof typeof receiptLabels;
    overdue: boolean;
    version: number;
  }[];
};
export function ReceiptSummary({ report: r }: { report: Receipts }) {
  return (
    <details>
      <summary>
        资料到齐情况 · {r.checked_on} · 待核对 {r.remaining} 项
      </summary>
      <p>
        截至 {r.until} 应办 {r.due_soon} 项 · 已验收 {r.resolved} 项（本月办结且未重开 {r.in_month}{' '}
        项） · 月底未验收 {r.open_at_end ?? '尚未到期'}
      </p>
      {r.items.map((item) => (
        <p key={item.id}>
          <strong>
            {item.source} · {receiptLabels[item.state]}
          </strong>
          {item.state === 'review' && item.mode === 'no_activity' ? '（已报无发生，待验收）' : ''}
          {item.overdue ? ' · 已逾期' : ''} · 截止 {item.due_on} · 上次收到{' '}
          {item.last_received ? poolTimeText(item.last_received) : '暂无记录'} · 第 {item.version}{' '}
          版
        </p>
      ))}
    </details>
  );
}

type Inspection = {
  receipts?: Receipts;
  book_id: string;
  period: string;
  checked_at: string;
  last_background_at: string | null;
  next_background_at?: string | null;
  background_state: keyof typeof scheduling;
  checks: Check[];
};
export function BookChecks({
  book,
  session,
  revision,
  refreshList,
  open,
  canEdit,
}: {
  book: PoolBook;
  session: Session;
  revision: number;
  refreshList: () => void;
  open: (id: string) => void;
  canEdit: boolean;
}) {
  const [data, setData] = useState<Inspection | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);
  const [retry, setRetry] = useState(0);
  const post = useRef<AbortController | null>(null);
  const reportRead = useRef<AbortController | null>(null);
  const endpoint = '/exception-pool/inspections?book_id=' + encodeURIComponent(book.id);
  useEffect(() => {
    const controller = new AbortController();
    reportRead.current = controller;
    setError('');
    api<Inspection>(endpoint, session, { signal: controller.signal, force: true })
      .then((r) => {
        if (controller.signal.aborted) return;
        if (r.book_id !== book.id || r.period !== book.period)
          throw Error('账套或期间变化，请重新核查');
        setData(r);
      })
      .catch((e) => {
        if (!controller.signal.aborted) {
          setError(errorMessage(e));
          setData(null);
          setDone(false);
        }
      });
    return () => controller.abort();
  }, [endpoint, book.id, book.period, session, revision, retry]);
  useEffect(() => () => post.current?.abort(), [session, book.id]);
  async function inspect() {
    if (busy) return;
    // 复查成功直接使用本次报告，不能让较早启动的读取覆盖新结果。
    reportRead.current?.abort();
    const controller = new AbortController();
    post.current = controller;
    setBusy(true);
    setDone(false);
    setError('');
    try {
      const r = await api<Inspection>(endpoint, session, {
        method: 'POST',
        signal: controller.signal,
      });
      if (controller.signal.aborted) return;
      if (r.book_id !== book.id || r.period !== book.period)
        throw Error('账套或期间变化，请重新核查');
      setData(r);
      setDone(true);
      refreshList();
    } catch (e) {
      if (!controller.signal.aborted) {
        setError(errorMessage(e));
        setData(null);
      }
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  }
  return (
    <section className="book-checks" aria-label="账套巡检">
      <header>
        <div>
          <h3>账套巡检</h3>
          <span role="status">
            {busy
              ? '正在复查'
              : done
                ? '复查完成'
                : data
                  ? scheduling[data.background_state]
                  : error
                    ? '未能检查'
                    : '正在核对'}
          </span>
          {data?.last_background_at && (
            <small>上次后台检查 {poolTimeText(data.last_background_at)}</small>
          )}
          {data?.next_background_at && (
            <small>计划下次检查 {poolTimeText(data.next_background_at)}</small>
          )}
        </div>
        {canEdit ? (
          <button className="dw-button" disabled={busy} onClick={() => void inspect()}>
            立即复查
          </button>
        ) : (
          <button className="dw-button" onClick={() => setRetry((n) => n + 1)}>
            刷新检查结果
          </button>
        )}
      </header>
      {error && (
        <p className="dw-form-error" role="alert">
          {error}
        </p>
      )}
      {data?.receipts && canEdit && <ReceiptSummary report={data.receipts} />}
      {data && (
        <ul>
          {data.checks.map((check) => (
            <li key={check.code} data-inspection={check.code}>
              <strong>{check.label}</strong>
              <CheckStatus {...check} />
              <span>
                {check.owner_role} · {check.next_action}
                {check.observations?.map(({ text, id }) => (
                  <small key={text}>
                    {id && check.pool_ids.includes(id) ? (
                      <button type="button" className="check-origin" onClick={() => open(id)}>
                        查看{text}
                      </button>
                    ) : (
                      text
                    )}
                  </small>
                ))}
                {check.unexamined && <small>{check.unexamined}</small>}
                {check.resolved > 0 && <small>已有处理记录 {check.resolved} 项</small>}
              </span>
              <div className="check-links">
                {!check.observations && check.pool_ids.length > 0 && (
                  <button
                    type="button"
                    className="dw-button"
                    onClick={() => open(check.pool_ids[0])}
                  >
                    查看{check.label}
                  </button>
                )}
                {!check.observations && check.pool_ids.length > 1 && (
                  <label>
                    其他事项{' '}
                    <select
                      aria-label={check.label + '其他事项'}
                      value=""
                      onChange={(e) => {
                        if (e.target.value) open(e.target.value);
                      }}
                    >
                      <option value="">选择</option>
                      {check.pool_ids.slice(1).map((id, i) => (
                        <option key={id} value={id}>
                          第 {i + 2} 项
                        </option>
                      ))}
                    </select>
                  </label>
                )}
                {!check.summary_only && (check.count ?? 0) > check.pool_ids.length && (
                  <small>{canEdit ? '复查后登记待办' : '请经办人复查登记'}</small>
                )}
              </div>
              {canEdit &&
                !check.summary_only &&
                ['materials', 'close'].includes(check.code) &&
                check.pool_ids.length > 0 &&
                data.book_id === book.id &&
                data.period === book.period && (
                  <InspectionStart
                    key={JSON.stringify([
                      session.scope_key,
                      book.id,
                      data.checked_at,
                      check.pool_ids,
                    ])}
                    session={session}
                    book={book}
                    ids={check.pool_ids}
                  />
                )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
