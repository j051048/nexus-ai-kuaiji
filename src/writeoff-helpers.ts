import type { PoolTrace } from './pool-types';
import type {
  WriteoffBankAccount,
  WriteoffBankMeta,
  WriteoffDirection,
  WriteoffException,
  WriteoffOpenItem,
  WriteoffOrder,
  WriteoffOrderEvent,
  WriteoffOrderSummary,
  WriteoffPostedVoucher,
  WriteoffProposal,
  WriteoffReceipt,
  WriteoffScenario,
  WriteoffSourceType,
  WriteoffStatementLine,
  WriteoffVoucherSpec,
} from './writeoff-types';

export const encoded = encodeURIComponent;

export const errorMessage = (error: unknown) =>
  error instanceof Error ? error.message : '核销操作未确认，请读取最新回执。';

export const newIdempotencyKey = (prefix: string): string => {
  const random =
    typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
      ? crypto.randomUUID()
      : `${Date.now().toString(36)}-${Math.random().toString(16).slice(2)}`;
  return `${prefix}-${random}`;
};

export const parseCents = (text: string): number | null => {
  const cleaned = text.trim().replace(/,/g, '');
  if (!/^\d+(\.\d{1,2})?$/.test(cleaned)) return null;
  const [whole, fraction = ''] = cleaned.split('.');
  return Number(whole) * 100 + Number((fraction + '00').slice(0, 2));
};

export const money = (cents: number): string => (cents / 100).toFixed(2);

export const formatTime = (value?: string): string => {
  if (!value) return '—';
  return value.replace('T', ' ').slice(0, 16);
};

export const SCENARIO_LABELS: Record<string, string> = {
  rent_multi_month: '一笔收多月规费',
  multi_vehicle: '一笔多车',
  many_to_one: '多笔对一单',
  partial_collection: '部分收款',
  deposit_offset: '押金抵扣',
  refund: '退款',
  waiver: '减免',
  same_name_same_amount: '同名同额',
  duplicate_receipt: '重复回单',
  cross_period: '跨期',
  duplicate_confirm: '重复确认防护',
  other: '其他往来核销',
};

export const SOURCE_TYPE_LABELS: Record<string, string> = {
  receipt: '银行回单',
  statement_line: '银行流水',
  deposit: '押金/预收预付抵扣',
  manual: '手工往来核销',
};

export const DIRECTION_LABELS: Record<string, string> = { in: '收款', out: '付款' };

export const SUGGESTION_LABELS: Record<string, string> = {
  pending: '待接受建议',
  accepted: '已接受建议',
  rejected: '已拒绝建议',
};

export const WRITEOFF_LABELS: Record<string, string> = {
  open: '未核销',
  confirmed: '已确认核销',
  reversed: '已撤销',
};

export const VOUCHER_LABELS: Record<string, string> = {
  none: '未生成凭证',
  pending_review: '凭证待复核',
  approved: '已复核待过账',
  posted: '已过账',
};

export const MATCH_LABELS: Record<string, string> = {
  not_applicable: '无回单流水配对',
  suggested: '已有配对建议',
  confirmed: '回单流水已配对',
  exception: '配对异常',
};

export const RECEIPT_STATE_LABELS: Record<string, string> = {
  unmatched: '未匹配',
  ambiguous: '待人工判断',
  matched: '已匹配',
  exception: '异常',
};

export const STATEMENT_STATUS_LABELS: Record<string, string> = {
  unmatched: '未匹配',
  matched: '已匹配',
  excluded: '已排除',
};

export const ITEM_KIND_LABELS: Record<string, string> = {
  receivable: '应收',
  payable: '应付',
  advance_receipt: '预收',
  advance_payment: '预付',
  prepaid: '预付',
  unearned: '预收',
};

export type StageKey =
  'suggested' | 'confirm' | 'review' | 'post' | 'confirmed' | 'rejected' | 'reversed';

export const STAGE_LABELS: Record<StageKey, string> = {
  suggested: '待接受建议',
  confirm: '待确认核销',
  review: '待凭证复核',
  post: '待凭证过账',
  confirmed: '已确认核销',
  rejected: '已拒绝',
  reversed: '已撤销',
};

