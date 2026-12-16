/**
 * E6 印花税闭环：合同台账 → 税目映射（引用政策库印花税条目） → 计提底稿 →
 * 申报/缴款回执人工登记 → 差异比对 → 计提凭证（手工凭证复核申请）。
 *
 * 本文件只包含展示用类型、标签与查询工具，不含任何法定税率或税目表。
 * 税率与政策依据一律来自服务端版本化政策库与确定性印花税引擎。
 */

export type StampDutyTab =
  | 'overview'
  | 'mappings'
  | 'contracts'
  | 'runs'
  | 'records'
  | 'reconciliation'
  | 'voucher';

export const stampDutyTabs: readonly { id: StampDutyTab; label: string }[] = [
  { id: 'overview', label: '闭环概览' },
  { id: 'mappings', label: '税目映射' },
  { id: 'contracts', label: '合同台账' },
  { id: 'runs', label: '计提底稿' },
  { id: 'records', label: '申报缴纳登记' },
  { id: 'reconciliation', label: '差异比对' },
  { id: 'voucher', label: '计提凭证' },
];

export const stampDutyBoundaryNotice =
  '印花税闭环仅用于内部合同台账、计提底稿、申报/缴款回执登记与差异核对：本系统不连接电子税局、不代申报、不代缴款、不生成或伪造回执；申报与缴款回执只能由人工登记并核对。合同类型到印花税税目的映射只引用本公司政策库中经人工确认的印花税政策条目及其版本，模型不决定税目或税率、不计算税额；计提金额仅由现有确定性印花税引擎按合同金额（分）与政策税率（万分比）逐分计算。底稿复核需独立复核人，计提凭证沿用既有手工凭证复核与过账链路，不自动审批、不自动过账；合同仅作废不删除，底稿、回执、比对与凭证关联只追加、不覆盖。';

export const stampDutyRecordNotice =
  '回执由人工登记，只追加、不修改、不删除；系统不连接电子税局、不代申报、不代缴，也不校验回执真伪。请人工完成申报或缴款后如实登记；已登记回执不可修改或删除，如需更正请追加新的回执记录。';

export const stampDutyVoucherNotice =
  '计提凭证沿用既有手工凭证复核与过账链路：本页仅生成待独立复核的手工凭证申请，不审批、不过账；需由非制单人的复核人批准，并由有权人员手工过账后凭证才进入账簿。';

export const stampDutySyntheticReminder =
  '请仅使用合成或已脱敏合同数据核对流程，不要录入真实客户合同原件或敏感信息；合同台账只保存编号、类型、对方、金额、签订日期等核对要素。';

export const stampDutyRecordTypeLabels: Record<string, string> = {
  filing: '申报回执',
  payment: '缴款回执',
};

export const stampDutyDifferenceLabels: Record<string, string> = {
  filing_missing: '未登记申报回执',
  filing_amount_diff: '申报金额与底稿不一致',
  payment_missing: '未登记缴款回执',
  payment_amount_diff: '缴款金额与底稿不一致',
  run_total_mismatch: '底稿合计复算不一致',
  contract_ledger_changed: '合同台账在底稿后发生变动',
};

export const stampDutyRunStatusLabels: Record<string, string> = {
  draft: '草稿（待复核）',
  reviewed: '已复核',
};

export const stampDutyRequestStatusLabels: Record<string, string> = {
  pending: '待独立复核',
  approved: '已批准待过账',
  rejected: '已驳回',
  posted: '已过账',
};

export const stampDutyMappingStatusLabels: Record<string, string> = {
  active: '当前版本',
  superseded: '已替代',
};

export const stampDutyEffectiveLabels: Record<string, string> = {
  effective: '有效',
  not_yet: '未生效',
  ended: '已失效',
  unknown: '—',
};

export function stampDutyQuery(
  params: Record<string, string | number | undefined | null>,
): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null) continue;
    const text = String(value);
    if (text === '') continue;
    search.append(key, text);
  }
  return search.toString();
}

export function isStampDutyPeriod(value: string): boolean {
  return /^(20\d{2})-(0[1-9]|1[0-2])$/.test(value);
}

export function isStampDutyDate(value: string): boolean {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
  if (!match) return false;
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  if (month < 1 || month > 12 || day < 1) return false;
  const last = new Date(Date.UTC(year, month, 0)).getUTCDate();
  return day <= last;
}

