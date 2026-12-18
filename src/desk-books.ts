import { api } from './api';
import type { Session, Book, Workbench } from './types';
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
