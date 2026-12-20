import { lazy, Suspense, useEffect, useState } from 'react';
import { api, errorMessage } from './api';
import type { PoolListResponse } from './pool-types';
import { Modal } from './AppPrimitives';
import type { Book, Session } from './types';

const Panel = lazy(() =>
  import('./ExceptionPoolWorkbench').then((m) => ({ default: m.ExceptionPoolPanel })),
);
export type PoolBook = Pick<Book, 'id' | 'company_id' | 'period'>;

type Related = {
  session: Session;
  companyId?: string;
  kind: 'case' | 'document' | 'intelligence';
  sourceId: string;
};

// Load on user demand only. One business event may have several independent findings.
export function PoolSourceLink(props: Related) {
  const [open, setOpen] = useState('');
  const { session, companyId, sourceId, kind } = props;
  if (!companyId || !sourceId) return null;
  const key = [session.scope_key, companyId, kind, sourceId].join(':');
  return (
    <>
      <button type="button" className="dw-button ep-link" onClick={() => setOpen(key)}>
        查看关联异常
      </button>
      {open === key && (
        <Modal title="关联异常" onClose={() => setOpen('')}>
          <div className="ep ep-source">
            <RelatedItems key={key} {...props} />
            <button type="button" className="dw-button" onClick={() => setOpen('')}>
              返回原记录
            </button>
          </div>
        </Modal>
      )}
    </>
  );
}

function RelatedItems({ session, companyId, kind, sourceId }: Related) {
  const [page, setPage] = useState<PoolListResponse | null>(null);
  const [offset, setOffset] = useState(0);
  const [selection, setSelection] = useState(0);
  const [error, setError] = useState('');
  useEffect(() => {
    const c = new AbortController();
    setPage(null);
    setSelection(0);
    setError('');
    const query = new URLSearchParams({
      company_id: companyId!,
      source_type: kind,
      source_id: sourceId,
      offset: String(offset),
    });
    api<PoolListResponse>('/exception-pool?' + query, session, { signal: c.signal, force: true })
      .then((data) => {
        if (!c.signal.aborted) setPage(data);
      })
      .catch((error: unknown) => {
        if (!c.signal.aborted) setError(errorMessage(error));
      });
    return () => c.abort();
  }, [session, companyId, sourceId, kind, offset]);
  if (error) return <p role="alert">{error}</p>;
  if (!page) return <p role="status">正在查找关联异常…</p>;
  const item = page.items[selection];
  if (!item || item.company_id !== companyId || item.firm_id !== session.firm_id)
    return <p role="status">暂未找到可查看的关联异常。如尚未汇总，请在异常池同步来源。</p>;
  return (
    <>
      {page.total > 1 && (
        <div className="ep-actions">
          <select
            aria-label="选择关联异常"
            value={selection}
            onChange={(e) => setSelection(Number(e.target.value))}
          >
            {page.items.map((row, index) => (
              <option key={row.id} value={index}>
                {row.title} · {row.status_label}
              </option>
            ))}
          </select>
          {offset > 0 && (
            <button
              type="button"
              className="dw-button"
              onClick={() => setOffset(offset - page.limit)}
            >
              上一页
            </button>
          )}
          {offset + page.limit < page.total && (
            <button
              type="button"
              className="dw-button"
              onClick={() => setOffset(offset + page.limit)}
            >
              下一页
            </button>
          )}
        </div>
      )}
      <Suspense fallback={<p role="status">正在打开异常…</p>}>
        <Panel
          key={item.id}
          session={session}
          book={{ id: item.book_id ?? '', company_id: companyId, period: '' }}
          directId={item.id}
        />
      </Suspense>
    </>
  );
}

export function PoolItemLink({
  session,
  book,
  itemId,
}: {
  session: Session;
  book?: PoolBook;
  itemId?: string | null;
}) {
  const [opened, setOpened] = useState('');
  if (!itemId || !book?.id || !book.company_id) return null;
  const key = [session.scope_key, book.id, itemId].join(':');
  return (
    <>
      <button type="button" className="dw-button ep-link" onClick={() => setOpened(key)}>
        查看异常处理
      </button>
      {opened === key ? (
        <Modal title="异常处理" onClose={() => setOpened('')}>
          <div className="ep ep-source">
            <Suspense fallback={<p role="status">正在打开异常…</p>}>
              <Panel key={key} session={session} book={book} directId={itemId} />
            </Suspense>
            <button type="button" className="dw-button" onClick={() => setOpened('')}>
              返回原记录
            </button>
          </div>
        </Modal>
      ) : null}
    </>
  );
}
