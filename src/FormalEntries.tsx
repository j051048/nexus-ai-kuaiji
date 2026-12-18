import { useState } from 'react';
import { formatCents } from './money';
import type { FormalPosting } from './review-policy';

const labels: Record<string, string> = {
  counterparty: '往来',
  project: '项目',
  department: '部门',
  employee: '人员',
};
export function FormalEntries({
  value,
  onRecheck,
  disabled,
}: {
  value?: FormalPosting | null;
  onRecheck?: () => void;
  disabled?: boolean;
}) {
  const [confirmed, setConfirmed] = useState('');
  if (!value?.lines.length) return null;
  return (
    <section className="review-section" aria-label="正式分录">
      <h3>{value.posted ? '已记账分录' : '正式分录'}</h3>
      {value.needs_review && <p role="alert">科目、辅助档案或依据已变化，需重新复核。</p>}
      {value.lines.map((line, i) => (
        <div key={i}>
          <strong>
            {line.debit_cents ? '借' : '贷'}　{line.code} {line.name}　
            {formatCents(BigInt(line.debit_cents || line.credit_cents))} 元
          </strong>
          <div>
            制单科目 {line.source_code} · 正式科目第 {line.account_version} 版
            {Object.entries(line.archives).map(([kind, archive]) => (
              <span key={kind}>
                {' '}
                · {labels[kind]}{' '}
                {archive
                  ? [archive.code, archive.name].filter(Boolean).join(' ') || '已匹配'
                  : '待核对'}
              </span>
            ))}
          </div>
        </div>
      ))}
      {value.needs_review && onRecheck && !value.posted && (
        <>
          <label>
            <input
              type="checkbox"
              checked={confirmed === value.fingerprint}
              disabled={disabled}
              onChange={(event) => setConfirmed(event.target.checked ? value.fingerprint : '')}
            />
            已核对原始依据、正式科目、辅助档案及借贷金额
          </label>
          <button
            className="button primary"
            type="button"
            disabled={disabled || confirmed !== value.fingerprint}
            onClick={onRecheck}
          >
            重新复核正式分录
          </button>
        </>
      )}
    </section>
  );
}
