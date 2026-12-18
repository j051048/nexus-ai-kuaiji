/**
 * E1 税务工作台 / E4 税务政策库与确定性问答 —— 前端类型、文案与纯函数。
 *
 * 边界：系统不连接电子税局、不自动申报、不代缴款、不生成或伪造回执；
 * 政策问答只引用政策库条目并给出处，模型不选择税率、不编造政策、不计算税额。
 */

export type TaxKind = 'vat' | 'surtax';
export type TaxReturnStatus = 'draft' | 'confirmed';
export type BasisStatus = 'active' | 'closed';
export type ReceiptType = 'filing' | 'payment';
export type TaxpayerType = 'all' | 'small_scale' | 'general';
export type PolicyKind =
  | 'vat_output'
  | 'surtax'
  | 'culture_fee'
  | 'agriculture_deduction'
  | 'cit_prepayment'
  | 'stamp_duty';
export type PolicyStatus = 'active' | 'superseded' | 'retired';
export type QaStatus = 'grounded' | 'refused';

export const taxKinds: readonly TaxKind[] = ['vat', 'surtax'];

export const taxKindLabels: Record<TaxKind, string> = {
  vat: '增值税',
  surtax: '附加税费',
};

export const returnStatusLabels: Record<TaxReturnStatus, string> = {
  draft: '草稿',
  confirmed: '已确认（仅本地复核，不代表已报送）',
};

export const basisStatusLabels: Record<BasisStatus, string> = {
  active: '生效中',
  closed: '已关闭',
};

export const receiptTypeLabels: Record<ReceiptType, string> = {
  filing: '申报回执',
  payment: '缴款回执',
};

export const filingCycleLabels: Record<string, string> = {
  monthly: '按月申报',
  quarterly: '按季申报',
};

export const policyKinds: readonly PolicyKind[] = [
  'vat_output',
  'surtax',
  'culture_fee',
  'agriculture_deduction',
  'cit_prepayment',
  'stamp_duty',
];

export const policyKindLabels: Record<PolicyKind, string> = {
  vat_output: '增值税（销项/征收率）',
  surtax: '附加税费',
  culture_fee: '文化事业建设费',
  agriculture_deduction: '农产品加计扣除',
  cit_prepayment: '企业所得税预缴',
  stamp_duty: '印花税',
};

export const policyStatusLabels: Record<PolicyStatus, string> = {
  active: '生效中',
  superseded: '已被新版本替代',
  retired: '已停用',
};

export const taxpayerTypeLabels: Record<TaxpayerType, string> = {
  all: '全部纳税人',
  small_scale: '小规模纳税人',
  general: '一般纳税人',
};

export const effectiveAsOfLabels: Record<string, string> = {
  effective: '所选期间生效',
  not_yet: '所选期间尚未生效',
  expired: '所选期间已过期',
};

export const varianceStatusLabels: Record<string, string> = {
  clean: '一致',
  differences: '存在差异（阻断）',
};

export const qaResultLabels: Record<string, string> = {
  policy_grounded: '已按政策库条目回答',
  policy_not_calculation: '拒答：不计算税额',
  policy_conflict_period: '拒答：期间冲突',
  policy_ambiguous_period: '拒答：期间不唯一',
  policy_missing_period: '拒答：缺少唯一期间',
  policy_conflict_taxpayer: '拒答：纳税人类型冲突',
  policy_ambiguous_taxpayer: '拒答：纳税人类型不唯一',
  policy_missing_taxpayer: '拒答：缺少纳税人类型',
  policy_missing_kind: '拒答：缺少政策类型',
  policy_ambiguous_kind: '拒答：政策类型不唯一',
  policy_missing_basis: '拒答：缺少计税依据',
  policy_not_effective: '拒答：政策条目在所选期间不生效',
  policy_conflict: '拒答：政策条目相互冲突',
  policy_ambiguous_rate: '拒答：税率不唯一',
};

/** 税务工作台边界声明（所有 E1 视图展示）。 */
export const taxBoundaryNotes: readonly string[] = [
  '系统不连接电子税局、不自动申报、不代扣缴款、不生成或伪造回执。',
  '申报回执与缴款回执只能由人工录入或导入 CSV，来源标记为 manual/import。',
  '模板行金额由已复核底稿的确定性汇总按符号映射，模型不参与税额或金额计算。',
  '申报表确认仅表示本地复核确认，不代表已向税务机关报送；申报状态恒为未报送。',
  '模板、申报口径、申报表与差异复算均按版本冻结；新版本不得与旧版本生效月份重叠。',
];

export const taxPolicyBoundaryText =
  '政策库仅保存经确认的政策条目（税率/比率、依据、文号、有效期与适用纳税人类型），' +
  '供查询、引用与确定性问答；不连接电子税局、不替代税务师或会计的适用判断，也不计算任何税额。' +
  '过期或不适用于所选期间的条目不会按现行政策回答。';

