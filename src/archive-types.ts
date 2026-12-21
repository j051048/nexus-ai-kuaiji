import type { Book, BookPermissions } from './types';

export interface ArchiveBook {
  id: string;
  name: string;
  period: string;
  period_status?: 'open' | 'closed';
  company_id?: string;
  company_name?: string;
  permissions: BookPermissions;
}

export interface ArchivePackageSummary {
  id: string;
  period: string;
  version: number;
  report_id?: string;
  report_version?: number;
  manifest_sha256: string;
  created_by?: string;
  created_at?: string;
  acknowledged?: boolean;
}

export interface ArchiveView {
  id: string;
  archive_no: string;
  version: number;
  period: string;
  book_id: string;
  company_id: string;
  source_package_id: string;
  source_package_version: number;
  source_manifest_sha256: string;
  manifest_sha256: string;
  items_sha256: string;
  basis_fingerprint: string;
  item_count: number;
  missing_count: number;
  supersedes_id?: string | null;
  reason: string;
  created_by: string;
  created_at: string;
  is_current: boolean;
  status: string;
}

export interface ArchiveItem {
  ordinal: number;
  category: string;
  kind: string;
  ref_id?: string | null;
  ref_no: string;
  title: string;
  version: string;
  status: string;
  state: string;
  sha256?: string | null;
  size_bytes: number;
  missing_reason: string;
  detail: Record<string, unknown>;
  category_label?: string;
  state_label?: string;
}

export interface ArchiveCategoryCount {
  key: string;
  label: string;
  captured: number;
  missing: number;
  total: number;
}

export interface ArchiveBlocker {
  code: string;
  message: string;
}

export interface ArchiveListData {
  rehearsal?: boolean;
  synthetic_lineage?: boolean;
  book: ArchiveBook;
  period: string;
  permissions: BookPermissions;
  can_archive: boolean;
  latest_package: ArchivePackageSummary | null;
  archives: ArchiveView[];
}

export interface ArchivePreview {
  item_count: number;
  missing_count: number;
  categories: ArchiveCategoryCount[];
  missing: ArchiveItem[];
  missing_truncated: boolean;
}

export interface ArchiveReadinessData {
  recheck?: {
    archive_id: string;
    version: number;
    changed: number;
    removed: number;
    added: number;
    package_changed: boolean;
    affected_categories: string[];
  } | null;
  book: ArchiveBook;
  period: string;
  permissions: BookPermissions;
  can_archive: boolean;
  latest_package: ArchivePackageSummary | null;
  latest_archive: ArchiveView | null;
  blockers: ArchiveBlocker[];
  preview: ArchivePreview | null;
}

export interface ArchiveDetailData {
  archive: ArchiveView;
  permissions: BookPermissions;
  categories: ArchiveCategoryCount[];
  items: ArchiveItem[];
  filtered_count: number;
  total_count: number;
  state_labels: Record<string, string>;
  statement: string;
}

export interface ArchiveWorkbenchBooks {
  books: Book[];
}

export const ARCHIVE_STATEMENT_FALLBACK =
  '本归档仅冻结数据库内的清单、证据引用与哈希，不包含 PDF/A、OFD、电子签章或可信时间戳；真实格式转换与外部签章另行实施。';

export function archiveStatusLabel(status: string): string {
  if (status === 'current') return '当前版本';
  if (status === 'superseded') return '已被替代';
  return status;
}

export function archiveStateLabel(state: string): string {
  if (state === 'captured') return '已归档';
  if (state === 'missing') return '缺件';
  return state;
}

export function shortDigest(value: string | null | undefined, head = 12): string {
  if (!value) return '—';
  return value.length > head ? `${value.slice(0, head)}…` : value;
}

type ScopedBook = Pick<Book, 'company_id' | 'id' | 'period'>;

export function archiveScope(books: ScopedBook[], id: string, company: string, period: string) {
  const matching = books.filter(
    (b) =>
      (!id || b.id === id) &&
      (!company || b.company_id === company) &&
      (!period || b.period === period),
  );
  return matching.length === 1 ? matching[0].id : '';
}

export function archiveFileName(
  book: Pick<Book, 'company_name' | 'company_id' | 'name' | 'period'>,
  archive: Pick<ArchiveView, 'version' | 'archive_no'>,
) {
  const name = (book.company_name || book.name).slice(0, 48);
  return (
    [name, book.company_id, book.period, archive.archive_no, 'V' + archive.version]
      .filter(Boolean)
      .join('-')
      .replace(/[\\/:*?"<>|]/g, '_') + '.zip'
  );
}

export function archiveCreateBlocker(input: {
  rehearsal?: boolean;
  synthetic?: boolean;
  canArchive: boolean;
  hasPackage: boolean;
  hasBlockers: boolean;
  reason: string;
  confirmed: boolean;
}): string {
  if (input.rehearsal) return '演练账套仅供内部核对，不能归档或导出。';
  if (input.synthetic) return '账套包含合成工资记录，仅可核对，不能归档或导出。';
  if (!input.canArchive) return '当前账号没有该账套的归档/导出权限。';
  if (!input.hasPackage) return '本期尚无冻结的月度交付包，请先完成月结并生成交付包。';
  if (input.hasBlockers) return '存在阻断项，暂不能建立归档。';
  if (input.reason.trim().length < 3) return '请填写不少于 3 个字符的归档说明。';
  if (!input.confirmed) return '请确认归档说明属实且已核对缺件清单。';
  return '';
}

export function bookOptionLabel(
  book: Pick<Book | ArchiveBook, 'name' | 'period' | 'company_name'>,
): string {
  return [book.name, book.company_name, book.period].filter(Boolean).join(' · ');
}
