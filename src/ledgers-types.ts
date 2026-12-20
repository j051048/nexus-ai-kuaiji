import type { DemoBusinessSection } from './documents-types';

export function bookTitle(book: {
  name: string;
  company_name?: string | null;
  period: string;
}): string {
  const company = book.company_name?.trim();
  return [company && company !== book.name.trim() ? company : null, book.name, book.period]
    .filter(Boolean)
    .join(' · ');
}

/** 业务单据内的分区：统一业务单据 + B1/B2/B3 三本台账 + B8/B9 异常池与自动化指标 + C1 连接器 + C7/C8 自动化建议 + D1/D3 主账设置与 T+ 交接 + E1/E4 税务工作台与政策库 + E2/E3/E5 对账与经营分析 + E6 印花税闭环 + H1 工资与社保 + F3 Agent 评测、运营与审计回放。 */
export type LedgerSection =
  | 'documents'
  | DemoBusinessSection
  | 'exceptions'
  | 'metrics'
  | 'connectors'
  | 'automation'
  | 'tplus'
  | 'tax'
  | 'analytics'
  | 'stamp-duty'
  | 'payroll'
  | 'agent-eval';

export const ledgerSections: readonly {
  id: LedgerSection;
  label: string;
  hint: string;
}[] = [
  {
    id: 'documents',
    label: '业务单据',
    hint: '收入确认、收款核销、计提摊销、欠费结算与付款台账单据的统一状态机',
  },
  {
    id: 'arrears',
    label: '欠费结算',
    hint: '按客户、合同与账龄查看欠费，登记催收记录并生成欠费结算单',
  },
  {
    id: 'payment',
    label: '付款台账',
    hint: '承接 OA 已付款清单与付款申请，查重、补核算科目映射并生成单据与付款指令',
  },
  {
    id: 'accrual',
    label: '计提摊销',
    hint: '通用计提摊销字典、版本化映射模板与计提计划（租赁/保险/维修/充电等）',
  },
  {
    id: 'exceptions',
    label: '异常池',
    hint: '统一汇聚单据异常、凭证申请撤回、异常工单、智能发现与人工登记，分派、认领、处理与 SLA',
  },
  {
    id: 'metrics',
    label: '自动化指标',
    hint: '直通率、异常率、人工处理分钟、待处理量与超时数，按公司/单据类型/期间展示固定口径',
  },
  {
    id: 'connectors',
    label: '连接器',
    hint: '统一适配器契约下的税务发票清单与 T+ 期初模板登记通道：模板版本、CSV 导入、查重登记与错误接管/更正重试/人工忽略',
  },
  {
    id: 'automation',
    label: '自动化建议',
    hint: 'L2 自动化：单据分类与字段补全、银行流水精确匹配与核销建议、发票转凭证建议；只出建议与草稿，低置信转人工',
  },
  {
    id: 'tplus',
    label: '主账设置与 T+ 交接',
    hint: '公司级主账设置受控切换（默认本系统账簿 ours；切换 external 需管理者权限与审计）；T+ 标准导出批次、版本快照、逐项回执与差异异常池（不承诺实时双向、不自动重推）',
  },
  {
    id: 'tax',
    label: '税务工作台与政策库',
    hint: 'E1 申报表模板、申报口径、申报表草稿、人工回执登记与差异复算（不连接电子税局、不自动申报、不伪造回执）；E4 版本化税务政策库与确定性政策问答（只取本库并给出处，缺依据明确拒答，不计算税额）',
  },
  {
    id: 'analytics',
    label: '对账与经营分析',
    hint: 'E2 发票-报销-凭证比对、E3 业务/账面/开票/申报收入四方比对、E5 单车/驾驶员/部门/项目经营分析与经营日报：全部只读、金额逐分核对、可下钻原件与凭证，不改动任何单据、凭证、申报或账簿，不输出净利润',
  },
  {
    id: 'stamp-duty',
    label: '印花税闭环',
    hint: 'E6 合同台账 → 税目映射（只引用政策库印花税条目及版本）→ 计提底稿（确定性引擎逐分计算、独立复核）→ 申报/缴款回执人工登记 → 差异比对 → 计提凭证（既有手工凭证复核与过账链路）；不连接电子税局、不代申报、不伪造回执，模型不决定税目/税率、不计算税额，不自动审批/过账',
  },
  {
    id: 'payroll',
    label: '工资与社保',
    hint: 'H1 工资/社保通用引擎与合成员工页面：政策版本（人工登记参数与依据，独立复核人显式确认后生效）、工资项目规则、工资批次逐分确定性计算与独立复核、发放事实人工登记、计提/发放手工凭证申请（走既有复核与过账链路）；仅合成数据、不内置法定税率、不代发工资、不直连个税申报、不自动审批或过账',
  },
  {
    id: 'agent-eval',
    label: 'Agent 评测与运营',
    hint: 'F3 评测集版本、确定性评测指标与门槛、抽样质检、月度质量报告、只读运营看板与审计回放；不调用模型、不使用真实数据、不自动授予权限或扩张 L3',
  },
];

