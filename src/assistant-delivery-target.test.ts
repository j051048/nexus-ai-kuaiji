import { describe, expect, it } from 'vitest';
import { assistantCompanyTarget, assistantDeliveryTarget } from './assistant-delivery-target';

const target = {
  schema: 'assistant-month-close-v1',
  company_id: 'a',
  book_id: 'b',
  period: '2026-10',
  inputs_fingerprint: 'a'.repeat(64),
};
const evidence = {
  id: 'book:b',
  kind: 'book',
  label: '本月核对',
  detail: '',
  book_id: 'b',
  delivery_target: target,
};
describe('交付诊断只导航到授权账套当前月结，不执行业务动作', () => {
  it('接受服务器冻结的账套、企业、月份与指纹', () => {
    expect(assistantDeliveryTarget(evidence)).toEqual(target);
  });
  it.each([
    { book_id: 'other' },
    { period: '2026-13' },
    { company_id: '' },
    { inputs_fingerprint: 'unknown' },
    { schema: 'other' },
    { href: 'https://evil.test' },
  ])('拒绝伪造/畸形目标 %o', (change) => {
    expect(
      assistantDeliveryTarget({ ...evidence, delivery_target: { ...target, ...change } }),
    ).toBeNull();
  });
  it('普通原件引用不推导月结入口', () => {
    expect(assistantDeliveryTarget({ ...evidence, kind: 'attachment' })).toBeNull();
    expect(assistantDeliveryTarget({ ...evidence, delivery_target: undefined })).toBeNull();
  });
});

describe('智能财税助手缺账期快捷入口独立传递企业与目标月份', () => {
  const missingEvidence = {
    id: 'quick:company:comp-a:2026-11',
    kind: 'company_missing',
    label: '去处理：澄光精密（缺 2026-11 账套）',
    detail: '切换到 澄光精密 核对建账与报数进度',
    company_id: 'comp-a',
    period: '2026-11',
  };

  it('有开通权限时直达对应企业的目标月份开账准备', () => {
    expect(assistantCompanyTarget(missingEvidence, true)).toEqual({
      view: 'onboarding',
      companyId: 'comp-a',
      period: '2026-11',
      matchPeriodOnly: true,
    });
  });

  it('无开通权限时留在会计工作台且仅按目标月份匹配，不误切十月旧账套', () => {
    expect(assistantCompanyTarget(missingEvidence, false)).toEqual({
      view: 'accounting',
      companyId: 'comp-a',
      period: '2026-11',
      matchPeriodOnly: true,
    });
  });

  it('拒绝非法月份格式与缺失企业编号', () => {
    expect(assistantCompanyTarget({ ...missingEvidence, period: '2026-13' }, true)).toEqual({
      view: 'onboarding',
      companyId: 'comp-a',
      period: undefined,
      matchPeriodOnly: true,
    });
    expect(assistantCompanyTarget({ ...missingEvidence, company_id: '' }, true)).toBeNull();
  });
});
