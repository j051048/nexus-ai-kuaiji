import { useContext, useEffect, useState } from 'react';
import { ImportBooks } from './useBookChoices';
import { api } from './api';
import { confirmLeaveIfDirty, registerUnsavedGuard } from './unsaved-guard';
import { beginScope, isCurrentScope, scopedController } from './request-scope';
import type { Session } from './types';
import './workspace-context-bar.css';

interface CloseRow {
  id: string;
  period: string;
  status: string;
  version: number;
}

const roleLabels: Record<string, string> = {
  owner: '共享中心负责人',
  admin: '共享中心管理员',
  reviewer: '总账复核主管',
  operator: '分管核算会计',
  finance: '子公司财务',
  viewer: '只读查阅成员',
  employee: '子公司员工',
  client_employee: '子公司员工',
  client_member: '子公司成员',
};

/**
 * 全局「共享中心 / 当前子公司 / 岗位身份 / 会计期间 / 智能与纯手工模式」常驻切换条。
 * 切换子公司或会计期间时同步触发全局请求防串台护栏与当前视图联动，不越权造假。
 */
export function WorkspaceContextBar({
  session,
  companyName,
  companies,
  companyId,
  period,
  bookId,
  unsavedLabels,
  manualMode = false,
  dutySummary,
  onToggleManualMode,
  onPeriodChange,
  onCompanyChange,
  onOpenBooks,
  fixedBook = false,
  combined = false,
  perspectiveLabel,
  scopeManaged = false,
}: {
  session: Session;
  companyName?: string;
  companies?: { id: string; name: string }[];
  companyId?: string;
  period: string;
  bookId?: string;
  /** 工作区里当前有未保存编辑的来源标签（由 App 汇总，纯字符串，避免把守卫模块打进首屏）。 */
  unsavedLabels?: string[];
  /** 是否处于离线/纯手工办理模式 */
  manualMode?: boolean;
  /** 首屏一句大白话岗位职责摘要 */
  dutySummary?: string;
  onToggleManualMode?: () => void;
  onPeriodChange: (period: string) => void;
  onCompanyChange?: (companyId: string) => void;
  onOpenBooks: () => void;
  fixedBook?: boolean;
  combined?: boolean;
  perspectiveLabel?: string;
  /** 财务导航已经提供唯一“单位、账套、月份”选择器；这里只读展示单位事实。 */
  scopeManaged?: boolean;
}) {
  const choices = useContext(ImportBooks);
  if (choices) {
    const selected = choices.data?.find(
      (b) => b.id === (choices.selectedId ?? bookId) && b.permissions.edit,
    );
    bookId = selected?.id;
    fixedBook = !!selected;
    if (selected) {
      companyName = selected.company_name || selected.name;
      companyId = selected.company_id;
      period = selected.period;
    }
  }
  const lockKey = JSON.stringify([session.scope_key, bookId, period]);
  const [lock, setLock] = useState<{ key: string; label: string }>();
  const labelsKey = (unsavedLabels ?? []).join('|');

  useEffect(() => {
    const disposers = labelsKey
      ? labelsKey.split('|').map((label, index) => registerUnsavedGuard(`ctx-${index}`, label))
      : [];
    return () => disposers.forEach((off) => off());
  }, [labelsKey]);

  useEffect(() => {
    if (!bookId || !/^\d{4}-(0[1-9]|1[0-2])$/.test(period)) {
      setLock(undefined);
      return;
    }
    setLock(undefined);
    let active = true;
    const scope = scopedController();
    const query = new URLSearchParams({ book_id: bookId, period });
    void api<{ runs: CloseRow[] }>(`/b04-close?${query}`, session, {
      signal: scope.signal,
    })
      .then((data) => {
        if (!active || !isCurrentScope(scope.epoch)) return;
        const current = data.runs.filter((row) => row.period === period);
        setLock({
          key: lockKey,
          label: current.some((row) => row.status === 'locked' || row.status === 'published')
            ? '已锁期'
            : '未锁期',
        });
      })
      .catch(() => {
        if (!active || !isCurrentScope(scope.epoch)) return;
        setLock({ key: lockKey, label: '锁期状态待核实' });
      })
      .finally(() => scope.release());
    return () => {
      active = false;
      scope.abort();
    };
  }, [bookId, period, session, lockKey]);

  const lockLabel = !bookId
    ? '未选择账套'
    : !/^\d{4}-(0[1-9]|1[0-2])$/.test(period)
      ? '锁期状态待核实'
      : lock?.key === lockKey
        ? lock.label
        : '锁期核对中';

  const hasMultiCompanies =
    !scopeManaged && !fixedBook && !!companies && companies.length > 0 && !!onCompanyChange;
  const readOnlyCompany =
    scopeManaged && !fixedBook && !!companies && companies.length > 0 && !!onCompanyChange;
  const displayedCompany = companyId
    ? (companyName ?? '未选择')
    : companies?.length
      ? `全部授权单位（${companies.length}家）`
      : (companyName ?? '未选择');
  const periodIsIndependentFilter = scopeManaged && !fixedBook;

  return (
    <section
      className="workspace-context-bar"
      data-book-fixed={fixedBook && !!bookId}
      aria-label={combined ? undefined : '当前子公司、岗位与会计期间'}
    >
      <div className="workspace-context-row">
        {!combined && (
          <div className="workspace-context-item workspace-context-firm">
            <span className="workspace-context-label">中心</span>
            <strong>{session.firm_name || '未载入'}</strong>
          </div>
        )}
        <div className="workspace-context-item workspace-context-company">
          <span className="workspace-context-label">子公司</span>
          {hasMultiCompanies ? (
            <select
              aria-label="当前办理子公司"
              value={companyId ?? ''}
              onChange={(event) => {
                const next = event.target.value;
                if (next === (companyId ?? '')) return;
                const nextName =
                  next === '' ? '全部授权单位' : companies.find((item) => item.id === next)?.name;
                void (async () => {
                  const proceed = await confirmLeaveIfDirty({
                    title: '切换当前办理子公司？',
                    description: '切换子公司会同步更新本页数据、账套与右侧智能财税助手的提问范围',
                    company: nextName ?? (next || undefined),
                  });
                  if (!proceed) return;
                  beginScope();
                  onCompanyChange(next);
                })();
              }}
            >
              <option value="">{`全部授权单位（${companies.length}家）`}</option>
              {companies.map((company) => (
                <option key={company.id} value={company.id}>
                  {company.name}
                </option>
              ))}
            </select>
          ) : readOnlyCompany ? (
            <input
              className="workspace-context-readonly"
              aria-label="当前办理子公司"
              aria-readonly="true"
              readOnly
              tabIndex={-1}
              value={displayedCompany}
              title="单位由财务导航的“选择单位、账套和月份”统一选择"
            />
          ) : (
            <strong>{companyName ?? '未选择'}</strong>
          )}
          <button
            type="button"
            className="text-button"
            onClick={() => {
              void (async () => {
                const proceed = await confirmLeaveIfDirty({
                  title: '前往子公司账套列表？',
                  description: '进入总账与凭证中心可切换该公司的具体账套',
                });
                if (!proceed) return;
                beginScope();
                onOpenBooks();
              })();
            }}
          >
            账套
          </button>
        </div>
        {!combined && (
          <div className="workspace-context-item workspace-context-role">
            <span className="workspace-context-label">岗位</span>
            <strong>
              {perspectiveLabel ?? roleLabels[session.role ?? ''] ?? session.role ?? '未载入'}
            </strong>
          </div>
        )}
        <label className="workspace-context-item workspace-context-period">
          <span className="workspace-context-label">
            {periodIsIndependentFilter ? '筛选期间' : '期间'}
          </span>
          <input
            type="month"
            aria-label="当前会计期间"
            min="2000-01"
            max="2099-12"
            readOnly={fixedBook}
            title={
              periodIsIndependentFilter
                ? '独立业务筛选：只筛选本页期间，不替您选择账套；办理账套与月份由财务导航统一选择'
                : undefined
            }
            value={period}
            onChange={(event) => {
              const next = event.target.value;
              if (!/^\d{4}-(0[1-9]|1[0-2])$/.test(next) || next === period) return;
              void (async () => {
                const proceed = await confirmLeaveIfDirty({
                  title: '切换会计期间？',
                  description: '切换会计期间会重新加载该期间的账务与报税进度',
                  period: next,
                });
                if (!proceed) return;
                beginScope();
                onPeriodChange(next);
              })();
            }}
          />
        </label>
        <div className="workspace-context-status-group">
          {onToggleManualMode && (
            <button
              type="button"
              className={'workspace-mode-pill' + (manualMode ? ' manual' : '')}
              aria-pressed={manualMode}
              title={
                manualMode
                  ? '当前已切为纯手工办理模式，点击恢复智能辅助'
                  : '智能辅助在线；断网或需纯手工操作时可一键切换'
              }
              onClick={onToggleManualMode}
            >
              <span className="workspace-mode-dot" aria-hidden="true" />
              {manualMode ? '纯手工模式' : '智能在线'}
            </button>
          )}
          <span
            className={
              'workspace-context-lock' +
              (lockLabel === '已锁期' ? ' locked' : '') +
              (lockLabel === '锁期状态待核实' ? ' unknown' : '')
            }
          >
            {lockLabel}
          </span>
        </div>
      </div>
    </section>
  );
}
