type BookScope = { id: string; company_id?: string | null; period: string };
export type TplusTarget = {
  tab: 'receipts' | 'recon';
  id?: string;
  version?: number;
};

function matches(q: URLSearchParams, book: BookScope, selectors: string[]) {
  return (
    !!book.company_id &&
    q.get('book') === book.id &&
    q.get('company') === book.company_id &&
    q.get('period') === book.period &&
    ['book', 'company', 'period', ...selectors].every((key) => q.getAll(key).length <= 1)
  );
}

export function readSettlementTarget(book: BookScope, search: string) {
  const q = new URLSearchParams(search);
  const keys = ['bank_source', 'settlement_source'];
  if (!keys.some((name) => q.has(name))) return null;
  if (
    !matches(q, book, keys) ||
    keys.some((name) => q.has(name) && !/^[\w:-]{1,160}$/.test(q.get(name) ?? ''))
  )
    return 'invalid';
  return { bank: q.get('bank_source'), business: q.get('settlement_source') };
}

/** Selectors only. Access to the actual business record is always checked by its API. */
export function readTplusTarget(book: BookScope, search: string): TplusTarget | 'invalid' | null {
  const q = new URLSearchParams(search);
  if (!['tplus_tab', 'tplus_id', 'tplus_version'].some((key) => q.has(key))) return null;
  const tab = q.get('tplus_tab');
  if (
    (tab !== 'receipts' && tab !== 'recon') ||
    q.get('ledger_tab') !== 'tplus' ||
    !matches(q, book, ['ledger_tab', 'tplus_tab', 'tplus_id', 'tplus_version'])
  )
    return 'invalid';
  if (!q.has('tplus_id') && !q.has('tplus_version')) return { tab };
  const id = q.get('tplus_id') ?? '';
  const version = q.get('tplus_version') ?? '';
  if (!/^[\w-]{1,128}$/.test(id) || !/^[1-9]\d{0,9}$/.test(version)) return 'invalid';
  return { tab, id, version: Number(version) };
}
