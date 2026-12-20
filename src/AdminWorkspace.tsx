import { AdminStaffing } from './AdminStaffing';
import { lazy, Suspense, useCallback, useEffect, useRef, useState } from 'react';
import { useLocation, useNavigate, useSearchParams } from 'react-router-dom';
import {
  ArrowLeft,
  ArrowUpRight,
  Building2,
  ChevronRight,
  Eye,
  EyeOff,
  History,
  LayoutDashboard,
  LogOut,
  Menu,
  Plus,
  RefreshCw,
  Search,
  ShieldAlert,
  ShieldCheck,
  SlidersHorizontal,
  Users,
  X,
} from 'lucide-react';
import { api, errorMessage } from './api';
import { EmptyState, Modal, PageControls, Spinner } from './AppPrimitives';
import { BusinessOrganization } from './BusinessOrganization';
import { AdminMembers } from './AdminMembers';
import { bookAssignment, checkPeriod, MissingBook, readAssignmentScope } from './AdminBookScope';
import { AdminAudit } from './AdminAudit';
import { taxIdCommand, type TaxIdAction } from './admin-tax';
import { AccountIdentity } from './AccountIdentity';
import { AdminOverview, CompanyStatusBadge } from './AdminOverview';
import AdminRoles from './AdminRoles';
import type { Book, Me, Session } from './types';
import {
  canOpenAdmin,
  companyStatusLabels,
  type AdminCompany,
  type AdminCompanyDetail,
  type CompanyStatus,
} from './admin-types';
import './admin.css';
import './admin-shell.css';
import './admin-settings.css';

const AdminOperations = lazy(() => import('./AdminOperations'));
const AdminSettings = lazy(() => import('./AdminSettings'));
const AdminAIControls = lazy(() => import('./AdminAIControls'));
const NewBookModal = lazy(async () => ({ default: (await import('./AppDialogs')).NewBookModal }));
const AdminOnboarding = lazy(() => import('./AdminOnboarding'));
const WorkflowStudioPanel = lazy(() => import('./WorkflowStudioPanel'));
const FscRuleCenterPanel = lazy(() => import('./FscRuleCenterPanel'));

