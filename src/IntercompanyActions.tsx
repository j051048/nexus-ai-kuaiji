import { parseFormalVoucher, formatFormalCents } from './formal-books-types';
import { useScopedQuery } from './useScopedQuery';
import { useState } from 'react';
import { api, errorMessage } from './api';
import type { Session } from './types';
import { parseYuanToCents, formatCents } from './money';

type Company = { company_id: string; name?: string; company_name?: string };
type Pair = { company_id: string; counterparty_company_id: string };
type Decision = { id: string; status: 'approved' | 'pending'; own: boolean };
type Entry = {
  book_id?: string;
  voucher_id?: string;
  fingerprint?: string;
  company_id: string;
  voucher_no: string;
  amount_cents: number;
};
type Check = Pair & {
  kind_label: string;
  reference: string;
  status: string;
  label: string;
  match_id: string | null;
  left_cents: number | null;
  right_cents: number | null;
  difference_cents: number | null;
  other_months: string[];
  entries: Entry[];
  adjacent_entries?: (Entry & { period: string })[];
  decision?: Decision;
};
export type CheckSheet = {
  included_companies: Company[];
  period: string;
  reconciliation?: Check[];
  stale_eliminations?: (Pair & Decision)[];
  party_links?: (Pair & { party_code: string; party_key: string })[];
};
type Trial = {
  source_company_id: string;
  period: string;
  weight_total: number;
  total: string;
  total_cents: number;
  tail_cents: number;
  basis: string;
  items: {
    company_id: string;
    weight: number;
    rank: number;
    remainder: number;
    extra_cents: number;
    amount: string;
  }[];
};
const money = (n: number | null) => (n === null ? '待查' : formatCents(BigInt(n)) + ' 元');
const nameOf = (c: Company) => c.name || c.company_name || '已授权单位';
const options = (companies: Company[]) =>
  companies.map((c) => (
    <option key={c.company_id} value={c.company_id}>
      {nameOf(c)}
    </option>
  ));

type Portion = {
  company_id: string;
  weight: number;
  amount: string;
  decision: 'retained' | 'pending' | 'agreed' | 'disputed';
  note?: string;
  can_answer: boolean;
};
type ExpenseSheet = {
  envelope_id: string;
  period: string;
  source_company_id: string;
  book: string;
  rows: number;
  reference: string;
  fingerprint: string;
  total_cents: number;
  unconfirmed_cents: number;
  state: 'ready' | 'pending' | 'disputed' | 'agreed';
  items: Portion[];
  can_send: boolean;
  history: { fingerprint: string; items: Portion[] }[];
};
const stageLabels = {
  ready: '待发起',
  pending: '待确认',
  disputed: '有差异',
  agreed: '已确认',
  retained: '总部自留',
};

