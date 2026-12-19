import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, describe, expect, it, vi } from 'vitest';
import FscRuleCenterPanel, { RuleList } from './FscRuleCenterPanel';
import { IndustryPanel } from './IndustryPanel';
import { readCompanyIndustry, saveCompanyIndustry, resolveCompanyIndustry } from './fsc-industry';
import {
  FORMAL_RULE_STATEMENT,
  formalRuleEndpoint,
  formalRuleStatusLabel,
  formalRuleVersionLabel,
  checkCompanyRules,
} from './fsc-rule-center';
import { DEFAULT_TRIAGE_POLICY, readTriagePolicy, saveTriagePolicy } from './fsc-triage';
import type { Session } from './types';

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function installLocalStorage() {
  const store = new Map<string, string>();
  const localStorage = {
    getItem: (key: string) => store.get(key) ?? null,
    setItem: (key: string, value: string) => {
      store.set(key, String(value));
    },
    removeItem: (key: string) => {
      store.delete(key);
    },
    clear: () => store.clear(),
  };
  vi.stubGlobal('window', { localStorage });
  return { store };
}

const identity = { mode: 'local', user_id: 'accountant', firm_id: 'group' } as const;
const otherUsers = [
  { ...identity, user_id: 'reviewer' },
  { ...identity, firm_id: 'another-group' },
  { ...identity, mode: 'supabase' as const },
];
describe('T33 核算规则和个人提示', () => {
  it('后台仅查各单位的行业档案和核算规则，不再提供个人偏好或风险开关', () => {
    const html = renderToStaticMarkup(
      createElement(FscRuleCenterPanel, { session: identity as Session }),
    );
    expect(html).toContain('适用单位');
    expect(html).toContain('核算规则版本');
    expect(html).toContain('只读');
    expect(FORMAL_RULE_STATEMENT).toContain('另一名授权人');
    expect(FORMAL_RULE_STATEMENT).toContain('历史单据');
    expect(html).not.toMatch(/个人展示偏好|绿通|强制拦截|恢复默认|checkbox/);
  });

  it('服务端规则的中心、单位和记录数必须对应，禁止混入其他单位的数据', () => {
    const row = { id: 'r', company_id: 'A', firm_id: 'group', version: 1 };
    const result = { company_id: 'A', count: 1, rules: [row] };
    expect(checkCompanyRules(identity.firm_id, 'A', result)).toEqual([row]);
    expect(() => checkCompanyRules(identity.firm_id, 'B', result)).toThrow();
    expect(() => checkCompanyRules('group', 'A', { ...result, count: 0 })).toThrow();
    expect(() =>
      checkCompanyRules('group', 'A', { ...result, rules: [{ ...row, company_id: 'B' }] }),
    ).toThrow();
    expect(() =>
      checkCompanyRules('group', 'A', { ...result, rules: [{ ...row, firm_id: 'elsewhere' }] }),
    ).toThrow();
  });

  it('同浏览器换人、换中心、换环境和切换单位时，行业提示与小额筛选只读自己的偏好', () => {
    const { store } = installLocalStorage();
    const fetchSpy = vi.fn();
    vi.stubGlobal('fetch', fetchSpy);
    const own = { ...identity, token: 'secret', scope_key: 'temporary' };
    const prefs = { smallAmountYuan: 1800 };
    expect(saveTriagePolicy(own, prefs)).toBe(true);
    expect(saveCompanyIndustry(own, 'a', 'property')).toBe(true);
    expect(readTriagePolicy(identity)).toEqual(prefs);
    expect(readCompanyIndustry(identity, 'a')).toBe('property');
    expect(readCompanyIndustry(identity, 'b')).toBeNull();
    for (const other of otherUsers) {
      expect(readTriagePolicy(other)).toEqual(DEFAULT_TRIAGE_POLICY);
      expect(readCompanyIndustry(other, 'a')).toBeNull();
    }
    expect(saveCompanyIndustry(own, 'a', null)).toBe(true);
    expect(readCompanyIndustry(own, 'a')).toBeNull();
    expect(fetchSpy).not.toHaveBeenCalled();
    expect([...store.keys()].join(' ')).not.toMatch(/secret|temporary/);
  });

  it('旧全局偏好不归属任何人，不接管、不迁移，不写入未识别身份的偏好', () => {
    const { store } = installLocalStorage();
    store.set(
      'hengzhang:fsc:triage-policy:v1',
      JSON.stringify({ greenMaxYuan: 500000, blockCrossPeriod: false }),
    );
    store.set('hengzhang:fsc:company-industry-map:v1', JSON.stringify({ a: 'taxi' }));
    expect(readTriagePolicy(identity)).toEqual(DEFAULT_TRIAGE_POLICY);
    expect(resolveCompanyIndustry('a', '物业公司').kind).toBe('property');
    const noFirm = { ...identity, firm_id: null };
    expect(saveTriagePolicy(noFirm, { smallAmountYuan: 1000 })).toBe(false);
    expect(saveCompanyIndustry(noFirm, 'a', 'taxi')).toBe(false);
    expect(store.size).toBe(2);
  });

  it('金额偏好不能扩大快速勾选范围，越界值和存储异常不能假报保存成功', () => {
    installLocalStorage();
    expect(saveTriagePolicy(identity, { smallAmountYuan: 500000 })).toBe(false);
    vi.stubGlobal('window', {
      get localStorage() {
        throw new Error('denied');
      },
    });
    expect(saveTriagePolicy(identity, { smallAmountYuan: 1000 })).toBe(false);
    expect(saveCompanyIndustry(identity, 'a', 'taxi')).toBe(false);
    expect(readTriagePolicy(identity)).toEqual(DEFAULT_TRIAGE_POLICY);
    expect(readCompanyIndustry(identity, 'a')).toBeNull();
  });
  it('核算模板在规则清单中不直接展示配置原文和管理员说明', () => {
    const html = renderToStaticMarkup(
      createElement(RuleList, {
        rules: [
          {
            id: 'r',
            company_id: 'A',
            firm_id: 'group',
            version: 2,
            status: 'draft',
            subject: '行业核算模板',
            period_from: '2026-10',
            period_to: '2026-12',
            authority_source: '付款清单',
            authority_ref: JSON.stringify({
              industry: 'taxi',
              reason: '内部调整说明',
              settings: {},
            }),
            created_at: '2026-10-01',
            preparer_role: '核算会计',
            reviewer_role: '财务主管',
            approval_boundary: '单笔须独立复核',
          },
        ],
      }),
    );
    expect(html).toContain('出租车企业');
    expect(html).not.toMatch(/内部调整说明|settings/);
  });
  it('正式规则同时写明制单、复核和审批范围，不能把草稿当作生效规则', () => {
    const html = renderToStaticMarkup(
      createElement(RuleList, {
        rules: [
          {
            id: 'r',
            company_id: 'A',
            firm_id: 'group',
            version: 2,
            status: 'draft',
            subject: '付款核对',
            period_from: '2026-10',
            period_to: '2026-12',
            authority_source: '付款清单',
            authority_ref: 'A',
            created_at: '2026-10-01',
            preparer_role: '核算会计',
            reviewer_role: '财务主管',
            approval_boundary: '单笔须独立复核',
          },
        ],
      }),
    );
    for (const term of ['核算会计', '财务主管', '单笔须独立复核', '付款清单', '草稿', 'v2'])
      expect(html).toContain(term);
    expect(html).not.toMatch(/生效中|<button/);
  });

  it('账套工作区只显示按人和单位保存的行业提示，不在行业卡上冒充正式配置', () => {
    installLocalStorage();
    saveCompanyIndustry(identity, 'a', 'taxi');
    const html = renderToStaticMarkup(
      createElement(IndustryPanel, {
        session: identity as Session,
        companyId: 'a',
        companyName: '合成物业公司',
      }),
    );
    expect(html).toContain('仅供参考');
    expect(html).toContain('单车承包费');
    expect(html).not.toMatch(/业态插件|专属核算插件/);
  });

  it('正式规则只读展示使用服务端版本化接口与状态文案', () => {
    expect(formalRuleEndpoint('company / 合成')).toBe(
      '/fsc/caliber/rules?company_id=company%20%2F%20%E5%90%88%E6%88%90',
    );
    expect(formalRuleVersionLabel(2)).toBe('v2');
    expect(formalRuleStatusLabel('draft')).toBe('草稿');
    expect(formalRuleStatusLabel('trialed')).toBe('已试算');
    expect(formalRuleStatusLabel('confirmed')).toBe('已确认');
    expect(formalRuleStatusLabel('active')).toBe('生效中');
    expect(formalRuleStatusLabel('inactive')).toBe('历史停用');
  });
});
