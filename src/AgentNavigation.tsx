import { useEffect, useRef, useState, type ReactNode } from 'react';
import {
  Activity,
  ArrowUpRight,
  Building2,
  CalendarDays,
  Cable,
  CheckCheck,
  ClipboardCheck,
  FileCheck2,
  FileText,
  LayoutDashboard,
  Menu,
  ShieldCheck,
  Smartphone,
  X,
} from 'lucide-react';
import { isStandalonePwa, openPwaInstallGuide } from './pwa-install-trigger';
import type { Session } from './types';
import { confirmLeaveIfDirty, hasUnsavedEdits } from './unsaved-guard';
import {
  workspaceNavigation,
  type NavigationCapabilities,
  type NavigationId,
  type PresentationNavItem,
} from './workspace-navigation';

export type AgentNavigationView =
  | 'workbench'
  | 'home'
  | 'documents'
  | 'archive'
  | 'firm'
  | 'insights'
  | 'onboarding'
  | 'inbox'
  | 'observability'
  | 'ingestion'
  | 'messages'
  | 'business'
  | 'accounting'
  | 'review'
  | 'cases'
  | 'runs'
  | 'queue'
  | 'intelligence'
  | 'operations'
  | 'efficiency'
  | 'quality'
  | 'revision'
  | 'monthly'
  | 'materials'
  | 'portfolio'
  | 'briefing';