export const agingBuckets = ['current', '1_30', '31_60', '61_90', 'over_90'] as const;
export type AgingBucket = (typeof agingBuckets)[number];

export const agingBucketLabels: Record<AgingBucket, string> = {
  current: '未到期',
  '1_30': '逾期 1–30 天',
  '31_60': '逾期 31–60 天',
  '61_90': '逾期 61–90 天',
  over_90: '逾期 90 天以上',
};

function emptyBuckets(): Record<AgingBucket, number> {
  return { current: 0, '1_30': 0, '31_60': 0, '61_90': 0, over_90: 0 };
}

export type ArrearsAgingItem = {
  item_id: string;
  kind: string;
  counterparty_id: string;
  customer_name: string;
  customer_external_id: string;
  original_date: string;
  due_date: string | null;
  amount_cents: number;
  remaining_cents: number;
  remaining: string;
  age_days: number;
  bucket: AgingBucket;
  bucket_label: string;
};

export type ArrearsAging = {
  as_of: string;
  buckets: Record<AgingBucket, number>;
  items: ArrearsAgingItem[];
  total_cents: number;
};

export type ArrearsSourceCustomer = {
  customer_external_id: string;
  customer_name: string;
  subledger_total_cents: number;
  buckets: Record<AgingBucket, number>;
  items: ArrearsAgingItem[];
};

export type ArrearsFeeReceivable = {
  receivable_id: string;
  batch_id: string;
  period: string;
  batch_row_id: string;
  driver_id: string;
  driver_name: string;
  vehicle_name: string;
  original_cents?: number;
  paid_cents?: number;
  amount_cents: number;
  settlement_status: string;
};

export type ArrearsSources = {
  as_of: string;
  customers: ArrearsSourceCustomer[];
  fee_receivables: ArrearsFeeReceivable[];
  fee_total_cents: number;
};

export type ArrearsDocumentRow = {
  document_id: string;
  document_type: string;
  document_type_label?: string;
  document_no: string;
  period: string;
  document_date: string;
  status: string;
  status_label?: string;
  summary: string;
  total_amount_cents: number;
  total_amount: string;
  customer_name: string;
  customer_external_id: string;
  contract_ref: string;
  as_of_date: string;
  total_outstanding_cents: number;
  total_outstanding: string;
  buckets: Record<AgingBucket, number>;
  collection_count: number;
  followup?: Pick<FleetState, 'label' | 'overdue' | 'due' | 'state'>;
  created_by: string;
  created_at: string;
  version: number;
};

export type ArrearsListResponse = {
  items: ArrearsDocumentRow[];
  total: number;
  limit: number;
  offset: number;
  has_more: boolean;
};

export type CollectionChannel =
  'phone' | 'letter' | 'visit' | 'message' | 'legal' | 'other' | 'signed' | 'pending_signature';

export const collectionChannelLabels: Record<CollectionChannel, string> = {
  signed: '已核对本人签字原件',
  pending_signature: '待补签（仅跟进）',
  phone: '电话',
  letter: '函件',
  visit: '上门',
  message: '短信/消息',
  legal: '法务',
  other: '其他',
};

export const collectionChannels = Object.keys(collectionChannelLabels) as CollectionChannel[];

export type CollectionRecord = {
  record_date: string;
  channel: CollectionChannel;
  contact: string;
  note: string;
  promise_date?: string | null;
  promise_amount?: string | null;
};

