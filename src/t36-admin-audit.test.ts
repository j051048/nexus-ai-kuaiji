import { describe, expect, it } from 'vitest';
import { auditChanges, auditScopeMatches } from './admin-audit';
import type { AuditRow } from './admin-audit';

const row: AuditRow = {
  id: '1',
  firm_id: 'centre',
  company_id: 'unit',
  user_id: 'user',
  user_name: '管理员',
  object_id: 'unit',
  action: 'company.update',
  created_at: '2026-01-01',
  details: {
    before: { name: '旧名称', status: 'active', tax_id: 'never-render' },
    after: { name: '新名称', status: 'active', secret: 'never-render' },
    tax_id_action: 'replace',
  },
};

describe('T36 操作记录', () => {
  it('仅列出变化的字段，税号只说明动作', () => {
    const changes = auditChanges(row);
    expect(changes).toContainEqual(['企业名称', '旧名称', '新名称']);
    expect(JSON.stringify(changes)).not.toMatch(/never-render|正常服务/);
    expect(JSON.stringify(changes)).toContain('更换');
  });

  it('区分未知与关闭，支持账套岗位、资料来源和 AI 开关', () => {
    const change = (action: string, details: unknown) => auditChanges({ ...row, action, details });
    expect(change('admin.ai.configure', { before_enabled: true, enabled: false })).toContainEqual([
      'AI 处理',
      '开启',
      '暂停',
    ]);
    expect(change('admin.ai.configure', { enabled: true })).toContainEqual([
      'AI 处理',
      '未记录',
      '开启',
    ]);
    expect(change('duty_role.revoke', { role: 'accounting_operator' })).toContainEqual([
      '岗位',
      '核算经办',
      '已撤销',
    ]);
    expect(
      change('admin.source.update', { before: { mode: 'file' }, after: { mode: 'interface' } }),
    ).toContainEqual(['获取方式', '文件导入', '接口对接']);
    expect(change('admin.account.link_created', { activation_digest: 'hidden' })).toEqual([]);
  });

  it('显示实际模板和行业名，保留上一版本', () => {
    const source = auditChanges({
      ...row,
      action: 'admin.source.update',
      details: {
        before: { template: 'bank_receipt', template_version: 0 },
        after: { template: 'bank_statement', template_version: 2 },
      },
    });
    expect(source).toContainEqual(['模板', '银行回单', '银行流水']);
    expect(source).toContainEqual(['模板版本', '默认模板', '第 2 版']);
    const preset = auditChanges({
      ...row,
      action: 'admin.preset.create',
      details: {
        before: { industry: 'general', version: 1 },
        after: { industry: 'taxi', version: 2 },
      },
    });
    expect(preset).toContainEqual(['行业', '通用企业', '出租车企业']);
    expect(preset).toContainEqual(['版本', '第 1 版', '第 2 版']);
  });

  it('部门审批授权与撤销显示实际单位的部门', () => {
    const snapshot = { department_name: '财务中心' };
    const change = (op: string, before: unknown, after: unknown) =>
      auditChanges({
        ...row,
        action: 'company.department.approver.' + op,
        details: { before, after },
      });
    expect(change('grant', null, snapshot)).toContainEqual(['审批部门', '未设置', '财务中心']);
    expect(change('revoke', snapshot, null)).toContainEqual(['审批部门', '财务中心', '已移除']);
  });

  it('拒绝其他中心、其他企业及缺少归属的记录', () => {
    expect(auditScopeMatches([row], 'centre', 'unit')).toBe(true);
    expect(auditScopeMatches([row], 'other')).toBe(false);
    expect(auditScopeMatches([row], 'centre', 'other')).toBe(false);
    expect(auditScopeMatches([{ ...row, company_id: undefined }], 'centre', 'unit')).toBe(false);
  });
});
