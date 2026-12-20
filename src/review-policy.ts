/** Display/command contracts only. The server rechecks authorization and policy at write time. */
export interface FormalPosting {
  posted: boolean;
  needs_review: boolean;
  fingerprint: string;
  evidence_ref: string;
  lines: {
    code: string;
    name: string;
    source_code: string;
    mapped_by: string;
    account_version: number;
    debit_cents: number;
    credit_cents: number;
    archives: Record<string, { name?: string; code?: string } | null>;
  }[];
}
export type ReviewPolicyMode = 'independent' | 'single_operator';
export interface ReviewResponsibilityData {
  state: 'unattributed' | 'awaiting_review' | 'reviewed' | 'legacy_unverified';
  draft_version: number;
  maker_user_id: string | null;
  maker_name: string | null;
  content_revision: number | null;
  policy_version: number;
  mode: ReviewPolicyMode;
  label: string;
  independent: boolean | null;
  can_review: boolean;
  blocked_reason: string | null;
  reviewer_user_id: string | null;
  reviewer_name: string | null;
  reviewed_version: number | null;
}
export interface ReviewPolicyData {
  book_id: string;
  ledger_id: string;
  policy: {
    version: number;
    mode: ReviewPolicyMode;
    label: string;
    reason: string;
    confirmed_by: string | null;
    created_at: string | null;
  };
  can_manage: boolean;
  firm_control: {
    single_operator_disabled: boolean;
    management_review_separation: boolean;
    version: number;
    reason: string;
  };
  review_summary?: {
    total_reviewed: number;
    independent: number;
    single_operator: number;
    unverified: number;
    single_operator_ratio: string | null;
  };
}
const record = (value: unknown): value is Record<string, unknown> =>
  !!value && typeof value === 'object' && !Array.isArray(value);
const positive = (value: unknown): value is number =>
  typeof value === 'number' && Number.isSafeInteger(value) && value > 0;
const policyVersion = (value: unknown): value is number => value === 0 || positive(value);
const nullableText = (value: unknown) => value === null || typeof value === 'string';
const nullablePositive = (value: unknown) => value === null || positive(value);
const mode = (value: unknown): value is ReviewPolicyMode =>
  value === 'independent' || value === 'single_operator';

export function reviewModeLabel(value: ReviewPolicyMode): string {
  return value === 'single_operator' ? '单人办理（非独立复核）' : '独立复核';
}
export function boundReviewReason(sent: string | null, editing: string): string {
  return sent ?? (editing.trim() || '已逐项核对原件、金额和会计处理');
}
export function parseReviewResponsibility(
  value: unknown,
  version: number,
): ReviewResponsibilityData | null {
  if (
    !record(value) ||
    !positive(version) ||
    value.draft_version !== version ||
    !['unattributed', 'awaiting_review', 'reviewed', 'legacy_unverified'].includes(
      String(value.state),
    ) ||
    !policyVersion(value.policy_version) ||
    !mode(value.mode) ||
    typeof value.label !== 'string' ||
    typeof value.can_review !== 'boolean' ||
    !(value.independent === null || typeof value.independent === 'boolean') ||
    !nullablePositive(value.content_revision) ||
    !nullablePositive(value.reviewed_version) ||
    !['maker_user_id', 'maker_name', 'blocked_reason', 'reviewer_user_id', 'reviewer_name'].every(
      (key) => nullableText(value[key]),
    )
  )
    return null;
  if (
    value.independent === true &&
    (value.state !== 'reviewed' ||
      value.mode !== 'independent' ||
      !value.maker_user_id ||
      !value.reviewer_user_id ||
      value.maker_user_id === value.reviewer_user_id ||
      !positive(value.reviewed_version))
  )
    return null;
  return value as unknown as ReviewResponsibilityData;
}
export function canApproveResponsibility(
  value: ReviewResponsibilityData | null,
  userId: string,
): boolean {
  return (
    !!value &&
    value.state === 'awaiting_review' &&
    value.can_review &&
    !!value.maker_user_id &&
    !!userId &&
    (value.mode === 'single_operator' || value.maker_user_id !== userId)
  );
}
export interface ApprovalBlockerInput {
  draftStatus: 'draft' | 'approved' | 'exported' | null;
  loading: boolean;
  sourceInactive: boolean;
  periodClosed: boolean;
  hasReviewPermission: boolean;
  review: ReviewResponsibilityData | null;
  userId: string;
  reason: string;
  localDemo: boolean;
  busy: boolean;
  dirty: boolean;
  acknowledged: boolean;
  balanced: boolean;
  issueCount: number;
  hasEvidenceReference: boolean;
  evidenceError: string;
  error: string;
}

