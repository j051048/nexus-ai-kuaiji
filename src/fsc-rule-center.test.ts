import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, describe, expect, it, vi } from 'vitest';
import FscRuleCenterPanel from './FscRuleCenterPanel';
import { readCompanyIndustryMap, saveCompanyIndustry } from './fsc-industry';
import {
  FORMAL_RULE_STATEMENT,
  LOCAL_INDUSTRY_NOTICE,
  LOCAL_POLICY_NOTICE,
  LOCAL_POLICY_RESET_NOTICE,
  LOCAL_PREFERENCE_DISCLAIMER,
  formalRuleEndpoint,
  formalRuleStatusLabel,
  formalRuleVersionLabel,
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

describe('V2-P0-01：规则中心本地偏好边界与服务端正式口径版本化', () => {
  it('页面明确区分个人展示偏好与正式口径规则，不再宣称本地修改即刻改变正式处理', () => {
    const html = renderToStaticMarkup(
      createElement(FscRuleCenterPanel, { session: {} as unknown as Session }),
    );
    expect(html).toContain('个人展示偏好');
    expect(html).toContain('不修改正式科目、金额、复核路径');
    expect(html).toContain('正式口径规则（服务端版本化，只读）');
    expect(html).toContain('本地展示偏好无法新增、试算或启用正式规则');
    expect(html).toContain('恢复默认个人展示偏好');
    expect(html).not.toContain('打开对应公司账套时自动加载');
    expect(html).not.toContain('供主管一键批量放行');
    expect(html).not.toContain('恢复默认规则');
  });

  it('本地业态与绿通保存只写浏览器 localStorage，不调用服务端正式规则接口', () => {
    const { store } = installLocalStorage();
    const fetchSpy = vi.fn();
    vi.stubGlobal('fetch', fetchSpy);

    const nextPolicy = {
      ...DEFAULT_TRIAGE_POLICY,
      greenMaxYuan: 8888,
      blockCrossPeriod: false,
    };
    saveTriagePolicy(nextPolicy);
    saveCompanyIndustry('company-syn-a', 'property');

    expect(fetchSpy).not.toHaveBeenCalled();
    expect(readTriagePolicy()).toEqual(nextPolicy);
    expect(readCompanyIndustryMap()).toEqual({ 'company-syn-a': 'property' });
    const storedKeys = Array.from(store.keys());
    expect(storedKeys.length).toBe(2);
    expect(storedKeys.every((key) => key && key.startsWith('hengzhang:fsc:'))).toBe(true);
    expect(Array.from(store.values()).join('\n')).not.toContain('caliber');

    expect(LOCAL_INDUSTRY_NOTICE).toContain('不修改正式科目、金额、复核路径');
    expect(LOCAL_POLICY_NOTICE).toContain('不构成正式绿通、红线或复核口径');
    expect(LOCAL_POLICY_RESET_NOTICE).toContain('服务端正式口径规则保持不变');
    expect(LOCAL_PREFERENCE_DISCLAIMER).toContain('仅影响本机展示');
    expect(FORMAL_RULE_STATEMENT).toContain('另一授权人确认');
    expect(FORMAL_RULE_STATEMENT).toContain('历史单据保留绑定旧版本');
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