export const stageOf = (
  order: Pick<WriteoffOrderSummary, 'writeoff_status' | 'suggestion_status' | 'voucher_status'>,
): StageKey => {
  if (order.writeoff_status === 'reversed') return 'reversed';
  if (order.writeoff_status === 'confirmed') return 'confirmed';
  if (order.suggestion_status === 'rejected') return 'rejected';
  if (order.suggestion_status === 'pending') return 'suggested';
  if (order.voucher_status === 'pending_review') return 'review';
  if (order.voucher_status === 'approved') return 'post';
  return 'confirm';
};

export const ACTION_NEEDS_REASON: Record<string, boolean> = {
  accept: false,
  reject: true,
  confirm: false,
  review: true,
  post: false,
  reverse: true,
};

export const factTone = (key: string, status: string): string => {
  if (key === 'receipt_statement_match') {
    if (status === 'confirmed') return 'ok';
    if (status === 'suggested') return 'info';
    if (status === 'exception') return 'warn';
    return 'muted';
  }
  if (key === 'bank_entry_link') return status === 'linked' ? 'ok' : 'muted';
  if (key === 'subledger_allocation') {
    if (status === 'confirmed') return 'ok';
    if (status === 'reversed') return 'warn';
    return 'muted';
  }
  if (key === 'voucher_posting') {
    if (status === 'posted') return 'ok';
    if (status === 'approved' || status === 'pending_review') return 'info';
    return 'muted';
  }
  return 'muted';
};

export const actionNotice = (kind: string, order: WriteoffOrder): string => {
  switch (kind) {
    case 'accept':
      return `已接受建议（版本 ${order.version}）；尚未核销往来余额，请继续确认核销。`;
    case 'reject':
      return '已拒绝该建议；未改动往来余额与凭证。';
    case 'confirm':
      return order.existing_voucher
        ? '已确认核销：已关联既有凭证的银行分录并逐分核减往来余额。'
        : '已确认核销：已生成待复核的凭证草稿，往来余额将在过账时核减。';
    case 'review':
      return '凭证复核已通过；过账后才会正式记账并核销往来余额。';
    case 'post':
      return '已过账：凭证已正式生成，银行分录已关联，往来余额已逐分核减。';
    case 'reverse':
      return '已撤销核销：往来余额已按反向记录恢复，原凭证与银行分录关联保持不变。';
    default:
      return '操作已完成。';
  }
};

export const eventSummary = (event: WriteoffOrderEvent): string => {
  const detail = event.detail ?? {};
  const text = (key: string) =>
    detail[key] === undefined || detail[key] === null ? '' : String(detail[key]);
  switch (event.kind) {
    case 'created':
      return `创建核销单：金额 ${text('total')}，分摊 ${text('allocated')}，未分配 ${text('unallocated')}`;
    case 'suggestion_accepted':
      return '接受建议（仅确认方案，不改账）';
    case 'suggestion_rejected':
      return `拒绝建议${text('reason') ? `：${text('reason')}` : ''}`;
    case 'confirmed_existing_voucher':
      return '确认核销：只关联既有凭证的银行分录，并占用往来余额';
    case 'confirmed_pending_review':
      return '确认核销：生成手工凭证草稿，待独立复核';
    case 'voucher_reviewed':
      return '凭证复核通过，待过账';
    case 'posted':
      return `已过账${text('voucher_no') ? `：凭证 ${text('voucher_no')}` : ''}`;
    case 'reversed':
      return `撤销核销${text('reason') ? `：${text('reason')}` : ''}`;
    default:
      return event.kind;
  }
};

export type AllocationDraft = { itemId: string; amount: string };

export type CreateForm = {
  sourceType: WriteoffSourceType;
  receiptId: string;
  bankLineId: string;
  existingVoucherId: string;
  scenario: WriteoffScenario;
  counterpartyName: string;
  counterpartyId: string;
  contractNo: string;
  total: string;
  direction: WriteoffDirection;
  allocations: AllocationDraft[];
  bankAccountId: string;
  voucherMode: 'new' | 'existing';
  reason: string;
  idempotencyKey: string;
};

export type CreateContext = {
  bookId: string;
  period: string;
  receipts: WriteoffReceipt[];
  statementLines: WriteoffStatementLine[];
  openItems: WriteoffOpenItem[];
  postedVouchers: WriteoffPostedVoucher[];
  accounts: WriteoffBankAccount[];
  proposals: WriteoffProposal[];
};

