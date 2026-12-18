/**
 * E2/E3/E5 只读比对与经营分析：类型、显示标签与查询参数工具。
 * 说明：本文件只做展示层定义；不含任何金额/税额计算逻辑，页面展示的金额均由服务端按分计算并返回字符串。
 */

export const analyticsTabs = [
  {
    id: 'reimbursement',
    label: '发票比对',
    hint: 'E2 进项发票池 ↔ OA 报销/审批快照/付款台账 ↔ 凭证挂账与报销链逐分比对：输出差异分类、阻断项、未挂账清单与账龄，可下钻原始发票原件与凭证。',
  },
  {
    id: 'revenue',
    label: '收入四方比对',
    hint: 'E3 业务收入（规费应收 + 租赁确认收入）↔ 账面收入 ↔ 开票 ↔ 已确认增值税申报表（仅取已确认版本，不代申报、不生成申报）四方比对与月结检查清单。',
  },
  {
    id: 'operating',
    label: '经营分析',
    hint: 'E5 按单车、驾驶员、部门、项目归集规费收入、租赁收入、成本与费用，逐分核对并支持下钻到单据/凭证；共用费用不分摊，不输出净利润。',
  },
  {
    id: 'daily',
    label: '经营日报',
    hint: 'E5 按日汇总已过账且未红冲凭证的收入、成本、费用与毛利（最多 62 天）；不计算净利润，不替代月报与结账。',
  },
] as const;

export type AnalyticsTab = (typeof analyticsTabs)[number]['id'];

export const analyticsReadOnlyNotice =
  '只读分析：不修改发票、报销单、凭证、申报表或账簿状态；金额逐分核对；按公司与期间隔离；模型不计算税额，分析结果不替代审批、入账与申报判断。';

export const analyticsDimensions = ['vehicle', 'driver', 'department', 'project'] as const;
export type AnalyticsDimension = (typeof analyticsDimensions)[number];

export const analyticsDimensionLabels: Record<AnalyticsDimension, string> = {
  vehicle: '单车',
  driver: '驾驶员',
  department: '部门',
  project: '项目',
};

export function analyticsQuery(
  params: Record<string, string | number | boolean | undefined | null>,
): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === '') continue;
    search.set(key, String(value));
  }
  return search.toString();
}

export type AnalyticsBook = {
  id: string;
  name: string;
  company_id: string;
  company_name: string;
};

export type VoucherSummary = {
  voucher_id: string;
  voucher_no: string;
  voucher_date: string;
  description: string;
  source_kind: string;
  source_id: string;
  posted_at: string | null;
};

export type AnalyticsCheckMap = Record<string, boolean>;

export const analyticsAgingLabels: Record<string, string> = {
  zero_30: '30 天内',
  days_31_60: '31–60 天',
  days_61_90: '61–90 天',
  over_90: '90 天以上',
  unknown: '日期未知',
};

export const analyticsAccrualStateLabels: Record<string, string> = {
  not_accrued: '未挂账',
  source_without_draft: '已建来源未建草稿',
  no_draft: '无草稿',
  draft_missing: '草稿缺失',
  draft_pending: '草稿待审',
  approved_unposted: '已审未过账',
  posted: '已过账',
  reversed: '已红冲',
};

export const analyticsBookingStateLabels: Record<string, string> = {
  no_draft: '无草稿',
  draft_missing: '草稿缺失',
  draft_pending: '草稿待审',
  approved_unposted: '已审未过账',
  posted: '已过账',
  reversed: '已红冲',
  no_document: '无单据',
  document_missing: '单据缺失',
  draft_absent: '无草稿',
  not_accrued: '未挂账',
  source_without_draft: '已建来源未建草稿',
};

/* ---------- E2 发票比对 ---------- */

export type E2Link = {
  record_kind: string;
  record_id: string;
  oa_event_id?: string | null;
  basis: string;
  invoice_ids: string[];
  invoice_total_cents: number;
  invoice_total: string;
  record_amount_cents: number;
  record_amount: string;
  amount_matches: boolean;
  multi_invoice: boolean;
};

