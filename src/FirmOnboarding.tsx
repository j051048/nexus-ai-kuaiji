import { useEffect, useRef, useState } from 'react';
import { ArrowRight, Copy, Plus, RefreshCw, ShieldCheck } from 'lucide-react';
import { api, ApiError, errorMessage } from './api';
import { CopyDifferences, type Difference } from './TemplateReuse';
import { Spinner } from './AppPrimitives';
import type { Session } from './types';
import './firm-onboarding.css';

type Company = { id: string; name: string; tax_id?: string; status: string };
type Step = {
  id: string;
  title: string;
  complete: boolean;
  required: boolean;
  detail: string;
};
type BookChoice = { id: string; name: string; purpose: 'formal' | 'rehearsal' };
type Preview = {
  company_id: string;
  period: string;
  ready: boolean;
  missing_steps: string[];
  blockers: string[];
  target_book_id: string | null;
  source_book_id: string | null;
  checklist: { steps: Step[]; ready: boolean; note: string };
  resources?: {
    journal_templates: number;
    can_copy: boolean;
    source_books: BookChoice[];
    target_books: BookChoice[];
    purpose_issue: string | null;
    differences: Difference[];
    preview_digest: string | null;
    service_plan: boolean;
    material_templates: number;
    bank_accounts: number;
    opening_balance_ready: boolean;
    target_ledger_ready: boolean;
  };
};
type Run = {
  id: string;
  company_id: string;
  period: string;
  status: 'draft' | 'ready' | 'blocked' | 'completed';
  steps: Preview;
};

type OnboardingProps = {
  session: Session;
  initialPeriod?: string;
  initialCompanyId?: string;
  onBack?: () => void;
  onOpenBook: (target: { bookId: string; companyId: string; period: string }) => void;
};

export function FirmOnboarding(props: OnboardingProps) {
  return (
    <OnboardingWorkspace
      key={`${props.session.scope_key}:${props.initialPeriod ?? ''}:${props.initialCompanyId ?? ''}`}
      {...props}
    />
  );
}