export type ArrearsProfile = {
  as_of_date: string;
  customer_name: string;
  customer_external_id: string;
  contract_ref: string;
  source_kind: string;
  fee_receivable_ids: string[];
  subledger_item_ids: string[];
  aging_snapshot: {
    as_of_date?: string;
    buckets?: Record<AgingBucket, number>;
    subledger_items?: { item_id?: string; customer_name?: string; remaining?: string }[];
    fee_items?: {
      receivable_id?: string;
      driver_name?: string;
      amount?: string;
      vehicle_name?: string;
      period?: string;
      paid_cents?: number;
      original_cents?: number;
      amount_cents?: number;
    }[];
    total_outstanding_cents?: number;
    total_outstanding?: string;
  };
  collection_records: CollectionRecord[];
  bucket_labels?: Record<string, string>;
};

export type FleetState = {
  rule?: { id: string; version: number } | null;
  revision: number;
  state: string;
  label: string;
  actions: string[];
  overdue: boolean;
  kind?: string;
  kind_name?: string;
  contract?: string;
  vehicle?: string;
  replacement?: string;
  effective?: string;
  due?: string;
  owner?: string;
  gross?: number;
  paid?: number;
  deposit?: number;
  offset?: number;
  waiver?: number;
  refund?: number;
  due_amount?: number;
  signer?: string;
  receipt?: string;
  policy_ref?: string;
  deposit_ref?: string;
  handoff_id?: string;
  note?: string;
  request_note?: string;
  evidence?: string;
  signed_id?: string;
};

export type ArrearsDocumentDetail = {
  fleet?: FleetState;
  attachments?: { id: string; filename: string }[];
  id: string;
  document_no: string;
  status: string;
  status_label?: string;
  version: number;
  summary: string;
  document_date: string;
  period: string;
  total_amount: string;
  total_amount_cents?: number;
  counterparts?: string;
  arrears?: ArrearsProfile;
  lines?: {
    summary: string;
    account_code: string;
    direction?: string;
    amount: string;
  }[];
  ledger_events?: {
    action: string;
    actor_id: string;
    details?: Record<string, unknown>;
    created_at: string;
  }[];
};

export const paymentSourceTypes = ['oa_paid_list', 'payment_request', 'manual'] as const;
export type PaymentSourceType = (typeof paymentSourceTypes)[number];

export const paymentSourceTypeLabels: Record<PaymentSourceType, string> = {
  oa_paid_list: 'OA 已付款清单',
  payment_request: '付款申请',
  manual: '手工登记',
};

export const invoiceStatuses = ['none', 'pending', 'received', 'verified', 'exception'] as const;
export type InvoiceStatus = (typeof invoiceStatuses)[number];

export const invoiceStatusLabels: Record<InvoiceStatus, string> = {
  none: '未提供发票',
  pending: '待开票',
  received: '已收票待核验',
  verified: '已核验',
  exception: '发票异常',
};

export const paymentEntryStatuses = [
  'imported',
  'exception',
  'document_created',
  'payment_created',
  'closed',
] as const;
export type PaymentEntryStatus = (typeof paymentEntryStatuses)[number];

export const paymentEntryStatusLabels: Record<PaymentEntryStatus, string> = {
  imported: '已导入',
  exception: '异常待处理',
  document_created: '已生成单据',
  payment_created: '已生成付款指令',
  closed: '已关闭',
};

export type PaymentOrderSummary = {
  id: string;
  status: string;
  payee?: string;
  amount_cents?: number;
  maker_user_id?: string;
  approver_user_id?: string | null;
  created_at?: string;
  payee_account?: string;
  period?: string;
};

export type PaymentLedgerEntry = {
  id: string;
  book_id: string;
  period: string;
  source_type: string;
  source_type_label?: string;
  source_ref: string;
  oa_snapshot_id?: string | null;
  oa_event_id?: string;
  oa_line_no?: number | null;
  supplier_name: string;
  supplier_code?: string;
  payee_account?: string;
  amount_cents: number;
  amount: string;
  payment_date: string;
  invoice_status?: string;
  invoice_status_label?: string;
  invoice_no?: string;
  invoice_amount_cents?: number;
  invoice_amount?: string;
  budget_code?: string;
  budget_amount_cents?: number;
  budget_amount?: string;
  account_code?: string;
  counter_account_code?: string;
  auxiliary?: Record<string, unknown>;
  status: string;
  status_label?: string;
  exception_reason?: string;
  duplicate_of?: string | null;
  source_url?: string;
  version: number;
  document_id?: string | null;
  payment_order_id?: string | null;
  document?: {
    id: string;
    document_no: string;
    status: string;
    status_label?: string;
    document_type?: string;
    period?: string;
    total_amount_cents?: number;
  } | null;
  payment_order?: PaymentOrderSummary | null;
  oa_link?: {
    snapshot_id?: string | null;
    oa_event_id?: string;
    source_url?: string;
  };
  created_at?: string;
  updated_at?: string;
};