/**
 * Explains why the inline-review confirmation stays disabled, without changing
 * the authorization decision itself. The server remains the final authority.
 */
export function approvalBlockerReason(input: ApprovalBlockerInput): string | null {
  if (input.sourceInactive) return '此来源已替代或隔离，仅保留历史记录，不能确认审核。';
  if (input.draftStatus === 'approved') return '本凭证已审核，无需重复确认。';
  if (input.draftStatus === 'exported') return '本凭证已导出，历史凭证不能重复审核。';
  if (input.loading || input.draftStatus === null) return '正在读取凭证与复核权限，请稍候。';
  if (input.draftStatus !== 'draft') return '当前凭证不在待审核状态。';
  if (input.periodClosed) return '当前账期已关闭，不能确认审核；请联系负责会计处理后续调整。';
  if (input.busy) return '正在处理当前操作，请稍候。';
  if (!input.review) return '复核责任信息尚未核验，请刷新后重试。';
  if (input.review.state === 'unattributed')
    return '当前版本尚未确认制单责任人，请先由实际制单会计认领责任，或切换到实际制单会计。';
  if (input.review.state === 'reviewed') return '本版本已审核，请刷新查看最新状态。';
  if (input.review.state === 'legacy_unverified')
    return '历史审核的独立性证据未核实，不能在这里重新确认审核。';
  if (input.review.state !== 'awaiting_review') return '当前版本不在待复核状态，请刷新后重试。';
  const localSwitch = input.localDemo ? '（本地演示可在“切换验证身份”选择“独立复核”）' : '';
  if (!input.hasReviewPermission)
    return `当前账号对该账套没有复核权限，请切换为有复核权限的复核员${localSwitch}。`;
  if (
    input.review.mode === 'independent' &&
    !!input.userId &&
    input.review.maker_user_id === input.userId
  )
    return `本版本由你制单，独立复核下不能自审；请切换为另一位有复核权限的会计${localSwitch}。`;
  if (!input.userId) return '请登录后确认复核权限。';
  if (!input.review.maker_user_id) return '当前待审版本尚未确认制单责任人，请先完成制单责任认领。';
  if (!input.review.can_review)
    return `${
      input.review.blocked_reason || '当前账号暂时不能复核本版本，请切换为符合政策的复核员'
    }${localSwitch}。`;
  if (input.review.mode === 'single_operator' && input.reason.trim().length < 3)
    return '当前为单人办理（非独立复核），请填写至少 3 个字的办理说明。';
  if (input.dirty) return '有尚未保存的修改，请先保存草稿。';
  if (!input.acknowledged) return '请先核对并勾选“我已核对原件、金额和会计处理”。';
  if (!input.balanced) return '借贷金额不平衡，请先修正分录并保存。';
  if (input.issueCount > 0) return `仍有 ${input.issueCount} 项待处理问题，处理后再确认审核。`;
  if (!input.hasEvidenceReference) return '缺少凭据引用，请先补充凭证依据。';
  if (input.evidenceError) return '原件暂不可读取，请重新读取后再核对。';
  if (input.error) return '当前操作存在错误，请先处理错误提示后再提交。';
  return null;
}
export function canRecheck(
  formal: FormalPosting | null | undefined,
  review: ReviewResponsibilityData | null,
  userId: string,
) {
  return !!(
    userId &&
    review?.state === 'reviewed' &&
    review.maker_user_id &&
    review.maker_user_id !== userId &&
    formal?.needs_review &&
    !formal.posted &&
    formal.lines.length > 0 &&
    /^[a-f0-9]{64}$/.test(formal.fingerprint) &&
    formal.lines.every((line) => line.mapped_by && line.mapped_by !== userId)
  );
}
export function approvalBody(
  value: unknown,
  version: number,
  userId: string,
  reason: string,
  formal?: FormalPosting | null,
) {
  const review = parseReviewResponsibility(value, version);
  if (review && canRecheck(formal, review, userId)) {
    return {
      expected_version: version,
      expected_policy_version: review.policy_version,
      expected_posting_fingerprint: formal!.fingerprint,
      review_reason: '已独立核对变更后的正式分录与依据',
    };
  }
  if (!canApproveResponsibility(review, userId) || !review)
    throw new Error('当前版本的制单责任或复核资格尚未通过。请重新读取，并交由符合政策的会计复核。');
  const explanation = reason.trim();
  if (review.mode === 'single_operator' && explanation.length < 3)
    throw new Error('请填写至少 3 个字的单人办理说明；该办理不属于独立复核。');
  return {
    expected_version: version,
    ...(formal && { expected_posting_fingerprint: formal.fingerprint }),
    expected_policy_version: review.policy_version,
    review_reason: explanation || '已核对原件、金额和会计处理',
  };
}
export function parseReviewPolicy(value: unknown, bookId: string): ReviewPolicyData {
  if (record(value) && value.firm_control === undefined) {
    value = {
      ...value,
      firm_control: {
        single_operator_disabled: false,
        management_review_separation: false,
        version: 0,
        reason: '',
      },
    };
  }
  if (
    !record(value) ||
    value.book_id !== bookId ||
    typeof value.ledger_id !== 'string' ||
    !value.ledger_id ||
    typeof value.can_manage !== 'boolean' ||
    !record(value.firm_control) ||
    typeof value.firm_control.single_operator_disabled !== 'boolean' ||
    (value.firm_control.management_review_separation !== undefined &&
      typeof value.firm_control.management_review_separation !== 'boolean') ||
    typeof value.firm_control.version !== 'number' ||
    typeof value.firm_control.reason !== 'string' ||
    !record(value.policy) ||
    !policyVersion(value.policy.version) ||
    !mode(value.policy.mode) ||
    typeof value.policy.reason !== 'string' ||
    typeof value.policy.label !== 'string' ||
    !nullableText(value.policy.confirmed_by) ||
    !nullableText(value.policy.created_at)
  )
    throw new Error('复核政策范围或版本无效，请重新读取当前账套。');
  const s = value.review_summary;
  if (s !== undefined) {
    if (
      !record(s) ||
      !['total_reviewed', 'independent', 'single_operator', 'unverified'].every((k) =>
        policyVersion(s[k]),
      ) ||
      s.total_reviewed !==
        (s.independent as number) + (s.single_operator as number) + (s.unverified as number) ||
      (s.total_reviewed === 0
        ? s.single_operator_ratio !== null
        : typeof s.single_operator_ratio !== 'string' ||
          !/^0\.\d{4}$|^1\.0000$/.test(s.single_operator_ratio) ||
          Math.abs(
            Number(s.single_operator_ratio) -
              (s.single_operator as number) / (s.total_reviewed as number),
          ) > 0.000051)
    )
      throw new Error('复核分类统计不完整，请重新读取；未知不能计为独立复核。');
  }
  return {
    ...(value as unknown as ReviewPolicyData),
    firm_control: {
      ...(value.firm_control as unknown as ReviewPolicyData['firm_control']),
      management_review_separation: value.firm_control.management_review_separation === true,
    },
  };
}
