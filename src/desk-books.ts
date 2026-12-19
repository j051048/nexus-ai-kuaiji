import { api } from './api';
import type { Session, Book, Workbench } from './types';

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

export async function deskBooks(
  session: Session,
  company: string,
  period: string,
  signal: AbortSignal,
  editable = false,
) {
  const options: Book[] = [];
  for (let offset = 0; ;) {
    const result = await api<Workbench>('/workbench?limit=100&offset=' + offset, session, {
      force: true,
      signal,
    });
    options.push(
      ...result.books.filter(
        (b) =>
          (!editable || b.permissions.edit) &&
          (!company || company === b.company_id) &&
          (!period || period === b.period),
      ),
    );
    if (!result.pagination?.has_more || !result.books.length) break;
    offset += result.books.length;
  }
  return options;
}
