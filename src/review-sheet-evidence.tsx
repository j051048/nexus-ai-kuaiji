import { DecisionBasis, type Basis } from './DecisionBasis';
import { useState } from 'react';
import { api } from './api';
import { Modal } from './AppPrimitives';
import { formatCents, parseYuanToCents } from './money';
import type { ReviewPending, ReviewSnapshot } from './review-types';
import type { Session } from './types';
import { useScopedQuery } from './useScopedQuery';

type Item = ReviewPending | ReviewSnapshot;
type SheetEvidence = {
  basis?: Basis | null;
  book_id: string;
  draft_id: string;
  envelope_id: string;
  group_index: number;
  sheet: string;
  sha256: string;
  group: { keys: string[]; total_cents: number; lines: number[] };
  details: {
    line: number;
    date: string;
    external_id: string;
    amount_cents: number;
    contract_cents?: number;
    industry?: {
      start?: string;
      end?: string;
      months?: number;
      seq?: number;
      contract?: string;
      values: Record<string, number>;
    };
  }[];
};

function periodNumber(month: string | undefined) {
  if (!month || !/^\d{4}-(0[1-9]|1[0-2])$/.test(month)) return NaN;
  return Number(month.slice(0, 4)) * 12 + Number(month.slice(5));
}

function validPortion(row: SheetEvidence['details'][number], period: string) {
  const info = row.industry;
  const gross = row.contract_cents;
  if (gross === undefined && !info) return true;
  if (
    !info?.values ||
    gross === undefined ||
    !Number.isSafeInteger(gross) ||
    gross !== info.values.gross
  )
    return false;
  const months = periodNumber(info.end) - periodNumber(info.start) + 1;
  const seq = periodNumber(period) - periodNumber(info.start) + 1;
  if (
    months !== info.months ||
    seq !== info.seq ||
    months < 1 ||
    months > 120 ||
    gross < months ||
    seq < 1 ||
    seq > months
  )
    return false;
  const regular = Math.floor(gross / months);
  const prior = regular * (seq - 1);
  const current = seq === months ? gross - prior : regular;
  return (
    row.amount_cents === current &&
    info.values.current === current &&
    info.values.prior === prior &&
    info.values.remaining === gross - prior - current
  );
}

export function validSheetEvidence(value: SheetEvidence, item: Item) {
  const source = item.original_sheet;
  if (
    !source ||
    item.template !== 'original_sheet' ||
    value?.book_id !== item.book_id ||
    value.draft_id !== item.draft_id ||
    value.envelope_id !== source.envelope_id ||
    value.group_index !== source.group_index ||
    !/^[a-f0-9]{64}$/.test(value.sha256) ||
    typeof value.sheet !== 'string' ||
    !Array.isArray(value.group?.keys) ||
    !value.group.keys.length ||
    !value.group.keys.every((key) => typeof key === 'string' && key.trim()) ||
    !Number.isSafeInteger(value.group.total_cents) ||
    BigInt(value.group.total_cents) !== parseYuanToCents(item.source_amount) ||
    !Array.isArray(value.group.lines) ||
    !Array.isArray(value.details) ||
    !value.details.length ||
    value.details.length !== value.group.lines.length
  )
    return false;
  const lines = new Set(value.group.lines);
  let sum = 0n;
  for (const row of value.details) {
    if (
      !Number.isSafeInteger(row?.line) ||
      row.line <= 0 ||
      !lines.delete(row.line) ||
      typeof row.external_id !== 'string' ||
      typeof row.date !== 'string' ||
      !row.date.startsWith(item.period + '-') ||
      !Number.isSafeInteger(row.amount_cents) ||
      !validPortion(row, item.period)
    )
      return false;
    sum += BigInt(row.amount_cents);
  }
  return sum === BigInt(value.group.total_cents);
}

