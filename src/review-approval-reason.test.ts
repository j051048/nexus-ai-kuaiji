import { describe, expect, it } from 'vitest';
import {
  approvalBlockerReason,
  canApproveResponsibility,
  type ApprovalBlockerInput,
  type ReviewResponsibilityData,
} from './review-policy';

const independent: ReviewResponsibilityData = {
  state: 'awaiting_review',
  draft_version: 4,
  maker_user_id: 'maker-a',
  maker_name: '制单甲',
  content_revision: 2,
  policy_version: 3,
  mode: 'independent',
  label: '独立复核',
  independent: null,
  can_review: true,
  blocked_reason: null,
  reviewer_user_id: null,
  reviewer_name: null,
  reviewed_version: null,
};

function input(overrides: Partial<ApprovalBlockerInput> = {}): ApprovalBlockerInput {
  return {
    draftStatus: 'draft',
    loading: false,
    sourceInactive: false,
    periodClosed: false,
    hasReviewPermission: true,
    review: independent,
    userId: 'reviewer-b',
    reason: '',
    localDemo: false,
    busy: false,
    dirty: false,
    acknowledged: true,
    balanced: true,
    issueCount: 0,
    hasEvidenceReference: true,
    evidenceError: '',
    error: '',
    ...overrides,
  };
}

describe('同屏复核确认按钮的禁用原因', () => {
  it('另一位有复核权限的会计勾选核对后没有阻塞', () => {
    expect(canApproveResponsibility(input().review, 'reviewer-b')).toBe(true);
    expect(approvalBlockerReason(input())).toBeNull();
  });

  it('独立复核下明确说明制单人不能自审，并在本地演示给出切换路径', () => {
    const own = input({ userId: 'maker-a', localDemo: true });
    expect(canApproveResponsibility(own.review, own.userId)).toBe(false);
    expect(approvalBlockerReason(own)).toContain('本版本由你制单，独立复核下不能自审');
    expect(approvalBlockerReason(own)).toContain('“切换验证身份”选择“独立复核”');
    expect(approvalBlockerReason(input({ userId: 'maker-a' }))).not.toContain('本地演示');
  });

  it('没有账套复核权限时先说明权限，不误导用户去重新勾选', () => {
    expect(approvalBlockerReason(input({ hasReviewPermission: false }))).toContain('没有复核权限');
  });

  it('保留服务端返回的复核限制，不把它误报为勾选缺失', () => {
    const review = {
      ...independent,
      can_review: false,
      blocked_reason: '申请人不能审核本人业务事项的凭证',
    };
    expect(approvalBlockerReason(input({ review, acknowledged: true }))).toContain(
      '申请人不能审核本人业务事项的凭证',
    );
  });

  it('单人办理必须填写办理说明，填写后放行', () => {
    const review: ReviewResponsibilityData = {
      ...independent,
      mode: 'single_operator',
      label: '单人办理（非独立复核）',
    };
    const sameMaker = input({ review, userId: 'maker-a', reason: '已核' });
    expect(canApproveResponsibility(review, 'maker-a')).toBe(true);
    expect(approvalBlockerReason(sameMaker)).toContain('至少 3 个字的办理说明');
    expect(approvalBlockerReason({ ...sameMaker, reason: '已逐项核对' })).toBeNull();
  });

  it('已勾选后若仍禁用，继续指出真正剩下的条件', () => {
    expect(approvalBlockerReason(input({ acknowledged: false }))).toContain(
      '我已核对原件、金额和会计处理',
    );
    expect(approvalBlockerReason(input({ issueCount: 2 }))).toContain('仍有 2 项待处理问题');
    expect(approvalBlockerReason(input({ periodClosed: true }))).toContain('账期已关闭');
    expect(approvalBlockerReason(input({ dirty: true }))).toContain('先保存草稿');
    expect(approvalBlockerReason(input({ evidenceError: '读取失败' }))).toContain('原件暂不可读取');
  });
});
