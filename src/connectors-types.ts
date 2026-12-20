/** C1/C2–C4 连接器底座（模板登记与业务联动通道）：类型、标签与纯函数辅助。 */

export type ConnectorChannel =
  | 'tax_invoice_list'
  | 'tplus_opening'
  | 'chuguan_contract'
  | 'chuguan_receivable'
  | 'chuguan_receipt'
  | 'chuguan_settlement'
  | 'chuguan_payment'
  | 'bank_statement'
  | 'bank_receipt'
  | 'weaver_oa_paid'
  | 'weaver_oa_approval';
export const connectorChannels = [
  'tax_invoice_list',
  'tplus_opening',
  'chuguan_contract',
  'chuguan_receivable',
  'chuguan_receipt',
  'chuguan_settlement',
  'chuguan_payment',
  'bank_statement',
  'bank_receipt',
  'weaver_oa_paid',
  'weaver_oa_approval',
] as const;
export const connectorChannelLabels: Record<ConnectorChannel, string> = {
  tax_invoice_list: '税务发票清单',
  tplus_opening: 'T+ 期初',
  chuguan_contract: '出管合同',
  chuguan_receivable: '出管应收',
  chuguan_receipt: '出管实收',
  chuguan_settlement: '出管结算',
  chuguan_payment: '出管付款台账',
  bank_statement: '银行流水',
  bank_receipt: '银行回单',
  weaver_oa_paid: '泛微 OA 已付款清单',
  weaver_oa_approval: '泛微 OA 审批结果',
};

export type ConnectorSyncMode = 'incremental' | 'full';
export const connectorSyncModes = ['incremental', 'full'] as const;
export const connectorSyncModeLabels: Record<ConnectorSyncMode, string> = {
  incremental: '日增量',
  full: '月末全量',
};

export type ConnectorImportState = 'queued' | 'completed' | 'partial' | 'failed';
export const connectorImportStateLabels: Record<string, string> = {
  queued: '排队中',
  completed: '已完成',
  partial: '部分成功',
  failed: '失败',
};

export const connectorRowStateLabels: Record<string, string> = {
  accepted: '已登记',
  duplicate: '重复跳过',
  rejected: '校验失败',
};

export const connectorErrorStateLabels: Record<string, string> = {
  open: '待处理',
  taken_over: '已接管',
  resolved: '已解决',
};

export const connectorResolutionLabels: Record<string, string> = {
  corrected: '更正后登记',
  duplicate: '重复数据',
  ignored: '人工忽略',
};

export type ConnectorDateFormat = 'ymd' | 'dmy' | 'mdy' | 'excel_serial';
export const connectorDateFormats = ['ymd', 'dmy', 'mdy', 'excel_serial'] as const;
export const connectorDateFormatLabels: Record<ConnectorDateFormat, string> = {
  ymd: '年-月-日（2026-01-31）',
  dmy: '日/月/年（31/01/2026）',
  mdy: '月/日/年（01/31/2026）',
  excel_serial: 'Excel 日期序列号（46053）',
};

export type ConnectorAdapterField = {
  field: string;
  label: string;
  required: boolean;
  default_header: string;
};

export type ConnectorAdapter = {
  channel: string;
  label: string;
  description: string;
  template_name: string;
  required_fields: string[];
  optional_fields: string[];
  fields: ConnectorAdapterField[];
  default_options: Record<string, unknown>;
  connectivity: string;
  business_linkage?: boolean;
  requires_book?: boolean;
};

export type ConnectorChannelView = {
  channel: string;
  label: string;
  description: string;
  configured: boolean;
  enabled: boolean;
  schedule_minutes: number | null;
  next_run_at: string | null;
  last_run_at: string | null;
  version: number;
  updated_by: string | null;
  updated_by_name?: string | null;
  updated_at: string | null;
  template_count?: number;
  open_errors?: number;
};

export type ConnectorTemplateColumn = {
  field: string;
  label: string;
  header: string | null;
  required: boolean;
};

export type ConnectorTemplate = {
  id: string;
  channel: string;
  channel_label?: string;
  version: number;
  name: string;
  mapping: Record<string, string>;
  options: Record<string, unknown>;
  builtin: boolean;
  note: string;
  created_by: string;
  created_by_name?: string | null;
  created_at: string;
  columns: ConnectorTemplateColumn[] | null;
};