export type E2Booking = {
  evidence?: { kind: string; id: string; draft_id?: string | null; voucher_id?: string | null }[];
  posted_vouchers?: string[];
  booked: boolean;
  booking_count?: number;
  accrual_state?: string;
  nets?: unknown;
  voucher?: VoucherSummary | null;
  document?: unknown;
  draft?: unknown;
};

export type E2Invoice = {
  id: string;
  batch_id: string;
  line: number;
  number: string;
  code: string;
  key: string;
  date: string | null;
  seller: string;
  seller_tax?: string;
  buyer?: string;
  buyer_tax?: string;
  amount_cents: number;
  tax_cents: number;
  total_cents: number;
  amount: string;
  tax: string;
  total: string;
  kind?: string;
  status?: string;
  item?: string;
  direction: string;
  red?: boolean;
  void: boolean;
  duplicate: boolean;
  duplicate_source?: string | null;
  fingerprint?: string;
  batch_sha256?: string;
  batch_filename?: string;
  original_url: string;
  in_period?: boolean;
  links: E2Link[];
  booking?: E2Booking;
  reimbursed?: boolean;
  paid?: boolean;
  matched?: boolean;
  booked?: boolean;
  age_days?: number | null;
  aging_bucket?: string | null;
  difference_ids?: string[];
  risks?: unknown[];
  [key: string]: unknown;
};

export type E2Record = {
  record_kind: string;
  record_id: string;
  oa_event_id?: string | null;
  title?: string;
  party?: string;
  date?: string | null;
  amount_cents: number;
  amount: string;
  status?: string;
  links: E2Link[];
  booking?: E2Booking;
  matched?: boolean;
  booked?: boolean;
  difference_ids?: string[];
  risks?: unknown[];
  booking_state?: string;
  [key: string]: unknown;
};

export type E2Difference = {
  id: string;
  category: string;
  type: string;
  blocking: boolean;
  amount_cents: number;
  amount: string;
  description: string;
  [key: string]: unknown;
};

export type E2AgingBucket = {
  count: number;
  amount_cents: number;
  amount: string;
};

export type E2MonthEndUnbookedItem = {
  invoice_id: string;
  batch_id: string;
  line: number;
  invoice_number: string;
  invoice_code?: string;
  date: string | null;
  seller: string;
  total_cents: number;
  total: string;
  age_days: number | null;
  aging_bucket: string | null;
  aging_label?: string;
  matched: boolean;
  reimbursed: boolean;
  paid: boolean;
  accrual_state?: string;
  original_url: string;
  difference_ids: string[];
};

export type ReimbursementReconcile = {
  mode: string;
  notice: string;
  book: AnalyticsBook;
  period: string;
  as_of: string;
  rules: Record<string, unknown>;
  scope: {
    batches: {
      id: string;
      filename: string;
      sha256: string;
      row_count: number;
      direction: string;
      created_at: string;
    }[];
    counts: Record<string, number>;
  };
  invoices: E2Invoice[];
  excluded_invoices: E2Invoice[];
  records: { oa_events: E2Record[]; oa_snapshots: E2Record[]; payment_entries: E2Record[] };
  differences: {
    items: E2Difference[];
    sets: Record<string, string[]>;
    by_category: Record<string, number>;
    blocking_count: number;
  };
  risks: Record<string, unknown>[];
  month_end_unbooked: {
    items: E2MonthEndUnbookedItem[];
    count: number;
    total_cents: number;
    total: string;
  };
  aging: { buckets: Record<string, E2AgingBucket>; labels: Record<string, string> };
  totals: Record<string, number | string>;
  checks: AnalyticsCheckMap;
};

export const reimbursementCategoryLabels: Record<string, string> = {
  duplicate: '重复发票',
  unreimbursed: '未报销',
  unbooked: '未挂账',
  amount_mismatch: '金额不符',
  invoice_missing: '缺少发票',
  ambiguous: '待人工判断',
};

export const reimbursementCategories = [
  'duplicate',
  'unreimbursed',
  'unbooked',
  'amount_mismatch',
  'invoice_missing',
  'ambiguous',
] as const;

