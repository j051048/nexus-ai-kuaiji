import { useState, useEffect, useRef } from 'react';
import type { Session } from '../types';
import { api } from '../api';
import { currentEpoch, isCurrentScope } from '../request-scope';
import type { Summary } from './KernelHistory';

export type CaseRequest = {
  goal: string;
  selection?: { source_id?: string; bank_id?: string; fee_id?: string };
};
type Choices = { items: { id: string; label: string }[]; more: boolean };
type Data = Pick<Summary, 'company_id' | 'book_id' | 'period'> & {
  options: Record<string, Choices>;
  handoff: boolean;
};

function SourcePicker({
  label,
  role,
  initial,
  value,
  onChange,
  excluded,
  placeholder,
  scope,
  session,
  busy,
}: {
  label: string;
  role: string;
  initial: Choices;
  value: string;
  onChange: (v: string) => void;
  excluded?: string;
  placeholder: string;
  scope: Pick<Summary, 'book_id' | 'company_id' | 'period'>;
  session: Session;
  busy: boolean;
}) {
  const [page, setPage] = useState({ group: initial, query: '', offset: 0 });
  const [term, setTerm] = useState('');
  const [pending, setPending] = useState(false);
  const [failed, setFailed] = useState(false);
  const controller = useRef<AbortController | null>(null);
  useEffect(() => () => controller.current?.abort(), []);
  async function load(query: string, offset: number) {
    if (pending || busy) return;
    const check = new AbortController(),
      epoch = currentEpoch();
    controller.current = check;
    setPending(true);
    setFailed(false);
    onChange('');
    const params = new URLSearchParams({
      book_id: scope.book_id,
      period: scope.period,
      role,
      query,
      offset: String(offset),
    });
    try {
      const data = await api<Data>('/agent-runtime/options?' + params, session, {
        signal: check.signal,
        force: true,
      });
      if (check.signal.aborted || !isCurrentScope(epoch)) return;
      if (
        data.company_id !== scope.company_id ||
        data.book_id !== scope.book_id ||
        data.period !== scope.period ||
        !data.options[role]
      )
        throw Error();
      setPage({ group: data.options[role], query, offset });
      setTerm(query);
    } catch {
      if (!check.signal.aborted && isCurrentScope(epoch)) {
        setPage({ group: { items: [], more: false }, query, offset });
        setFailed(true);
      }
    } finally {
      if (!check.signal.aborted && isCurrentScope(epoch)) setPending(false);
    }
  }
  const disabled = busy || pending;
  return (
    <div className="ki-picker">
      <label>
        {label}
        <select
          value={value}
          disabled={disabled || failed}
          onChange={(e) => onChange(e.target.value)}
        >
          <option value="">{placeholder}</option>
          {page.group.items.map((i) => (
            <option key={i.id} value={i.id} disabled={i.id === excluded}>
              {i.label}
            </option>
          ))}
        </select>
      </label>
      {(initial.more || page.query || page.offset > 0 || failed) && (
        <>
          <div className="ki-search">
            <input
              type="search"
              aria-label={'查找' + label}
              maxLength={100}
              placeholder={role.startsWith('tplus') ? '编号' : '单号、日期或金额'}
              value={term}
              disabled={disabled}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.nativeEvent.isComposing) {
                  e.preventDefault();
                  void load(term.trim(), 0);
                }
              }}
              onChange={(e) => setTerm(e.target.value)}
            />
            <button
              type="button"
              className="text-button"
              aria-label={'查询' + label}
              disabled={disabled}
              onClick={() => void load(term.trim(), 0)}
            >
              查询
            </button>
          </div>
          <div className="ki-search">
            {page.query && (
              <button
                type="button"
                className="text-button"
                disabled={disabled}
                aria-label={'清空' + label + '查询'}
                onClick={() => void load('', 0)}
              >
                清空
              </button>
            )}
            {page.offset > 0 && (
              <button
                className="text-button"
                type="button"
                aria-label={label + '上一页'}
                disabled={disabled}
                onClick={() => void load(page.query, Math.max(0, page.offset - 40))}
              >
                上一页
              </button>
            )}
            {page.group.more && (
              <button
                className="text-button"
                type="button"
                aria-label={label + '下一页'}
                disabled={disabled}
                onClick={() => void load(page.query, page.offset + 40)}
              >
                下一页
              </button>
            )}
            {failed ? (
              <small role="alert">查询失败，请重试。</small>
            ) : (
              <small role="status">
                {pending
                  ? '查询中…'
                  : page.group.items.length
                    ? '第 ' + (page.offset / 40 + 1) + ' 页'
                    : '未找到来源'}
              </small>
            )}
          </div>
        </>
      )}
    </div>
  );
}