export type ConnectorImport = {
  id: string;
  company_id: string;
  channel: string;
  channel_label?: string;
  template_id: string;
  template_version: number;
  filename: string;
  file_sha256: string;
  file_size: number;
  idempotency_key: string;
  trigger_source: string;
  state: string;
  state_label?: string;
  total_rows: number;
  accepted_rows: number;
  duplicate_rows: number;
  rejected_rows: number;
  error_message: string;
  book_id?: string | null;
  sync_mode?: string;
  sync_mode_label?: string;
  summary?: Record<string, unknown>;
  created_by: string;
  created_by_name?: string | null;
  created_at: string;
  finished_at: string | null;
};

export type ConnectorRow = {
  id: string;
  import_id: string;
  row_number: number;
  external_key: string;
  state: string;
  state_label?: string;
  code: string;
  message: string;
  raw: Record<string, string>;
  record: Record<string, unknown>;
  created_at: string;
  updated_at: string;
};

export type ConnectorError = {
  exception_item_id?: string | null;
  book_id?: string | null;
  id: string;
  company_id: string;
  channel: string;
  channel_label?: string;
  import_id: string;
  row_id: string;
  row_number: number;
  external_key: string;
  code: string;
  message: string;
  raw: Record<string, string>;
  attempts: number;
  state: string;
  state_label?: string;
  assignee_id: string | null;
  assignee_name?: string | null;
  resolution_code: string | null;
  resolution_code_label?: string | null;
  resolution_note: string | null;
  resolved_by: string | null;
  resolved_by_name?: string | null;
  resolved_at: string | null;
  version: number;
  created_by: string;
  created_at: string;
  updated_at: string;
};

export type ConnectorImportDetail = ConnectorImport & {
  rows: ConnectorRow[];
  errors: ConnectorError[];
};

export type ConnectorRecordLink = {
  id: string;
  engine: string;
  entity_type: string;
  entity_id: string;
  status: string;
  detail: Record<string, unknown>;
  book_id: string | null;
  created_by: string;
  created_at: string;
};

export type ConnectorRecord = {
  id: string;
  channel: string;
  channel_label?: string;
  external_key: string;
  record: Record<string, unknown>;
  first_import_id: string;
  created_at: string;
  links: ConnectorRecordLink[];
  engine: string | null;
  engine_status: string | null;
};

export type ConnectorRecordsResponse = {
  company_id: string;
  records: ConnectorRecord[];
  total: number;
  limit: number;
  offset: number;
  as_of: string;
};

export type ConnectorBankMatch = {
  id: string;
  book_id: string | null;
  receipt_record_id: string;
  receipt_external_key: string;
  statement_record_id: string | null;
  statement_line_id: string | null;
  statement_line_date: string | null;
  statement_description: string | null;
  statement_amount_cents: number | null;
  status: string;
  status_label: string;
  reason: string;
  detail: Record<string, unknown>;
  exception_item_id: string | null;
  exception_title: string | null;
  exception_status: string | null;
  created_by: string;
  created_at: string;
  updated_at: string;
  version: number;
};

export type ConnectorBankMatchesResponse = {
  company_id: string;
  matches: ConnectorBankMatch[];
  total: number;
  limit: number;
  offset: number;
  as_of: string;
};

export type ConnectorAuditEvent = {
  id: string;
  channel: string | null;
  channel_label?: string | null;
  action: string;
  action_label?: string;
  object_type: string;
  object_id: string;
  actor_id: string | null;
  actor_name?: string | null;
  detail: Record<string, unknown>;
  created_at: string;
};

export type ConnectorOverview = {
  company_id: string;
  can_manage: boolean;
  channels: ConnectorChannelView[];
  adapters: ConnectorAdapter[];
  imports: { total: number; by_state: Record<string, number> };
  rows: { total: number; accepted: number; duplicate: number; rejected: number };
  errors: { total: number; open: number; taken_over: number; resolved: number };
  exception_rate: {
    code: string;
    label: string;
    numerator: number;
    denominator: number;
    value: number | null;
    display: string;
    definition: string;
  };
  pending_error_count: number;
  recent_imports: ConnectorImport[];
  pending_errors: ConnectorError[];
  definitions: Record<string, string>;
  as_of: string;
};

