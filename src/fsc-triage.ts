import type { ReviewPending } from './review-types';
import type { Session } from './types';
import { viewStorageKey, type WorkspaceTask } from './workspace-types';

export type TriageLane = 'green_pass' | 'high_risk' | 'waiting' | 'standard';

// Only narrows the small-amount view on My tasks. Never an approval setting.
export interface FscTriagePolicy {
  smallAmountYuan: number;
}

export const DEFAULT_TRIAGE_POLICY = Object.freeze({ smallAmountYuan: 5000 });
type Identity = Pick<Session, 'mode' | 'user_id' | 'firm_id'>;
function validAmount(amount: number) {
  return (
    Number.isInteger(amount) && amount >= 100 && amount <= DEFAULT_TRIAGE_POLICY.smallAmountYuan
  );
}

export function readTriagePolicy(session: Identity): FscTriagePolicy {
  if (!session.firm_id || !session.user_id) return DEFAULT_TRIAGE_POLICY;
  try {
    const smallAmountYuan = Number(
      window.localStorage.getItem(viewStorageKey(session) + ':small-amount'),
    );
    if (validAmount(smallAmountYuan)) return { smallAmountYuan };
  } catch {
    // Browsers may disable storage.
  }
  return DEFAULT_TRIAGE_POLICY;
}

export function saveTriagePolicy(session: Identity, { smallAmountYuan }: FscTriagePolicy): boolean {
  if (!session.firm_id || !session.user_id || !validAmount(smallAmountYuan)) return false;
  try {
    window.localStorage.setItem(viewStorageKey(session) + ':small-amount', String(smallAmountYuan));
    return true;
  } catch {
    return false;
  }
}

const STRICT_AMOUNT_PATTERN = /^[+-]?(?:\d+(?:\.\d+)?|\.\d+)$/;

export function parseAmountYuan(raw: string | null | undefined): number | null {
  if (typeof raw !== 'string') return null;
  const trimmed = raw.trim();
  if (!trimmed) return null;
  const digits = trimmed.replace(/^[¥￥]\s*/, '');
  if (digits.includes(',') && !/^[+-]?\d{1,3}(?:,\d{3})+(?:\.\d+)?$/.test(digits)) return null;
  const cleaned = digits.replace(/,/g, '');
  if (!STRICT_AMOUNT_PATTERN.test(cleaned)) return null;
  const n = Number(cleaned);
  return Number.isFinite(n) ? Math.abs(n) : null;
}

export interface TriageDecision {
  lane: TriageLane;
  badge: string;
  reasons: string[];
}

const HIGH_RISK_KINDS = new Set(['case', 'alert', 'fee_variance', 'bridge_return', 'writeoff']);
const HIGH_RISK_STATES = new Set(['failed', 'exception', 'returned', 'blocked', 'rejected']);
const WAITING_STATES = new Set(['awaiting_info', 'waiting', 'pending_material']);

export function classifyTaskLane(
  task: Pick<WorkspaceTask, 'kind' | 'state' | 'bucket' | 'overdue' | 'amount' | 'title'>,
  policy: FscTriagePolicy = DEFAULT_TRIAGE_POLICY,
): TriageDecision {
  if (task.bucket === 'waiting' || WAITING_STATES.has(task.state)) {
    return {
      lane: 'waiting',
      badge: '待子公司补件',
      reasons: ['正在等待子公司补充票据或确认说明'],
    };
  }

  const reasons: string[] = [];
  const yuan = parseAmountYuan(task.amount);
  const threshold = validAmount(policy.smallAmountYuan)
    ? policy.smallAmountYuan
    : DEFAULT_TRIAGE_POLICY.smallAmountYuan;

  if (yuan !== null && yuan > threshold) {
    reasons.push(
      `单笔金额 ¥${yuan.toLocaleString('zh-CN')} 超过小额筛选上限（¥${threshold.toLocaleString('zh-CN')}），请核对金额`,
    );
  }
  if (task.overdue) {
    reasons.push('已超目标办理期限，请优先排查未完成事项');
  }
  if (HIGH_RISK_KINDS.has(task.kind) || HIGH_RISK_STATES.has(task.state)) {
    reasons.push('有异常或差异，须对照原始票据逐项核实');
  }
  if (/跨期|无票|白条|重复|重号/.test(task.title)) {
    reasons.push('摘要涉及跨期、缺票或疑似重复，请核对原件');
  }
  if (/首次|新账号|变更账号/.test(task.title)) {
    reasons.push('涉及首次出现的收款账号，请核对合同公章与银行开户信息');
  }

  if (reasons.length > 0) {
    if (yuan === null) {
      reasons.unshift('金额缺失或格式待确认，请打开原件核对');
    }
    return {
      lane: 'high_risk',
      badge: '重点核对',
      reasons,
    };
  }

  if (yuan === null) {
    return {
      lane: 'standard',
      badge: '金额待核对',
      reasons: ['金额缺失或格式待确认，请打开原件核对'],
    };
  }

  if (['review', 'business', 'approval', 'finance', 'handoff', 'intake'].includes(task.kind)) {
    return {
      lane: 'green_pass',
      badge: '小额待核对',
      reasons: [
        `金额在 ¥${threshold.toLocaleString('zh-CN')} 的个人筛选范围内，仍需核对原件和金额`,
      ],
    };
  }

  return {
    lane: 'standard',
    badge: '常规待办',
    reasons: ['请按岗位职责核对后处理'],
  };
}

