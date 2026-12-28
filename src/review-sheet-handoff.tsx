import { useEffect, useRef, useState } from 'react';
import { api, ApiError, errorMessage } from './api';
import { Modal } from './AppPrimitives';
import type { ReviewPreview, ReviewReceipt } from './review-types';
import type { Session } from './types';

export function sheetFreezeCommand(preview: ReviewPreview, receipt: ReviewReceipt) {
  const result = receipt.results[0];
  const first = preview.items[0];
  if (
    receipt.can_freeze !== true ||
    !receipt.id ||
    receipt.preview_id !== preview.id ||
    receipt.status !== 'completed' ||
    receipt.failed_book_count !== 0 ||
    receipt.results.length !== 1 ||
    result.status !== 'succeeded' ||
    !result.book_id ||
    !first?.original_sheet?.envelope_id ||
    preview.blocked_count !== 0 ||
    preview.ready_count !== preview.items.length ||
    receipt.approved_count !== preview.items.length ||
    result.approved_ids.length !== preview.items.length
  )
    return null;
  const ids = new Set(result.approved_ids);
  for (const row of preview.items) {
    if (
      !row.ready ||
      row.template !== 'original_sheet' ||
      row.book_id !== result.book_id ||
      row.company_id !== first.company_id ||
      row.period !== first.period ||
      row.original_sheet?.envelope_id !== first.original_sheet.envelope_id ||
      !ids.delete(row.draft_id)
    )
      return null;
  }
  return {
    bookId: result.book_id,
    body: { draft_ids: [...result.approved_ids], idempotency_key: 'sheet-review:' + receipt.id },
  };
}

export function SheetHandoff({
  preview,
  receipt,
  session,
  onBusyChange,
  onChanged,
}: {
  preview: ReviewPreview;
  receipt: ReviewReceipt;
  session: Session;
  onBusyChange: (value: boolean) => void;
  onChanged?: () => void;
}) {
  const command = sheetFreezeCommand(preview, receipt);
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [filename, setFilename] = useState('');
  const [error, setError] = useState('');
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);
  if (!command) return null;
  const count = command.body.draft_ids.length;
  const first = preview.items[0];
  async function freeze() {
    if (!command || !confirming || request.current) return;
    const controller = new AbortController();
    request.current = controller;
    const timer = window.setTimeout(() => controller.abort(), 30000);
    setBusy(true);
    onBusyChange(true);
    try {
      const value = await api<{ id: string; count: number; filename: string }>(
        '/books/' + encodeURIComponent(command.bookId) + '/exports/freeze',
        session,
        { method: 'POST', body: command.body, signal: controller.signal },
      );
      if (!value?.id || !value.filename || value.count !== count || 'csv' in value)
        throw new Error();
      setFilename(value.filename);
      onChanged?.();
    } catch (failure) {
      setError(
        failure instanceof ApiError && failure.status < 500
          ? errorMessage(failure)
          : '冻结结果尚未确认，请联系档案员核对导出记录，勿重复提交。',
      );
    } finally {
      window.clearTimeout(timer);
      setBusy(false);
      setConfirming(false);
      onBusyChange(false);
    }
  }
  if (error) return <p role="alert">{error}</p>;
  if (filename)
    return (
      <p role="status">
        已冻结 {count} 张凭证 · {filename}。请交档案员在「导出记录」下载。
      </p>
    );
  return (
    <>
      <button
        className="button primary"
        type="button"
        disabled={busy}
        onClick={() => setConfirming(true)}
      >
        冻结交档案岗（{count} 张）
      </button>
      {confirming && (
        <Modal
          title="冻结交接"
          subtitle={[first.company_name, first.book_name, first.period].join(' · ')}
          busy={busy}
          onClose={() => setConfirming(false)}
        >
          <p>
            只冻结本次已复核的 {count}{' '}
            张原表汇总凭证，交由档案员下载。本账号不下载文件。冻结后无法直接撤销。
          </p>
          <button
            type="button"
            className="button primary"
            disabled={busy}
            onClick={() => void freeze()}
          >
            {busy ? '正在冻结…' : '确认冻结交接'}
          </button>
          <button
            type="button"
            className="button secondary"
            disabled={busy}
            onClick={() => setConfirming(false)}
          >
            取消
          </button>
        </Modal>
      )}
    </>
  );
}
