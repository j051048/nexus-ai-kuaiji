import { useState } from 'react';
import type { Session, BookChoice } from './types';
import { api } from './api';
import { useScopedQuery } from './useScopedQuery';
import { yuan } from './intake-progress';

type Row = {
  assignment?: string;
  followup?: boolean;
  period: string;
  envelope_id: string;
  line: number;
  external_id: string;
  status: string;
  gross: number;
  current?: number;
  posted: number | null;
  received?: number;
  cost?: number;
  invoiced?: number;
  contract?: string;
  driver?: string;
  issue?: string;
  change?: string;
  refund?: number;
  due_date?: string;
  voucher_id?: string;
  supplement?: number;
  start?: string;
  end?: string;
};
type Item = {
  pending_followups?: number;
  key: string;
  group?: string;
  history: Row[];
  attention: boolean;
  missing?: string[];
  issue: string;
  contract?: string;
  driver?: string;
  missing_parts?: boolean;
  missing_source?: boolean;
} & Partial<
  Record<
    | 'due'
    | 'deposit'
    | 'operating_profit'
    | 'parts'
    | 'repair'
    | 'gross'
    | 'received'
    | 'cost'
    | 'invoiced'
    | 'invoice_gap'
    | 'receipt_gap'
    | 'profit'
    | 'current'
    | 'posted'
    | 'posted_total'
    | 'remaining'
    | 'expected'
    | 'refund'
    | 'third_party'
    | 'overpaid'
    | 'insurance'
    | 'depreciation'
    | 'supplement',
    number | null
  >