export const reimbursementTypeLabels: Record<string, string> = {
  duplicate_invoice: '重复进项发票',
  unreimbursed_invoice: '进项发票未报销',
  unbooked_invoice: '进项发票未挂账',
  invoice_accrual_amount_mismatch: '挂账金额与发票不符',
  record_amount_mismatch: '报销/付款金额与发票不符',
  duplicate_claim: '重复报销',
  duplicate_payment: '重复付款',
  duplicate_booking: '重复挂账',
  record_without_invoice: '报销/付款缺少发票',
};

export const reimbursementBasisLabels: Record<string, string> = {
  invoice_number: '发票号',
  file_fingerprint: '文件指纹',
  composite_exact: '对方+日期+金额',
  composite_multi_invoice: '多张发票组合',
  composite_amount_mismatch: '对方+日期（金额不符）',
};

export const reimbursementDuplicateSourceLabels: Record<string, string> = {
  batch_row: '导入行标记为重复',
  repeated_key: '同批次发票号重复',
  repeated_key_cross_batch: '跨批次发票号重复',
};

export const reimbursementRecordKindLabels: Record<string, string> = {
  oa_event: 'OA 报销单',
  oa_snapshot: '审批快照',
  payment_entry: '付款台账',
};

export const reimbursementCheckLabels: Record<string, string> = {
  active_plus_excluded: '有效发票 + 排除发票 = 期间进项行数',
  booked_plus_unbooked: '已挂账 + 未挂账 = 有效发票数',
  matched_plus_unmatched: '已匹配 + 未匹配 = 有效发票数',
  aging_matches_unbooked: '账龄合计 = 未挂账合计',
  unbooked_items_match_totals: '期末未挂账清单与汇总一致',
  all_active_have_original_url: '有效发票均有原件地址',
  differences_have_ids: '差异均有唯一编号',
};

export const reimbursementTotalLabels: [string, string][] = [
  ['active_invoices', '有效进项发票'],
  ['active_total', '有效进项合计'],
  ['matched_invoices', '已匹配发票'],
  ['unmatched_invoices', '未匹配发票'],
  ['reimbursed_invoices', '已报销'],
  ['paid_invoices', '已付款'],
  ['booked_invoices', '已挂账'],
  ['unbooked_invoices', '未挂账'],
  ['unbooked_total', '未挂账合计'],
  ['duplicate_invoices', '重复发票'],
  ['void_invoices', '作废发票'],
  ['difference_count', '差异条目'],
  ['blocking_differences', '阻断差异'],
  ['risk_count', '待人工判断'],
  ['claims', '报销/快照记录'],
  ['payments', '付款记录'],
];

/* ---------- E3 收入四方比对 ---------- */

export type E3Measure = {
  key: string;
  label: string;
  available: boolean;
  cents: number | null;
  amount: string | null;
  reason?: string | null;
};

export type E3Pair = {
  pair: string;
  label: string;
  left: string;
  left_label: string;
  left_cents: number | null;
  left_amount: string | null;
  right: string;
  right_label: string;
  right_cents: number | null;
  right_amount: string | null;
  diff_cents: number | null;
  diff: string | null;
  status: 'matched' | 'difference' | 'unavailable' | string;
  unavailable_reason?: string | null;
  categories: string[];
  category_labels: string[];
  explained_by: string[];
};

export type E3Difference = {
  id: string;
  type: string;
  category: string;
  category_label: string;
  blocking: boolean;
  amount_cents: number;
  amount: string;
  diff_cents?: number | null;
  diff?: string | null;
  description: string;
  affects: string[];
  explained_by?: string[] | null;
  pair?: string;
  [key: string]: unknown;
};

export type E3ChecklistItem = {
  kind: 'difference' | 'aggregate' | 'unavailable' | string;
  id: string;
  type: string;
  pair?: string;
  category?: string;
  category_label?: string;
  categories?: string[];
  blocking: boolean;
  amount_cents?: number;
  amount?: string;
  description: string;
  explained_by?: string | null;
};

export type E3BusinessItem = {
  type: 'fee_item' | 'lease_revenue' | string;
  amount_cents: number;
  amount: string;
  driver_name?: string;
  vehicle_name?: string;
  customer_name?: string;
  period?: string;
  [key: string]: unknown;
};

