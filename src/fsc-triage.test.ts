import { describe, expect, it } from 'vitest';
import {
  DEFAULT_TRIAGE_POLICY,
  attachOaRef,
  classifyReviewDraft,
  classifyTaskLane,
  employeeProgressSteps,
  parseOaRef,
  isQuickReviewCandidate,
} from './fsc-triage';

describe('T33 待办分类与复核勾选边界', () => {
  it('本地偏好被篡改，跨期、疑似重复或首次收款仍提示重点核对', () => {
    const forged = {
      ...DEFAULT_TRIAGE_POLICY,
      greenMaxYuan: 500000,
      blockCrossPeriod: false,
      blockNewCounterparty: false,
    };
    for (const title of ['跨期发票', '首次收款', '重复票据']) {
      expect(
        classifyTaskLane(
          { kind: 'review', state: 'draft', bucket: 'action', overdue: false, title, amount: '18' },
          forged,
        ).lane,
      ).toBe('high_risk');
    }
  });
  it('快速勾选只取服务端标记无异常的低风险候选，个人金额偏好和旧红线开关不生效', () => {
    const row = {
      book_id: 'B',
      draft_id: 'D',
      expected_version: 1,
      company_id: 'A',
      company_name: '甲',
      book_name: '账套',
      period: '2026-11',
      source_date: '2026-11-01',
      template: 'bank',
      risk: 'low' as const,
      risk_legacy: 'basic_clear' as const,
      risk_rule_version: 'review-risk-v1',
      risk_reasons: [],
      issue_count: 0,
      source_amount: '5000.00',
      description: '手续费',
    };
    expect(isQuickReviewCandidate(row)).toBe(true);
    for (const change of [
      { risk: 'medium' as const },
      { risk: 'high' as const },
      { issue_count: 1 },
      { risk_reasons: ['异常'] },
      { source_amount: '5000.01' },
      { source_amount: '1,2' },
      { source_amount: '3.123' },
      { description: '' },
      { company_id: '' },
      { draft_id: '' },
      { book_id: '' },
      { template: 'business' },
      { source_amount: '' },
      { risk_rule_version: '' },
      { risk_legacy: 'basic_exception' as const },
      { description: '首次付款' },
      { description: '跨期发票' },
      { description: '重复票据' },
      { expected_version: 0 },
    ])
      expect(isQuickReviewCandidate({ ...row, ...change })).toBe(false);
    expect(classifyReviewDraft({ amount: '10', risk_level: 'low', issue_count: 0 }).lane).not.toBe(
      'green_pass',
    );
    expect(classifyReviewDraft({ amount: '10', has_evidence: true, issue_count: 0 }).lane).not.toBe(
      'green_pass',
    );
    expect(
      classifyReviewDraft({ amount: '10', risk_level: 'low', has_evidence: true }).lane,
    ).not.toBe('green_pass');
  });
  it('小额无异常报销与复核单进入小额待核对', () => {
    const decision = classifyTaskLane({
      kind: 'review',
      state: 'draft',
      bucket: 'action',
      overdue: false,
      amount: '1280.00',
      title: '车队常规办公耗材采购',
    });
    expect(decision.lane).toBe('green_pass');
    expect(decision.badge).toBe('小额待核对');
  });

  it('超过金额红线、逾期或命中跨期/首次账号关键词的任务强制进入高风险拦截', () => {
    const overLimit = classifyTaskLane(
      {
        kind: 'review',
        state: 'draft',
        bucket: 'action',
        overdue: false,
        amount: '18500.00',
        title: '媒介投放首付款',
      },
      { ...DEFAULT_TRIAGE_POLICY, smallAmountYuan: 5000 },
    );
    expect(overLimit.lane).toBe('high_risk');
    expect(overLimit.reasons[0]).toContain('超过小额筛选上限');

    const crossPeriod = classifyTaskLane({
      kind: 'business',
      state: 'submitted',
      bucket: 'action',
      overdue: false,
      amount: '600.00',
      title: '去年跨期发票补报',
    });
    expect(crossPeriod.lane).toBe('high_risk');
    expect(crossPeriod.reasons.some((r) => r.includes('跨期'))).toBe(true);
  });

  it('批量复核台精准识别低风险候选凭证与高风险需核对凭证', () => {
    expect(
      classifyReviewDraft({
        amount: '860.00',
        issue_count: 0,
        risk_level: 'low',
        description: '日常维修费',
        has_evidence: true,
      }).lane,
    ).toBe('green_pass');

    const blocked = classifyReviewDraft({
      amount: '860.00',
      issue_count: 2,
      risk_level: 'high',
      description: '缺失原件凭证',
      has_evidence: false,
    });
    expect(blocked.lane).toBe('high_risk');
    expect(blocked.reasons.length).toBeGreaterThanOrEqual(2);
  });

  it('金额缺失或格式非法时不纳入小额待核对，合法零值、正常金额与超额分别归类准确', () => {
    const base = {
      kind: 'review' as const,
      state: 'draft',
      bucket: 'action' as const,
      overdue: false,
      title: '常规费用核对',
    };
    const missing = classifyTaskLane({ ...base, amount: null });
    expect(missing.lane).not.toBe('green_pass');
    expect(missing.badge).toBe('金额待核对');
    expect(missing.reasons[0]).toContain('打开原件');

    const emptyStr = classifyTaskLane({ ...base, amount: '   ' });
    expect(emptyStr.lane).not.toBe('green_pass');
    expect(emptyStr.badge).toBe('金额待核对');

    const invalid = classifyTaskLane({ ...base, amount: '未知' });
    expect(invalid.lane).not.toBe('green_pass');
    expect(invalid.badge).toBe('金额待核对');

    const zero = classifyTaskLane({ ...base, amount: '0.00' });
    expect(zero.lane).toBe('green_pass');

    const small = classifyTaskLane({ ...base, amount: '12' });
    expect(small.lane).toBe('green_pass');

    const over = classifyTaskLane({ ...base, amount: '5,001' });
    expect(over.lane).toBe('high_risk');

    const draftUnknown = classifyReviewDraft({
      amount: '未知',
      issue_count: 0,
      risk_level: 'low',
      description: '常规凭证',
      has_evidence: true,
    });
    expect(draftUnknown.lane).not.toBe('green_pass');
    expect(draftUnknown.badge).toBe('金额待核对');
  });

  it('原办公审批单号可无损附加与提取', () => {
    const attached = attachOaRef('给车队采购防冻液', 'OA-202611-0091');
    expect(attached).toBe('[原办公审批单号: OA-202611-0091] 给车队采购防冻液');
    expect(parseOaRef(attached)).toEqual({
      oaRef: 'OA-202611-0091',
      cleanText: '给车队采购防冻液',
    });
    // 覆盖旧单号不重复叠加
    const replaced = attachOaRef(attached, 'OA-202611-0099');
    expect(parseOaRef(replaced).oaRef).toBe('OA-202611-0099');
    expect(parseOaRef(replaced).cleanText).toBe('给车队采购防冻液');
  });

  it('快递物流式进度条准确表达正常流转与退回补件状态', () => {
    const returned = employeeProgressSteps('returned');
    expect(returned[1]).toEqual({ label: '退回待补件', status: 'returned' });
    const handed = employeeProgressSteps('handed_off');
    expect(handed[2].status).toBe('current');
    const paid = employeeProgressSteps('exported');
    expect(paid.every((s) => s.status === 'done')).toBe(true);
  });
});
