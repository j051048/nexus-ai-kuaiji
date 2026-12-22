import { describe, expect, it } from 'vitest';
import { caseCanClose, caseMissingFields, caseReasonError, caseStateLabels } from './case-types';
import { caseNextOperation, caseAssignee } from './case-types';
import type { CaseTask } from './case-types';

describe('异常与补件交互边界', () => {
  it('只提示当前可办动作，核验不预选同意，接受后须另行关闭', () => {
    const task = { kind: 'exception', state: 'open', permissions: { manage: true } } as CaseTask;
    expect(caseNextOperation(task)).toBe('assign');
    expect(caseNextOperation({ ...task, assignee_id: 'B' })).toBe('comment');
    expect(caseNextOperation({ ...task, state: 'response_submitted' })).toBe('verify');
    expect(caseNextOperation({ ...task, state: 'in_review' })).toBe('close');
    expect(caseNextOperation({ ...task, state: 'response_submitted', event_id: 'invoice' })).toBe(
      'comment',
    );
    expect(
      caseNextOperation({
        ...task,
        state: 'response_submitted',
        replacement_choices: [{ id: 'scan', filename: '原件' }],
      }),
    ).toBe('comment');
    expect(
      caseNextOperation({ ...task, permissions: { manage: false, respond: true, upload: false } }),
    ).toBe('respond');
    expect(caseNextOperation({ ...task, state: 'closed' })).toBe('comment');
    expect(caseNextOperation({ ...task, kind: 'supplement', state: 'awaiting_info' })).toBe(
      'comment',
    );
  });
  it('只预选唯一的有效责任人，不跨任务复用、不替换已经失效的指派', () => {
    const choices = [{ user_id: 'B' }, { user_id: 'E' }];
    expect(caseAssignee(null, choices)).toBe('');
    expect(caseAssignee(null, choices.slice(0, 1))).toBe('B');
    expect(caseAssignee('E', choices)).toBe('E');
    expect(caseAssignee('E', choices.slice(0, 1))).toBe('');
    expect(caseAssignee(null, [])).toBe('');
  });
  it('待补件和待核验不能直接关闭', () => {
    const row = { permissions: { manage: true }, state: 'awaiting_info' } as CaseTask;
    expect(caseCanClose(row)).toBe(false);
    expect(caseCanClose({ ...row, state: 'response_submitted' })).toBe(false);
    expect(caseCanClose({ ...row, state: 'in_review' })).toBe(true);
    expect(
      caseCanClose({
        ...row,
        state: 'open',
        permissions: { manage: false, respond: false, upload: false },
      }),
    ).toBe(false);
  });
  it('必填补件字段不能空白', () => {
    expect(
      caseMissingFields(
        { required_fields: ['用途', '合同编号'] },
        { 用途: ' ', 合同编号: 'HT-01' },
      ),
    ).toEqual(['用途']);
    expect(caseReasonError(' ')).toBeTruthy();
    expect(caseReasonError('已核实')).toBe('');
  });
  it('接受补件后仍提示核验后处理中', () => {
    expect(caseStateLabels.in_review).toBe('核验后处理中');
  });
});
