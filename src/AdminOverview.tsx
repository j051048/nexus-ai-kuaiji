import { AdminStaffing } from './AdminStaffing';
import { useEffect, useState } from 'react';
import {
  AlertTriangle,
  Archive,
  ArrowRight,
  Building2,
  CheckCircle2,
  ChevronRight,
  CirclePause,
  History,
  Plus,
  RefreshCw,
  SlidersHorizontal,
  Users,
} from 'lucide-react';
import { api, errorMessage } from './api';
import { auditActionLabel } from './AdminAudit';
import type { Session, Me } from './types';
import {
  companyStatusLabels,
  type AdminAuditEvent,
  type AdminCompany,
  type AdminPage,
  type CompanyStatus,
} from './admin-types';

interface OverviewCounts {
  all: number;
  active: number;
  suspended: number;
  archived: number;
}

interface OverviewData {
  counts: OverviewCounts;
  companies: AdminCompany[];
}

interface AuditData {
  events: AdminAuditEvent[];
  total: number;
  limit: number;
  offset: number;
}

const statuses: CompanyStatus[] = ['active', 'suspended', 'archived'];

function share(value: number, total: number) {
  return total > 0 ? Math.round((value / total) * 100) : 0;
}

function shortTime(value: string) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  const pad = (part: number) => String(part).padStart(2, '0');
  return `${date.getMonth() + 1}月${date.getDate()}日 ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

export function CompanyStatusBadge({ status }: { status: CompanyStatus }) {
  return (
    <span className={`admin-status ${status}`}>
      <span className="admin-status-dot" aria-hidden="true" />
      {companyStatusLabels[status]}
    </span>
  );
}

export function AdminOverview({
  session,
  me,
  canCreate,
  busy,
  onOpenCompany,
  onNavigate,
  onCreate,
}: {
  session: Session;
  me: Me;
  canCreate: boolean;
  busy: boolean;
  onOpenCompany: (id: string) => void;
  onNavigate: (path: string) => void;
  onCreate: () => void;
}) {
  const [data, setData] = useState<OverviewData>();
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [audit, setAudit] = useState<AuditData>();
  const [auditError, setAuditError] = useState('');
  const [auditLoading, setAuditLoading] = useState(true);
  const [revision, setRevision] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError('');
    const load = (path: string) =>
      api<AdminPage<AdminCompany>>(path, session, { signal: controller.signal });
    void Promise.all([
      load('/admin/companies?limit=1').then((value) => value.total),
      load('/admin/companies?limit=1&status=active').then((value) => value.total),
      load('/admin/companies?limit=1&status=suspended').then((value) => value.total),
      load('/admin/companies?limit=1&status=archived').then((value) => value.total),
      load('/admin/companies?limit=5'),
    ] as const)
      .then(([all, active, suspended, archived, list]) => {
        if (controller.signal.aborted) return;
        setData({
          counts: { all, active, suspended, archived },
          companies: list.companies ?? [],
        });
      })
      .catch((failure) => {
        if (!controller.signal.aborted) setError(errorMessage(failure));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [session, revision]);

  useEffect(() => {
    const controller = new AbortController();
    setAuditLoading(true);
    setAuditError('');
    void api<AuditData>('/admin/audit?limit=5', session, { signal: controller.signal })
      .then((value) => {
        if (!controller.signal.aborted) setAudit(value);
      })
      .catch((failure) => {
        if (controller.signal.aborted) return;
        setAudit(undefined);
        setAuditError(errorMessage(failure));
      })
      .finally(() => {
        if (!controller.signal.aborted) setAuditLoading(false);
      });
    return () => controller.abort();
  }, [session, revision]);

  const counts = data?.counts;
  const total = counts?.all ?? 0;
  const refresh = () => setRevision((value) => value + 1);
  const metrics = [
    {
      key: 'all',
      label: '企业总数',
      value: counts?.all ?? 0,
      hint: total > 0 ? '纳入当前共享中心统一管理' : '等待接入第一家企业',
      tone: 'blue',
      icon: <Building2 size={19} />,
      path: '/admin/companies',
    },
    {
      key: 'active',
      label: '正常服务',
      value: counts?.active ?? 0,
      hint: total > 0 ? `占全部企业 ${share(counts?.active ?? 0, total)}%` : '暂无服务中企业',
      tone: 'green',
      icon: <CheckCircle2 size={19} />,
      path: '/admin/companies?status=active',
    },
    {
      key: 'suspended',
      label: '暂停服务',
      value: counts?.suspended ?? 0,
      hint: (counts?.suspended ?? 0) > 0 ? '请核对恢复条件与负责人' : '当前没有暂停企业',
      tone: 'amber',
      icon: <CirclePause size={19} />,
      path: '/admin/companies?status=suspended',
    },
    {
      key: 'archived',
      label: '已归档',
      value: counts?.archived ?? 0,
      hint: '原始资料与操作历史继续保留',
      tone: 'slate',
      icon: <Archive size={19} />,
      path: '/admin/companies?status=archived',
    },
  ];
  const quickActions = [
    ...(canCreate
      ? [
          {
            key: 'create',
            label: '新建企业',
            description: '开通企业档案与账套',
            tone: 'blue',
            icon: <Plus size={16} />,
            onClick: onCreate,
          },
        ]
      : []),
    ...(me.permissions.manage_firm
      ? [
          {
            key: 'members',
            label: '共享中心人员',
            description: '维护成员与职责分工',
            tone: 'green',
            icon: <Users size={16} />,
            onClick: () => onNavigate('/admin/members'),
          },
        ]
      : []),
    ...(me.permissions.manage_firm
      ? [
          {
            key: 'rules',
            label: '核算规则',
            description: '查看规则版本和适用范围',
            tone: 'violet',
            icon: <SlidersHorizontal size={16} />,
            onClick: () => onNavigate('/admin/fsc-rules'),
          },
        ]
      : []),
    {
      key: 'audit',
      label: '操作记录',
      description: '查看近期变更记录',
      tone: 'slate',
      icon: <History size={16} />,
      onClick: () => onNavigate('/admin/audit'),
    },
  ];

  return (
    <section className="admin-overview" aria-labelledby="admin-overview-title">
      <div className="admin-heading admin-overview-heading">
        <div>
          <p className="eyebrow">共享中心 · 运营总览</p>
          <h1 id="admin-overview-title">管理总览</h1>
          <p>
            {me.user.name || '管理员'}，欢迎回来。这里汇总「{session.firm_name}
            」的企业服务状态与近期变更。
          </p>
        </div>
        <div className="admin-inline-actions">
          <button className="button secondary" type="button" disabled={loading} onClick={refresh}>
            <RefreshCw size={15} className={loading ? 'admin-spin' : ''} />
            {loading ? '刷新中…' : '刷新数据'}
          </button>
          {canCreate && (
            <button className="button primary" type="button" disabled={busy} onClick={onCreate}>
              <span aria-hidden="true">＋</span>
              新建企业
            </button>
          )}
        </div>
      </div>

      {error && (
        <p className="form-error admin-overview-error" role="alert">
          总览数据读取失败：{error}
          <button className="text-button" type="button" onClick={refresh}>
            重新加载
          </button>
        </p>
      )}

      {loading && !data && !error && (
        <div className="admin-overview-skeleton" role="status">
          <span className="admin-sr-only">正在读取管理总览…</span>
          <div className="admin-metric-grid" aria-hidden="true">
            {[0, 1, 2, 3].map((item) => (
              <div className="admin-metric-card admin-skeleton-card" key={item}>
                <span className="admin-skeleton-line short" />
                <span className="admin-skeleton-line value" />
                <span className="admin-skeleton-line" />
              </div>
            ))}
          </div>
          <div className="admin-overview-main" aria-hidden="true">
            <div className="admin-overview-primary">
              <div className="admin-card admin-skeleton-panel" />
              <div className="admin-card admin-skeleton-panel short admin-skeleton-quick" />
            </div>
            <div className="admin-overview-side">
              <div className="admin-card admin-skeleton-panel short" />
              <div className="admin-card admin-skeleton-panel short" />
            </div>
          </div>
        </div>
      )}

      {data && (
        <>
          {me.permissions.manage_firm && (
            <AdminStaffing
              key={session.scope_key}
              overview
              session={session}
              revision={revision}
              onNavigate={onNavigate}
            />
          )}
          {(counts?.suspended ?? 0) > 0 && (
            <div className="admin-overview-alert" role="status">
              <span className="admin-overview-alert-icon">
                <AlertTriangle size={18} />
              </span>
              <div>
                <strong>{counts?.suspended} 家企业已暂停服务</strong>
                <span>暂停期间企业无法进行业务处理，请核对恢复条件或联系相关负责人。</span>
              </div>
              <button
                className="button secondary small"
                type="button"
                onClick={() => onNavigate('/admin/companies?status=suspended')}
              >
                查看暂停企业
                <ArrowRight size={14} />
              </button>
            </div>
          )}

          <div className="admin-metric-grid">
            {metrics.map((metric) => (
              <button
                key={metric.key}
                type="button"
                className={`admin-metric-card admin-metric-${metric.tone}`}
                onClick={() => onNavigate(metric.path)}
              >
                <span className="admin-metric-top">
                  <span className="admin-metric-label">{metric.label}</span>
                  <span className="admin-metric-icon">{metric.icon}</span>
                </span>
                <strong className="admin-metric-value">{metric.value}</strong>
                <span className="admin-metric-hint">
                  {metric.hint}
                  <ArrowRight size={13} aria-hidden="true" />
                </span>
              </button>
            ))}
          </div>

          <div className="admin-overview-main">
            <div className="admin-overview-primary">
              <section
                className="admin-card admin-overview-companies"
                aria-labelledby="overview-companies-title"
              >
                <header className="admin-card-head">
                  <div>
                    <h2 id="overview-companies-title">企业服务</h2>
                    <p>当前共享中心下的企业及服务状态</p>
                  </div>
                  <button
                    className="admin-link-button"
                    type="button"
                    onClick={() => onNavigate('/admin/companies')}
                  >
                    全部企业
                    <ArrowRight size={14} />
                  </button>
                </header>
                {data.companies.length > 0 ? (
                  <>
                    <div className="admin-overview-company-list">
                      {data.companies.map((company) => (
                        <button
                          key={company.id}
                          type="button"
                          className="admin-overview-company-row"
                          onClick={() => onOpenCompany(company.id)}
                        >
                          <span className="admin-company-icon">
                            <Building2 size={19} />
                          </span>
                          <span className="admin-overview-company-main">
                            <strong>{company.name}</strong>
                            <span>{company.tax_id || '尚未填写税号'}</span>
                          </span>
                          <span className="admin-overview-company-meta">
                            {company.member_count} 位成员 · {company.book_count} 个账套
                          </span>
                          <CompanyStatusBadge status={company.status} />
                          <ChevronRight
                            size={16}
                            className="admin-overview-chevron"
                            aria-hidden="true"
                          />
                        </button>
                      ))}
                    </div>
                    <footer className="admin-card-foot">
                      <span>
                        显示 {data.companies.length} 家
                        {data.counts.all > data.companies.length
                          ? ` · 共 ${data.counts.all} 家`
                          : ''}
                      </span>
                      <button
                        className="admin-link-button"
                        type="button"
                        onClick={() => onNavigate('/admin/companies')}
                      >
                        进入企业档案
                        <ArrowRight size={14} />
                      </button>
                    </footer>
                  </>
                ) : (
                  <div className="admin-overview-empty">
                    <span className="admin-overview-empty-icon">
                      <Building2 size={24} />
                    </span>
                    <strong>还没有接入企业</strong>
                    <p>
                      {canCreate
                        ? '新建企业后，即可为其配置成员、部门与账套。'
                        : '当前共享中心下暂无可查看的企业。'}
                    </p>
                    {canCreate && (
                      <button
                        className="button primary small"
                        type="button"
                        disabled={busy}
                        onClick={onCreate}
                      >
                        新建第一家企业
                      </button>
                    )}
                  </div>
                )}
              </section>

              <section
                className="admin-card admin-quick-card"
                aria-labelledby="overview-quick-title"
              >
                <header className="admin-card-head">
                  <div>
                    <h2 id="overview-quick-title">常用操作</h2>
                    <p>快速进入日常管理任务</p>
                  </div>
                </header>
                <div className="admin-quick-grid">
                  {quickActions.map((action) => (
                    <button
                      key={action.key}
                      type="button"
                      className="admin-quick-link"
                      disabled={busy}
                      onClick={action.onClick}
                    >
                      <span className={`admin-quick-icon ${action.tone}`}>{action.icon}</span>
                      <span className="admin-quick-copy">
                        <strong>{action.label}</strong>
                        <span>{action.description}</span>
                      </span>
                      <ArrowRight size={14} aria-hidden="true" />
                    </button>
                  ))}
                </div>
              </section>
            </div>

            <div className="admin-overview-side">
              <section
                className="admin-card admin-distribution-card"
                aria-labelledby="overview-status-title"
              >
                <header className="admin-card-head">
                  <div>
                    <h2 id="overview-status-title">服务状态分布</h2>
                    <p>按企业当前服务状态汇总</p>
                  </div>
                  <span className="admin-card-count">{total} 家</span>
                </header>
                <div className="admin-distribution-body">
                  <div
                    className="admin-distribution-bar"
                    role="img"
                    aria-label={`正常服务 ${share(counts?.active ?? 0, total)}%，暂停服务 ${share(counts?.suspended ?? 0, total)}%，已归档 ${share(counts?.archived ?? 0, total)}%`}
                  >
                    {statuses.map((status) =>
                      (counts?.[status] ?? 0) > 0 ? (
                        <span
                          key={status}
                          className={`admin-distribution-segment ${status}`}
                          style={{ width: `${((counts?.[status] ?? 0) / total) * 100}%` }}
                        />
                      ) : null,
                    )}
                  </div>
                  <div className="admin-distribution-list">
                    {statuses.map((status) => (
                      <button
                        key={status}
                        type="button"
                        className="admin-distribution-row"
                        onClick={() => onNavigate(`/admin/companies?status=${status}`)}
                      >
                        <span className={`admin-distribution-dot ${status}`} aria-hidden="true" />
                        <span className="admin-distribution-name">
                          {companyStatusLabels[status]}
                        </span>
                        <strong>{counts?.[status] ?? 0}</strong>
                        <span className="admin-distribution-percent">
                          {share(counts?.[status] ?? 0, total)}%
                        </span>
                        <ChevronRight size={14} aria-hidden="true" />
                      </button>
                    ))}
                  </div>
                </div>
              </section>

              <section
                className="admin-card admin-activity-card"
                aria-labelledby="overview-activity-title"
              >
                <header className="admin-card-head">
                  <div>
                    <h2 id="overview-activity-title">最近操作</h2>
                    <p>企业、人员与权限的近期变更</p>
                  </div>
                  <button
                    className="admin-link-button"
                    type="button"
                    onClick={() => onNavigate('/admin/audit')}
                  >
                    全部记录
                    <ArrowRight size={14} />
                  </button>
                </header>
                <div className="admin-activity-body">
                  {auditLoading ? (
                    <div className="admin-card-loading" role="status">
                      <span className="admin-skeleton-line" />
                      <span className="admin-skeleton-line" />
                      <span className="admin-skeleton-line short" />
                    </div>
                  ) : auditError ? (
                    <div className="admin-card-message">
                      <p>近期操作暂不可用。</p>
                      <button className="text-button" type="button" onClick={refresh}>
                        重新读取
                      </button>
                    </div>
                  ) : audit?.events.length ? (
                    <ol className="admin-timeline">
                      {audit.events.slice(0, 4).map((event) => (
                        <li key={event.id}>
                          <span className="admin-timeline-dot" aria-hidden="true" />
                          <div>
                            <strong>{auditActionLabel(event.action)}</strong>
                            <p>
                              <span>{event.user_name || '系统'}</span>
                              <time dateTime={event.created_at}>{shortTime(event.created_at)}</time>
                            </p>
                          </div>
                        </li>
                      ))}
                    </ol>
                  ) : (
                    <div className="admin-card-message">
                      <p>尚无操作记录。企业、人员与权限变更会保留在这里。</p>
                    </div>
                  )}
                </div>
              </section>
            </div>
          </div>
        </>
      )}
    </section>
  );
}