>;
type Reply = { book_id: string; period: string; recipe: string; items: Item[]; attention: number };
const amount = (v?: number | null) => (v == null ? '待核实' : yuan(v));
export default function IndustryLedger({
  session,
  book,
  recipe,
  title,
  openBatch,
  busy,
}: {
  session: Session;
  book: BookChoice;
  recipe: string;
  title: string;
  openBatch: (id: string, followup: boolean) => void;
  busy: boolean;
}) {
  const { data, error, loading, reload } = useScopedQuery(
    async (signal) => {
      const result = await api<Reply>(
        '/fsc/books/' +
          encodeURIComponent(book.id) +
          '/industry-ledger?recipe=' +
          encodeURIComponent(recipe),
        session,
        { signal, force: true },
      );
      if (result.book_id !== book.id || result.period !== book.period || result.recipe !== recipe)
        throw Error('台账范围已变，请刷新');
      return result;
    },
    JSON.stringify([session.scope_key, book.id, book.period, recipe]),
  );
  const [text, setText] = useState('');
  const [only, setOnly] = useState(false);
  const [limit, setLimit] = useState(25);
  const taxi = recipe === 'taxi_ledger';
  const media = recipe === 'media_schedule';
  const rows =
    data?.items.filter(
      (r) =>
        (!only || r.attention) &&
        [r.key, r.group, r.driver, r.contract, ...r.history.map((h) => h.external_id)].some((v) =>
          v?.toLowerCase().includes(text.trim().toLowerCase()),
        ),
    ) ?? [];
  return (
    <section className="ip-panel fsc-subledger" aria-label={title}>
      <div className="ip-heading">
        <strong>
          {title} · {book.period}
        </strong>
        <button type="button" className="rw-btn" disabled={loading || busy} onClick={reload}>
          刷新台账
        </button>
      </div>
      <p>
        仅列已登记的授权资料，未确认的原表只供核对。金额单位为元。
        {taxi
          ? '按本月应收核算，押金和代付不冲欠费。'
          : '同一长期账套最多追溯 120 个月。缺少凭证或权限均列为待核。'}
        {media && ' 开票、回款差额按合同总额减已登记累计数，计划毛利未扣除未提供的成本。'}
      </p>
      {error && <p role="alert">{error}</p>}
      {loading && <p role="status">正在核对原表和记账凭证…</p>}
      {data && (
        <>
          <div className="ip-heading">
            <input
              type="search"
              aria-label="查找台账"
              placeholder={taxi ? '车牌、驾驶员、合同或单号' : '编号、名称或单号'}
              value={text}
              onChange={(e) => {
                setText(e.target.value);
                setLimit(25);
              }}
            />
            <label>
              <input
                type="checkbox"
                checked={only}
                onChange={(e) => {
                  setOnly(e.target.checked);
                  setLimit(25);
                }}
              />
              只看待核 {data.attention} 项
            </label>
          </div>
          {!rows.length ? (
            <p>未找到匹配的已登记记录。</p>
          ) : (
            <p>共 {rows.length} 项，展开查看原表行及办理情况</p>
          )}
          {rows.slice(0, limit).map((r) => (
            <details key={r.history[0].envelope_id + ':' + r.history[0].line}>
              <summary>
                <strong>
                  {r.key} · {taxi ? r.driver : r.group}
                </strong>
                <span>
                  {taxi
                    ? '欠费 ' + amount(r.due) + ' · 盈亏 ' + amount(r.operating_profit)
                    : '本期计划 ' + amount(r.current) + ' · 实际入账 ' + amount(r.posted)}
                </span>
                <span>{r.attention ? '待核对' : '未见差异'}</span>
              </summary>
              {taxi ? (
                <>
                  <p>
                    合同 {r.contract} · 应收 {amount(r.gross)} · 实收 {amount(r.received)} · 押金{' '}
                    {amount(r.deposit)} · 代付待核 {amount(r.third_party)} · 多收{' '}
                    {amount(r.overpaid)}
                  </p>
                  <p>
                    维修 {amount(r.repair)} · 配件 {amount(r.parts)} · 保险 {amount(r.insurance)} ·
                    折旧 {amount(r.depreciation)}
                    {r.missing_parts && ' · 缺配件成本，暂不计算经营盈亏'}
                  </p>
                </>
              ) : (
                <>
                  <p>
                    已核实入账合计 {amount(r.posted_total)} · 按计划期末待确认 {amount(r.remaining)}
                    {!media && ' · 累计退款 ' + amount(r.refund)}
                  </p>
                  {media && (
                    <p>
                      累计成本 {amount(r.cost)} · 计划毛利 {amount(r.profit)} · 开票{' '}
                      {amount(r.invoiced)}（含补开 {amount(r.supplement)}） · 开票差额{' '}
                      {amount(r.invoice_gap)} · 回款 {amount(r.received)} · 回款差额{' '}
                      {amount(r.receipt_gap)}
                    </p>
                  )}
                  {!!r.missing?.length && <p>历史入账待核 {r.missing.join('、')}</p>}
                  {r.missing_source && (
                    <p>本月缺原表，原计划 {amount(r.expected)}，请补传本月有效资料。</p>
                  )}
                </>
              )}
              {!!r.pending_followups && (
                <p>结项记录待核 {r.pending_followups} 项，暂未计入累计。</p>
              )}
              {r.issue && <p>{r.issue}</p>}
              {r.history.map((h) => (
                <div className="ip-line" key={h.envelope_id + ':' + h.line}>
                  <strong>
                    {h.period} · {h.external_id} · 第 {h.line} 行
                  </strong>{' '}
                  · {h.status === 'confirmed' ? '原表已确认' : '原表待确认'}
                  {taxi ? (
                    <p>
                      驾驶员 {h.driver} · 合同 {h.contract} · 排班{h.assignment} · 到期 {h.due_date}{' '}
                      · 应收 {amount(h.gross)} · 实收 {amount(h.received)} {h.issue}
                    </p>
                  ) : h.followup ? (
                    <p>
                      结项补开 {amount(h.supplement)} · 本期回款 {amount(h.received)}
                    </p>
                  ) : (
                    <p>
                      {h.start} 至 {h.end} · 合同额 {amount(h.gross)} · 计划 {amount(h.current)} ·{' '}
                      {h.posted == null ? '未核实入账' : '已记账 ' + amount(h.posted)} {h.change}
                      {media &&
                        ' · 成本 ' +
                          amount(h.cost) +
                          ' · 开票 ' +
                          amount(h.invoiced) +
                          ' · 回款 ' +
                          amount(h.received)}
                    </p>
                  )}
                  {h.period === book.period && (
                    <button
                      type="button"
                      disabled={busy}
                      className="rw-btn"
                      onClick={() => openBatch(h.envelope_id, !!h.followup)}
                    >
                      打开本月原表
                    </button>
                  )}
                </div>
              ))}
            </details>
          ))}
          {rows.length > limit && (
            <button type="button" className="rw-btn" onClick={() => setLimit(limit + 25)}>
              再看 25 项
            </button>
          )}
        </>
      )}
    </section>
  );
}