export const defaultBankAccountId = (
  context: CreateContext,
  line?: WriteoffStatementLine | null,
): string => {
  const linked = line?.bank_account_id
    ? context.accounts.find(
        (account) => account.id === line.bank_account_id && account.ledger_account_id,
      )
    : undefined;
  if (linked) return linked.id;
  return context.accounts.find((account) => account.ledger_account_id)?.id ?? '';
};

export const blankCreateForm = (context: CreateContext): CreateForm => ({
  sourceType: 'manual',
  receiptId: '',
  bankLineId: '',
  existingVoucherId: '',
  scenario: 'other',
  counterpartyName: '',
  counterpartyId: '',
  contractNo: '',
  total: '',
  direction: 'in',
  allocations: [{ itemId: '', amount: '' }],
  bankAccountId: defaultBankAccountId(context),
  voucherMode: 'new',
  reason: '',
  idempotencyKey: newIdempotencyKey('wo-create'),
});

const linkedReceiptForLine = (
  context: CreateContext,
  line: WriteoffStatementLine,
): WriteoffReceipt | undefined => {
  const linked = line.linked_receipt_ids ?? [];
  const candidates = context.receipts.filter(
    (receipt) =>
      linked.includes(receipt.id) &&
      (receipt.state === 'unmatched' || receipt.state === 'ambiguous'),
  );
  return candidates.length === 1 ? candidates[0] : undefined;
};

export const receiptCreateForm = (context: CreateContext, receipt: WriteoffReceipt): CreateForm => {
  const proposal = context.proposals.find((item) => item.receipt_id === receipt.id);
  const base = blankCreateForm(context);
  const uniqueCandidate =
    receipt.match_state === 'unique' && receipt.candidates.length === 1
      ? receipt.candidates[0]
      : undefined;
  const candidateLine = uniqueCandidate
    ? context.statementLines.find((line) => line.id === uniqueCandidate.line_id)
    : undefined;
  const allocations: AllocationDraft[] =
    proposal && proposal.candidate_allocations.length > 0
      ? proposal.candidate_allocations.map((allocation) => ({
          itemId: allocation.item_id,
          amount: allocation.amount,
        }))
      : [{ itemId: '', amount: receipt.amount }];
  return {
    ...base,
    sourceType: 'receipt',
    receiptId: receipt.id,
    scenario: 'other',
    counterpartyName: receipt.counterparty_name,
    counterpartyId: proposal?.counterparty_id ?? '',
    contractNo: receipt.contract_no,
    total: receipt.amount,
    direction: receipt.direction,
    allocations,
    bankLineId: candidateLine ? candidateLine.id : '',
    bankAccountId: candidateLine
      ? defaultBankAccountId(context, candidateLine)
      : base.bankAccountId,
    reason: '银行回单核销',
  };
};

export const statementCreateForm = (
  context: CreateContext,
  line: WriteoffStatementLine,
): CreateForm => {
  const receipt = linkedReceiptForLine(context, line);
  if (receipt) {
    return { ...receiptCreateForm(context, receipt), bankLineId: line.id };
  }
  const base = blankCreateForm(context);
  const amount = money(Math.abs(line.amount_cents));
  return {
    ...base,
    sourceType: 'statement_line',
    bankLineId: line.id,
    counterpartyName: line.counterparty_name,
    contractNo: line.contract_no,
    total: amount,
    direction: line.direction,
    allocations: [{ itemId: '', amount }],
    bankAccountId: defaultBankAccountId(context, line),
    reason: '银行流水核销',
  };
};

export const proposalCreateForm = (
  context: CreateContext,
  proposal: WriteoffProposal,
): CreateForm => {
  const receipt = context.receipts.find((item) => item.id === proposal.receipt_id);
  if (receipt) {
    return { ...receiptCreateForm(context, receipt), reason: '按系统匹配建议创建核销单' };
  }
  const base = blankCreateForm(context);
  return {
    ...base,
    sourceType: 'receipt',
    receiptId: proposal.receipt_id,
    counterpartyName: proposal.counterparty_name,
    counterpartyId: proposal.counterparty_id ?? '',
    contractNo: proposal.contract_no,
    total: proposal.amount,
    direction: proposal.direction,
    allocations:
      proposal.candidate_allocations.length > 0
        ? proposal.candidate_allocations.map((allocation) => ({
            itemId: allocation.item_id,
            amount: allocation.amount,
          }))
        : [{ itemId: '', amount: proposal.amount }],
    reason: '按系统匹配建议创建核销单',
  };
};

