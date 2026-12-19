export const FORMAL_RULE_STATEMENT =
  '规则经试算、核对差异和另一名授权人确认后，方可在有效期内启用。历史单据保留原版本。此页只读。';

interface ScopedRule {
  id: string;
  company_id: string;
  firm_id: string;
  version: number;
}

export function checkCompanyRules<T extends ScopedRule>(
  firmId: string | null,
  companyId: string,
  data: { company_id: string; count: number; rules: T[] },
): T[] {
  if (
    !firmId ||
    !companyId ||
    data.company_id !== companyId ||
    !Array.isArray(data.rules) ||
    data.count !== data.rules.length ||
    data.rules.some(
      (row) =>
        !row.id ||
        row.company_id !== companyId ||
        row.firm_id !== firmId ||
        !Number.isSafeInteger(row.version) ||
        row.version < 1,
    )
  ) {
    throw new Error('核算规则与当前单位不一致，请刷新后再试。');
  }
  return data.rules;
}

const FORMAL_RULE_STATUS_LABELS: Record<string, string> = {
  draft: '草稿',
  trialed: '已试算',
  confirmed: '已确认',
  active: '生效中',
  inactive: '历史停用',
};

export function formalRuleStatusLabel(status: string): string {
  return FORMAL_RULE_STATUS_LABELS[status] ?? '待核实';
}

export function formalRuleVersionLabel(version: number): string {
  return Number.isSafeInteger(version) && version > 0 ? 'v' + version : '—';
}

export function formalRuleEndpoint(companyId: string): string {
  return `/fsc/caliber/rules?company_id=${encodeURIComponent(companyId)}`;
}
