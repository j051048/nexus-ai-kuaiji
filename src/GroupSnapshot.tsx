import { useState } from 'react';
import { api } from './api';
import type { Session } from './types';
import { useScopedQuery } from './useScopedQuery';
import './group-briefing.css';
import './group-snapshot.css';

type Amounts = { cash_cents: number; revenue_cents: number; profit_cents: number };
type Unit = {
  company_id: string;
  name: string;
  books: number;
  locked: number;
  posted: Amounts | null;
  official: Amounts | null;
  reports: {
    book_id: string;
    report_id: string;
    version: number;
    revision: number;
    amounts: Amounts;
  }[];
};
type Basis = {
  through: string | null;
  change: null | {
    delta_cents: number;
    base_cents: number;
    other_cents: number;
    top: { company_id?: string; cents: number }[];
  };
};
type Snapshot = {
  period: string;
  through: string | null;
  generated_on: string;
  books: number;
  companies: number;
  locked_books: number;
  locked_companies: number;
  covered_companies: number;
  posted_companies: number;
  official_companies: number;
  posted: Amounts | null;
  official: Amounts | null;
  work_companies: number;
  measured_books: number;
  pending: number | null;
  checked: number | null;
  budget: null;
  previous: Basis;
  year: Basis;
  units?: Unit[];
};
const fields = ['cash_cents', 'revenue_cents', 'profit_cents'] as const;
function valid(condition: unknown): asserts condition {
  if (!condition) throw new Error('快报范围或金额不一致，请刷新核对。');
}
function count(n: number, max: number) {
  valid(Number.isSafeInteger(n) && n >= 0 && n <= max);
}
function amounts(a: Amounts | null) {
  valid(a === null || fields.every((k) => Number.isSafeInteger(a?.[k])));
}
function sameSum(list: number[], total: number) {
  valid(list.reduce((sum, n) => sum + BigInt(n), 0n) === BigInt(total));
}
function comparisonDay(value: string | null, offset: number) {
  if (!value) return null;
  const [y, m, day] = value.split('-').map(Number);
  const last = new Date(Date.UTC(y, m - offset, 0));
  if (day !== new Date(Date.UTC(y, m, 0)).getUTCDate())
    last.setUTCDate(Math.min(day, last.getUTCDate()));
  return last.toISOString().slice(0, 10);
}
export function checkedSnapshot(input: unknown, period: string, detail: boolean, through = '') {
  const s = input as Snapshot;
  valid(
    s?.period === period &&
      (s.through === null || s.through.startsWith(period + '-')) &&
      (!through || s.through === through),
  );
  valid(
    s.through === null
      ? period > s.generated_on.slice(0, 7)
      : s.through <= s.generated_on && comparisonDay(s.through, 0) === s.through,
  );
  valid(
    s.previous.through === comparisonDay(s.through, 1) &&
      s.year.through === comparisonDay(s.through, 12),
  );
  count(s.companies, Number.MAX_SAFE_INTEGER);
  count(s.books, Number.MAX_SAFE_INTEGER);
  count(s.covered_companies, Math.min(s.companies, s.books));
  count(s.locked_books, s.books);
  count(s.measured_books, s.books);
  count(s.locked_companies, s.covered_companies);
  count(s.work_companies, Math.min(s.covered_companies, s.measured_books));
  valid(Boolean(s.work_companies) === Boolean(s.measured_books));
  count(s.posted_companies, s.covered_companies);
  count(s.official_companies, Math.min(s.locked_companies, s.posted_companies));
  if (s.checked === null) valid(s.pending === null);
  else {
    count(s.checked, Number.MAX_SAFE_INTEGER);
    valid(s.pending !== null);
    count(s.pending, s.checked);
  }
  const units = s.units ?? [];
  const ids = new Set(units.map((u) => u.company_id));
  if (detail) {
    valid(Array.isArray(s.units) && units.length === s.companies && ids.size === s.companies);
    sameSum(
      units.map((u) => u.books),
      s.books,
    );
    sameSum(
      units.map((u) => u.locked),
      s.locked_books,
    );
    valid(units.filter((u) => u.books > 0).length === s.covered_companies);
    valid(units.filter((u) => u.books > 0 && u.locked === u.books).length === s.locked_companies);
    for (const unit of units) {
      amounts(unit.posted);
      amounts(unit.official);
      count(unit.books, s.books);
      count(unit.locked, unit.books);
      valid(new Set(unit.reports.map((r) => r.book_id)).size === unit.reports.length);
      for (const r of unit.reports) amounts(r.amounts);
      if (unit.official)
        for (const k of fields)
          sameSum(
            unit.reports.map((r) => r.amounts[k]),
            unit.official[k],
          );
      if (unit.official) valid(unit.locked === unit.books && unit.reports.length === unit.books);
    }
  } else valid(!('units' in s));
  for (const key of ['posted', 'official'] as const) {
    const amount = s[key];
    amounts(amount);
    if (detail)
      valid(
        units.filter((u) => u[key]).length ===
          s[key === 'posted' ? 'posted_companies' : 'official_companies'],
      );
    if (!amount) continue;
    valid(
      s.through &&
        s.companies > 0 &&
        s.companies === s[key === 'posted' ? 'posted_companies' : 'official_companies'],
    );
    if (detail)
      for (const k of fields)
        sameSum(
          units.map((u) => u[key]![k]),
          amount[k],
        );
  }
  for (const { change: c } of [s.previous, s.year]) {
    if (!c) continue;
    valid(s.posted && c.top.length === Math.min(3, s.companies));
    if (detail) valid(new Set(c.top.map((t) => t.company_id)).size === c.top.length);
    for (const item of c.top)
      valid(detail ? ids.has(item.company_id ?? '') : !('company_id' in item));
    const contributions = [...c.top.map((t) => t.cents), c.other_cents];
    valid([...contributions, c.delta_cents, c.base_cents].every(Number.isSafeInteger));
    sameSum(contributions, c.delta_cents);
    sameSum([c.base_cents, c.delta_cents], s.posted.revenue_cents);
  }
  return s;
}

