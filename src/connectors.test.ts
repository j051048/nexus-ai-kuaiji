import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { ConnectorsWorkbench } from './ConnectorsWorkbench';
import {
  connectorChannelLabels,
  connectorChannels,
  connectorDefaultMapping,
  connectorErrorActionState,
  connectorErrorTone,
  connectorImportTone,
  connectorSyncModeLabels,
  connectorSyncModes,
  connectorsQuery,
  emptyTemplateDraft,
  errorCorrectionFields,
  errorCorrectionText,
  parseCorrectionsJson,
  sampleCsvHeader,
  templateDraftErrors,
  templatePayload,
  type ConnectorAdapter,
  type ConnectorError,
} from './connectors-types';
import { ledgerSections } from './ledgers-types';
import type { Book, Session } from './types';

const session: Session = {
  token: 'offline-test',
  mode: 'local',
  firm_name: '虚构共享财务中心',
  user_name: '测试用户',
  firm_id: 'firm-1',
  user_id: 'user-1',
  role: 'reviewer',
  scope_key: 'firm-1:user-1',
};

const book: Book = {
  id: 'book-1',
  name: '2026年10月账套',
  period: '2026-10',
  pending_count: 0,
  exception_count: 0,
  approved_count: 0,
  company_id: 'company-1',
  company_name: '合成租赁有限公司',
  permissions: {
    edit: true,
    review: true,
    export: true,
    manage: true,
    pay: false,
    approve_payment: false,
    voucher_prepare: false,
    voucher_review: false,
  },
};

const invoiceAdapter: ConnectorAdapter = {
  channel: 'tax_invoice_list',
  label: '税务发票清单',
  description: '税务数字账户导出的发票清单模板登记（不含任何实时接口连接）',
  template_name: '税务发票清单登记模板',
  required_fields: ['invoice_number', 'invoice_date', 'amount'],
  optional_fields: [
    'invoice_code',
    'seller_name',
    'buyer_name',
    'tax_amount',
    'total_amount',
    'invoice_status',
  ],
  fields: [
    { field: 'invoice_code', label: '发票代码', required: false, default_header: '发票代码' },
    { field: 'invoice_number', label: '发票号码', required: true, default_header: '发票号码' },
    { field: 'invoice_date', label: '开票日期', required: true, default_header: '开票日期' },
    { field: 'seller_name', label: '销方名称', required: false, default_header: '销方名称' },
    { field: 'amount', label: '金额', required: true, default_header: '金额' },
  ],
  default_options: { date_format: 'ymd', allow_grouping: false },
  connectivity: 'template_registration_only',
};

function errorFixture(overrides: Partial<ConnectorError> = {}): ConnectorError {
  return {
    id: 'err-1',
    company_id: 'company-1',
    channel: 'tax_invoice_list',
    channel_label: '税务发票清单',
    import_id: 'imp-1',
    row_id: 'row-1',
    row_number: 2,
    external_key: '',
    code: 'invalid_row',
    message: '开票日期格式无效',
    raw: {
      invoice_number: '0001',
      invoice_date: '2026/13/40',
      amount: '100.00',
      extra: 'not-in-contract',
    },
    attempts: 1,
    state: 'open',
    state_label: '待处理',
    assignee_id: null,
    assignee_name: null,
    resolution_code: null,
    resolution_code_label: null,
    resolution_note: null,
    resolved_by: null,
    resolved_by_name: null,
    resolved_at: null,
    version: 1,
    created_by: 'user-1',
    created_at: '2026-12-16T01:00:00+00:00',
    updated_at: '2026-12-16T01:00:00+00:00',
    ...overrides,
  };
}