export const taxQaBoundaryText =
  '确定性问答只从本政策库及已登记的纳税人档案读取事实并给出条目出处；' +
  '期间、纳税人类型、税种或政策条目任一缺失/不唯一时明确拒答。模型不选择税率、不编造政策、不计算税额。';

/** 仅在本地渲染提示：服务端仍为最终权限与校验边界。 */
export const taxWorkbenchHints: readonly string[] = [
  '模板、口径的建立与关闭需要账套管理权限；申报表生成与回执登记需要制单权限；确认申报表需要独立复核权限。',
  '底稿→模板→申报表→回执→差异复算全链路可追溯：申报表绑定底稿版本与来源指纹、口径版本、模板版本与政策引用指纹。',
  '旧申报表可在新口径/新模板建立后继续保留；差异复算会逐项列出与当前生效依据不一致的阻断差异。',
];

export function taxQuery(
  params: Record<string, string | number | boolean | undefined | null>,
): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === '') continue;
    search.set(key, String(value));
  }
  return search.toString();
}

export function newReceiptIdempotencyKey(): string {
  const random = Math.random().toString(36).slice(2, 10);
  return `tax-receipt-${Date.now().toString(36)}-${random}`;
}

export function effectiveRangeText(from: string, to: string | null | undefined): string {
  return to ? `${from} 至 ${to}` : `${from} 起`;
}

export function policyAsOfText(asOf: string | null | undefined): string {
  return asOf ? `按期间 ${asOf} 判定` : '未指定查询期间：不判定条目是否现行';
}

export function policyEffectiveTone(asOf: string | null | undefined): 'ok' | 'danger' | 'muted' {
  if (asOf === 'effective') return 'ok';
  if (asOf === 'not_yet' || asOf === 'expired') return 'danger';
  return 'muted';
}

export function varianceTone(status: string): 'ok' | 'danger' {
  return status === 'clean' ? 'ok' : 'danger';
}

export function qaTone(status: string): 'ok' | 'danger' {
  return status === 'grounded' ? 'ok' : 'danger';
}

export function qaResultLabel(code: string | null | undefined): string {
  if (!code) return '—';
  return qaResultLabels[code] ?? code;
}

export function receiptCsvSample(returnId: string, confirmedOn: string): string {
  return [
    'return_id,receipt_type,external_ref,occurred_at,amount,note',
    `${returnId},filing,SYN-FILING-0001,${confirmedOn},30.00,人工取得合成申报回执`,
    `${returnId},payment,SYN-PAY-0001,${confirmedOn},30.00,人工取得合成缴款回执`,
  ].join('\n');
}

export function parseTemplateLines(text: string): { lines: TemplateLine[]; error: string } {
  let parsed: unknown;
  try {
    parsed = JSON.parse(text);
  } catch {
    return { lines: [], error: '模板行需为合法 JSON 数组' };
  }
  if (!Array.isArray(parsed) || parsed.length === 0) {
    return { lines: [], error: '模板行需为至少包含 1 行的 JSON 数组' };
  }
  const lines: TemplateLine[] = [];
  for (const raw of parsed) {
    if (typeof raw !== 'object' || raw === null) {
      return { lines: [], error: '模板行需为对象数组（code/label/source/sign）' };
    }
    const item = raw as Record<string, unknown>;
    const code = typeof item.code === 'string' ? item.code.trim() : '';
    const label = typeof item.label === 'string' ? item.label.trim() : '';
    const source = typeof item.source === 'string' ? item.source : '';
    const sign = item.sign === -1 ? -1 : 1;
    if (!code || !label) {
      return { lines: [], error: '模板行缺少 code 或 label' };
    }
    lines.push({ code, label, source, sign });
  }
  return { lines, error: '' };
}

export function linesJsonText(lines: TemplateLine[]): string {
  return JSON.stringify(lines, null, 2);
}

export function policyRefsText(ids: string[]): string {
  return ids.filter((item) => item.trim()).join('\n');
}

export function policyRefsToIds(text: string): string[] {
  return text
    .split(/[\s,，;；]+/)
    .map((item) => item.trim())
    .filter(Boolean);
}

// ---- response types ------------------------------------------------------

export interface TemplateLine {
  code: string;
  label: string;
  source: string;
  sign: number;
}

export interface CatalogTemplate {
  tax_kind: TaxKind;
  suggested_key: string;
  name: string;
  lines: TemplateLine[];
  total_line_code: string;
  citation: string;
}