export function stampDutyMoneyText(cents: number | null | undefined): string {
  if (cents === null || cents === undefined) return '—';
  if (!Number.isFinite(cents)) return '—';
  const value = Math.round(cents);
  const sign = value < 0 ? '-' : '';
  const abs = Math.abs(value);
  const whole = Math.floor(abs / 100)
    .toString()
    .replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  const fraction = String(abs % 100).padStart(2, '0');
  return `${sign}${whole}.${fraction}`;
}

export function stampDutyRateText(rateText: string, rateBp: number): string {
  if (rateText) return `${rateText}%`;
  return `${rateBp / 100}%`;
}

export type StampDutyScope = {
  book_id: string;
  firm_id: string;
  company_id: string;
  period: string;
  period_status: string;
  permissions: {
    edit: boolean;
    review: boolean;
    export: boolean;
    manage: boolean;
    pay: boolean;
  };
};

export type StampDutyCatalogRecordType = {
  code: string;
  label: string;
  description: string;
};

export type StampDutyCatalogDifference = {
  code: string;
  label: string;
  blocking: boolean;
  description: string;
};

export type StampDutyCatalog = {
  boundary: string;
  record_types: StampDutyCatalogRecordType[];
  difference_codes: StampDutyCatalogDifference[];
  flows: string[];
  scope: StampDutyScope;
};

export type StampDutyPolicySnapshot = {
  entry_id: string;
  kind: string;
  kind_label: string;
  code: string;
  name: string;
  version_no: number;
  rate_bp: number;
  rate_text: string;
  basis: string;
  authority: string;
  source_ref: string;
  fingerprint: string;
};

export type StampDutyPolicyOption = {
  id: string;
  kind: string;
  code: string;
  name: string;
  version_no: number;
  rate_bp: number;
  rate_text: string;
  basis: string;
  authority: string;
  source_ref: string;
  effective_from: string;
  effective_to: string | null;
  status: string;
  usable: boolean;
  effective_as_of?: string | null;
};

export type StampDutyMapping = {
  id: string;
  book_id: string;
  contract_type: string;
  version_no: number;
  effective_from: string;
  effective_to: string | null;
  status: string;
  status_label: string;
  effective_as_of: string | null;
  reason: string;
  fingerprint: string;
  created_by: string;
  created_at: string;
  closed_by: string | null;
  closed_at: string | null;
  policy_ref: Record<string, unknown> & { missing_in_library?: boolean };
  policy_snapshot: StampDutyPolicySnapshot;
  policy_matches_library: boolean;
};

export type StampDutyMappingsResponse = {
  scope: StampDutyScope;
  period: string;
  mappings: StampDutyMapping[];
  can_manage: boolean;
  policy_library_note: string;
};

export type StampDutyActiveMappingBrief = {
  id: string;
  contract_type: string;
  version_no: number;
  policy_entry_id: string;
  policy_code: string;
};

export type StampDutyMappingOptionsResponse = {
  scope: StampDutyScope;
  period: string;
  entries: StampDutyPolicyOption[];
  active_mappings: StampDutyActiveMappingBrief[];
};

export type StampDutyContract = {
  id: string;
  book_id: string;
  period: string;
  contract_no: string;
  contract_type: string;
  counterparty: string;
  amount_cents: number;
  amount: string;
  signed_on: string;
  note: string;
  status: string;
  status_label: string;
  void_reason: string;
  voided_by: string | null;
  voided_at: string | null;
  fingerprint: string;
  created_by: string;
  created_at: string;
};

export type StampDutyContractsResponse = {
  scope: StampDutyScope;
  period: string;
  contracts: StampDutyContract[];
  summary: {
    active_count: number;
    active_amount_cents: number;
    active_amount: string;
    void_count: number;
  };
  can_edit: boolean;
};

export type StampDutyRunSummary = {
  id: string;
  book_id: string;
  period: string;
  version_no: number;
  status: string;
  status_label: string;
  contract_count: number;
  total_cents: number;
  total: string;
  source_digest: string;
  fingerprint: string;
  reason: string;
  created_by: string;
  created_at: string;
  reviewed_by: string | null;
  reviewed_at: string | null;
  review_note: string;
};

export type StampDutyRunLine = {
  key: string;
  contract_no: string;
  contract_type: string;
  counterparty: string;
  contract_amount_cents: number;
  rate_bp: number;
  amount_cents: number;
  mapping_id: string;
  mapping_version_no: number;
  policy_entry_id: string;
  policy_code: string;
  policy_name: string;
  policy_version_no: number;
};

