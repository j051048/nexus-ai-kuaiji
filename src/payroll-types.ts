/** H1 工资/社保通用引擎前端类型、标签与边界文案（仅合成员工数据）。 */

export type PayrollTab =
  'overview' | 'policies' | 'items' | 'employees' | 'runs' | 'payments' | 'vouchers';

export const payrollTabs: readonly { id: PayrollTab; label: string }[] = [
  { id: 'overview', label: '工资概览' },
  { id: 'policies', label: '政策版本' },
  { id: 'items', label: '工资项目规则' },
  { id: 'employees', label: '合成员工' },
  { id: 'runs', label: '工资批次' },
  { id: 'payments', label: '发放登记' },
  { id: 'vouchers', label: '凭证申请与事件' },
];

export const payrollBoundaryNotice =
  '工资/社保计算只使用本公司账套内已由独立复核人确认的政策版本与工资项目规则，按整数分确定性计算；系统不内置任何法定税率、起征点、社保费率或缴费基数上下限，也不判断政策适用性。员工档案仅接受合成数据（data_basis=synthetic）。系统不连接银行、不代发工资、不替代个人所得税申报，也不自动审批或过账凭证；发放登记只是人工登记的事实，凭证必须经既有手工凭证独立复核与过账流程。';

export const payrollRunNotice =
  '工资批次由当前账套政策版本与工资项目规则确定性计算，金额逐分核对；批次一旦生成不可修改，复核须由制单人以外的复核人显式确认。';

export const payrollVoucherNotice =
  '生成的是待独立复核的手工凭证申请，不审批、不过账；复核人批准并由有权人员过账前，凭证不会进入账簿。发放凭证必须先登记发放事实；本系统不发起银行付款。';

export const payrollSyntheticReminder =
  '请仅录入合成员工与合成薪酬数据（脱敏编号、脱敏账号），不要录入真实员工身份信息或真实客户资料。';

export const payrollPolicyNotice =
  '政策版本不内置任何法定数值：所有税率档、基本减除费用、社保费率与基数上下限均由人工按依据登记，创建人以外的复核人显式确认后生效；历史版本保留可查，不被覆盖。';

export const payrollStatusLabels: Record<string, string> = {
  draft: '待独立确认',
  active: '现行生效',
  superseded: '已被新版本替代',
};

export const payrollRunStatusLabels: Record<string, string> = {
  draft: '待复核',
  reviewed: '已复核',
};

export const payrollCategoryLabels: Record<string, string> = {
  earning: '收入项',
  deduction: '扣减项',
};

export const payrollCalcKindLabels: Record<string, string> = {
  fixed: '每期固定金额（分）',
  per_unit: '按单位数量计算（单价分 × 数量）',
  percent: '按基本工资百分比（基点）',
};

export const payrollSideLabels: Record<string, string> = {
  employee: '个人部分',
  employer: '单位部分',
};

export const payrollVoucherKindLabels: Record<string, string> = {
  accrual: '工资计提凭证',
  payment: '工资发放凭证',
};

export const payrollRequestStatusLabels: Record<string, string> = {
  pending: '待独立复核',
  approved: '已批准待过账',
  rejected: '已驳回',
  posted: '已过账',
};

export const payrollAccountKeyLabels: Record<string, string> = {
  expense: '工资费用科目（借方，应发工资+单位社保）',
  payable_salary: '应付职工薪酬—工资科目（贷方计提/借方发放）',
  payable_social: '应付职工薪酬—单位社保科目（贷方计提）',
  payable_iit: '应交个人所得税科目（贷方发放）',
  receivable_social: '其他应付款—个人社保科目（贷方发放）',
  other_deductions: '其他应付款—代扣扣减项科目（贷方发放）',
  bank: '银行存款科目（贷方发放）',
};

export const payrollRefusalMessages: Record<string, string> = {
  no_policy: '当前期间没有已确认的工资政策版本，请先登记政策版本并由独立复核人确认',
  no_item: '所涉及员工没有匹配的工资项目规则时不会自动套用缺省值，请先登记工资项目规则',
  no_bracket: '缺少覆盖该应纳税所得额的个人所得税税率档，请先登记覆盖该金额的政策版本',
  no_basis: '缺少政策依据、来源或授权机关信息的政策版本不会被接受',
};

export function payrollQuery(
  params: Record<string, string | number | boolean | null | undefined>,
): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === null || value === undefined) continue;
    const text = String(value).trim();
    if (!text) continue;
    search.set(key, text);
  }
  return search.toString();
}

