import { lazy, Suspense, useEffect, useState } from 'react';
import { api, errorMessage } from './api';
import { Modal } from './AppPrimitives';
import { poolSourceAction, poolTraceSummary, type PoolTrace } from './pool-types';
import { automationReasonText, type AutomationSuggestion } from './automation-types';
import type { ConnectorImportDetail } from './connectors-types';
import type { TplusBatchDetail } from './tplus-types';
import type { Session } from './types';
import type { PoolBook } from './PoolItemLink';

const CasePanel = lazy(() => import('./CasePanel').then((m) => ({ default: m.CasePanel })));
const IntelligencePanel = lazy(() =>
  import('./IntelligencePanel').then((m) => ({ default: m.IntelligencePanel })),
);
const WriteoffWorkbench = lazy(() =>
  import('./WriteoffWorkbench').then((m) => ({ default: m.WriteoffWorkbench })),
);
const ConnectorPanel = lazy(() =>
  import('./ConnectorsWorkbench').then((m) => ({ default: m.ConnectorPanel })),
);

type SourceProps = { session: Session; book: PoolBook; trace: PoolTrace };

async function readEvidence({ session, book, trace }: SourceProps, signal: AbortSignal) {
  const options = { signal, force: true };
  if (trace.trace_type === 'connector_record' && trace.import_id) {
    const data = await api<ConnectorImportDetail>(
      '/connectors/imports/' + encodeURIComponent(trace.import_id),
      session,
      options,
    );
    const row = data.rows.find((r) => r.row_number === trace.row_number);
    if (
      row &&
      data.company_id === book.company_id &&
      data.id === trace.import_id &&
      data.book_id === book.id
    ) {
      return Object.entries(row.raw).map(([key, value]) => [key, String(value)]);
    }
  } else if (trace.trace_type === 'automation' && trace.suggestion_id) {
    const data = await api<AutomationSuggestion>(
      '/automation/suggestions/' + encodeURIComponent(trace.suggestion_id),
      session,
      options,
    );
    if (data.book_id === book.id && data.id === trace.suggestion_id) {
      return [
        ['核对事项', data.title],
        ['来源', data.source_ref || '未填写'],
        ['状态', data.status_label || '待核对'],
        ['核对依据', automationReasonText(data.evidence) || '请核对原始资料'],
        ['规则编号', data.rule_id],
      ];
    }
  } else if (trace.trace_type === 'tplus_export' && trace.batch_id) {
    const data = await api<TplusBatchDetail>(
      '/tplus/export-batches/' +
        encodeURIComponent(trace.batch_id) +
        '?version=' +
        trace.batch_version,
      session,
      options,
    );
    const receipt = data.receipts.find(
      (r) => r.id === trace.receipt_id && r.batch_version === trace.batch_version,
    );
    const row = receipt?.items?.find(
      (r) => r.id === trace.record_id && r.item_key === trace.item_key,
    );
    if (
      data.batch.book_id === book.id &&
      data.batch.company_id === book.company_id &&
      receipt &&
      row
    ) {
      return [
        ['回执编号', receipt.receipt_ref],
        ['凭证或科目', row.item_key],
        ['核对结果', row.result_label],
        ['回执借方', row.reported_debit ?? '未提供'],
        ['回执贷方', row.reported_credit ?? '未提供'],
        ['回执期末余额', row.reported_closing ?? '未提供'],
        ['说明', row.note || '无'],
      ];
    }
  }
  throw new Error('来源已更新或不在当前账套，请返回复查。');
}

function Evidence({ session, book, trace }: SourceProps) {
  const [rows, setRows] = useState<string[][] | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    const c = new AbortController();
    setRows(null);
    setError('');
    readEvidence({ session, book, trace }, c.signal)
      .then((items) => {
        if (!c.signal.aborted) setRows(items);
      })
      .catch((e: unknown) => {
        if (!c.signal.aborted) setError(errorMessage(e));
      });
    return () => c.abort();
  }, [session, book, trace]);
  if (error) return <p role="alert">{error}</p>;
  return rows ? (
    <dl className="ep-meta">
      {rows.map(([k, v]) => (
        <div key={k}>
          <dt>{k}</dt>
          <dd>{v}</dd>
        </div>
      ))}
    </dl>
  ) : (
    <p role="status">正在核对原始资料…</p>
  );
}

export default function PoolSourceDialog({
  session,
  book,
  trace,
  onClose,
}: { onClose: () => void } & SourceProps) {
  const action = poolSourceAction(trace, book.id);
  const [busy, setBusy] = useState(false);
  if (!action) return null;
  return (
    <Modal title={action.text} onClose={onClose} busy={busy} subtitle={poolTraceSummary(trace)}>
      <div className="ep-source">
        <Suspense fallback={<p role="status">正在打开原始资料…</p>}>
          {trace.trace_type === 'case' && trace.case_id ? (
            <CasePanel session={session} caseId={trace.case_id} onClose={onClose} fromPool />
          ) : trace.trace_type === 'intelligence' && trace.event_id ? (
            <IntelligencePanel
              session={session}
              eventId={trace.event_id}
              fromPool
              disableProposal
              onBusyChange={setBusy}
            />
          ) : trace.trace_type === 'writeoff' ? (
            <WriteoffWorkbench
              session={session}
              bookId={book.id}
              embedded
              onBusyChange={setBusy}
              focusIssue={trace}
            />
          ) : trace.trace_type === 'connector_error' && trace.error_id ? (
            <ConnectorPanel
              session={session}
              book={book}
              focusError={trace}
              onBusyChange={setBusy}
            />
          ) : (
            <Evidence book={book} session={session} trace={trace} />
          )}
        </Suspense>
        <button type="button" className="dw-button" disabled={busy} onClick={onClose}>
          返回并复查
        </button>
      </div>
    </Modal>
  );
}
