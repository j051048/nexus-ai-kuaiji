import { useCallback, useEffect, useRef, useState } from 'react';
import {
  CheckCircle2,
  ExternalLink,
  RefreshCw,
  ShieldAlert,
  Sparkles,
  TriangleAlert,
  X,
} from 'lucide-react';
import { api, errorMessage } from './api';
import { currentEpoch, isCurrentScope } from './request-scope';
import { createReadGuard, type ReadTicket } from './scoped-read';
import { investigationScopeKey, investigationSessionMatches } from './investigation-scope';
import type { Session } from './types';
import './business-investigation.css';

export type InvestigationKind =
  'bank_unmatched' | 'invoice_exception' | 'close_blocker' | 'revenue_anomaly' | 'tax_missing';

type InvestigationConclusion = {
  state: string;
  label?: string;
  text: string;
};

type InvestigationEvidence = {
  id: string;
  label: string;
  object_type?: string;
  object_id?: string;
  version?: string;
  detail?: string;
  href?: string;
};

type InvestigationDifference = {
  id?: string;
  label?: string;
  detail?: string;
  blocking?: boolean;
};

type InvestigationEntry = {
  route?: string;
  target_id?: string;
  label?: string;
};

type InvestigationOwner = {
  role?: string;
  user_id?: string | null;
  label?: string;
};

type VoucherLinePreview = {
  account_id?: string;
  account_code?: string;
  account_name?: string;
  debit?: string;
  credit?: string;
  summary?: string;
};

type OrderCreatePreview = {
  scenario?: string;
  counterparty_name?: string;
  counterparty_id?: string | null;
  contract_no?: string;
  source_type?: string;
  receipt_id?: string;
  total?: string;
  allocations?: { item_id?: string; amount?: string }[];
  voucher_spec?: {
    voucher_date?: string;
    voucher_type?: string;
    description?: string;
    lines?: VoucherLinePreview[];
  };
  reason?: string;
  idempotency_key?: string;
};

type InvestigationAction = {
  kind?: string;
  label?: string;
  source_version?: string;
  target?: { kind?: string; target_id?: string; period?: string };
  order_create?: OrderCreatePreview;
};

type InvestigationPayload = {
  kind: InvestigationKind;
  kind_label?: string;
  target_id: string;
  period?: string;
  source_version?: string;
  expected_version?: string | null;
  conclusion?: InvestigationConclusion;
  differences?: InvestigationDifference[];
  evidence?: InvestigationEvidence[];
  unchecked?: string[];
  owner?: InvestigationOwner;
  next_step?: string;
  entry?: InvestigationEntry;
  budget?: { limit?: number; used?: number };
  timeout_ms?: number;
  stages?: { stage?: string; label?: string; detail?: string }[];
  action?: InvestigationAction | null;
  auto_execute?: boolean;
  auto_approval?: boolean;
  auto_posting?: boolean;
  human_confirmation_required?: boolean;
  model_used?: boolean;
  narrative_guard?: {
    submitted?: boolean;
    accepted?: boolean;
    unsupported_amounts?: string[];
    reason?: string;
  };
  summary?: Record<string, unknown>;
};

type InvestigationFinding = {
  id: string;
  status: string;
  status_label?: string;
  version: number;
  title: string;
  summary: string;
  action_kind?: string | null;
  requires_confirmation?: number;
  error?: string;
  payload?: { investigation?: InvestigationPayload } | null;
};

type AgentRunSummary = {
  id: string;
  status: string;
  status_label?: string;
  task_type?: string;
  task_type_label?: string;
  degraded_reason?: string;
  taken_over_by?: string | null;
  taken_over_by_name?: string | null;
  taken_over_at?: string | null;
  takeover_reason?: string | null;
  created_at?: string;
  finished_at?: string | null;
};

type RunPermissions = {
  can_takeover?: boolean;
  can_confirm?: boolean;
};

type InvestigationRunResponse = {
  run: AgentRunSummary;
  findings: InvestigationFinding[];
  steps?: { sequence?: number; tool_name?: string; status?: string }[];
  summary?: Record<string, unknown>;
  result?: unknown;
  permission_revoked?: boolean;
  late_worker_discarded?: boolean;
  idempotent_replay?: boolean;
  policy?: unknown;
  permissions?: RunPermissions;
  takeover_verification?: Record<string, unknown>;
};

type ScopeSnapshot = {
  session: Pick<Session, 'token' | 'scope_key' | 'user_id' | 'firm_id'>;
  bookId: string;
  period: string;
  kind?: InvestigationKind;
  targetId?: string;
  expectedVersion?: string;
  periodValue?: string;
  findingId?: string;
  actionId?: string;
  fromForm?: boolean;
};

type ActionPreviewPayload = {
  finding_id?: string;
  title?: string;
  description?: string;
  what_it_will_do?: string;
  what_it_will_not_do?: string;
  warnings?: string[];
  human_confirmation_required?: boolean;
  model_used?: boolean;
  payload?: {
    investigation?: {
      kind?: InvestigationKind;
      kind_label?: string;
      target_id?: string;
      period?: string;
      source_version?: string;
    };
    target?: { kind?: string; target_id?: string; period?: string };
    order_create?: OrderCreatePreview;
    write_off?: boolean;
  };
};

type AgentAction = {
  id: string;
  status: string;
  status_label?: string;
  fingerprint: string;
  preview?: ActionPreviewPayload;
  expired?: boolean;
  confirmable?: boolean;
  expires_at?: string;
  idempotency_key?: string | null;
  result?: unknown;
  error?: string;
};

type AgentReceipt = {
  id: string;
  action_id?: string;
  status: string;
  idempotency_key?: string;
  result?: unknown;
  error?: string;
  created_at?: string;
};

type ConfirmResponse = {
  action: AgentAction;
  receipt?: AgentReceipt;
  finding?: InvestigationFinding;
  result?: {
    order?: {
      id?: string;
      order_no?: string;
      suggestion_status?: string;
      writeoff_status?: string;
      total?: string;
      counterparty_name?: string;
      contract_no?: string;
    };
    replayed?: boolean;
    path?: string;
    idempotency_key?: string;
    write_off?: boolean;
    auto_posting?: boolean;
    auto_approval?: boolean;
  } | null;
  replayed?: boolean;
  status?: string;
  error?: string;
};

