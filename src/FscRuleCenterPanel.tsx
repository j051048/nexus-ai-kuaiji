import { useEffect, useState } from 'react';
import { Building2, CheckCircle2, RotateCcw, ShieldCheck } from 'lucide-react';
import { api, errorMessage } from './api';
import { Spinner } from './AppPrimitives';
import {
  ALL_INDUSTRY_OPTIONS,
  readCompanyIndustryMap,
  resolveCompanyIndustry,
  saveCompanyIndustry,
  type FscIndustryKind,
} from './fsc-industry';
import {
  DEFAULT_TRIAGE_POLICY,
  readTriagePolicy,
  saveTriagePolicy,
  type FscTriagePolicy,
} from './fsc-triage';
import type { Session } from './types';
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
import './fsc-rule-center.css';

interface CompanyRow {
  id: string;
  name: string;
  status?: string;
}

interface FormalRuleRow {
  id: string;
  subject: string;
  version: number;
  status: string;
  period_from: string;
  period_to: string;
  authority_source: string;
  authority_ref: string;
  updated_at?: string;
}

export default function FscRuleCenterPanel({ session }: { session: Session }) {
  const [companies, setCompanies] = useState<CompanyRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [industryMap, setIndustryMap] = useState<Record<string, FscIndustryKind>>(() =>
    readCompanyIndustryMap(),
  );
  const [policy, setPolicy] = useState<FscTriagePolicy>(() => readTriagePolicy());
  const [savedNotice, setSavedNotice] = useState('');
  const [selectedCompanyId, setSelectedCompanyId] = useState('');
  const [formalRules, setFormalRules] = useState<FormalRuleRow[]>([]);
  const [formalLoading, setFormalLoading] = useState(false);
  const [formalError, setFormalError] = useState('');

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError('');
    void api<{ companies: CompanyRow[] }>('/companies', session, { signal: controller.signal })
      .then((res) => {
        if (!controller.signal.aborted) {
          const rows = res.companies ?? [];
          setCompanies(rows);
          setSelectedCompanyId((current) => current || rows[0]?.id || '');
        }
      })
      .catch((failure) => {
        if (!controller.signal.aborted) setError(errorMessage(failure));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [session]);

  useEffect(() => {
    if (!selectedCompanyId) {
      setFormalRules([]);
      return;
    }
    const controller = new AbortController();
    setFormalLoading(true);
    setFormalError('');
    void api<{ rules: FormalRuleRow[] }>(formalRuleEndpoint(selectedCompanyId), session, {
      signal: controller.signal,
    })
      .then((res) => {
        if (!controller.signal.aborted) setFormalRules(res.rules ?? []);
      })
      .catch((failure) => {
        if (!controller.signal.aborted) setFormalError(errorMessage(failure));
      })
      .finally(() => {
        if (!controller.signal.aborted) setFormalLoading(false);
      });
    return () => controller.abort();
  }, [selectedCompanyId, session]);

  function handleIndustryChange(companyId: string, kind: FscIndustryKind) {
    saveCompanyIndustry(companyId, kind);
    setIndustryMap((prev) => ({ ...prev, [companyId]: kind }));
    setSavedNotice(LOCAL_INDUSTRY_NOTICE);
  }

  function handleSavePolicy(next: FscTriagePolicy) {
    saveTriagePolicy(next);
    setPolicy(next);
    setSavedNotice(LOCAL_POLICY_NOTICE);
  }

  function handleResetPolicy() {
    saveTriagePolicy(DEFAULT_TRIAGE_POLICY);
    setPolicy(DEFAULT_TRIAGE_POLICY);
    setSavedNotice(LOCAL_POLICY_RESET_NOTICE);
  }

  return (
    <div className="fsc-rule-center">
      {savedNotice && (
        <p className="fsc-rule-notice" role="status">
          <CheckCircle2 size={15} aria-hidden="true" />
          <span>{savedNotice}</span>
        </p>
      )}
      {error && (
        <p className="form-error" role="alert">
          {error}
        </p>
      )}

      <p className="field-help" role="note">
        {LOCAL_PREFERENCE_DISCLAIMER}
      </p>

      <section className="fsc-rule-card" aria-label="子公司业态插件配置矩阵">
        <header className="fsc-rule-card-head">
          <Building2 size={18} aria-hidden="true" />
          <div>
            <h2>子公司业态展示偏好（个人本机，不改变正式口径）</h2>
            <p>
              为当前浏览器指定各子公司的展示业态；仅影响本机展示摘要，不修改正式科目、金额、复核路径或服务端口径规则，切换其他公司自动隐藏、绝不串台。
            </p>
          </div>
        </header>
        {loading ? (
          <div className="loading-block" role="status">
            <Spinner />
            正在读取集团子公司档案…
          </div>
        ) : companies.length === 0 ? (
          <p className="field-help">当前暂无已开通子公司，请先在“子公司档案”标签页新建或开通。</p>
        ) : (
          <div className="fsc-industry-table-wrap">
            <table className="fsc-industry-table">
              <thead>
                <tr>
                  <th>子公司名称</th>
                  <th>当前生效业态插件</th>
                  <th>专属核算摘要</th>
                </tr>
              </thead>
              <tbody>
                {companies.map((company) => {
                  const resolved = resolveCompanyIndustry(company.id, company.name, industryMap);
                  return (
                    <tr key={company.id}>
                      <td>
                        <strong>{company.name}</strong>
                      </td>
                      <td>
                        <select
                          aria-label={`${company.name} 业态选择`}
                          value={resolved.kind}
                          onChange={(event) =>
                            handleIndustryChange(company.id, event.target.value as FscIndustryKind)
                          }
                        >
                          {ALL_INDUSTRY_OPTIONS.map((opt) => (
                            <option key={opt.kind} value={opt.kind}>
                              {opt.label}
                            </option>
                          ))}
                        </select>
                      </td>
                      <td>
                        <span className="fsc-rule-summary-text">{resolved.summary}</span>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <section className="fsc-rule-card" aria-label="绿通合规包与高风险红线规则配置">
        <header className="fsc-rule-card-head">
          <ShieldCheck size={18} aria-hidden="true" />
          <div>
            <h2>绿通与红线展示偏好（仅个人本机，不构成正式规则）</h2>
            <p>
              以下阈值与开关仅影响当前浏览器中的待办分流展示，不修改正式科目、金额、复核路径、审批边界或服务端规则状态。正式规则须通过服务端版本化配置，经试算、差异预览、另一授权人确认并在有效期内启用。
            </p>
          </div>
        </header>

        <div className="fsc-policy-grid">
          <label className="fsc-policy-amount">
            <span>绿通合规包单笔最高金额（人民币元）</span>
            <input
              type="number"
              min={100}
              max={500000}
              step={100}
              value={policy.greenMaxYuan}
              onChange={(event) => {
                const n = Number(event.target.value);
                if (Number.isFinite(n) && n >= 100 && n <= 500000) {
                  handleSavePolicy({ ...policy, greenMaxYuan: Math.round(n) });
                }
              }}
            />
            <small>超过此金额的单据自动进入高风险拦截队列，禁止自动打包批审。</small>
          </label>

          <label className="fsc-policy-toggle">
            <input
              type="checkbox"
              checked={policy.blockNewCounterparty}
              onChange={(event) =>
                handleSavePolicy({ ...policy, blockNewCounterparty: event.target.checked })
              }
            />
            <span>
              <strong>首次出现的收款账号强制高风险需核对</strong>
              <small>核对合同公章与银行开户信息无误后，方可由人工复核放行。</small>
            </span>
          </label>

          <label className="fsc-policy-toggle">
            <input
              type="checkbox"
              checked={policy.blockCrossPeriod}
              onChange={(event) =>
                handleSavePolicy({ ...policy, blockCrossPeriod: event.target.checked })
              }
            />
            <span>
              <strong>跨期发票、无票白条与疑似重报强制拦截</strong>
              <small>命中跨期、缺票或重复发票号特征时自动标红提示具体原因。</small>
            </span>
          </label>

          <label className="fsc-policy-toggle">
            <input
              type="checkbox"
              checked={policy.requireOaRefHint}
              onChange={(event) =>
                handleSavePolicy({ ...policy, requireOaRefHint: event.target.checked })
              }
            />
            <span>
              <strong>审批环节醒目提示核对原办公审批单号</strong>
              <small>适配集团极简衔接模式：看清原办公系统签批结果后一键放行。</small>
            </span>
          </label>
        </div>

        <footer className="fsc-policy-foot">
          <span className="fsc-policy-safe-note">
            <ShieldCheck size={15} aria-hidden="true" />
            断网纯手工保底策略已常驻开启：即使云端接口离线，全站所有填单、制单、复核、对账与结账均可纯手工独立完成。
          </span>
          <button type="button" className="button secondary small" onClick={handleResetPolicy}>
            <RotateCcw size={14} aria-hidden="true" />
            恢复默认个人展示偏好
          </button>
        </footer>
      </section>

      <section className="fsc-rule-card" aria-label="正式口径规则服务端版本化">
        <header className="fsc-rule-card-head">
          <ShieldCheck size={18} aria-hidden="true" />
          <div>
            <h2>正式口径规则（服务端版本化，只读）</h2>
            <p>{FORMAL_RULE_STATEMENT}</p>
          </div>
        </header>
        {companies.length > 0 && (
          <label className="field">
            <span>查看公司的正式口径规则</span>
            <select
              aria-label="正式口径规则公司"
              value={selectedCompanyId}
              onChange={(event) => setSelectedCompanyId(event.target.value)}
            >
              {companies.map((company) => (
                <option key={company.id} value={company.id}>
                  {company.name}
                </option>
              ))}
            </select>
          </label>
        )}
        {formalLoading ? (
          <div className="loading-block" role="status">
            <Spinner />
            正在读取服务端版本化口径规则…
          </div>
        ) : formalError ? (
          <p className="form-error" role="alert">
            {formalError}
          </p>
        ) : formalRules.length === 0 ? (
          <p className="field-help">
            当前公司暂无服务端版本化口径规则；本地展示偏好无法新增、试算或启用正式规则。
          </p>
        ) : (
          <div className="fsc-industry-table-wrap">
            <table className="fsc-industry-table">
              <thead>
                <tr>
                  <th>事项</th>
                  <th>版本</th>
                  <th>状态</th>
                  <th>有效期</th>
                  <th>权威来源 / 来源引用</th>
                  <th>更新时间</th>
                </tr>
              </thead>
              <tbody>
                {formalRules.map((rule) => (
                  <tr key={rule.id}>
                    <td>{rule.subject}</td>
                    <td>{formalRuleVersionLabel(rule.version)}</td>
                    <td>{formalRuleStatusLabel(rule.status)}</td>
                    <td>
                      {rule.period_from} 至 {rule.period_to}
                    </td>
                    <td>
                      {rule.authority_source}
                      {rule.authority_ref ? ` / ${rule.authority_ref}` : ''}
                    </td>
                    <td>{rule.updated_at ?? '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
