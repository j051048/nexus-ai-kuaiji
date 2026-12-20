import { useEffect, useState } from 'react';
import { api } from './api';
import type { Session } from './types';
import './import-review.css';

type Check = {
  id: string;
  kind: 'invoice' | 'bank_import' | 'bank_intake';
  source_id: string;
  state: 'queued' | 'done' | 'attention';
  summary: Partial<
    Record<
      'total' | 'manual' | 'suggested' | 'duplicates' | 'skipped' | 'waiting' | 'matched',
      number
    >
  >;
};

export function FollowupSummary({ item }: { item: Check }) {
  const s = item.summary;
  if (item.state === 'queued')
    return (
      <>
        <progress aria-label="等待自动核对" /> 已登记，等待核对。可离开本页，无需重新导入。
      </>
    );
  if (item.state === 'attention')
    return <strong>需人工核查。请核对经办权限、账期和原始批次，勿重复导入。</strong>;
  const invoice = item.kind === 'invoice';
  return (
    <>
      <strong>
        核对完成 · {invoice ? '共' : '本次核对'} {s.total} 行
      </strong>
      {invoice ? (
        <>
          <span>制单建议 {s.suggested}</span>
          <span>重复 {s.duplicates}</span>
          <span>其他未建议 {Math.max(0, (s.skipped ?? 0) - (s.duplicates ?? 0))}</span>
        </>
      ) : (
        <>
          <span>唯一候选匹配 {s.matched}</span>
          <span>待补齐 {s.waiting}</span>
        </>
      )}
      <span className={s.manual ? 'needs-review' : ''}>待核对 {s.manual}</span>
      <span>{invoice ? '未自动制单，请核对下方发票明细' : '未自动核销，请在收款核销中核对'}</span>
    </>
  );
}

export function ImportReview({
  session,
  bookId,
  sourceId,
  group,
}: {
  session: Session;
  bookId: string;
  sourceId: string;
  group: 'invoice' | 'bank';
}) {
  const [state, setState] = useState<{
    session: Session;
    query: string;
    item?: Check;
    failed?: boolean;
  }>();
  const [refresh, setRefresh] = useState(0);
  const query =
    '/automation/followups?' + new URLSearchParams({ book_id: bookId, source_id: sourceId, group });
  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    let timer: number | undefined;
    let count = 0;
    let pending = false;
    async function check() {
      if (signal.aborted || pending || document.visibilityState !== 'visible') return;
      pending = true;
      try {
        const result = await api<{ book_id: string; items: Check[] }>(query, session, {
          signal,
          force: true,
        });
        if (signal.aborted) return;
        const item = result.items[0];
        if (
          result.book_id !== bookId ||
          (item &&
            (item.source_id !== sourceId || (group === 'invoice') !== (item.kind === 'invoice')))
        )
          throw Error();
        setState({ session, query, item });
        if (item?.state === 'queued')
          timer = window.setTimeout(check, Math.min(15000, 1200 * ++count));
      } catch {
        if (!signal.aborted) setState({ session, query, failed: true });
      } finally {
        pending = false;
      }
    }
    function resume() {
      window.clearTimeout(timer);
      if (document.visibilityState === 'visible') void check();
    }
    document.addEventListener('visibilitychange', resume);
    void check();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
      document.removeEventListener('visibilitychange', resume);
    };
  }, [bookId, group, query, refresh, session, sourceId]);
  if (
    !state ||
    state.session !== session ||
    state.query !== query ||
    (!state.item && !state.failed)
  )
    return null;
  return (
    <div className="import-review" role="status" aria-label="本批自动核对">
      {state.item ? (
        <FollowupSummary item={state.item} />
      ) : (
        <>
          核对进度暂时无法读取，请勿重复导入。
          <button type="button" className="text-button" onClick={() => setRefresh((x) => x + 1)}>
            重新查询
          </button>
        </>
      )}
    </div>
  );
}