export const validAllocations = (
  form: CreateForm,
  context: CreateContext,
): { item: WriteoffOpenItem; cents: number }[] => {
  const parts: { item: WriteoffOpenItem; cents: number }[] = [];
  for (const draft of form.allocations) {
    if (!draft.itemId) continue;
    const item = context.openItems.find((candidate) => candidate.id === draft.itemId);
    const cents = parseCents(draft.amount);
    if (!item || cents === null || cents <= 0) continue;
    parts.push({ item, cents });
  }
  return parts;
};

export const allocatedCents = (form: CreateForm, context: CreateContext): number =>
  validAllocations(form, context).reduce((sum, part) => sum + part.cents, 0);

export const resolveBankAccount = (
  form: CreateForm,
  context: CreateContext,
): WriteoffBankAccount | null => {
  const line = context.statementLines.find((item) => item.id === form.bankLineId);
  const chosen = context.accounts.find(
    (account) => account.id === form.bankAccountId && account.ledger_account_id,
  );
  if (chosen) return chosen;
  const linked = line?.bank_account_id
    ? context.accounts.find(
        (account) => account.id === line.bank_account_id && account.ledger_account_id,
      )
    : undefined;
  return linked ?? context.accounts.find((account) => account.ledger_account_id) ?? null;
};

export const buildVoucherSpec = (
  form: CreateForm,
  context: CreateContext,
): WriteoffVoucherSpec | null => {
  const parts = validAllocations(form, context);
  if (parts.length === 0) return null;
  const total = parts.reduce((sum, part) => sum + part.cents, 0);
  const account = resolveBankAccount(form, context);
  if (!account?.ledger_account_id || account.ledger_account_version === undefined) return null;
  const groups = new Map<string, { version: number; cents: number }>();
  for (const part of parts) {
    const existing = groups.get(part.item.control_account_id);
    if (existing && existing.version !== part.item.control_account_version) return null;
    groups.set(part.item.control_account_id, {
      version: part.item.control_account_version,
      cents: (existing?.cents ?? 0) + part.cents,
    });
  }
  const receipt = context.receipts.find((item) => item.id === form.receiptId);
  const line = context.statementLines.find((item) => item.id === form.bankLineId);
  const sourceDate = receipt?.trade_date ?? line?.line_date ?? `${context.period}-01`;
  const voucherDate =
    sourceDate.slice(0, 7) === context.period ? sourceDate : `${context.period}-01`;
  const ref =
    (receipt?.receipt_no ?? line?.serial_no ?? form.contractNo.trim() ?? '').slice(0, 80) || '核销';
  const inbound = form.direction === 'in';
  const bankLine = {
    account_id: account.ledger_account_id,
    account_version: Number(account.ledger_account_version),
    debit: inbound ? money(total) : '0.00',
    credit: inbound ? '0.00' : money(total),
    source_ref: ref,
  };
  const itemLines = [...groups.entries()].map(([accountId, group]) => ({
    account_id: accountId,
    account_version: group.version,
    debit: inbound ? '0.00' : money(group.cents),
    credit: inbound ? money(group.cents) : '0.00',
    source_ref: ref,
  }));
  const label = DIRECTION_LABELS[form.direction] ?? '收付';
  const sourceLabel = receipt
    ? `回单 ${receipt.receipt_no} `
    : line
      ? `流水 ${line.serial_no} `
      : '';
  const description = `${label}${sourceLabel}${form.counterpartyName.trim()} 核销`.slice(0, 200);
  return {
    voucher_date: voucherDate,
    voucher_type: '记',
    description,
    lines: inbound ? [bankLine, ...itemLines] : [...itemLines, bankLine],
  };
};