export type ConnectorChannelsResponse = {
  company_id: string;
  can_manage: boolean;
  channels: ConnectorChannelView[];
  adapters: ConnectorAdapter[];
  as_of: string;
};

export type ConnectorTemplatesResponse = {
  company_id: string;
  templates: ConnectorTemplate[];
  adapters: ConnectorAdapter[];
  as_of: string;
};

export type ConnectorImportsResponse = {
  company_id: string;
  imports: ConnectorImport[];
  total: number;
  limit: number;
  offset: number;
  as_of: string;
};

export type ConnectorErrorsResponse = {
  company_id: string;
  errors: ConnectorError[];
  total: number;
  counts: { open: number; taken_over: number; resolved: number };
  limit: number;
  offset: number;
  as_of: string;
};

export type ConnectorAuditResponse = {
  company_id: string;
  events: ConnectorAuditEvent[];
  total: number;
  limit: number;
  offset: number;
  as_of: string;
};

export type ConnectorTemplateDraft = {
  channel: ConnectorChannel;
  name: string;
  note: string;
  date_format: ConnectorDateFormat;
  allow_grouping: boolean;
  mapping: Record<string, string>;
};

/** 只把 http/https 来源地址渲染为可点击链接，拒绝脚本与其他协议。 */
export function safeConnectorUrl(value: string | null | undefined): string {
  const text = (value ?? '').trim();
  if (!/^https?:\/\/[^\s]+$/i.test(text)) return '';
  return text;
}

/** 默认映射取适配器契约里的默认表头；不臆造映射。 */
export function connectorDefaultMapping(adapter: ConnectorAdapter): Record<string, string> {
  const mapping: Record<string, string> = {};
  for (const field of adapter.fields) {
    mapping[field.field] = field.default_header || field.label;
  }
  return mapping;
}

export function emptyTemplateDraft(adapter: ConnectorAdapter): ConnectorTemplateDraft {
  const channel = (connectorChannels as readonly string[]).includes(adapter.channel)
    ? (adapter.channel as ConnectorChannel)
    : 'tax_invoice_list';
  const defaults = adapter.default_options ?? {};
  const dateFormat = (connectorDateFormats as readonly string[]).includes(
    String(defaults.date_format),
  )
    ? (defaults.date_format as ConnectorDateFormat)
    : 'ymd';
  return {
    channel,
    name: adapter.template_name,
    note: '',
    date_format: dateFormat,
    allow_grouping: defaults.allow_grouping === true,
    mapping: connectorDefaultMapping(adapter),
  };
}

/** 生成模板版本请求体：只提交非空映射，名称与映射最终由服务端校验。 */
export function templatePayload(
  companyId: string,
  draft: ConnectorTemplateDraft,
  adapter: ConnectorAdapter,
): {
  company_id: string;
  channel: ConnectorChannel;
  name: string;
  mapping: Record<string, string>;
  options: Record<string, string | boolean>;
  note: string;
} {
  const mapping: Record<string, string> = {};
  for (const field of adapter.fields) {
    const value = (draft.mapping[field.field] ?? '').trim();
    if (value) mapping[field.field] = value;
  }
  return {
    company_id: companyId,
    channel: draft.channel,
    name: draft.name.trim(),
    mapping,
    options: {
      date_format: draft.date_format,
      allow_grouping: draft.allow_grouping,
    },
    note: draft.note.trim(),
  };
}

/** 前端提前提示模板表单问题；不替代服务端校验。 */
export function templateDraftErrors(
  draft: ConnectorTemplateDraft,
  adapter: ConnectorAdapter,
): string[] {
  const errors: string[] = [];
  if (!draft.name.trim()) errors.push('请输入模板名称。');
  const seen = new Map<string, string>();
  for (const field of adapter.fields) {
    const value = (draft.mapping[field.field] ?? '').trim();
    if (field.required && !value) {
      errors.push(`必填字段「${field.label}」需要映射到 CSV 列名。`);
      continue;
    }
    if (!value) continue;
    if (value.length > 60) {
      errors.push(`字段「${field.label}」的列名超过 60 字。`);
      continue;
    }
    const duplicate = seen.get(value);
    if (duplicate) {
      errors.push(`CSV 列名「${value}」被多个字段重复映射。`);
      continue;
    }
    seen.set(value, field.field);
  }
  return errors;
}