export const INVESTIGATION_KINDS: readonly {
  kind: InvestigationKind;
  label: string;
  carrier: string;
  hint: string;
}[] = [
  {
    kind: 'bank_unmatched',
    label: '银行未匹配事项',
    carrier: 'bank_match',
    hint: '从未匹配/歧义银行回单或流水出发；唯一候选且凭证草稿完整时可人工确认生成核销草稿单',
  },
  {
    kind: 'invoice_exception',
    label: '发票异常',
    carrier: 'expense_reconciliation',
    hint: '从异常池发票/单据异常事项出发，核对来源与证据，只给结论与办理入口',
  },
  {
    kind: 'close_blocker',
    label: '月结阻断',
    carrier: 'close_attribution',
    hint: '从已复核/已发布月结快照出发，定位阻断检查项与责任入口',
  },
  {
    kind: 'revenue_anomaly',
    label: '收入异常',
    carrier: 'expense_reconciliation',
    hint: '从只读收入对账差异出发，列出差异、证据与未检查范围',
  },
  {
    kind: 'tax_missing',
    label: '税务缺件',
    carrier: 'tax_policy_qa',
    hint: '从税款事实投影出发，定位待人工补齐/外部核验的缺件阶段',
  },
];

const KIND_LABELS: Record<InvestigationKind, string> = {
  bank_unmatched: '银行未匹配事项',
  invoice_exception: '发票异常',
  close_blocker: '月结阻断',
  revenue_anomaly: '收入异常',
  tax_missing: '税务缺件',
};

const RUN_STATUS_LABELS: Record<string, string> = {
  running: '执行中',
  completed: '已完成',
  degraded: '已降级/转人工',
  failed: '失败',
  taken_over: '已由人工接管',
};

const FINDING_STATUS_LABELS: Record<string, string> = {
  suggested: '待人工确认',
  manual_review: '转人工复核',
  confirmed: '已确认',
  action_failed: '动作执行失败',
  acknowledged: '已知悉',
  rejected: '已拒绝',
  corrected: '已人工纠正',
};

const CONCLUSION_TONE: Record<string, string> = {
  ready: 'ok',
  conflict: 'warn',
  abstain: 'warn',
  blocked: 'warn',
};

const ACTION_STATUS_LABELS: Record<string, string> = {
  prepared: '待人工确认',
  confirming: '确认执行中',
  confirmed: '已执行并记录回执',
  confirm_failed: '执行失败（不自动重试）',
  expired: '已过期',
};

function carrierFor(kind: InvestigationKind): {
  taskType: string;
  input: Record<string, unknown>;
} {
  const taskType =
    kind === 'bank_unmatched'
      ? 'bank_match'
      : kind === 'invoice_exception' || kind === 'revenue_anomaly'
        ? 'expense_reconciliation'
        : kind === 'close_blocker'
          ? 'close_attribution'
          : 'tax_policy_qa';
  return { taskType, input: {} };
}

function buildRunInput(
  kind: InvestigationKind,
  targetId: string,
  expectedVersion: string,
  period: string,
): { taskType: string; input: Record<string, unknown> } {
  const base = carrierFor(kind);
  const investigation: Record<string, unknown> = {
    kind,
    target_id: targetId.trim(),
    max_steps: 6,
    timeout_ms: 5000,
  };
  if (expectedVersion.trim()) investigation.expected_version = expectedVersion.trim();
  const effectivePeriod = period.trim();
  if (effectivePeriod) investigation.period = effectivePeriod;
  const input: Record<string, unknown> = { investigation };
  if (kind !== 'bank_unmatched' && effectivePeriod) input.period = effectivePeriod;
  return { taskType: base.taskType, input };
}

function newIdempotencyKey(prefix: string): string {
  const random = Math.random().toString(36).slice(2, 10);
  const stamp = Date.now().toString(36);
  return `${prefix}-${stamp}-${random}`.slice(0, 120);
}

function isAbortFailure(failure: unknown): boolean {
  return (
    (failure instanceof DOMException || failure instanceof Error) && failure.name === 'AbortError'
  );
}

function shortVersion(value: string | undefined | null): string {
  if (!value) return '—';
  return value.length > 16 ? `${value.slice(0, 16)}…` : value;
}

function formatLines(lines: VoucherLinePreview[] | undefined): string[] {
  if (!lines || lines.length === 0) return [];
  return lines.map((line) => {
    const account = line.account_code
      ? `${line.account_code}${line.account_name ? ` ${line.account_name}` : ''}`
      : (line.account_name ?? line.account_id ?? '—');
    const amount =
      line.debit && line.debit !== '0.00' ? `借 ${line.debit}` : `贷 ${line.credit ?? '0.00'}`;
    return `${account} · ${amount}${line.summary ? ` · ${line.summary}` : ''}`;
  });
}

type BusinessInvestigationPanelProps = {
  session: Session;
  bookId: string;
  period: string;
  initialKind?: InvestigationKind;
  initialTargetId?: string;
  initialExpectedVersion?: string;
  allowedKinds?: InvestigationKind[];
  targetLabel?: string;
  autoStart?: boolean;
  embedded?: boolean;
  onClose?: () => void;
  onReturn?: () => void;
  onConfirmed?: () => void;
};

export function BusinessInvestigationPanel(props: BusinessInvestigationPanelProps) {
  const {
    session,
    bookId,
    period,
    initialKind = 'bank_unmatched',
    initialTargetId = '',
    initialExpectedVersion = '',
    allowedKinds,
  } = props;
  const scopeKey = investigationScopeKey({
    sessionToken: session.token,
    scopeKey: session.scope_key,
    userId: session.user_id,
    firmId: session.firm_id,
    bookId,
    period,
    kind: initialKind,
    targetId: initialTargetId,
    expectedVersion: initialExpectedVersion,
    allowedKinds,
  });
  // Keying the inner panel by the full investigation scope makes a company/book/period/
  // target/session switch discard (not merely hide) all old results, evidence, previews,
  // checkboxes, notes, receipts and errors in the same render that switches scope.
  return <BusinessInvestigationPanelInner key={scopeKey} {...props} />;
}

