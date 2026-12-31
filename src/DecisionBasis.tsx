import { useState } from 'react';
import type { Session } from './types';
import { api } from './api';
import { useScopedQuery } from './useScopedQuery';

export type Basis = {
  scope: string;
  period: string;
  status: 'pending' | 'current';
  policy: null | {
    version: number;
    reviewer: string;
    effective_from: string;
    effective_to: string | null;
  };
  terms: {
    id: string;
    version: number;
    subject: string;
    period_from: string;
    period_to: string;
    reviewer: string;
    authority_source: string;
    approval_boundary: string;
  }[];
  missing: string[];
};

export function DecisionBasis({
  basis,
  bookId,
  period,
  historical = false,
}: {
  basis?: Basis | null;
  bookId: string;
  period: string;
  historical?: boolean;
}) {
  if (!basis || basis.scope !== bookId || basis.period !== period)
    return (
      <p>{historical ? '未留存制单时的政策版本，请核对原始记录。' : '本期核算政策待核定。'}</p>
    );
  const p = basis.policy;
  return (
    <details>
      <summary>
        {historical ? '制单时的核算依据' : '本期核算依据'} ·{' '}
        {basis.status === 'current' ? '已确认' : '待核定'}
      </summary>
      <p>
        {p
          ? `账套政策 第 ${p.version} 版 · ${p.effective_from} 至 ${p.effective_to || '长期'} · 确认人 ${p.reviewer}`
          : '未找到本期唯一有效的账套政策'}
      </p>
      {basis.terms.map((t) => (
        <p key={t.id}>
          <strong>
            {t.subject} 第 {t.version} 版
          </strong>{' '}
          · {t.period_from} 至 {t.period_to} · 确认人 {t.reviewer}
          <br />
          {t.authority_source} · {t.approval_boundary}
        </p>
      ))}
      {!basis.terms.length && !basis.missing.length && <p>本期企业核算口径待核定</p>}
      {basis.missing.length > 0 && <p>{basis.missing.join('、')}待核定，不能据此认定已审批。</p>}
    </details>
  );
}

const channels = {
  manual: '人工修订',
  sheet: '原表汇总',
  rule: '规则或模板',
  assistant: '助手草稿',
};
type Version = {
  version: number;
  channel: keyof typeof channels;
  reason?: string;
  rule_version?: number;
  difference: string[];
  lines: {
    account_code: string;
    debit: string;
    credit: string;
    auxiliary_values: Record<string, string>;
  }[];
};
type RecordData = {
  book_id: string;
  draft_id: string;
  period: string;
  version: number;
  basis: Basis | null;
  revisions: Version[];
  origin: null | { group_index: number; lines: number[] | null };
};
type Props = { session: Session; bookId: string; draftId: string; version: number };

function History({ session, bookId, draftId, version }: Props) {
  const { data, error, loading } = useScopedQuery(
    async (signal) => {
      const result = await api<RecordData>(
        `/books/${encodeURIComponent(bookId)}/drafts/${encodeURIComponent(draftId)}/decision-history?version=${version}`,
        session,
        { force: true, signal },
      );
      if (result.book_id !== bookId || result.draft_id !== draftId || result.version !== version)
        throw Error('凭证已变化，请重新打开。');
      return result;
    },
    JSON.stringify([session.scope_key, bookId, draftId, version]),
  );
  if (!data) return <p role={loading ? 'status' : 'alert'}>{error || '核对版本中…'}</p>;
  const absent = (Object.keys(channels) as (keyof typeof channels)[]).filter(
    (k) => !data.revisions.some((r) => r.channel === k),
  );
  return (
    <>
      {data.origin && (
        <>
          <p>
            原表第 {data.origin.group_index + 1} 组 ·{' '}
            {data.origin.lines ? '行号 ' + data.origin.lines.join('、') : '请查原表明细'}
          </p>
          <DecisionBasis historical bookId={bookId} period={data.period} basis={data.basis} />
        </>
      )}
      {data.revisions.map((r) => (
        <details key={r.version}>
          <summary>
            {channels[r.channel]} · 第 {r.version} 版 ·{' '}
            {r.difference.length ? r.difference.join('、') + '有差异' : '与本版分录一致'}
          </summary>
          {r.reason && <p>修改原因　{r.reason}</p>}
          {r.rule_version && <p>规则版本 {r.rule_version}</p>}
          {r.lines.map((line, index) => (
            <p key={index}>
              {line.account_code}　借 {line.debit}　贷 {line.credit}　
              {Object.entries(line.auxiliary_values)
                .map(([k, v]) => k + ' ' + v)
                .join('、')}
            </p>
          ))}
        </details>
      ))}
      {!!absent.length && <p>无可比记录　{absent.map((k) => channels[k]).join('、')}</p>}
      <p>仅核对同一事项已留存的版本。分录相同仍需独立复核。</p>
    </>
  );
}

export function DecisionHistory(props: Props) {
  const [open, show] = useState(false);
  return (
    <details onToggle={(e) => show(e.currentTarget.open)}>
      <summary>对照历次分录和修改原因</summary>
      {open && <History {...props} />}
    </details>
  );
}
