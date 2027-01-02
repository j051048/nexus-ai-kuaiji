import { useState } from 'react';
import { api, errorMessage } from './api';
import type { Session } from './types';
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

function ExceptionGroup({
  group,
  session,
  disabled,
  onOpen,
}: {
  group: ReturnType<typeof pendingBatch>['exceptions'][number];
  session: Session;
  disabled: boolean;
  onOpen: (row: ReviewPending, group?: ReviewPending[]) => void;
}) {
  const [dispatching, setDispatching] = useState(false);
  const [notice, setNotice] = useState('');
  const [asking, ask] = useState(false);
  const first = group.rows[0];
  async function dispatch() {
    if (dispatching || disabled) return;
    ask(false);
    setDispatching(true);
    let sent = 0,
      open = 0;
    try {
      for (const row of group.rows) {
        const result = await api<{ assignee_id: string | null; status: string }>(
          '/exception-pool/review-followup?reason=' + group.code,
          session,
          {
            method: 'POST',
            body: {
              book_id: row.book_id,
              draft_id: row.draft_id,
              expected_version: row.expected_version,
            },
          },
        );
        sent++;
        if (!result.assignee_id && result.status === 'open') open++;
      }
      setNotice(
        '已核对异常记录 ' + sent + ' 项，待分派 ' + open + ' 项。可在异常池查看，不改变凭证状态。',
      );
    } catch (error) {
      setNotice('已确认 ' + sent + ' 项。' + errorMessage(error) + ' 请核实异常池后再继续。');
    } finally {
      setDispatching(false);
    }
  }
  return (
    <div className="review-sheet-batch">
      <strong>
        {group.label} · {group.rows.length} 张
      </strong>
      <span>
        {first.company_name} · {first.book_name} · {first.period} · {group.owner}
      </span>
      <span>{first.risk_reasons.join('、')}</span>
      <button
        type="button"
        className="text-button"
        disabled={disabled || dispatching}
        onClick={() => onOpen(first, group.rows)}
      >
        按组核对
      </button>
      {!['other', 'conflict'].includes(group.code) && (
        <button
          type="button"
          className="text-button"
          disabled={disabled || dispatching}
          onClick={() => ask(!asking)}
        >
          {asking ? '取消分派' : dispatching ? '正在分派…' : '交异常池分派'}
        </button>
      )}
      {asking && (
        <div>
          同一账套逐笔复查。唯一在岗人员接收，其余待分派。
          <button
            type="button"
            className="rw-btn"
            disabled={disabled || dispatching}
            onClick={() => void dispatch()}
          >
            确认转交 {group.rows.length} 张
          </button>
        </div>
      )}
      {notice && <small role="status">{notice}</small>}
    </div>
  );
}

export function PendingBatchPanel({
  session,
  batch,
  risk,
  loaded,
  disabled,
  onFilter,
  onSelect,
  onOpen,
}: {
  session?: Session;
  batch: ReturnType<typeof pendingBatch>;
  risk: string;
  loaded: boolean;
  disabled: boolean;
  onFilter: (risk: string) => void;
  onSelect: (ids: string[]) => void;
  onOpen: (row: ReviewPending, group?: ReviewPending[]) => void;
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
        session &&
        batch.exceptions.map((group) => (
          <ExceptionGroup
            key={JSON.stringify([
              group.key,
              group.rows.map((x) => [x.draft_id, x.expected_version]),
            ])}
            group={group}
            session={session}
            onOpen={onOpen}
            disabled={disabled}
          />
        ))}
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
