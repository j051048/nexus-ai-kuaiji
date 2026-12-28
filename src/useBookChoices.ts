import { createContext, useContext } from 'react';
import { bookChoices } from './desk-books';
import type { BookChoice, Session } from './types';
import { useScopedQuery, type ScopedQuery } from './useScopedQuery';

export type ImportBookChoices = ScopedQuery<BookChoice[]> & {
  selectedId?: string;
  selectForImport?: (id: string | undefined) => void;
};
export const ImportBooks = createContext<ImportBookChoices | null>(null);

// The rail and the lazy import form can mount at different times. Share one
// navigation's result only. Never reuse permissions across sessions or visits.
export function useBookChoices(session: Session, enabled = true, visit = ''): ImportBookChoices {
  const shared = useContext(ImportBooks);
  const load = enabled && !shared;
  const key = load ? JSON.stringify([session.scope_key, visit]) : '';
  const query = useScopedQuery(
    async (signal) => ({
      key,
      items: load ? await bookChoices(session, signal) : [],
    }),
    key,
  );
  return (
    shared ?? {
      ...query,
      data: query.data?.key === key ? query.data.items : null,
    }
  );
}
