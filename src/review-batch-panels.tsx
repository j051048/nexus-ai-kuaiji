import { formatCents } from './money';
import { previewGroups, type pendingBatch } from './review-batch';
import type { ReviewPending, ReviewSnapshot } from './review-types';
import './review-batch.css';

const filters = [
  ['all', '全部风险'],
  ['high', '高风险需核对'],
  ['medium', '中风险'],
  ['low', '低风险凭证'],
] as const;

function amount(value: bigint | null) {
  return value === null ? '待核对' : formatCents(value, { currency: true });
}

export function PendingBatchPanel({
  batch,
  risk,
  loaded,
  disabled,
  onFilter,
  onSelect,
  onOpen,
}: {
  batch: ReturnType<typeof pendingBatch>;
  risk: string;
  loaded: boolean;
  disabled: boolean;
  onFilter: (risk: string) => void;
  onSelect: (ids: string[]) => void;
  onOpen: (row: ReviewPending) => void;
}) {
  return (
    <div className="review-risk-summary" aria-label="本页风险摘要">
      <div className="review-batch-filters" role="group" aria-label="按风险筛选，本页张数">
        {filters.map(([key, label]) => (
          <button
            key={key}
            type="button"
            className={`risk-${key}`}
            aria-pressed={risk === key}
            disabled={disabled}
            onClick={() => onFilter(key)}
          >
            {label}
            {loaded && key !== 'all' && (risk === 'all' || risk === key)
              ? ` ${batch.counts[key]}`
              : ''}
          </button>
        ))}
      </div>
      <button
        type="button"
        className="text-button"
        disabled={disabled || !batch.quickIds.length}
        onClick={() => onSelect(batch.quickIds)}
      >
        勾选本页低风险凭证
        {loaded && `（${batch.quickIds.length} 张，限 5,000 元以内，仍需预览）`}
      </button>
      {loaded &&
        batch.groups.map(
          (group) =>
            group.sheetIds.length > 0 && (
              <div className="review-sheet-batch" key={group.key}>
                <strong>{group.label}</strong>
                <span>本页可选金额 {amount(group.sheetAmount)}</span>
                <button
                  type="button"
                  className="text-button"
                  disabled={disabled}
                  onClick={() => onSelect(group.sheetIds)}
                >
                  勾选本页同批可复核凭证（{group.sheetIds.length} 张）
                </button>
                <small>替换当前选择。请逐组核对原表明细与分录，再由独立复核人确认。</small>
              </div>
            ),
        )}
      {loaded && batch.groups.length > 0 && (
        <details className="review-batch-summary">
          <summary>
            本页账套与业务汇总 · {batch.groups.length} 组
            {batch.samples.length > 0 && ` · 建议抽查 ${batch.samples.length} 张`}
          </summary>
          <p>
            按本页来源金额汇总。每组可快捷勾选的银行流水凭证按 5%
            向上取整，建议先看抽查项，仍须逐张核对。
          </p>
          <ul>
            {batch.groups.map((group) => (
              <li key={group.key}>
                <strong>{group.label}</strong>
                <span>
                  {group.count} 张 · 来源金额 {amount(group.amount)}
                  {group.isSheet
                    ? ` · 本页可选 ${group.sheetIds.length} 张`
                    : ` · 可快捷勾选 ${group.eligible} 张`}
                </span>
                {group.picks.map((row) => (
                  <button
                    key={row.draft_id}
                    type="button"
                    className="text-button"
                    disabled={disabled}
                    onClick={() => onOpen(row)}
                  >
                    查看建议抽查凭证 · {row.source_date} · {row.description} · ¥{row.source_amount}
                  </button>
                ))}
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}

export function PreviewBatchPanel({ items }: { items: ReviewSnapshot[] }) {
  const groups = previewGroups(items);
  return (
    <details className="review-batch-summary">
      <summary>本批分录借贷合计 · {groups.length} 组</summary>
      <p>按本次预览的全部凭证统计，包含暂不能确认的凭证。</p>
      <ul>
        {groups.map((group) => (
          <li key={group.key}>
            <strong>{group.label}</strong>
            <span>
              {group.count} 张 · 阻断 {group.blocked} 张
            </span>
            <span>
              借方 {amount(group.debit)} · 贷方 {amount(group.credit)}
            </span>
          </li>
        ))}
      </ul>
    </details>
  );
}