export const validateCreateForm = (form: CreateForm, context: CreateContext): string => {
  if (!form.counterpartyName.trim()) return '请填写交易对象名称（对方户名）。';
  if (form.reason.trim().length < 3) return '请填写不少于 3 个字的原因，便于审计追溯。';
  const total = parseCents(form.total);
  if (total === null || total <= 0) return '请填写大于 0 的核销金额，最多两位小数。';
  const receipt =
    form.sourceType === 'receipt'
      ? (context.receipts.find((item) => item.id === form.receiptId) ?? null)
      : null;
  if (form.sourceType === 'receipt') {
    if (!receipt) return '请选择来源回单。';
    if (receipt.state !== 'unmatched' && receipt.state !== 'ambiguous')
      return '该回单已匹配或已处理，不能再新建核销单。';
    if (receipt.amount_cents !== total) return '回单来源的核销金额必须与回单金额一致。';
  }
  const line = form.bankLineId
    ? (context.statementLines.find((item) => item.id === form.bankLineId) ?? null)
    : null;
  if (form.sourceType === 'statement_line' && !line) return '请选择来源银行流水。';
  if (line) {
    if (line.status !== 'unmatched') return '所选银行流水已匹配或已排除，请重新选择。';
    if (Math.abs(line.amount_cents) !== total) return '核销金额必须与关联银行流水金额一致。';
    if (receipt?.direction === 'in' && line.amount_cents <= 0)
      return '回单收款方向与流水贷方方向不一致。';
    if (receipt?.direction === 'out' && line.amount_cents >= 0)
      return '回单付款方向与流水借方方向不一致。';
  }
  const rawParts = form.allocations.filter(
    (draft) => draft.itemId !== '' || draft.amount.trim() !== '',
  );
  const parts = validAllocations(form, context);
  if (rawParts.length !== parts.length) return '每条分摊都需选择未结事项并填写大于 0 的金额。';
  if (parts.length === 0) return '至少需要一项候选分摊。';
  const ids = new Set<string>();
  for (const part of parts) {
    if (ids.has(part.item.id)) return '同一未结事项不能重复分配。';
    ids.add(part.item.id);
    if (part.item.status !== 'open' && part.item.status !== 'partial')
      return `未结事项 ${part.item.id.slice(0, 8)} 已结清或不可核销。`;
    if (part.cents > part.item.remaining_cents)
      return `对 ${part.item.counterparty_name} 的分配 ${money(part.cents)} 超过当前余额 ${part.item.remaining}。`;
  }
  const kinds = new Set(parts.map((part) => part.item.kind));
  const counterparties = new Set(parts.map((part) => part.item.counterparty_id));
  const controls = new Set(parts.map((part) => part.item.control_account_id));
  if (kinds.size > 1) return '同一核销单只能核销同一类往来事项。';
  if (counterparties.size > 1) return '同一核销单只能核销同一交易对象的往来。';
  if (controls.size > 1) return '同一核销单只能核销同一控制科目的往来。';
  if (form.counterpartyId && !counterparties.has(form.counterpartyId))
    return '核销单交易对象与未结事项交易对象不一致。';
  const allocated = parts.reduce((sum, part) => sum + part.cents, 0);
  if (allocated > total) return '分摊合计不能超过核销金额。';
  if ((receipt || line) && allocated !== total)
    return '有回单或银行流水来源的核销单必须全额分配，未分配金额请另行处理。';
  if (line && form.sourceType !== 'statement_line' && form.sourceType !== 'receipt')
    return '流水来源核销单的来源必须为银行流水或回单。';
  if (form.voucherMode === 'existing') {
    if (!form.existingVoucherId) return '请选择已过账的既有凭证。';
    const voucher = context.postedVouchers.find((item) => item.id === form.existingVoucherId);
    if (!voucher) return '所选既有凭证不在当前已过账凭证列表中。';
    if (
      line &&
      !voucher.bank_lines.some((bankLine) => bankLine.amount_cents === Math.abs(line.amount_cents))
    )
      return '所选既有凭证没有与银行流水金额一致的现金/银行分录，无法只关联。';
  } else if (!buildVoucherSpec(form, context)) {
    return '无法生成新凭证草稿：请检查银行账户是否已绑定现金/银行科目，以及分摊事项的科目版本是否一致。';
  }
  return '';
};