export interface CatalogData {
  line_sources: { key: string; label: string }[];
  receipt_types: { key: string; label: string }[];
  receipt_csv_columns: string[];
  templates: CatalogTemplate[];
  variance_codes: { code: string; label: string }[];
  boundary: Record<string, string>;
  suggested_templates?: Record<string, CatalogTemplate>;
}

export interface TaxTemplate {
  id: string;
  firm_id: string;
  company_id: string;
  template_key: string;
  tax_kind: TaxKind;
  tax_kind_label: string;
  version_no: number;
  name: string;
  effective_from: string;
  effective_to: string | null;
  total_line_code: string;
  lines: TemplateLine[];
  citation: string;
  reason: string;
  fingerprint: string;
  created_by: string;
  created_at: string;
}

export interface PolicyRef {
  entry_id?: string;
  kind?: string;
  code?: string;
  name?: string;
  version_no?: number;
  rate_bp?: number;
  rate_text?: string;
  authority?: string;
  basis?: string;
  taxpayer_type?: string;
  effective_from?: string;
  effective_to?: string | null;
  fingerprint?: string;
  [key: string]: unknown;
}

export interface TaxBasis {
  id: string;
  firm_id: string;
  company_id: string;
  book_id: string;
  tax_kind: TaxKind;
  tax_kind_label: string;
  version_no: number;
  name: string;
  filing_cycle: string;
  template_id: string;
  template_key: string;
  template_version_no: number;
  template_fingerprint: string;
  policy_refs: PolicyRef[];
  applicable_from: string;
  applicable_to: string | null;
  applicable_to_recorded: boolean;
  status: BasisStatus;
  reason: string;
  fingerprint: string;
  created_by: string;
  created_at: string;
  closed_by: string | null;
  closed_at: string | null;
  close_reason: string | null;
}

export interface ReturnLine {
  code: string;
  label: string;
  source: string;
  source_label?: string;
  sign: number;
  amount_cents: number;
  amount: string;
}

export interface TaxReturn {
  id: string;
  firm_id: string;
  company_id: string;
  book_id: string;
  period: string;
  tax_kind: TaxKind;
  tax_kind_label: string;
  version_no: number;
  status: TaxReturnStatus;
  profile_id: string;
  workpaper_id: string;
  workpaper_version: number;
  workpaper_source_digest: string;
  basis_version_id: string;
  basis_version_no: number;
  basis_fingerprint: string;
  template_id: string;
  template_key: string;
  template_version_no: number;
  template_fingerprint: string;
  policy_refs: PolicyRef[];
  lines: ReturnLine[];
  line_count: number;
  total_line_code: string;
  total_cents: number;
  total: string;
  fingerprint: string;
  created_by: string;
  created_at: string;
  confirmed_by: string | null;
  confirmed_at: string | null;
  confirm_note: string | null;
  confirmed: boolean;
  filing_status: string;
}

export interface TaxReceipt {
  id: string;
  firm_id: string;
  company_id: string;
  book_id: string;
  return_id: string;
  period: string;
  tax_kind: TaxKind;
  tax_kind_label: string;
  return_version_no: number;
  return_fingerprint: string;
  receipt_type: ReceiptType;
  receipt_type_label: string;
  external_ref: string;
  occurred_at: string;
  amount_cents: number;
  amount: string;
  note: string;
  source: string;
  import_batch_id: string | null;
  created_by: string;
  created_at: string;
}

export interface ReceiptBatchError {
  row?: number;
  message?: string;
  [key: string]: unknown;
}

export interface ReceiptBatch {
  id: string;
  firm_id: string;
  company_id: string;
  book_id: string;
  filename: string;
  file_sha256: string;
  idempotency_key: string;
  row_count: number;
  receipt_count: number;
  error_count: number;
  result: { receipt_ids?: string[]; errors?: ReceiptBatchError[] };
  created_by: string;
  created_at: string;
  replayed: boolean;
}

export interface VarianceDiff {
  code: string;
  severity: string;
  message: string;
  return_value?: unknown;
  current_value?: unknown;
}

export interface TaxVariance {
  id: string;
  firm_id: string;
  company_id: string;
  book_id: string;
  period: string;
  tax_kind: TaxKind;
  tax_kind_label: string;
  version_no: number;
  return_id: string;
  return_version_no: number;
  return_fingerprint: string;
  current_workpaper_id: string | null;
  current_workpaper_version: number | null;
  current_workpaper_source_digest: string | null;
  current_basis_id: string | null;
  current_basis_version_no: number | null;
  current_template_id: string | null;
  receipts_count: number;
  receipts_sha256: string;
  lines: ReturnLine[];
  differences: VarianceDiff[];
  difference_count: number;
  blocking_count: number;
  status: 'clean' | 'differences';
  content_sha256: string;
  created_by: string;
  created_at: string;
}