export function classifyReviewDraft(row: {
  amount?: string | null;
  issue_count?: number;
  risk_level?: string | null;
  description?: string;
  has_evidence?: boolean;
}): TriageDecision {
  const reasons: string[] = [];
  const yuan = parseAmountYuan(row.amount);

  if (row.issue_count == null) reasons.push('校验结果不完整');
  else if (row.issue_count !== 0) {
    reasons.push(`存在 ${row.issue_count} 项校验差异，须人工逐笔核对`);
  }
  if (row.risk_level !== 'low') {
    reasons.push('尚未确认为低风险凭证，请逐笔核对');
  }
  if (yuan !== null && yuan > 5000) {
    reasons.push('金额超过快速勾选上限');
  }
  if (row.has_evidence !== true) {
    reasons.push('请核对凭证来源');
  }
  if (row.description && /首次|新账号|变更账号|跨期|无票|白条|重复|重号/.test(row.description)) {
    reasons.push('摘要涉及收款账户变化、跨期或票据异常');
  }

  if (reasons.length > 0) {
    if (yuan === null) {
      reasons.unshift('金额缺失或格式待确认，请打开原件核对');
    }
    return { lane: 'high_risk', badge: '高风险需核对', reasons };
  }
  if (yuan === null) {
    return {
      lane: 'standard',
      badge: '金额待核对',
      reasons: ['金额缺失或格式待确认，请打开原件核对'],
    };
  }
  return {
    lane: 'green_pass',
    badge: '待预览',
    reasons: ['勾选后请预览并逐项核对'],
  };
}

// A shortcut for selection only. The server rechecks eligibility at preview
// and confirmation. Local display preferences are deliberately not inputs here.
export function isQuickReviewCandidate(row: ReviewPending): boolean {
  return (
    !!row.company_id &&
    !!row.book_id &&
    !!row.draft_id &&
    !!row.description?.trim() &&
    Number.isSafeInteger(row.expected_version) &&
    row.expected_version > 0 &&
    typeof row.source_amount === 'string' &&
    /^[+-]?\d+(?:\.\d{1,2})?$/.test(row.source_amount) &&
    !!row.risk_rule_version?.trim() &&
    Array.isArray(row.risk_reasons) &&
    row.risk_reasons.length === 0 &&
    row.template === 'bank' &&
    classifyReviewDraft({
      amount: row.source_amount,
      issue_count: row.issue_count,
      risk_level: row.risk,
      description: row.description,
      has_evidence: row.risk_legacy === 'basic_clear',
    }).lane === 'green_pass'
  );
}

const OA_REF_PATTERN = /\[原办公审批单号[:：]\s*([^\]]+)\]/;

export function parseOaRef(text: string | null | undefined): {
  oaRef: string;
  cleanText: string;
} {
  if (!text) return { oaRef: '', cleanText: '' };
  const match = text.match(OA_REF_PATTERN);
  if (!match) return { oaRef: '', cleanText: text.trim() };
  return {
    oaRef: match[1].trim(),
    cleanText: text.replace(OA_REF_PATTERN, '').trim(),
  };
}

export function attachOaRef(text: string, oaRef: string): string {
  const { cleanText } = parseOaRef(text);
  const normalized = oaRef.trim().replace(/[\[\]]/g, '');
  if (!normalized) return cleanText;
  return cleanText
    ? `[原办公审批单号: ${normalized}] ${cleanText}`
    : `[原办公审批单号: ${normalized}]`;
}

export interface ProgressStep {
  label: string;
  status: 'done' | 'current' | 'returned' | 'pending';
}

/** 面向子公司普通员工的「快递物流式 4 节点进度条」 */
export function employeeProgressSteps(state: string): ProgressStep[] {
  const returned = state === 'returned' || state === 'rejected' || state === 'awaiting_info';
  if (returned) {
    return [
      { label: '已提交', status: 'done' },
      { label: '退回待补件', status: 'returned' },
      { label: '共享中心入账', status: 'pending' },
      { label: '出纳打款', status: 'pending' },
    ];
  }
  if (state === 'paid' || state === 'settled' || state === 'exported' || state === 'completed') {
    return [
      { label: '已提交', status: 'done' },
      { label: '原审批核验', status: 'done' },
      { label: '共享中心入账', status: 'done' },
      { label: '出纳已打款', status: 'done' },
    ];
  }
  if (state === 'handed_off' || state === 'finance_approved' || state === 'approved') {
    return [
      { label: '已提交', status: 'done' },
      { label: '原审批核验', status: 'done' },
      { label: '共享中心审核中', status: 'current' },
      { label: '出纳待打款', status: 'pending' },
    ];
  }
  if (state === 'department_approved') {
    return [
      { label: '已提交', status: 'done' },
      { label: '子公司已放行', status: 'current' },
      { label: '共享中心入账', status: 'pending' },
      { label: '出纳打款', status: 'pending' },
    ];
  }
  return [
    { label: '已提交', status: 'done' },
    { label: '待核对原审批', status: 'current' },
    { label: '共享中心入账', status: 'pending' },
    { label: '出纳打款', status: 'pending' },
  ];
}
