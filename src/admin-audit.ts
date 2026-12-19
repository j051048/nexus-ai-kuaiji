import { connectorChannelLabels } from './connectors-types';
import type { AdminAuditEvent } from './admin-types';
import { adminRoleLabels, companyStatusLabels } from './admin-types';

export interface AuditRow extends AdminAuditEvent {
  firm_id: string;
  company_name?: string;
  book_name?: string;
  target_name?: string;
}

export function auditScopeMatches(rows: AuditRow[], firmId: string | null, companyId?: string) {
  return (
    Boolean(firmId) &&
    Array.isArray(rows) &&
    rows.every((row) => row.firm_id === firmId && (!companyId || row.company_id === companyId))
  );
}

export const categories = [
  {
    key: 'category.company',
    label: '单位资料与状态',
    actions: {
      'company.create': '新建企业',
      'company.update': '修改企业资料',
      'company.status': '企业状态变更',
      'company.department.create': '新建部门',
    },
  },
  {
    key: 'category.source',
    label: '资料来源',
    actions: {
      'admin.intake_mode.update': '调整资料来源',
      'admin.source.update': '修改资料获取设置',
    },
  },
  {
    key: 'category.people',
    label: '人员与账号',
    actions: {
      'company.member.grant': '配置企业成员',
      'company.member.revoke': '移除企业成员',
      'firm.member.grant': '配置事务所成员',
      'firm.member.revoke': '移除事务所成员',
      'member.handover': '人员工作交接',
      'admin.account.request': '发起账号开通',
      'admin.account.link_created': '生成账号激活链接',
      'admin.account.password_created': '开通成员账号',
      'admin.account.failed': '账号开通失败',
      'admin.account.cancel': '撤销账号邀请',
      'admin.account.accept': '成员接受授权',
    },
  },
  {
    key: 'category.roles',
    label: '岗位与权限',
    actions: {
      'company.department.approver.grant': '配置部门审批人',
      'company.department.approver.revoke': '撤销部门审批人',
      'book.member.grant': '配置账套授权',
      'book.member.revoke': '撤销账套授权',
      'duty_role.grant': '授予职责岗位',
      'duty_role.revoke': '撤销职责岗位',
      'payment_role.grant': '授予资金岗位',
      'payment_role.revoke': '撤销资金岗位',
      'document_voucher_role.grant': '授予凭证岗位',
      'document_voucher_role.revoke': '撤销凭证岗位',
      'firm.review_control.configure': '修改中心复核要求',
    },
  },
  {
    key: 'category.workflow',
    label: '审批流程',
    actions: {
      'workflow.definition.create': '建立审批流程',
      'workflow.definition.publish': '发布审批流程',
      'workflow.definition.rollback': '恢复审批流程版本',
    },
  },
  {
    key: 'category.rules',
    label: '核算设置',
    actions: {
      'admin.preset.create': '创建行业预设',
      'fsc.caliber.created': '新建核算规则',
      'fsc.caliber.trialed': '试算核算规则',
      'fsc.caliber.confirmed': '确认核算规则',
      'fsc.caliber.activated': '启用核算规则',
      'fsc.caliber.retired': '替换旧核算规则',
      'fsc.caliber.deactivated': '停用核算规则',
      'review.policy.configure': '修改复核政策',
      'catalog.account.create': '新建科目',
      'catalog.account.update': '修改科目',
      'catalog.template.create': '新建凭证模板',
      'catalog.template.update': '修改凭证模板',
      'industry_template.pack.create': '新建行业模板',
      'industry_template.pack.submit': '提交行业模板',
      'industry_template.pack.review': '审核行业模板',
      'industry_template.application.create': '申请应用行业模板',
      'industry_template.application.prepare': '准备行业模板',
      'industry_template.application.confirm': '确认行业模板',
      'industry_template.application.pilot_verified': '验证行业模板试点',
      'industry_template.application.switch_blocked': '行业模板切换受阻',
      'industry_template.application.completed': '完成行业模板切换',
    },
  },
  {
    key: 'category.ai',
    label: 'AI 处理',
    actions: {
      'admin.ai.configure': '企业AI暂停与恢复',
      'admin.ai.policy': '调整AI费用限额与提醒',
      'admin.ai.default_enabled': '企业AI默认开启',
    },
  },
  {
    key: 'category.security',
    label: '敏感信息查看',
    actions: {
      'security.sensitive.reveal': '查看完整税号',
    },
  },
];