export interface TaxOverview {
  book_id: string;
  company_id: string;
  period: string;
  template_count: number;
  active_bases: TaxBasis[];
  latest_returns: TaxReturn[];
  receipt_count: number;
  variance_count: number;
  boundary: Record<string, string>;
}

export interface TaxListResponse<T> {
  items: T[];
  as_of?: string | null;
  boundary?: Record<string, string>;
}

export interface PolicyCitation {
  entry_id: string;
  kind: PolicyKind;
  kind_label: string;
  code: string;
  name: string;
  version_no: number;
  rate_bp: number;
  rate_text: string;
  taxpayer_type: TaxpayerType;
  taxpayer_label: string;
  basis: string;
  authority: string;
  source_ref: string;
  effective_from: string;
  effective_to: string | null;
  status: PolicyStatus;
  fingerprint: string;
}

export interface PolicyEntry {
  id: string;
  firm_id: string;
  company_id: string;
  kind: PolicyKind;
  kind_label: string;
  code: string;
  name: string;
  version_no: number;
  rate_bp: number;
  rate_text: string;
  basis: string;
  authority: string;
  source_ref: string;
  taxpayer_type: TaxpayerType;
  taxpayer_label: string;
  effective_from: string;
  effective_to: string | null;
  effective_period_text: string;
  status: PolicyStatus;
  status_label: string;
  note: string;
  reason: string;
  fingerprint: string;
  created_by: string;
  created_at: string;
  ended_by: string | null;
  ended_at: string | null;
  effective_as_of: string | null;
  history?: PolicyEntry[];
}

export interface PolicyEntryListResponse {
  as_of: string | null;
  items: PolicyEntry[];
  kinds: { kind: PolicyKind; label: string }[];
  taxpayer_types: { value: TaxpayerType; label: string }[];
  counts: { entries: number; active_groups: number };
  boundary: string;
}

export interface PolicyQaEvent {
  object_id: string;
  result_code: string | null;
  period: string | null;
  taxpayer_type: string | null;
  kind: string | null;
  created_at: string;
  question_excerpt: string;
}

export interface PolicyReferences {
  entry: PolicyCitation;
  basis_versions: {
    id: string;
    tax_kind: string;
    tax_kind_label: string;
    version_no: number;
    name: string;
    status: string;
    applicable_from: string;
    applicable_to: string | null;
    fingerprint: string;
  }[];
  return_runs: {
    id: string;
    period: string;
    tax_kind: string;
    version_no: number;
    status: string;
    total_cents: number;
    basis_version_no: number;
    created_at: string;
  }[];
  qa_events: PolicyQaEvent[];
  qa_event_count: number;
}

export interface PolicyQaResult {
  code: string;
  status: QaStatus;
  answer: string;
  citations: PolicyCitation[];
  matched_entry: PolicyCitation | null;
  period: string | null;
  taxpayer_type: TaxpayerType | null;
  taxpayer_label: string | null;
  taxpayer_source: string | null;
  kind: PolicyKind | null;
  kind_label: string | null;
  deterministic: boolean;
  model_used: boolean;
  calculation_performed: boolean;
  disclaimer: string;
  boundary: string;
}

export interface FundSourceLine {
  id: string;
  line_date: string;
  description: string;
  amount_cents: number;
  amount: string;
  absolute_amount_cents: number;
  absolute_amount: string;
  direction: 'out' | 'in' | 'unknown';
  direction_label: string;
  direction_ok: boolean;
  direction_problem: 'inflow' | 'unknown' | 'inconsistent' | null;
  status: string;
  difference_cents: number;
  difference: string;
  matches_receipt: boolean;
  occupied: boolean;
  occupied_by_receipt_ids: string[];
  usable: boolean;
}

export interface FundSourceLines {
  book_id: string;
  period: string;
  receipt_id: string;
  external_ref: string;
  receipt_amount_cents: number;
  receipt_amount: string;
  lines: FundSourceLine[];
  line_count: number;
  matched_count: number;
  note: string;
}

/** 原流水不可用于本次缴款核验时的原因；可用时返回空字符串。 */
export function fundSourceBlockReason(line: FundSourceLine): string {
  if (line.direction_problem === 'inflow')
    return '收入方向（正数），不能证明缴款，禁止用绝对值充抵';
  if (line.direction_problem === 'unknown') return '金额为 0，方向不明，不能作为缴款资金证据';
  if (line.direction_problem === 'inconsistent') {
    return '写回方向/金额与流水不一致，请人工核对原流水';
  }
  if (line.status === 'excluded') return '流水已排除，不能作为缴款资金证据';
  if (!line.matches_receipt) return `与缴款回执金额差 ${line.difference} 元，金额不一致`;
  if (line.occupied && !line.usable) return '已被其他缴款回执占用';
  if (!line.usable) return '不可用于本次缴款核验';
  return '';
}