export function CaseStart({
  retryGoal,
  expanded,
  session,
  scope,
  busy,
  start,
}: {
  session: Session;
  scope: Pick<Summary, 'book_id' | 'company_id' | 'period'>;
  busy: boolean;
  retryGoal?: string;
  expanded?: boolean;
  start: (body: CaseRequest) => void;
}) {
  const [problem, fail] = useState(false);
  const [data, show] = useState<Data>();
  const [source, setSource] = useState('');
  const [bank, setBank] = useState('');
  const [fee, setFee] = useState('');
  const [goal, choose] = useState('settlement');
  useEffect(() => {
    const c = new AbortController(),
      epoch = currentEpoch();
    const q = new URLSearchParams({ book_id: scope.book_id, period: scope.period });
    void api<Data>('/agent-runtime/options?' + q, session, { signal: c.signal, force: true })
      .then((d) => {
        if (
          !c.signal.aborted &&
          isCurrentScope(epoch) &&
          d.company_id === scope.company_id &&
          d.book_id === scope.book_id &&
          d.period === scope.period
        ) {
          show(d);
          if (retryGoal) choose(retryGoal);
          else
            choose(
              d.options.business
                ? 'settlement'
                : d.options.tplus_receipt
                  ? 'tplus_receipt'
                  : 'tplus_report',
            );
        }
      })
      .catch(() => {
        if (!c.signal.aborted && isCurrentScope(epoch)) {
          show(undefined);
          fail(true);
        }
      });
    return () => c.abort();
  }, [session, scope, retryGoal]);
  if (problem) return <p role="alert">来源暂不可用，请刷新后重试。</p>;
  if (!data || !Object.keys(data.options).length) return null;
  const opts = data.options;
  const settlement = goal === 'settlement';
  function picker(
    label: string,
    role: string,
    value: string,
    update: (s: string) => void,
    placeholder: string,
  ) {
    if (!opts[role]) return null;
    return (
      <SourcePicker
        key={label}
        label={label}
        role={role}
        initial={opts[role]}
        value={value}
        onChange={update}
        excluded={label === '手续费凭据' ? source : undefined}
        placeholder={placeholder}
        scope={scope}
        session={session}
        busy={busy}
      />
    );
  }
  if (retryGoal && !opts[settlement ? 'business' : goal])
    return <p role="alert">当前权限不支持重查该来源。</p>;
  const path =
    '/workspace/migration?' +
    new URLSearchParams({ book: scope.book_id, company: scope.company_id, period: scope.period });
  return (
    <details className="ki-other" open={expanded}>
      <summary>{expanded ? '选择核查内容' : '其他只读调查'}</summary>
      <div className="ki-fields">
        <label>
          核查内容
          <select
            value={goal}
            disabled={busy || !!retryGoal}
            onChange={(e) => {
              choose(e.target.value);
              setSource('');
              setBank('');
              setFee('');
            }}
          >
            {opts.business && <option value="settlement">结算与到账差异</option>}
            {opts.tplus_receipt && <option value="tplus_receipt">T+ 交接回执</option>}
            {opts.tplus_report && <option value="tplus_report">T+ 双轨对账报告</option>}
          </select>
        </label>
        {settlement ? (
          <>
            {picker(
              '结算单',
              'business',
              source,
              (v) => {
                setSource(v);
                setFee('');
              },
              '请选择结算来源',
            )}
            {picker('银行流水', 'bank', bank, setBank, '唯一候选自动核对，多笔时追问')}
            {picker('手续费凭据', 'business', fee, setFee, '可选，仅抵扣已核验关联')}
          </>
        ) : (
          picker(
            goal === 'tplus_receipt' ? '交接批次' : '双轨报告',
            goal,
            source,
            setSource,
            '多项时先询问',
          )
        )}
        <button
          type="button"
          disabled={busy || ((settlement || !!retryGoal) && !source)}
          className="button secondary"
          onClick={() =>
            start({
              goal,
              selection: {
                source_id: source || undefined,
                bank_id: bank || undefined,
                fee_id: fee || undefined,
              },
            })
          }
        >
          核查选定来源
        </button>
        {!settlement && (
          <small>
            回执和双轨报告分别核查。凭证表预检须在原页面单独办理。
            {data.handoff && <a href={path}>前往迁移页</a>}
          </small>
        )}
      </div>
    </details>
  );
}