function EvidenceDialog({
  session,
  item,
  groupNavigation,
  onClose,
}: {
  session: Session;
  item: Item;
  groupNavigation: React.ReactNode;
  onClose: () => void;
}) {
  const [offset, setOffset] = useState(0);
  const size = 30;
  const { data, loading, error } = useScopedQuery(
    async (signal) => {
      const path =
        '/fsc/books/' +
        encodeURIComponent(item.book_id) +
        '/original-sheet/evidence/' +
        encodeURIComponent(item.draft_id);
      const value = await api<SheetEvidence>(path, session, { force: true, signal });
      if (!validSheetEvidence(value, item))
        throw new Error('原表明细与本组凭证不一致，请刷新后核对。');
      return value;
    },
    JSON.stringify([session.scope_key, item.book_id, item.draft_id, item.expected_version]),
  );
  return (
    <Modal
      title="原表明细"
      subtitle={[item.company_name, item.book_name, item.period].join(' · ')}
      onClose={onClose}
      error={error}
    >
      <div className="review-sheet-details">
        {loading && <p role="status">正在核对原表…</p>}
        {data && (
          <>
            <strong>
              {data.group.keys.join(' · ')} · {data.details.length} 行 ·{' '}
              {formatCents(BigInt(data.group.total_cents), { currency: true })}
            </strong>
            <p>
              {data.sheet || '原表'} · 第 {data.group_index + 1} 组
            </p>
            <DecisionBasis
              historical
              basis={data.basis}
              bookId={item.book_id}
              period={item.period}
            />
            {groupNavigation}
            <table aria-label="原表分组明细">
              <thead>
                <tr>
                  <th>原行</th>
                  <th>日期 / 单号</th>
                  <th>{data.details[0].industry ? '本期确认（元）' : '金额（元）'}</th>
                </tr>
              </thead>
              <tbody>
                {data.details.slice(offset, offset + size).map((row) => (
                  <tr key={row.line}>
                    <td>第 {row.line} 行</td>
                    <td>
                      {row.date}
                      <br />
                      {row.external_id}
                      {row.industry && row.contract_cents !== undefined && (
                        <>
                          <br />
                          {row.industry.contract} {row.industry.start} 至 {row.industry.end}
                          <br />
                          合同额 {formatCents(BigInt(row.contract_cents))} · 前期计划{' '}
                          {formatCents(BigInt(row.industry.values.prior))} · 剩余{' '}
                          {formatCents(BigInt(row.industry.values.remaining))}
                        </>
                      )}
                    </td>
                    <td>{formatCents(BigInt(row.amount_cents))}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            {data.details.length > size && (
              <div className="business-pagination">
                <button
                  type="button"
                  className="text-button"
                  disabled={!offset}
                  onClick={() => setOffset(offset - size)}
                >
                  上一页
                </button>
                第 {offset / size + 1} / {Math.ceil(data.details.length / size)} 页
                <button
                  type="button"
                  className="text-button"
                  disabled={offset + size >= data.details.length}
                  onClick={() => setOffset(offset + size)}
                >
                  下一页
                </button>
              </div>
            )}
            <details>
              <summary>核对文件指纹</summary>
              <code>{data.sha256}</code>
            </details>
          </>
        )}
      </div>
    </Modal>
  );
}

export function SheetEvidenceButton({
  session,
  item,
  items = [item],
}: {
  session: Session;
  item: Item;
  items?: readonly Item[];
}) {
  const [open, setOpen] = useState<Item | null>(null);
  if (item.template !== 'original_sheet' || !item.original_sheet) return null;
  // Only the current authorised page (or preview) of this exact source is navigable.
  const groups = open
    ? items
        .filter(
          (row) =>
            row.template === 'original_sheet' &&
            row.company_id === item.company_id &&
            row.book_id === item.book_id &&
            row.period === item.period &&
            row.original_sheet?.envelope_id === item.original_sheet?.envelope_id,
        )
        .sort((a, b) => a.original_sheet!.group_index - b.original_sheet!.group_index)
    : [];
  const index = groups.findIndex(
    (row) =>
      row.draft_id === open?.draft_id &&
      row.expected_version === open.expected_version &&
      row.original_sheet?.group_index === open.original_sheet?.group_index,
  );
  const current = groups[index];
  return (
    <>
      <button type="button" className="text-button review-sheet-open" onClick={() => setOpen(item)}>
        查看原表明细 · 第 {item.original_sheet.group_index + 1} 组
      </button>
      {open && !current && <span role="alert">原表凭证已更新，请重新核对。</span>}
      {current && (
        <EvidenceDialog
          key={JSON.stringify([
            session.scope_key,
            current.book_id,
            current.draft_id,
            current.expected_version,
          ])}
          session={session}
          item={current}
          onClose={() => setOpen(null)}
          groupNavigation={
            groups.length > 1 && (
              <nav aria-label="同批凭证原表核对" className="business-pagination">
                <button
                  type="button"
                  className="text-button"
                  disabled={index === 0}
                  onClick={() => setOpen(groups[index - 1])}
                >
                  上一组
                </button>
                本页同批 {index + 1} / {groups.length}
                <button
                  type="button"
                  className="text-button"
                  disabled={index === groups.length - 1}
                  onClick={() => setOpen(groups[index + 1])}
                >
                  下一组
                </button>
              </nav>
            )
          }
        />
      )}
    </>
  );
}
