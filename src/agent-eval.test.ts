import { readFileSync } from 'node:fs';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { AgentEvaluationWorkbench } from './AgentEvaluationWorkbench';
import {
  agentEvalFindingStatusLabels,
  agentEvalGateStatusLabels,
  agentEvalGradeLabels,
  agentEvalQuery,
  agentEvalRateText,
  agentEvalRatioText,
  agentEvalRunStatusLabels,
  agentEvalSourceLabels,
  agentEvalTabs,
  agentEvalTaskTypeLabels,
  isAgentEvalPeriod,
  parseAgentEvalCases,
} from './agent-eval-types';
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
  company_name: '合成客运有限公司',
  permissions: {
    edit: true,
    review: true,
    export: true,
    manage: true,
    pay: false,
  },
};

describe('F3 Agent 评测、运营与审计回放类型与展示辅助', () => {
  it('注册单据工作台分区并挂载 AgentEvaluationWorkbench', () => {
    const section = ledgerSections.find((item) => item.id === 'agent-eval');
    expect(section?.label).toBe('Agent 评测与运营');
    expect(section?.hint).toContain('不调用模型');
    expect(section?.hint).toContain('不自动授予权限');
    const source = readFileSync(new URL('./DocumentsWorkbench.tsx', import.meta.url), 'utf8');
    expect(source).toContain(
      "import { AgentEvaluationWorkbench } from './AgentEvaluationWorkbench'",
    );
    expect(source).toContain("section === 'agent-eval'");
    expect(source).toContain('<AgentEvaluationWorkbench');
  });

  it('固定六类任务标签、五个分区与来源/状态标签', () => {
    expect(agentEvalTabs.map((item) => item.id)).toEqual([
      'operations',
      'evaluation',
      'quality',
      'reports',
      'replay',
    ]);
    expect(Object.keys(agentEvalTaskTypeLabels)).toEqual([
      'document_classification',
      'template_matching',
      'bank_match',
      'expense_reconciliation',
      'close_attribution',
      'tax_policy_qa',
    ]);
    expect(agentEvalSourceLabels.synthetic).toContain('合成');
    expect(agentEvalSourceLabels.redacted_samples).toContain('脱敏');
    expect(agentEvalGradeLabels.good).toBe('良好');
    expect(agentEvalGradeLabels.needs_correction).toBe('需修正');
    expect(agentEvalGateStatusLabels.failed).toContain('拦截');
    expect(agentEvalRunStatusLabels.taken_over).toBe('人工接管');
    expect(agentEvalFindingStatusLabels.manual_review).toBe('待人工复核');
  });

  it('指标文本分母为 0 显示 —，不把 null 记为 0%', () => {
    expect(agentEvalRateText(null)).toBe('—');
    expect(agentEvalRateText(undefined)).toBe('—');
    expect(agentEvalRateText(0)).toBe('0.0%');
    expect(agentEvalRatioText({ value: null, numerator: 0, denominator: 0 })).toBe('—');
    expect(agentEvalRatioText({ value: 0.5, numerator: 1, denominator: 2 })).toBe('50.0%（1/2）');
    expect(agentEvalRatioText({ value: 1, numerator: 42, denominator: 42 })).toBe(
      '100.0%（42/42）',
    );
  });

  it('查询串跳过空值并编码，期间格式严格校验', () => {
    expect(agentEvalQuery({ book_id: 'book 1', period: '2026-10', limit: 20, empty: '' })).toBe(
      '?book_id=book+1&period=2026-10&limit=20',
    );
    expect(agentEvalQuery({ book_id: undefined, period: null })).toBe('');
    expect(isAgentEvalPeriod('2026-10')).toBe(true);
    expect(isAgentEvalPeriod('2026-13')).toBe(false);
    expect(isAgentEvalPeriod('2026-1')).toBe(false);
    expect(isAgentEvalPeriod('')).toBe(false);
  });

  it('用例 JSON 解析拒绝非法 JSON 与非对象条目', () => {
    expect(parseAgentEvalCases('')).toEqual([]);
    expect(parseAgentEvalCases('[{"id":"case-1"}]')).toEqual([{ id: 'case-1' }]);
    expect(() => parseAgentEvalCases('{not json')).toThrow('用例必须为合法 JSON 数组');
    expect(() => parseAgentEvalCases('{"id":"case-1"}')).toThrow('用例必须为 JSON 数组');
    expect(() => parseAgentEvalCases('[1]')).toThrow('每条用例必须为 JSON 对象');
    expect(() => parseAgentEvalCases('[null]')).toThrow('每条用例必须为 JSON 对象');
  });
});

describe('F3 Agent 评测与运营工作台渲染', () => {
  it('未选择账套时呈现空态与边界说明，不出现 undefined', () => {
    const html = renderToStaticMarkup(
      createElement(AgentEvaluationWorkbench, {
        session,
        books: [],
        bookId: '',
        onBookChange: () => {},
      }),
    );
    expect(html).toContain('Agent 评测、运营与审计回放');
    expect(html).toContain('尚未选择账套');
    expect(html).toContain('L2 默认、L3 白名单默认关闭');
    expect(html).toContain('不计算金额/税额/余额');
    expect(html).toContain('不自动审批/核销/过账');
    expect(html).toContain('不自动修改权限');
    expect(html).toContain('只读事实重算');
    expect(html).not.toContain('undefined');
  });

  it('选择账套后渲染五个分区入口、账套名称与只读运营提示', () => {
    const html = renderToStaticMarkup(
      createElement(AgentEvaluationWorkbench, {
        session,
        books: [book],
        bookId: book.id,
        onBookChange: () => {},
      }),
    );
    expect(html).toContain('2026年10月账套');
    expect(html).toContain('2026-10');
    for (const tab of agentEvalTabs) {
      expect(html).toContain(tab.label);
    }
    expect(html).toContain('运营看板');
    expect(html).toContain('正在加载运营看板');
    expect(html).toContain('只读事实重算');
    expect(html).toContain('不自动授予权限');
    expect(html).toContain('脱敏');
    expect(html).toContain('独立复核人');
    expect(html).not.toContain('undefined');
  });

  it('前端只调用评测/回放/运营接口，且明示只读、脱敏与不自动授权', () => {
    const source = readFileSync(new URL('./AgentEvaluationWorkbench.tsx', import.meta.url), 'utf8');
    expect(source).toContain('/agent-eval/operations');
    expect(source).toContain('/agent-eval/sets');
    expect(source).toContain('/versions');
    expect(source).toContain('/agent-eval/runs');
    expect(source).toContain('/replay');
    expect(source).toContain('/agent-eval/quality/batches');
    expect(source).toContain('/agent-eval/quality/samples/');
    expect(source).toContain('/agent-eval/quality/reports');
    expect(source).toContain('/agent/runs');
    expect(source).toContain("method: 'POST'");
    expect(source).toContain('idempotency_key: newIdempotencyKey()');
    expect(source).toContain('独立复核人');
    expect(source).toContain('不自动变更权限');
    expect(source).toContain('脱敏');
    expect(source).toContain('不调用模型');
    expect(source).not.toContain('localStorage');
    expect(source).not.toContain('approvePermission');
  });
});