function BusinessInvestigationPanelInner({
  session,
  bookId,
  period,
  initialKind = 'bank_unmatched',
  initialTargetId = '',
  initialExpectedVersion = '',
  allowedKinds,
  targetLabel = '',
  autoStart = false,
  embedded = false,
  onClose,
  onReturn,
  onConfirmed,
}: BusinessInvestigationPanelProps) {
  const kinds =
    allowedKinds && allowedKinds.length > 0
      ? allowedKinds
      : INVESTIGATION_KINDS.map((item) => item.kind);
  const [kind, setKind] = useState<InvestigationKind>(initialKind);
  const [targetId, setTargetId] = useState(initialTargetId);
  const [expectedVersion, setExpectedVersion] = useState(initialExpectedVersion);
  const [periodValue, setPeriodValue] = useState(period);
  const [run, setRun] = useState<InvestigationRunResponse | null>(null);
  const [finding, setFinding] = useState<InvestigationFinding | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [action, setAction] = useState<AgentAction | null>(null);
  const [previewing, setPreviewing] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [confirmChecked, setConfirmChecked] = useState(false);
  const [confirmNote, setConfirmNote] = useState('');
  const [receipt, setReceipt] = useState<AgentReceipt | null>(null);
  const [writeResult, setWriteResult] = useState<ConfirmResponse['result']>(null);
  const [confirmError, setConfirmError] = useState('');
  const [needsPreview, setNeedsPreview] = useState(false);
  const [selectedEvidence, setSelectedEvidence] = useState<string>('');
  const [refreshing, setRefreshing] = useState(false);
  const [takingOver, setTakingOver] = useState(false);
  const [takeoverOpen, setTakeoverOpen] = useState(false);
  const [takeoverReason, setTakeoverReason] = useState('');
  const [takeoverError, setTakeoverError] = useState('');
  const startedRef = useRef('');
  const keyRef = useRef('');
  const aliveRef = useRef(true);
  const guardRef = useRef<ReturnType<typeof createReadGuard> | null>(null);
  if (guardRef.current === null) guardRef.current = createReadGuard();
  const sessionRef = useRef(session);
  sessionRef.current = session;
  const scopeRef = useRef({ bookId, period });
  scopeRef.current = { bookId, period };
  const formRef = useRef({ kind, targetId, expectedVersion, periodValue });
  formRef.current = { kind, targetId, expectedVersion, periodValue };

  useEffect(() => {
    aliveRef.current = true;
    return () => {
      aliveRef.current = false;
      // 禁止无条件取消/重置：开发模式 StrictMode 会同步执行挂载→清理→重挂，
      // 同步取消会把 autostart 请求一并中止并造成重复调查。延迟到下一个宏任务，
      // 仅在确实仍处于卸载状态时取消请求并允许下次挂载重新启动。
      const guard = guardRef.current;
      const timer = window.setTimeout(() => {
        if (!aliveRef.current) {
          guard?.cancel();
          startedRef.current = '';
        }
      }, 0);
      void timer;
    };
  }, []);

  const markBusy = useCallback(
    (op: '' | 'run' | 'preview' | 'confirm' | 'refresh' | 'takeover') => {
      setLoading(op === 'run');
      setPreviewing(op === 'preview');
      setConfirming(op === 'confirm');
      setRefreshing(op === 'refresh');
      setTakingOver(op === 'takeover');
    },
    [],
  );

  const beginOperation = useCallback(
    (
      extra: Partial<
        Pick<
          ScopeSnapshot,
          | 'kind'
          | 'targetId'
          | 'expectedVersion'
          | 'periodValue'
          | 'findingId'
          | 'actionId'
          | 'fromForm'
        >
      > = {},
    ) => {
      const guard = guardRef.current;
      if (!guard) throw new Error('调查面板尚未就绪');
      const ticket = guard.begin();
      const snapshot: ScopeSnapshot = {
        session: {
          token: session.token,
          scope_key: session.scope_key,
          user_id: session.user_id,
          firm_id: session.firm_id,
        },
        bookId,
        period,
        ...extra,
      };
      return { ticket, epoch: currentEpoch(), snapshot };
    },
    [bookId, period, session],
  );

  const operationAccepted = useCallback(
    (ticket: ReadTicket, epoch: number, snapshot: ScopeSnapshot) => {
      const guard = guardRef.current;
      const currentSession = sessionRef.current;
      const currentScope = scopeRef.current;
      const currentForm = formRef.current;
      return Boolean(
        guard &&
        aliveRef.current &&
        guard.accepts(ticket) &&
        isCurrentScope(epoch) &&
        investigationSessionMatches(snapshot.session, currentSession) &&
        snapshot.bookId === currentScope.bookId &&
        snapshot.period === currentScope.period &&
        (!snapshot.fromForm ||
          (currentForm.kind === snapshot.kind &&
            currentForm.targetId.trim() === snapshot.targetId &&
            currentForm.expectedVersion.trim() === (snapshot.expectedVersion ?? '') &&
            currentForm.periodValue === (snapshot.periodValue ?? ''))),
      );
    },
    [],
  );

  const payload = finding?.payload?.investigation ?? null;
  const runId = run?.run?.id ?? '';
  const activeRunStatus = run?.run?.status ?? '';
  const takenOver = activeRunStatus === 'taken_over';
  const canConfirmByPermission = run?.permissions?.can_confirm !== false;
  const owner = payload?.owner;
  const entry = payload?.entry;
  const actionRecipe = payload?.action ?? null;
  const canExecuteAction = Boolean(
    finding &&
    finding.status === 'suggested' &&
    actionRecipe &&
    finding.action_kind === 'create_draft' &&
    !takenOver &&
    canConfirmByPermission,
  );

  const clearResult = useCallback(() => {
    setError('');
    setNotice('');
    setAction(null);
    setReceipt(null);
    setWriteResult(null);
    setConfirmError('');
    setNeedsPreview(false);
    setConfirmChecked(false);
    setConfirmNote('');
    setSelectedEvidence('');
    setFinding(null);
    setRun(null);
    setTakeoverOpen(false);
    setTakeoverReason('');
    setTakeoverError('');
  }, []);

  function changeTarget() {
    guardRef.current?.cancel();
    keyRef.current = '';
    markBusy('');
    clearResult();
  }

  const startInvestigation = useCallback(
    async (
      nextKind: InvestigationKind,
      nextTarget: string,
      nextExpected: string,
      nextPeriod: string,
      fromForm = true,
    ) => {
      const trimmed = nextTarget.trim();
      if (!trimmed) {
        setError('请填写调查目标 ID（原事项主键）。');
        return;
      }
      const { ticket, epoch, snapshot } = beginOperation({
        kind: nextKind,
        targetId: trimmed,
        expectedVersion: nextExpected.trim(),
        periodValue: nextPeriod,
        fromForm,
      });
      markBusy('run');
      clearResult();
      if (!keyRef.current) keyRef.current = newIdempotencyKey('opt11-run');
      const built = buildRunInput(nextKind, trimmed, nextExpected, nextPeriod);
      const requestKey = keyRef.current;
      // The POST waits for the worker. Only show takeover after the server has
      // committed this user's exact run and checked the current permissions.
      let waiting = true;
      let timer: ReturnType<typeof setTimeout>;
      const pending = () => waiting && operationAccepted(ticket, epoch, snapshot);
      const discover = async () => {
        if (!pending()) return;
        try {
          const query = new URLSearchParams({ book_id: bookId, request_key: requestKey });
          const page = await api<{ runs: AgentRunSummary[] }>(`/agent/runs?${query}`, session, {
            signal: ticket.signal,
          });
          if (!pending()) return;
          const active = page.runs.find(
            (row) => row.task_type === built.taskType && row.status === 'running',
          );
          if (active) {
            const detail = await api<InvestigationRunResponse>(
              `/agent/runs/${encodeURIComponent(active.id)}`,
              session,
              { signal: ticket.signal },
            );
            if (pending() && detail.run.id === active.id && detail.run.status === 'running') {
              setRun(detail);
            }
            return;
          }
        } catch {
          // Discovery cannot grant permissions or resubmit the original request.
          return;
        }
        if (pending()) timer = setTimeout(discover, 1000);
      };
      timer = setTimeout(discover, 450);
      try {
        const response = await api<InvestigationRunResponse>('/agent/runs', session, {
          method: 'POST',
          body: {
            book_id: bookId,
            task_type: built.taskType,
            input: built.input,
            idempotency_key: keyRef.current,
          },
          signal: ticket.signal,
        });
        if (!operationAccepted(ticket, epoch, snapshot)) return;
        setRun(response.permission_revoked ? null : response);
        setFinding(response.permission_revoked ? null : (response.findings?.[0] ?? null));
        keyRef.current = '';
        if (response.late_worker_discarded || response.run?.status === 'taken_over') {
          setNotice(
            '该运行已由人工接管，worker 迟到结果已丢弃，不写入任何新发现；请人工核对原事项。',
          );
        } else if (response.permission_revoked) {
          setNotice('运行期间权限被撤销：未写入任何发现，未执行任何写动作。');
        } else if (response.idempotent_replay) {
          setNotice('该运行按幂等键重放，未重复执行调查。');
        }
      } catch (failure) {
        if (!operationAccepted(ticket, epoch, snapshot) || isAbortFailure(failure)) return;
        setRun(null);
        setError(errorMessage(failure));
      } finally {
        waiting = false;
        clearTimeout(timer);
        if (operationAccepted(ticket, epoch, snapshot)) markBusy('');
      }
    },
    [beginOperation, clearResult, markBusy, operationAccepted, bookId, session],
  );

  useEffect(() => {
    if (!autoStart || !initialTargetId) return;
    const key = `${bookId}:${initialKind}:${initialTargetId}:${initialExpectedVersion}`;
    if (startedRef.current === key) return;
    startedRef.current = key;
    keyRef.current = '';
    void startInvestigation(initialKind, initialTargetId, initialExpectedVersion, period);
  }, [
    autoStart,
    bookId,
    initialExpectedVersion,
    initialKind,
    initialTargetId,
    period,
    startInvestigation,
  ]);

  function runAgain() {
    if (!payload) return;
    keyRef.current = '';
    void startInvestigation(
      payload.kind,
      payload.target_id,
      payload.expected_version ?? '',
      payload.period ?? periodValue,
      false,
    );
  }

  async function previewAction() {
    if (!finding || !canExecuteAction) return;
    const { ticket, epoch, snapshot } = beginOperation({
      kind: payload?.kind,
      targetId: payload?.target_id,
      expectedVersion: payload?.expected_version ?? '',
      periodValue: payload?.period ?? periodValue,
      findingId: finding.id,
      actionId: action?.id,
    });
    markBusy('preview');
    setConfirmError('');
    setNotice('');
    setReceipt(null);
    setWriteResult(null);
    try {
      const response = await api<AgentAction>(
        `/agent/findings/${encodeURIComponent(finding.id)}/actions/preview`,
        session,
        { method: 'POST', body: { note: confirmNote.trim() || null }, signal: ticket.signal },
      );
      if (!operationAccepted(ticket, epoch, snapshot)) return;
      setAction(response);
      setConfirmChecked(false);
      setNeedsPreview(false);
    } catch (failure) {
      if (!operationAccepted(ticket, epoch, snapshot) || isAbortFailure(failure)) return;
      setConfirmError(errorMessage(failure));
    } finally {
      if (operationAccepted(ticket, epoch, snapshot)) markBusy('');
    }
  }

  async function confirmAction() {
    if (!action || !confirmChecked || !canExecuteAction) return;
    const { ticket, epoch, snapshot } = beginOperation({
      kind: payload?.kind,
      targetId: payload?.target_id,
      expectedVersion: payload?.expected_version ?? '',
      periodValue: payload?.period ?? periodValue,
      findingId: finding?.id,
      actionId: action.id,
    });
    markBusy('confirm');
    setConfirmError('');
    setNotice('');
    try {
      const response = await api<ConfirmResponse>(
        `/agent/actions/${encodeURIComponent(action.id)}/confirm`,
        session,
        {
          method: 'POST',
          body: {
            fingerprint: action.fingerprint,
            confirmed: true,
            idempotency_key: `opt11-confirm-${action.id}`.slice(0, 120),
            note: confirmNote.trim() || null,
          },
          signal: ticket.signal,
        },
      );
      if (!operationAccepted(ticket, epoch, snapshot)) return;
      setAction(response.action ?? action);
      if (response.receipt) setReceipt(response.receipt);
      if (response.finding) setFinding(response.finding);
      setWriteResult(response.result ?? null);
      setConfirmChecked(false);
      setNeedsPreview(false);
      const replayed = Boolean(response.replayed || response.result?.replayed);
      setNotice(
        replayed
          ? '已返回原执行回执（幂等重放），未重复执行写动作。'
          : '人工确认已生效：已通过既有核销服务幂等路径生成核销草稿单，并保存执行回执。',
      );
      onConfirmed?.();
    } catch (failure) {
      if (!operationAccepted(ticket, epoch, snapshot) || isAbortFailure(failure)) return;
      setConfirmError(errorMessage(failure));
      setNeedsPreview(true);
      setConfirmChecked(false);
    } finally {
      if (operationAccepted(ticket, epoch, snapshot)) markBusy('');
    }
  }

  async function refreshRun() {
    if (!runId && !action) return;
    const actionId = action?.id ?? '';
    const { ticket, epoch, snapshot } = beginOperation({
      kind: payload?.kind,
      targetId: payload?.target_id,
      expectedVersion: payload?.expected_version ?? '',
      periodValue: payload?.period ?? periodValue,
      findingId: finding?.id,
      actionId,
    });
    markBusy('refresh');
    setError('');
    try {
      if (runId) {
        const detail = await api<InvestigationRunResponse>(
          `/agent/runs/${encodeURIComponent(runId)}`,
          session,
          { signal: ticket.signal },
        );
        if (!operationAccepted(ticket, epoch, snapshot)) return;
        setRun(detail);
        setFinding(detail.findings?.[0] ?? null);
      }
      if (actionId) {
        const latest = await api<AgentAction>(
          `/agent/actions/${encodeURIComponent(actionId)}`,
          session,
          { signal: ticket.signal },
        );
        if (!operationAccepted(ticket, epoch, snapshot)) return;
        setAction(latest);
      }
      setNotice('已刷新运行、发现与动作状态（只读回查，不重发写动作）。');
    } catch (failure) {
      if (!operationAccepted(ticket, epoch, snapshot) || isAbortFailure(failure)) return;
      clearResult();
      setError(errorMessage(failure));
    } finally {
      if (operationAccepted(ticket, epoch, snapshot)) markBusy('');
    }
  }

  async function submitTakeover() {
    if (!runId) return;
    const reason = takeoverReason.trim();
    if (reason.length < 2) {
      setTakeoverError('请填写至少 2 个字的接管原因。');
      return;
    }
    const { ticket, epoch, snapshot } = beginOperation({
      kind: payload?.kind,
      targetId: payload?.target_id,
      expectedVersion: payload?.expected_version ?? '',
      periodValue: payload?.period ?? periodValue,
      findingId: finding?.id,
      actionId: action?.id,
    });
    markBusy('takeover');
    setTakeoverError('');
    setError('');
    setNotice('');
    try {
      const detail = await api<InvestigationRunResponse>(
        `/agent/runs/${encodeURIComponent(runId)}/takeover`,
        session,
        { method: 'POST', body: { reason }, signal: ticket.signal },
      );
      if (!operationAccepted(ticket, epoch, snapshot)) return;
      keyRef.current = '';
      setRun(detail);
      setFinding(detail.findings?.[0] ?? null);
      setAction((current) => (current && current.status !== 'confirmed' ? null : current));
      setNeedsPreview(false);
      setConfirmChecked(false);
      setConfirmError('');
      setTakeoverOpen(false);
      setTakeoverReason('');
      setNotice('已人工接管：worker 迟到结果将被丢弃；接管不授予额外权限、不自动写账或确认动作。');
    } catch (failure) {
      if (!operationAccepted(ticket, epoch, snapshot) || isAbortFailure(failure)) return;
      clearResult();
      setError(errorMessage(failure));
    } finally {
      if (operationAccepted(ticket, epoch, snapshot)) markBusy('');
    }
  }

  function handleReturn() {
    if (onReturn) onReturn();
    else onClose?.();
  }

  const showForm = !autoStart || !run;

  const content = (
    <div className={`bi-panel${embedded ? ' bi-embedded' : ''}`} aria-label="业务调查">
      <header className="bi-head">
        <div>
          <p className="eyebrow">Agent 业务调查 · 只读核对 + 人工确认</p>
          <h3>业务调查：结论、差异、证据与下一步</h3>
          <p className="bi-muted">
            复用既有 Agent 运行、发现、动作预览与确认接口；每步重新校验权限、来源版本、预算与租约。
            不调用模型、不投票；缺依据即弃权；任何写动作仅在人工预览并明确确认后，经既有幂等业务路径执行。
          </p>
        </div>
        {onClose ? (
          <button
            type="button"
            className="icon-button"
            aria-label="关闭业务调查"
            disabled={loading || confirming || previewing || refreshing || takingOver}
            onClick={onClose}
          >
            <X size={18} />
          </button>
        ) : null}
      </header>

      {showForm ? (
        <section className="bi-form" aria-label="发起调查">
          <div className="bi-form-grid">
            <label>
              <span>调查类型</span>
              <select
                value={kind}
                disabled={kinds.length <= 1}
                aria-label="调查类型"
                onChange={(event) => {
                  changeTarget();
                  setKind(event.target.value as InvestigationKind);
                }}
              >
                {INVESTIGATION_KINDS.filter((item) => kinds.includes(item.kind)).map((item) => (
                  <option key={item.kind} value={item.kind}>
                    {item.label}（{item.carrier}）
                  </option>
                ))}
              </select>
            </label>
            <label>
              <span>目标事项 ID</span>
              <input
                value={targetId}
                disabled={autoStart}
                aria-label="目标事项 ID"
                onChange={(event) => {
                  changeTarget();
                  setTargetId(event.target.value);
                }}
                placeholder="原事项主键（回单/异常池/月结/税款事实）"
              />
            </label>
            <label>
              <span>期望来源版本（可选）</span>
              <input
                value={expectedVersion}
                disabled={autoStart}
                aria-label="期望来源版本"
                onChange={(event) => {
                  changeTarget();
                  setExpectedVersion(event.target.value);
                }}
                placeholder="填写后版本不符将拒绝调查"
              />
            </label>
            <label>
              <span>期间（YYYY-MM）</span>
              <input
                value={periodValue}
                disabled={autoStart}
                aria-label="期间"
                onChange={(event) => {
                  changeTarget();
                  setPeriodValue(event.target.value);
                }}
                placeholder="2026-10"
              />
            </label>
          </div>
          <p className="bi-muted">
            {targetLabel
              ? `当前目标：${targetLabel}（${targetId}）`
              : (INVESTIGATION_KINDS.find((item) => item.kind === kind)?.hint ?? '')}
          </p>
          {autoStart && !run ? (
            <p className="bi-muted">正在对 {targetLabel || targetId} 发起确定性调查…</p>
          ) : null}
          <div className="bi-form-actions">
            <button
              type="button"
              className="button primary"
              disabled={loading || confirming || previewing || !targetId.trim()}
              onClick={() => {
                keyRef.current = '';
                void startInvestigation(kind, targetId, expectedVersion, periodValue);
              }}
            >
              <Sparkles size={15} />
              {loading ? '调查中…' : '发起调查'}
            </button>
            {run ? (
              <button
                type="button"
                className="button secondary"
                disabled={loading}
                onClick={handleReturn}
              >
                返回原事项
              </button>
            ) : null}
          </div>
        </section>
      ) : null}

      {error ? (
        <p className="inline-error" role="alert">
          <TriangleAlert size={16} />
          {error}
          {run ? null : (
            <button
              type="button"
              className="button secondary small"
              disabled={loading}
              onClick={() => {
                void startInvestigation(
                  showForm ? kind : initialKind,
                  showForm ? targetId : initialTargetId,
                  showForm ? expectedVersion : initialExpectedVersion,
                  showForm ? periodValue : period,
                );
              }}
            >
              重试
            </button>
          )}
        </p>
      ) : null}
      {notice ? (
        <p className="bi-notice" role="status">
          <CheckCircle2 size={15} />
          {notice}
        </p>
      ) : null}

      {run ? (
        <div className="bi-run-meta">
          <span className="bi-badge tone-neutral">
            运行 {run.run?.id?.slice(0, 12) ?? '—'} ·{' '}
            {RUN_STATUS_LABELS[activeRunStatus] ?? activeRunStatus}
          </span>
          {run.run?.task_type_label || run.run?.task_type ? (
            <span className="bi-badge tone-neutral">
              载体 {run.run?.task_type_label ?? run.run?.task_type}
            </span>
          ) : null}
          {run.run?.degraded_reason ? (
            <span className="bi-badge tone-warn">降级原因：{run.run.degraded_reason}</span>
          ) : null}
          {run.run?.taken_over_by ? (
            <span
              className="bi-badge tone-warn"
              title={
                run.run.takeover_reason
                  ? `原因：${run.run.takeover_reason}${run.run.taken_over_at ? ` · ${run.run.taken_over_at}` : ''}`
                  : undefined
              }
            >
              接管人 {run.run.taken_over_by_name ?? run.run.taken_over_by}
              {run.run.taken_over_at
                ? ` · ${run.run.taken_over_at.replace('T', ' ').slice(0, 19)}`
                : ''}
            </span>
          ) : null}
          {payload?.source_version ? (
            <span className="bi-badge tone-info" title={payload.source_version}>
              来源版本 {shortVersion(payload.source_version)}
            </span>
          ) : null}
          <button
            type="button"
            className="button secondary small"
            disabled={refreshing || loading || takingOver}
            onClick={() => void refreshRun()}
          >
            <RefreshCw size={14} />
            {refreshing ? '刷新中…' : '刷新回查'}
          </button>
          {payload ? (
            <button
              type="button"
              className="button secondary small"
              disabled={loading || takingOver}
              onClick={runAgain}
            >
              重新调查
            </button>
          ) : null}
          {activeRunStatus === 'running' && run.permissions?.can_takeover ? (
            <button
              type="button"
              className="button secondary small"
              disabled={refreshing || previewing || confirming || takingOver}
              aria-expanded={takeoverOpen}
              onClick={() => {
                setTakeoverOpen((open) => !open);
                setTakeoverError('');
              }}
            >
              <ShieldAlert size={14} />
              人工接管
            </button>
          ) : null}
          {onReturn ? (
            <button
              type="button"
              className="button secondary small"
              disabled={takingOver}
              onClick={handleReturn}
            >
              返回原事项
            </button>
          ) : null}
        </div>
      ) : null}
      {run && activeRunStatus === 'running' && run.permissions?.can_takeover && takeoverOpen ? (
        <div className="bi-takeover-box" role="group" aria-label="人工接管运行">
          <p className="bi-muted">
            人工接管将停止自动处理，并使 worker
            迟到结果失效；接管只按当前账号权限重查对象与版本，不授予额外权限、不自动写账或确认动作。
          </p>
          <label>
            <span>接管原因（至少 2 字）</span>
            <input
              value={takeoverReason}
              disabled={takingOver}
              aria-label="接管原因"
              onChange={(event) => setTakeoverReason(event.target.value)}
              placeholder="例如：银行事项已线下核实，需停止自动处理"
            />
          </label>
          <p className="bi-muted">接管处理人：当前登录账号（{session.user_name}）</p>
          {takeoverError ? (
            <p className="inline-error" role="alert">
              <TriangleAlert size={16} />
              {takeoverError}
            </p>
          ) : null}
          <div className="bi-form-actions">
            <button
              type="button"
              className="button primary small"
              disabled={takingOver || takeoverReason.trim().length < 2}
              onClick={() => void submitTakeover()}
            >
              {takingOver ? '接管中…' : '确认人工接管'}
            </button>
            <button
              type="button"
              className="button secondary small"
              disabled={takingOver}
              onClick={() => {
                setTakeoverOpen(false);
                setTakeoverReason('');
                setTakeoverError('');
              }}
            >
              取消接管
            </button>
          </div>
        </div>
      ) : null}
      {takenOver ? (
        <p className="bi-warn-line" role="status">
          <ShieldAlert size={15} />
          运行已人工接管：接管人 {run?.run?.taken_over_by_name ?? run?.run?.taken_over_by ?? '—'}
          {run?.run?.takeover_reason ? `，原因：${run.run.takeover_reason}` : ''}
          ；worker 迟到结果作废，不自动重发写动作或确认。请返回原事项人工办理。
        </p>
      ) : null}

      {run && !finding && activeRunStatus !== 'running' ? (
        <div className="bi-alert" role="alert">
          <ShieldAlert size={16} />
          <div>
            <strong>
              {run.permission_revoked
                ? '权限已撤销，调查未写入任何发现'
                : activeRunStatus === 'taken_over'
                  ? '运行已由人工接管，迟到结果已丢弃'
                  : '调查已降级为人工处理'}
            </strong>
            <p>
              {run.run?.degraded_reason ||
                '未生成可自动建议的业务发现；请人工回到原事项核实，不生成写动作、不自动重试。'}
            </p>
          </div>
        </div>
      ) : null}

      {finding && payload ? (
        <div className="bi-body">
          <section className="bi-section" aria-label="调查结论">
            <div className="bi-section-head">
              <h4>结论</h4>
              <span
                className={`bi-badge tone-${CONCLUSION_TONE[payload.conclusion?.state ?? ''] ?? 'neutral'}`}
              >
                {payload.conclusion?.label ?? payload.conclusion?.state ?? '未知'}
              </span>
              <span className="bi-badge tone-neutral">
                发现状态：{FINDING_STATUS_LABELS[finding.status] ?? finding.status} · v
                {finding.version}
              </span>
              {payload.model_used === false ? (
                <span className="bi-badge tone-ok">确定性只读 · 未调用模型</span>
              ) : null}
            </div>
            <p className="bi-conclusion">{payload.conclusion?.text ?? finding.summary}</p>
            <p className="bi-muted">
              调查对象：{payload.kind_label ?? KIND_LABELS[payload.kind]} · 目标 {payload.target_id}
              {payload.period ? ` · 期间 ${payload.period}` : ''}
              {payload.budget
                ? ` · 步骤预算 ${payload.budget.used ?? 0}/${payload.budget.limit ?? 0}`
                : ''}
              {payload.timeout_ms ? ` · 超时 ${payload.timeout_ms}ms` : ''}
            </p>
            {payload.narrative_guard?.submitted && !payload.narrative_guard.accepted ? (
              <p className="bi-warn-line" role="alert">
                <TriangleAlert size={15} />
                叙述弃权：{payload.narrative_guard.reason}
                {payload.narrative_guard.unsupported_amounts?.length
                  ? `（无依据金额：${payload.narrative_guard.unsupported_amounts.join('、')}）`
                  : ''}
              </p>
            ) : null}
            {finding.error ? (
              <p className="bi-warn-line" role="alert">
                <TriangleAlert size={15} />
                {finding.error}
              </p>
            ) : null}
          </section>

          <section className="bi-section" aria-label="差异">
            <div className="bi-section-head">
              <h4>差异与事实（{payload.differences?.length ?? 0}）</h4>
            </div>
            {payload.differences && payload.differences.length > 0 ? (
              <ul className="bi-diff-list">
                {payload.differences.map((diff, index) => (
                  <li key={diff.id ?? index} className={diff.blocking ? 'is-blocking' : ''}>
                    <div>
                      <strong>{diff.label ?? diff.id ?? '差异'}</strong>
                      {diff.blocking ? (
                        <span className="bi-badge tone-warn">阻断</span>
                      ) : (
                        <span className="bi-badge tone-neutral">核对项</span>
                      )}
                    </div>
                    <p>{diff.detail ?? '—'}</p>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="bi-muted">未发现差异字段；所有核对项记录在步骤与证据中。</p>
            )}
          </section>

          <section className="bi-section" aria-label="证据">
            <div className="bi-section-head">
              <h4>证据与版本（{payload.evidence?.length ?? 0}）</h4>
            </div>
            {payload.evidence && payload.evidence.length > 0 ? (
              <ul className="bi-evidence-list">
                {payload.evidence.map((ev) => {
                  const selected = selectedEvidence === ev.id;
                  return (
                    <li key={ev.id} className={selected ? 'is-selected' : ''}>
                      <button
                        type="button"
                        className="bi-evidence-button"
                        aria-expanded={selected}
                        onClick={() => setSelectedEvidence(selected ? '' : ev.id)}
                      >
                        <span className="bi-evidence-label">
                          <strong>{ev.label}</strong>
                          <small>
                            {ev.object_type ?? '证据'} · {ev.object_id ?? '—'}
                          </small>
                        </span>
                        <span className="bi-badge tone-info">版本 {shortVersion(ev.version)}</span>
                      </button>
                      {selected ? (
                        <div className="bi-evidence-detail">
                          <p>{ev.detail || '无附加说明'}</p>
                          <p className="bi-muted">
                            对象 {ev.object_type}/{ev.object_id} · 版本 {ev.version || '—'}
                            {ev.href ? (
                              <>
                                {' '}
                                · <ExternalLink size={12} /> 来源地址 <code>{ev.href}</code>
                              </>
                            ) : null}
                          </p>
                        </div>
                      ) : null}
                    </li>
                  );
                })}
              </ul>
            ) : (
              <p className="bi-muted">无证据条目（可能来源缺失）。</p>
            )}
          </section>

          <section className="bi-section" aria-label="未检查范围">
            <div className="bi-section-head">
              <h4>未检查范围（{payload.unchecked?.length ?? 0}）</h4>
            </div>
            {payload.unchecked && payload.unchecked.length > 0 ? (
              <ul className="bi-unchecked-list">
                {payload.unchecked.map((item, index) => (
                  <li key={index}>{item}</li>
                ))}
              </ul>
            ) : (
              <p className="bi-muted">无额外未检查范围说明。</p>
            )}
          </section>

          <section className="bi-section" aria-label="责任人与下一步">
            <div className="bi-section-head">
              <h4>责任人与下一步</h4>
            </div>
            <dl className="bi-owner">
              <div>
                <dt>责任人</dt>
                <dd>
                  {owner?.label ?? owner?.role ?? '—'}
                  {owner?.user_id ? ` · ${owner.user_id}` : ' · 按岗位办理'}
                </dd>
              </div>
              <div>
                <dt>下一步</dt>
                <dd>{payload.next_step || '请人工核实原事项。'}</dd>
              </div>
              <div>
                <dt>办理入口</dt>
                <dd>
                  {entry?.label ?? '返回原事项'}
                  {entry?.route ? `（${entry.route}）` : ''}
                  {entry?.target_id ? ` · 目标 ${entry.target_id}` : ''}
                </dd>
              </div>
            </dl>
            <div className="bi-section-actions">
              {onReturn ? (
                <button type="button" className="button secondary small" onClick={handleReturn}>
                  返回原事项办理
                </button>
              ) : null}
            </div>
          </section>

          <section className="bi-section bi-action-section" aria-label="受控写入与人工确认">
            <div className="bi-section-head">
              <h4>受控写入：预览 → 人工确认 → 回执</h4>
              {actionRecipe ? (
                <span className="bi-badge tone-warn">仅人工确认后执行 · 不自动确认/核销/过账</span>
              ) : (
                <span className="bi-badge tone-neutral">无可执行写动作 · 仅人工办理入口</span>
              )}
            </div>
            {takenOver && !receipt ? (
              <div className="bi-no-action">
                <p className="bi-warn-line">
                  <TriangleAlert size={15} />
                  运行已人工接管，当前不提供写动作预览或确认；请返回原事项人工办理，不自动提交、不自动重试。
                </p>
                {!actionRecipe && onReturn ? (
                  <button type="button" className="button secondary" onClick={handleReturn}>
                    返回原事项
                  </button>
                ) : null}
              </div>
            ) : !actionRecipe ? (
              <div className="bi-no-action">
                <p>
                  本调查没有可执行的写动作（不会伪造后端能力或自动改账）。请按上方责任人与下一步，
                  通过既有业务入口人工办理。
                </p>
                {onReturn ? (
                  <button type="button" className="button secondary" onClick={handleReturn}>
                    返回原事项
                  </button>
                ) : null}
              </div>
            ) : !canExecuteAction && !receipt ? (
              <p className="bi-warn-line">
                <TriangleAlert size={15} />
                当前发现状态为“{FINDING_STATUS_LABELS[finding.status] ?? finding.status}”，
                不可生成新的写动作预览；请刷新回查原回执或重新调查。
              </p>
            ) : (
              <>
                {actionRecipe.label ? (
                  <p className="bi-muted">建议动作：{actionRecipe.label}</p>
                ) : null}
                {!action || needsPreview ? (
                  <div className="bi-preview-entry">
                    <label>
                      <span>预览备注（可选）</span>
                      <input
                        value={confirmNote}
                        disabled={previewing || confirming || takingOver}
                        onChange={(event) => setConfirmNote(event.target.value)}
                        placeholder="填写预览说明，供审计留痕"
                      />
                    </label>
                    <button
                      type="button"
                      className="button primary"
                      disabled={previewing || confirming || takingOver || !canExecuteAction}
                      onClick={() => void previewAction()}
                    >
                      <Sparkles size={15} />
                      {previewing ? '生成预览中…' : '预览写动作（不执行）'}
                    </button>
                    <p className="bi-muted">
                      预览只生成待确认动作与指纹，不会修改核销单、凭证、余额或任何业务数据。
                    </p>
                  </div>
                ) : null}

                {action && !needsPreview ? (
                  <div className="bi-action-box">
                    <div className="bi-action-meta">
                      <span className="bi-badge tone-neutral">
                        动作状态：
                        {ACTION_STATUS_LABELS[action.status] ??
                          action.status_label ??
                          action.status}
                      </span>
                      <span className="bi-badge tone-info" title={action.fingerprint}>
                        指纹 {action.fingerprint.slice(0, 12)}…
                      </span>
                      <span className="bi-badge tone-neutral">
                        有效期至{' '}
                        {action.expires_at ? action.expires_at.replace('T', ' ').slice(0, 19) : '—'}
                      </span>
                      {action.expired ? <span className="bi-badge tone-warn">已过期</span> : null}
                    </div>
                    {action.preview?.description ? <p>{action.preview.description}</p> : null}
                    {action.preview?.what_it_will_do ? (
                      <p className="bi-muted">将执行：{action.preview.what_it_will_do}</p>
                    ) : null}
                    {action.preview?.what_it_will_not_do ? (
                      <p className="bi-muted">不会执行：{action.preview.what_it_will_not_do}</p>
                    ) : null}
                    {action.preview?.warnings && action.preview.warnings.length > 0 ? (
                      <ul className="bi-warning-list">
                        {action.preview.warnings.map((warning, index) => (
                          <li key={index}>{warning}</li>
                        ))}
                      </ul>
                    ) : null}
                    {action.preview?.payload?.order_create ? (
                      <div className="bi-order-preview">
                        <h5>待生成核销草稿单（预览，不写账）</h5>
                        <dl>
                          <div>
                            <dt>相对方</dt>
                            <dd>
                              {action.preview.payload.order_create.counterparty_name ?? '—'}
                              {action.preview.payload.order_create.contract_no
                                ? ` · 合同 ${action.preview.payload.order_create.contract_no}`
                                : ''}
                            </dd>
                          </div>
                          <div>
                            <dt>金额</dt>
                            <dd>{action.preview.payload.order_create.total ?? '—'}</dd>
                          </div>
                          <div>
                            <dt>来源</dt>
                            <dd>
                              {action.preview.payload.order_create.source_type ?? 'receipt'} ·{' '}
                              {action.preview.payload.order_create.receipt_id ?? '—'}
                            </dd>
                          </div>
                          <div>
                            <dt>分摊</dt>
                            <dd>
                              {(action.preview.payload.order_create.allocations ?? []).map(
                                (item, index) => (
                                  <span key={index}>
                                    {index > 0 ? '；' : ''}
                                    {item.item_id ?? '—'} · {item.amount ?? '—'}
                                  </span>
                                ),
                              )}
                            </dd>
                          </div>
                          <div>
                            <dt>凭证草稿</dt>
                            <dd>
                              {action.preview.payload.order_create.voucher_spec?.voucher_date ??
                                '—'}{' '}
                              ·{' '}
                              {action.preview.payload.order_create.voucher_spec?.description ?? '—'}
                              <ul className="bi-voucher-lines">
                                {formatLines(
                                  action.preview.payload.order_create.voucher_spec?.lines,
                                ).map((line, index) => (
                                  <li key={index}>{line}</li>
                                ))}
                              </ul>
                            </dd>
                          </div>
                        </dl>
                        <p className="bi-muted">
                          仅创建待接受建议、未确认核销的草稿单；不自动确认核销、不生成或过账凭证、不核减余额。
                        </p>
                      </div>
                    ) : null}

                    {action.status === 'prepared' &&
                    !action.expired &&
                    !needsPreview &&
                    !takenOver ? (
                      <div className="bi-confirm-box">
                        <label className="bi-confirm-check">
                          <input
                            type="checkbox"
                            checked={confirmChecked}
                            disabled={confirming || previewing || takingOver}
                            onChange={(event) => setConfirmChecked(event.target.checked)}
                          />
                          <span>
                            我已核对上述预览、指纹与来源版本，明确确认由系统调用既有核销服务幂等路径生成核销草稿单
                            （不自动确认核销、不复核、不过账）。
                          </span>
                        </label>
                        <div className="bi-form-actions">
                          <button
                            type="button"
                            className="button primary"
                            disabled={!confirmChecked || confirming || previewing || takingOver}
                            onClick={() => void confirmAction()}
                          >
                            <CheckCircle2 size={15} />
                            {confirming ? '执行中…' : '人工确认并生成核销草稿单'}
                          </button>
                          <button
                            type="button"
                            className="button secondary"
                            disabled={confirming || previewing || takingOver}
                            onClick={() => void previewAction()}
                          >
                            重新预览
                          </button>
                        </div>
                      </div>
                    ) : null}

                    {action.status === 'confirmed' && !receipt ? (
                      <p className="bi-notice" role="status">
                        <CheckCircle2 size={15} />
                        动作已确认执行；请刷新回查执行回执。
                      </p>
                    ) : null}
                  </div>
                ) : null}

                {confirmError ? (
                  <div className="bi-alert" role="alert">
                    <TriangleAlert size={16} />
                    <div>
                      <strong>写动作未确认成功</strong>
                      <p>{confirmError}</p>
                      <p className="bi-muted">
                        不会自动重试。若结果未知，请先“刷新回查”核对核销单是否已生成；确需继续时重新预览并人工确认。
                      </p>
                    </div>
                  </div>
                ) : null}

                {receipt ? (
                  <div className="bi-receipt" role="status" aria-label="执行回执">
                    <h5>
                      <CheckCircle2 size={16} /> 执行回执
                    </h5>
                    <dl>
                      <div>
                        <dt>回执状态</dt>
                        <dd>
                          {receipt.status === 'succeeded' ? '成功（幂等保存）' : receipt.status}
                          {writeResult?.replayed ? ' · 幂等重放' : ''}
                        </dd>
                      </div>
                      <div>
                        <dt>回执 ID</dt>
                        <dd>{receipt.id}</dd>
                      </div>
                      {writeResult?.order ? (
                        <>
                          <div>
                            <dt>核销草稿单</dt>
                            <dd>
                              {writeResult.order.order_no ?? writeResult.order.id ?? '—'}
                              {writeResult.order.contract_no
                                ? ` · 合同 ${writeResult.order.contract_no}`
                                : ''}
                            </dd>
                          </div>
                          <div>
                            <dt>草稿状态</dt>
                            <dd>
                              建议 {writeResult.order.suggestion_status ?? 'pending'}
                              （待接受，不自动确认） · 核销{' '}
                              {writeResult.order.writeoff_status ?? 'open'}（未确认/未核销） · 金额{' '}
                              {writeResult.order.total ?? '—'}
                            </dd>
                          </div>
                        </>
                      ) : null}
                      {writeResult?.idempotency_key ? (
                        <div>
                          <dt>幂等键</dt>
                          <dd>{writeResult.idempotency_key}</dd>
                        </div>
                      ) : null}
                      <div>
                        <dt>自动操作</dt>
                        <dd>
                          未自动确认、未自动过账、未自动审批（仅人工确认后经既有幂等路径生成草稿）
                        </dd>
                      </div>
                    </dl>
                    <p className="bi-muted">
                      回执已持久化：重复点击或网络重试将按幂等键返回同一回执/同一核销草稿单，不会重复生成。
                    </p>
                  </div>
                ) : null}
              </>
            )}
          </section>
        </div>
      ) : null}

      {run && activeRunStatus === 'running' && !finding && !loading ? (
        <p className="bi-muted">调查执行中，请稍后刷新回查。</p>
      ) : null}
      {loading ? (
        <p className="bi-muted" role="status">
          正在执行确定性调查（复核权限、来源版本、预算、超时与租约）…
        </p>
      ) : null}
    </div>
  );

  if (embedded) return content;

  return (
    <div className="modal-backdrop bi-backdrop">
      <div
        className="settlement-dialog bi-dialog"
        role="dialog"
        aria-modal="true"
        aria-label="业务调查"
      >
        {content}
      </div>
    </div>
  );
}
