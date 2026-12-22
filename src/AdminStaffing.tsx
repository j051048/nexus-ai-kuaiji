import { lazy, Suspense, useEffect, useState } from 'react';
import { useLocation } from 'react-router-dom';
import type { Session } from './types';
import { api, errorMessage } from './api';
import { checkPeriod } from './AdminBookScope';
import './admin-staffing.css';

const AdminOperations = lazy(() => import('./AdminOperations'));

const roles = { B: '核算会计', C: '税务会计', D: '出纳', E: '财务主管', A: '档案管理' };
type Position = keyof typeof roles;
type StaffingAction = {
  kind: string;
  ref: string;
  label: string;
  candidates: Pick<Member, 'user_id' | 'name' | 'until'>[];
  reason: string;
  next: string;
};
type Member = {
  user_id: string;
  name: string;
  role: string | null;
  temporary: boolean;
  until: string | null;
};
type Unit = {
  company_id: string;
  company_name: string;
  can_start: boolean;
  trial_verified: boolean;
  blocker: string;
};
type StaffingRow = Unit & {
  book_id: string;
  book_name: string;
  reason: string;
  voucher_review_gap?: boolean;
  missing: Position[];
  payment_gap: boolean;
  manager_dependent: boolean;
  independent: boolean;
  conflicts: string[];
  positions: Record<Position, Member[]>;
  actions?: StaffingAction[];
};
type Result = { period: string; absent: string | null; rows: StaffingRow[]; units: Unit[] };
const order = Object.keys(roles) as Position[];
const labels: Record<string, string> = { editor: '编辑', reviewer: '复核', viewer: '查看' };
const expiry = (until: string) =>
  new Date(until).toLocaleString('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    timeZoneName: 'short',
  });

function ActionChecks({
  rows,
  open,
}: {
  rows: StaffingRow[];
  open: (unit: Unit, book: string) => void;
}) {
  const [limit, setLimit] = useState(10);
  const [onlyBlocked, setOnlyBlocked] = useState(false);
  const items = rows.flatMap((row) => (row.actions ?? []).map((action) => ({ row, action })));
  const blocked = items.filter(({ action }) => !action.candidates.length);
  const visible = onlyBlocked
    ? blocked
    : [...blocked, ...items.filter(({ action }) => action.candidates.length)];
  return (
    <section className="staff-actions" aria-label="逐单办理资格">
      <div className="staff-line">
        <h3>逐单办理资格</h3>
        <span>待办 {items.length} 笔</span>
        <label>
          <input
            type="checkbox"
            checked={onlyBlocked}
            onChange={(e) => setOnlyBlocked(e.target.checked)}
          />
          只看停办（{blocked.length}）
        </label>
      </div>
      <p>
        检查银行交接、单据和凭证复核、税务回执核验、T+
        领取。人员变动后请重新检查，实际办理时再次核对权限和业务状态。
      </p>
      {rows.some((row) => !row.actions) ? (
        <p role="alert">部分账套未返回逐单检查结果，请重新检查。</p>
      ) : !visible.length ? (
        <p>{onlyBlocked ? '当前没有停办事项。' : '当前范围没有待检查事项。'}</p>
      ) : (
        <ul>
          {visible.slice(0, limit).map(({ row, action }) => (
            <li key={JSON.stringify([row.book_id, action.kind, action.ref])}>
              <div>
                <strong>{action.label}</strong> · {row.company_name} / {row.book_name}
                <small title={action.ref}>编号 {action.ref.slice(0, 12)}</small>
              </div>
              {action.candidates.length ? (
                <div>
                  可接手人员　
                  {action.candidates
                    .map((p) => p.name + (p.until ? '（临时复核至 ' + expiry(p.until) + '）' : ''))
                    .join('、')}
                </div>
              ) : (
                <>
                  <div>
                    <strong>停办</strong> · {action.reason}。{action.next}。
                  </div>
                  <button
                    className="button secondary small"
                    type="button"
                    onClick={() => open(row, row.book_id)}
                  >
                    核对账套分工
                  </button>
                </>
              )}
            </li>
          ))}
        </ul>
      )}
      {visible.length > limit && (
        <button
          type="button"
          className="button secondary small"
          onClick={() => setLimit(limit + 10)}
        >
          再看 10 笔
        </button>
      )}
    </section>
  );
}

