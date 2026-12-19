import { useEffect, useState } from 'react';
import { api, errorMessage } from './api';
import { Spinner } from './AppPrimitives';
import type { Session } from './types';
import {
  FORMAL_RULE_STATEMENT,
  formalRuleEndpoint,
  formalRuleStatusLabel,
  formalRuleVersionLabel,
  checkCompanyRules,
} from './fsc-rule-center';
import './fsc-rule-center.css';

interface Profile {
  company_id: string;
  company_name: string;
  industry: string | null;
  status: 'confirmed' | 'draft' | 'missing';
  version: number | null;
}

interface FormalRuleRow {
  id: string;
  company_id: string;
  firm_id: string;
  subject: string;
  version: number;
  status: string;
  period_from: string;
  period_to: string;
  authority_source: string;
  authority_ref: string;
  created_at: string;
  preparer_role: string;
  reviewer_role: string;
  approval_boundary: string;
}

export default function FscRuleCenterPanel({
  session,
  onNavigate,
}: {
  session: Session;
  onNavigate?: (path: string) => void;
}) {
  return (
    <RulesByCompany
      key={JSON.stringify([session.firm_id, session.user_id, session.scope_key])}
      session={session}
      onNavigate={onNavigate}
    />
  );
}

function RulesByCompany({
  session,
  onNavigate,
}: {
  session: Session;
  onNavigate?: (path: string) => void;
}) {
  const [profiles, setProfiles] = useState<Profile[] | null>(null);
  const [error, setError] = useState('');
  const [company, setCompany] = useState('');
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    void api<{ items: Profile[]; total: number }>('/fsc/profiles/matrix', session, {
      signal: controller.signal,
      force: true,
    })
      .then((data) => {
        if (controller.signal.aborted) return;
        if (
          !Array.isArray(data.items) ||
          data.items.length !== data.total ||
          data.items.some((row) => !row.company_id || !row.company_name)
        )
          throw new Error('无法核实适用单位，请刷新。');
        setProfiles(data.items);
        setCompany((current) =>
          data.items.some((row) => row.company_id === current)
            ? current
            : (data.items[0]?.company_id ?? ''),
        );
      })
      .catch((cause) => {
        if (!controller.signal.aborted) setError(errorMessage(cause));
      });
    return () => controller.abort();
  }, [session, revision]);

  const selected = profiles?.find((item) => item.company_id === company);
  return (
    <>
      <section className="fsc-rule-card" aria-label="核算规则版本">
        <header className="fsc-rule-card-head">
          <div>
            <h2>核算规则版本</h2>
            <p>{FORMAL_RULE_STATEMENT}</p>
          </div>
          <button
            type="button"
            className="button secondary small"
            disabled={!profiles && !error}
            onClick={() => {
              setError('');
              setProfiles(null);
              setRevision((value) => value + 1);
            }}
          >
            刷新规则
          </button>
        </header>
        <div className="fsc-rule-scope">
          <label className="field">
            <span>适用单位</span>
            <select
              value={company}
              disabled={!profiles?.length}
              onChange={(event) => setCompany(event.target.value)}
            >
              {profiles?.map((row) => (
                <option key={row.company_id} value={row.company_id}>
                  {row.company_name}
                </option>
              ))}
            </select>
          </label>
          {selected && (
            <div>
              <strong>已确认行业</strong>
              <p>{selected.industry || '暂无已确认档案'}</p>
              {selected.status === 'confirmed' && selected.version && (
                <small>行业档案 {formalRuleVersionLabel(selected.version)}</small>
              )}
              {selected.status === 'draft' && <small>新档案待确认，未应用到核算。</small>}
            </div>
          )}
        </div>
        {error ? (
          <p role="alert" className="form-error">
            {error}
          </p>
        ) : !profiles ? (
          <p role="status" className="loading-block">
            <Spinner />
            正在读取单位档案…
          </p>
        ) : selected ? (
          <RuleTable key={company} company={company} session={session} />
        ) : (
          <p className="field-help">当前没有可查看的单位。</p>
        )}
      </section>
      {selected && onNavigate && (
        <section className="admin-shortcuts" aria-label="当前单位业务设置">
          {Object.entries({
            templates: '核算模板与审批',
            sources: '数据来源与导入模板',
            workflow: '审批流程',
            books: '账套与岗位',
            audit: '操作记录',
          }).map(([tab, label]) => (
            <button
              type="button"
              key={tab}
              onClick={() =>
                onNavigate('/admin/organizations/' + encodeURIComponent(company) + '?tab=' + tab)
              }
            >
              {label}
            </button>
          ))}
        </section>
      )}
    </>
  );
}

function RuleTable({ company, session }: { company: string; session: Session }) {
  const [rules, setRules] = useState<FormalRuleRow[] | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    void api<{ company_id: string; count: number; rules: FormalRuleRow[] }>(
      formalRuleEndpoint(company),
      session,
      { signal: controller.signal, force: true },
    )
      .then((data) => {
        if (!controller.signal.aborted) setRules(checkCompanyRules(session.firm_id, company, data));
      })
      .catch((cause) => {
        if (!controller.signal.aborted) setError(errorMessage(cause));
      });
    return () => controller.abort();
  }, [company, session]);

  if (error)
    return (
      <p role="alert" className="form-error">
        {error}
      </p>
    );
  if (!rules)
    return (
      <p role="status" className="loading-block">
        <Spinner />
        正在读取核算规则…
      </p>
    );
  return <RuleList rules={rules} />;
}

function sourceLabel(rule: FormalRuleRow) {
  if (rule.subject !== '行业核算模板') return rule.authority_ref;
  try {
    const { industry } = JSON.parse(rule.authority_ref) as { industry: string };
    const names: Record<string, string> = {
      taxi: '出租车企业',
      property: '物业服务企业',
      media: '广告传媒企业',
      medical: '医疗机构',
      general: '通用企业',
      stop: '停用本月模板',
    };
    if (Object.prototype.hasOwnProperty.call(names, industry)) return names[industry];
  } catch {
    /* Older free-form references must not expose raw configuration. */
  }
  return '请在单位核算模板中核对';
}

export function RuleList({ rules }: { rules: FormalRuleRow[] }) {
  if (!rules.length) return <p className="field-help">当前单位暂无核算规则。</p>;
  return (
    <div className="fsc-industry-table-wrap" role="region" aria-label="核算规则清单" tabIndex={0}>
      <table className="fsc-industry-table">
        <thead>
          <tr>
            <th>事项与审批范围</th>
            <th>版本</th>
            <th>状态</th>
            <th>有效期</th>
            <th>依据及出处</th>
            <th>建立日期</th>
          </tr>
        </thead>
        <tbody>
          {rules.map((rule) => (
            <tr key={rule.id}>
              <td data-label="事项与审批范围">
                <details>
                  <summary>{rule.subject}</summary>
                  <p>制单岗位　{rule.preparer_role || '待核实'}</p>
                  <p>复核岗位　{rule.reviewer_role || '待核实'}</p>
                  <p>审批范围　{rule.approval_boundary || '待核实'}</p>
                </details>
              </td>
              <td data-label="版本">{formalRuleVersionLabel(rule.version)}</td>
              <td data-label="状态">{formalRuleStatusLabel(rule.status)}</td>
              <td data-label="有效期">
                {rule.period_from} 至 {rule.period_to}
              </td>
              <td data-label="依据及出处">
                {rule.authority_source}
                {rule.authority_ref ? ` / ${sourceLabel(rule)}` : ''}
              </td>
              <td data-label="建立日期">{rule.created_at?.slice(0, 10) ?? '—'}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
