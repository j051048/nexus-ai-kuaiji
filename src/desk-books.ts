import { api } from './api';
import type { Session, Book, BookChoice, Pagination } from './types';

/** Keep the period and rehearsal warning visible even when a long name is clipped. */
export function bookOptionLabel(book: Pick<Book, 'company_name' | 'name' | 'period' | 'purpose'>) {
  const company = book.company_name?.trim();
  const suffix = '-' + book.period;
  const name = book.name.trim();
  const label =
    name.endsWith(suffix) && name.length > suffix.length ? name.slice(0, -suffix.length) : name;
  const unit =
    company && label !== company && !label.startsWith(company + '-')
      ? company + ' · ' + label
      : label;
  return book.period + (book.purpose === 'rehearsal' ? '（演练）' : '') + ' · ' + unit;
}

async function pages<T extends BookChoice>(
  session: Session,
  signal: AbortSignal,
  choices: boolean,
) {
  const options: T[] = [];
  const seen = new Set<string>();
  for (let offset = 0; ;) {
    const path = '/workbench?limit=100&offset=' + offset + (choices ? '&choices_only=true' : '');
    const result = await api<{ books: T[]; pagination?: Pagination }>(path, session, {
      force: true,
      signal,
    });
    for (const book of result.books) {
      if (seen.has(book.id)) continue;
      seen.add(book.id);
      options.push(book);
    }
    if (!result.pagination?.has_more || !result.books.length) break;
    offset += result.books.length;
  }
  return options;
}

export function bookChoices(session: Session, signal: AbortSignal) {
  return pages<BookChoice>(session, signal, true);
}

export async function deskBooks(
  session: Session,
  company: string,
  period: string,
  signal: AbortSignal,
) {
  const books = await pages<Book>(session, signal, false);
  return books.filter(
    (b) => (!company || company === b.company_id) && (!period || period === b.period),
  );
}