import { FinanceRail } from './FinanceRail';
import type { FinanceBridge } from './finance-items';
export function AgentNavigation({
  finance,
  session,
  current,
  capabilities,
  businessLabel = '业务事项',
  locked,
  firmSelector,
  footer,
  presentationNav,
  presentationLabel,
  workbenchActive = false,
  onAdmin,
  onAccess,
  onNavigate,
  onAccountingFilter,
}: {
  finance?: FinanceBridge;
  session: Session;
  current: NavigationId | null;
  presentationNav?: PresentationNavItem[];
  presentationLabel?: string;
  workbenchActive?: boolean;
  onAdmin?: () => void;
  onAccess?: () => void;
  capabilities: NavigationCapabilities;
  businessLabel?: string;
  locked: boolean;
  firmSelector: ReactNode;
  footer: ReactNode;
  onNavigate: (view: AgentNavigationView) => void;
  onAccountingFilter: (filter: 'pending' | 'approved') => void;
}) {
  const [mobileOpen, setMobileOpen] = useState(false);
  // 财务模式首屏只展开当前主线；低频入口仍在“更多功能”里一键可见。
  const [moreExpanded, setMoreExpanded] = useState(false);
  const opener = useRef<HTMLButtonElement>(null),
    panel = useRef<HTMLDivElement>(null);
  useEffect(() => {
    setMobileOpen(false);
  }, [session.scope_key, current]);
  useEffect(() => {
    if (!mobileOpen) return;
    const previous = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    // Touch activation in WebKit need not focus the clicked opener. Return to
    // the actual trigger, not the body or an unrelated previously focused link.
    const focusBefore = opener.current ?? (document.activeElement as HTMLElement | null);
    panel.current?.querySelector<HTMLButtonElement>('button')?.focus();
    const keyboard = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        setMobileOpen(false);
      }
      if (event.key !== 'Tab' || !panel.current) return;
      const items = Array.from(
        panel.current.querySelectorAll<HTMLElement>(
          'button:not(:disabled),a[href],select:not(:disabled),summary',
        ),
      ).filter((item) => item.getClientRects().length);
      if (!items.length) return;
      if (event.shiftKey && document.activeElement === items[0]) {
        event.preventDefault();
        items[items.length - 1]?.focus();
      } else if (!event.shiftKey && document.activeElement === items[items.length - 1]) {
        event.preventDefault();
        items[0].focus();
      }
    };
    document.addEventListener('keydown', keyboard);
    return () => {
      document.body.style.overflow = previous;
      document.removeEventListener('keydown', keyboard);
      if (focusBefore?.isConnected) focusBefore.focus();
      else opener.current?.focus();
    };
  }, [mobileOpen]);
  function runWithUnsavedGuard(action: () => void, destinationLabel: string) {
    if (!hasUnsavedEdits()) {
      action();
      return;
    }
    void confirmLeaveIfDirty({
      title: `离开当前表单并前往「${destinationLabel}」？`,
      description: '当前页面存在未保存的表单草稿，切换功能页后未保存内容将会丢失。',
      confirmLabel: '放弃草稿并离开',
      cancelLabel: '留在当前页面',
    }).then((ok) => {
      if (ok) action();
    });
  }
  function go(view: AgentNavigationView, label = '目标页面') {
    if (locked) return;
    runWithUnsavedGuard(() => {
      onNavigate(view);
      setMobileOpen(false);
    }, label);
  }
  const {
    primary: mainItems,
    daily: dailyItems,
    accounting: accountingItems,
    settings,
  } = workspaceNavigation(presentationNav, capabilities, businessLabel);
  const settingsItems = settings.flatMap((group) => group.items);
  const mainNavigationNames = new Set(
    [...mainItems, ...dailyItems, ...accountingItems].map((item) => item.label),
  );
  function renderEntry(item: PresentationNavItem, primary = false) {
    const Icon = navigationIcon(item.id);
    const active = current === item.id;
    return (
      <button
        key={item.id}
        aria-label={item.label}
        className={'nav-item ' + (primary ? 'agent-primary-item ' : '') + (active ? 'active' : '')}
        disabled={
          locked || (item.id === 'admin' && !onAdmin) || (item.id === 'access' && !onAccess)
        }
        aria-current={active ? 'page' : undefined}
        onClick={() => {
          if (locked) return;
          if (item.id === 'admin') {
            runWithUnsavedGuard(() => {
              onAdmin?.();
              setMobileOpen(false);
            }, item.label);
          } else if (item.id === 'access') {
            runWithUnsavedGuard(() => {
              onAccess?.();
              setMobileOpen(false);
            }, item.label);
          } else go(item.id as AgentNavigationView, item.label);
        }}
      >
        <Icon size={primary ? 19 : 16} />
        <span>
          {item.label}
          {primary && <small>{item.hint}</small>}
        </span>
      </button>
    );
  }
  function filter(value: 'pending' | 'approved') {
    if (locked) return;
    runWithUnsavedGuard(
      () => {
        onAccountingFilter(value);
        setMobileOpen(false);
      },
      value === 'pending' ? '待审核凭证' : '审核与导出',
    );
  }
  return (
    <aside className={'sidebar agent-sidebar' + (mobileOpen ? ' mobile-open' : '')}>
      <div className="agent-brand-row">
        <a
          className="brand"
          href="#"
          onClick={(event) => {
            event.preventDefault();
            go('home');
          }}
          aria-label="衡账，返回工作台"
        >
          <span className="brand-mark">
            <span />
            <span />
            <span />
          </span>
          <span className="brand-name">
            衡账<span>集团共享财务中心</span>
          </span>
        </a>
        <button
          ref={opener}
          className="icon-button agent-mobile-menu"
          aria-label="打开工作空间导航"
          aria-expanded={mobileOpen}
          aria-controls="agent-navigation-panel"
          onClick={() => setMobileOpen(true)}
        >
          <Menu size={21} />
        </button>
      </div>
      {mobileOpen && (
        <button
          className="agent-nav-scrim"
          aria-label="关闭工作空间导航"
          onClick={() => setMobileOpen(false)}
        />
      )}
      <div
        ref={panel}
        id="agent-navigation-panel"
        className="agent-nav-panel"
        role={mobileOpen ? 'dialog' : undefined}
        aria-modal={mobileOpen || undefined}
        aria-label={mobileOpen ? '工作空间导航' : undefined}
      >
        <div className="agent-mobile-panel-header">
          <strong>集团共享财务中心</strong>
          <button
            className="icon-button"
            onClick={() => setMobileOpen(false)}
            aria-label="关闭导航"
          >
            <X size={20} />
          </button>
        </div>
        <div className="firm-block">
          <span className="firm-icon">
            <Building2 size={17} />
          </span>
          <div>
            {firmSelector}
            <span>共享财务中台</span>
          </div>
        </div>
        {finance && (
          <FinanceRail
            key={session.scope_key}
            state={finance}
            caps={capabilities}
            session={session}
            locked={locked}
            onAccess={onAccess}
            close={() => setMobileOpen(false)}
            mobileOpen={mobileOpen}
            expand={() => setMobileOpen(true)}
            onHome={() => go('home')}
            hideNames={mainNavigationNames}
          />
        )}
        <details
          className={finance ? 'finance-more' : 'plain-nav'}
          open={!finance || moreExpanded}
          onToggle={(event) => {
            if (finance) setMoreExpanded(event.currentTarget.open);
          }}
        >
          <summary hidden={!finance}>更多功能</summary>
          {!finance && (
            <button
              type="button"
              className={'workbench-entry' + (workbenchActive ? ' active' : '')}
              aria-label="我的工作"
              aria-current={workbenchActive ? 'page' : undefined}
              disabled={locked}
              onClick={() => {
                if (locked) return;
                onNavigate('workbench');
                setMobileOpen(false);
              }}
            >
              <LayoutDashboard size={18} />
              <span>
                我的工作
                <small>{presentationLabel ?? '我的岗位任务'}</small>
              </span>
            </button>
          )}
          <nav aria-label="主导航" className="agent-primary-nav">
            {presentationLabel && (
              <p className="agent-nav-context" aria-label="当前工作视角">
                {presentationLabel}
              </p>
            )}
            {mainItems.map((item) => renderEntry(item, true))}
            {dailyItems.length > 0 && (
              <details className="nav-group" open={dailyItems.some((item) => item.id === current)}>
                <summary>更多日常单据与台账</summary>
                {dailyItems.map((item) => renderEntry(item))}
              </details>
            )}
            {capabilities.accounting && (
              <details
                className="nav-group"
                open={current !== null && ['accounting', 'review', 'revision'].includes(current)}
              >
                <summary>总账与凭证快捷入口</summary>
                {accountingItems.map((item) => renderEntry(item))}
                <button className="nav-item" disabled={locked} onClick={() => filter('pending')}>
                  <CheckCheck size={16} />
                  <span>待审核凭证</span>
                </button>
                <button className="nav-item" disabled={locked} onClick={() => filter('approved')}>
                  <FileCheck2 size={16} />
                  <span>审核与导出</span>
                </button>
              </details>
            )}
            {settingsItems.length > 0 && (
              <details
                className="nav-group agent-management-group"
                aria-label="设置"
                open={settingsItems.some((item) => item.id === current)}
              >
                <summary>中心配置与运维</summary>
                <nav aria-label="设置入口">
                  {settings.map((group) => (
                    <section
                      key={group.id}
                      className="agent-settings-section"
                      aria-label={group.label}
                    >
                      <p className="agent-nav-context">{group.label}</p>
                      {group.items.map((item) => renderEntry(item))}
                    </section>
                  ))}
                </nav>
              </details>
            )}
          </nav>
        </details>
        {!isStandalonePwa() && (
          <button
            type="button"
            className="nav-item"
            onClick={() => {
              setMobileOpen(false);
              openPwaInstallGuide();
            }}
          >
            <Smartphone size={16} aria-hidden="true" />
            <span>添加到桌面</span>
          </button>
        )}
        <div className="agent-sidebar-note">
          <ShieldCheck size={14} />
          <span>断网纯手工保底 · 独立复核入账</span>
          <ArrowUpRight size={13} />
        </div>
        <div className="sidebar-bottom">{footer}</div>
      </div>
    </aside>
  );
}

function navigationIcon(id: string) {
  if (id === 'review') return CheckCheck;
  if (['cases', 'business', 'inbox'].includes(id)) return ClipboardCheck;
  if (id === 'materials') return FileCheck2;
  if (['monthly', 'portfolio'].includes(id)) return CalendarDays;
  if (['firm', 'operations', 'observability', 'runs'].includes(id)) return Activity;
  if (id === 'accounting') return Building2;
  if (id === 'ingestion') return Cable;
  if (id === 'admin' || id === 'quality') return ShieldCheck;
  if (id === 'messages') return FileText;
  if (id === 'documents') return FileText;
  return LayoutDashboard;
}
