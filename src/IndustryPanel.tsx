import { useState } from 'react';
import type { Session } from './types';
import { Building2, CheckCircle2 } from 'lucide-react';
import {
  resolveCompanyIndustry,
  ALL_INDUSTRY_OPTIONS,
  readCompanyIndustry,
  saveCompanyIndustry,
  type FscIndustryKind,
} from './fsc-industry';
import './industry-panel.css';

type IndustryProps = {
  companyId?: string | null;
  companyName?: string | null;
  period?: string;
  session?: Session;
};
export function IndustryPanel(props: IndustryProps) {
  return (
    <IndustryGuide key={JSON.stringify([props.session?.scope_key, props.companyId])} {...props} />
  );
}

function IndustryGuide({ companyId, companyName, period, session }: IndustryProps) {
  const [kind, setKind] = useState(() =>
    session && companyId ? readCompanyIndustry(session, companyId) : null,
  );
  const [notice, setNotice] = useState('');
  const profile = resolveCompanyIndustry(
    companyId,
    companyName,
    companyId && kind ? { [companyId]: kind } : {},
  );
  const picker =
    session?.firm_id && companyId ? (
      <details className="voucher-extra">
        <summary>个人行业提示</summary>
        <label className="field">
          <span>参考行业</span>
          <select
            value={kind ?? ''}
            onChange={(event) => {
              const chosen = event.target.value as FscIndustryKind | '';
              if (saveCompanyIndustry(session, companyId, chosen || null)) {
                setKind(chosen || null);
                setNotice('个人行业提示已保存。');
              } else setNotice('未能保存，请检查浏览器存储权限。');
            }}
          >
            <option value="">按单位名称提示</option>
            {ALL_INDUSTRY_OPTIONS.map((option) => (
              <option key={option.kind} value={option.kind}>
                {option.label}
              </option>
            ))}
          </select>
        </label>
        <span className="field-help">
          仅影响本机本人在该单位看到的参考内容，不修改行业档案和核算规则。
        </span>
        {notice && <p role="status">{notice}</p>}
      </details>
    ) : null;
  if (profile.kind === 'general' && !kind) return picker;

  return (
    <>
      {picker}
      <section
        className="fsc-industry-panel"
        aria-label={`${profile.label}核算参考`}
        data-industry={profile.kind}
      >
        <div className="fsc-industry-head">
          <div className="fsc-industry-title">
            <span className="fsc-industry-icon">
              <Building2 size={16} aria-hidden="true" />
            </span>
            <div>
              <strong>
                {companyName || '当前子公司'} · {profile.label}核算参考
              </strong>
              <p>{profile.summary}</p>
            </div>
          </div>
          <span className="fsc-industry-badge">
            {kind ? '个人选择' : '按名称提示'} · 仅供参考
            {period ? ` · ${period}` : ''}
          </span>
        </div>
        <div className="fsc-industry-grid">
          <div>
            <h3>核算要点</h3>
            <ul>
              {profile.accountingFocus.map((item) => (
                <li key={item}>
                  <CheckCircle2 size={13} aria-hidden="true" />
                  <span>{item}</span>
                </li>
              ))}
            </ul>
          </div>
          <div>
            <h3>涉税及月末提醒</h3>
            <ul>
              {profile.taxReminders.map((item) => (
                <li key={item}>
                  <CheckCircle2 size={13} aria-hidden="true" />
                  <span>{item}</span>
                </li>
              ))}
            </ul>
            <div className="fsc-industry-kpis">
              <span>重点经营指标：</span>
              {profile.kpiHints.map((kpi) => (
                <b key={kpi}>{kpi}</b>
              ))}
            </div>
          </div>
        </div>
      </section>
    </>
  );
}
