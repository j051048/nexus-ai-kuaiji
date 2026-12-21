import { useState, useEffect } from 'react';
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

export function CaseStart({
  session,
  scope,
  busy,
  start,
}: {
  session: Session;
  scope: Pick<Summary, 'book_id' | 'company_id' | 'period'>;
  busy: boolean;
  start: (body: CaseRequest) => void;
}) {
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
        if (!c.signal.aborted) show(undefined);
      });
    return () => c.abort();
  }, [session, scope]);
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
    const group = opts[role];
    return (
      <label>
        {label}
        <select value={value} disabled={busy} onChange={(e) => update(e.target.value)}>
          <option value="">{placeholder}</option>
          {group.items.map((i) => (
            <option value={i.id} key={i.id} disabled={label === '手续费凭据' && i.id === source}>
              {i.label}
            </option>
          ))}
        </select>
        {group.more && <small>仅列出前 40 项，请在原业务页核查其他来源。</small>}
      </label>
    );
  }
  const path =
    '/workspace/migration?' +
    new URLSearchParams({ book: scope.book_id, company: scope.company_id, period: scope.period });
  return (
    <details className="ki-other">
      <summary>其他只读调查</summary>
      <div className="ki-fields">
        <label>
          核查内容
          <select
            value={goal}
            disabled={busy}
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
          disabled={busy || (settlement && !source)}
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