export function isPayrollPeriod(value: string): boolean {
  return /^(19|20|21)\d{2}-(0[1-9]|1[0-2])$/.test(value.trim());
}

export function isPayrollDate(value: string): boolean {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value.trim());
  if (!match) return false;
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  if (month < 1 || month > 12 || day < 1) return false;
  const days = new Date(Date.UTC(year, month, 0)).getUTCDate();
  return day <= days;
}

export function payrollMoneyText(cents: number | null | undefined): string {
  if (cents === null || cents === undefined) return '—';
  const sign = cents < 0 ? '-' : '';
  const absolute = Math.abs(Math.trunc(cents));
  const yuan = Math.floor(absolute / 100);
  const fen = absolute % 100;
  return `${sign}${yuan.toLocaleString('en-US')}.${String(fen).padStart(2, '0')}`;
}

export function payrollRateText(bp: number | null | undefined): string {
  if (bp === null || bp === undefined) return '—';
  const percent = bp / 100;
  const text = Number.isInteger(percent) ? String(percent) : percent.toFixed(2);
  return `${text.replace(/0+$/, '').replace(/\.$/, '')}%`;
}

export function payrollCents(value: number | string | null | undefined): string {
  if (value === null || value === undefined) return '—';
  return String(value);
}

export function payrollIntegerText(value: string): number | null {
  const text = value.trim();
  if (!/^\d+$/.test(text)) return null;
  const parsed = Number(text);
  if (!Number.isSafeInteger(parsed) || parsed > 1_000_000_000_000) return null;
  return parsed;
}

/** 把以元为单位、最多两位小数的文本按字符串精确换算为整数分（不走浮点）。 */
export function payrollYuanToCents(value: string): number | null {
  const text = value.trim();
  if (!/^(?:0|[1-9]\d{0,10})(?:\.\d{1,2})?$/.test(text)) return null;
  const [whole, fraction = ''] = text.split('.');
  const cents = Number(whole) * 100 + Number((fraction + '00').slice(0, 2));
  if (!Number.isSafeInteger(cents) || cents > 1_000_000_000_000) return null;
  return cents;
}

/** 把整数分显示为可直接编辑的元文本（无千分位）。 */
export function payrollCentsToInput(cents: number | null | undefined): string {
  if (cents === null || cents === undefined) return '';
  return `${Math.floor(cents / 100)}.${String(cents % 100).padStart(2, '0')}`;
}

export type PayrollScope = {
  book_id: string;
  firm_id: string;
  company_id: string;
  period: string;
  period_status: string;
  permissions: Record<string, boolean>;
  purpose?: 'formal' | 'rehearsal' | string;
  purpose_label?: string;
  is_rehearsal?: boolean;
  rehearsal_allowed?: boolean;
};

/** OPT04：只有明确标识为 rehearsal 的账套才运行合成工资演练链路。 */
export function payrollBookIsRehearsal(
  book: { purpose?: string | null } | null | undefined,
): boolean {
  return Boolean(book && book.purpose === 'rehearsal');
}

export function payrollBookPurposeLabel(
  book: { purpose?: string | null } | null | undefined,
): string {
  return payrollBookIsRehearsal(book) ? '演练账套' : '正式账套';
}

export const payrollRehearsalNotice =
  '演练账套：合成工资完整演练链路仅在本账套内运行，政策版本、批次、发放、凭证申请、报表与导出均带演练标识；演练输出仅用于演练与内部核对，不得进入正式出表、正式导出、归档、交付或批量任务链路。';

export const payrollFormalNotice =
  '正式账套（含历史与未标识用途账套）：服务端拒绝合成工资数据流入，本模块仅提供只读盘点。历史已入账的合成工资记录不自动修改、不删除、不重置；如需纠错，请由有权人员通过现有手工凭证调整/红字冲销并经独立复核与过账办理。演练请新建明确隔离的演练账套。';

export const payrollFormalWriteHint =
  '当前账套为正式账套（或用途未标识）：合成工资演练写入已被服务端拒绝，本分区仅可只读查看与盘点；历史已入账记录不自动修改，如需纠错请走人工凭证调整/冲销流程。';

export type PayrollBracket = {
  seq: number;
  lower_cents: number;
  upper_cents: number | null;
  rate_bp: number;
  quick_deduction_cents: number;
};

export type PayrollIit = {
  basic_deduction_cents: number;
  brackets: PayrollBracket[];
};