const labels = new Map(categories.flatMap((group) => Object.entries(group.actions)));

export function auditActionLabel(action: string) {
  return labels.get(action) ?? '管理操作';
}

export function allowedAction(action: string, manager: boolean, company: boolean) {
  if (/^(firm\.|member\.handover|industry_template\.pack\.)/.test(action))
    return manager && !company;
  if (/^(security\.|workflow\.|\w+_role\.|catalog\.|industry_template\.|review\.)/.test(action))
    return manager;
  return true;
}

const sources: Record<string, string> = {
  business: '出租车业务系统',
  oa: '泛微 OA',
  bank: '银行网银',
  invoice: '税务数字账户',
  workbook: '计提摊销底稿',
};
const processes: Record<string, string> = {
  expense_reimbursement: '费用报销',
  payment_approval: '付款审批',
  fee_variance: '费用差异处理',
  monthly_close: '月度结账',
};
const roles = {
  ...adminRoleLabels,
  accounting_operator: '核算经办',
  funds_operator: '资金经办',
  tax_operator: '税务经办',
  review_supervisor: '复核主管',
  independent_reviewer: '独立复核人',
  archive_manager: '档案管理',
  cashier: '出纳',
  treasury_approver: '资金审批人',
  voucher_maker: '凭证制单',
  voucher_reviewer: '凭证复核',
};
const modes = {
  internal: '企业人员提交',
  file: '文件导入',
  interface: '接口对接',
  mixed: '混合获取',
  single_operator: '单人办理',
  independent: '独立复核',
};
const statuses: Record<string, [string, string]> = {
  'fsc.caliber.created': ['未建立', '草稿'],
  'fsc.caliber.trialed': ['未记录', '已试算'],
  'fsc.caliber.confirmed': ['已试算', '已确认'],
  'fsc.caliber.activated': ['已确认', '生效中'],
  'fsc.caliber.retired': ['生效中', '历史停用'],
  'fsc.caliber.deactivated': ['生效中', '历史停用'],
};
function fields(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}
function display(value: unknown, names?: Record<string, string>) {
  if (value === null) return '未设置';
  if (typeof value !== 'string' && typeof value !== 'number') return '未记录';
  if (names) return Object.prototype.hasOwnProperty.call(names, value) ? names[value] : '待核实';
  return String(value) || '未设置';
}
function version(value: unknown) {
  return Number.isSafeInteger(value) ? '第 ' + value + ' 版' : '未记录';
}

export function describeAudit(row: AuditRow) {
  const data = fields(row.details);
  if (row.action === 'security.sensitive.reveal') return '经授权查看完整税号。记录不保存税号原文。';
  if (row.action === 'member.handover') {
    const count = (n: unknown) => (Number.isSafeInteger(n) ? String(n) : '待核实');
    return (
      '账套 ' +
      count(data.book_count) +
      ' · 服务计划 ' +
      count(data.plan_count) +
      ' · 事项 ' +
      count(data.case_count)
    );
  }
  if (row.action.startsWith('workflow.definition.')) {
    return (
      display(data.process_kind, processes) +
      ' · ' +
      version(data.version) +
      (data.rollback_from_version ? ' · 恢复自' + version(data.rollback_from_version) : '')
    );
  }
  if (row.action === 'admin.source.update') return display(data.source, sources);
  if (row.action.startsWith('fsc.caliber.'))
    return display(data.subject) + ' · ' + version(data.version);
  if (row.action.startsWith('admin.account.') && data.role) return display(data.role, roles);
  return row.target_name;
}

export function auditReason(row: AuditRow) {
  const data = fields(row.details);
  const reason = data.reason ?? data.note;
  return typeof reason === 'string' ? reason.trim() : '';
}