function OnboardingWorkspace({
  session,
  initialPeriod,
  initialCompanyId,
  onBack,
  onOpenBook,
}: OnboardingProps) {
  const [period, setPeriod] = useState(initialPeriod || new Date().toISOString().slice(0, 7));
  const [companies, setCompanies] = useState<Company[]>([]);
  const [target, setTarget] = useState(initialCompanyId || '');
  const [source, setSource] = useState('');
  const [sourceBook, setSourceBook] = useState('');
  const [targetBook, setTargetBook] = useState('');
  const resetBooks = () => {
    setSourceBook('');
    setTargetBook('');
  };
  const [preview, setPreview] = useState<Preview | null>(null);
  const [run, setRun] = useState<Run | null>(null);
  const [newName, setNewName] = useState('');
  const [newTaxId, setNewTaxId] = useState('');
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [copyNotice, setCopyNotice] = useState('');
  const [revision, setRevision] = useState(0);
  const [loading, setLoading] = useState(true);
  const active = useRef(true);
  const listEpoch = useRef(0);
  const previewEpoch = useRef(0);
  const mutationEpoch = useRef(0);
  const command = useRef(false);
  const selection = JSON.stringify([target, source, period, sourceBook, targetBook]);
  const selectionRef = useRef(selection);
  selectionRef.current = selection;

  useEffect(() => {
    active.current = true;
    const invalidate = (event: Event) => {
      if ((event as CustomEvent<string>).detail !== session.scope_key) return;
      mutationEpoch.current += 1;
      fail(new Error('当前授权可能已更新，已清除页面数据。请重新读取。'));
    };
    window.addEventListener('accounting:forbidden', invalidate);
    return () => {
      active.current = false;
      listEpoch.current += 1;
      previewEpoch.current += 1;
      mutationEpoch.current += 1;
      window.removeEventListener('accounting:forbidden', invalidate);
    };
  }, [session.scope_key]);

  function fail(failure: unknown) {
    // A permission failure must not leave another in-flight read able to restore old data.
    listEpoch.current += 1;
    previewEpoch.current += 1;
    setCompanies([]);
    setTarget('');
    setSource('');
    resetBooks();
    setPreview(null);
    setRun(null);
    setLoading(false);
    setBusy('');
    setCopyNotice('');
    setError(errorMessage(failure));
  }

  useEffect(() => {
    const controller = new AbortController();
    const stamp = ++listEpoch.current;
    const current = () =>
      active.current && !controller.signal.aborted && stamp === listEpoch.current;
    setError('');
    setLoading(true);
    setBusy('');
    setCompanies([]);
    setPreview(null);
    setRun(null);
    void api<{ companies: Company[] }>('/companies', session, {
      signal: controller.signal,
    })
      .then((value) => {
        if (!current()) return;
        setCompanies(value.companies);
        setTarget((selected) =>
          value.companies.some((company) => company.id === selected)
            ? selected
            : value.companies[0]?.id || '',
        );
        setSource((selected) =>
          value.companies.some((company) => company.id === selected) ? selected : '',
        );
      })
      .catch((failure) => {
        if (current() || (active.current && failure instanceof ApiError && failure.status === 403))
          fail(failure);
      })
      .finally(() => {
        if (current()) setLoading(false);
      });
    return () => controller.abort();
  }, [session, revision]);

  useEffect(() => {
    if (!target || !companies.some((company) => company.id === target)) {
      setPreview(null);
      setRun(null);
      return;
    }
    const controller = new AbortController();
    const stamp = ++previewEpoch.current;
    const current = () =>
      active.current &&
      !controller.signal.aborted &&
      stamp === previewEpoch.current &&
      selection === selectionRef.current;
    setCopyNotice('');
    setBusy('preview');
    setError('');
    setPreview(null);
    setRun(null);
    void api<Preview>(
      '/firm/onboarding/preview?' +
        new URLSearchParams({
          company_id: target,
          period,
          source_company_id: source && source !== target ? source : '',
          source_book_id: sourceBook,
          target_book_id: targetBook,
        }),
      session,
      { signal: controller.signal },
    )
      .then((value) => {
        if (current()) setPreview(value);
      })
      .catch((failure) => {
        if (current() || (active.current && failure instanceof ApiError && failure.status === 403))
          fail(failure);
      })
      .finally(() => {
        if (current()) setBusy('');
      });
    return () => controller.abort();
  }, [session, target, source, period, revision, companies, selection, sourceBook, targetBook]);

  async function mutate(name: string, action: (current: () => boolean) => Promise<void>) {
    if (command.current || loading || busy) return;
    command.current = true;
    const stamp = ++mutationEpoch.current;
    const started = selection;
    const current = () =>
      active.current && stamp === mutationEpoch.current && started === selectionRef.current;
    setBusy(name);
    setError('');
    try {
      await action(current);
    } catch (failure) {
      if (current() || (active.current && failure instanceof ApiError && failure.status === 403))
        fail(failure);
    } finally {
      command.current = false;
      if (active.current && stamp === mutationEpoch.current) setBusy('');
    }
  }

  async function createCompany() {
    if (!newName.trim()) return;
    await mutate('create', async (current) => {
      const value = await api<Company>('/companies', session, {
        method: 'POST',
        body: { name: newName.trim(), tax_id: newTaxId.trim() },
      });
      if (!current()) return;
      setNewName('');
      setNewTaxId('');
      setRevision((current) => current + 1);
      resetBooks();
      setTarget(value.id);
    });
  }

  async function startRun() {
    if (!target || !preview) return;
    await mutate('start', async (current) => {
      const value = await api<Run>('/firm/onboarding/runs', session, {
        method: 'POST',
        body: {
          company_id: target,
          period,
          source_company_id: source && source !== target ? source : '',
          source_book_id: sourceBook,
          target_book_id: targetBook,
          reason: '客户标准化开通',
        },
      });
      if (!current()) return;
      setRun(value);
      setPreview(value.steps);
    });
  }

  async function refreshRun() {
    if (!run) return;
    await mutate('refresh', async (current) => {
      const value = await api<Run>(
        `/firm/onboarding/runs/${encodeURIComponent(run.id)}/refresh`,
        session,
        {
          method: 'POST',
        },
      );
      if (!current()) return;
      setRun(value);
      setPreview(value.steps);
    });
  }

  async function copyTemplates() {
    const digest = preview?.resources?.preview_digest;
    if (
      !source ||
      !target ||
      source === target ||
      !digest ||
      !preview.resources?.can_copy ||
      copyNotice
    )
      return;
    await mutate('copy', async (current) => {
      const value = await api<{
        copied: number;
        skipped: number;
        service_plan: boolean;
        material_templates: number;
        material_templates_skipped: number;
        bank_accounts: number;
        bank_accounts_skipped: number;
      }>('/firm/onboarding/copy-templates', session, {
        method: 'POST',
        body: {
          source_company_id: source,
          target_company_id: target,
          period,
          source_book_id: sourceBook,
          target_book_id: targetBook,
          preview_digest: digest,
          reason: '标准化开通仅复制停用候选',
        },
      });
      if (!current()) return;
      setCopyNotice(
        '新增 ' +
          value.copied +
          ' 个停用候选，跳过 ' +
          value.skipped +
          ' 个相同规则。请交另一名复核人，在目标账套的「制单科目与模板」审核启用。',
      );
    });
  }

  const selected = companies.find((company) => company.id === target);
  const steps = preview?.checklist.steps ?? [];
  const required = steps.filter((step) => step.required);
  const completed = required.filter((step) => step.complete).length;
  return (
    <main className="firm-onboarding">
      <header className="onboarding-hero">
        <div>
          {onBack && (
            <button type="button" className="text-button" onClick={onBack}>
              ← 返回上一页
            </button>
          )}
          <p className="eyebrow">新客户标准化开通</p>
          <h1>客户标准化开通</h1>
          <p>从企业资料到账套、权限、模板与首月流程，一次确认清楚。</p>
        </div>
        <label>
          开通月份
          <input
            type="month"
            value={period}
            disabled={!!busy || loading}
            onChange={(event) => {
              setPreview(null);
              setRun(null);
              resetBooks();
              setPeriod(event.target.value);
            }}
          />
        </label>
      </header>
      <details className="pilot-roster">
        <summary>查看五岗试点安排</summary>
        <dl>
          <div>
            <dt>日常</dt>
            <dd>D 出纳核对流水，B 核算处理异常，E 独立复核。</dd>
          </div>
          <div>
            <dt>月初</dt>
            <dd>B 核对上期余额，C 税务核对发票和底稿。</dd>
          </div>
          <div>
            <dt>关账</dt>
            <dd>E 签认并授权，A 交接凭证、核对回执并归档。</dd>
          </div>
          <div>
            <dt>盘点</dt>
            <dd>B 核实差异，E 复核调整，A 留存盘点依据。</dd>
          </div>
        </dl>
        <p>复核岗请假且组内无人符合条件时，另需独立复核人。未完成限期授权前暂停相关交接。</p>
        <p>
          出租车公司先对照两期。物业和广告公司按签认范围分别试用，医院须单独核准隐私和业务范围。
        </p>
      </details>
      {error && (
        <p className="form-error" role="alert">
          {error}
          <button
            className="text-button"
            type="button"
            disabled={!!busy || loading}
            onClick={() => setRevision((value) => value + 1)}
          >
            重新读取客户
          </button>
        </p>
      )}
      <div className="onboarding-layout">
        <aside className="onboarding-controls">
          <section>
            <h2>选择目标客户</h2>
            <label>
              目标企业
              <select
                value={target}
                disabled={!!busy || loading}
                onChange={(event) => {
                  setPreview(null);
                  setRun(null);
                  if (event.target.value === source) setSource('');
                  resetBooks();
                  setTarget(event.target.value);
                }}
              >
                {companies.map((company) => (
                  <option key={company.id} value={company.id}>
                    {company.name}
                  </option>
                ))}
              </select>
            </label>
            <label>
              参考同类客户（可选）
              <select
                value={source}
                disabled={!!busy || loading}
                onChange={(event) => {
                  setPreview(null);
                  setRun(null);
                  setSourceBook('');
                  setSource(event.target.value);
                }}
              >
                <option value="">不从其他客户复制</option>
                {companies
                  .filter((company) => company.id !== target)
                  .map((company) => (
                    <option key={company.id} value={company.id}>
                      {company.name}
                    </option>
                  ))}
              </select>
            </label>
            {(['target', 'source'] as const).map((kind) => {
              const books =
                preview?.resources?.[kind === 'source' ? 'source_books' : 'target_books'];
              if (!books || books.length <= 1) return null;
              return (
                <label key={kind}>
                  {kind === 'source' ? '来源账套' : '目标账套'}
                  <select
                    value={kind === 'source' ? sourceBook : targetBook}
                    disabled={!!busy || loading}
                    onChange={(event) => {
                      setPreview(null);
                      setRun(null);
                      if (kind === 'source') setSourceBook(event.target.value);
                      else setTargetBook(event.target.value);
                    }}
                  >
                    <option value="">同月有多套账，请选择</option>
                    {books.map((book) => (
                      <option key={book.id} value={book.id}>
                        {book.name} · {book.purpose === 'rehearsal' ? '演练' : '正式'}
                      </option>
                    ))}
                  </select>
                </label>
              );
            })}
            {preview?.resources?.purpose_issue && (
              <p className="form-error">{preview.resources.purpose_issue}</p>
            )}
            {source && preview?.resources?.preview_digest && (
              <div className="candidate-scope" role="group" aria-label="复制范围">
                <strong>
                  {period} · 可参考记账模板 {preview.resources.journal_templates} 个
                </strong>
                <span>
                  {companies.find((item) => item.id === source)?.name} → {selected?.name}
                </span>
                <CopyDifferences rows={preview.resources.differences ?? []} />
                <span>仅复制分录规则。银行账户、人员分工、原件和业务数据均不带入。</span>
              </div>
            )}
            <button
              className="button secondary"
              type="button"
              disabled={
                !source ||
                !target ||
                busy !== '' ||
                loading ||
                !preview?.resources?.preview_digest ||
                !preview.resources.can_copy ||
                !!copyNotice
              }
              onClick={() => void copyTemplates()}
            >
              <Copy size={15} />
              {busy === 'copy' ? '正在复制…' : '复制为停用候选'}
            </button>
            {copyNotice && preview && (
              <p className="inline-success" role="status">
                {copyNotice}
              </p>
            )}
          </section>
          <section>
            <h2>新增客户</h2>
            <label>
              企业名称
              <input
                value={newName}
                disabled={!!busy || loading}
                onChange={(event) => setNewName(event.target.value)}
              />
            </label>
            <label>
              税号（可稍后补充）
              <input
                value={newTaxId}
                disabled={!!busy || loading}
                onChange={(event) => setNewTaxId(event.target.value)}
              />
            </label>
            <button
              className="button secondary"
              type="button"
              disabled={!newName.trim() || busy !== '' || loading}
              onClick={() => void createCompany()}
            >
              <Plus size={15} />
              建立客户档案
            </button>
          </section>
          <section>
            <h2>开通记录</h2>
            <button
              className="button primary"
              type="button"
              disabled={!preview || busy !== '' || loading}
              onClick={() => void startRun()}
            >
              <ShieldCheck size={15} />
              创建可续跑开通记录
            </button>
            {run && (
              <button
                className="button secondary"
                type="button"
                disabled={busy !== '' || loading}
                onClick={() => void refreshRun()}
              >
                <RefreshCw size={15} />
                重新检查开通条件
              </button>
            )}
            {run && (
              <p className="field-help">
                记录 {run.id.slice(0, 10)} · {run.status}
              </p>
            )}
          </section>
        </aside>
        <section className="onboarding-readiness">
          <header>
            <div>
              <p className="eyebrow">{selected?.name || '目标企业'}</p>
              <h2>
                {!preview
                  ? '请选择单位和期间并检查'
                  : preview.ready
                    ? '基础条件已就绪'
                    : required.length === completed
                      ? '开通明细待核对'
                      : `待完成 ${required.length - completed} 项检查`}
              </h2>
            </div>
            {busy === 'preview' && <Spinner />}
          </header>
          {preview?.blockers.length ? (
            <div className="onboarding-blockers" role="alert">
              <strong>必须处理后才能继续</strong>
              <ul>
                {preview.blockers.map((blocker) => (
                  <li key={blocker}>{blocker}</li>
                ))}
              </ul>
            </div>
          ) : null}
          {preview?.resources && (
            <div className="onboarding-resources" aria-label="开通准备">
              <span>
                期初余额 {preview.resources.opening_balance_ready ? '已确认' : '待导入确认'}
              </span>
            </div>
          )}
          <ol className="onboarding-factory-steps">
            {steps.map((step, index) => (
              <li key={step.id} className={step.complete ? 'complete' : ''}>
                <span>{step.complete ? '✓' : index + 1}</span>
                <div>
                  <strong>
                    {step.title}
                    {!step.required && <small>可选</small>}
                  </strong>
                  <p>{step.detail}</p>
                </div>
              </li>
            ))}
          </ol>
          <p className="field-help">{preview?.checklist.note}</p>
          {preview?.target_book_id && (
            <button
              className="button primary"
              type="button"
              disabled={!!busy || loading}
              onClick={() =>
                preview.target_book_id &&
                onOpenBook({
                  bookId: preview.target_book_id,
                  companyId: preview.company_id,
                  period: preview.period,
                })
              }
            >
              进入本月账套
              <ArrowRight size={15} />
            </button>
          )}
        </section>
      </div>
    </main>
  );
}