function Agreements({
  session,
  source,
  period,
  names,
  trial,
  lock,
}: {
  session: Session;
  source: string;
  period: string;
  names: Map<string, string>;
  trial: Trial | null;
  lock: (busy: boolean) => void;
}) {
  const [id, choose] = useState('');
  const [busy, wait] = useState(false);
  const [error, fail] = useState('');
  const [notes, note] = useState<Record<string, string>>({});
  const [tip, tell] = useState('');
  const query = useScopedQuery(
    async (signal) => {
      const reply = await api<{ items: ExpenseSheet[] }>(
        '/consolidation/expense-shares?' +
          new URLSearchParams({ period, source_company_id: source }),
        session,
        { force: true, signal },
      );
      if (
        reply.items.some(
          (r) =>
            r.period !== period ||
            r.source_company_id !== source ||
            r.items.some((i) => !names.has(i.company_id)),
        )
      )
        throw Error('涉及单位超出本次选择，请重新核对范围。');
      return reply.items;
    },
    JSON.stringify([session.scope_key, period, source]),
  );
  const sheet = query.data?.find((x) => x.envelope_id === id);
  const matches =
    trial &&
    trial.period === period &&
    trial.source_company_id === source &&
    sheet?.total_cents === trial.total_cents &&
    trial.items.some((i) => i.company_id !== source);
  async function save(target?: string, agree?: boolean) {
    if (busy || !sheet || (!target && !matches)) return;
    const common = { period, source_company_id: source, envelope_id: sheet.envelope_id };
    wait(true);
    lock(true);
    fail('');
    tell('');
    try {
      const res = await api<ExpenseSheet>(
        '/consolidation/expense-shares' + (target ? '/answer' : ''),
        session,
        {
          method: 'POST',
          body: target
            ? {
                ...common,
                target,
                agree,
                note: notes[target].trim(),
                fingerprint: sheet.fingerprint,
              }
            : {
                ...common,
                previous: sheet.fingerprint,
                amount_cents: trial!.total_cents,
                items: trial!.items.map(({ company_id, weight }) => ({ company_id, weight })),
              },
        },
      );
      if (
        res.envelope_id !== sheet.envelope_id ||
        res.period !== period ||
        res.source_company_id !== source
      )
        throw Error('分摊单已变化，请刷新。');
      tell('分摊单' + stageLabels[res.state] + '，未写入凭证或抵销。');
      note({});
    } catch (e) {
      fail(errorMessage(e));
    } finally {
      query.reload();
      wait(false);
      lock(false);
    }
  }
  return (
    <section
      className="ic-approval"
      aria-label="跨单位分摊确认"
      onChange={(event) => event.stopPropagation()}
    >
      <p>选择已独立确认的总部费用原表。分摊单仅供双方核对，凭证和合并抵销仍需单独办理。</p>
      <label>
        费用原表
        <select
          value={id}
          disabled={busy || query.loading}
          onChange={(event) => {
            choose(event.target.value);
            note({});
            fail('');
            tell('');
          }}
        >
          <option value="">请选择费用批次</option>
          {query.data?.map((x) => (
            <option key={x.envelope_id} value={x.envelope_id}>
              {x.book} · {x.reference} · {money(x.total_cents)} · {stageLabels[x.state]}
            </option>
          ))}
        </select>
      </label>
      <button
        type="button"
        className="rw-btn"
        disabled={busy || query.loading}
        onClick={query.reload}
      >
        刷新分摊单
      </button>
      {query.data?.length === 0 && (
        <p>暂无可用批次，请先在资料导入中登记管理费用并由另一人确认。</p>
      )}
      {query.loading && <p>正在核对分摊状态…</p>}
      {sheet && (
        <>
          <p>
            {stageLabels[sheet.state]} · {sheet.rows} 行 · 原表合计 {money(sheet.total_cents)} ·
            待确认 {money(sheet.unconfirmed_cents)}
          </p>
          {sheet.items.map((r) => (
            <div key={r.company_id} className="ic-checks-line">
              <strong>
                {names.get(r.company_id)} · 权重 {r.weight}
              </strong>
              <span>
                {r.amount} 元 · {stageLabels[r.decision]}
              </span>
              {r.can_answer ? (
                <div>
                  <input
                    aria-label={'核对说明：' + names.get(r.company_id)}
                    value={notes[r.company_id] ?? ''}
                    maxLength={150}
                    disabled={busy}
                    placeholder="核对依据或差异原因"
                    onChange={(event) => note({ ...notes, [r.company_id]: event.target.value })}
                  />
                  {[true, false].map((ok) => (
                    <button
                      type="button"
                      className="rw-btn"
                      disabled={busy || (notes[r.company_id] ?? '').trim().length < 3}
                      key={String(ok)}
                      onClick={() => void save(r.company_id, ok)}
                    >
                      {ok ? '确认本单位金额' : '退回并记录差异'}
                    </button>
                  ))}
                </div>
              ) : (
                <span>{r.note ?? (r.decision === 'pending' ? '由双方授权的另一人核对' : '')}</span>
              )}
            </div>
          ))}
          {sheet.history.map((version) => (
            <details key={version.fingerprint}>
              <summary>查看上次分摊差异 · {version.fingerprint.slice(0, 8)}</summary>
              {version.items.map((r) => (
                <p key={r.company_id}>
                  {names.get(r.company_id)} · 权重 {r.weight} · {r.amount} 元 ·{' '}
                  {stageLabels[r.decision]} {r.note}
                </p>
              ))}
            </details>
          ))}
          {sheet.can_send && !matches && (
            <p>请按原表合计填写金额，并为其他单位设置权重后重新试算。</p>
          )}
        </>
      )}
      <button
        type="button"
        className="rw-btn"
        disabled={!sheet?.can_send || !matches || busy}
        onClick={() => void save()}
      >
        {sheet?.state === 'disputed' ? '按新试算重新发起' : '发起分摊确认'}
      </button>
      {tip && <p>{tip}</p>}
      {(error || query.error) && <p role="alert">{error || query.error}</p>}
    </section>
  );
}