export type RevenueReconcile = {
  mode: string;
  notice: string;
  book: AnalyticsBook;
  period: string;
  as_of: string;
  rules: Record<string, unknown>;
  source_rows?: Record<string, { id: string; label: string; cents: number }[] | null>;
  measures: Record<string, E3Measure>;
  pairs: Record<string, E3Pair>;
  differences: {
    items: E3Difference[];
    by_category: Record<string, number>;
    category_labels: Record<string, string>;
    blocking_count: number;
  };
  aggregate_differences: E3Difference[];
  month_end_checklist: {
    ready: boolean;
    blocking_count: number;
    open_count: number;
    difference_count: number;
    aggregate_count: number;
    declared_available: boolean;
    declared_unavailable_reason?: string | null;
    items: E3ChecklistItem[];
  };
  business: {
    fee_items: E3BusinessItem[];
    lease_items: E3BusinessItem[];
    fee_batches: unknown[];
    lease_contracts: unknown[];
    fee_total_cents: number;
    fee_total: string;
    lease_total_cents: number;
    lease_total: string;
    total_cents: number;
    total: string;
  };
  book_revenue: {
    total_cents: number;
    total: string;
    lines: Record<string, unknown>[];
    closing_vouchers_excluded: number;
  };
  invoiced: {
    active_count: number;
    red_count: number;
    duplicate_rows: number;
    net_amount_cents: number;
    net_amount: string;
    net_tax_cents: number;
    net_total_cents: number;
    invoices: Record<string, unknown>[];
    duplicate_invoices: Record<string, unknown>[];
    invoices_without_accrual: Record<string, unknown>[];
  };
  declared: {
    available: boolean;
    reason?: string | null;
    amount_cents: number | null;
    amount: string | null;
    run?: { id: string; version_no: number; status: string; fingerprint: string } | null;
    latest_any?: { id: string; version_no: number; status: string; fingerprint: string } | null;
    line_sources?: Record<string, string>;
    external_verified?: boolean;
    external_state?: string;
    external_state_label?: string | null;
  };
  scope: Record<string, unknown>;
  checks: AnalyticsCheckMap;
};

export const revenuePairKeys = [
  'business_vs_book',
  'business_vs_invoice',
  'business_vs_declared',
  'book_vs_invoice',
  'book_vs_declared',
  'invoiced_vs_declared',
] as const;

export const revenuePairLabels: Record<string, string> = {
  business_vs_book: '业务收入 vs 账面收入',
  business_vs_invoice: '业务收入 vs 开票',
  business_vs_declared: '业务收入 vs 申报',
  book_vs_invoice: '账面收入 vs 开票',
  book_vs_declared: '账面收入 vs 申报',
  invoiced_vs_declared: '开票 vs 申报',
};

export const revenueCategoryLabels: Record<string, string> = {
  timing: '时间性差异',
  amount: '金额差异',
  omission: '漏记',
  duplicate: '重复',
  other: '其他',
};

export const revenueMeasureLabels: Record<string, string> = {
  business: '业务口径收入（规费应收 + 租赁确认）',
  book: '账面收入（已过账未红冲利润表科目）',
  invoiced: '开票口径（销项发票不含税净额）',
  declared: '申报口径（已确认增值税申报表销项净额）',
};

export const revenueStatusLabels: Record<string, string> = {
  matched: '一致',
  difference: '有差异',
  unavailable: '不可用',
};

export const revenueTypeLabels: Record<string, string> = {
  fee_item_unbooked: '规费应收未入账',
  lease_revenue_unbooked: '租赁确认收入未入账',
  fee_batch_amount_mismatch: '规费批次入账金额与应收明细不符',
  fee_batch_without_items: '规费批次缺少应收明细',
  fee_batch_items_mismatch: '规费批次数与应收明细不符',
  lease_revenue_amount_mismatch: '租赁确认收入与计划行金额不符',
  duplicate_invoice: '重复销项发票',
  aggregate_pair_diff: '口径汇总差异',
  declared_unavailable: '申报口径不可用',
};

