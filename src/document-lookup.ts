import type { DocumentsJumpTarget } from './documents-types';

export interface NumberMatch {
  document_id: string;
  document_no: string;
  company_id: string;
  company_name: string;
  book_id: string;
  book_name: string;
  period: string;
  version: number;
  status_label: string;
  type_label: string;
}

export function parseLookupNumber(query: string): string | null {
  const match = /^(?:记-)?(2[0-9]{3}(?:0[1-9]|1[0-2])-[0-9]{4,18})$/.exec(
    query.trim().replace(/－/g, '-'),
  );
  return match ? '记-' + match[1] : null;
}

export function documentJump(row: NumberMatch): DocumentsJumpTarget {
  return {
    section: 'documents',
    documentId: row.document_id,
    companyId: row.company_id,
    bookId: row.book_id,
    period: row.period,
    version: String(row.version),
  };
}