describe('C1 连接器类型与辅助函数', () => {
  it('默认映射取适配器契约的默认表头，不臆造字段', () => {
    const mapping = connectorDefaultMapping(invoiceAdapter);
    expect(Object.keys(mapping)).toEqual(invoiceAdapter.fields.map((item) => item.field));
    expect(mapping.invoice_number).toBe('发票号码');
    expect(mapping.amount).toBe('金额');

    const draft = emptyTemplateDraft(invoiceAdapter);
    expect(draft.channel).toBe('tax_invoice_list');
    expect(draft.name).toBe('税务发票清单登记模板');
    expect(draft.date_format).toBe('ymd');
    expect(draft.allow_grouping).toBe(false);
    expect(draft.mapping).toEqual(mapping);
  });

  it('模板表单校验：必填映射、重复列名与名称', () => {
    const draft = emptyTemplateDraft(invoiceAdapter);
    expect(templateDraftErrors(draft, invoiceAdapter)).toEqual([]);

    const missingRequired = {
      ...draft,
      mapping: { ...draft.mapping, invoice_number: '' },
    };
    const missing = templateDraftErrors(missingRequired, invoiceAdapter);
    expect(missing.some((item) => item.includes('发票号码'))).toBe(true);

    const duplicated = {
      ...draft,
      mapping: { ...draft.mapping, amount: '发票号码' },
    };
    const dup = templateDraftErrors(duplicated, invoiceAdapter);
    expect(dup.some((item) => item.includes('重复映射'))).toBe(true);

    const unnamed = templateDraftErrors({ ...draft, name: '  ' }, invoiceAdapter);
    expect(unnamed.some((item) => item.includes('模板名称'))).toBe(true);
  });

  it('模板请求体只提交非空映射并保留选项', () => {
    const draft = emptyTemplateDraft(invoiceAdapter);
    draft.mapping.invoice_code = '  ';
    draft.mapping.amount = ' 金额 ';
    draft.name = ' 合成模板 ';
    draft.note = ' 合成说明 ';
    draft.allow_grouping = true;
    const payload = templatePayload('company-1', draft, invoiceAdapter);
    expect(payload.company_id).toBe('company-1');
    expect(payload.channel).toBe('tax_invoice_list');
    expect(payload.name).toBe('合成模板');
    expect(payload.mapping.invoice_code).toBeUndefined();
    expect(payload.mapping.amount).toBe('金额');
    expect(payload.options).toEqual({ date_format: 'ymd', allow_grouping: true });
    expect(payload.note).toBe('合成说明');
  });

  it('更正 JSON 只接受适配器契约内的字符串字段', () => {
    const ok = parseCorrectionsJson('', invoiceAdapter);
    expect(ok).toEqual({ ok: true, value: {} });

    const valid = parseCorrectionsJson(
      '{"invoice_date":"2026-01-31","amount":"100.00"}',
      invoiceAdapter,
    );
    expect(valid).toEqual({
      ok: true,
      value: { invoice_date: '2026-01-31', amount: '100.00' },
    });

    const invalidJson = parseCorrectionsJson('{bad', invoiceAdapter);
    expect(invalidJson.ok).toBe(false);

    const arrayValue = parseCorrectionsJson('["a"]', invoiceAdapter);
    expect(arrayValue.ok).toBe(false);

    const unknownField = parseCorrectionsJson('{"seller":"合成"}', invoiceAdapter);
    expect(unknownField.ok).toBe(false);
    if (!unknownField.ok) expect(unknownField.message).toContain('不在该通道模板内');

    const nonString = parseCorrectionsJson('{"amount":100}', invoiceAdapter);
    expect(nonString.ok).toBe(false);
    if (!nonString.ok) expect(nonString.message).toContain('须为字符串');
  });

  it('更正预填只包含契约字段与 raw 中存在的字段', () => {
    const fields = errorCorrectionFields(errorFixture(), invoiceAdapter).map((item) => item.field);
    expect(fields).toEqual(['invoice_number', 'invoice_date', 'amount']);
    const text = errorCorrectionText(errorFixture(), invoiceAdapter);
    const parsed = JSON.parse(text) as Record<string, string>;
    expect(Object.keys(parsed)).toEqual(['invoice_number', 'invoice_date', 'amount']);
    expect(parsed.invoice_date).toBe('2026/13/40');
    expect(parsed).not.toHaveProperty('extra');
  });

  it('错误动作只对有权管理且未解决的错误开放', () => {
    expect(connectorErrorActionState({ state: 'open' }, false)).toEqual({
      canTakeover: false,
      canRetry: false,
      canResolve: false,
      canCustomize: false,
      blockedReason: '需要企业财务或管理员权限才能接管、重试或解决错误。',
    });
    const open = connectorErrorActionState({ state: 'open' }, true);
    expect(open.canTakeover).toBe(true);
    expect(open.canRetry).toBe(true);
    expect(open.canResolve).toBe(true);
    expect(open.blockedReason).toBe('');

    const resolved = connectorErrorActionState({ state: 'resolved' }, true);
    expect(resolved.canTakeover).toBe(false);
    expect(resolved.canRetry).toBe(false);
    expect(resolved.canResolve).toBe(false);
    expect(resolved.blockedReason).toContain('错误已解决');
  });

  it('合成表头与查询串保持稳定，不包含真实客户数据', () => {
    expect(sampleCsvHeader(invoiceAdapter)).toBe('发票代码,发票号码,开票日期,销方名称,金额');
    expect(sampleCsvHeader(undefined)).toBe('');
    expect(
      connectorsQuery({
        company_id: 'company-1',
        state: 'open',
        channel: undefined,
        limit: 20,
        offset: 0,
      }),
    ).toBe('company_id=company-1&state=open&limit=20&offset=0');
  });

  it('状态色调与标签映射固定', () => {
    expect(connectorImportTone('failed')).toBe('danger');
    expect(connectorImportTone('partial')).toBe('pending');
    expect(connectorImportTone('completed')).toBe('ok');
    expect(connectorErrorTone('open')).toBe('danger');
    expect(connectorErrorTone('taken_over')).toBe('pending');
    expect(connectorErrorTone('resolved')).toBe('ok');
  });

  it('单据工作台分区包含连接器', () => {
    const ids = ledgerSections.map((item) => item.id);
    expect(ids).toContain('connectors');
    expect(ledgerSections.find((item) => item.id === 'connectors')?.label).toBe('连接器');
  });

  it('C2–C4 通道清单、标签与同步方式固定', () => {
    expect(connectorChannels).toHaveLength(11);
    expect(connectorChannels).toContain('chuguan_contract');
    expect(connectorChannels).toContain('chuguan_payment');
    expect(connectorChannels).toContain('bank_statement');
    expect(connectorChannels).toContain('bank_receipt');
    expect(connectorChannels).toContain('weaver_oa_paid');
    expect(connectorChannels).toContain('weaver_oa_approval');
    expect(connectorChannelLabels.chuguan_payment).toBe('出管付款台账');
    expect(connectorChannelLabels.bank_receipt).toBe('银行回单');
    expect(connectorChannelLabels.weaver_oa_paid).toBe('泛微 OA 已付款清单');
    expect(connectorSyncModes).toEqual(['incremental', 'full']);
    expect(connectorSyncModeLabels.incremental).toBe('日增量');
    expect(connectorSyncModeLabels.full).toBe('月末全量');
  });
});