export type PaymentLedgerListResponse = {
  items: PaymentLedgerEntry[];
  total: number;
  limit: number;
  offset: number;
  has_more: boolean;
};

export type PaymentLedgerDetail = {
  entry: PaymentLedgerEntry;
  events: {
    action: string;
    actor_id: string;
    details?: Record<string, unknown>;
    created_at: string;
  }[];
};

export type PaymentLedgerImportResult = {
  items: PaymentLedgerEntry[];
  imported: number;
  exception: number;
  duplicates: number;
  total_cents: number;
  source_type: string;
};

export type PaymentLedgerRowDraft = {
  source_ref: string;
  oa_snapshot_id: string;
  oa_event_id: string;
  supplier_name: string;
  supplier_code: string;
  payee_account: string;
  amount: string;
  payment_date: string;
  invoice_status: InvoiceStatus;
  invoice_no: string;
  invoice_amount: string;
  budget_code: string;
  budget_amount: string;
  account_code: string;
  counter_account_code: string;
  source_url: string;
};

export type PaymentLedgerCheckResult = {
  items: {
    row: number;
    supplier_name: string;
    amount_cents: number;
    payment_date: string;
    dedupe_key: string;
    duplicate: boolean;
    duplicate_of: string | null;
    duplicate_in_batch: boolean;
    reasons: string[];
  }[];
};

export type AccrualCategory = 'lease' | 'insurance' | 'repair' | 'charging' | 'other';
export const accrualCategories = ['lease', 'insurance', 'repair', 'charging', 'other'] as const;
export const accrualCategoryLabels: Record<AccrualCategory, string> = {
  lease: '租赁',
  insurance: '保险',
  repair: '维修',
  charging: '充电',
  other: '其他',
};

export const accrualMethods = ['straight_line', 'prepaid', 'accrued', 'deferred'] as const;
export type AccrualMethod = (typeof accrualMethods)[number];
export const accrualMethodLabels: Record<AccrualMethod, string> = {
  straight_line: '直线摊销',
  prepaid: '预付摊销',
  accrued: '应计计提',
  deferred: '递延摊销',
};

export const dictionaryStatusLabels: Record<string, string> = {
  draft: '草稿',
  active: '已启用',
  retired: '已停用',
};

export const templateStatusLabels: Record<string, string> = {
  active: '生效中',
  retired: '已停用',
};

export const planStatusLabels: Record<string, string> = {
  planned: '待生成单据',
  document_created: '已生成单据',
};

export const planSourceLabels: Record<string, string> = {
  dictionary: '字典计划',
  lease: '租赁引擎',
  asset: '资产引擎',
  repair: '维修',
};

export type AccrualDictionaryVersion = {
  id: string;
  dictionary_id: string;
  version: number;
  method: string;
  method_label?: string;
  total_amount_cents: number;
  total_amount: string;
  period_count: number;
  effective_from: string;
  effective_to: string;
  debit_account_code: string;
  credit_account_code: string;
  auxiliary: Record<string, unknown>;
  mapping_template_code: string;
  note?: string;
};

export type AccrualDictionary = {
  id: string;
  code: string;
  name: string;
  category: string;
  category_label?: string;
  description?: string;
  status: string;
  status_label?: string;
  current_version: number;
  plan_count?: number;
  versions: AccrualDictionaryVersion[];
  current_version_detail?: AccrualDictionaryVersion | null;
};

export type AccrualMappingTemplateVersion = {
  id: string;
  template_id: string;
  version: number;
  debit_account_code: string;
  credit_account_code: string;
  auxiliary: Record<string, unknown>;
  note?: string;
};