export const revenueCheckLabels: Record<string, string> = {
  business_is_fee_plus_lease: '业务收入 = 规费应收 + 租赁确认',
  book_total_is_sum_of_lines: '账面收入 = 各凭证行合计',
  invoiced_net_is_sum_of_active: '开票净额 = 有效销项发票合计',
  declared_consistent: '申报口径取值一致',
  pair_diff_arithmetic: '各对差异 = 左 − 右',
  all_differences_have_ids: '差异均有唯一编号',
  all_pairs_present: '六对口径齐全',
};

/* ---------- E5 经营分析 ---------- */

export type OperatingRow = {
  key: string;
  label: string;
  registered: boolean;
  subject_id?: string | null;
  is_unassigned: boolean;
  fees_cents: number;
  fees: string;
  lease_revenue_cents: number;
  lease_revenue: string;
  revenue_cents: number;
  revenue: string;
  cost_cents: number;
  cost: string;
  expense_cents: number;
  expense: string;
  gross_profit_cents: number;
  gross_profit: string;
  gross_margin: number | null;
  arrears_cents?: number | null;
  arrears?: string | null;
  arrears_known?: boolean;
  arrears_aging?: Record<string, E2AgingBucket> | null;
  cost_breakdown?: Record<string, number | string>;
  item_counts?: {
    fee_items?: number;
    lease_rows?: number;
    cost_rows?: number;
    ledger_lines?: number;
    arrears_items?: number;
  };
  note?: string;
  [key: string]: unknown;
};

export type OperatingTaxTotals = {
  fees_cents: number;
  fees: string;
  lease_revenue_cents: number;
  lease_revenue: string;
  revenue_cents: number;
  revenue: string;
  cost_cents: number;
  cost: string;
  expense_cents: number;
  expense: string;
  gross_profit_cents: number;
  gross_profit: string;
  gross_margin: number | null;
  arrears_cents?: number | null;
  arrears?: string | null;
  arrears_aging?: Record<string, E2AgingBucket> | null;
  net_profit_cents: null;
  net_profit: null;
  net_profit_known: boolean;
  reason: string;
  [key: string]: unknown;
};

export type UnknownAuxValue = {
  dimension: string;
  value: string;
  line_count?: number;
  revenue_cents?: number;
  revenue?: string;
  cost_cents?: number;
  cost?: string;
  expense_cents?: number;
  expense?: string;
  [key: string]: unknown;
};

export type OperatingOverview = {
  mode: string;
  notice: string;
  book: AnalyticsBook;
  period: string;
  as_of: string;
  dimension: AnalyticsDimension;
  dimension_label: string;
  rows: OperatingRow[];
  unassigned: OperatingRow;
  unknown_aux_values: UnknownAuxValue[];
  totals: OperatingTaxTotals;
  checks: AnalyticsCheckMap;
  methodology: Record<string, string>;
  scope: {
    subjects_considered: number;
    row_count: number;
    unknown_aux_value_count: number;
  };
};

export type OperatingItemBase = {
  type: string;
  amount_cents?: number;
  amount?: string;
  voucher_state?: string | null;
  voucher?: VoucherSummary | null;
  item_id?: string;
  batch_id?: string;
  driver_name?: string;
  driver_external_id?: string;
  vehicle_external_id?: string;
  vehicle_name?: string;
  period?: string;
  status?: string;
  outstanding_cents?: number;
  outstanding?: string;
  age_days?: number | null;
  aging_bucket?: string | null;
  created_date?: string;
  contract_id?: string;
  customer_name?: string;
  kind?: string;
  original_ref?: string;
  subject_label?: string;
  source_id?: string;
  row_id?: string;
  voucher_id?: string;
  voucher_no?: string;
  voucher_date?: string;
  line_no?: number;
  code?: string;
  name?: string;
  category?: string;
  debit_cents?: number;
  credit_cents?: number;
  net_cents?: number;
  net?: string;
  effect?: string;
  description?: string;
  [key: string]: unknown;
};

