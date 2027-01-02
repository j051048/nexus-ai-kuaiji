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
type MovementData = NonNullable<Basis['change']>;
type Metric = 'revenue' | 'expense' | 'profit' | 'cash';
type Movements = Record<Metric, MovementData>;
type Pair = [number, number];
type Management = {
  period: string;
  through: string;
  previous: Movements | null;
  year: Movements | null;
  weekly: { start: string; amounts: Pick<Amounts, 'profit_cents' | 'revenue_cents'> | null };
  ledgers: {
    name: string;
    company_id: string;
    book_id: string;
    cash_plan: {
      weeks: Pair[];
      past: Pair;
      today: Pair;
      later: Pair;
      unknown: Pair;
      past_receivable: number[];
      items: number;
    };
    budget: {
      limit_cents: number | null;
      registered_cents: number | null;
      codes: number;
      over: number | null;
      unverified: number;
    };
    fleet: null | {
      vehicles: number;
      gross_cents: number;
      due_cents: number;
      profit_cents: number | null;
      attention: number;
    };
  }[];
};
type Snapshot = {
  analysis?: Management;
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
  } else valid(!('units' in s) && !('analysis' in s));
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
  if (s.analysis) checkAnalysis(s, s.analysis, ids);
  return s;
}

function checkAnalysis(s: Snapshot, a: Management, ids: Set<string>) {
  valid(a.period === s.period && !!s.through && a.through === s.through);
  const expectedStart =
    s.period + '-' + String(Math.max(1, Number(s.through.slice(-2)) - 6)).padStart(2, '0');
  valid(a.weekly.start === expectedStart);
  if (a.weekly.amounts) {
    const w = a.weekly.amounts;
    valid(
      s.posted &&
        Number.isSafeInteger(w.revenue_cents) &&
        Number.isSafeInteger(w.profit_cents) &&
        Number.isSafeInteger(w.revenue_cents - w.profit_cents),
    );
    if (expectedStart.endsWith('-01'))
      valid(w.revenue_cents === s.posted.revenue_cents && w.profit_cents === s.posted.profit_cents);
  }
  for (const basis of ['previous', 'year'] as const) {
    const data = a[basis],
      known = s[basis].change;
    if (!data) {
      valid(!known);
      continue;
    }
    valid(
      s.posted &&
        known &&
        known.base_cents === data.revenue.base_cents &&
        known.delta_cents === data.revenue.delta_cents,
    );
    const amounts = {
      revenue: s.posted.revenue_cents,
      cash: s.posted.cash_cents,
      expense: s.posted.revenue_cents - s.posted.profit_cents,
      profit: s.posted.profit_cents,
    };
    for (const key of Object.keys(amounts) as Metric[]) {
      const c = data[key];
      valid(
        c.top.length === Math.min(3, ids.size) &&
          new Set(c.top.map((t) => t.company_id)).size === c.top.length,
      );
      valid(c.top.every((t) => ids.has(t.company_id ?? '')));
      const parts = [...c.top.map((t) => t.cents), c.other_cents];
      valid([...parts, c.base_cents, c.delta_cents, amounts[key]].every(Number.isSafeInteger));
      sameSum(parts, c.delta_cents);
      sameSum([c.base_cents, c.delta_cents], amounts[key]);
    }
    sameSum([data.profit.delta_cents, data.expense.delta_cents], data.revenue.delta_cents);
  }
  const seen = new Set<string>();
  for (const l of a.ledgers) {
    valid(ids.has(l.company_id) && l.book_id && !seen.has(l.book_id));
    seen.add(l.book_id);
    const p = l.cash_plan,
      b = l.budget,
      t = l.fleet;
    valid(p.weeks.length === 13 && p.past_receivable.length === 4);
    for (const pair of [...p.weeks, p.today, p.past, p.unknown, p.later]) {
      valid(pair.length === 2);
      for (const n of pair) count(n, Number.MAX_SAFE_INTEGER);
    }
    for (const n of [...p.past_receivable, p.items, b.codes, b.unverified])
      count(n, Number.MAX_SAFE_INTEGER);
    sameSum(p.past_receivable, p.past[0]);
    if (b.limit_cents === null) valid(b.registered_cents === null && b.over === null);
    else
      valid(
        !b.unverified &&
          b.codes > 0 &&
          Number.isSafeInteger(b.limit_cents) &&
          b.limit_cents > 0 &&
          Number.isSafeInteger(b.registered_cents) &&
          Number.isSafeInteger(b.over) &&
          b.over! <= b.codes,
      );
    if (t) {
      count(t.vehicles, Number.MAX_SAFE_INTEGER);
      count(t.attention, t.vehicles);
      valid(
        Number.isSafeInteger(t.gross_cents) &&
          Number.isSafeInteger(t.due_cents) &&
          (t.attention ? t.profit_cents === null : Number.isSafeInteger(t.profit_cents)),
      );
    }
  }
  valid(seen.size <= s.books);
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
  canTrace?: (company: string, report: Unit['reports'][number], metric?: Metric) => boolean;
  onReport?: (book: string, metric?: Metric) => void;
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
  const [expanded, toggle] = useState(false);
  const analyze = expanded && detail;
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
        (analyze ? '&analysis=true' : '') +
        (day ? '&through=' + day : '');
      return checkedSnapshot(
        await api<unknown>(url, session, { signal, force: true }),
        period,
        detail,
        day,
      );
    },
    JSON.stringify([session.scope_key, period, day, detail, analyze]),
  );
  if (!s || loading || error || (day && day !== s.through))
    return (
      <p role="status">
        {error ? '快报暂不可用，请检查权限或刷新。' : '正在核对账面数与正式数…'}
        {analyze && error && (
          <button type="button" onClick={() => toggle(false)}>
            返回快报
          </button>
        )}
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
      {detail && s.through && (
        <div className="gs-tools">
          <button
            type="button"
            className="button secondary small"
            aria-expanded={analyze}
            onClick={() => toggle(!expanded)}
          >
            {analyze ? '收起变动与资金安排' : '查看变动与资金安排'}
          </button>
          {analyze &&
            (s.analysis && s.analysis.period === period && s.analysis.through === s.through ? (
              <ManagementPanel
                key={s.through}
                page={s}
                data={s.analysis}
                canTrace={canTrace}
                onReport={onReport}
              />
            ) : (
              <p role="alert">取数范围已变化，暂不生成汇报。</p>
            ))}
        </div>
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

const labels = { revenue: '收入', expense: '费用', profit: '利润', cash: '资金余额' } as const;
function flows(amounts: Pick<Amounts, 'revenue_cents' | 'profit_cents'> | null) {
  if (!amounts) return '取数未齐，暂不合计。';
  return (
    '收入 ' +
    money(amounts.revenue_cents) +
    ' 元，费用 ' +
    money(amounts.revenue_cents - amounts.profit_cents) +
    ' 元，利润 ' +
    money(amounts.profit_cents) +
    ' 元。'
  );
}
function ManagementPanel({
  page,
  data,
  canTrace,
  onReport,
}: { page: Snapshot; data: Management } & Pick<Props, 'canTrace' | 'onReport'>) {
  const [week, setWeek] = useState(false),
    [year, setYear] = useState(false);
  const comparison = year ? data.year : data.previous;
  const names = new Map(page.units?.map((u) => [u.company_id, u.name]));
  const lines = [
    (week ? '周报' : '月报') +
      '草稿 · 待核对 · ' +
      (week ? data.weekly.start : data.period + '-01') +
      ' 至 ' +
      data.through,
    '按已记账凭证汇总，未作集团抵销。' + flows(week ? data.weekly.amounts : page.posted),
    '期末资金余额 ' + (page.posted ? money(page.posted.cash_cents) + ' 元。' : '待核对。'),
    ...(week
      ? ['仅列本月截至日向前最多七天的发生额。']
      : [
          data.previous
            ? '利润环比变化 ' + delta(data.previous.profit.delta_cents) + ' 元。'
            : '上期不可比。',
        ]),
    '当前已锁账 ' + page.locked_books + ' / ' + page.books + ' 套。独立复核和正式报表另行核对。',
  ];
  const dateAt = (n: number) =>
    new Date(Date.parse(data.through + 'T00:00:00Z') + n * 86400000).toISOString().slice(5, 10);
  return (
    <section className="gs-analysis" aria-label="经营分析与汇报草稿">
      <div className="gs-controls">
        <h3>账面变动 · 元</h3>
        {['环比', '同比'].map((s, i) => (
          <button type="button" key={s} aria-pressed={year === !!i} onClick={() => setYear(!!i)}>
            {s}
          </button>
        ))}
      </div>
      {comparison && page.posted ? (
        <div className="gs-table">
          <table>
            <thead>
              <tr>
                <th>项目</th>
                <th>基期</th>
                <th>本期</th>
                <th>变动</th>
                <th>主要变动单位及金额</th>
              </tr>
            </thead>
            <tbody>
              {(Object.keys(labels) as Metric[]).map((k) => {
                const m = comparison[k];
                return (
                  <tr key={k}>
                    <th>{labels[k]}</th>
                    <td>{money(m.base_cents)}</td>
                    <td>{money(m.base_cents + m.delta_cents)}</td>
                    <td>{delta(m.delta_cents)}</td>
                    <td>
                      {m.top.map((t) => (
                        <span key={t.company_id}>
                          {names.get(t.company_id!)} {delta(t.cents)}
                          {page.units
                            ?.find((u) => u.company_id === t.company_id)
                            ?.reports.filter((r) => canTrace?.(t.company_id!, r, k))
                            .map((r) => (
                              <button
                                key={r.book_id}
                                type="button"
                                className="gb-link"
                                onClick={() => onReport?.(r.book_id, k)}
                              >
                                核对{labels[k]}凭证 · 第 {r.version} 版
                              </button>
                            ))}
                          　
                        </span>
                      ))}
                      {m.other_cents !== 0 && '其他 ' + delta(m.other_cents)}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      ) : (
        <p>单位、长期账套或制度口径不齐，暂不可比。未出数不按零计。</p>
      )}
      <p>变动按金额绝对值列前三项，不推断原因。正式数可从下方报表版本核对。</p>
      <div className="gs-controls">
        {['月报草稿', '周报草稿'].map((s, i) => (
          <button key={s} type="button" aria-pressed={week === !!i} onClick={() => setWeek(!!i)}>
            {s}
          </button>
        ))}
      </div>
      <textarea aria-label="汇报内容" readOnly rows={5} value={lines.join('\n')} />
      <h3>13 周资金到期安排</h3>
      <p>
        按当前有权查明细的账套逐套列示。应收应付按合同到期日分周，不等于银行实际收支。无日期和逾期款不顺延。
      </p>
      {!data.ledgers.length && <p>当前没有可查明细的正式账套。</p>}
      {data.ledgers.map((l) => {
        const plan = l.cash_plan,
          b = l.budget,
          t = l.fleet;
        const row = (label: string, p: Pair) => (
          <tr key={label}>
            <th>{label}</th>
            <td>{money(p[0])}</td>
            <td>{money(p[1])}</td>
            <td>{delta(p[0] - p[1])}</td>
          </tr>
        );
        return (
          <details key={l.book_id}>
            <summary>
              {names.get(l.company_id)} · {l.name}　未结 {plan.items} 项
            </summary>
            <p>
              逾期应收（元）　
              {['1–30', '31–60', '61–90', '超过 90'].map((s, i) => (
                <span key={s}>
                  {s} 天 {money(plan.past_receivable[i])}　
                </span>
              ))}
            </p>
            {plan.items > 0 && (
              <div className="gs-table">
                <table>
                  <thead>
                    <tr>
                      <th>到期日</th>
                      <th>应收</th>
                      <th>应付</th>
                      <th>净额</th>
                    </tr>
                  </thead>
                  <tbody>
                    {row('已逾期', plan.past)}
                    {row('截至日当天', plan.today)}
                    {plan.weeks.map((p, i) =>
                      row(
                        '第 ' + (i + 1) + ' 周　' + dateAt(i * 7 + 1) + ' 至 ' + dateAt(i * 7 + 7),
                        p,
                      ),
                    )}
                    {row('以后到期', plan.later)}
                    {row('未填到期日', plan.unknown)}
                  </tbody>
                </table>
              </div>
            )}
            <p>
              付款预算对照　
              {b.limit_cents == null
                ? '资料未齐，待核对 ' + b.unverified + ' 笔'
                : '登记 ' +
                  money(b.registered_cents!) +
                  ' / 参考限额 ' +
                  money(b.limit_cents) +
                  ' 元，超额 ' +
                  b.over +
                  ' 项'}
              。按同一预算编码归集，非集团预算执行率。
            </p>
            <p>
              单车经营　
              {t
                ? t.vehicles +
                  ' 辆，收入 ' +
                  money(t.gross_cents) +
                  ' 元，欠费 ' +
                  money(t.due_cents) +
                  ' 元，经营盈亏 ' +
                  (t.profit_cents === null
                    ? '待核实 ' + t.attention + ' 辆'
                    : money(t.profit_cents) + ' 元')
                : '暂无已确认的车队原表'}
            </p>
          </details>
        );
      })}
    </section>
  );
}