export type PayrollSocialItem = {
  code: string;
  name: string;
  side: 'employee' | 'employer' | string;
  rate_bp: number;
};

export type PayrollSocial = {
  base_floor_cents: number | null;
  base_ceiling_cents: number | null;
  items: PayrollSocialItem[];
};

export type PayrollCatalog = {
  boundary: string;
  run_boundary: string;
  voucher_boundary: string;
  refusal: Record<string, string>;
  item_categories: { code: string; label: string }[];
  calc_kinds: { code: string; label: string }[];
  sides: { code: string; label: string }[];
  voucher_kinds: { code: string; label: string }[];
  policy_status_labels: Record<string, string>;
  run_status_labels: Record<string, string>;
  voucher_account_keys: { code: string; label: string }[];
  synthetic_only: boolean;
  auto_post: boolean;
  auto_pay: boolean;
  statutory_rates_hardcoded: boolean;
  tax_filing_connected: boolean;
  scope?: PayrollScope;
};

export type PayrollPolicy = {
  id: string;
  book_id: string;
  version_no: number;
  title: string;
  effective_from: string;
  effective_to: string | null;
  status: string;
  status_label: string;
  effective_as_of: boolean;
  iit: PayrollIit;
  social_insurance: PayrollSocial;
  authority: string;
  source_ref: string;
  basis: string;
  note: string;
  policy_sha256: string;
  reason: string;
  confirmed_by: string | null;
  confirmed_at: string | null;
  created_by: string;
  created_at: string;
};

export type PayrollItem = {
  id: string;
  book_id: string;
  code: string;
  name: string;
  category: string;
  calc_kind: string;
  description: string;
  version_no: number;
  effective_from: string;
  effective_to: string | null;
  status: string;
  status_label: string;
  effective_as_of: boolean;
  fixed_cents: number | null;
  unit_price_cents: number | null;
  rate_bp: number | null;
  reason: string;
  created_by: string;
  created_at: string;
  ended_by: string | null;
  ended_at: string | null;
};

export type PayrollEmployee = {
  id: string;
  book_id: string;
  code: string;
  name: string;
  department: string;
  position: string;
  hired_on: string;
  id_number_masked: string;
  bank_account_masked: string;
  note: string;
  data_basis: string;
  created_by: string;
  created_at: string;
};

export type PayrollLineItem = {
  code: string;
  name: string;
  calc_kind: string;
  amount_cents: number;
};

export type PayrollSiLine = {
  code: string;
  name: string;
  side: string;
  rate_bp: number;
  base_cents: number;
  amount_cents: number;
};

export type PayrollRunSummary = {
  id: string;
  book_id: string;
  period: string;
  version_no: number;
  status: string;
  status_label: string;
  policy_version_id: string;
  policy_version_no: number;
  policy_sha256: string;
  employee_count: number;
  gross_cents: number;
  deduction_cents: number;
  employee_si_cents: number;
  taxable_cents: number;
  iit_cents: number;
  net_pay_cents: number;
  employer_si_cents: number;
  employer_cost_cents: number;
  lines_sha256: string;
  fingerprint: string;
  reason: string;
  created_by: string;
  created_at: string;
  reviewed_by: string | null;
  reviewed_at: string | null;
  review_note: string;
};

export type PayrollRunLine = {
  id: string;
  line_no: number;
  employee_id: string;
  employee_code: string;
  employee_name: string;
  department: string;
  base_salary_cents: number;
  earnings: PayrollLineItem[];
  deductions: PayrollLineItem[];
  gross_cents: number;
  deduction_cents: number;
  si_base_cents: number;
  si_lines: PayrollSiLine[];
  employee_si_cents: number;
  employer_si_cents: number;
  taxable_cents: number;
  bracket_seq: number;
  iit_rate_bp: number;
  iit_quick_deduction_cents: number;
  iit_cents: number;
  net_pay_cents: number;
  employer_cost_cents: number;
  fingerprint: string;
};

export type PayrollRun = PayrollRunSummary & {
  lines?: PayrollRunLine[];
  snapshot?: unknown;
  scope?: PayrollScope;
};

export type PayrollPayment = {
  id: string;
  book_id: string;
  run_id: string;
  run_version_no: number;
  run_fingerprint: string;
  period: string;
  amount_cents: number;
  paid_on: string;
  external_ref: string;
  note: string;
  confirmed: boolean;
  created_by: string;
  created_at: string;
};