export default function AdminWorkspace({
  session,
  me,
  loading,
  onLogout,
  onSwitchFirm,
  onBusyChange,
}: {
  session: Session;
  me: Me;
  loading: boolean;
  onLogout: () => Promise<void>;
  onSwitchFirm: (id: string) => Promise<void>;
  onBusyChange: (busy: boolean) => void;
}) {
  const navigate = useNavigate();
  const location = useLocation();
  const pathname = location.pathname.replace(/\/+$/, '') || '/admin';
  const companyId = pathname.match(/^\/admin\/(?:organizations|companies)\/([^/]+)$/)?.[1] ?? '';
  const section =
    pathname === '/admin/operations' && me.permissions.manage_firm
      ? 'operations'
      : pathname === '/admin/members' && me.permissions.manage_firm
        ? 'members'
        : pathname === '/admin/roles' && me.permissions.manage_firm
          ? 'roles'
          : pathname === '/admin/fsc-rules' && me.permissions.manage_firm
            ? 'rules'
            : pathname === '/admin/audit'
              ? 'audit'
              : companyId
                ? 'company'
                : pathname === '/admin/companies'
                  ? 'companies'
                  : 'overview';
  const [busy, setBusy] = useState(false);
  const [navOpen, setNavOpen] = useState(false);
  const [staffRevision, refreshStaff] = useState(0);
  const [overviewCreate, setOverviewCreate] = useState(false);
  useEffect(() => {
    onBusyChange(busy);
    return () => onBusyChange(false);
  }, [busy, onBusyChange]);
  useEffect(() => {
    setNavOpen(false);
  }, [location.pathname]);
  const allowed = canOpenAdmin(me.permissions) && !!session.firm_id;
  const go = (path: string) => {
    if (!busy) void navigate(path);
  };
  const pageTitle =
    section === 'operations'
      ? '系统管理'
      : section === 'members'
        ? '共享中心人员'
        : section === 'roles'
          ? '角色与权限'
          : section === 'rules'
            ? '核算规则'
            : section === 'audit'
              ? '操作记录'
              : section === 'company'
                ? '企业详情'
                : section === 'companies'
                  ? '企业档案'
                  : '管理首页';
  const navItems = [
    {
      key: 'overview',
      label: '管理首页',
      path: '/admin',
      group: '工作台',
      icon: <LayoutDashboard size={17} />,
      active: section === 'overview',
    },
    {
      key: 'companies',
      label: '单位管理',
      path: '/admin/companies',
      group: '组织管理',
      icon: <Building2 size={17} />,
      active: section === 'companies' || section === 'company',
    },
    ...(me.permissions.manage_firm
      ? [
          {
            key: 'members',
            label: '人员与权限',
            path: '/admin/members',
            group: '组织管理',
            icon: <Users size={17} />,
            active: section === 'members' || section === 'roles',
          },
        ]
      : []),
    ...(me.permissions.manage_firm
      ? [
          {
            key: 'rules',
            label: '业务设置',
            path: '/admin/fsc-rules',
            group: '组织管理',
            icon: <SlidersHorizontal size={17} />,
            active: section === 'rules',
          },
          {
            key: 'operations',
            label: '系统管理',
            path: '/admin/operations',
            group: '安全与审计',
            icon: <ShieldCheck size={17} />,
            active: section === 'operations',
          },
        ]
      : []),
    {
      key: 'audit',
      label: '操作记录',
      path: '/admin/audit',
      group: '安全与审计',
      icon: <History size={17} />,
      active: section === 'audit',
    },
  ];
  const navGroups = Array.from(new Set(navItems.map((item) => item.group)));
  return (
    <div className="admin-shell">
      <div
        className={`admin-sidebar-backdrop${navOpen ? ' is-open' : ''}`}
        aria-hidden="true"
        onClick={() => setNavOpen(false)}
      />
      <aside
        id="admin-sidebar"
        className={`admin-sidebar${navOpen ? ' is-open' : ''}`}
        aria-label="后台侧边导航"
      >
        <div className="admin-sidebar-head">
          <button
            className="admin-sidebar-brand"
            type="button"
            disabled={busy}
            onClick={() => go('/admin')}
            aria-label="管理后台首页"
          >
            <span className="admin-brand-mark">衡</span>
            <span className="admin-brand-copy">
              <strong>衡账</strong>
              <small>共享中心配置台</small>
            </span>
          </button>
          <button
            className="admin-sidebar-close"
            type="button"
            aria-label="收起导航菜单"
            onClick={() => setNavOpen(false)}
          >
            <X size={18} />
          </button>
        </div>

        <div className="admin-firm-switcher">
          <span className="admin-firm-switcher-label">当前共享中心</span>
          <strong className="admin-firm-name" title={session.firm_name}>
            {session.firm_name}
          </strong>
          {me.firms.length > 1 && (
            <select
              aria-label="切换集团共享中心"
              value={session.firm_id ?? ''}
              disabled={busy || loading}
              onChange={(event) => {
                void navigate('/admin', { replace: true });
                void onSwitchFirm(event.target.value);
              }}
            >
              {me.firms.map((firm) => (
                <option key={firm.id} value={firm.id}>
                  {firm.name}
                </option>
              ))}
            </select>
          )}
        </div>

        {allowed && (
          <nav className="admin-nav" aria-label="管理后台导航">
            {navGroups.map((group) => (
              <div className="admin-nav-group" key={group}>
                <span className="admin-nav-label">{group}</span>
                {navItems
                  .filter((item) => item.group === group)
                  .map((item) => (
                    <button
                      key={item.key}
                      type="button"
                      className={item.active ? 'active' : ''}
                      aria-current={item.active ? 'page' : undefined}
                      disabled={busy}
                      onClick={() => go(item.path)}
                    >
                      {item.icon}
                      <span>{item.label}</span>
                    </button>
                  ))}
              </div>
            ))}
          </nav>
        )}

        <div className="admin-sidebar-foot">
          <span className="admin-sidebar-foot-mark">
            <ShieldCheck size={15} />
          </span>
          <p>
            企业权限独立校验
            <span>原始资料与操作历史保留</span>
          </p>
        </div>
      </aside>

      <div className="admin-workspace">
        <header className="admin-topbar">
          <div className="admin-topbar-left">
            <button
              className="admin-menu-button"
              type="button"
              aria-label={navOpen ? '关闭导航菜单' : '打开导航菜单'}
              aria-expanded={navOpen}
              aria-controls="admin-sidebar"
              onClick={() => setNavOpen((open) => !open)}
            >
              <Menu size={19} />
            </button>
            <div className="admin-breadcrumb" aria-label="当前位置">
              <span className="admin-breadcrumb-root">管理后台</span>
              <ChevronRight size={13} aria-hidden="true" />
              {section === 'company' ? (
                <>
                  <button type="button" disabled={busy} onClick={() => go('/admin/companies')}>
                    企业档案
                  </button>
                  <ChevronRight size={13} aria-hidden="true" />
                  <span className="is-current">企业详情</span>
                </>
              ) : (
                <span className="is-current">{pageTitle}</span>
              )}
            </div>
          </div>

          <div className="admin-topbar-right">
            <AccountIdentity session={session} me={me} administration />
            <span className="admin-topbar-divider" aria-hidden="true" />
            <button
              className="button secondary small admin-workbench-link"
              type="button"
              aria-label="共享财务工作台"
              title="共享财务工作台"
              disabled={busy}
              onClick={() => go('/workspace/home')}
            >
              <ArrowUpRight size={15} />
              <span>共享财务工作台</span>
            </button>
            <button
              className="icon-button admin-logout"
              type="button"
              aria-label="退出登录"
              title="退出登录"
              disabled={busy || loading}
              onClick={() => void onLogout()}
            >
              <LogOut size={17} />
            </button>
          </div>
        </header>

        {!allowed ? (
          <main className="admin-main">
            <EmptyState title="当前账号没有管理后台权限" icon={<ShieldCheck size={28} />}>
              请联系本事务所负责人授权。你仍可返回本人获授权的工作台。
            </EmptyState>
            <button
              className="button secondary"
              type="button"
              onClick={() => go('/workspace/home')}
            >
              返回工作台
            </button>
          </main>
        ) : section === 'overview' ? (
          <main className="admin-main admin-main-overview">
            <AdminOverview
              session={session}
              me={me}
              canCreate={me.permissions.create_company}
              busy={busy}
              onOpenCompany={(id) => go(`/admin/organizations/${encodeURIComponent(id)}`)}
              onNavigate={go}
              onCreate={() => setOverviewCreate(true)}
            />
          </main>
        ) : (
          <main className="admin-main">
            {section === 'operations' ? (
              <Suspense fallback={<p role="status">正在读取运行情况…</p>}>
                <AdminOperations key={session.scope_key} session={session} onNavigate={go} />
              </Suspense>
            ) : section === 'members' ? (
              <>
                <AdminHeading
                  title="共享中心人员与岗位分工"
                  description="按单位和账套核对岗位，办理人员交接和授权。"
                  action={
                    <button
                      className="button secondary small"
                      type="button"
                      disabled={busy}
                      onClick={() => go('/admin/roles')}
                    >
                      <ShieldCheck size={15} />
                      查看角色与权限
                    </button>
                  }
                />
                <AdminStaffing
                  key={session.scope_key}
                  session={session}
                  revision={staffRevision}
                  onNavigate={go}
                />
                <AdminMembers
                  onChanged={async () => refreshStaff((n) => n + 1)}
                  key={`firm:${session.scope_key}`}
                  session={session}
                  kind="firm"
                  onBusy={setBusy}
                />
              </>
            ) : section === 'roles' ? (
              <AdminRoles session={session} busy={busy} onNavigate={go} />
            ) : section === 'rules' ? (
              <>
                <AdminHeading
                  title="核算规则"
                  description="查看各单位适用的核算规则、版本和审批状态。"
                />
                <Suspense
                  fallback={
                    <div className="loading-block" role="status">
                      <Spinner />
                      正在载入核算规则…
                    </div>
                  }
                >
                  <FscRuleCenterPanel session={session} onNavigate={go} />
                </Suspense>
              </>
            ) : section === 'audit' ? (
              <>
                <AdminHeading
                  title="操作记录"
                  description="记录企业、人员和授权的变更，所有操作保留实际执行人。"
                />
                <AdminAudit
                  key={location.search}
                  initialCategory={
                    new URLSearchParams(location.search).get('category') ?? undefined
                  }
                  session={session}
                  firmManager={me.permissions.manage_firm === true}
                />
              </>
            ) : section === 'company' && companyId ? (
              <CompanyDetail
                key={`${session.scope_key}:${companyId}`}
                canCreateBook={me.permissions.create_book === true}
                session={session}
                companyId={companyId}
                firmManager={me.permissions.manage_firm === true}
                onBusy={setBusy}
                onBack={() => go('/admin/companies')}
                onWork={(period, bookId) => {
                  const target = new URLSearchParams({ company: companyId, period });
                  if (bookId) target.set('book', bookId);
                  go('/workspace/home?' + target);
                }}
              />
            ) : (
              <CompanyList
                session={session}
                canCreate={me.permissions.create_company}
                onBusy={setBusy}
                onOpen={(id) => go(`/admin/organizations/${encodeURIComponent(id)}`)}
              />
            )}
          </main>
        )}
      </div>

      {overviewCreate && (
        <CompanyForm
          session={session}
          onBusy={setBusy}
          onClose={() => setOverviewCreate(false)}
          onSaved={(company) => {
            setOverviewCreate(false);
            void navigate(`/admin/organizations/${encodeURIComponent(company.id)}?tab=overview`);
          }}
        />
      )}
    </div>
  );
}