export type ConnectorErrorActionState = {
  canTakeover: boolean;
  canRetry: boolean;
  canResolve: boolean;
  canCustomize: boolean;
  blockedReason: string;
};

/** 错误处理动作只对有权管理该企业且未解决的错误开放；最终由服务端裁决。 */
export function connectorErrorActionState(
  error: Pick<ConnectorError, 'state'>,
  canManage: boolean,
): ConnectorErrorActionState {
  const resolved = error.state === 'resolved';
  return {
    canTakeover: canManage && !resolved,
    canRetry: canManage && !resolved,
    canResolve: canManage && !resolved,
    canCustomize: canManage && !resolved,
    blockedReason: !canManage
      ? '需要企业财务或管理员权限才能接管、重试或解决错误。'
      : resolved
        ? '错误已解决，历史记录保留只读。'
        : '',
  };
}

/** 错误行可更正的字段：只保留该通道适配器契约内的字段。 */
export function errorCorrectionFields(
  error: Pick<ConnectorError, 'raw'>,
  adapter: ConnectorAdapter | undefined,
): ConnectorAdapterField[] {
  if (!adapter) return [];
  return adapter.fields.filter((field) => field.field in (error.raw ?? {}));
}

/**
 * 解析更正 JSON（字段 → 字符串）。字段名必须属于该通道适配器契约。
 * 留空对象表示不改任何字段直接重试。
 */
export function parseCorrectionsJson(
  text: string,
  adapter: ConnectorAdapter | undefined,
): { ok: true; value: Record<string, string> } | { ok: false; message: string } {
  const trimmed = text.trim();
  if (!trimmed) return { ok: true, value: {} };
  let parsed: unknown;
  try {
    parsed = JSON.parse(trimmed);
  } catch {
    return { ok: false, message: '更正内容不是有效的 JSON 对象。' };
  }
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
    return { ok: false, message: '更正内容须为 JSON 对象，例如 {"invoice_date":"2026-01-31"}。' };
  }
  const allowed = new Set((adapter?.fields ?? []).map((field) => field.field));
  const value: Record<string, string> = {};
  for (const [key, raw] of Object.entries(parsed as Record<string, unknown>)) {
    if (allowed.size > 0 && !allowed.has(key)) {
      return { ok: false, message: `字段「${key}」不在该通道模板内，不能更正。` };
    }
    if (typeof raw !== 'string') {
      return { ok: false, message: `字段「${key}」的更正内容须为字符串。` };
    }
    value[key] = raw;
  }
  return { ok: true, value };
}

/**
 * 由当前错误 raw 构造更正文本：只包含适配器字段，值是去首尾空白的字符串。
 * 用于预填编辑框，用户改动后再解析提交。
 */
export function errorCorrectionText(
  error: Pick<ConnectorError, 'raw'>,
  adapter: ConnectorAdapter | undefined,
): string {
  const raw = error.raw ?? {};
  const fields = adapter ? adapter.fields.map((field) => field.field) : Object.keys(raw);
  const value: Record<string, string> = {};
  for (const field of fields) {
    if (field in raw) value[field] = String(raw[field] ?? '').trim();
  }
  return JSON.stringify(value, null, 2);
}

export function connectorImportTone(
  state: string,
): 'draft' | 'pending' | 'ok' | 'danger' | 'muted' {
  if (state === 'failed') return 'danger';
  if (state === 'partial') return 'pending';
  if (state === 'completed') return 'ok';
  return 'muted';
}

export function connectorErrorTone(state: string): 'draft' | 'pending' | 'ok' | 'danger' | 'muted' {
  if (state === 'open') return 'danger';
  if (state === 'taken_over') return 'pending';
  if (state === 'resolved') return 'ok';
  return 'muted';
}

/** 由通道与日期格式给出合成 CSV 示例表头（仅提示，不预填任何客户数据）。 */
export function sampleCsvHeader(adapter: ConnectorAdapter | undefined): string {
  if (!adapter) return '';
  return adapter.fields.map((field) => field.default_header || field.label).join(',');
}

/** 构造连接器查询串，省略空值并保持稳定顺序。 */
export function connectorsQuery(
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