function money(cents?: number) {
  if (cents === undefined) return '—';
  const abs = BigInt(Math.abs(cents));
  return (
    (cents < 0 ? '−' : '') +
    (abs / 100n).toLocaleString('zh-CN') +
    '.' +
    String(abs % 100n).padStart(2, '0')
  );
}
function delta(n: number) {
  return (n > 0 ? '+' : '') + money(n);
}

function Movement({ page, basis, title }: { page: Snapshot; basis: Basis; title: string }) {
  const c = basis.change;
  const names = new Map(page.units?.map((u) => [u.company_id, u.name]));
  const max = Math.max(1, ...(c?.top ?? []).map((t) => Math.abs(t.cents)));
  return (
    <div className="gs-compare">
      <h3>
        账面收入{title} <strong>{c ? delta(c.delta_cents) : '不可比'}</strong>
      </h3>
      {c ? (
        <>
          <p>
            基期截至 {basis.through} · {money(c.base_cents)} 元
          </p>
          <ol>
            {c.top.map((t, i) => (
              <li key={i}>
                <span>{t.company_id ? names.get(t.company_id) : '单位 ' + (i + 1)}</span>
                <span className="gs-track">
                  <i
                    className={t.cents < 0 ? 'negative' : ''}
                    style={{ width: (Math.abs(t.cents) / max) * 100 + '%' }}
                  />
                </span>
                <b>{delta(t.cents)}</b>
              </li>
            ))}
          </ol>
          <div className="gs-rest">
            其他单位净额 <b>{delta(c.other_cents)}</b>
          </div>
        </>
      ) : (
        <p>缺少同期完整数据，或单位、账套、会计准则不一致。</p>
      )}
    </div>
  );
}

