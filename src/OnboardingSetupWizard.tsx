import { lazy, Suspense, useRef, useState } from 'react';
import { useScopedQuery } from './useScopedQuery';
import { api } from './api';
import type { Book } from './types';
import { emptyWorkspaceRoute, workspaceRouteUrl } from './workspace-route';
const OpeningPreparationPanel = lazy(() =>
  import('./OpeningPreparationPanel').then((m) => ({ default: m.OpeningPreparationPanel })),
);
const SubledgerSetupPanel = lazy(() =>
  import('./SubledgerSetupPanel').then((m) => ({ default: m.SubledgerSetupPanel })),
);
const AdminMembers = lazy(() =>
  import('./AdminMembers').then((m) => ({ default: m.AdminMembers })),
);
const ManualVoucherReviewPanel = lazy(() =>
  import('./ManualVoucherReviewPanel').then((m) => ({ default: m.ManualVoucherReviewPanel })),
);
import type { Session } from './types';
import './formal-close.css';

export interface SetupActionTarget {
  kind: string;
  book_id: string;
  period: string;
}

export interface SetupStep {
  id: string;
  title: string;
  complete: boolean;
  required: boolean;
  detail: string;
  owner_role: string;
  next_action: string;
  action_target: SetupActionTarget;
}

const ReviewRelief = lazy(() =>
  import('./ReviewRelief').then((m) => ({ default: m.ReviewRelief })),
);
export interface SetupBody {
  rollout?: {
    ready: boolean;
    compared: boolean;
    activated: boolean;
    steps: {
      id: string;
      title: string;
      complete: boolean;
      missing?: string[];
      unmapped?: number;
    }[];
    suggestions: {
      code: string;
      name: string;
      target: string;
      account_id: string;
      version: number;
    }[];
  };
  company_id: string;
  book_id: string;
  period: string;
  ready: boolean;
  accounting_basis?: {
    ledger_source: 'default' | 'ours' | 'external';
    ledger_selected: boolean;
    closing_mode: 'unconfirmed' | 'internal' | 'tplus_voucher' | 'hybrid';
    status: 'needs_confirmation' | 'aligned' | 'conflict';
  };
  steps: SetupStep[];
  updated_at: string;
  note: string;
}

interface Props {
  session: Session;
  companyId: string;
  bookId: string;
  period: string;
}

/** Kinds whose办理入口 sits inside the month-close panel rendered on this page. */
const IN_PAGE_KINDS = new Set(['subledger', 'bank']);

const setupKinds: Record<string, string> = {
  template: 'opening',
  accounts: 'opening',
  opening: 'opening',
  control: 'subledger',
  bank: 'bank',
  staffing: 'staffing',
  first: 'trial',
};
function AccountingBasis({ basis }: { basis: NonNullable<SetupBody['accounting_basis']> }) {
  const source = { default: '默认本系统（未核定）', external: '外部 T+', ours: '本系统' }[
    basis.ledger_source
  ];
  const closing = {
    unconfirmed: '未确认',
    internal: '本系统',
    tplus_voucher: '外部 T+',
    hybrid: '混合核对',
  }[basis.closing_mode];
  const aligned =
    basis.status === 'aligned' &&
    basis.ledger_selected &&
    ((basis.ledger_source === 'external' && basis.closing_mode === 'tplus_voucher') ||
      (basis.ledger_source === 'ours' && basis.closing_mode === 'internal'));
  return (
    <section className="review-section" aria-label="本企业当前记账分工">
      <h4>本企业当前记账分工</h4>
      <p>
        主账来源　{source ?? '待核定'}　·　损益结转　{closing ?? '待核定'}
      </p>
      {aligned ? (
        <p>
          {basis.ledger_source === 'external'
            ? '正式记账和结转在 T+ 办理，回到本系统核对凭证与回执。'
            : '在本系统按权限审核和记账，外部凭证仅供核对。'}
        </p>
      ) : (
        <p role="alert">
          {basis.status === 'conflict' ? '口径冲突' : '待核定'} · 请主管在“主账设置与 T+
          导出”核实主账，在试点配置核实结转方式。确认前请勿两边重复记账。
        </p>
      )}
    </section>
  );
}