export const buildCreatePayload = (
  form: CreateForm,
  context: CreateContext,
): Record<string, unknown> => {
  const allocations = validAllocations(form, context).map((part) => ({
    item_id: part.item.id,
    amount: money(part.cents),
  }));
  const payload: Record<string, unknown> = {
    book_id: context.bookId,
    scenario: form.scenario,
    counterparty_name: form.counterpartyName.trim(),
    contract_no: form.contractNo.trim(),
    source_type: form.sourceType,
    total: money(parseCents(form.total) ?? 0),
    allocations,
    idempotency_key: form.idempotencyKey,
    reason: form.reason.trim(),
  };
  if (form.counterpartyId.trim()) payload.counterparty_id = form.counterpartyId.trim();
  if (form.sourceType === 'receipt' && form.receiptId) payload.receipt_id = form.receiptId;
  if (form.bankLineId) payload.bank_line_id = form.bankLineId;
  if (form.voucherMode === 'existing') {
    payload.existing_voucher_id = form.existingVoucherId;
  } else {
    const spec = buildVoucherSpec(form, context);
    if (spec) payload.voucher_spec = spec;
  }
  return payload;
};

const SAMPLE_VALUES: Record<string, string> = {
  回单编号: 'XCD20261216001',
  交易日期: '2026-12-16',
  记账日期: '2026-12-16',
  回单类型: '收款',
  业务类型: '收款',
  付款人名称: '虚构付款方',
  付款人账号: '622200009999',
  付款人户名: '虚构付款方',
  收款人名称: '虚构收款方',
  收款人账号: '622200001234',
  收款人户名: '虚构收款方',
  金额: '1200.00',
  '金额(小写)': '1200.00',
  用途: '虚构用途',
  摘要: '虚构摘要',
  交易用途: '虚构用途',
  关联合同号: 'HT-2026-001',
  合同编号: 'HT-2026-001',
  交易流水号: 'XLS20261216001',
  交易序号: 'XLS20261216001',
  账户名称: '虚构收款方',
  账号: '622200001234',
  账户户名: '虚构收款方',
  对方户名: '虚构付款方',
  对方单位名称: '虚构付款方',
  对方账号: '622200009999',
  借贷标志: '贷',
  发生额: '1200.00',
  账户余额: '15000.00',
  附言: '虚构附言',
  关联回单号: 'XCD20261216001',
};

export const sampleCsv = (
  meta: WriteoffBankMeta,
  kind: 'bank_receipt' | 'bank_statement',
): string => {
  const format = meta.formats[kind];
  const escape = (value: string) =>
    /[",\n]/.test(value) ? `"${value.replace(/"/g, '""')}"` : value;
  return [
    format.headers.map(escape).join(','),
    format.headers.map((header) => escape(SAMPLE_VALUES[header] ?? '')).join(','),
  ].join('\n');
};

export function receiptFocus(issue: PoolTrace | undefined, bookId: string) {
  if (
    !issue?.available ||
    issue.book_id !== bookId ||
    issue.trace_type !== 'writeoff' ||
    !issue.exception_id ||
    !issue.file_id
  )
    return null;
  if (issue.receipt_id)
    return {
      tab: 'receipts' as const,
      proof: issue.issue_kind === 'proxy_review' ? issue.receipt_id : undefined,
    };
  return { tab: issue.line_id ? ('statements' as const) : ('imports' as const), proof: undefined };
}

export function matchedLines(receipt: WriteoffReceipt, all: boolean) {
  const lines = receipt.candidates;
  if (
    lines.length !== receipt.candidate_count ||
    lines.some((line) => !line.line_id) ||
    new Set(lines.map((line) => line.line_id)).size !== lines.length
  )
    return null;
  return all ? lines : lines.slice(0, 3);
}

export function verifiedReceipt(
  trace: PoolTrace | undefined,
  bookId: string,
  receipts: WriteoffReceipt[],
  issues: Pick<
    WriteoffException,
    'id' | 'book_id' | 'kind' | 'source_id' | 'detail' | 'pool_status' | 'pool_version'
  >[],
) {
  if (!trace?.receipt_id || !receiptFocus(trace, bookId) || !trace.pool_version) return null;
  const issue = issues.find((x) => x.id === trace.exception_id && x.book_id === bookId);
  if (
    !issue ||
    issue.source_id !== trace.file_id ||
    issue.kind !== trace.issue_kind ||
    issue.detail.receipt_id !== trace.receipt_id ||
    issue.pool_version !== trace.pool_version ||
    !['open', 'acknowledged', 'in_progress'].includes(issue.pool_status)
  )
    return null;
  return (
    receipts.find(
      (r) =>
        r.id === trace.receipt_id &&
        r.book_id === bookId &&
        (r.state === 'unmatched' || r.state === 'ambiguous'),
    ) ?? null
  );
}