export type AccrualMappingTemplate = {
  id: string;
  code: string;
  name: string;
  source_kind: string;
  source_kind_label?: string;
  description?: string;
  status: string;
  status_label?: string;
  current_version: number;
  versions: AccrualMappingTemplateVersion[];
  current_version_detail?: AccrualMappingTemplateVersion | null;
};

export type AccrualPlan = {
  id: string;
  dictionary_id: string;
  dictionary_version: number;
  dictionary_code?: string;
  dictionary_name?: string;
  dictionary_category?: string;
  period: string;
  seq: number;
  amount_cents: number;
  amount: string;
  status: string;
  status_label?: string;
  source_kind: string;
  source_kind_label?: string;
  source_ref?: string;
  document_id?: string | null;
  document?: {
    id: string;
    document_no: string;
    status: string;
    status_label?: string;
    period?: string;
    total_amount_cents?: number;
  };
};

export type AccrualPlanListResponse = {
  items: AccrualPlan[];
  total: number;
  limit: number;
  offset: number;
  has_more: boolean;
};

export type AccrualOverview = {
  period: string;
  dictionaries: { draft: number; active: number; retired: number; total: number };
  templates: { active: number; retired: number; total: number };
  plans: {
    period: string;
    planned_count: number;
    planned_cents: number;
    document_created_count: number;
    document_created_cents: number;
  };
  period_plans: AccrualPlan[];
};

export type AccrualDictionaryDraft = {
  code: string;
  name: string;
  category: AccrualCategory;
  description: string;
  method: AccrualMethod;
  total_amount: string;
  period_count: number;
  effective_from: string;
  effective_to: string;
  debit_account_code: string;
  credit_account_code: string;
  mapping_template_code: string;
  auxiliaryText: string;
  note: string;
};

export type AccrualTemplateDraft = {
  code: string;
  name: string;
  source_kind: AccrualCategory;
  description: string;
  debit_account_code: string;
  credit_account_code: string;
  auxiliaryText: string;
  note: string;
};

/** 表单默认值只使用账套期间，不预填任何金额或科目。 */
export function emptyPaymentRowDraft(period: string): PaymentLedgerRowDraft {
  return {
    source_ref: '',
    oa_snapshot_id: '',
    oa_event_id: '',
    supplier_name: '',
    supplier_code: '',
    payee_account: '',
    amount: '',
    payment_date: /^20\d{2}-(0[1-9]|1[0-2])$/.test(period) ? `${period}-01` : '',
    invoice_status: 'none',
    invoice_no: '',
    invoice_amount: '',
    budget_code: '',
    budget_amount: '',
    account_code: '',
    counter_account_code: '',
    source_url: '',
  };
}

export function emptyDictionaryDraft(period: string): AccrualDictionaryDraft {
  const month = /^20\d{2}-(0[1-9]|1[0-2])$/.test(period) ? period : '';
  return {
    code: '',
    name: '',
    category: 'lease',
    description: '',
    method: 'straight_line',
    total_amount: '',
    period_count: 1,
    effective_from: month,
    effective_to: month,
    debit_account_code: '',
    credit_account_code: '',
    mapping_template_code: '',
    auxiliaryText: '{}',
    note: '',
  };
}

export function emptyTemplateDraft(): AccrualTemplateDraft {
  return {
    code: '',
    name: '',
    source_kind: 'lease',
    description: '',
    debit_account_code: '',
    credit_account_code: '',
    auxiliaryText: '{}',
    note: '',
  };
}

export function parseAuxiliaryText(
  value: string,
): { ok: true; value: Record<string, unknown> } | { ok: false; message: string } {
  const trimmed = value.trim();
  if (!trimmed) return { ok: true, value: {} };
  try {
    const parsed: unknown = JSON.parse(trimmed);
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
      return { ok: false, message: '辅助核算须为 JSON 对象，例如 {"dept":"运营"}。' };
    }
    return { ok: true, value: parsed as Record<string, unknown> };
  } catch {
    return { ok: false, message: '辅助核算不是有效的 JSON。' };
  }
}

/** 账龄截止日默认取账套期间最后一天；非法期间回退到当天，不臆造期间。 */
export function defaultAsOfDate(period: string): string {
  const match = /^(20\d{2})-(0[1-9]|1[0-2])$/.exec(period);
  if (!match) return new Date().toISOString().slice(0, 10);
  const year = Number(match[1]);
  const month = Number(match[2]);
  const lastDay = new Date(Date.UTC(year, month, 0)).getUTCDate();
  return `${match[1]}-${match[2]}-${String(lastDay).padStart(2, '0')}`;
}