export function auditChanges(row: AuditRow) {
  const data = fields(row.details);
  const before = fields(data.before),
    after = fields(data.after);
  const changes: [string, string, string][] = [];
  function change(key: string, field: string, names?: Record<string, string>) {
    if (before[key] === after[key]) return;
    changes.push([
      field,
      data.before === null ? '未设置' : display(before[key], names),
      data.after === null ? '已移除' : display(after[key], names),
    ]);
  }
  if (row.action === 'admin.preset.create') {
    change('industry', '行业', {
      taxi: '出租车企业',
      property: '物业服务企业',
      media: '广告传媒企业',
      medical: '医疗机构',
      general: '通用企业',
      stop: '停用本月模板',
    });
    change('period', '适用期间');
  }
  if (row.action === 'company.department.create')
    changes.push(['部门', '未建立', display(data.name)]);
  if (row.action.startsWith('company.')) {
    change('name', '企业名称');
    change('status', '服务状态', companyStatusLabels);
    if (data.tax_id_action === 'replace' || data.tax_id_action === 'clear')
      changes.push([
        '税号',
        '原值隐藏',
        data.tax_id_action === 'replace' ? '已更换，原文隐藏' : '已清空',
      ]);
    else if (data.tax_id_supplied === true) changes.push(['税号', '未设置', '已填写，原文隐藏']);
  }
  if (row.action.endsWith('.member.grant') || row.action.endsWith('.member.revoke')) {
    change('role', '角色', roles);
    change('department_name', '部门');
  }
  if (row.action.startsWith('company.department.approver.')) change('department_name', '审批部门');
  if (row.action.includes('_role.')) {
    const role = display(data.role, roles);
    changes.push(
      row.action.endsWith('.grant') ? ['岗位', '未授权', role] : ['岗位', role, '已撤销'],
    );
  }
  if (row.action === 'admin.source.update' || row.action === 'admin.intake_mode.update') {
    change('mode', '获取方式', modes);
    change('frequency', '获取频率', { daily: '每日', monthly: '每月' });
    change('position', '负责岗位', { B: '核算会计', C: '税务会计', D: '出纳' });
    change('template', '模板', { ...connectorChannelLabels, workbook: '计提摊销标准底稿' });
    if (before.template_version !== after.template_version) {
      const templateVersion = (v: unknown) => (v === 0 ? '默认模板' : version(v));
      changes.push([
        '模板版本',
        templateVersion(before.template_version),
        templateVersion(after.template_version),
      ]);
    }
  }
  if (row.action === 'admin.ai.configure' || row.action === 'admin.ai.default_enabled') {
    const state = (v: unknown) => (v === true ? '开启' : v === false ? '暂停' : '未记录');
    changes.push([
      'AI 处理',
      row.action === 'admin.ai.default_enabled' ? '未配置' : state(data.before_enabled),
      state(data.enabled),
    ]);
  }
  if (row.action === 'admin.ai.policy' && typeof data.quota_enabled === 'boolean')
    changes.push([
      '每月限额',
      '未记录',
      data.quota_enabled ? display(data.monthly_limit) + ' 元' : '未启用',
    ]);
  if (row.action === 'review.policy.configure')
    changes.push(['复核方式', '未记录', display(data.mode, modes)]);
  if (row.action === 'firm.review_control.configure') {
    for (const [key, label] of [
      ['single_operator_disabled', '禁止单人办理'],
      ['management_review_separation', '管理与复核分离'],
    ]) {
      if (typeof data[key] === 'boolean') changes.push([label, '未记录', data[key] ? '是' : '否']);
    }
  }
  if (statuses[row.action]) changes.push(['规则状态', ...statuses[row.action]]);
  const previous = before.version ?? data.previous_version;
  const current = after.version ?? data.version ?? data.pack_version;
  if (Number.isSafeInteger(current) && previous !== current && !statuses[row.action])
    changes.push([
      '版本',
      data.before === null || (previous === undefined && row.action.endsWith('.create'))
        ? '未建立'
        : previous === 0
          ? '默认设置'
          : version(previous),
      version(current),
    ]);
  return changes;
}
