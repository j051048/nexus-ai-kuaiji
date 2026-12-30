import WriteoffCandidates from './WriteoffCandidates';
import { PoolItemLink } from './PoolItemLink';
import type { PoolTrace } from './pool-types';
import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  ArrowLeft,
  CheckCircle2,
  FileUp,
  Plus,
  RefreshCw,
  Sparkles,
  TriangleAlert,
  X,
} from 'lucide-react';
import type { ReactNode } from 'react';
import { api } from './api';
import { bankImportKinds } from './writeoff-types';
import type { Session } from './types';
import './writeoff.css';
import { coverage, yuan } from './intake-progress';
import { WriteoffOrderDetail } from './WriteoffOrderDetail';
import type { WriteoffActionKind } from './WriteoffOrderDetail';
import { BusinessInvestigationPanel } from './BusinessInvestigationPanel';
import type { InvestigationKind } from './BusinessInvestigationPanel';
import {
  ACTION_NEEDS_REASON,
  DIRECTION_LABELS,
  RECEIPT_STATE_LABELS,
  SCENARIO_LABELS,
  SOURCE_TYPE_LABELS,
  STAGE_LABELS,
  STATEMENT_STATUS_LABELS,
  SUGGESTION_LABELS,
  actionNotice,
  allocatedCents,
  blankCreateForm,
  buildCreatePayload,
  buildVoucherSpec,
  defaultBankAccountId,
  receiptFocus,
  verifiedReceipt,
  encoded,
  errorMessage,
  formatTime,
  money,
  newIdempotencyKey,
  parseCents,
  proposalCreateForm,
  receiptCreateForm,
  sampleCsv,
  stageOf,
  statementCreateForm,
  validAllocations,
  validateCreateForm,
} from './writeoff-helpers';
import type { AllocationDraft, CreateContext, CreateForm } from './writeoff-helpers';
import type {
  WriteoffBankAccount,
  WriteoffBankMeta,
  WriteoffImportResponse,
  WriteoffOpenItem,
  WriteoffOrder,
  WriteoffOverview,
  WriteoffProposal,
  WriteoffReceipt,
  WriteoffStatementLine,
} from './writeoff-types';

type Tab = 'receipts' | 'statements' | 'orders' | 'exceptions' | 'imports';

type ActionState = {
  kind: WriteoffActionKind;
  order: WriteoffOrder;
  reason: string;
  idempotencyKey: string;
  error: string;
};

type ImportFormState = {
  bank: string;
  kind: 'bank_receipt' | 'bank_statement';
  filename: string;
  content: string;
  bankAccountId: string;
  reason: string;
  idempotencyKey: string;
};

const ACTION_TITLES: Record<WriteoffActionKind, string> = {
  reject: '拒绝核销建议',
  confirm: '确认核销',
  review: '凭证复核',
  post: '过账并核销',
  reverse: '撤销核销',
};

const ACTION_SUBMITS: Record<WriteoffActionKind, string> = {
  reject: '确认拒绝',
  confirm: '确认核销',
  review: '通过复核',
  post: '确认过账并核销',
  reverse: '确认撤销',
};

const ACTION_NOTES: Record<WriteoffActionKind, string> = {
  reject: '拒绝后流程终止：不改动往来余额、凭证或银行分录关联。',
  confirm:
    '确认核销只确认方案：已有凭证时仅关联银行分录并核销往来；新凭证时先生成待复核草稿，须经独立复核与过账后才正式记账并核减余额。',
  review: '复核须由独立于制单人的复核人完成；复核通过后进入待过账，尚不核减余额。',
  post: '过账会在同一事务内生成正式凭证、关联银行分录并逐分核减往来余额。',
  reverse: '撤销只反向恢复往来余额并保留反向记录；原凭证、银行分录关联与回单流水配对不改写。',
};

const ProxyChecks = lazy(() => import('./ProxyChecks'));
const EMPTY_OPEN_ITEMS: WriteoffOpenItem[] = [];

function WriteoffDialog({
  label,
  busy,
  onClose,
  children,
}: {
  label: string;
  busy: boolean;
  onClose: () => void;
  children: ReactNode;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const element = dialog.current;
    const opener = document.activeElement;
    element?.showModal();
    return () => {
      element?.close();
      if (opener instanceof HTMLElement && opener.isConnected) opener.focus();
    };
  }, []);
  return (
    <dialog
      ref={dialog}
      className="modal"
      style={{ width: 'fit-content', maxWidth: '100vw', maxHeight: '94dvh' }}
      aria-label={label}
      onCancel={(event) => {
        event.preventDefault();
        if (!busy) onClose();
      }}
    >
      {children}
    </dialog>
  );
}

function proposalHint(proposal: WriteoffProposal) {
  if (proposal.match_state === 'none') return '请补充银行流水，再重新匹配。';
  if (proposal.match_state !== 'unique' || proposal.candidates.length !== 1)
    return '请先核对候选流水，确认唯一匹配。';
  if (!proposal.candidate_allocations.length || proposal.unallocated_cents !== 0)
    return '请补充未结事项，核对可分摊金额。';
  return '';
}