function ExpenseTrial({
  session,
  companies,
  period,
}: {
  session: Session;
  companies: Company[];
  period: string;
}) {
  const [source, setSource] = useState('');
  const [expanded, expand] = useState(false);
  const [amount, setAmount] = useState('');
  const [weights, setWeights] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<Trial | null>(null);
  const [error, setError] = useState('');
  const cents = parseYuanToCents(amount);
  const chosen = companies.filter((c) => weights[c.company_id]);
  const valid =
    source &&
    cents &&
    cents > 0n &&
    chosen.length > 0 &&
    chosen.every((c) => /^[1-9][0-9]{0,8}$/.test(weights[c.company_id] ?? ''));
  const names = new Map(companies.map((c) => [c.company_id, nameOf(c)]));
  async function submit() {
    if (!valid || busy) return;
    const items = chosen.map((c) => ({
      company_id: c.company_id,
      weight: Number(weights[c.company_id]),
    }));
    setBusy(true);
    setError('');
    setResult(null);
    try {
      const data = await api<Trial>('/consolidation/allocation-preview', session, {
        method: 'POST',
        body: { period, source_company_id: source, amount_cents: Number(cents), items },
      });
      if (
        data.period !== period ||
        data.source_company_id !== source ||
        data.total_cents !== Number(cents) ||
        data.items.length !== items.length ||
        data.items.some(
          (r) => !items.some((i) => i.company_id === r.company_id && i.weight === r.weight),
        )
      ) {
        throw new Error('试算范围已变化，请重新选择。');
      }
      setResult(data);
    } catch (failure) {
      setError(errorMessage(failure));
    } finally {
      setBusy(false);
    }
  }
  return (
    <form
      className="ic-trial"
      aria-label="总部费用分摊试算"
      onSubmit={(e) => {
        e.preventDefault();
        void submit();
      }}
      onChange={() => {
        setResult(null);
        setError('');
      }}
    >
      <h3>总部费用分摊试算</h3>
      <p>填写本月费用和分摊权重。留空的单位不参与，试算不生成凭证。</p>
      <fieldset disabled={busy} className="ic-inputs">
        <label>
          费用所属单位
          <select value={source} onChange={(e) => setSource(e.target.value)}>
            <option value="">请选择单位</option>
            {options(companies)}
          </select>
        </label>
        <label>
          待分摊金额（元）
          <input
            inputMode="decimal"
            value={amount}
            placeholder="0.00"
            onChange={(e) => setAmount(e.target.value)}
          />
        </label>
        {companies.map((c) => (
          <label key={c.company_id}>
            {nameOf(c)}
            <input
              aria-label={'分摊权重：' + nameOf(c)}
              placeholder="权重（正整数）"
              inputMode="numeric"
              maxLength={9}
              value={weights[c.company_id] ?? ''}
              onChange={(e) => setWeights({ ...weights, [c.company_id]: e.target.value })}
            />
          </label>
        ))}
      </fieldset>
      {amount && !cents && <p className="ic-checks-note">金额须大于零，最多两位小数。</p>}
      <button type="submit" className="button primary" disabled={!valid || busy}>
        {busy ? '试算中…' : '试算分摊'}
      </button>
      {error && <p role="alert">{error}</p>}
      {result && (
        <div role="status" className="ic-result">
          <strong>
            分摊合计 {result.total} 元 · 尾差 {result.tail_cents} 分
          </strong>
          <p>{result.basis}</p>
          {result.items.map((r) => (
            <div className="ic-checks-line" key={r.company_id}>
              <span>{names.get(r.company_id)}</span>
              <span>
                权重 {r.weight}/{result.weight_total} · 余数 {r.remainder}（第 {r.rank} 位）
              </span>
              <strong>
                {r.amount} 元{r.extra_cents === 1 ? '（含尾差 1 分）' : ''}
              </strong>
            </div>
          ))}
        </div>
      )}
      <button
        className="rw-btn"
        type="button"
        disabled={!source || busy}
        aria-expanded={expanded}
        onClick={() => expand(!expanded)}
      >
        {expanded ? '收起分摊单' : '核对分摊单'}
      </button>
      {source && expanded && (
        <Agreements
          key={JSON.stringify([session.scope_key, period, source])}
          session={session}
          source={source}
          period={period}
          names={names}
          trial={result}
          lock={setBusy}
        />
      )}
    </form>
  );
}

