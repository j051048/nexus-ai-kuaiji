import { useEffect, useRef, useState } from 'react';
import { api } from './api';
import { Entries } from './VoucherRegister';
import { boardAmount } from './finance-board-data';
import type { Session } from './types';
import './group-query.css';

const kinds = {
  all: '全部资料',
  sheet: '行业原表',
  bank: '银行流水',
  document: '业务单据',
  contract: '印花税合同',
  payment: '付款台账',
  invoice: '发票明细',
  voucher: '已记账凭证',
};
type Item = {
  identity: string;
  kind: Exclude<keyof typeof kinds, 'all'>;
  company_id: string;
  book_id: string;
  period: string;
  company_name: string;
  book_name: string;
  day: string;
  record_no: string;
  party: string;
  summary: string;
  amount_cents: number | null;
  state?: string;
  source_label?: string;
  contract_amount?: boolean;
};
type Results = {
  items: Item[];
  has_more: boolean;
  books: number;
  companies: number;
  scope: { id: string; name: string }[];
  answer?: {
    basis: string;
    no_hits: string[];
    period: string;
    through: string;
    count: number;
    total_cents: number | null;
    units: { company_id: string; name: string; count: number; total_cents: number | null }[];
  } | null;
};
type Trace = {
  item: Item;
  detail: {
    followup?: boolean;
    line?: number;
    sheet?: string;
    group?: number;
    group_count?: number;
    group_cents?: number;
    current_cents?: number;
    document_no?: string;
    invoice_no?: string;
    oa_no?: string;
    draft_state?: string;
    voucher_id?: string;
  };
};
type Props = { session: Session; period: string; initialKeyword?: string };

export function toCents(raw: string) {
  const value = raw.trim();
  if (!value) return undefined;
  if (!/^\d{1,12}(?:\.\d{1,2})?$/.test(value))
    throw new Error('金额请填写非负数字，整数最多 12 位，小数最多 2 位。');
  const [base, fraction = ''] = value.split('.');
  return Number(base) * 100 + Number(fraction.padEnd(2, '0'));
}

function Proof({ trace, session }: { trace: Trace; session: Session }) {
  const { item, detail } = trace;
  return (
    <div className="gq-proof">
      {detail.line != null && (
        <div>
          {detail.sheet || '导入发票'} · 原表第 {detail.line} 行
        </div>
      )}
      {detail.group != null && (
        <div>
          原表汇总第 {detail.group} 组 · 共 {detail.group_count} 笔 ·{' '}
          {boardAmount(detail.group_cents)} 元
        </div>
      )}
      {item.contract_amount && (
        <div>
          查询金额为合同原额，
          {detail.followup
            ? '结项跟踪不重复确认收入'
            : detail.current_cents != null
              ? '本期分摊 ' + boardAmount(detail.current_cents) + ' 元'
              : '本期分摊待核定'}
          。
        </div>
      )}
      {detail.document_no && <div>单据号 {detail.document_no}</div>}
      {detail.oa_no && <div>审批编号 {detail.oa_no}</div>}
      {detail.invoice_no && <div>台账发票号 {detail.invoice_no}</div>}
      {detail.voucher_id ? (
        <Entries
          key={detail.voucher_id}
          session={session}
          book={{ id: item.book_id, company_id: item.company_id, period: item.period }}
          id={detail.voucher_id}
        />
      ) : (
        <div>
          {detail.draft_state ? '已关联草稿。' : ''}未查到直接关联的已记账凭证，请凭原始编号核对。
        </div>
      )}
    </div>
  );
}