export type StampDutyRecord = {
  id: string;
  book_id: string;
  period: string;
  run_id: string;
  run_version_no: number;
  run_fingerprint: string;
  record_type: string;
  record_type_label: string;
  external_ref: string;
  occurred_on: string;
  amount_cents: number;
  amount: string;
  note: string;
  created_by: string;
  created_at: string;
  note_hint?: string;
};

export type StampDutyDifference = {
  code: string;
  label: string;
  blocking: boolean;
  message: string;
  expected_cents: number | null;
  registered_cents: number | null;
  difference_cents: number | null;
};

export type StampDutyReconciliation = {
  id: string;
  book_id: string;
  period: string;
  version_no: number;
  run_id: string;
  run_version_no: number;
  run_fingerprint: string;
  filing_count: number;
  filing_total_cents: number;
  filing_total: string;
  payment_count: number;
  payment_total_cents: number;
  payment_total: string;
  filings_sha256: string;
  difference_count: number;
  blocking_count: number;
  status: string;
  status_label: string;
  content_sha256: string;
  created_by: string;
  created_at: string;
  differences: StampDutyDifference[];
};

export type StampDutyVoucherLink = {
  id: string;
  book_id: string;
  period: string;
  run_id: string;
  run_version_no: number;
  run_fingerprint: string;
  command_key: string;
  request_id: string;
  total_cents: number;
  total: string;
  created_by: string;
  created_at: string;
  request_status: string | null;
  request_status_label: string;
  posted_voucher_id: string | null;
};

export type StampDutyManualRequest = {
  id: string;
  book_id?: string;
  status?: string;
  version?: number;
  prepared_by?: string;
  policy_version?: number;
  independent?: boolean;
  [key: string]: unknown;
};

export type StampDutyRunDetail = StampDutyRunSummary & {
  lines: StampDutyRunLine[];
  policy_refs: Record<string, unknown>[];
  snapshot: {
    contracts: Record<string, unknown>[];
    mappings: Record<string, unknown>[];
    engine: Record<string, unknown> | null;
  };
  independent_review_required: boolean;
  filings: StampDutyRecord[];
  reconciliations: StampDutyReconciliation[];
  voucher_link: StampDutyVoucherLink | null;
  scope: StampDutyScope;
  latest_reviewed_version: number | null;
  can_review: boolean;
  can_edit: boolean;
  can_register: boolean;
  can_reconcile: boolean;
  can_voucher: boolean;
};

export type StampDutyOverview = {
  scope: StampDutyScope;
  period: string;
  boundary: string;
  record_types: StampDutyCatalogRecordType[];
  difference_codes: StampDutyCatalogDifference[];
  mappings: {
    active_count: number;
    contract_types: {
      contract_type: string;
      mapping_id: string;
      version_no: number;
      effective_from: string;
      effective_to: string | null;
      policy_entry_id: string;
      policy_code: string;
      policy_name: string;
      policy_version_no: number;
      rate_bp: number;
      rate_text: string;
      mapping_status: string;
    }[];
  };
  contracts: {
    total_count: number;
    active_count: number;
    void_count: number;
    active_amount_cents: number;
    active_amount: string;
  };
  runs: {
    count: number;
    draft_count: number;
    reviewed_count: number;
    latest: StampDutyRunSummary | null;
    latest_reviewed: StampDutyRunSummary | null;
  };
  records: {
    filing_count: number;
    filing_total_cents: number;
    filing_total: string;
    payment_count: number;
    payment_total_cents: number;
    payment_total: string;
  };
  latest_reconciliation: StampDutyReconciliation | null;
  voucher_link: StampDutyVoucherLink | null;
  closure: {
    mapping_ready: boolean;
    missing_contract_types: string[];
    run_reviewed: boolean;
    latest_reconciliation_clean: boolean;
    voucher_requested: boolean;
  };
};

export type StampDutyRunsResponse = {
  scope: StampDutyScope;
  period: string;
  runs: StampDutyRunSummary[];
  latest_reviewed_version: number | null;
  can_edit: boolean;
  can_review: boolean;
  note: string;
};

export type StampDutyRecordsResponse = {
  scope: StampDutyScope;
  period: string;
  records: StampDutyRecord[];
  can_edit: boolean;
  note: string;
};

export type StampDutyReconciliationsResponse = {
  scope: StampDutyScope;
  period: string;
  reconciliations: StampDutyReconciliation[];
  can_edit: boolean;
};

export type StampDutyVoucherLinkResponse = {
  link: StampDutyVoucherLink;
  request: StampDutyManualRequest;
  run: StampDutyRunDetail;
  posted: false;
  replayed: boolean;
  note: string;
};