const instructions: Record<string, string> = {
  difference: '核对双方原单金额及拆分收付，差额未清不能抵销。',
  wrong_period: '核对双方入账日期，先查相邻月份。',
  multiple: '核对每笔收付和原始单号，不能按合计认定一致。',
  one_sided: '请对方核实缺失的往来凭证。',
  policy: '请双方核定期间和会计准则。',
  refund: '核对退款、冲销和原凭证。',
  missing: '请补充双方共同业务编号。',
};

function PairVoucher({
  session,
  period,
  entry,
}: {
  session: Session;
  period: string;
  entry: Entry;
}) {
  const { data, error } = useScopedQuery(
    async (signal) => {
      if (!entry.book_id || !entry.voucher_id || !entry.fingerprint)
        throw Error('缺少双方凭证依据');
      const raw = await api<unknown>(
        `/posting/vouchers/${encodeURIComponent(entry.voucher_id)}`,
        session,
        { signal, force: true },
      );
      const parsed = parseFormalVoucher(
        raw,
        { firmId: session.firm_id, companyId: entry.company_id, bookId: entry.book_id, period },
        entry.voucher_id,
      );
      if (
        (raw as { voucher: { content_fingerprint?: string } }).voucher.content_fingerprint !==
          entry.fingerprint ||
        parsed.voucher.voucher_date.slice(0, 7) !== period
      )
        throw Error('双方核对依据已变化，请刷新后查看。');
      return parsed;
    },
    JSON.stringify([session.scope_key, period, entry]),
  );
  if (!data) return <p role={error ? 'alert' : 'status'}>{error || '正在核对原凭证…'}</p>;
  return (
    <div>
      <p>{data.voucher.description}</p>
      {data.lines.map((l) => (
        <p key={l.line_no}>
          {l.code_snapshot} {l.name_snapshot} · 借 {formatFormalCents(l.debit_cents)} / 贷{' '}
          {formatFormalCents(l.credit_cents)}
        </p>
      ))}
    </div>
  );
}

function EntryPreview({
  entry,
  session,
  period,
}: {
  entry: Entry;
  session: Session;
  period: string;
}) {
  const [open, setOpen] = useState(false);
  if (!entry.voucher_id || !entry.book_id || !entry.fingerprint) return null;
  return (
    <details onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary>核对原凭证</summary>
      {open && <PairVoucher session={session} period={period} entry={entry} />}
    </details>
  );
}