describe('C1 连接器工作台服务端渲染', () => {
  it('连接器分区展示账套选择、分区标签与空态提示，不显示伪造数值', () => {
    const html = renderToStaticMarkup(
      createElement(ConnectorsWorkbench, {
        session,
        books: [book],
        bookId: book.id,
        onBookChange: () => undefined,
      }),
    );
    expect(html).toContain('连接器');
    expect(html).toContain('合成租赁有限公司 · 2026年10月账套 · 2026-10');
    expect(html).toContain('统一适配器契约下的模板登记与业务联动通道');
    expect(html).toContain('通道与概览');
    expect(html).toContain('导入任务');
    expect(html).toContain('业务登记与匹配');
    expect(html).toContain('错误处理');
    expect(html).toContain('模板登记');
    expect(html).toContain('审计日志');
    expect(html).toContain('当前账套');
    expect(html).toContain('暂无连接器概览数据。');
    expect(html).not.toContain('ep-metric-card');
    expect(html).not.toContain('异常池');
  });

  it('未选择账套时不渲染任何连接器面板', () => {
    const html = renderToStaticMarkup(
      createElement(ConnectorsWorkbench, {
        session,
        books: [],
        bookId: '',
        onBookChange: () => undefined,
      }),
    );
    expect(html).toContain('暂无可访问账套');
    expect(html).toContain('尚未选择账套');
    expect(html).not.toContain('通道与概览');
  });
});
