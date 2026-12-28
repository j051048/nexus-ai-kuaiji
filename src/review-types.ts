import type { ReviewResponsibilityData } from './review-policy';
import type { JournalLine, Pagination } from './types';

export interface ReviewSelection {
  book_id: string;
  draft_id: string;
  expected_version: number;
}
interface OriginalSheetSource {
  original_sheet?: { envelope_id: string; group_index: number };
}
export interface ReviewPending extends ReviewSelection, OriginalSheetSource {
  company_id: string;
  company_name: string;
  book_name: string;
  period: string;
  template: string;
  risk: 'high' | 'medium' | 'low';
  risk_reasons: string[];
  risk_rule_version: string;
  risk_legacy: 'basic_exception' | 'basic_clear';
  issue_count: number;
  description: string;
  source_date: string;
  source_amount: string;
}
export interface ReviewList {
  items: ReviewPending[];
  companies: { id: string; name: string }[];
  pagination: Pagination;
  risk_scope: string;
}
export interface ReviewSnapshot extends ReviewSelection, OriginalSheetSource {
  posting_preview?: import('./review-policy').FormalPosting | null;
  review_responsibility?: ReviewResponsibilityData;
  company_id: string;
  company_name: string;
  book_name: string;
  period: string;
  template: string;
  fact_version: number | null;
  source_amount: string;
  source_date: string;
  description: string;
  evidence_ref: string;
  lines: JournalLine[];
  issues: string[];
  ready: boolean;
  review_fingerprint: string;
}
export interface ReviewPreview {
  id: string;
  expires_at: string;
  items: ReviewSnapshot[];
  ready_count: number;
  blocked_count: number;
}
export interface ReviewReceipt {
  can_freeze?: boolean;
  id: string;
  preview_id: string;
  status: 'completed' | 'partial' | 'failed';
  approved_count: number;
  failed_book_count: number;
  results: {
    book_id: string;
    company_name: string;
    book_name: string;
    status: 'succeeded' | 'failed';
    approved_ids: string[];
    error: string | null;
  }[];
}