export default function IntercompanyActions({
  session,
  sheet,
  refresh,
}: {
  session: Session;
  sheet: CheckSheet;
  refresh: (msg: string) => void;
}) {
  const { period, included_companies: companies } = sheet;
  const names = new Map(companies.map((c) => [c.company_id, nameOf(c)]));
  const [local, setLocal] = useState('');
  const [other, setOther] = useState('');
  const [code, setCode] = useState('');
  const [busy, setBusy] = useState(false);
  const [filter, setFilter] = useState('all');
  const [limit, setLimit] = useState(20);
  const [confirm, setConfirm] = useState('');
  const visible = (r: Pair) => names.has(r.company_id) && names.has(r.counterparty_company_id);
  const rows = (sheet.reconciliation ?? []).filter(visible);
  const filtered = rows.filter(
    (r) => filter === 'all' || (filter === 'issues' ? r.status !== 'exact' : r.status === 'exact'),
  );
  const stale = (sheet.stale_eliminations ?? []).filter(visible);
  async function send(path: string, body: unknown) {
    if (busy) return;
    setBusy(true);
    try {
      await api('/consolidation/' + path, session, { method: 'POST', body });
      refresh('已办理，已重新读取双方记录。');
    } catch (err) {
      refresh(errorMessage(err) + ' 请核对最新结果后再操作。');
    }
  }
  function decide(item: Decision, outdated = false) {
    if (item.status === 'approved')
      return <strong>{outdated ? '原核准已失效' : '已独立核准'}</strong>;
    if (item.own) return <span>等待其他有权人员{outdated ? '退回' : '复核'}</span>;
    const review = (approve: boolean) =>
      void send('eliminations/' + encodeURIComponent(item.id) + '/review', { approve });
    return (
      <div className="ic-checks-filters">
        {!outdated &&
          (confirm === item.id ? (
            <>
              <button
                className="button primary"
                disabled={busy}
                type="button"
                onClick={() => review(true)}
              >
                确认核准抵销
              </button>
              <button className="button secondary" type="button" onClick={() => setConfirm('')}>
                取消
              </button>
            </>
          ) : (
            <button
              className="button primary"
              type="button"
              disabled={busy}
              onClick={() => setConfirm(item.id)}
            >
              核准抵销
            </button>
          ))}
        <button
          className="button secondary"
          type="button"
          disabled={busy}
          onClick={() => review(false)}
        >
          退回草稿
        </button>
      </div>
    );
  }
  return (
    <section className="ic-checks" aria-label="内部往来逐笔办理">
      <h3>按业务编号核对</h3>
      <p>
        本月 {rows.length} 组，待核查 {rows.filter((r) => r.status !== 'exact').length}{' '}
        组。汇总金额相等仍需逐笔核对。仅独立核准后计入管理试算，不改各单位账簿。
      </p>
      <details className="ic-map">
        <summary>如何核对 · 设置往来单位</summary>
        <p>
          双方分别关联往来档案，制单时在“往来方稳定
          ID”填入本方的档案标识，在往来分录的“原件或依据引用”填写相同的编号（如
          往来:IC-003）。仅核对已记账的应收与应付、收入与成本。缺单会检查相邻月份。
        </p>
        <form
          className="ic-inputs"
          onSubmit={(e) => {
            e.preventDefault();
            if (local && other && other !== local && code.trim())
              void send('map-counterparty', {
                company_id: local,
                counterparty_company_id: other,
                code: code.trim(),
              });
          }}
        >
          <label>
            本方单位
            <select
              value={local}
              onChange={(e) => {
                setLocal(e.target.value);
                setOther('');
                setCode('');
              }}
            >
              <option value="">请选择本方</option>
              {options(companies)}
            </select>
          </label>
          <label>
            往来档案编码
            <input value={code} maxLength={64} onChange={(e) => setCode(e.target.value)} />
          </label>
          <label>
            对应集团单位
            <select value={other} onChange={(e) => setOther(e.target.value)}>
              <option value="">请选择对方</option>
              {options(companies.filter((c) => c.company_id !== local))}
            </select>
          </label>
          <button
            className="button secondary"
            type="submit"
            disabled={busy || !local || !code.trim() || !other || other === local}
          >
            确认关联
          </button>
        </form>
        {(sheet.party_links ?? []).filter(visible).map((item) => (
          <p key={item.party_key}>
            {names.get(item.company_id)} → {names.get(item.counterparty_company_id)} · 编码{' '}
            {item.party_code} · 档案标识 <code>{item.party_key}</code>
          </p>
        ))}
      </details>
      {stale.map((item) => (
        <div key={item.id} className="ic-checks-note">
          {names.get(item.company_id)} / {names.get(item.counterparty_company_id)} ·
          依据已变，未计入试算。{decide(item, true)}
        </div>
      ))}
      {rows.length > 0 && (
        <div className="ic-checks-filters">
          <label>
            显示{' '}
            <select
              value={filter}
              onChange={(e) => {
                setFilter(e.target.value);
                setLimit(20);
              }}
            >
              <option value="all">全部业务</option>
              <option value="issues">待核查</option>
              <option value="exact">双方对平</option>
            </select>
          </label>
        </div>
      )}
      {filtered.slice(0, limit).map((r, i) => (
        <div className="ic-checks-line" key={r.match_id ?? i}>
          <div>
            <strong>
              {r.reference || '编号待补'} · {r.kind_label}
            </strong>
            {names.get(r.company_id)} {money(r.left_cents)}
            <br />
            {names.get(r.counterparty_company_id)} {money(r.right_cents)}
          </div>
          <div>
            <strong className={r.status === 'exact' ? '' : 'ic-checks-note'}>{r.label}</strong>
            {r.difference_cents !== null && <>差额 {money(r.difference_cents)}</>}
            {r.other_months.length > 0 && <p>相邻月份 {r.other_months.join('、')} · 不计入本月</p>}
            {r.status !== 'exact' && <p>{instructions[r.status] || '请先核对双方往来依据。'}</p>}
            <details>
              <summary>查看凭证（{r.entries.length}）</summary>
              {r.entries
                .filter(
                  (e) =>
                    e.company_id === r.company_id || e.company_id === r.counterparty_company_id,
                )
                .map((e, n) => (
                  <div key={JSON.stringify([session.scope_key, period, e, n])}>
                    {names.get(e.company_id)} · {e.voucher_no} · {money(e.amount_cents)}
                    <EntryPreview session={session} period={period} entry={e} />
                  </div>
                ))}
            </details>
            {r.adjacent_entries
              ?.filter(
                (e) =>
                  (e.company_id === r.company_id || e.company_id === r.counterparty_company_id) &&
                  r.other_months.includes(e.period) &&
                  e.period !== period,
              )
              .map((e, n) => (
                <div key={JSON.stringify([session.scope_key, period, e, n])}>
                  {e.period} · {names.get(e.company_id)} · {e.voucher_no} · {money(e.amount_cents)}
                  <EntryPreview session={session} period={e.period} entry={e} />
                </div>
              ))}
          </div>
          <div>
            {r.decision ? (
              decide(r.decision)
            ) : r.match_id && r.status === 'exact' ? (
              <button
                className="button primary"
                type="button"
                disabled={busy}
                onClick={() =>
                  void send('matched-eliminations', {
                    period,
                    company_id: r.company_id,
                    counterparty_company_id: r.counterparty_company_id,
                    match_id: r.match_id,
                  })
                }
              >
                生成抵销草稿
              </button>
            ) : (
              <span>请核对双方原凭证</span>
            )}
          </div>
        </div>
      ))}
      {filtered.length > limit && (
        <button className="button secondary" type="button" onClick={() => setLimit(limit + 20)}>
          再看 20 组
        </button>
      )}
      <ExpenseTrial
        key={JSON.stringify([session.scope_key, period, companies.map((c) => c.company_id)])}
        companies={companies}
        period={period}
        session={session}
      />
    </section>
  );
}