function RolloutGuide({ body, onOpen }: { body: SetupBody; onOpen?: (step: SetupStep) => void }) {
  const guide = body.rollout;
  if (!guide) return null;
  const { book_id: bookId, period, company_id: companyId } = body;
  function href(view: typeof emptyWorkspaceRoute.view, desk: string) {
    return workspaceRouteUrl(
      { ...emptyWorkspaceRoute, view, bookId, companyId, period },
      { companyId, period },
      new URLSearchParams({ book: bookId, desk }).toString(),
    );
  }
  const actions: Record<string, string> = {
    policy: 'template',
    mapping: 'accounts',
    opening: 'opening',
    team: 'staffing',
    reserve: 'staffing',
  };
  return (
    <details open={!guide.ready}>
      <summary>
        新单位接入 · {guide.steps.filter((s) => s.complete).length} / {guide.steps.length} 项有记录
      </summary>
      <ol>
        {guide.steps.map((item) => {
          const step = body.steps.find(
            (s) =>
              s.id === actions[item.id] &&
              s.action_target.book_id === bookId &&
              s.action_target.period === period &&
              setupKinds[s.id] === s.action_target.kind,
          );
          return (
            <li key={item.id}>
              <strong>{item.title}</strong> · {item.complete ? '已核对' : '待核对'}
              {!!item.missing?.length && <span> · 尚缺 {item.missing.join('、')}</span>}
              {!!item.unmapped && (
                <span>
                  {' '}
                  · 待核对 {item.unmapped} 个，建议 {guide.suggestions.length} 个
                </span>
              )}
              {step && onOpen && (
                <button type="button" className="text-button" onClick={() => onOpen(step)}>
                  办理{item.title}
                </button>
              )}
              {item.id === 'directory' && (
                <>
                  {' '}
                  <a href={href('catalog', 'tree')}>会计科目</a> ·{' '}
                  <a href={href('catalog', 'aux')}>辅助档案</a>
                </>
              )}
              {item.id === 'sample' && (
                <>
                  {' '}
                  <a href={href('workbench', 'import')}>导入样表试算</a>
                </>
              )}
              {item.id === 'rules' && (
                <>
                  {' '}
                  <a href={href('catalog', 'templates')}>核对模板</a> ·
                  复制规则请在本页选择来源账套，复制后须另行审核。
                </>
              )}
              {item.id === 'comparison' && (
                <>
                  {' '}
                  <a href={href('documents', 'tplus')}>
                    T+ 对账{guide.compared ? '（已签认）' : '（待签认）'}
                  </a>{' '}
                  ·{' '}
                  <a href={href('catalog', 'word')}>
                    账套启用{guide.activated ? '（已核准）' : '（待核准）'}
                  </a>
                </>
              )}
            </li>
          );
        })}
      </ol>
      <p>按本账套本期记录核对。样表通过不代表双轨完成，启用、授权与签认仍由相应岗位办理。</p>
    </details>
  );
}
export function SetupStepList({
  body,
  onOpen,
}: {
  body: SetupBody;
  onOpen?: (step: SetupStep) => void;
}) {
  const done = body.steps.filter((step) => step.complete).length;
  return (
    <div className="setup-wizard-body" aria-label="开账准备向导">
      {body.accounting_basis && <AccountingBasis basis={body.accounting_basis} />}
      <p role="status" className="setup-wizard-progress">
        {body.ready
          ? `开账准备 ${done}/${body.steps.length} 项已完成，请按核定的主账与结转方式办理。`
          : `开账准备 ${done}/${body.steps.length} 项已完成；未完成项按岗位列在下方。`}
      </p>
      <RolloutGuide body={body} onOpen={onOpen} />
      <ol className="setup-wizard-steps">
        {body.steps.map((step, index) => (
          <li id={`setup-${step.id}`} key={step.id} data-state={step.complete ? 'done' : 'todo'}>
            <div className="setup-wizard-head">
              <span className="setup-wizard-index">{index + 1}</span>
              <strong>{step.title}</strong>
              <span className={`setup-wizard-badge${step.complete ? ' done' : ''}`}>
                {step.complete ? '已完成' : '待办理'}
              </span>
            </div>
            <p>{step.detail}</p>
            {step.complete && step.id === 'template' && onOpen && (
              <button type="button" className="button secondary" onClick={() => onOpen(step)}>
                查看核算政策
              </button>
            )}
            {!step.complete && (
              <>
                <p className="formal-close-guidance">
                  负责岗位：{step.owner_role || '待指派'} · 下一步：{step.next_action}
                </p>
                {onOpen &&
                setupKinds[step.id] === step.action_target.kind &&
                step.action_target.book_id === body.book_id &&
                step.action_target.period === body.period ? (
                  <button type="button" className="button secondary" onClick={() => onOpen(step)}>
                    办理：{step.title}
                  </button>
                ) : !onOpen && IN_PAGE_KINDS.has(step.action_target.kind) ? (
                  <a className="button secondary" href="#formal-close">
                    去月结面板办理
                  </a>
                ) : (
                  <p className="setup-wizard-hint">
                    在对应面板办理；本向导只读取已登记记录，不会代替确认。
                  </p>
                )}
              </>
            )}
          </li>
        ))}
      </ol>
      <p className="setup-wizard-note">{body.note}</p>
    </div>
  );
}

