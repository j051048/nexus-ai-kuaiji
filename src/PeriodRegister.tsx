import { AssetCount, DepreciationTable, StockTotals, type CountRow } from './InventoryChecks';
import { useEffect, useRef, useState } from 'react';
import { useLocation } from 'react-router-dom';
import { financeSlotAlias } from './finance-items';
import { api, errorMessage } from './api';
import type { Session } from './types';
import { registerUnsavedGuard } from './unsaved-guard';
import { useScopedQuery } from './useScopedQuery';
import { money } from './writeoff-helpers';
import './period-register.css';

type Props = {
  session: Session;
  bookId: string;
  mode: 'asset' | 'stock';
  onBusy?: (busy: boolean) => void;
  onSaved?: () => void;
};
type Result = {
  digest: string;
  gap: number;
  turnover_differences?: Record<string, number>;
  continuity?: {
    prior_period: string;
    status: 'initial' | 'matched' | 'missing' | 'mismatch';
  };
  gl: number;
  total: number;
  errors: string[];
  summary?: {
    store: string;
    part: string;
    unit: string;
    opening: number;
    incoming: number;
    outgoing: number;
    closing: number;
    opening_qty: number;
    incoming_qty: number;
    outgoing_qty: number;
    closing_qty: number;
  }[];
  lines: {
    doc: string;
    kind: string;
    part: string;
    store: string;
    quantity: number;
    unit: string;
    cost: number;
    balance: number;
    vehicle: string;
    order: string;
    day: string;
    n: number;
    ref: string;
  }[];
};
const labels = {
  new: '购置验收',
  move: '车牌或部门变更',
  count: '实盘相符',
  loss: '盘亏停提',
  dispose: '处置停提',
};
const states = { approve: '已确认', reject: '已退回', submit: '待确认' };
type Entry = {
  id: string;
  asset_id: string | null;
  actor_id: string;
  revision: number;
  period: string;
  step: keyof typeof states;
  live_gap?: number;
  data: {
    action: keyof typeof labels;
    number: string;
    plate: string;
    department: string;
    evidence: string;
    count_reason?: string;
    acceptance: string;
    cost_account: string;
    card?: {
      cost: string;
      residual: string;
      name: string;
      life_months: number;
      start_period: string;
      expense_account_id: string;
      accum_account_id: string;
    };
    result: Result;
    file: { basis: string; account_id: string };
  };
};
export type RegisterView = {
  counts: CountRow[];
  stock_accounts: {
    account_id: string;
    revision: number;
    step: Entry['step'];
    gaps: Record<string, number> | null;
    eligible: boolean;
    issues: string[];
  }[];
  stock_issues: string[];
  company: string;
  book_id: string;
  period: string;
  accounts: {
    id: string;
    code: string;
    version: number;
    name: string;
    category: string;
    normal_balance: string;
  }[];
  can_edit: boolean;
  can_review: boolean;
  locked: boolean;
  versions: Entry[];
  stock: Entry | null;
  cards: {
    history: Entry[];
    latest: Entry;
    active?: Entry['data'];
    monthly: number;
    inactive?: boolean;
    retirement_voucher_id?: string | null;
  }[];
  totals: {
    cost: number;
    accum: number;
    net: number;
    original: number;
    depreciation: number;
    gl_cost: number;
    gl_accum: number;
    pending: { id: string; amount: number; status: string }[];
  }[];
};
const header = '企业,日期,顺序,单据行号,仓库,物料,单位,类型,数量,金额,车辆,工单,原单或批准单';
function Replay({ result: r }: { result: Result }) {
  return (
    <>
      <p>
        期末结存 <b>{money(r.total)}</b> 元　总账 {money(r.gl)} 元　差额{' '}
        <strong>{money(r.gap)}</strong> 元
      </p>
      <p>
        {r.continuity?.status === 'initial'
          ? '首次启用，请按仓库盘点依据核对账套期初。'
          : r.continuity?.status === 'matched'
            ? `已与 ${r.continuity.prior_period} 期末逐项核对仓库、物料、单位、数量和金额。`
            : r.continuity?.status === 'mismatch'
              ? '上月期末与本月期初不符，请核查原系统后重新导入。'
              : '上月结存未核，请检查上月仓库文件、签认和访问权限。'}
      </p>
      {r.turnover_differences && (
        <p>
          与总账差额（元）　
          {Object.entries(r.turnover_differences)
            .map(([k, v]) => k + ' ' + money(v))
            .join('　')}
        </p>
      )}
      {(!!r.gap || Object.values(r.turnover_differences ?? {}).some(Boolean)) && (
        <p role="alert">请核查原单和总账，期初、收入、发出和结存均相符后才能确认。不会自动配平。</p>
      )}
      {r.summary?.length ? (
        <details>
          <summary>收发存汇总 · {r.summary.length} 项</summary>
          <div className="pr-grid">
            <table>
              <thead>
                <tr>
                  <th>仓库 / 物料</th>
                  <th>期初</th>
                  <th>收入</th>
                  <th>发出</th>
                  <th>期末</th>
                </tr>
              </thead>
              <tbody>
                {r.summary.map((x) => (
                  <tr key={JSON.stringify([x.store, x.part])}>
                    <th>
                      {x.store} / {x.part}
                    </th>
                    {(['opening', 'incoming', 'outgoing', 'closing'] as const).map((k) => (
                      <td key={k}>
                        {
                          x[
                            (k + '_qty') as
                              'opening_qty' | 'incoming_qty' | 'outgoing_qty' | 'closing_qty'
                          ]
                        }
                        {x.unit} / {money(x[k])} 元
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      ) : null}
      {r.errors.map((e, i) => (
        <div role="alert" key={i}>
          {e}
        </div>
      ))}
      <div className="pr-grid">
        <table>
          <thead>
            <tr>
              {[
                '日期 / 单据行',
                '仓库 / 物料',
                '业务',
                '成本或结存',
                '余量',
                '余额',
                '车辆 / 工单 / 依据',
              ].map((t) => (
                <th key={t}>{t}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {r.lines.map((x) => (
              <tr key={x.doc}>
                <td>
                  {x.day} · {x.doc}
                </td>
                <td>
                  {x.store} · {x.part}
                </td>
                <td>
                  {x.kind} {x.n}
                  {x.unit}
                </td>
                <td>{money(x.cost)}</td>
                <td>{x.quantity}</td>
                <td>{money(x.balance)}</td>
                <td>{[x.vehicle, x.order, x.ref].filter(Boolean).join(' / ')}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}
export function initialAssetAction(target: string | null): keyof typeof labels {
  return target === 'asset-change' ? 'move' : target === 'asset-retire' ? 'dispose' : 'new';
}
export default function PeriodRegister(props: Props) {
  const location = useLocation();
  const item = financeSlotAlias(new URLSearchParams(location.search).get('item'));
  const direct =
    props.mode === 'stock'
      ? !!item && /^(5-|stock-)/.test(item)
      : !!item && /^(4-|asset-)/.test(item) && !['4-6', 'asset-depreciation'].includes(item);
  const [open, set] = useState(direct);
  const [everOpened, setEverOpened] = useState(direct);
  useEffect(() => {
    if (direct) {
      set(true);
      setEverOpened(true);
    }
  }, [item, direct]);
  return (
    <details
      open={open}
      className="period-register"
      onToggle={(e) => {
        const nextOpen = e.currentTarget.open;
        set(nextOpen);
        if (nextOpen) setEverOpened(true);
      }}
    >
      <summary>{props.mode === 'stock' ? '配件收发存核对' : '购置验收与资产变动'}</summary>
      {everOpened && (
        <div hidden={!open}>
          <Editor
            key={JSON.stringify([
              props.bookId,
              props.mode,
              props.session.scope_key,
              props.session.user_id,
            ])}
            {...props}
            item={item}
            open={open}
          />
        </div>
      )}
    </details>
  );
}
function Editor({
  session,
  bookId,
  mode,
  onBusy,
  onSaved,
  item,
  open,
}: Props & { item: string | null; open: boolean }) {
  const base = '/periodic/register/' + encodeURIComponent(bookId);
  const q = useScopedQuery(
    (signal) => api<RegisterView>(base, session, { signal }),
    session.scope_key + base,
  );
  const v = q.data?.book_id === bookId ? q.data : null;
  const [busy, setBusy] = useState(false),
    [message, notify] = useState(''),
    [error, fail] = useState('');
  const [action, pick] = useState<keyof typeof labels>(() => initialAssetAction(item)),
    [number, select] = useState('');
  const [csv, file] = useState(''),
    [invalid, bad] = useState(''),
    [preview, display] = useState<Result | null>(null);
  const active = useRef(false);
  const [fields, set] = useState<Record<string, string>>({});
  const dirty =
    busy ||
    Boolean(number.trim()) ||
    Boolean(csv.trim()) ||
    Object.values(fields).some((val) => val.trim());
  const dirtyRef = useRef(dirty);
  dirtyRef.current = dirty;
  const wasOpenRef = useRef(open);
  useEffect(() => {
    if (!wasOpenRef.current && open) q.reload();
    wasOpenRef.current = open;
  }, [open, q]);
  useEffect(() => {
    if (!dirty) return;
    const unregister = registerUnsavedGuard(
      `period-register:${mode}:${bookId}`,
      mode === 'stock' ? '配件收发存草稿' : '资产登记草稿',
    );
    const onBeforeUnload = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = '';
    };
    window.addEventListener('beforeunload', onBeforeUnload);
    return () => {
      unregister();
      window.removeEventListener('beforeunload', onBeforeUnload);
    };
  }, [dirty, mode, bookId]);
  const prevItemRef = useRef(item);
  useEffect(() => {
    if (prevItemRef.current === item) return;
    const nextAction = initialAssetAction(item);
    if (dirtyRef.current && nextAction !== action) {
      const ok =
        typeof window === 'undefined' ||
        window.confirm('当前资产登记存在未保存草稿，切换操作将清空未保存内容，确定继续吗？');
      if (!ok) return;
    }
    prevItemRef.current = item;
    pick(nextAction);
    set({});
    display(null);
    fail('');
    notify('');
  }, [item, action]);
  useEffect(() => {
    onBusy?.(dirty);
    return () => onBusy?.(false);
  }, [dirty, onBusy]);
  if (!v) return <p role={q.error ? 'alert' : 'status'}>{q.error || '正在读取账套…'}</p>;
  const a = v.accounts;
  const card = v.cards.find((c) => c.latest.data.number === number.trim().toUpperCase());
  const title = (id: string) => {
    const item = a.find((x) => x.id === id);
    return item ? item.code + ' ' + item.name : '科目待核实';
  };
  const update = (k: string, value: string) => {
    display(null);
    set((old) => ({ ...old, [k]: value }));
  };
  const text = (k: string, t: string, kind = 'text') => (
    <label>
      {t}
      <input type={kind} value={fields[k] || ''} onChange={(e) => update(k, e.target.value)} />
    </label>
  );
  const account = (k: string, t: string) => (
    <label>
      {t}
      <select aria-label={t} value={fields[k] || ''} onChange={(e) => update(k, e.target.value)}>
        <option value="">选择科目</option>
        {a
          .filter((x) =>
            k === 'expense'
              ? ['cost', 'expense'].includes(x.category)
              : x.category === 'asset' && x.normal_balance === (k === 'accum' ? 'credit' : 'debit'),
          )
          .map((x) => (
            <option key={x.id} value={x.id}>
              {x.code} {x.name}
            </option>
          ))}
      </select>
    </label>
  );
  async function run(suffix: string, body: unknown, trial = false) {
    if (active.current) return;
    active.current = true;
    setBusy(true);
    onBusy?.(true);
    notify('');
    fail('');
    try {
      const result = await api<Result>(base + suffix, session, { method: 'POST', body });
      if (trial) display(result);
      else {
        display(null);
        notify(suffix.includes('/decision') ? '处理结果已记录' : '已提交，等待另一位会计确认');
        set({});
        file('');
        select('');
        pick('new');
        q.reload();
        onSaved?.();
      }
    } catch (e) {
      fail(errorMessage(e));
      display(null);
    } finally {
      active.current = false;
      setBusy(false);
      onBusy?.(false);
    }
  }
  function decide(row: Entry) {
    if (
      !v?.can_review ||
      v.locked ||
      row.step !== 'submit' ||
      row.period !== v.period ||
      row.actor_id === session.user_id
    )
      return null;
    return (
      <div className="pr-actions">
        {[true, false].map((ok) => (
          <button
            className={'button ' + (ok ? 'primary' : 'secondary')}
            key={String(ok)}
            disabled={
              ok &&
              mode === 'stock' &&
              Boolean(
                row.live_gap ||
                row.data.result.gap ||
                Object.values(row.data.result.turnover_differences ?? {}).some(Boolean),
              )
            }
            onClick={() =>
              void run('/decision/' + encodeURIComponent(row.id) + '?approve=' + ok, {})
            }
            type="button"
          >
            {ok ? '复核并确认' : '退回重办'}
          </button>
        ))}
      </div>
    );
  }
  const stock = {
    csv,
    basis: fields.basis,
    account_id: fields.stock,
    revision: v.stock?.revision ?? 0,
  };
  const priorStock = v.versions
    .slice()
    .reverse()
    .find((r) => r.data.file.account_id === fields.stock);
  const create = action === 'new';
  const payload = {
    action,
    number,
    revision: card?.latest.revision ?? 0,
    plate: fields.plate || '',
    department: fields.dept || '',
    evidence: fields.ref,
    acceptance: fields.acceptance || '',
    cost_account: fields.costAccount || '',
    card: create
      ? {
          name: fields.name,
          book_id: bookId,
          kind: 'fixed',
          cost: fields.cost,
          residual: fields.residual || '0.00',
          life_months: Number(fields.life),
          start_period: fields.start,
          expense_account_id: fields.expense,
          expense_account_version: a.find((x) => x.id === fields.expense)?.version,
          accum_account_id: fields.accum,
          accum_account_version: a.find((x) => x.id === fields.accum)?.version,
          reason: fields.ref,
        }
      : null,
  };
  return (
    <fieldset disabled={busy || q.loading} aria-label={v.company + ' · ' + v.period}>
      {message && <p role="status">{message}</p>}
      {error && <p role="alert">{error}</p>}
      {mode === 'stock' ? (
        <>
          <StockTotals view={v} title={title} />
          <p>按仓库、物料逐笔移动平均，数量为整数，金额填该行合计（元）。差异请回仓库系统更正。</p>
          <a
            download="配件收发存.csv"
            href={'data:text/csv;charset=utf-8,' + encodeURIComponent('\uFEFF' + header + '\r\n')}
          >
            下载收发存模板
          </a>
          <details>
            <summary>填表说明</summary>日期
            YYYY-MM-DD，同日顺序不可重复。类型填期初、入库、领用、退料、调出、调入、盘盈、盘亏、暂估、暂估冲回或结存。每个仓库物料须有月末结存行。领用填写车辆和工单，调入、退料及冲回填原单行号，盘差和暂估填批准单。
          </details>
          {v.can_edit && !v.locked && v.stock?.step !== 'submit' && (
            <>
              <div className="pr-fields">
                <label>
                  原仓库收发存文件
                  <input
                    type="file"
                    accept=".csv"
                    onChange={async (e) => {
                      const f = e.target.files?.[0];
                      file('');
                      display(null);
                      bad('');
                      if (!f) return;
                      if (f.size > 2000000) {
                        bad('文件超过 2 MB');
                        return;
                      }
                      setBusy(true);
                      try {
                        const data = (await f.text()).replace(/^\uFEFF/, '');
                        if (data.split(/\r?\n/, 1)[0] !== header) bad('表头不符，请下载模板');
                        else file(data);
                      } catch {
                        bad('读取文件失败');
                      } finally {
                        setBusy(false);
                      }
                    }}
                  />
                </label>
                {account('stock', '库存明细科目')}
                {text('basis', '移动平均核定依据')}
              </div>
              {invalid && <p role="alert">{invalid}</p>}
              <div className="pr-actions">
                <button
                  type="button"
                  className="button secondary"
                  disabled={!csv || !fields.stock || !(fields.basis?.trim().length >= 3)}
                  onClick={() => void run('/stock', stock, true)}
                >
                  复算成本
                </button>
                <button
                  type="button"
                  className="button primary"
                  disabled={!preview || !!preview.errors.length}
                  onClick={() => void run('/stock?digest=' + preview?.digest, stock)}
                >
                  提交核对
                </button>
              </div>
            </>
          )}
          {preview && (
            <>
              <Replay result={preview} />
              {priorStock && (
                <p>
                  较本科目上一版结存变动 {money(preview.total - priorStock.data.result.total)} 元
                </p>
              )}
            </>
          )}
          {v.versions
            .slice()
            .reverse()
            .map((r) => (
              <details key={r.id} open={r.id === v.stock?.id}>
                <summary>
                  第 {r.revision} 版 · {states[r.step]} · {title(r.data.file.account_id)}
                </summary>
                <p>核定依据 {r.data.file.basis}</p>
                <Replay result={r.data.result} />
                {r.id === v.stock?.id && (
                  <>
                    <p>与当前总账相差 {money(r.live_gap ?? 0)} 元</p>
                    {decide(r)}
                  </>
                )}
              </details>
            ))}
        </>
      ) : (
        <>
          {item === 'asset-stats' && <DepreciationTable view={v} />}
          <AssetCount view={v} submit={(body) => void run('/counts', body)} />
          {item !== 'asset-stats' && <DepreciationTable view={v} />}
          {v.can_edit && !v.locked && (
            <details
              open={
                !v.cards.length ||
                item === 'asset-cards' ||
                item === 'asset-change' ||
                item === 'asset-retire'
              }
            >
              <summary>新增卡片或登记变动</summary>
              <div className="pr-fields">
                <label>
                  业务类型
                  <select
                    value={action}
                    onChange={(e) => {
                      const nextAction = e.target.value as keyof typeof labels;
                      if (nextAction === action) return;
                      if (dirty) {
                        const ok =
                          typeof window === 'undefined' ||
                          window.confirm(
                            '当前资产登记存在未保存草稿，切换操作将清空未保存内容，确定继续吗？',
                          );
                        if (!ok) return;
                      }
                      pick(nextAction);
                      set({});
                    }}
                  >
                    {Object.entries(labels)
                      .filter(([k]) => k !== 'loss' && k !== 'count')
                      .map(([k, l]) => (
                        <option key={k} value={k}>
                          {l}
                        </option>
                      ))}
                  </select>
                </label>
                <label>
                  资产编号
                  <input value={number} onChange={(e) => select(e.target.value)} />
                </label>
                {create && (
                  <>
                    {text('name', '卡片名称')}
                    {text('acceptance', '验收单行号')}
                    {text('cost', '购置原值（元）')}
                    {text('residual', '预计净残值（元）')}
                    {text('life', '年限平均法（月数）', 'number')}
                    {text('start', '起提月份', 'month')}
                    {account('costAccount', '原值科目')}
                    {account('expense', '费用科目')}
                    {account('accum', '累计折旧科目')}
                  </>
                )}
                {(create || action === 'move') && (
                  <>
                    {text('dept', '责任部门')}
                    {text('plate', '车牌（车辆必填）')}
                  </>
                )}
                {text('ref', create ? '购置审批单号' : '变动或盘点依据')}
              </div>
              <button
                type="button"
                className="button primary"
                disabled={
                  !number.trim() ||
                  !(fields.ref?.trim().length >= 3) ||
                  card?.latest.step === 'submit' ||
                  (create
                    ? [
                        'name',
                        'acceptance',
                        'cost',
                        'life',
                        'start',
                        'costAccount',
                        'expense',
                        'accum',
                        'dept',
                      ].some((k) => !fields[k]?.trim())
                    : !card)
                }
                onClick={() => void run('/assets', payload)}
              >
                {create ? '提交建卡' : '提交变动'}
              </button>
              <p>
                由另一位会计核对原单并确认年限平均法。处置、盘亏自本期停提，另制手工凭证。原值和累计折旧分录的“原件或依据引用”均填写“资产处置:卡片编号”，经独立审核记账后核对。
              </p>
            </details>
          )}
          {v.totals.map((t) => (
            <div key="gap" className="pr-grid">
              <table>
                <thead>
                  <tr>
                    <th>核对项目</th>
                    <th>卡片应有</th>
                    <th>总账</th>
                    <th>差额（元）</th>
                  </tr>
                </thead>
                <tbody>
                  {[
                    ['原值', t.original, t.gl_cost, t.cost],
                    ['累计折旧', t.depreciation, t.gl_accum, t.accum],
                    ['净值', t.original - t.depreciation, t.gl_cost - t.gl_accum, t.net],
                  ].map(([name, ...nums]) => (
                    <tr key={name}>
                      <th>{name}</th>
                      {nums.map((n, i) => (
                        <td key={i}>{money(Number(n))}</td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
              {t.pending.map((d) => (
                <p key={d.id}>
                  {d.status === 'draft' ? '待复核' : '待记账'} · {money(d.amount)} 元 · 草稿 {d.id}
                </p>
              ))}
            </div>
          ))}
          {v.cards.map((c) => (
            <details id={'card-' + c.latest.data.number} key={c.latest.id}>
              <summary>
                {c.latest.data.number} · {states[c.latest.step]} ·{' '}
                {c.inactive ? '已停提' : '本期应提 ' + money(c.monthly) + ' 元'}
              </summary>
              {c.retirement_voucher_id !== undefined && (
                <p>
                  {c.retirement_voucher_id
                    ? '处置凭证已核对'
                    : '处置凭证待核对，请检查原值、累计折旧及依据引用'}{' '}
                  · 资产处置:{c.latest.data.number}
                </p>
              )}
              {c.history.map(({ id, data: d, period, step }) => (
                <div key={id}>
                  <b>
                    {period} · {labels[d.action]} · {states[step]}
                  </b>
                  　{d.department} {d.plate}　{d.evidence} {d.acceptance} {d.count_reason}
                  {d.card && (
                    <p>
                      {d.card.name} · 原值 {d.card.cost} 元 · 残值 {d.card.residual} 元 ·{' '}
                      {d.card.start_period} 起 {d.card.life_months} 个月 · {title(d.cost_account)} /{' '}
                      {title(d.card.expense_account_id)} / {title(d.card.accum_account_id)}
                    </p>
                  )}
                </div>
              ))}
              {decide(c.latest)}
            </details>
          ))}
        </>
      )}
    </fieldset>
  );
}