function Panel({ session, period, initialKeyword }: Props) {
  const [recent, showRecent] = useState(false);
  const [filter, setFilter] = useState({
    period,
    through: period,
    q: initialKeyword ?? '',
    kind: 'all',
    minimum: '',
    maximum: '',
  });
  const [question, ask] = useState('');
  const [scope, units] = useState<Results['scope']>([]);
  const [company, choose] = useState('');
  const [page, setPage] = useState(0);
  const [result, setResult] = useState<Results>();
  const [trace, setTrace] = useState<Trace>();
  const [message, setMessage] = useState('');
  const [loading, setLoading] = useState(false);
  const pending = useRef<AbortController | undefined>(undefined);
  useEffect(() => () => pending.current?.abort(), []);
  function reset(next: typeof filter) {
    pending.current?.abort();
    setLoading(false);
    setMessage('');
    setTrace(undefined);
    setResult(undefined);
    if (!company) units([]);
    setFilter(next);
    showRecent(false);
  }
  async function query(
    offset: number,
    inspect?: string,
    natural = !!question.trim(),
    mine = recent,
  ) {
    if (!inspect) showRecent(mine);
    pending.current?.abort();
    const controller = new AbortController();
    pending.current = controller;
    setTrace(undefined);
    setLoading(true);
    setMessage('');
    if (!inspect) setResult(undefined);
    try {
      if (!mine && !natural && question.trim()) throw Error('中文问数请点击上方的“查一下”。');
      if (natural && !question.trim()) throw Error('请输入要查的问题。');
      const minimum = mine ? undefined : toCents(filter.minimum),
        maximum = mine ? undefined : toCents(filter.maximum);
      const q = filter.q.trim();
      if (!mine && !natural && !q && minimum == null && maximum == null)
        throw new Error('请输入关键词或金额范围。');
      if (minimum != null && maximum != null && minimum > maximum)
        throw new Error('最低金额不能超过最高金额。');
      const options = {
        method: 'POST',
        signal: controller.signal,
        body: {
          ...(mine
            ? { period: filter.period, through: filter.through, recent: true }
            : natural
              ? { period: filter.period, through: filter.through, question: question.trim() }
              : { ...filter, q, minimum, maximum }),
          company_id: company || undefined,
          offset,
          inspect,
        },
      };
      const response = await api<Results | Trace>('/fsc/group-query', session, options);
      if (controller.signal.aborted) return;
      if ('detail' in response) {
        if (response.item.identity !== inspect) throw new Error('记录已变化，请重新查询。');
        setTrace(response);
      } else {
        units(response.scope || []);
        setResult(response);
        setPage(offset);
      }
    } catch (error) {
      if (controller.signal.aborted) return;
      setResult(undefined);
      units([]);
      choose('');
      setMessage(error instanceof Error ? error.message : '查询失败，请重试。');
    } finally {
      if (!controller.signal.aborted) setLoading(false);
    }
  }
  const input = (key: keyof typeof filter) => ({
    value: filter[key],
    onChange: (e: { target: { value: string } }) => {
      if (key === 'period' || key === 'through') {
        choose('');
        units([]);
      } else ask('');
      reset({ ...filter, [key]: e.target.value });
    },
  });
  return (
    <section aria-label="跨单位查数" className="gq-panel">
      <form
        className="gq-ask"
        onSubmit={(e) => {
          e.preventDefault();
          void query(0, undefined, true, false);
        }}
      >
        <label>
          中文问数
          <input
            autoComplete="off"
            maxLength={120}
            value={question}
            placeholder="本月银行支出合计多少？"
            onChange={(e) => {
              ask(e.target.value);
              reset({ ...filter, kind: 'all', minimum: '', maximum: '', q: '' });
            }}
          />
        </label>
        <button className="button primary" type="submit" disabled={loading || !question.trim()}>
          查一下
        </button>
      </form>
      <small>
        按下方期间查询，“本月”指截止月。可问“本月各单位银行支出合计多少”“本月给甲公司付了多少钱”“本月项目P01有哪些原表”。只查有权查看的记录。
      </small>
      {scope.length > 0 && (
        <label className="gq-unit">
          查数单位
          <select
            value={company}
            onChange={(e) => {
              choose(e.target.value);
              reset(filter);
            }}
          >
            <option value="">全部授权单位</option>
            {scope.map((u) => (
              <option key={u.id} value={u.id}>
                {u.name}
              </option>
            ))}
          </select>
        </label>
      )}
      <form
        onSubmit={(event) => {
          event.preventDefault();
          void query(0, undefined, false, false);
        }}
      >
        <label>
          查找内容
          <input
            type="search"
            autoComplete="off"
            placeholder="供应商、发票号、项目、车牌或摘要"
            title="也可查合同号、驾驶员编号、单号或凭证号"
            maxLength={80}
            {...input('q')}
          />
        </label>
        <label>
          资料类型
          <select {...input('kind')}>
            {Object.entries(kinds).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <label>
          起始期间
          <input type="month" required {...input('period')} />
        </label>
        <label>
          截止期间
          <input type="month" required {...input('through')} />
        </label>
        <label>
          最低金额（元）
          <input inputMode="decimal" maxLength={15} {...input('minimum')} />
        </label>
        <label>
          最高金额（元）
          <input inputMode="decimal" maxLength={15} {...input('maximum')} />
        </label>
        <button className="button primary" disabled={loading} type="submit">
          查询
        </button>
        <button
          type="button"
          className="button secondary"
          disabled={loading}
          onClick={() => {
            ask('');
            setFilter({ ...filter, kind: 'all', q: '', minimum: '', maximum: '' });
            void query(0, undefined, false, true);
          }}
        >
          最近办理
        </button>
      </form>
      <p>
        仅查有制单或复核权限的账套，最长 12
        个月。金额按绝对值筛选，凭证按借方合计。各来源可能对应同一业务，请勿重复汇总。
      </p>
      {recent && (
        <p role="status">
          仅列本人在所选期间登记的原表、单据、发票、记账凭证及最后经办的付款记录，按办理时间倒序排列。
        </p>
      )}
      {message && <p role="alert">{message}</p>}
      {result?.answer && (
        <section className="gq-result" aria-label="问数结果">
          <strong>
            {result.answer.period}
            {result.answer.period !== result.answer.through
              ? ' 至 ' + result.answer.through
              : ''} · {result.answer.basis}
          </strong>
          <div>
            共 {result.answer.count} 条
            {result.answer.total_cents !== null
              ? ' · 合计 ' + boardAmount(result.answer.total_cents) + ' 元'
              : ''}
          </div>
          {result.answer.units.map((u) => (
            <div key={u.company_id}>
              {u.name} · {u.count} 条
              {u.total_cents !== null ? ' · ' + boardAmount(u.total_cents) + ' 元' : ''}
            </div>
          ))}
          {!!result.answer.no_hits.length && (
            <details>
              <summary>{result.answer.no_hits.length} 家未查到相关记录，不按零计</summary>
              {result.answer.no_hits.join('、')}
            </details>
          )}
          <small>仅统计已导入记录，未查到不代表金额为零。点击下方明细核对来源。</small>
        </section>
      )}
      <div role="status">
        {loading
          ? '正在核对授权和资料…'
          : result &&
            result.companies +
              ' 家单位 · ' +
              result.books +
              ' 套账 · ' +
              (result.items.length ? '点击记录查看凭证及来源' : '未找到符合条件的记录')}
      </div>
      {!!result?.items.length && (
        <>
          <div className="gq-grid gq-labels" aria-hidden>
            日期及类型<span>单位及账套</span>
            <span>编号及摘要</span>
            <span>金额（元）</span>
          </div>
          {result.items.map((row) => {
            const expanded = row.identity === trace?.item.identity;
            return (
              <div key={row.identity}>
                <button
                  type="button"
                  disabled={loading}
                  className="gq-grid"
                  aria-expanded={expanded}
                  onClick={() => (expanded ? setTrace(undefined) : void query(page, row.identity))}
                >
                  <span>
                    {row.day || row.period}
                    <small>{row.source_label || kinds[row.kind]}</small>
                  </span>
                  <span>
                    {row.company_name}
                    <small>
                      {row.book_name}
                      {row.book_name.includes(row.period) ? '' : ' · ' + row.period}
                    </small>
                  </span>
                  <span>
                    {row.record_no}
                    <small>{[row.party, row.summary].filter(Boolean).join(' · ')}</small>
                  </span>
                  <span>
                    {boardAmount(row.amount_cents)}
                    <small>
                      {row.kind === 'bank' && (row.state === 'income' ? '收入 · ' : '支出 · ')}
                      {row.contract_amount && '合同原额 · '}
                      {expanded ? '收起' : '查看'}
                    </small>
                  </span>
                </button>
                {expanded && trace && <Proof trace={trace} session={session} />}
              </div>
            );
          })}
          {(page > 0 || result.has_more) && (
            <div className="gq-pages">
              <button
                className="button small"
                type="button"
                disabled={loading || page === 0}
                onClick={() => void query(page - 25)}
              >
                上一页
              </button>
              第 {page / 25 + 1} 页
              {result.has_more && page >= 5000 ? (
                '请缩小范围继续查找'
              ) : (
                <button
                  className="button small"
                  type="button"
                  disabled={loading || !result.has_more}
                  onClick={() => void query(page + 25)}
                >
                  下一页
                </button>
              )}
            </div>
          )}
        </>
      )}
    </section>
  );
}

export default function GroupQuery(props: Props) {
  return <Panel key={JSON.stringify([props.session.scope_key, props.period])} {...props} />;
}