/** 期间默认取账套期间，不默认到未来月份。 */
export function defaultPeriod(period: string): string {
  return /^20\d{2}-(0[1-9]|1[0-2])$/.test(period) ? period : '';
}

export function buildQueryString(
  params: Record<string, string | number | boolean | null | undefined>,
): string {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === '') continue;
    if (typeof value === 'boolean') {
      if (value) query.set(key, 'true');
      continue;
    }
    query.set(key, String(value));
  }
  return query.toString();
}

export function isAgingBucket(value: unknown): value is AgingBucket {
  return typeof value === 'string' && (agingBuckets as readonly string[]).includes(value);
}

export function isPaymentSourceType(value: unknown): value is PaymentSourceType {
  return typeof value === 'string' && (paymentSourceTypes as readonly string[]).includes(value);
}

export function isInvoiceStatus(value: unknown): value is InvoiceStatus {
  return typeof value === 'string' && (invoiceStatuses as readonly string[]).includes(value);
}

/** 只把 http/https 的 OA 来源地址渲染为可点击链接，拒绝脚本与其他协议。 */
export function safeSourceUrl(value: string | null | undefined): string {
  const text = (value ?? '').trim();
  if (!/^https?:\/\/[^\s]+$/i.test(text)) return '';
  return text;
}

export function entryStatusTone(status: string): 'draft' | 'pending' | 'ok' | 'danger' | 'muted' {
  if (status === 'exception') return 'danger';
  if (status === 'imported') return 'ok';
  if (status === 'document_created') return 'pending';
  if (status === 'payment_created') return 'ok';
  return 'muted';
}

export function paymentEntryActionState(
  entry: PaymentLedgerEntry,
  permissions?: { edit?: boolean; pay?: boolean; approve_payment?: boolean },
): {
  canEdit: boolean;
  canCreateDocument: boolean;
  canCreatePaymentOrder: boolean;
  canApprovePayment: boolean;
  blockedReason: string;
} {
  const edit = permissions ? permissions.edit === true : true;
  const pay = permissions ? permissions.pay === true : true;
  const approve = permissions ? permissions.approve_payment === true : true;
  const duplicate = !!entry.duplicate_of || (entry.exception_reason ?? '').includes('疑似重复');
  const hasMapping = !!entry.account_code && !!entry.counter_account_code;
  const open = !['closed'].includes(entry.status);
  const documentApproved = entry.document?.status === 'approved';
  let blockedReason = '';
  if (entry.status === 'closed') blockedReason = '已关闭的台账记录不可再操作。';
  else if (duplicate && !entry.document_id) blockedReason = '查重标记为重复的台账行不能生成单据。';
  else if (!entry.document_id && !hasMapping)
    blockedReason = '请先补全借贷核算科目映射并保存，再生成单据。';
  else if (!entry.document_id && entry.status === 'exception')
    blockedReason = '异常行须先修正并保存为已导入。';
  else if (entry.document_id && !entry.payment_order_id && !documentApproved)
    blockedReason = '付款单据须经独立复核批准后才能制单付款。';
  return {
    canEdit: edit && open && !entry.document_id,
    canCreateDocument:
      edit &&
      open &&
      !entry.document_id &&
      !duplicate &&
      !entry.source_ref?.startsWith('chuguan_payment:') &&
      hasMapping &&
      entry.invoice_status !== 'exception' &&
      entry.status !== 'exception',
    canCreatePaymentOrder:
      entry.source_type !== 'oa_paid_list' &&
      pay &&
      open &&
      !!entry.document_id &&
      documentApproved &&
      !entry.payment_order_id,
    canApprovePayment:
      approve && open && !!entry.payment_order && entry.payment_order.status === 'pending_approval',
    blockedReason,
  };
}

/** 字典新增版本时必须晚于上一版本结束期间；用于前端提前提示，最终由服务端裁决。 */
export function nextVersionFloor(dictionary: AccrualDictionary): string {
  const latest = dictionary.versions[dictionary.versions.length - 1];
  return latest?.effective_to ?? '';
}