export type PayrollVoucherLink = {
  id: string;
  book_id: string;
  period: string;
  run_id: string;
  run_version_no: number;
  run_fingerprint: string;
  voucher_kind: string;
  command_key: string;
  request_id: string;
  total_cents: number;
  created_by: string;
  created_at: string;
};

export type PayrollManualRequest = {
  id: string;
  book_id: string;
  version: number;
  status: string;
  prepared_by: string;
  prepared_name: string;
  policy_version: number;
  mode: string;
  label: string;
  current_review: string;
  independent: boolean;
  content: Record<string, unknown>;
  reviewed_by: string | null;
  reviewed_name: string | null;
  review_reason: string;
  blocked_reason: string | null;
  posted_voucher_id: string | null;
  withdrawn: boolean;
  withdrawal_reason: string;
};

export type PayrollVoucherLinkResponse = {
  link: PayrollVoucherLink;
  request: PayrollManualRequest;
  run: PayrollRun;
  posted: boolean;
  replayed: boolean;
  note: string;
};

export type PayrollEvent = {
  id: string;
  object_kind: string;
  object_id: string;
  action: string;
  actor_id: string;
  details: Record<string, unknown>;
  created_at: string;
};

export type PayrollOverview = {
  scope: PayrollScope;
  catalog: PayrollCatalog;
  period: string;
  active_policy: PayrollPolicy | null;
  draft_policy: PayrollPolicy | null;
  policy_count: number;
  item_count: number;
  employee_count: number;
  employees_synthetic: boolean;
  active_policy_for_period: PayrollPolicy | null;
  rules_for_period_count: number;
  runs: PayrollRunSummary[];
  latest_run: PayrollRunSummary | null;
  latest_reviewed_run: PayrollRunSummary | null;
  payments: PayrollPayment[];
  voucher_links: PayrollVoucherLink[];
  boundary: string;
  purpose?: 'formal' | 'rehearsal' | string;
  purpose_label?: string;
  is_rehearsal?: boolean;
  inventory?: PayrollInventory;
};

export type PayrollInventoryRequest = {
  id: string;
  version: number;
  status: string;
  command_key: string;
  prepared_by: string;
  reviewed_by: string | null;
  reviewed_at: string | null;
  created_at: string;
  posted: boolean;
};

export type PayrollInventoryVoucher = {
  id: string;
  voucher_no: string;
  voucher_date: string;
  description: string;
  status: string;
  source_kind: string;
  review_request_id: string;
  posted_at: string | null;
  command_key: string;
  voucher_kind: string | null;
  run_id: string | null;
  period: string | null;
  debit_cents: number;
  credit_cents: number;
};

export type PayrollInventoryMarker = {
  kind: string;
  label: string;
  version: number;
  status: string;
  detail: string;
};

export type PayrollInventory = {
  book_id: string;
  purpose: string;
  purpose_label: string;
  is_rehearsal: boolean;
  rehearsal_allowed: boolean;
  production_environment: boolean;
  read_only: boolean;
  has_payroll_lineage: boolean;
  counts: Record<string, number>;
  requests: PayrollInventoryRequest[];
  vouchers: PayrollInventoryVoucher[];
  other_synthetic_markers: PayrollInventoryMarker[];
  correction_path: string;
  boundary: string;
};

export type PayrollPoliciesResponse = {
  policies: PayrollPolicy[];
  scope: PayrollScope;
  boundary: string;
  requires_independent_confirmation: boolean;
  statutory_rates_hardcoded: boolean;
};

export type PayrollItemsResponse = {
  items: PayrollItem[];
  scope: PayrollScope;
  boundary: string;
};

export type PayrollEmployeesResponse = {
  employees: PayrollEmployee[];
  scope: PayrollScope;
  synthetic_only: boolean;
  boundary: string;
};

export type PayrollRunsResponse = {
  runs: PayrollRunSummary[];
  scope: PayrollScope;
  period: string;
  note: string;
};

export type PayrollRunResponse = {
  run: PayrollRun;
  scope: PayrollScope;
  posted?: boolean;
  note: string;
};

export type PayrollPaymentsResponse = {
  payments: PayrollPayment[];
  scope: PayrollScope;
  period: string;
};

export type PayrollVoucherLinksResponse = {
  links: PayrollVoucherLink[];
  scope: PayrollScope;
  period: string;
  voucher_boundary: string;
};

export type PayrollEventsResponse = {
  events: PayrollEvent[];
  scope: PayrollScope;
};