export function AdminStaffing({
  session,
  overview = false,
  revision,
  onNavigate,
}: {
  session: Session;
  overview?: boolean;
  revision: number;
  onNavigate: (path: string) => void;
}) {
  const location = useLocation();
  const [period, setPeriod] = useState(() =>
    checkPeriod(new URLSearchParams(location.search).get('period')),
  );
  const [query, setQuery] = useState('');
  const [member, setMember] = useState('');
  const [absent, setAbsent] = useState('');
  const [reload, setReload] = useState(0);
  const key = JSON.stringify([session.scope_key, period, revision, reload, absent, overview]);
  const [snapshot, setSnapshot] = useState<{ key: string; error?: string; result?: Result }>();
  const [roster, setRoster] = useState<Pick<Member, 'name' | 'user_id'>[]>([]);
  const current = snapshot?.key === key ? snapshot : undefined;
  const result = current?.result;
  useEffect(() => {
    if (!period || checkPeriod(period) !== period) return;
    const controller = new AbortController();
    const params = new URLSearchParams({ period });
    if (absent) params.set('absent', absent);
    if (!overview) params.set('actions', 'true');
    void api<Result>('/admin/staffing?' + params, session, { signal: controller.signal })
      .then((data) => {
        if (controller.signal.aborted) return;
        if (data.period !== period || (data.absent ?? '') !== absent)
          throw new Error('分工范围已变化，请重新检查。');
        const people = new Map<string, Pick<Member, 'name' | 'user_id'>>();
        for (const row of data.rows) {
          for (const k of order)
            for (const item of row.positions[k]) people.set(item.user_id, item);
          for (const action of row.actions ?? [])
            for (const item of action.candidates) people.set(item.user_id, item);
        }
        if (!absent) setRoster([...people.values()]);
        setSnapshot({ key, result: data });
      })
      .catch((error) => {
        if (!controller.signal.aborted) {
          setSnapshot({ key, error: errorMessage(error) });
          setRoster([]);
        }
      });
    return () => controller.abort();
  }, [key, period, session, absent, overview]);
  useEffect(() => {
    if (overview || !result) return;
    const deadlines = result.rows.flatMap((row) => [
      ...row.positions.E.map((person) => person.until),
      ...(row.actions ?? []).flatMap((a) => a.candidates.map((person) => person.until)),
    ]);
    let soonest = Infinity;
    for (const until of deadlines) if (until) soonest = Math.min(soonest, Date.parse(until));
    if (!Number.isFinite(soonest)) return;
    const timer = window.setTimeout(
      () => setReload((value) => value + 1),
      Math.min(2_000_000_000, Math.max(1000, soonest - Date.now() + 100)),
    );
    return () => window.clearTimeout(timer);
  }, [overview, result]);
  const rows =
    result?.rows.filter(
      (row) =>
        (row.company_name + row.book_name).includes(query.trim()) &&
        (!member ||
          order.some((k) => row.positions[k].some((p) => p.user_id === member)) ||
          row.actions?.some((a) => a.candidates.some((p) => p.user_id === member))),
    ) ?? [];
  const empty =
    result?.units.filter(
      (u) =>
        !member &&
        u.company_name.includes(query.trim()) &&
        !result.rows.some((b) => b.company_id === u.company_id),
    ) ?? [];
  const missing =
    result?.rows.filter(
      (r) =>
        r.payment_gap ||
        r.missing.length ||
        r.manager_dependent ||
        r.conflicts.length ||
        !r.independent,
    ).length ?? 0;
  const [showPending, setShowPending] = useState(false);
  const pending = result?.units.filter((u) => !u.can_start || !u.trial_verified) ?? [];
  const first =
    result?.units.find((u) => !u.can_start) ?? result?.units.find((u) => !u.trial_verified);
  const open = (unit: Unit, book?: string) => {
    const params = new URLSearchParams({ tab: book ? 'books' : 'overview', period });
    if (book) params.set('book_id', book);
    onNavigate('/admin/organizations/' + encodeURIComponent(unit.company_id) + '?' + params);
  };
  const title = overview ? '本月开通检查' : '各单位岗位分工';
  const options = roster.map((p) => (
    <option value={p.user_id} key={p.user_id}>
      {p.name}
    </option>
  ));
  return (
    <section className="admin-staff" aria-label={title}>
      <div className="staff-line">
        <h2>{title}</h2>
        <label>
          检查期间
          <input
            type="month"
            aria-label="检查期间"
            value={period}
            min="2000-01"
            max="2099-12"
            onChange={(e) => {
              setPeriod(e.target.value);
              setMember('');
              setAbsent('');
              setRoster([]);
            }}
          />
        </label>
        <button
          type="button"
          className="button secondary small"
          onClick={() => setReload((r) => r + 1)}
        >
          重新检查
        </button>
        {overview && (
          <button
            type="button"
            className="button primary small"
            disabled={!result}
            onClick={() => onNavigate('/admin/members?period=' + period)}
          >
            查看岗位分工
          </button>
        )}
      </div>
      {!period || checkPeriod(period) !== period ? (
        <p role="alert">请选择有效月份。</p>
      ) : current?.error ? (
        <p role="alert">{current.error}</p>
      ) : !result ? (
        <p role="status">正在核对本月账套和有效分工…</p>
      ) : overview ? (
        <>
          <div className="staff-summary">
            <span>
              服务中 <b>{result.units.length}</b> 家
            </span>
            <span>
              可开工 <b>{result.units.filter((u) => u.can_start).length}</b> 家
            </span>
            <span>
              有试单记录 <b>{result.units.filter((u) => u.trial_verified).length}</b> 家
            </span>
            <span>
              五岗需核对 <b>{missing}</b> 套
            </span>
          </div>
          <section aria-label="管理首页快捷办理" className="admin-shortcuts">
            <button
              type="button"
              onClick={() => setShowPending(!showPending)}
              aria-expanded={showPending}
            >
              待处理单位 {pending.length} 家
            </button>
            <button type="button" onClick={() => onNavigate('/admin/companies?status=active')}>
              单位开通
            </button>
            <button type="button" onClick={() => onNavigate('/admin/roles')}>
              权限查询
            </button>
            <Suspense fallback={<span>读取系统运行情况…</span>}>
              <AdminOperations
                key={key}
                summaryPeriod={period}
                session={session}
                onNavigate={onNavigate}
              />
            </Suspense>
          </section>
          {showPending &&
            (pending.length ? (
              pending.map((u) => (
                <div className="staff-next" key={u.company_id}>
                  <span>
                    {u.company_name} · {u.blocker || '待验证试单'}
                  </span>
                  <button type="button" className="button secondary small" onClick={() => open(u)}>
                    查看开通条件
                  </button>
                </div>
              ))
            ) : (
              <p>本月暂无待处理单位。</p>
            ))}
          {!showPending && first && (
            <div className="staff-next">
              <span>
                {first.company_name} · {first.blocker || '待验证试单'}
              </span>
              <button type="button" className="button secondary small" onClick={() => open(first)}>
                查看开通条件
              </button>
            </div>
          )}
        </>
      ) : (
        <>
          <div className="staff-line">
            <label>
              筛选单位
              <input
                type="search"
                placeholder="单位或账套名称"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
              />
            </label>
            <label>
              分管人员
              <select value={member} onChange={(e) => setMember(e.target.value)}>
                <option value="">全部人员</option>
                {options}
              </select>
            </label>
            <label>
              请假人员
              <select
                value={absent}
                onChange={(e) => {
                  setAbsent(e.target.value);
                  setMember('');
                }}
              >
                <option value="">不试算</option>
                {options}
              </select>
            </label>
          </div>
          {absent ? (
            <p role="status">请假试算 · 仅查看缺岗影响，未变更授权。复核替补须另行审批。</p>
          ) : (
            <p>
              按当前有效权限检查。五岗须能由不同人员承担，管理权限不抵缺岗。导出仍需财务主管独立复核并授权。
            </p>
          )}
          {!!rows.length && <ActionChecks key={key} rows={rows} open={open} />}
          {rows.length + empty.length === 0 ? (
            <p>未找到符合条件的单位。</p>
          ) : (
            <div className="staff-scroll" tabIndex={0} role="region" aria-label="按账套查看分工">
              <table>
                <thead>
                  <tr>
                    <th>单位 / 账套</th>
                    {order.map((k) => (
                      <th key={k}>{roles[k]}</th>
                    ))}
                    <th>分工检查</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((row) => (
                    <tr key={row.book_id}>
                      <th scope="row">
                        {row.company_name}
                        {row.company_name !== row.book_name && <small>{row.book_name}</small>}
                      </th>
                      {order.map((k) => (
                        <td key={k} data-label={roles[k]}>
                          {row.positions[k].length ? (
                            row.positions[k].map((p) => (
                              <div key={p.user_id}>
                                {p.name}
                                <small>
                                  {p.temporary
                                    ? '临时复核至 ' + (p.until ? expiry(p.until) : '待核对')
                                    : '账套' + (labels[p.role ?? ''] ?? '授权')}
                                </small>
                              </div>
                            ))
                          ) : (
                            <span className="staff-gap">缺岗</span>
                          )}
                        </td>
                      ))}
                      <td data-label="分工检查">
                        {row.conflicts.length > 0 && (
                          <small className="staff-gap">{row.conflicts.join('、')} 职责冲突</small>
                        )}
                        <div>
                          {row.reason ||
                            (row.missing.length
                              ? '待安排 ' + row.missing.length + ' 岗'
                              : row.payment_gap
                                ? '缺少独立付款审批授权'
                                : row.independent
                                  ? row.actions?.some((a) => !a.candidates.length)
                                    ? '五岗已配齐，仍有事项停办'
                                    : '五岗已配齐'
                                  : '需核对复核政策')}
                        </div>
                        {row.manager_dependent && <small>依赖管理员</small>}
                        <button
                          className="button secondary small"
                          type="button"
                          onClick={() => open(row, row.book_id)}
                        >
                          {row.voucher_review_gap ? '配置单据凭证复核岗' : '检查分工'}
                        </button>
                      </td>
                    </tr>
                  ))}
                  {empty.map((unit) => (
                    <tr key={unit.company_id}>
                      <th scope="row">{unit.company_name}</th>
                      <td colSpan={6} data-label="开通检查">
                        本月未开账{' '}
                        <button
                          className="button secondary small"
                          type="button"
                          onClick={() => open(unit)}
                        >
                          查看开通条件
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
      {absent && !result && (
        <button type="button" className="button secondary small" onClick={() => setAbsent('')}>
          退出试算
        </button>
      )}
    </section>
  );
}
