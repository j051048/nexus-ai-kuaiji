import { formatCents } from './money';

export interface TaxFiling {
  id: string;
  period: string;
  kind: string;
  kind_label: string;
  status: 'filed' | 'paid';
  status_label: string;
  external_ref: string;
  occurred_at: string;
  amount_cents: number;
  evidence_note: string;
  entry_kind: 'registration' | 'correction' | 'void';
  supersedes_id: string | null;
  correction_reason: string;
  workpaper_version: number | null;
  workpaper_status: string | null;
  amount_check: string;
  current: boolean;
  attachment: {
    id: string;
    filename: string;
    sha256: string;
    size_bytes: number;
  } | null;
}

// Reject the entire list if any record is unreadable. Dropping a row can hide
// a correction or make an existing registration look like a new one.
export function parseFilings(raw: unknown, bookId?: string, period?: string): TaxFiling[] {
  const page = raw as { book_id?: unknown; period?: unknown; filings?: unknown } | null;
  if (
    !Array.isArray(page?.filings) ||
    (bookId !== undefined && page.book_id !== bookId) ||
    (period !== undefined && page.period !== period)
  ) {
    throw new Error('办理记录范围或格式异常');
  }
  const ids = new Set<string>();
  return page.filings.map((item: unknown) => {
    const row = item as Partial<TaxFiling> | null;
    const a = row?.attachment;
    if (
      !row ||
      typeof row.id !== 'string' ||
      !row.id ||
      ids.has(row.id) ||
      typeof row.period !== 'string' ||
      !/^20\d{2}-(0[1-9]|1[0-2])$/.test(row.period) ||
      (period !== undefined && row.period !== period) ||
      (row.kind !== 'vat' && row.kind !== 'surtax') ||
      (row.status !== 'filed' && row.status !== 'paid') ||
      (row.entry_kind !== 'registration' &&
        row.entry_kind !== 'correction' &&
        row.entry_kind !== 'void') ||
      typeof row.current !== 'boolean' ||
      (row.current && row.entry_kind === 'void') ||
      typeof row.external_ref !== 'string' ||
      !row.external_ref.trim() ||
      typeof row.occurred_at !== 'string' ||
      typeof row.amount_cents !== 'number' ||
      !Number.isSafeInteger(row.amount_cents) ||
      row.amount_cents < 0 ||
      (row.amount_check !== 'match' &&
        row.amount_check !== 'mismatch' &&
        row.amount_check !== 'no_workpaper') ||
      (row.workpaper_version !== null &&
        (!Number.isSafeInteger(row.workpaper_version) ||
          !row.workpaper_version ||
          row.workpaper_version < 1)) ||
      (row.workpaper_status !== null && typeof row.workpaper_status !== 'string') ||
      (row.supersedes_id !== null && typeof row.supersedes_id !== 'string') ||
      typeof row.correction_reason !== 'string' ||
      typeof row.evidence_note !== 'string' ||
      (a !== null &&
        (!a ||
          typeof a.id !== 'string' ||
          !a.id ||
          typeof a.filename !== 'string' ||
          typeof a.sha256 !== 'string' ||
          !/^[a-f0-9]{64}$/i.test(a.sha256) ||
          !Number.isSafeInteger(a.size_bytes) ||
          a.size_bytes < 1))
    ) {
      throw new Error('办理记录不完整，请重新读取');
    }
    ids.add(row.id);
    return {
      ...row,
      kind_label: row.kind === 'vat' ? '增值税' : '附加税费',
      status_label: row.status === 'paid' ? '已缴款' : '已申报',
    } as TaxFiling;
  });
}

export function formatYuan(cents: number): string {
  return formatCents(BigInt(cents));
}