import { pendingFile } from './bank-batch';
export function WriteoffWorkbench({
  batch,
  session,
  bookId,
  embedded = false,
  onBack,
  onBusyChange,
  onChanged,
  initialOrderId = '',
  focusIssue,
}: {
  session: Session;
  bookId: string;
  embedded?: boolean;
  batch?: { id: string; kind: string };
  onBack?: () => void;
  onBusyChange?: (busy: boolean) => void;
  onChanged?: () => void;
  initialOrderId?: string;
  focusIssue?: PoolTrace;
}) {
  const [overview, setOverview] = useState<WriteoffOverview | null>(null);
  const [accounts, setAccounts] = useState<WriteoffBankAccount[]>([]);
  const [openItemSearch, setOpenItemSearch] = useState<{
    items: WriteoffOpenItem[];
    pinned: WriteoffOpenItem[];
    query: string;
    searching: boolean;
    offset: number;
    total: number | null;
    hasMore: boolean;
  }>({
    items: EMPTY_OPEN_ITEMS,
    pinned: EMPTY_OPEN_ITEMS,
    query: '',
    searching: false,
    offset: 0,
    total: null,
    hasMore: false,
  });
  const searchSeqRef = useRef(0);
  const [banks, setBanks] = useState<WriteoffBankMeta[]>([]);
  const [proposals, setProposals] = useState<WriteoffProposal[]>([]);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const origin = receiptFocus(focusIssue, bookId);
  const entryTab = batch?.kind === 'bank_statement' ? 'statements' : (origin?.tab ?? 'receipts');
  const [tab, setTab] = useState<Tab>(entryTab);
  const [focus, setFocus] = useState(!!focusIssue);
  const poolOrigin =
    focus && origin && focusIssue?.receipt_id && focusIssue.exception_id && focusIssue.pool_version
      ? { exception_id: focusIssue.exception_id, version: focusIssue.pool_version }
      : undefined;
  const [order, setOrder] = useState<WriteoffOrder | null>(null);
  const [proofOpen, setProofOpen] = useState(false);
  const [orderLoading, setOrderLoading] = useState(false);
  const [createOpen, setCreateOpen] = useState(false);
  const [createForm, setCreateForm] = useState<CreateForm | null>(null);
  const [createError, setCreateError] = useState('');
  const [importOpen, setImportOpen] = useState(false);
  const [importForm, setImportForm] = useState<ImportFormState | null>(null);
  const [importError, setImportError] = useState('');
  const [action, setAction] = useState<ActionState | null>(null);
  const [suggesting, setSuggesting] = useState(false);
  const [investigationTarget, setInvestigationTarget] = useState<{
    kind: InvestigationKind;
    targetId: string;
    label: string;
    tab: 'receipts' | 'statements';
  } | null>(null);
  const rowRefs = useRef<Record<string, HTMLTableRowElement | null>>({});

  const scope = `${session.scope_key}:${bookId}`;
  const overviewUrl =
    '/writeoff/overview?book_id=' +
    encoded(bookId) +
    (origin && focusIssue?.exception_id ? '&exception_id=' + encoded(focusIssue.exception_id) : '');
  const [candidateReceipt, chooseReceipt] = useState<WriteoffReceipt | null>(null);
  const scopeRef = useRef(scope);
  scopeRef.current = scope;
  const active = useRef(true);
  const epoch = useRef(0);
  const busyRef = useRef(false);
  const lastInitialOrder = useRef('');
  const loadedOrderId = useRef('');

  useEffect(() => {
    active.current = true;
    return () => {
      active.current = false;
    };
  }, []);

  useEffect(() => {
    setOverview(null);
    setAccounts([]);
    searchSeqRef.current += 1;
    setOpenItemSearch({
      items: EMPTY_OPEN_ITEMS,
      pinned: EMPTY_OPEN_ITEMS,
      query: '',
      searching: false,
      offset: 0,
      total: null,
      hasMore: false,
    });
    setBanks([]);
    setProposals([]);
    setOrder(null);
    setTab(entryTab);
    setFocus(!!focusIssue);
    setProofOpen(!!origin?.proof);
    chooseReceipt(null);
    setCreateOpen(false);
    setCreateForm(null);
    setImportOpen(false);
    setImportForm(null);
    setAction(null);
    setNotice('');
    setError('');
    setBusy(false);
    busyRef.current = false;
    lastInitialOrder.current = '';
    loadedOrderId.current = '';
  }, [scope, entryTab, focusIssue, origin?.proof]);

  const load = useCallback(
    async (signal?: AbortSignal) => {
      const captured = scope;
      const stamp = ++epoch.current;
      setLoading(true);
      try {
        const [value, accountValue] = await Promise.all([
          api<WriteoffOverview>(overviewUrl, session, {
            signal,
            force: true,
          }),
          api<{ accounts: WriteoffBankAccount[] }>(
            `/subledger/bank-accounts?book_id=${encoded(bookId)}`,
            session,
            { signal, force: true },
          ),
        ]);
        if (
          !active.current ||
          signal?.aborted ||
          captured !== scopeRef.current ||
          stamp !== epoch.current
        )
          return;
        if (value.book_id !== bookId) throw new Error('账套已变化，请重新打开核销。');
        setOverview(value);
        setProposals([]);
        setAccounts(accountValue.accounts);
        setError('');
      } catch (failure) {
        if (
          active.current &&
          !signal?.aborted &&
          captured === scopeRef.current &&
          stamp === epoch.current
        ) {
          setOverview(null);
          setError(errorMessage(failure));
        }
      } finally {
        if (active.current && captured === scopeRef.current && stamp === epoch.current)
          setLoading(false);
      }
    },
    [bookId, scope, session, overviewUrl],
  );

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  useEffect(() => {
    const locked =
      busy || loading || orderLoading || suggesting || createOpen || importOpen || !!action;
    onBusyChange?.(locked);
    return () => onBusyChange?.(false);
  }, [busy, loading, orderLoading, suggesting, createOpen, importOpen, action, onBusyChange]);

  async function refreshOverview() {
    const captured = scope;
    const stamp = ++epoch.current;
    const value = await api<WriteoffOverview>(overviewUrl, session, {
      force: true,
    });
    if (active.current && captured === scopeRef.current && stamp === epoch.current) {
      if (value.book_id !== bookId) throw new Error('账套已变化，请重新打开核销。');
      setOverview(value);
      setProposals([]);
    }
  }

  const openOrder = useCallback(
    async (id: string) => {
      const captured = scope;
      setOrderLoading(true);
      try {
        const value = await api<WriteoffOrder>(`/writeoff/orders/${encoded(id)}`, session, {
          force: true,
        });
        if (active.current && captured === scopeRef.current) {
          if (loadedOrderId.current !== value.id) {
            loadedOrderId.current = value.id;
            setAction(null);
          }
          setOrder(value);
          setError('');
        }
      } catch (failure) {
        if (active.current && captured === scopeRef.current) {
          setError(errorMessage(failure));
          setOrder(null);
        }
      } finally {
        if (active.current && captured === scopeRef.current) setOrderLoading(false);
      }
    },
    [scope, session],
  );

  useEffect(() => {
    if (!initialOrderId || lastInitialOrder.current === initialOrderId) return;
    lastInitialOrder.current = initialOrderId;
    void openOrder(initialOrderId);
  }, [initialOrderId, openOrder]);

  async function run(work: () => Promise<void>) {
    if (busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    setError('');
    const captured = scope;
    try {
      await work();
    } catch (failure) {
      if (active.current && captured === scopeRef.current) setError(errorMessage(failure));
    } finally {
      busyRef.current = false;
      if (active.current) setBusy(false);
    }
  }

  const canEdit = overview?.permissions.edit === true;
  const canReview = !!overview?.permissions.review;
  const importKinds = bankImportKinds(overview?.permissions);
  const importDisabled = busy || !!overview?.period_locked || !importKinds.length;
  const importHint = !importKinds.length ? '回单由核算会计登记，流水需有复核权限' : undefined;
  const periodLocked = !!overview?.period_locked;

  const mergedOpenItems = useMemo(() => {
    const base = overview?.open_items ?? EMPTY_OPEN_ITEMS;
    if (!openItemSearch.pinned.length && !openItemSearch.items.length) return base;
    const seen = new Set<string>();
    const combined: WriteoffOpenItem[] = [];
    for (const list of [base, openItemSearch.pinned, openItemSearch.items]) {
      for (const item of list) {
        if (seen.has(item.id)) continue;
        seen.add(item.id);
        combined.push(item);
      }
    }
    return combined;
  }, [overview?.open_items, openItemSearch.pinned, openItemSearch.items]);

  const createContext: CreateContext = useMemo(
    () => ({
      bookId,
      period: overview?.period ?? '',
      receipts: overview?.receipts ?? [],
      statementLines: overview?.statement_lines ?? [],
      openItems: mergedOpenItems,
      postedVouchers: overview?.posted_vouchers ?? [],
      accounts,
      proposals,
    }),
    [accounts, bookId, mergedOpenItems, overview, proposals],
  );

  async function loadSuggestions() {
    if (suggesting || busyRef.current) return;
    if (!overview) return;
    if (focus && (!origin || !focusIssue?.receipt_id)) {
      setError('当前事项没有可核对的回单，请先查看导入依据。');
      return;
    }
    setSuggesting(true);
    setError('');
    const captured = scope;
    const receiptId = focus && origin ? focusIssue?.receipt_id : undefined;
    try {
      const value = await api<{ proposals: WriteoffProposal[]; note: string }>(
        '/writeoff/suggestions',
        session,
        { method: 'POST', body: { book_id: bookId, receipt_id: receiptId } },
      );
      if (active.current && captured === scopeRef.current) {
        setProposals(
          receiptId ? value.proposals.filter((p) => p.receipt_id === receiptId) : value.proposals,
        );
        setNotice(value.note || `已生成 ${value.proposals.length} 条系统匹配建议。`);
      }
    } catch (failure) {
      if (active.current && captured === scopeRef.current) setError(errorMessage(failure));
    } finally {
      if (active.current && captured === scopeRef.current) setSuggesting(false);
    }
  }

  function openCreate(form: CreateForm) {
    setCreateError('');
    setCreateForm(form);
    setCreateOpen(true);
  }

  function proposalAction(proposal: WriteoffProposal) {
    const hint = proposalHint(proposal);
    if (hint) return <span className="writeoff-muted">{hint}</span>;
    return (
      <button
        type="button"
        className="button primary small"
        disabled={busy || loading || suggesting || !canEdit || periodLocked}
        onClick={() => {
          const form = proposalCreateForm(createContext, proposal);
          if (form.bankLineId !== proposal.candidates[0].line_id) {
            setError('银行流水已变化，请刷新数据后重新匹配。');
            return;
          }
          const problem = validateCreateForm(form, createContext);
          if (problem) {
            setError(problem);
            return;
          }
          openCreate(form);
        }}
      >
        按建议建单
      </button>
    );
  }

  function beginReceipt(receipt: WriteoffReceipt) {
    openCreate(receiptCreateForm({ ...createContext, proposals: [] }, receipt));
  }

  function pickLine(receipt: WriteoffReceipt, id: string) {
    chooseReceipt(null);
    const line = createContext.statementLines.find(
      (l) => l.id === id && l.book_id === bookId && l.status === 'unmatched',
    );
    if (
      !line ||
      !receipt.candidates.some((c) => c.line_id === id) ||
      !createContext.receipts.includes(receipt)
    ) {
      setError('流水或回单已变化，请刷新后重新核对。');
      return;
    }
    openCreate({
      ...receiptCreateForm({ ...createContext, proposals: [] }, receipt),
      bankLineId: id,
      bankAccountId: defaultBankAccountId(createContext, line),
    });
  }

  function beginStatement(line: WriteoffStatementLine) {
    openCreate(statementCreateForm({ ...createContext, proposals: [] }, line));
  }

  function openInvestigation(
    kind: InvestigationKind,
    targetId: string,
    label: string,
    tab: 'receipts' | 'statements',
  ) {
    setInvestigationTarget({ kind, targetId, label, tab });
  }

  function closeInvestigation(returnToRow: boolean) {
    const target = investigationTarget;
    setInvestigationTarget(null);
    if (!target || !returnToRow) return;
    setTab(target.tab);
    const key = `${target.tab === 'receipts' ? 'receipt' : 'statement'}:${target.targetId}`;
    window.setTimeout(() => {
      const row = rowRefs.current[key];
      if (row) {
        row.scrollIntoView({ block: 'center' });
        row.focus();
      }
    }, 80);
  }

  async function searchOpenItems(query: string, nextOffset = 0, append = false) {
    const captured = scopeRef.current;
    const seq = ++searchSeqRef.current;
    setCreateError('');
    setOpenItemSearch((current) => ({ ...current, searching: true }));
    try {
      const params = new URLSearchParams({
        book_id: bookId,
        limit: '50',
        offset: String(nextOffset),
      });
      if (query.trim()) params.set('q', query.trim());
      const result = await api<{
        items: WriteoffOpenItem[];
        total?: number;
        offset?: number;
        has_more?: boolean;
      }>(`/writeoff/open-items?${params.toString()}`, session, { force: true });
      if (!active.current || captured !== scopeRef.current || seq !== searchSeqRef.current) return;
      setOpenItemSearch((current) => {
        const merged = append
          ? [
              ...current.items,
              ...result.items.filter((x) => !current.items.some((e) => e.id === x.id)),
            ]
          : result.items;
        return {
          ...current,
          items: merged,
          offset: result.offset ?? nextOffset,
          total: typeof result.total === 'number' ? result.total : merged.length,
          hasMore: Boolean(result.has_more),
          searching: false,
        };
      });
    } catch (failure) {
      if (!active.current || captured !== scopeRef.current || seq !== searchSeqRef.current) return;
      setOpenItemSearch((current) => ({
        ...current,
        items: EMPTY_OPEN_ITEMS,
        offset: 0,
        total: null,
        hasMore: false,
        searching: false,
      }));
      setCreateError(errorMessage(failure));
    }
  }

  function beginBlank() {
    openCreate(blankCreateForm(createContext));
  }

  function patchCreate(patch: Partial<CreateForm>) {
    setCreateForm((form) => (form ? { ...form, ...patch } : form));
    setCreateError('');
  }

  function patchAllocation(index: number, patch: Partial<AllocationDraft>) {
    if (patch.itemId) {
      const picked = mergedOpenItems.find((candidate) => candidate.id === patch.itemId);
      if (picked) {
        setOpenItemSearch((current) =>
          current.pinned.some((existing) => existing.id === picked.id)
            ? current
            : { ...current, pinned: [...current.pinned, picked] },
        );
      }
    }
    setCreateForm((form) =>
      form
        ? {
            ...form,
            allocations: form.allocations.map((row, rowIndex) =>
              rowIndex === index ? { ...row, ...patch } : row,
            ),
          }
        : form,
    );
    setCreateError('');
  }

  async function submitCreate() {
    if (!createForm || busyRef.current) return;
    const message = validateCreateForm(createForm, createContext);
    if (message) {
      setCreateError(message);
      return;
    }
    busyRef.current = true;
    setBusy(true);
    setCreateError('');
    const captured = scope;
    try {
      const value = await api<{ order: WriteoffOrder; replay?: boolean }>(
        '/writeoff/orders',
        session,
        {
          method: 'POST',
          body: { ...buildCreatePayload(createForm, createContext), pool_origin: poolOrigin },
        },
      );
      if (!active.current || captured !== scopeRef.current) return;
      setCreateOpen(false);
      setCreateForm(null);
      setOrder(value.order);
      setTab('orders');
      setNotice(
        value.replay
          ? '该核销单此前已创建，已打开原核销单。'
          : '已创建核销单草稿。下一步：接受建议 → 确认核销 →（如为新凭证）凭证复核 → 过账并核销。',
      );
      await refreshOverview();
      onChanged?.();
    } catch (failure) {
      if (active.current && captured === scopeRef.current) setCreateError(errorMessage(failure));
    } finally {
      busyRef.current = false;
      if (active.current) setBusy(false);
    }
  }

  async function beginImport() {
    const kind = importKinds[0];
    if (!kind || periodLocked) return;
    // The import format catalogue is not needed for receipt verification or write-off.
    const stamp = epoch.current;
    const result = await api<{ banks: WriteoffBankMeta[] }>('/writeoff/banks', session, {
      force: true,
    });
    if (!active.current || scopeRef.current !== scope || epoch.current !== stamp) return;
    const firstBank = result.banks[0]?.bank;
    if (!firstBank) throw new Error('未取得可用的银行导入模板，请稍后重试。');
    setBanks(result.banks);
    const defaultAccount = accounts.find((account) => account.ledger_account_id)?.id ?? '';
    setImportError('');
    setImportForm({
      bank: firstBank,
      kind,
      filename: `${firstBank}_${kind}_${new Date().toISOString().slice(0, 10).replace(/-/g, '')}.csv`,
      content: '',
      bankAccountId: defaultAccount,
      reason: '银行文件导入',
      idempotencyKey: newIdempotencyKey('wo-import'),
    });
    setImportOpen(true);
  }

  function patchImport(patch: Partial<ImportFormState>) {
    setImportForm((form) => (form ? { ...form, ...patch } : form));
    setImportError('');
  }

  function fillImportSample() {
    if (!importForm) return;
    const meta = banks.find((item) => item.bank === importForm.bank);
    if (!meta) return;
    patchImport({
      content: sampleCsv(meta, importForm.kind),
      filename:
        importForm.filename ||
        `${importForm.bank}_${importForm.kind}_${new Date().toISOString().slice(0, 10).replace(/-/g, '')}.csv`,
    });
  }

  async function submitImport() {
    if (!importForm || busyRef.current) return;
    if (periodLocked || !importKinds.includes(importForm.kind)) {
      setImportError('本期已关闭或文件导入权限已变化，请刷新核对。');
      return;
    }
    if (!importForm.filename.trim()) {
      setImportError('请填写文件名。');
      return;
    }
    if (!importForm.content.trim()) {
      setImportError('请粘贴 CSV 文件内容。');
      return;
    }
    if (importForm.reason.trim().length < 3) {
      setImportError('请填写不少于 3 个字的导入原因。');
      return;
    }
    busyRef.current = true;
    setBusy(true);
    setImportError('');
    const captured = scope;
    try {
      const body: Record<string, unknown> = {
        book_id: bookId,
        bank: importForm.bank,
        kind: importForm.kind,
        filename: importForm.filename.trim(),
        content: importForm.content,
        reason: importForm.reason.trim(),
        idempotency_key: importForm.idempotencyKey,
      };
      if (importForm.bankAccountId) body.bank_account_id = importForm.bankAccountId;
      const value = await api<WriteoffImportResponse>('/writeoff/imports', session, {
        method: 'POST',
        body,
      });
      if (!active.current || captured !== scopeRef.current) return;
      setImportOpen(false);
      setImportForm(null);
      const file = value.file;
      setNotice(
        value.replay
          ? `该文件此前已导入（${file.filename}），未重复入账。`
          : `导入完成：新增 ${file.imported_rows} 行，重复跳过 ${file.duplicate_rows} 行，拒绝 ${file.rejected_rows} 行，异常池登记 ${file.exception_count} 条。`,
      );
      setTab(file.kind === 'bank_statement' ? 'statements' : 'receipts');
      await refreshOverview();
      onChanged?.();
    } catch (failure) {
      if (active.current && captured === scopeRef.current) setImportError(errorMessage(failure));
    } finally {
      busyRef.current = false;
      if (active.current) setBusy(false);
    }
  }

  async function acceptOrder() {
    if (!order) return;
    const current = order;
    await run(async () => {
      const value = await api<WriteoffOrder>(
        `/writeoff/orders/${encoded(current.id)}/accept`,
        session,
        { method: 'POST', body: { expected_version: current.version } },
      );
      if (!active.current) return;
      setOrder(value);
      setNotice(actionNotice('accept', value));
      await refreshOverview();
      onChanged?.();
    });
  }

  function beginAction(kind: WriteoffActionKind) {
    if (!order) return;
    setError('');
    setAction({
      kind,
      order,
      reason: '',
      idempotencyKey: newIdempotencyKey(`wo-${kind}`),
      error: '',
    });
  }

  async function submitAction() {
    if (!action || busyRef.current) return;
    const { kind, order: current, idempotencyKey } = action;
    const reason = action.reason.trim();
    if (ACTION_NEEDS_REASON[kind] && reason.length < 3) {
      setAction({ ...action, error: '请填写不少于 3 个字的原因，便于审计追溯。' });
      return;
    }
    let body: Record<string, unknown>;
    if (kind === 'reject') body = { expected_version: current.version, reason };
    else if (kind === 'confirm') body = { expected_version: current.version, reason };
    else if (kind === 'review')
      body = {
        expected_version: current.version,
        expected_review_version: current.voucher_review?.version ?? 0,
        expected_policy_version: current.voucher_review?.policy_version ?? 0,
        reason,
      };
    else if (kind === 'post')
      body = {
        expected_version: current.version,
        expected_review_version: current.voucher_review?.version ?? 0,
      };
    else
      body = {
        expected_version: current.version,
        idempotency_key: idempotencyKey,
        reason,
      };
    busyRef.current = true;
    setBusy(true);
    const captured = scope;
    try {
      const value = await api<WriteoffOrder>(
        `/writeoff/orders/${encoded(current.id)}/${kind}`,
        session,
        { method: 'POST', body },
      );
      if (!active.current || captured !== scopeRef.current) return;
      setOrder(value);
      setAction(null);
      setNotice(actionNotice(kind, value));
      await refreshOverview();
      onChanged?.();
    } catch (failure) {
      if (active.current && captured === scopeRef.current)
        setAction((prev) => (prev ? { ...prev, error: errorMessage(failure) } : prev));
    } finally {
      busyRef.current = false;
      if (active.current) setBusy(false);
    }
  }

  async function refreshOrder() {
    if (!order) return;
    const current = order;
    await run(async () => {
      const value = await api<WriteoffOrder>(`/writeoff/orders/${encoded(current.id)}`, session, {
        force: true,
      });
      if (!active.current) return;
      setOrder(value);
      await refreshOverview();
    });
  }

  const Wrapper = embedded ? 'div' : 'main';
  const pending = batch ? pendingFile(overview, bookId, batch.id) : null;
  const focusedReceipt =
    focus && overview
      ? verifiedReceipt(focusIssue, bookId, overview.receipts, overview.exceptions)
      : null;
  const receipts =
    pending?.receipts ??
    (overview?.receipts ?? []).filter(
      (r) => !focus || (!!origin && r.id === focusIssue?.receipt_id),
    );
  const pairing = coverage(overview?.receipts ?? []);
  const statementLines =
    pending?.lines ??
    (overview?.statement_lines ?? []).filter(
      (r) => !focus || (!!origin && r.id === focusIssue?.line_id),
    );
  const orders = (overview?.orders ?? []).filter(
    (o) =>
      !batch ||
      overview?.receipts.some((r) => r.source_file_id === batch.id && r.id === o.receipt_id) ||
      overview?.statement_lines.some(
        (l) => l.source_file_id === batch.id && l.id === o.bank_line_id,
      ),
  );
  const exceptions = overview?.exceptions ?? [];
  const files = (overview?.files ?? []).filter(
    (f) => !focus || (!!origin && f.id === focusIssue?.file_id),
  );
  const proposalByReceipt = new Map(proposals.map((item) => [item.receipt_id, item]));
  const createAllocated = createForm ? allocatedCents(createForm, createContext) : 0;
  const createTotal = createForm ? (parseCents(createForm.total) ?? 0) : 0;
  const createSpec = createForm ? buildVoucherSpec(createForm, createContext) : null;
  const importMeta = importForm
    ? (banks.find((item) => item.bank === importForm.bank) ?? null)
    : null;

  if (overview && focus && (!origin || (focusIssue?.receipt_id && !focusedReceipt))) {
    return <p role="alert">该事项已变更、已处理或当前不可办理。请返回待办刷新后重新打开。</p>;
  }
  return (
    <Wrapper
      className={'writeoff-workbench' + (embedded ? ' embedded' : '')}
      data-work-book={bookId}
      data-work-source="bank"
      data-work-busy={busy || loading || orderLoading || suggesting}
    >
      {embedded ? (
        <section className="book-embedded-heading">
          <div>
            <p>回单、流水配对、银行分录关联、往来核销与凭证记账是四种独立事实，逐项留痕可追溯。</p>
          </div>
          <div className="writeoff-heading-actions">
            {pending && (
              <>
                <strong>本批待核对 {pending.count} 笔</strong>
                <button
                  className="rw-btn"
                  type="button"
                  disabled={busy || orderLoading || suggesting}
                  onClick={onBack}
                >
                  返回原批次
                </button>
              </>
            )}
            <button
              type="button"
              className="button secondary small"
              disabled={busy || loading || !overview}
              onClick={() => void load()}
            >
              <RefreshCw size={15} />
              刷新
            </button>
          </div>
        </section>
      ) : (
        <section className="page-heading">
          <div>
            <p className="eyebrow">往来款项 · 银行回单与流水核销</p>
            <h1>回单、流水、核销与凭证，分别记清每一笔。</h1>
            <p className="page-description">
              导入银行回单与流水，按候选分摊核销应收应付；接受建议、确认核销、凭证复核与过账分别留痕，逐分守恒。
            </p>
          </div>
          <div className="writeoff-heading-actions">
            {onBack && (
              <button type="button" className="button secondary" disabled={busy} onClick={onBack}>
                <ArrowLeft size={15} />
                返回账套
              </button>
            )}
            <button
              type="button"
              className="button secondary"
              disabled={busy || loading || !overview}
              onClick={() => void load()}
            >
              <RefreshCw size={15} />
              刷新数据
            </button>
          </div>
        </section>
      )}

      {error && (
        <p className="inline-error" role="alert">
          <TriangleAlert size={16} />
          {error}
        </p>
      )}
      {notice && (
        <p className="form-success" role="status">
          {notice}
        </p>
      )}

      {!overview && loading && (
        <p className="writeoff-loading">正在读取回单、银行流水与往来余额…</p>
      )}
      {!overview && !loading && !error && (
        <p className="writeoff-loading">尚未读取到当前账套的核销数据。</p>
      )}

      {candidateReceipt &&
        overview?.book_id === bookId &&
        receipts.includes(candidateReceipt) &&
        !order && (
          <WriteoffCandidates
            key={candidateReceipt.id}
            receipt={candidateReceipt}
            onClose={() => chooseReceipt(null)}
            onSelect={
              canEdit && !busy && !loading && !periodLocked
                ? (id) => pickLine(candidateReceipt, id)
                : undefined
            }
            onCheck={
              canEdit && !busy && !periodLocked
                ? () => {
                    chooseReceipt(null);
                    openInvestigation(
                      'bank_unmatched',
                      candidateReceipt.id,
                      '银行回单 ' + candidateReceipt.receipt_no,
                      'receipts',
                    );
                  }
                : undefined
            }
          />
        )}
      {overview && !order && (
        <>
          {focusedReceipt && (
            <div className="wo-roll">
              <strong>
                {focusedReceipt.receipt_no} · {focusedReceipt.counterparty_name} ·{' '}
                {focusedReceipt.amount} 元
              </strong>
              {origin?.proof ? (
                <p>疑似代付。先核实合同人和付款人，再由出纳核实原件。仅凭金额一致不能核销。</p>
              ) : (
                <button
                  type="button"
                  className="button secondary small"
                  disabled={busy || loading}
                  onClick={() => chooseReceipt(focusedReceipt)}
                >
                  核对候选流水
                </button>
              )}
            </div>
          )}
          {!batch &&
            overview.book_id === bookId &&
            (canEdit || canReview) &&
            (!focus || !!origin?.proof) && (
              <details open={proofOpen} onToggle={(e) => setProofOpen(e.currentTarget.open)}>
                <summary>代付核实与补证</summary>
                {proofOpen && (
                  <Suspense fallback={<p>正在读取代付资料…</p>}>
                    <ProxyChecks
                      key={scope + (focus ? (origin?.proof ?? '') : '')}
                      focusReceipt={focus ? origin?.proof : undefined}
                      poolOrigin={poolOrigin}
                      session={session}
                      overview={overview}
                      run={run}
                      busy={busy}
                      prepare={(receipt, item) => {
                        setOpenItemSearch((current) => ({ ...current, pinned: [item] }));
                        openCreate({
                          ...receiptCreateForm(createContext, receipt),
                          counterpartyId: item.counterparty_id,
                          counterpartyName: item.counterparty_name,
                          allocations: [{ itemId: item.id, amount: receipt.amount }],
                          reason: '出纳核实代付款 · ' + receipt.receipt_no,
                        });
                      }}
                    />
                  </Suspense>
                )}
              </details>
            )}
          {!focus && !batch && overview.receivable_rollforward && (
            <details className="wo-roll">
              <summary>
                本期应收未核销 {yuan(overview.receivable_rollforward.remaining_cents)} 元 · 查看变动
              </summary>
              <p>
                期初带入 {yuan(overview.receivable_rollforward.carried_cents)} 元 · 本期新增{' '}
                {yuan(overview.receivable_rollforward.added_cents)} 元 · 已核销{' '}
                {yuan(overview.receivable_rollforward.settled_cents)} 元 · 原单冲销{' '}
                {yuan(overview.receivable_rollforward.cancelled_cents)} 元
              </p>
              <p>按本账套应收记录计算。回单到账或接受建议后，确认核销前余额不变。</p>
            </details>
          )}
          <section className="writeoff-scope" aria-label="当前范围与权限">
            <div>
              <span className="writeoff-muted">当前账期</span>
              <strong>{overview.period}</strong>
            </div>
            <div>
              <span className="writeoff-muted">期间状态</span>
              <strong className={periodLocked ? 'writeoff-danger-text' : 'writeoff-positive'}>
                {periodLocked ? '已关闭 / 不可操作' : '开放期间'}
              </strong>
            </div>
            <div>
              <span className="writeoff-muted">我的权限</span>
              <strong>
                {canEdit ? '经办' : '只读'}
                {canReview ? ' · 复核' : ''}
              </strong>
            </div>
            {!batch && (
              <div className="writeoff-scope-actions">
                <button
                  type="button"
                  className="button secondary small"
                  disabled={busy || suggesting || !canEdit}
                  title={!canEdit ? '当前账号没有往来核销经办权限' : undefined}
                  onClick={() => void loadSuggestions()}
                >
                  <Sparkles size={15} />
                  {suggesting ? '正在核对…' : '读取系统匹配建议'}
                </button>
                <button
                  type="button"
                  className="button secondary small"
                  disabled={busy || !canEdit || periodLocked}
                  title={!canEdit ? '当前账号没有往来核销经办权限' : undefined}
                  onClick={beginBlank}
                >
                  <Plus size={15} />
                  手工新建核销单
                </button>
                <button
                  type="button"
                  className="button primary small"
                  disabled={importDisabled}
                  title={importHint}
                  onClick={() => void run(beginImport)}
                >
                  <FileUp size={15} />
                  导入银行文件
                </button>
              </div>
            )}
          </section>

          {periodLocked && (
            <p className="inline-error" role="alert">
              <TriangleAlert size={16} />
              当前账期已关闭或锁定：历史核销与已入账记录仅可只读查看；如需更正，请在开放期间走调整或人工纠错流程，不改历史账。
            </p>
          )}

          <section className="writeoff-notes" aria-label="四种独立事实说明">
            {overview.notes.four_facts.map((fact) => (
              <div key={fact.key} className="writeoff-note-card">
                <strong>{fact.label}</strong>
                <small>{fact.description}</small>
              </div>
            ))}
          </section>

          {focus && (
            <p role="status">
              当前只显示异常对应记录{' '}
              <button type="button" onClick={() => setFocus(false)}>
                查看全部记录
              </button>
            </p>
          )}
          <div className="writeoff-tabs" role="tablist" aria-label="核销工作区">
            {(
              (pending
                ? [
                    [
                      batch?.kind === 'bank_statement' ? 'statements' : 'receipts',
                      '本批待核对 ' + pending.count,
                    ],
                    ['orders', '本批核销单 ' + orders.length],
                  ]
                : [
                    [
                      'receipts',
                      `回单 ${overview.counts.receipts_unmatched + overview.counts.receipts_ambiguous}/${overview.counts.receipts_total}`,
                    ],
                    [
                      'statements',
                      `银行流水 ${overview.counts.statements_unmatched}/${overview.counts.statements_total}`,
                    ],
                    ['orders', `核销单 ${overview.counts.orders}`],
                    [
                      'exceptions',
                      `异常池 ${overview.counts.exceptions_open}/${overview.counts.exceptions}`,
                    ],
                    ['imports', `导入记录 ${overview.files.length}`],
                  ]) as [Tab, string][]
            ).map(([key, label]) => (
              <button
                key={key}
                type="button"
                role="tab"
                aria-selected={tab === key}
                className={'writeoff-tab' + (tab === key ? ' active' : '')}
                onClick={() => {
                  setFocus(false);
                  setTab(key);
                }}
              >
                {label}
              </button>
            ))}
          </div>

          {tab === 'receipts' && (
            <section className="writeoff-panel">
              <div className="writeoff-panel-head">
                <div>
                  <h3>银行回单</h3>
                  <p className="writeoff-muted">
                    回单与流水的配对是独立事实；同名同额多候选或重复回单会进入异常池，由人工判断。
                  </p>
                </div>
                <span className="writeoff-muted">
                  {!pending && (
                    <>
                      配对 {pairing.matched}/{pairing.total} 笔 · 收支绝对额{' '}
                      {yuan(pairing.matchedCents)}/{yuan(pairing.cents)} 元
                      {pairing.other > 0 && <> · 未解释 {pairing.other} 笔</>}
                      <br />
                      未处理 {overview.counts.receipts_unmatched} · 待人工判断{' '}
                      {overview.counts.receipts_ambiguous} · 已匹配{' '}
                      {overview.counts.receipts_matched}
                    </>
                  )}
                </span>
              </div>
              {receipts.length === 0 ? (
                <p className="writeoff-empty">
                  尚无银行回单。请先导入成都银行或工商银行的虚构格式回单文件。
                </p>
              ) : (
                <div className="writeoff-table-wrap">
                  <table className="writeoff-table">
                    <thead>
                      <tr>
                        <th>回单编号</th>
                        <th>交易日期</th>
                        <th>银行</th>
                        <th>交易对象</th>
                        <th>合同号</th>
                        <th className="num">金额</th>
                        <th>配对状态</th>
                        <th>核销状态</th>
                        <th>操作</th>
                      </tr>
                    </thead>
                    <tbody>
                      {receipts.map((receipt) => {
                        const proposal = proposalByReceipt.get(receipt.id);
                        const available =
                          receipt.state === 'unmatched' || receipt.state === 'ambiguous';
                        return (
                          <tr
                            key={receipt.id}
                            tabIndex={-1}
                            data-investigation-row={`receipt:${receipt.id}`}
                            ref={(node) => {
                              rowRefs.current[`receipt:${receipt.id}`] = node;
                            }}
                          >
                            <td>
                              <strong>{receipt.receipt_no}</strong>
                              <small>来源行 {receipt.source_row}</small>
                            </td>
                            <td>{receipt.trade_date}</td>
                            <td>
                              {receipt.bank === 'chengdu_bank'
                                ? '成都银行'
                                : receipt.bank === 'icbc'
                                  ? '工商银行'
                                  : receipt.bank}
                            </td>
                            <td>
                              {receipt.counterparty_name}
                              <small>{receipt.counterparty_account}</small>
                            </td>
                            <td>{receipt.contract_no || '—'}</td>
                            <td className="num">
                              {DIRECTION_LABELS[receipt.direction]} {receipt.amount}
                            </td>
                            <td>
                              {receipt.match_state === 'unique' && (
                                <span className="writeoff-badge tone-info">唯一候选</span>
                              )}
                              {receipt.match_state === 'ambiguous' && (
                                <span className="writeoff-badge tone-warn">歧义 · 待人工</span>
                              )}
                              {receipt.match_state === 'none' && (
                                <span className="writeoff-badge tone-muted">无候选</span>
                              )}
                              {receipt.match_state === 'matched' && (
                                <span className="writeoff-badge tone-ok">已配对</span>
                              )}
                              <small>
                                候选 {receipt.candidate_count} 条
                                {receipt.candidates[0]
                                  ? ` · ${receipt.candidates[0].serial_no}`
                                  : ''}
                              </small>
                            </td>
                            <td>{RECEIPT_STATE_LABELS[receipt.state] ?? receipt.state}</td>
                            <td>
                              <div className="writeoff-row-actions">
                                {available && !focusedReceipt && (
                                  <button
                                    type="button"
                                    className="button secondary small"
                                    disabled={busy || loading}
                                    onClick={() => chooseReceipt(receipt)}
                                  >
                                    核对候选流水
                                  </button>
                                )}
                                {available && proposal && proposalAction(proposal)}
                                {available && (
                                  <button
                                    type="button"
                                    className="button secondary small"
                                    disabled={busy || !canEdit || periodLocked}
                                    onClick={() => beginReceipt(receipt)}
                                  >
                                    新建核销单
                                  </button>
                                )}
                                {canEdit ? (
                                  <button
                                    type="button"
                                    className="button secondary small"
                                    disabled={busy}
                                    onClick={() =>
                                      openInvestigation(
                                        'bank_unmatched',
                                        receipt.id,
                                        `银行回单 ${receipt.receipt_no}`,
                                        'receipts',
                                      )
                                    }
                                  >
                                    发起调查
                                  </button>
                                ) : null}
                                {!available ? (
                                  <span className="writeoff-muted">已处理，可查核销单</span>
                                ) : null}
                              </div>
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}

              {proposals.length > 0 && (
                <div className="writeoff-proposals">
                  <div className="writeoff-panel-head">
                    <div>
                      <h3>系统匹配建议（仅建议，不改账）</h3>
                      <p className="writeoff-muted">
                        候选分摊由未结往来余额与交易对象、合同号生成；接受建议后仍需确认核销。
                      </p>
                    </div>
                    <button
                      type="button"
                      className="button secondary small"
                      disabled={busy}
                      onClick={() => setProposals([])}
                    >
                      <X size={15} />
                      收起建议
                    </button>
                  </div>
                  <div className="writeoff-proposal-list">
                    {proposals.map((proposal) => (
                      <article className="writeoff-proposal-card" key={proposal.receipt_id}>
                        <header>
                          <div>
                            <strong>{proposal.receipt_no}</strong>
                            <small>
                              {proposal.trade_date} · {proposal.counterparty_name} ·{' '}
                              {DIRECTION_LABELS[proposal.direction]} {proposal.amount}
                              {proposal.contract_no ? ` · 合同 ${proposal.contract_no}` : ''}
                            </small>
                          </div>
                          <span
                            className={`writeoff-badge tone-${
                              proposal.match_state === 'unique'
                                ? 'info'
                                : proposal.match_state === 'ambiguous'
                                  ? 'warn'
                                  : 'muted'
                            }`}
                          >
                            {proposal.match_state === 'unique'
                              ? '唯一候选'
                              : proposal.match_state === 'ambiguous'
                                ? '歧义 · 待人工'
                                : '无候选'}
                          </span>
                        </header>
                        <div className="writeoff-proposal-body">
                          <div>
                            <span className="writeoff-muted">来源</span>
                            <strong>
                              {SOURCE_TYPE_LABELS[proposal.source.type] ?? proposal.source.type}
                              {proposal.source.source_row
                                ? ` · 来源行 ${proposal.source.source_row}`
                                : ''}
                            </strong>
                          </div>
                          <div>
                            <span className="writeoff-muted">候选分摊</span>
                            {proposal.candidate_allocations.length === 0 ? (
                              <span className="writeoff-muted">
                                暂无候选分摊，需人工选择未结往来事项
                              </span>
                            ) : (
                              <ul className="writeoff-proposal-allocations">
                                {proposal.candidate_allocations.map((allocation) => (
                                  <li key={allocation.item_id}>
                                    <span>
                                      {allocation.counterparty_name} ·{' '}
                                      {SCENARIO_LABELS[allocation.item_kind] ??
                                        allocation.item_kind}{' '}
                                      · 归属 {allocation.original_date.slice(0, 7)} · 到期{' '}
                                      {allocation.due_date}
                                      {allocation.source_contract &&
                                        ' · 合同 ' + allocation.source_contract}
                                      {!!allocation.overdue_days &&
                                        ' · 到账时逾期 ' + allocation.overdue_days + ' 天'}
                                      {allocation.bridge_id && allocation.source_item_id && (
                                        <details>
                                          <summary>查看锁期结转依据</summary>
                                          结转批次 {allocation.bridge_id} · 原未清事项{' '}
                                          {allocation.source_item_id}
                                        </details>
                                      )}
                                    </span>
                                    <strong className="num">{allocation.amount}</strong>
                                    <small>
                                      核销前 {allocation.remaining_before} → 核销后{' '}
                                      {allocation.remaining_after}
                                    </small>
                                  </li>
                                ))}
                              </ul>
                            )}
                          </div>
                          <div>
                            <span className="writeoff-muted">未分配金额</span>
                            <strong className="num">{proposal.unallocated}</strong>
                            <small>{proposal.voucher_draft_hint}</small>
                          </div>
                        </div>
                        <footer>{proposalAction(proposal)}</footer>
                      </article>
                    ))}
                  </div>
                </div>
              )}
            </section>
          )}

          {tab === 'statements' && (
            <section className="writeoff-panel">
              <div className="writeoff-panel-head">
                <div>
                  <h3>银行流水</h3>
                  <p className="writeoff-muted">
                    流水方向以借贷符号区分：正数为收款（贷方），负数为付款（借方）。已配对回单的流水请从回单建单。
                  </p>
                </div>
                <span className="writeoff-muted">
                  {!pending && (
                    <>
                      未匹配 {overview.counts.statements_unmatched} · 已匹配{' '}
                      {overview.counts.statements_matched}
                    </>
                  )}
                </span>
              </div>
              {statementLines.length === 0 ? (
                <p className="writeoff-empty">尚无银行流水。请先导入银行流水 CSV。</p>
              ) : (
                <div className="writeoff-table-wrap">
                  <table className="writeoff-table">
                    <thead>
                      <tr>
                        <th>交易日期</th>
                        <th>银行 / 流水号</th>
                        <th>交易对象</th>
                        <th>摘要</th>
                        <th className="num">发生额</th>
                        <th>关联回单</th>
                        <th>状态</th>
                        <th>操作</th>
                      </tr>
                    </thead>
                    <tbody>
                      {statementLines.map((line) => (
                        <tr
                          key={line.id}
                          tabIndex={-1}
                          data-investigation-row={`statement:${line.id}`}
                          ref={(node) => {
                            rowRefs.current[`statement:${line.id}`] = node;
                          }}
                        >
                          <td>{line.line_date}</td>
                          <td>
                            <strong>{line.serial_no}</strong>
                            <small>
                              {line.bank === 'chengdu_bank'
                                ? '成都银行'
                                : line.bank === 'icbc'
                                  ? '工商银行'
                                  : line.bank}
                            </small>
                          </td>
                          <td>
                            {line.counterparty_name}
                            <small>{line.counterparty_account}</small>
                          </td>
                          <td>
                            {line.summary || line.description || '—'}
                            {line.contract_no ? <small>合同 {line.contract_no}</small> : null}
                          </td>
                          <td className="num">
                            {DIRECTION_LABELS[line.direction]} {line.amount}
                          </td>
                          <td>
                            {line.linked_receipt_ids.length > 0
                              ? `${line.matched_receipt_count} 张回单`
                              : line.receipt_ref || '—'}
                          </td>
                          <td>
                            <span
                              className={`writeoff-badge ${
                                line.status === 'matched' ? 'tone-ok' : 'tone-muted'
                              }`}
                            >
                              {STATEMENT_STATUS_LABELS[line.status] ?? line.status}
                            </span>
                          </td>
                          <td>
                            <div className="writeoff-row-actions">
                              {line.status === 'unmatched' ? (
                                <button
                                  type="button"
                                  className="button secondary small"
                                  disabled={busy || !canEdit || periodLocked}
                                  onClick={() => beginStatement(line)}
                                >
                                  新建核销单
                                </button>
                              ) : (
                                <span className="writeoff-muted">已匹配，可查核销单</span>
                              )}
                              {canEdit ? (
                                <button
                                  type="button"
                                  className="button secondary small"
                                  disabled={busy}
                                  onClick={() =>
                                    openInvestigation(
                                      'bank_unmatched',
                                      line.id,
                                      `银行流水 ${line.serial_no || line.id}`,
                                      'statements',
                                    )
                                  }
                                >
                                  发起调查
                                </button>
                              ) : null}
                            </div>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          )}

          {tab === 'orders' && (
            <section className="writeoff-panel">
              <div className="writeoff-panel-head">
                <div>
                  <h3>核销单</h3>
                  <p className="writeoff-muted">
                    每张核销单独立保留建议、核销、凭证与过账四类事实；点击行查看逐项余额变化与留痕。
                  </p>
                </div>
              </div>
              {orders.length === 0 ? (
                <p className="writeoff-empty">尚无核销单。从回单、流水或手工入口新建。</p>
              ) : (
                <div className="writeoff-table-wrap">
                  <table className="writeoff-table">
                    <thead>
                      <tr>
                        <th>核销单号</th>
                        <th>交易对象</th>
                        <th>来源</th>
                        <th className="num">核销金额</th>
                        <th className="num">已分配</th>
                        <th className="num">未分配</th>
                        <th>阶段</th>
                        <th>创建时间</th>
                      </tr>
                    </thead>
                    <tbody>
                      {orders.map((item) => (
                        <tr
                          key={item.id}
                          className="writeoff-clickable"
                          tabIndex={0}
                          role="button"
                          onClick={() => void openOrder(item.id)}
                          onKeyDown={(event) => {
                            if (event.key === 'Enter' || event.key === ' ') {
                              event.preventDefault();
                              void openOrder(item.id);
                            }
                          }}
                        >
                          <td>
                            <strong>{item.order_no}</strong>
                          </td>
                          <td>{item.counterparty_name}</td>
                          <td>
                            {SOURCE_TYPE_LABELS[item.source_type] ?? item.source_type}
                            {item.contract_no ? <small>合同 {item.contract_no}</small> : null}
                          </td>
                          <td className="num">{item.total}</td>
                          <td className="num">{item.allocated}</td>
                          <td className="num">{item.unallocated}</td>
                          <td>
                            <span className="writeoff-badge tone-info">
                              {STAGE_LABELS[stageOf(item)]}
                            </span>
                            <small>
                              建议{' '}
                              {SUGGESTION_LABELS[item.suggestion_status] ?? item.suggestion_status}
                            </small>
                          </td>
                          <td>{formatTime(item.created_at)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          )}

          {tab === 'exceptions' && (
            <section className="writeoff-panel">
              <div className="writeoff-panel-head">
                <div>
                  <h3>异常池</h3>
                  <p className="writeoff-muted">
                    重复回单、重复流水、跨期、同名同额歧义会登记到既有异常池，由异常处理流程人工判断，不自动核销。
                  </p>
                </div>
                <span className="writeoff-muted">待处理 {overview.counts.exceptions_open}</span>
              </div>
              {exceptions.length === 0 ? (
                <p className="writeoff-empty">当前没有核销相关异常。</p>
              ) : (
                <div className="writeoff-table-wrap">
                  <table className="writeoff-table">
                    <thead>
                      <tr>
                        <th>异常标题</th>
                        <th>类型</th>
                        <th>异常池状态</th>
                        <th>严重度</th>
                        <th>来源引用</th>
                        <th>登记时间</th>
                      </tr>
                    </thead>
                    <tbody>
                      {exceptions.map((item) => (
                        <tr key={item.id}>
                          <td>
                            <strong>{item.title}</strong>
                            <small>{item.dedup_key}</small>
                          </td>
                          <td>{exceptionKindLabel(item.kind)}</td>
                          <td>
                            {poolStatusLabel(item.pool_status)}
                            {!focusIssue && (
                              <PoolItemLink
                                session={session}
                                itemId={item.pool_item_id}
                                book={{
                                  id: bookId,
                                  company_id: item.company_id,
                                  period: overview.period,
                                }}
                              />
                            )}
                          </td>
                          <td>{item.severity}</td>
                          <td>{item.source_ref || '—'}</td>
                          <td>{formatTime(item.created_at)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          )}

          {tab === 'imports' && (
            <section className="writeoff-panel">
              <div className="writeoff-panel-head">
                <div>
                  <h3>导入记录</h3>
                  <p className="writeoff-muted">
                    成都银行与工商银行采用虚构文件格式，列名与规则待真实验证；同一内容重复导入会被拒绝，重复数据行会跳过并留痕。
                  </p>
                </div>
                <button
                  type="button"
                  className="button primary small"
                  disabled={importDisabled}
                  title={importHint}
                  onClick={() => void run(beginImport)}
                >
                  <FileUp size={15} />
                  导入银行文件
                </button>
              </div>
              <p className="writeoff-pending-note">{overview.notes.pending_verification}</p>
              {files.length === 0 ? (
                <p className="writeoff-empty">尚无导入记录。</p>
              ) : (
                <div className="writeoff-table-wrap">
                  <table className="writeoff-table">
                    <thead>
                      <tr>
                        <th>文件</th>
                        <th>银行 / 类型</th>
                        <th className="num">总行数</th>
                        <th className="num">新增</th>
                        <th className="num">重复</th>
                        <th className="num">拒绝</th>
                        <th className="num">异常</th>
                        <th>导入人 / 时间</th>
                      </tr>
                    </thead>
                    <tbody>
                      {files.map((file) => (
                        <tr key={file.id}>
                          <td>
                            <strong>{file.filename}</strong>
                            <small>{file.reason}</small>
                          </td>
                          <td>
                            {file.bank_label || file.bank} · {file.kind_label || file.kind}
                          </td>
                          <td className="num">{file.total_rows}</td>
                          <td className="num">{file.imported_rows}</td>
                          <td className="num">{file.duplicate_rows}</td>
                          <td className="num">{file.rejected_rows}</td>
                          <td className="num">{file.exception_count}</td>
                          <td>
                            {file.created_by}
                            <small>{formatTime(file.created_at)}</small>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          )}
        </>
      )}

      {overview && order && (
        <WriteoffOrderDetail
          order={order}
          busy={busy || loading || orderLoading}
          refreshing={orderLoading}
          onBack={() => {
            setOrder(null);
            setTab('orders');
            void run(async () => {
              await refreshOverview();
            });
          }}
          onAccept={() => void acceptOrder()}
          onBeginAction={beginAction}
          onRefresh={() => void refreshOrder()}
        />
      )}

      {overview && investigationTarget && (
        <BusinessInvestigationPanel
          key={`${session.scope_key}:${bookId}:${overview.period}:${investigationTarget.tab}:${investigationTarget.targetId}`}
          session={session}
          bookId={bookId}
          period={overview.period}
          initialKind={investigationTarget.kind}
          initialTargetId={investigationTarget.targetId}
          allowedKinds={[investigationTarget.kind]}
          targetLabel={investigationTarget.label}
          autoStart
          onClose={() => closeInvestigation(false)}
          onReturn={() => closeInvestigation(true)}
          onConfirmed={() => {
            void run(async () => {
              await refreshOverview();
            });
            onChanged?.();
          }}
        />
      )}

      {createOpen && createForm && (
        <WriteoffDialog label="新建核销单" busy={busy} onClose={() => setCreateOpen(false)}>
          <div className="writeoff-create-dialog" style={{ padding: 20, overflowY: 'auto' }}>
            <div className="writeoff-dialog-head">
              <div>
                <p className="eyebrow">往来核销 · 新建核销单</p>
                <h2>建立核销单草稿</h2>
              </div>
              <button
                type="button"
                className="icon-button"
                aria-label="关闭"
                disabled={busy}
                onClick={() => setCreateOpen(false)}
              >
                <X size={18} />
              </button>
            </div>
            <p className="writeoff-muted">
              先建单并接受建议，再确认核销；新建凭证还须独立复核与过账。此步骤尚不改变往来余额。
            </p>
            <div className="writeoff-form-grid">
              <label>
                <span>来源类型</span>
                <select
                  value={createForm.sourceType}
                  disabled={!!createForm.receiptId || !!createForm.bankLineId}
                  onChange={(event) =>
                    patchCreate({
                      sourceType: event.target.value as CreateForm['sourceType'],
                    })
                  }
                >
                  {Object.entries(SOURCE_TYPE_LABELS)
                    .filter(([key]) => key !== 'deposit')
                    .map(([key, label]) => (
                      <option key={key} value={key}>
                        {label}
                      </option>
                    ))}
                </select>
              </label>
              <label>
                <span>场景</span>
                <select
                  value={createForm.scenario}
                  onChange={(event) =>
                    patchCreate({ scenario: event.target.value as CreateForm['scenario'] })
                  }
                >
                  {Object.entries(SCENARIO_LABELS).map(([key, label]) => (
                    <option key={key} value={key}>
                      {label}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                <span>交易对象名称 *</span>
                <input
                  value={createForm.counterpartyName}
                  onChange={(event) => patchCreate({ counterpartyName: event.target.value })}
                  placeholder="对方户名"
                />
              </label>
              <label>
                <span>合同号</span>
                <input
                  value={createForm.contractNo}
                  onChange={(event) => patchCreate({ contractNo: event.target.value })}
                  placeholder="可选"
                />
              </label>
              <label>
                <span>核销金额（元）*</span>
                <input
                  className="num"
                  inputMode="decimal"
                  value={createForm.total}
                  readOnly={createForm.sourceType !== 'manual' && !!createForm.receiptId}
                  onChange={(event) => patchCreate({ total: event.target.value })}
                />
              </label>
              <label>
                <span>收付方向</span>
                <select
                  value={createForm.direction}
                  disabled={!!createForm.receiptId || !!createForm.bankLineId}
                  onChange={(event) =>
                    patchCreate({ direction: event.target.value as CreateForm['direction'] })
                  }
                >
                  <option value="in">收款（借银行 / 贷往来）</option>
                  <option value="out">付款（借往来 / 贷银行）</option>
                </select>
              </label>
              <label>
                <span>关联银行流水（可选）</span>
                <select
                  value={createForm.bankLineId}
                  disabled={createForm.sourceType === 'statement_line'}
                  onChange={(event) => {
                    const lineId = event.target.value;
                    const line = createContext.statementLines.find((item) => item.id === lineId);
                    patchCreate({
                      bankLineId: lineId,
                      ...(line
                        ? {
                            bankAccountId:
                              defaultBankAccountId(createContext, line) || createForm.bankAccountId,
                          }
                        : {}),
                    });
                  }}
                >
                  <option value="">不关联银行流水</option>
                  {createContext.statementLines
                    .filter(
                      (line) =>
                        line.status === 'unmatched' &&
                        (line.id === createForm.bankLineId ||
                          Math.abs(line.amount_cents) === parseCents(createForm.total)),
                    )
                    .map((line) => (
                      <option key={line.id} value={line.id}>
                        {line.serial_no} · {line.line_date} · {line.counterparty_name} ·{' '}
                        {DIRECTION_LABELS[line.direction]} {line.amount}
                      </option>
                    ))}
                </select>
              </label>
              <label>
                <span>银行账户（新凭证用）</span>
                <select
                  value={createForm.bankAccountId}
                  onChange={(event) => patchCreate({ bankAccountId: event.target.value })}
                >
                  <option value="">未选择</option>
                  {accounts
                    .filter((account) => account.ledger_account_id)
                    .map((account) => (
                      <option key={account.id} value={account.id}>
                        {account.name}
                        {account.currency ? ` · ${account.currency}` : ''}
                      </option>
                    ))}
                </select>
              </label>
              <label>
                <span>凭证方式</span>
                <select
                  value={createForm.voucherMode}
                  onChange={(event) =>
                    patchCreate({ voucherMode: event.target.value as CreateForm['voucherMode'] })
                  }
                >
                  <option value="new">生成新凭证（草稿 → 复核 → 过账）</option>
                  <option value="existing">只关联既有已过账凭证（需复核权限）</option>
                </select>
              </label>
              {createForm.voucherMode === 'existing' && (
                <label className="writeoff-span-2">
                  <span>既有已过账凭证 *</span>
                  <select
                    value={createForm.existingVoucherId}
                    onChange={(event) => patchCreate({ existingVoucherId: event.target.value })}
                  >
                    <option value="">请选择凭证</option>
                    {(overview?.posted_vouchers ?? []).map((voucher) => (
                      <option key={voucher.id} value={voucher.id}>
                        {voucher.voucher_no} · {voucher.voucher_date} · {voucher.description}
                        {voucher.bank_lines.length > 0
                          ? `（银行分录 ${voucher.bank_lines
                              .map((line) => line.amount)
                              .join(' / ')}）`
                          : '（无银行分录）'}
                      </option>
                    ))}
                  </select>
                </label>
              )}
              {createForm.voucherMode === 'existing' && !canReview && (
                <p className="writeoff-form-warning writeoff-span-2">
                  当前账号没有复核权限：只关联既有凭证需要复核权限，服务端会拒绝该操作。
                </p>
              )}
            </div>

            <div className="writeoff-allocation-editor">
              <div className="writeoff-panel-head">
                <div>
                  <h3>候选分摊（逐分）</h3>
                  <p className="writeoff-muted">
                    同一核销单只能核销同一交易对象、同一控制科目和同一类往来事项；分摊不得超过事项当前余额。
                    {overview?.counts.open_items_truncated
                      ? ` 当前账套共 ${overview.counts.open_items} 笔未结往来，可使用下方检索定位超过前 300 笔的事项。`
                      : ''}
                  </p>
                  <div className="writeoff-inline-search">
                    <input
                      type="search"
                      aria-label="按交易对象或编号检索全部未结往来"
                      placeholder="按交易对象或编号检索全部未结往来"
                      value={openItemSearch.query}
                      onChange={(event) =>
                        setOpenItemSearch((current) => ({
                          ...current,
                          query: event.target.value,
                        }))
                      }
                      onKeyDown={(event) => {
                        if (event.key === 'Enter') {
                          event.preventDefault();
                          void searchOpenItems(openItemSearch.query);
                        }
                      }}
                    />
                    <button
                      type="button"
                      className="button secondary small"
                      disabled={busy || openItemSearch.searching}
                      onClick={() => void searchOpenItems(openItemSearch.query, 0, false)}
                    >
                      {openItemSearch.searching ? '检索中…' : '服务端检索'}
                    </button>
                    {openItemSearch.total !== null && (
                      <span className="writeoff-muted">
                        已加载 {openItemSearch.items.length} / {openItemSearch.total} 笔
                      </span>
                    )}
                    {openItemSearch.hasMore && (
                      <button
                        type="button"
                        className="button secondary small"
                        disabled={busy || openItemSearch.searching}
                        onClick={() =>
                          void searchOpenItems(
                            openItemSearch.query,
                            openItemSearch.items.length,
                            true,
                          )
                        }
                      >
                        加载更多
                      </button>
                    )}
                  </div>
                </div>
                <button
                  type="button"
                  className="button secondary small"
                  disabled={busy}
                  onClick={() =>
                    patchCreate({
                      allocations: [...createForm.allocations, { itemId: '', amount: '' }],
                    })
                  }
                >
                  <Plus size={15} />
                  添加分摊行
                </button>
              </div>
              {createForm.allocations.map((allocation, index) => {
                const item = createContext.openItems.find(
                  (candidate) => candidate.id === allocation.itemId,
                );
                const cents = parseCents(allocation.amount) ?? 0;
                const after = item ? item.remaining_cents - cents : null;
                return (
                  <div className="writeoff-allocation-row" key={index}>
                    <label>
                      <span>未结往来事项</span>
                      <select
                        value={allocation.itemId}
                        onChange={(event) => patchAllocation(index, { itemId: event.target.value })}
                      >
                        <option value="">请选择未结事项</option>
                        {createContext.openItems.map((candidate) => (
                          <option key={candidate.id} value={candidate.id}>
                            {candidate.counterparty_name} ·{' '}
                            {SCENARIO_LABELS[candidate.kind] ?? candidate.kind} · 到期{' '}
                            {candidate.due_date} · 余额 {candidate.remaining}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label>
                      <span>本次分摊（元）</span>
                      <input
                        className="num"
                        inputMode="decimal"
                        value={allocation.amount}
                        onChange={(event) => patchAllocation(index, { amount: event.target.value })}
                      />
                    </label>
                    <div className="writeoff-allocation-preview">
                      {item ? (
                        <>
                          <span>
                            核销前 <strong className="num">{item.remaining}</strong>
                          </span>
                          <span>
                            核销后{' '}
                            <strong
                              className={
                                after !== null && after < 0 ? 'num writeoff-danger-text' : 'num'
                              }
                            >
                              {after !== null ? money(Math.max(after, 0)) : '—'}
                            </strong>
                            {after !== null && after < 0 ? '（超出余额）' : ''}
                          </span>
                        </>
                      ) : (
                        <span className="writeoff-muted">选择事项后显示核销前后余额</span>
                      )}
                    </div>
                    <button
                      type="button"
                      className="icon-button"
                      aria-label="删除分摊行"
                      disabled={busy || createForm.allocations.length <= 1}
                      onClick={() =>
                        patchCreate({
                          allocations: createForm.allocations.filter(
                            (_row, rowIndex) => rowIndex !== index,
                          ),
                        })
                      }
                    >
                      <X size={16} />
                    </button>
                  </div>
                );
              })}
              <div className="writeoff-form-summary">
                <span>
                  核销金额 <strong className="num">{money(createTotal)}</strong>
                </span>
                <span>
                  已分配 <strong className="num">{money(createAllocated)}</strong>
                </span>
                <span>
                  未分配{' '}
                  <strong
                    className={
                      createTotal - createAllocated < 0
                        ? 'num writeoff-danger-text'
                        : 'num writeoff-positive'
                    }
                  >
                    {money(createTotal - createAllocated)}
                  </strong>
                </span>
                {createSpec && createForm.voucherMode === 'new' && (
                  <span className="writeoff-muted">
                    凭证草稿：{createSpec.description}（{createSpec.lines.length} 行）
                  </span>
                )}
              </div>
            </div>

            <label className="writeoff-reason-field">
              <span>原因 *（不少于 3 字，写入审计留痕）</span>
              <textarea
                rows={2}
                value={createForm.reason}
                onChange={(event) => patchCreate({ reason: event.target.value })}
                placeholder="例如：12 月规费回单核销应收"
              />
            </label>
            {createError && (
              <p className="inline-error" role="alert">
                <TriangleAlert size={16} />
                {createError}
              </p>
            )}
            <div className="writeoff-dialog-actions">
              <button
                type="button"
                className="button secondary"
                disabled={busy}
                onClick={() => setCreateOpen(false)}
              >
                取消
              </button>
              <button
                type="button"
                className="button primary"
                disabled={busy}
                onClick={() => void submitCreate()}
              >
                <CheckCircle2 size={15} />
                创建核销单草稿
              </button>
            </div>
          </div>
        </WriteoffDialog>
      )}

      {importOpen && importForm && (
        <WriteoffDialog label="导入银行文件" busy={busy} onClose={() => setImportOpen(false)}>
          <div className="writeoff-create-dialog" style={{ padding: 20, overflowY: 'auto' }}>
            <div className="writeoff-dialog-head">
              <div>
                <p className="eyebrow">银行回单与流水 · 导入</p>
                <h2>导入虚构银行文件</h2>
              </div>
              <button
                type="button"
                className="icon-button"
                aria-label="关闭"
                disabled={busy}
                onClick={() => setImportOpen(false)}
              >
                <X size={18} />
              </button>
            </div>
            <p className="writeoff-muted">
              回单与流水分别导入并保留来源文件、文件名与行号；重复行按外部键跳过，同名同额多候选、重复回单、跨期与金额异常会登记异常池。银行流水导入需要复核权限。
            </p>
            <div className="writeoff-form-grid">
              <label>
                <span>银行</span>
                <select
                  value={importForm.bank}
                  onChange={(event) => patchImport({ bank: event.target.value })}
                >
                  {banks.map((meta) => (
                    <option key={meta.bank} value={meta.bank}>
                      {meta.name}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                <span>文件类型</span>
                <select
                  aria-label="文件类型"
                  value={importForm.kind}
                  onChange={(event) =>
                    patchImport({
                      kind: event.target.value as ImportFormState['kind'],
                    })
                  }
                >
                  {importKinds.includes('bank_receipt') && (
                    <option value="bank_receipt">银行回单</option>
                  )}
                  {importKinds.includes('bank_statement') && (
                    <option value="bank_statement">银行流水</option>
                  )}
                </select>
              </label>
              <label className="writeoff-span-2">
                <span>文件名 *</span>
                <input
                  value={importForm.filename}
                  onChange={(event) => patchImport({ filename: event.target.value })}
                  placeholder="例如 chengdu_bank_bank_receipt_20261216.csv"
                />
              </label>
              <label>
                <span>关联银行账户（流水可选）</span>
                <select
                  value={importForm.bankAccountId}
                  onChange={(event) => patchImport({ bankAccountId: event.target.value })}
                >
                  <option value="">不指定</option>
                  {accounts.map((account) => (
                    <option key={account.id} value={account.id}>
                      {account.name}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                <span>导入原因 *</span>
                <input
                  value={importForm.reason}
                  onChange={(event) => patchImport({ reason: event.target.value })}
                />
              </label>
            </div>
            {importMeta && (
              <div className="writeoff-bank-meta">
                <div>
                  <strong>
                    {importMeta.name} · {importMeta.formats[importForm.kind].label}
                  </strong>
                  <span
                    className={`writeoff-badge ${
                      importMeta.verification_status === 'fictional_unverified'
                        ? 'tone-warn'
                        : 'tone-info'
                    }`}
                  >
                    {importMeta.verification_status === 'fictional_unverified'
                      ? '虚构格式 · 待真实验证'
                      : importMeta.verification_status}
                  </span>
                </div>
                <p>{importMeta.fictional_notice}</p>
                <p>
                  必需列：
                  {importMeta.formats[importForm.kind].required.join('、')}
                  {' · '}全部列：{importMeta.formats[importForm.kind].headers.join('、')}
                </p>
                {importMeta.pending_verification.length > 0 && (
                  <p>待验证项：{importMeta.pending_verification.join('；')}</p>
                )}
              </div>
            )}
            <div className="writeoff-import-content">
              <div className="writeoff-panel-head">
                <label htmlFor="writeoff-import-content">
                  <strong>CSV 内容 *</strong>
                </label>
                <button
                  type="button"
                  className="button secondary small"
                  disabled={busy}
                  onClick={fillImportSample}
                >
                  填入虚构样例
                </button>
              </div>
              <textarea
                id="writeoff-import-content"
                rows={7}
                value={importForm.content}
                onChange={(event) => patchImport({ content: event.target.value })}
                placeholder="粘贴 CSV 文本（首行为列名）"
                spellCheck={false}
              />
              {importForm.kind === 'bank_statement' && !canReview && (
                <p className="writeoff-form-warning">
                  当前账号没有复核权限：银行流水导入会在服务端被拒绝，请交由具备复核权限的同事办理。
                </p>
              )}
            </div>
            {importError && (
              <p className="inline-error" role="alert">
                <TriangleAlert size={16} />
                {importError}
              </p>
            )}
            <div className="writeoff-dialog-actions">
              <button
                type="button"
                className="button secondary"
                disabled={busy}
                onClick={() => setImportOpen(false)}
              >
                取消
              </button>
              <button
                type="button"
                className="button primary"
                disabled={busy}
                onClick={() => void submitImport()}
              >
                <FileUp size={15} />
                导入并解析
              </button>
            </div>
          </div>
        </WriteoffDialog>
      )}

      {action && (
        <WriteoffDialog
          label={ACTION_TITLES[action.kind]}
          busy={busy}
          onClose={() => setAction(null)}
        >
          <div className="writeoff-action-dialog" style={{ padding: 20, overflowY: 'auto' }}>
            <div className="writeoff-dialog-head">
              <div>
                <p className="eyebrow">核销单 {action.order.order_no}</p>
                <h2>{ACTION_TITLES[action.kind]}</h2>
              </div>
              <button
                type="button"
                className="icon-button"
                aria-label="关闭"
                disabled={busy}
                onClick={() => setAction(null)}
              >
                <X size={18} />
              </button>
            </div>
            <p className="writeoff-action-note">{ACTION_NOTES[action.kind]}</p>
            <dl className="writeoff-kv compact">
              <div>
                <dt>交易对象</dt>
                <dd>{action.order.counterparty_name}</dd>
              </div>
              <div>
                <dt>核销金额</dt>
                <dd className="num">{action.order.total}</dd>
              </div>
              <div>
                <dt>未分配金额</dt>
                <dd className="num">{action.order.unallocated}</dd>
              </div>
              <div>
                <dt>当前阶段</dt>
                <dd>{STAGE_LABELS[stageOf(action.order)]}</dd>
              </div>
              {action.order.voucher_review && (
                <div>
                  <dt>凭证复核</dt>
                  <dd>
                    请求 v{action.order.voucher_review.version} · 政策 v
                    {action.order.voucher_review.policy_version} ·{' '}
                    {action.order.voucher_review.status}
                  </dd>
                </div>
              )}
              {action.kind === 'confirm' && action.order.existing_voucher && (
                <div>
                  <dt>关联凭证</dt>
                  <dd>{action.order.voucher?.voucher_no ?? action.order.existing_voucher_id}</dd>
                </div>
              )}
            </dl>
            {action.kind !== 'post' && (
              <label className="writeoff-reason-field">
                <span>
                  原因{ACTION_NEEDS_REASON[action.kind] ? ' *（不少于 3 字）' : '（可选）'}
                </span>
                <textarea
                  rows={2}
                  value={action.reason}
                  onChange={(event) =>
                    setAction({ ...action, reason: event.target.value, error: '' })
                  }
                  placeholder={
                    action.kind === 'reverse'
                      ? '例如：重复核销，需恢复往来余额'
                      : '填写审计留痕原因'
                  }
                />
              </label>
            )}
            {action.error && (
              <p className="inline-error" role="alert">
                <TriangleAlert size={16} />
                {action.error}
              </p>
            )}
            <div className="writeoff-dialog-actions">
              <button
                type="button"
                className="button secondary"
                disabled={busy}
                onClick={() => setAction(null)}
              >
                取消
              </button>
              <button
                type="button"
                className={`button ${action.kind === 'reverse' || action.kind === 'reject' ? 'primary writeoff-danger' : 'primary'}`}
                disabled={busy}
                onClick={() => void submitAction()}
              >
                <CheckCircle2 size={15} />
                {ACTION_SUBMITS[action.kind]}
              </button>
            </div>
          </div>
        </WriteoffDialog>
      )}
    </Wrapper>
  );
}

function exceptionKindLabel(kind: string): string {
  const labels: Record<string, string> = {
    proxy_review: '核对代付',
    incomplete_statement: '补充流水信息',
    duplicate_receipt: '重复回单',
    duplicate_statement: '重复流水',
    cross_period: '跨期',
    ambiguous_receipt: '回单歧义',
    ambiguous_statement: '流水歧义',
  };
  return labels[kind] ?? kind;
}

function poolStatusLabel(status: string): string {
  const labels: Record<string, string> = {
    open: '待处理',
    acknowledged: '已确认',
    in_progress: '处理中',
    resolved: '已解决',
  };
  return labels[status] ?? status;
}