export type OperatingDrilldown = {
  mode: string;
  notice: string;
  book: AnalyticsBook;
  period: string;
  as_of: string;
  dimension: AnalyticsDimension;
  dimension_label: string;
  key: string;
  label: string;
  summary: OperatingRow;
  items: {
    business_revenue: OperatingItemBase[];
    costs: OperatingItemBase[];
    ledger_lines: OperatingItemBase[];
    arrears: OperatingItemBase[];
  };
  item_totals: {
    business_revenue_cents: number;
    business_revenue: string;
    cost_rows_cents: number;
    cost_rows: string;
    ledger_revenue_cents: number;
    ledger_revenue: string;
    ledger_cost_cents: number;
    ledger_cost: string;
    ledger_expense_cents: number;
    ledger_expense: string;
    arrears_cents: number;
    arrears: string;
    [key: string]: number | string;
  };
  unknown_aux_values: UnknownAuxValue[];
  methodology: Record<string, string>;
  checks: {
    summary_matches_item_totals: AnalyticsCheckMap;
  };
};

export const operatingCheckLabels: Record<string, string> = {
  gross_is_revenue_minus_cost_expense: '毛利 = 收入 − 成本 − 费用',
  rows_plus_unassigned_reconciles: '各对象行 + 未归集合计 = 总计',
  rows_unique_keys: '对象键唯一',
  all_rows_have_labels: '各行均有标签',
  fee_total_reconciles: '规费合计与来源一致',
  lease_total_reconciles: '租赁收入合计与来源一致',
  arrears_aging_reconciles: '欠费账龄合计与欠费一致',
  gross_profit_reconciles: '毛利核对一致',
  cost_total_reconciles: '成本核对一致',
  expense_total_reconciles: '费用核对一致',
  revenue_total_reconciles: '收入核对一致',
};

export const operatingDrilldownCheckLabels: Record<string, string> = {
  revenue_reconciles: '下钻收入明细合计 = 汇总收入',
  cost_expense_reconciles: '下钻成本/费用明细合计 = 汇总成本费用',
  arrears_reconciles: '下钻欠费明细合计 = 汇总欠费',
};

export const operatingItemTypeLabels: Record<string, string> = {
  fee_item: '规费应收明细',
  lease_revenue: '租赁确认收入',
  cost_row: '税费成本行',
  ledger_line: '凭证行',
  arrears: '欠费应收',
};

export type DailyRow = {
  date: string;
  voucher_count: number;
  line_count: number;
  revenue_cents: number;
  revenue: string;
  cost_cents: number;
  cost: string;
  expense_cents: number;
  expense: string;
  gross_profit_cents: number;
  gross_profit: string;
  gross_margin: number | null;
  has_activity: boolean;
  [key: string]: unknown;
};

export type DailyResponse = {
  mode: string;
  notice: string;
  book: AnalyticsBook;
  date_from: string;
  date_to: string;
  days: DailyRow[];
  totals: {
    voucher_count: number;
    line_count: number;
    revenue_cents: number;
    revenue: string;
    cost_cents: number;
    cost: string;
    expense_cents: number;
    expense: string;
    gross_profit_cents: number;
    gross_profit: string;
    gross_margin: number | null;
    net_profit_cents: null;
    net_profit: null;
    net_profit_known: boolean;
    reason: string;
    [key: string]: unknown;
  };
  checks: AnalyticsCheckMap;
  methodology: Record<string, string>;
};

export const dailyCheckLabels: Record<string, string> = {
  days_count: '日报天数与起止日期一致',
  days_sum_matches_totals: '每日合计 = 总计',
  gross_arithmetic: '每日毛利 = 收入 − 成本 − 费用',
};

export function analyticsCheckText(value: boolean | undefined): string {
  return value === true ? '通过' : '未通过';
}

export function analyticsMoneyText(value: string | null | undefined): string {
  return value === null || value === undefined || value === '' ? '—' : value;
}

export function isAnalyticsPeriod(value: string): boolean {
  return /^\d{4}-(0[1-9]|1[0-2])$/.test(value);
}

export function isAnalyticsDate(value: string): boolean {
  return /^\d{4}-\d{2}-\d{2}$/.test(value);
}

export function analyticsMonthBounds(period: string): { from: string; to: string } {
  if (!isAnalyticsPeriod(period)) return { from: '', to: '' };
  const year = Number(period.slice(0, 4));
  const month = Number(period.slice(5, 7));
  const lastDay = new Date(Date.UTC(year, month, 0)).getUTCDate();
  const padded = String(lastDay).padStart(2, '0');
  return { from: `${period}-01`, to: `${period}-${padded}` };
}