function AdminHeading({
  title,
  description,
  action,
}: {
  title: string;
  description: string;
  action?: React.ReactNode;
}) {
  return (
    <div className="admin-heading">
      <div>
        <p className="eyebrow">系统与成员管理</p>
        <h1>{title}</h1>
        <p>{description}</p>
      </div>
      {action}
    </div>
  );
}

function CompanyList({
  session,
  canCreate,
  onBusy,
  onOpen,
}: {
  session: Session;
  canCreate: boolean;
  onBusy: (busy: boolean) => void;
  onOpen: (id: string) => void;
}) {
  const [searchParams, setSearchParams] = useSearchParams();
  const rawStatus = searchParams.get('status') ?? '';
  const taxIssue = canCreate && searchParams.get('tax_id_issue') === 'true';
  const status = rawStatus in companyStatusLabels ? rawStatus : '';
  const query = ((searchParams.get('q') ?? searchParams.get('search') ?? '') || '').trim();
  const rawOffset = Number(searchParams.get('offset') ?? '0');
  const offset = Number.isInteger(rawOffset) && rawOffset > 0 ? rawOffset : 0;
  const [search, setSearch] = useState(query);
  const [revision, setRevision] = useState(0);
  const [data, setData] = useState<{
    companies: AdminCompany[];
    total: number;
    limit: number;
    offset: number;
  }>();
  const [error, setError] = useState('');
  const [create, setCreate] = useState(false);
  const [createdName, setCreatedName] = useState('');
  const [loading, setLoading] = useState(true);

  const updateParams = (changes: Record<string, string | number | null>) => {
    const next = new URLSearchParams(searchParams);
    next.delete('search');
    for (const [key, value] of Object.entries(changes)) {
      if (value === null || value === '') next.delete(key);
      else next.set(key, String(value));
    }
    setSearchParams(next, { replace: true });
  };

  useEffect(() => {
    setSearch(query);
  }, [query]);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError('');
    setData(undefined);
    const params = new URLSearchParams({
      search: query,
      ...(taxIssue ? { tax_id_issue: 'true' } : {}),
      ...(status ? { status } : {}),
      limit: '25',
      offset: String(offset),
    });
    void api<NonNullable<typeof data>>(`/admin/companies?${params}`, session, {
      signal: controller.signal,
    })
      .then((value) => {
        if (!controller.signal.aborted) setData(value);
      })
      .catch((failure) => {
        if (!controller.signal.aborted) setError(errorMessage(failure));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [session, query, status, offset, revision, taxIssue]);

  const resetFilters = () => {
    setSearch('');
    updateParams({ q: null, status: null, offset: null, tax_id_issue: null });
  };

  const hasFilters = !!(query || status || search || taxIssue);

  return (
    <>
      <AdminHeading
        title="企业管理"
        description="集中管理企业档案、服务状态与访问范围。"
        action={
          canCreate && (
            <button className="button primary" type="button" onClick={() => setCreate(true)}>
              <Plus size={16} />
              新建企业
            </button>
          )
        }
      />
      <form
        className="admin-filters"
        role="search"
        aria-label="筛选企业"
        onSubmit={(event) => {
          event.preventDefault();
          updateParams({ q: search.trim(), status: status || null, offset: null });
        }}
      >
        <label className="admin-search">
          <Search size={17} />
          <input
            aria-label="搜索企业"
            placeholder={canCreate ? '搜索企业名称或税号' : '搜索企业名称'}
            value={search}
            maxLength={120}
            onChange={(event) => setSearch(event.target.value)}
          />
        </label>
        <select
          aria-label="企业状态"
          value={status}
          onChange={(event) => {
            updateParams({
              q: search.trim(),
              status: event.target.value || null,
              offset: null,
            });
          }}
        >
          <option value="">全部状态</option>
          {Object.entries(companyStatusLabels).map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
        {canCreate && (
          <label className="admin-checkbox">
            <input
              type="checkbox"
              checked={taxIssue}
              onChange={(event) =>
                updateParams({
                  tax_id_issue: event.target.checked ? 'true' : null,
                  q: search.trim(),
                  offset: null,
                })
              }
            />
            只看税号异常
          </label>
        )}
        <button className="button secondary" type="submit">
          查询
        </button>
        {hasFilters && (
          <button className="admin-filter-reset" type="button" onClick={resetFilters}>
            重置
          </button>
        )}
        <button
          className="icon-button"
          type="button"
          aria-label="刷新企业列表"
          onClick={() => setRevision((value) => value + 1)}
        >
          <RefreshCw size={16} />
        </button>
      </form>
      {createdName && (
        <p className="form-success" role="status">
          「{createdName}」已创建，点击企业进入人员与权限配置。
        </p>
      )}
      {error && (
        <p className="form-error" role="alert">
          {error}
        </p>
      )}
      {loading ? (
        <div className="admin-table-card">
          <div className="admin-table-loading loading-block" role="status">
            <Spinner />
            正在读取企业…
          </div>
        </div>
      ) : data?.companies.length ? (
        <>
          <div className="admin-table-card">
            <div className="admin-table-caption">
              <div>
                <strong>企业列表</strong>
                <span>共 {data.total} 家</span>
              </div>
              {query && <span className="admin-table-query">搜索“{query}”</span>}
            </div>
            <div className="admin-table-scroll">
              <table className="admin-company-table">
                <caption className="admin-sr-only">企业列表，共 {data.total} 家</caption>
                <thead>
                  <tr>
                    <th scope="col">企业名称</th>
                    <th scope="col">服务状态</th>
                    <th scope="col">成员</th>
                    <th scope="col">账套</th>
                    <th scope="col">
                      <span className="admin-sr-only">操作</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {data.companies.map((company) => (
                    <tr
                      className="admin-company-card"
                      key={company.id}
                      onClick={() => onOpen(company.id)}
                    >
                      <td className="admin-company-cell-main">
                        <span className="admin-company-icon">
                          <Building2 size={19} />
                        </span>
                        <span className="admin-company-name">
                          <button
                            type="button"
                            className="admin-company-link"
                            onClick={(event) => {
                              event.stopPropagation();
                              onOpen(company.id);
                            }}
                          >
                            {company.name}
                          </button>
                          <span>
                            {company.tax_id_needs_review
                              ? '税号含掩码，待核实'
                              : company.tax_id || '尚未填写税号'}
                          </span>
                        </span>
                      </td>
                      <td className="admin-company-cell-status" data-label="服务状态">
                        <CompanyStatusBadge status={company.status} />
                      </td>
                      <td className="admin-company-cell-number" data-label="成员">
                        <strong>{company.member_count}</strong>
                        <span>位成员</span>
                      </td>
                      <td className="admin-company-cell-number" data-label="账套">
                        <strong>{company.book_count}</strong>
                        <span>个账套</span>
                      </td>
                      <td className="admin-company-cell-action">
                        <span className="admin-row-action">
                          查看详情
                          <ChevronRight size={16} />
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
          <PageControls
            label="企业"
            busy={loading}
            page={{ ...data, has_more: data.offset + data.limit < data.total }}
            onPage={(nextOffset) => updateParams({ offset: nextOffset || null })}
          />
        </>
      ) : (
        !error && (
          <div className="admin-table-empty">
            <EmptyState title="没有符合条件的企业">
              {query || status
                ? '请调整搜索关键词或筛选条件，或点击“重置”查看全部企业。'
                : canCreate
                  ? '新建企业后，可以开通员工账号并分配账套权限。'
                  : '当前没有可管理企业，请联系事务所负责人。'}
            </EmptyState>
          </div>
        )
      )}
      {create && (
        <CompanyForm
          session={session}
          onBusy={onBusy}
          onClose={() => setCreate(false)}
          onSaved={(company) => {
            setCreate(false);
            setCreatedName(company.name);
            setSearch(company.name);
            updateParams({ q: company.name, status: null, offset: null });
            setRevision((value) => value + 1);
          }}
        />
      )}
    </>
  );
}

const detailTabs = [
  'overview',
  'members',
  'departments',
  'books',
  'workflow',
  'sources',
  'templates',
  'ai',
  'audit',
] as const;
type DetailTab = (typeof detailTabs)[number];

function CompanyDetail({
  session,
  companyId,
  firmManager,
  canCreateBook,
  onBusy,
  onBack,
  onWork,
}: {
  session: Session;
  companyId: string;
  firmManager: boolean;
  canCreateBook: boolean;
  onBusy: (busy: boolean) => void;
  onBack: () => void;
  onWork: (period: string, bookId: string) => void;
}) {
  const location = useLocation();
  const navigate = useNavigate();
  const query = new URLSearchParams(location.search);
  const managerTab = (key: string | null) => key === 'sources' || key === 'templates';
  const requestedTab = !firmManager && managerTab(query.get('tab')) ? null : query.get('tab');
  const { period, requestedBook } = readAssignmentScope(query);
  const [creatingBook, setCreatingBook] = useState(false);
  const [checkRevision, setCheckRevision] = useState(0);
  const [lastCheck, setLastCheck] = useState<import('./AdminOnboarding').CompanyOnboarding | null>(
    null,
  );
  const currentCheck =
    lastCheck?.company_id === companyId && lastCheck.period === period ? lastCheck : null;
  const detailRevision = useRef(0);
  const initialTab: DetailTab =
    requestedTab === 'setup'
      ? 'overview'
      : detailTabs.includes(requestedTab as DetailTab)
        ? (requestedTab as DetailTab)
        : 'overview';
  const [detail, setDetail] = useState<AdminCompanyDetail>();
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [tab, setTab] = useState<DetailTab>(initialTab);
  useEffect(() => {
    setTab(initialTab);
    setRevealedTaxId('');
  }, [initialTab, companyId]);
  const assignment = detail
    ? bookAssignment(detail, companyId, period, requestedBook)
    : { books: [], bookId: '' };
  function changeTab(
    value: DetailTab,
    month = query.get('period'),
    selected = requestedBook,
    replace = true,
  ) {
    const target = new URLSearchParams({ tab: value });
    if (month || selected || value === 'books') target.set('period', checkPeriod(month ?? period));
    if (selected && month === period) target.set('book_id', selected);
    setTab(value);
    void navigate({ pathname: location.pathname, search: '?' + target }, { replace });
  }
  function openWork() {
    if (detail?.company.status !== 'active') return;
    onWork(period, assignment.bookId);
  }
  const [edit, setEdit] = useState(false);
  const [targetStatus, setTargetStatus] = useState<CompanyStatus>();
  const [revealedTaxId, setRevealedTaxId] = useState('');
  useEffect(() => {
    if (!revealedTaxId) return;
    const timer = window.setTimeout(() => setRevealedTaxId(''), 30_000);
    return () => window.clearTimeout(timer);
  }, [revealedTaxId]);
  const [revealBusy, setRevealBusy] = useState(false);
  const [busy, setBusy] = useState(false);
  const changedBusy = useCallback(
    (value: boolean) => {
      setBusy(value);
      onBusy(value);
    },
    [onBusy],
  );
  useEffect(() => () => onBusy(false), [onBusy]);
  const reload = useCallback(
    async (signal?: AbortSignal) => {
      const request = ++detailRevision.current;
      const value = await api<AdminCompanyDetail>(
        `/admin/companies/${encodeURIComponent(companyId)}`,
        session,
        { signal },
      );
      if (!signal?.aborted && request === detailRevision.current) {
        if (value.company.id !== companyId) throw new Error('企业资料不匹配，请重新加载。');
        setRevealedTaxId('');
        setDetail(value);
        setError('');
        setLoading(false);
      }
    },
    [companyId, session],
  );
  useEffect(() => {
    const controller = new AbortController();
    void reload(controller.signal).catch((failure) => {
      if (!controller.signal.aborted) {
        setError(errorMessage(failure));
        setLoading(false);
      }
    });
    return () => controller.abort();
  }, [reload]);
  function refreshDetail() {
    void reload().catch((failure) => setError(errorMessage(failure)));
  }
  async function createBook(name: string, month: string, targetId: string) {
    if (
      busy ||
      !canCreateBook ||
      detail?.company.status !== 'active' ||
      month !== period ||
      targetId !== companyId ||
      assignment.books.length
    ) {
      throw new Error('当前企业或账期已变更，请重新检查后开账。');
    }
    changedBusy(true);
    try {
      const created = await api<Book>('/books', session, {
        method: 'POST',
        body: { name, period, company_id: companyId },
      });
      setCreatingBook(false);
      if (
        !created.id ||
        created.period !== period ||
        (created.company_id && created.company_id !== companyId)
      ) {
        setError('新账套与企业或月份不匹配，请重新加载核对。');
        refreshDetail();
        return;
      }
      setDetail({ ...detail, books: [...detail.books, created] });
      changeTab('books', period, created.id);
      refreshDetail();
    } finally {
      changedBusy(false);
    }
  }
  async function revealTaxId() {
    setRevealBusy(true);
    try {
      const value = await api<{ company_id: string; tax_id: string }>(
        `/admin/companies/${encodeURIComponent(companyId)}/sensitive`,
        session,
      );
      if (value.company_id !== companyId) throw new Error('企业资料不匹配，请重新加载。');
      setRevealedTaxId(value.tax_id);
      setError('');
    } catch (failure) {
      setError(errorMessage(failure));
    } finally {
      setRevealBusy(false);
    }
  }
  const pendingTotal = detail
    ? Object.values(detail.pending_counts).reduce((sum, value) => sum + value, 0)
    : 0;
  return (
    <>
      <button className="text-button admin-back admin-detail-back" disabled={busy} onClick={onBack}>
        <ArrowLeft size={15} />
        企业列表
      </button>
      {error && (
        <p className="form-error" role="alert">
          {error}
          <button
            className="text-button"
            onClick={() => void reload().catch((failure) => setError(errorMessage(failure)))}
          >
            重新加载
          </button>
        </p>
      )}
      {loading ? (
        <div className="loading-block">
          <Spinner />
          正在读取企业管理资料…
        </div>
      ) : (
        detail && (
          <>
            <section
              className="admin-card admin-detail-header"
              aria-labelledby="admin-company-title"
            >
              <div className="admin-detail-identity">
                <span className="admin-detail-company-icon" aria-hidden="true">
                  <Building2 size={22} />
                </span>
                <div>
                  <div className="admin-detail-title-row">
                    <h1 id="admin-company-title">{detail.company.name}</h1>
                    <CompanyStatusBadge status={detail.company.status} />
                  </div>
                  <p>
                    {detail.company.status !== 'active'
                      ? '单位已暂停或归档'
                      : tab !== 'overview' || !currentCheck
                        ? '请在概览检查本月开通条件。进入工作台仍需核对业务权限。'
                        : !currentCheck.can_start
                          ? '开通条件待补齐，进入工作台可核对资料和配置。'
                          : !currentCheck.ready
                            ? '请在工作台完成首单试办，再核对开通结果。'
                            : '已通过本月开通检查，按岗位权限办理。'}
                  </p>
                </div>
              </div>
              <div className="admin-inline-actions admin-detail-actions">
                <button
                  className="button secondary"
                  disabled={busy || revealBusy}
                  onClick={() => {
                    setRevealedTaxId('');
                    setEdit(true);
                  }}
                >
                  修改企业资料
                </button>
                <button
                  className="button primary"
                  disabled={busy || detail.company.status !== 'active'}
                  onClick={openWork}
                >
                  <ArrowUpRight size={16} />
                  进入工作台
                </button>
                <button
                  className="icon-button"
                  aria-label="刷新企业详情"
                  disabled={busy}
                  onClick={() => {
                    refreshDetail();
                    setCheckRevision((n) => n + 1);
                  }}
                >
                  <RefreshCw size={16} />
                </button>
              </div>
            </section>
            {detail.company.status !== 'active' && (
              <p className="admin-info admin-detail-notice" role="status">
                此企业已{detail.company.status === 'archived' ? '归档' : '暂停'}
                。业务处理与授权变更已停止，原始资料和操作历史继续保留。
              </p>
            )}
            <div className="admin-detail-tabs" role="tablist" aria-label="企业管理内容">
              {(
                [
                  ['overview', '概览'],
                  ['members', '人员与权限'],
                  ['departments', '部门与审批'],
                  ['books', '账套分工'],
                  ['sources', '数据来源'],
                  ['templates', '核算模板'],
                  ['workflow', '流程编排'],
                  ['ai', firmManager ? 'AI用量与控制' : '智能识别与隐私'],
                  ['audit', '操作记录'],
                ] as const
              )
                .filter(([key]) => firmManager || !managerTab(key))
                .map(([key, label]) => (
                  <button
                    key={key}
                    role="tab"
                    id={`admin-tab-${key}`}
                    aria-controls="admin-detail-panel"
                    aria-selected={tab === key}
                    disabled={busy}
                    onClick={() => changeTab(key)}
                  >
                    {label}
                  </button>
                ))}
            </div>
            {tab === 'overview' ? (
              <div
                className="admin-detail-overview"
                id="admin-detail-panel"
                role="tabpanel"
                aria-labelledby="admin-tab-overview"
              >
                <section
                  className="admin-card admin-detail-facts"
                  aria-labelledby="company-facts-title"
                >
                  <div className="admin-card-head">
                    <div>
                      <h2 id="company-facts-title">企业信息</h2>
                      <p>企业基础资料与当前服务状态。</p>
                    </div>
                    <span className="admin-card-count">基础资料</span>
                  </div>
                  <div className="admin-detail-table-wrap">
                    <table className="admin-detail-table admin-detail-facts-table">
                      <tbody>
                        <tr>
                          <th scope="row">企业名称</th>
                          <td>
                            <strong className="admin-detail-company-name">
                              {detail.company.name}
                            </strong>
                          </td>
                          <th scope="row">服务状态</th>
                          <td>
                            <CompanyStatusBadge status={detail.company.status} />
                          </td>
                        </tr>
                        <tr>
                          <th scope="row">统一社会信用代码</th>
                          <td>
                            <div className="admin-detail-tax">
                              <code className="admin-tax-value">
                                {revealedTaxId || detail.company.tax_id || '尚未填写'}
                              </code>
                              {firmManager && detail.company.tax_id_needs_review ? (
                                <span className="field-help">
                                  税号含掩码，请核对原件后修改企业资料。
                                </span>
                              ) : (
                                firmManager &&
                                detail.company.tax_id && (
                                  <button
                                    className="text-button admin-detail-reveal"
                                    disabled={busy || revealBusy}
                                    onClick={() => {
                                      if (revealedTaxId) setRevealedTaxId('');
                                      else void revealTaxId();
                                    }}
                                  >
                                    {revealedTaxId ? <EyeOff size={14} /> : <Eye size={14} />}
                                    {revealedTaxId ? '隐藏完整税号' : '显示完整税号'}
                                  </button>
                                )
                              )}
                            </div>
                          </td>
                          <th scope="row">待处理工作</th>
                          <td>
                            <span
                              className={`admin-detail-pending${
                                pendingTotal > 0 ? ' is-pending' : ''
                              }`}
                            >
                              {pendingTotal} 项
                            </span>
                          </td>
                        </tr>
                        <tr>
                          <th scope="row">企业成员</th>
                          <td>
                            <strong className="admin-detail-number">{detail.members.length}</strong>
                            <span className="admin-detail-unit">位成员</span>
                          </td>
                          <th scope="row">部门与账套</th>
                          <td>
                            <strong className="admin-detail-number">
                              {detail.departments.length}
                            </strong>
                            <span className="admin-detail-unit">个部门</span>
                            <span className="admin-detail-dot" aria-hidden="true">
                              ·
                            </span>
                            <strong className="admin-detail-number">{detail.books.length}</strong>
                            <span className="admin-detail-unit">个账套</span>
                          </td>
                        </tr>
                      </tbody>
                    </table>
                  </div>
                </section>
                <Suspense
                  fallback={
                    <div className="admin-card admin-detail-onboarding-loading">
                      <div className="loading-block">
                        <Spinner />
                        正在打开开通清单…
                      </div>
                    </div>
                  }
                >
                  <AdminOnboarding
                    key={`${companyId}:${detail.company.status}:${detail.company.version}:${checkRevision}`}
                    session={session}
                    companyId={companyId}
                    active={detail.company.status === 'active'}
                    period={period}
                    onPeriod={(month) => changeTab('overview', month, '')}
                    books={assignment.books}
                    onPick={(id) => changeTab('books', period, id, false)}
                    canCreateBook={canCreateBook}
                    onRefresh={refreshDetail}
                    onCheck={setLastCheck}
                    onBusy={changedBusy}
                    onCreate={() => setCreatingBook(true)}
                    onOpen={(target) => {
                      if (target === 'company') setEdit(true);
                      else if (target === 'work') {
                        if (assignment.bookId) openWork();
                        else changeTab('books', period, requestedBook, false);
                      } else changeTab(target, period, requestedBook, false);
                    }}
                  />
                </Suspense>
                {detail.company.can_change_status && (
                  <section
                    className="admin-card admin-danger-zone"
                    aria-labelledby="company-danger-title"
                  >
                    <div className="admin-danger-head">
                      <span className="admin-danger-icon" aria-hidden="true">
                        <ShieldAlert size={17} />
                      </span>
                      <div>
                        <h2 id="company-danger-title">危险操作</h2>
                        <p>以下操作会改变企业访问权限或业务处理状态，请确认影响并填写操作原因。</p>
                      </div>
                    </div>
                    <div className="admin-danger-rows">
                      {detail.company.status === 'active' ? (
                        <div className="admin-danger-row">
                          <div>
                            <strong>暂停企业服务</strong>
                            <p>
                              暂停业务访问和后台处理；企业资料与历史记录会继续保留，可随时恢复服务。
                            </p>
                          </div>
                          <button
                            className="button admin-danger-button"
                            disabled={busy}
                            onClick={() => setTargetStatus('suspended')}
                          >
                            暂停服务
                          </button>
                        </div>
                      ) : (
                        <div className="admin-danger-row">
                          <div>
                            <strong>恢复企业服务</strong>
                            <p>恢复成员访问、业务处理与授权变更，历史资料保持不变。</p>
                          </div>
                          <button
                            className="button admin-danger-button"
                            disabled={busy}
                            onClick={() => setTargetStatus('active')}
                          >
                            恢复服务
                          </button>
                        </div>
                      )}
                      {detail.company.status !== 'archived' && (
                        <div className="admin-danger-row">
                          <div>
                            <strong>归档企业</strong>
                            <p>归档后停止全部业务处理与授权变更，仅保留资料查询与审计记录。</p>
                          </div>
                          <button
                            className="button admin-danger-button admin-danger-archive"
                            disabled={busy}
                            onClick={() => setTargetStatus('archived')}
                          >
                            归档企业
                          </button>
                        </div>
                      )}
                    </div>
                  </section>
                )}
              </div>
            ) : (
              <section
                className="admin-panel admin-detail-panel"
                id="admin-detail-panel"
                role="tabpanel"
                aria-labelledby={`admin-tab-${tab}`}
              >
                {firmManager && (tab === 'sources' || tab === 'templates') ? (
                  <Suspense fallback={<p role="status">正在读取设置…</p>}>
                    {tab === 'templates' && (
                      <div className="admin-shortcuts" aria-label="账套配置">
                        {assignment.bookId ? (
                          Object.entries({
                            tree: '会计科目',
                            aux: '辅助核算',
                            map: '科目映射',
                            templates: '凭证模板',
                          }).map(([desk, title]) => (
                            <button
                              key={desk}
                              disabled={busy}
                              type="button"
                              onClick={() =>
                                void navigate(
                                  '/workspace/catalog?' +
                                    new URLSearchParams({
                                      book: assignment.bookId,
                                      company: companyId,
                                      period,
                                      desk,
                                    }),
                                )
                              }
                            >
                              {title}
                            </button>
                          ))
                        ) : (
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => changeTab('books', period, '')}
                          >
                            选择账套后核对科目和凭证模板
                          </button>
                        )}
                      </div>
                    )}
                    <AdminSettings
                      key={[session.scope_key, companyId, tab, period].join(':')}
                      session={session}
                      companyId={companyId}
                      period={period}
                      tab={tab}
                      onBusy={changedBusy}
                      onMonth={(value) => changeTab(tab, value, '')}
                    />
                  </Suspense>
                ) : tab === 'audit' ? (
                  <AdminAudit session={session} companyId={companyId} firmManager={firmManager} />
                ) : tab === 'workflow' ? (
                  <Suspense
                    fallback={
                      <div className="loading-block">
                        <Spinner />
                        正在打开流程编排中台…
                      </div>
                    }
                  >
                    <WorkflowStudioPanel
                      key={`${session.scope_key}:${companyId}`}
                      session={session}
                      companyId={companyId}
                      companyName={detail.company.name}
                      onBusy={changedBusy}
                      onAudit={() => changeTab('audit')}
                    />
                  </Suspense>
                ) : tab === 'ai' ? (
                  <Suspense
                    fallback={
                      <div className="loading-block">
                        <Spinner />
                        正在打开企业AI控制…
                      </div>
                    }
                  >
                    <AdminAIControls
                      initialPeriod={period}
                      key={`${session.scope_key}:${companyId}:${period}`}
                      session={session}
                      companyId={companyId}
                      companyName={detail.company.name}
                      firmManager={firmManager}
                      onBusy={changedBusy}
                      onAudit={() => changeTab('audit')}
                    />
                  </Suspense>
                ) : tab === 'departments' ? (
                  detail.company.status === 'active' ? (
                    <BusinessOrganization
                      key={companyId}
                      session={session}
                      companies={[detail.company]}
                      onChanged={reload}
                      onBusyChange={changedBusy}
                    />
                  ) : (
                    <div>
                      {detail.departments.map((department) => (
                        <p key={department.id}>{department.name}</p>
                      ))}
                      {!detail.departments.length && <p className="field-help">尚未建立部门。</p>}
                    </div>
                  )
                ) : (
                  <>
                    {tab === 'books' && (
                      <div className="admin-inline-actions">
                        <label>
                          分工月份
                          <input
                            type="month"
                            aria-label="分工月份"
                            min="2000-01"
                            max="2099-12"
                            value={period}
                            disabled={busy}
                            onChange={(event) => {
                              if (event.target.validity.valid && event.target.value)
                                changeTab('books', event.target.value, '');
                            }}
                          />
                        </label>
                        <button
                          className="text-button"
                          disabled={busy}
                          onClick={() => changeTab('overview')}
                        >
                          返回开通清单
                        </button>
                      </div>
                    )}
                    {tab === 'books' &&
                      detail.company.status === 'active' &&
                      requestedBook &&
                      !assignment.bookId && (
                        <p className="form-warning" role="status">
                          指定账套不在本企业当月可用范围内，请核对企业、月份及账套授权。
                        </p>
                      )}
                    {tab === 'books' && detail.company.status !== 'active' ? (
                      <p className="field-help">恢复企业服务后可以管理账套分工。</p>
                    ) : tab === 'books' && !assignment.books.length ? (
                      <MissingBook
                        period={period}
                        canCreate={canCreateBook}
                        onCreate={() => setCreatingBook(true)}
                      />
                    ) : (
                      <AdminMembers
                        key={`${companyId}:${tab}:${detail.company.status}:${period}:${assignment.bookId}`}
                        session={session}
                        kind={tab === 'books' ? 'book' : 'company'}
                        company={detail.company}
                        departments={detail.departments}
                        books={assignment.books}
                        selectedBookId={assignment.bookId}
                        onBookChange={(id) => changeTab('books', period, id)}
                        onBusy={changedBusy}
                        onChanged={reload}
                        disabled={detail.company.status !== 'active'}
                        initialMembers={detail.members}
                      />
                    )}
                  </>
                )}
              </section>
            )}
            {creatingBook && canCreateBook && detail.company.status === 'active' && (
              <Suspense fallback={<p role="status">正在载入开账表单…</p>}>
                <NewBookModal
                  key={`${companyId}:${period}`}
                  session={session}
                  canCreateCompany={false}
                  setup={{ companyId, companyName: detail.company.name, period }}
                  busy={busy}
                  onClose={() => setCreatingBook(false)}
                  onSubmit={createBook}
                />
              </Suspense>
            )}
            {edit && (
              <CompanyForm
                session={session}
                company={detail.company}
                onBusy={changedBusy}
                onClose={() => setEdit(false)}
                onSaved={(company) => {
                  setRevealedTaxId('');
                  setDetail({ ...detail, company });
                  setEdit(false);
                }}
              />
            )}
            {targetStatus && (
              <CompanyStatusForm
                session={session}
                company={detail.company}
                target={targetStatus}
                pending={detail.pending_counts}
                onBusy={changedBusy}
                onClose={() => setTargetStatus(undefined)}
                onSaved={(company) => {
                  detailRevision.current++;
                  setDetail({ ...detail, company });
                  setTargetStatus(undefined);
                  refreshDetail();
                }}
              />
            )}
          </>
        )
      )}
    </>
  );
}

function CompanyForm({
  session,
  company,
  onBusy,
  onClose,
  onSaved,
}: {
  session: Session;
  company?: AdminCompany;
  onBusy: (value: boolean) => void;
  onClose: () => void;
  onSaved: (company: AdminCompany) => void;
}) {
  const [name, setName] = useState(company?.name ?? '');
  const [taxId, setTaxId] = useState('');
  const [taxAction, setTaxAction] = useState<TaxIdAction>('keep');
  const [confirmed, setConfirmed] = useState(false);
  const taxCommand = company ? taxIdCommand(taxAction, taxId, confirmed) : { tax_id: taxId.trim() };
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => () => onBusy(false), [onBusy]);
  async function submit() {
    if (busy || !taxCommand) return;
    setBusy(true);
    onBusy(true);
    setError('');
    try {
      const result = await api<AdminCompany>(
        company ? `/admin/companies/${encodeURIComponent(company.id)}` : '/companies',
        session,
        {
          method: company ? 'PATCH' : 'POST',
          body: {
            name: name.trim(),
            ...taxCommand,
            ...(company ? { reason: reason.trim(), expected_version: company.version } : {}),
          },
        },
      );
      onSaved(result);
    } catch (failure) {
      setError(errorMessage(failure));
    } finally {
      setBusy(false);
      onBusy(false);
    }
  }
  return (
    <Modal
      title={company ? '修改企业资料' : '新建企业'}
      subtitle="每家企业独立管理人员、资料与账套。"
      busy={busy}
      error={error}
      onClose={onClose}
    >
      <form
        className="admin-form"
        onSubmit={(event) => {
          event.preventDefault();
          void submit();
        }}
      >
        <label>
          企业名称
          <input
            value={name}
            maxLength={120}
            required
            disabled={busy}
            onChange={(event) => setName(event.target.value)}
          />
        </label>
        {company?.can_change_tax_id && (
          <label>
            税号处理
            <select
              value={taxAction}
              disabled={busy}
              onChange={(event) => {
                setTaxAction(event.target.value as TaxIdAction);
                setConfirmed(false);
                setTaxId('');
              }}
            >
              <option value="keep">保留原税号</option>
              <option value="replace">填写新税号</option>
              {company.tax_id && <option value="clear">清空税号</option>}
            </select>
          </label>
        )}
        {(!company || taxAction === 'replace') && (
          <label>
            统一社会信用代码／税号
            <input
              value={taxId}
              maxLength={30}
              autoComplete="off"
              required={!!company}
              disabled={busy}
              onChange={(event) => {
                setTaxId(event.target.value);
                setConfirmed(false);
              }}
            />
          </label>
        )}
        {company && taxAction !== 'keep' && (
          <>
            {taxAction === 'replace' && !!taxId.trim() && !taxIdCommand('replace', taxId, true) && (
              <p role="alert" className="form-error">
                税号不能包含掩码，请核对原件。
              </p>
            )}
            <label className="admin-checkbox">
              <input
                type="checkbox"
                checked={confirmed}
                disabled={busy}
                onChange={(event) => setConfirmed(event.target.checked)}
              />
              {taxAction === 'clear'
                ? `确认清空「${company.name}」的税号`
                : `已核对原件，确认修改「${company.name}」的税号`}
            </label>
          </>
        )}
        {company && (
          <label>
            修改原因
            <textarea
              value={reason}
              required
              minLength={2}
              maxLength={500}
              disabled={busy}
              onChange={(event) => setReason(event.target.value)}
            />
          </label>
        )}
        {error && company && (
          <p className="field-help">如提示版本已变化，请关闭弹窗并重新加载企业详情，再提交修改。</p>
        )}
        <div className="admin-form-actions">
          <button className="button secondary" type="button" disabled={busy} onClick={onClose}>
            取消
          </button>
          <button
            className="button primary"
            disabled={
              busy || !taxCommand || !name.trim() || (!!company && reason.trim().length < 2)
            }
          >
            {busy && <Spinner />}
            {company ? '保存修改' : '创建企业'}
          </button>
        </div>
      </form>
    </Modal>
  );
}

function CompanyStatusForm({
  session,
  company,
  target,
  pending,
  onBusy,
  onClose,
  onSaved,
}: {
  session: Session;
  company: AdminCompany;
  target: CompanyStatus;
  pending: Record<string, number>;
  onBusy: (value: boolean) => void;
  onClose: () => void;
  onSaved: (company: AdminCompany) => void;
}) {
  const [reason, setReason] = useState('');
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const title =
    target === 'active' ? '恢复企业服务' : target === 'archived' ? '归档企业' : '暂停企业服务';
  useEffect(() => () => onBusy(false), [onBusy]);
  async function submit() {
    if (busy) return;
    setBusy(true);
    onBusy(true);
    setError('');
    try {
      const result = await api<AdminCompany>(
        `/admin/companies/${encodeURIComponent(company.id)}/status`,
        session,
        {
          method: 'POST',
          body: { status: target, reason: reason.trim(), expected_version: company.version },
        },
      );
      onSaved(result);
    } catch (failure) {
      setError(errorMessage(failure));
    } finally {
      setBusy(false);
      onBusy(false);
    }
  }
  const count = Object.values(pending).reduce((sum, value) => sum + value, 0);
  return (
    <Modal title={title} subtitle={company.name} busy={busy} error={error} onClose={onClose}>
      <form
        className="admin-form"
        onSubmit={(event) => {
          event.preventDefault();
          void submit();
        }}
      >
        <p className="admin-info">
          {target === 'active'
            ? '恢复后按现有授权开放业务访问。请确认成员和账套授权仍然适用。'
            : '停止该企业业务访问及后台处理，保留历史账务、原始附件和审计记录。'}
          {count > 0 && ` 当前还有 ${count} 项待处理工作，请安排交接。`}
        </p>
        <label>
          操作原因
          <textarea
            value={reason}
            required
            minLength={2}
            maxLength={500}
            disabled={busy}
            onChange={(event) => setReason(event.target.value)}
          />
        </label>
        <label className="admin-checkbox">
          <input
            type="checkbox"
            checked={confirmed}
            disabled={busy}
            onChange={(event) => setConfirmed(event.target.checked)}
          />
          我确认对「{company.name}」执行此操作。
        </label>
        <div className="admin-form-actions">
          <button className="button secondary" type="button" disabled={busy} onClick={onClose}>
            取消
          </button>
          <button
            className="button primary"
            disabled={busy || !confirmed || reason.trim().length < 2}
          >
            {busy && <Spinner />}
            {title}
          </button>
        </div>
      </form>
    </Modal>
  );
}
