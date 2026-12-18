/**
 * FSC 规则中心口径边界文案与只读格式化。
 *
 * 关键边界：本文件与 FscRuleCenterPanel 中的本地配置（业态展示、绿通阈值等）
 * 仅保存在当前浏览器 localStorage，属于个人展示偏好，不是正式口径规则，
 * 不能修改正式科目、金额、复核路径、审批边界或服务端规则状态。
 * 正式口径规则只能由服务端版本化接口创建、试算、差异预览、另一授权人确认并
 * 在有效期内启用；历史单据绑定保留旧版本。
 */

export const LOCAL_PREFERENCE_DISCLAIMER =
  '个人展示偏好仅保存在当前浏览器，仅影响本机展示，不修改正式科目、金额、复核路径、审批边界或服务端口径规则。';

export const FORMAL_RULE_STATEMENT =
  '正式口径规则由服务端版本化保存：草稿 → 试算 → 差异预览 → 另一授权人确认 → 有效期内启用；历史单据保留绑定旧版本，浏览器本地偏好不能新增或修改正式规则。';

export const LOCAL_INDUSTRY_NOTICE =
  '已保存为当前浏览器的个人展示偏好，仅影响本机业态展示；不修改正式科目、金额、复核路径或服务端口径规则。';

export const LOCAL_POLICY_NOTICE =
  '已保存为当前浏览器的个人展示偏好（仅本机展示）；不构成正式绿通、红线或复核口径，正式规则须由服务端版本化并经试算与另一授权人确认。';

export const LOCAL_POLICY_RESET_NOTICE =
  '已恢复当前浏览器的默认个人展示偏好；服务端正式口径规则保持不变。';

const FORMAL_RULE_STATUS_LABELS: Record<string, string> = {
  draft: '草稿',
  trialed: '已试算',
  confirmed: '已确认',
  active: '生效中',
  inactive: '历史停用',
};

export function formalRuleStatusLabel(status: string): string {
  return FORMAL_RULE_STATUS_LABELS[status] ?? status;
}

export function formalRuleVersionLabel(version: number): string {
  return `v${Number.isFinite(version) ? Math.max(1, Math.trunc(version)) : 1}`;
}

export function formalRuleEndpoint(companyId: string): string {
  return `/fsc/caliber/rules?company_id=${encodeURIComponent(companyId)}`;
}