export function OnboardingSetupWizard(props: Props) {
  return (
    <SetupContent
      key={`${props.session.scope_key}:${props.companyId}:${props.bookId}:${props.period}`}
      {...props}
    />
  );
}
function SetupContent({ session, companyId, bookId, period }: Props) {
  const [selected, setSelected] = useState<SetupStep | null>(null);
  const [busy, setBusy] = useState(false);
  const returnStep = useRef('');
  const query = useScopedQuery(async (signal) => {
    const params = new URLSearchParams({ company_id: companyId, book_id: bookId, period });
    const next = await api<SetupBody>(`/firm/onboarding/setup?${params}`, session, { signal });
    if (
      next.company_id !== companyId ||
      next.book_id !== bookId ||
      next.period !== period ||
      !Array.isArray(next.steps) ||
      next.steps.some(
        (step) =>
          typeof step.complete !== 'boolean' ||
          !step.action_target ||
          step.action_target.book_id !== bookId ||
          step.action_target.period !== period,
      )
    )
      throw new Error('开账进度范围无法核验，请重新读取。');
    return next;
  }, `${session.scope_key}:${companyId}:${bookId}:${period}`);
  const bookQuery = useScopedQuery(async (signal) => {
    if (selected?.id !== 'staffing') return null;
    const next = await api<{ book: Book }>(`/books/${encodeURIComponent(bookId)}`, session, {
      signal,
    });
    if (next.book.id !== bookId || next.book.company_id !== companyId)
      throw new Error('账套范围无法核验。');
    return next.book;
  }, `${session.scope_key}:${bookId}:${selected?.id}`);
  function back() {
    setSelected(null);
    query.reload();
  }
  if (selected)
    return (
      <section aria-label="开账步骤办理">
        <p>
          正在办理：{selected.title} · {period}
        </p>
        <button className="button secondary" disabled={busy} onClick={back}>
          返回开账清单并重查
        </button>
        <Suspense fallback={<p role="status">正在打开办理表单…</p>}>
          {['template', 'accounts', 'opening'].includes(selected.id) && (
            <OpeningPreparationPanel
              key={selected.id}
              session={session}
              companyId={companyId}
              bookId={bookId}
              period={period}
              step={selected.id}
              suggestions={query.data?.rollout?.suggestions}
              onBusyChange={setBusy}
            />
          )}
          {['control', 'bank'].includes(selected.id) && (
            <SubledgerSetupPanel
              session={session}
              bookId={bookId}
              period={period}
              panel={selected.id === 'control' ? 'subledger' : 'bank'}
              onClose={back}
              onChanged={query.reload}
              onBusyChange={setBusy}
            />
          )}
          {selected.id === 'staffing' &&
            (bookQuery.error ? (
              <p role="alert">{bookQuery.error}</p>
            ) : (
              bookQuery.data && (
                <>
                  <ReviewRelief session={session} bookId={bookId} />
                  <AdminMembers
                    session={session}
                    kind="book"
                    books={[bookQuery.data]}
                    onBusy={setBusy}
                    onChanged={async () => query.reload()}
                  />
                </>
              )
            ))}
          {selected.id === 'first' && (
            <>
              <a
                className="button secondary"
                href={workspaceRouteUrl({
                  ...emptyWorkspaceRoute,
                  view: 'business',
                  companyId,
                  period,
                })}
              >
                打开本企业业务事项（返回后重查清单）
              </a>
              <ManualVoucherReviewPanel session={session} bookId={bookId} companyId={companyId} />
            </>
          )}
        </Suspense>
      </section>
    );
  return (
    <section className="setup-wizard" aria-label="开账准备向导">
      {query.loading && <p role="status">正在读取开账准备进度……</p>}
      {query.error && <p role="alert">{query.error}</p>}
      {query.data && (
        <>
          <p role="status">
            {returnStep.current ? `已返回${returnStep.current}，以下为重新读取的进度。` : ''}
          </p>
          <SetupStepList
            body={query.data}
            onOpen={(step) => {
              returnStep.current = step.title;
              setSelected(step);
            }}
          />
        </>
      )}
      <button
        type="button"
        className="button secondary"
        disabled={query.loading}
        onClick={query.reload}
      >
        重新检查进度
      </button>
    </section>
  );
}