function Totals({ s }: { s: Snapshot }) {
  const covered = (n: number) => n + ' / ' + s.companies + ' 家';
  return (
    <>
      <dl className="gs-counters">
        <div>
          <dt>账面资金余额</dt>
          <dd>{money(s.posted?.cash_cents)}</dd>
          <small>
            {s.through ?? '期间未到'} · {covered(s.posted_companies)}
          </small>
        </div>
        <div>
          <dt>结账进度</dt>
          <dd>
            {s.locked_books} / {s.books} 套
          </dd>
          <small>全部锁期 {covered(s.locked_companies)}</small>
        </div>
        <div>
          <dt>待处理差异</dt>
          <dd className={s.pending ? 'gb-warning' : ''}>{s.checked ? s.pending + ' 组' : '—'}</dd>
          <small>
            {s.checked === null
              ? '无可核查范围'
              : s.checked
                ? '往来 ' + s.checked + ' 组 · ' + covered(s.covered_companies)
                : '暂无可核对的往来'}
          </small>
        </div>
        <div>
          <dt>工时覆盖</dt>
          <dd>{covered(s.work_companies)}</dd>
          <small>
            有记录 {s.measured_books} / {s.books} 套
          </small>
        </div>
      </dl>
      <div className="gs-grid">
        <div className="gs-head">
          <span>取数依据</span>
          <span>资金余额</span>
          <span>本月收入</span>
          <span>本月利润</span>
        </div>
        {(['posted', 'official'] as const).map((key) => (
          <div key={key}>
            <span>
              {key === 'posted' ? '已记账凭证' : '已发布并经 T+ 核对'}
              <small>{covered(key === 'posted' ? s.posted_companies : s.official_companies)}</small>
            </span>
            {fields.map((k) => (
              <strong key={k}>{money(s[key]?.[k])}</strong>
            ))}
          </div>
        ))}
      </div>
      <p>
        资金为库存现金及银行存款账面余额。正式数须全月锁期、独立复核发布、回执与六表核对有效。缺数或准则不同不合计，未抵销内部往来。
      </p>
    </>
  );
}
type Props = {
  period: string;
  session: Session;
  slide?: number;
  through?: string;
  onDay?: (value: string) => void;
  canTrace?: (company: string, report: Unit['reports'][number]) => boolean;
  onReport?: (book: string) => void;
};
export default function GroupSnapshot({
  period,
  session,
  slide,
  through,
  onDay,
  onReport,
  canTrace,
}: Props) {
  const detail = slide === undefined;
  const [chosen, choose] = useState('');
  const day = through ?? chosen;
  const setDay = onDay ?? choose;
  const {
    data: s,
    error,
    loading,
  } = useScopedQuery(
    async (signal) => {
      const url =
        '/firm/observability/group-snapshot?period=' +
        encodeURIComponent(period) +
        (detail ? '&detail=true' : '') +
        (day ? '&through=' + day : '');
      return checkedSnapshot(
        await api<unknown>(url, session, { signal, force: true }),
        period,
        detail,
        day,
      );
    },
    JSON.stringify([session.scope_key, period, day, detail]),
  );
  if (!s || loading || error || (day && day !== s.through))
    return (
      <p role="status">
        {error ? '快报暂不可用，请检查权限或刷新。' : '正在核对账面数与正式数…'}
        {day && detail && (
          <button type="button" onClick={() => setDay('')}>
            恢复默认日期
          </button>
        )}
      </p>
    );
  return (
    <section className="group-snapshot" aria-label="财务快报">
      <header>
        <h3>{slide === 1 ? '收入变动分析' : '财务快报'}</h3>
        <span>
          统计日 {s.generated_on} · 授权 {s.companies} 家 · 单位 元
        </span>
        {detail ? (
          <label>
            凭证日期截至{' '}
            <input
              type="date"
              min={period + '-01'}
              max={
                s.generated_on.slice(0, 7) === period
                  ? s.generated_on
                  : period +
                    '-' +
                    new Date(Number(period.slice(0, 4)), Number(period.slice(5)), 0).getDate()
              }
              disabled={!s.through}
              value={s.through ?? ''}
              onChange={(e) => {
                if (e.target.validity.valid) setDay(e.target.value);
              }}
            />
          </label>
        ) : (
          <span>账面截至 {s.through ?? '期间未到'}</span>
        )}
      </header>
      {slide !== 1 && <Totals s={s} />}
      {slide !== 0 && (
        <>
          <div className="gs-moves">
            <Movement page={s} basis={s.previous} title="环比" />
            <Movement page={s} basis={s.year} title="同比" />
          </div>
          <p>
            相同账套范围内，按单位变动绝对值列前三项，其余列净额。预算不可比，尚无同口径收入预算。
          </p>
        </>
      )}
      {detail && (
        <details>
          <summary>核对各单位取数与报表版本</summary>
          {s.units?.map((u) => (
            <div className="gs-unit" key={u.company_id}>
              <b>{u.name}</b>
              <span>
                {u.books ? '已锁期 ' + u.locked + ' / ' + u.books + ' 套' : '未开正式账套'}
              </span>
              <span>账面资金 {money(u.posted?.cash_cents)}</span>
              <span>{u.official ? '正式资金 ' + money(u.official.cash_cents) : '正式数未齐'}</span>
              {u.reports.map((r) =>
                !canTrace?.(u.company_id, r) ? (
                  <span key={r.report_id}>报表第 {r.version} 版 · 请刷新核对依据</span>
                ) : (
                  <button
                    type="button"
                    key={r.report_id}
                    className="gb-link"
                    onClick={() => onReport?.(r.book_id)}
                  >
                    报表第 {r.version} 版 · 六表核对第 {r.revision} 版
                  </button>
                ),
              )}
            </div>
          ))}
        </details>
      )}
    </section>
  );
}
