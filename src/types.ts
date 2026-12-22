import type { ReviewResponsibilityData } from './review-policy';

export interface Session {
  token: string;
  mode: 'local' | 'supabase';
  firm_name: string;
  user_name: string;
  firm_id: string | null;
  user_id: string;
  role: FirmRole | null;
  scope_key: string;
}

export type FirmRole =
  'owner' | 'admin' | 'operator' | 'reviewer' | 'viewer' | 'client_employee' | 'client_member';
export type BookRole = 'editor' | 'reviewer' | 'viewer';
export type CompanyRole = 'owner' | 'admin' | 'finance' | 'employee';
export interface TransportLimits {
  max_file_bytes: number;
  max_request_bytes: number;
  max_response_bytes: number;
  direct_upload_max_bytes?: number;
}
export interface AuthConfig {
  mode: 'local' | 'supabase';
  supabase_url?: string;
  publishable_key?: string;
  personas?: { id: string; label: string }[];
  transport_limits?: TransportLimits;
  admin_requires_mfa?: boolean;
  admin_mfa_enforcement?: 'off' | 'warn' | 'enforce';
  allow_firm_signup?: boolean;
}
export interface Firm {
  id: string;
  name: string;
  role: FirmRole;
}
export interface Me {
  user: { id: string; name: string; email: string };
  firms: Firm[];
  current_firm_id: string | null;
  /** Actual memberships in the current firm; not the list of visible clients. */
  company_memberships?: { id: string; name: string; role: CompanyRole }[];
  permissions: {
    manage_firm: boolean;
    create_company: boolean;
    create_book: boolean;
    manage_admin?: boolean;
    create_firm?: boolean;
  };
  mode: 'local' | 'supabase';
}
export interface Company {
  id: string;
  name: string;
  tax_id?: string;
}
export interface Member<Role extends string> {
  user_id: string;
  name: string;
  email: string;
  role: Role;
  department_id?: string | null;
}
export interface BookPermissions {
  edit: boolean;
  review: boolean;
  export: boolean;
  manage: boolean;
  pay?: boolean;
  approve_payment?: boolean;
  voucher_prepare?: boolean;
  voucher_review?: boolean;
}

export interface BookChoice {
  id: string;
  name: string;
  period: string;
  /** OPT04 账套用途：rehearsal 演练账套 / formal 正式账套（历史与未标识按正式处理）。 */
  purpose?: 'formal' | 'rehearsal' | string;
  period_status?: 'open' | 'closed';
  company_id?: string;
  company_name?: string;
  permissions: BookPermissions;
}

export interface Book extends BookChoice {
  pending_count: number;
  exception_count: number;
  approved_count: number;
}

export interface Workbench {
  books: Book[];
  stats: Pick<Book, 'pending_count' | 'exception_count' | 'approved_count'> & {
    book_count: number;
  };
  pagination?: Pagination;
}

export interface Pagination {
  limit: number;
  offset: number;
  total: number;
  has_more: boolean;
}

export interface SourceRow {
  external_id: string;
  date: string;
  description: string;
  counterparty: string;
  amount: string;
  direction: 'expense' | 'income';
  evidence_ref: string;
  stable_transaction_id?: string;
}

export interface Source extends SourceRow {
  id: string;
  status: string;
}

export interface JournalLine {
  account_code: string;
  debit: string;
  credit: string;
  auxiliary_values?: Partial<
    Record<'department' | 'counterparty' | 'employee' | 'project', string>
  >;
}

export interface Draft {
  posting_preview?: import('./review-policy').FormalPosting | null;
  review_responsibility?: ReviewResponsibilityData;
  source_inactive?: boolean;
  id: string;
  source_id: string;
  description: string;
  status: 'draft' | 'approved' | 'exported';
  version: number;
  explanation: string;
  issues: string[];
  lines: JournalLine[];
  detail_loaded?: boolean;
  business_origin?: { event_id: string; submitted_version: number } | null;
}

export interface BookDetail {
  book: Book;
  accounts: {
    code: string;
    name: string;
    auxiliary_requirements?: string;
    is_leaf?: boolean;
    mapping_valid?: boolean;
  }[];
  sources: Source[];
  drafts: Draft[];
  pagination?: Pagination;
  source_pagination?: Pagination;
  source_page_ids?: string[];
}
