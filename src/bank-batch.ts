import type { WriteoffOverview } from './writeoff-types';

export function pendingFile(data: WriteoffOverview | null, book: string, id: string) {
  const scope = data && data.book_id === book && id ? data : null;
  const receipts = (scope?.receipts ?? []).filter(
    (r) => r.source_file_id === id && r.state !== 'matched' && !r.matched_order_id,
  );
  const lines = (scope?.statement_lines ?? []).filter(
    (l) => l.source_file_id === id && l.status === 'unmatched' && !l.matched_voucher_line_id,
  );
  return { receipts, lines, count: receipts.length + lines.length };
}
