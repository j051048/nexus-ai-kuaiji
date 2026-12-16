import { useEffect, useRef, useState } from 'react';
import { AlertTriangle, ArrowUpRight, RefreshCw } from 'lucide-react';
import type { Session } from './types';
import { validMonthlyPeriod } from './monthly-helpers';
import { useMonthlyData } from './useMonthlyData';
import { documentStatusLabels, documentStatuses, type DocumentChainType } from './documents-types';
import type { MonthlyDestination } from './monthly-workbench-types';
import './close-cockpit.css';

export type CockpitNodeStatus = 'not_started' | 'in_progress' | 'blocked' | 'complete';
export type CockpitStatusFilter = 'all' | CockpitNodeStatus;

export const cockpitStatusLabels: Record<CockpitNodeStatus, string> = {
  not_started: '未开始',
  in_progress: '进行中',
  blocked: '有异常',
  complete: '已完成',
};

export const cockpitStatusOptions: readonly { id: CockpitStatusFilter; label: string }[] = [
  { id: 'all', label: '全部状态' },
  { id: 'blocked', label: '有异常' },
  { id: 'in_progress', label: '进行中' },
  { id: 'not_started', label: '未开始' },
  { id: 'complete', label: '已完成' },
];

export type CockpitDestination = {
  view?: string;
  companyId?: string;
  bookId?: string;
  period?: string;
  documentType?: string;
  section?: string;
};

export type CockpitNode = {
  key: string;
  label: string;
  status: CockpitNodeStatus;
  status_label?: string;
  counts?: Record<string, unknown>;
  destination?: CockpitDestination | null;
};

export type CockpitBook = {
  book_id: string;
  book_name: string;
  company_id: string;
  company_name: string;
  period: string;
  period_status?: string;
  status: CockpitNodeStatus;
  status_label?: string;
  nodes: CockpitNode[];
  overdue?: { cases?: number; materials?: number; total?: number };
  exceptions?: { open_pool?: number; document_records?: number };
};

export type CockpitSummary = {
  books: number;
  complete: number;
  in_progress: number;
  not_started: number;
  blocked: number;
  overdue: number;
  exceptions: number;
  document_exceptions: number;
};

export type CockpitCompany = { company_id: string; company_name: string };

export type CockpitData = {
  period: string;
  today?: string;
  status: string;
  company_id?: string | null;
  companies: CockpitCompany[];
  items: CockpitBook[];
  summary: CockpitSummary;
  updated_at?: string;
  notes?: string[];
};

const FILING_LABELS: Record<string, string> = {
  paid: '已缴款',
  filed: '已申报',
  not_filed: '未登记',
};

const REPORT_LABELS: Record<string, string> = {
  draft: '草稿',
  validated: '已校验',
  reviewed: '已复核',
  published: '已发布',
  expired: '已失效',
  superseded: '已取代',
};

const DOCUMENT_NODE_TYPES: readonly DocumentChainType[] = [
  'income_confirmation',
  'receipt_settlement',
  'arrears_settlement',
  'payment_ledger',
  'accrual_amortization',
];

function nodeCount(node: CockpitNode, key: string): number {
  const value = node.counts?.[key];
  return typeof value === 'number' && Number.isFinite(value) ? value : 0;
}

function nodeText(node: CockpitNode, key: string): string {
  const value = node.counts?.[key];
  return typeof value === 'string' ? value : '';
}

function safeCount(value: unknown): number {
  return typeof value === 'number' && Number.isFinite(value) ? value : 0;
}

/** Plain-language summary of the node's real counts; never invents amounts or progress. */
export function cockpitNodeSummary(node: CockpitNode): string {
  switch (node.key) {
    case 'income':
    case 'receipt':
    case 'arrears':
    case 'payment':
    case 'accrual': {
      const total = nodeCount(node, 'total');
      if (total === 0) return '本月暂无单据';
      const parts = documentStatuses
        .filter((status) => nodeCount(node, status) > 0)
        .map((status) => `${documentStatusLabels[status]} ${nodeCount(node, status)}`);
      return `单据 ${total} 张：${parts.join(' / ')}`;
    }
    case 'voucher': {
      const pending = nodeCount(node, 'pending');
      return (
        `应生成 ${nodeCount(node, 'expected_generation')} 张 / 已入账 ${nodeCount(node, 'posted_generation')} 张；` +
        `应红冲 ${nodeCount(node, 'expected_reversal')} 张 / 已红冲 ${nodeCount(node, 'posted_reversal')} 张` +
        (pending > 0 ? `；待复核 ${pending} 张` : '')
      );
    }
    case 'archive': {
      const packages = nodeCount(node, 'packages');
      if (packages === 0) return '尚未生成交付归档包';
      const latest = node.counts?.latest_version;
      const acknowledged = node.counts?.acknowledged === true;
      return (
        `交付包 ${packages} 个，最新 v${typeof latest === 'number' ? latest : '—'}，` +
        `${acknowledged ? '已签收' : '待签收'}`
      );
    }
    case 'report': {
      const total = nodeCount(node, 'total');
      if (total === 0) return '尚无报表运行记录';
      const parts = Object.entries(REPORT_LABELS)
        .filter(([key]) => nodeCount(node, key) > 0)
        .map(([key, label]) => `${label} ${nodeCount(node, key)}`);
      return `报表 ${total} 次：${parts.join(' / ')}`;
    }
    case 'tax': {
      const workpaperStatus = nodeText(node, 'workpaper_status');
      const version = node.counts?.workpaper_version;
      const workpaper = workpaperStatus
        ? `${workpaperStatus === 'reviewed' ? '已复核' : workpaperStatus === 'draft' ? '待复核' : workpaperStatus}` +
          (typeof version === 'number' ? ` v${version}` : '')
        : '未生成';
      return (
        `底稿 ${workpaper}；增值税 ${FILING_LABELS[nodeText(node, 'vat')] ?? '未登记'}；` +
        `附加税费 ${FILING_LABELS[nodeText(node, 'surtax')] ?? '未登记'}`
      );
    }
    default:
      return '—';
  }
}

/** Translate the read-only cockpit destination into the existing workspace entries. */
export function cockpitNodeDestination(node: CockpitNode): MonthlyDestination | null {
  const destination = node.destination;
  if (!destination || typeof destination !== 'object') return null;
  if (destination.view === 'documents') {
    const type = destination.documentType;
    if (!DOCUMENT_NODE_TYPES.includes(type as DocumentChainType)) return null;
    return {
      view: 'documents',
      companyId: destination.companyId ?? '',
      period: destination.period ?? '',
      bookId: destination.bookId,
      documentType: type as DocumentChainType,
    };
  }
  if (destination.view === 'accounting' || destination.view === 'delivery') {
    return {
      view: destination.view,
      companyId: destination.companyId ?? '',
      period: destination.period ?? '',
      bookId: destination.bookId,
      ...(destination.section === 'tax' ? { section: 'tax' as const } : {}),
    };
  }
  return null;
}

export function CloseCockpit({
  session,
  period,
  revision = 0,
  onPeriodChange,
  onOpen,
}: {
  session: Session;
  period: string;
  revision?: number;
  onPeriodChange: (period: string) => void;
  onOpen: (target: MonthlyDestination) => void;
}) {
  const selectedPeriod = validMonthlyPeriod(period) ? period : new Date().toISOString().slice(0, 7);
  const [companyId, setCompanyId] = useState('');
  const [status, setStatus] = useState<CockpitStatusFilter>('all');
  const query = new URLSearchParams({ period: selectedPeriod, status });
  if (companyId) query.set('company_id', companyId);
  const path = '/monthly/cockpit?' + query.toString();
  const { data, loading, error, revoked, load } = useMonthlyData<CockpitData>(
    session,
    path,
    revision,
  );
  const scopeKey = `${session.scope_key}:${selectedPeriod}`;
  const companyCache = useRef<Record<string, CockpitCompany[]>>({});
  useEffect(() => {
    if (data && data.period === selectedPeriod) companyCache.current[scopeKey] = data.companies;
  }, [data, scopeKey, selectedPeriod]);
  const companies = data?.companies ?? companyCache.current[scopeKey] ?? [];
  const companyValue = companies.some((company) => company.company_id === companyId)
    ? companyId
    : '';
  const summary = data?.summary;

  return (
    <div className="close-cockpit" aria-label="月结驾驶舱">
      <section className="close-cockpit-filters" aria-label="驾驶舱筛选">
        <label>
          <span>期间</span>
          <input
            aria-label="驾驶舱期间"
            type="month"
            min="2000-01"
            max="2099-12"
            value={selectedPeriod}
            disabled={revoked}
            onChange={(event) => {
              if (validMonthlyPeriod(event.target.value)) onPeriodChange(event.target.value);
            }}
          />
        </label>
        <label>
          <span>公司</span>
          <select
            aria-label="驾驶舱公司筛选"
            value={companyValue}
            disabled={revoked || companies.length === 0}
            onChange={(event) => setCompanyId(event.target.value)}
          >
            <option value="">全部公司</option>
            {companies.map((company) => (
              <option key={company.company_id} value={company.company_id}>
                {company.company_name}
              </option>
            ))}
          </select>
        </label>
        <label>
          <span>状态</span>
          <select
            aria-label="驾驶舱状态筛选"
            value={status}
            disabled={revoked}
            onChange={(event) => setStatus(event.target.value as CockpitStatusFilter)}
          >
            {cockpitStatusOptions.map((option) => (
              <option key={option.id} value={option.id}>
                {option.label}
              </option>
            ))}
          </select>
        </label>
        <button
          type="button"
          className="button secondary"
          disabled={loading || revoked}
          onClick={() => void load()}
        >
          <RefreshCw size={15} />
          刷新驾驶舱
        </button>
        <p className="close-cockpit-hint">
          只读汇总：进度按当前账号可见账套的真实单据、凭证、归档、报表与税务记录计算，不代审批、不代过账。
        </p>
      </section>

      {error && (
        <p className="inline-error" role="alert">
          {error}
        </p>
      )}

      {summary && data && (
        <section className="close-cockpit-summary" aria-label="月结进度概览">
          <header>
            <h2>
              {data.period} 月结进度
              {companyValue
                ? ` · ${companies.find((company) => company.company_id === companyValue)?.company_name ?? ''}`
                : ' · 全部公司'}
            </h2>
            <p>
              {data.updated_at ? `读取时间 ${data.updated_at}` : ''}
              {data.today ? ` · 业务日期 ${data.today}` : ''}
            </p>
          </header>
          <div className="close-cockpit-summary-values">
            <article>
              <span>账套</span>
              <strong>{summary.books}</strong>
            </article>
            <article>
              <span>已完成</span>
              <strong>{summary.complete}</strong>
            </article>
            <article>
              <span>进行中</span>
              <strong>{summary.in_progress}</strong>
            </article>
            <article>
              <span>未开始</span>
              <strong>{summary.not_started}</strong>
            </article>
            <article className={summary.blocked > 0 ? 'attention' : ''}>
              <span>有异常</span>
              <strong>{summary.blocked}</strong>
            </article>
            <article className={summary.overdue > 0 ? 'attention' : ''}>
              <span>逾期事项</span>
              <strong>{summary.overdue}</strong>
            </article>
            <article className={summary.exceptions > 0 ? 'attention' : ''}>
              <span>未解决异常</span>
              <strong>{summary.exceptions}</strong>
            </article>
          </div>
        </section>
      )}

      {loading && !data ? (
        <p className="close-cockpit-state" role="status" aria-live="polite">
          正在读取月结驾驶舱…
        </p>
      ) : data ? (
        data.items.length === 0 ? (
          <p className="close-cockpit-state">当前条件下没有可汇总的账套。</p>
        ) : (
          <section className="close-cockpit-books" aria-label="账套月结节点">
            {data.items.map((item) => {
              const overdueCases = safeCount(item.overdue?.cases);
              const overdueMaterials = safeCount(item.overdue?.materials);
              const openPool = safeCount(item.exceptions?.open_pool);
              const documentRecords = safeCount(item.exceptions?.document_records);
              const flags: string[] = [];
              if (overdueCases > 0) flags.push(`逾期事项 ${overdueCases} 项`);
              if (overdueMaterials > 0) flags.push(`逾期必交资料 ${overdueMaterials} 项`);
              if (openPool > 0) flags.push(`未解决异常 ${openPool} 项`);
              if (documentRecords > 0) flags.push(`本月单据异常登记 ${documentRecords} 条`);
              return (
                <article
                  key={item.book_id}
                  className="close-cockpit-book"
                  data-book={item.book_id}
                  data-company={item.company_id}
                  data-status={item.status}
                >
                  <header>
                    <div>
                      <h2>{item.company_name}</h2>
                      <p>
                        {item.book_name} · {item.period} ·{' '}
                        {item.period_status === 'closed' ? '已锁期' : '开放期间'}
                      </p>
                    </div>
                    <span className={`close-cockpit-status is-${item.status}`}>
                      {item.status_label ?? cockpitStatusLabels[item.status]}
                    </span>
                  </header>
                  {flags.length > 0 && (
                    <p className="close-cockpit-alert" role="status">
                      <AlertTriangle size={14} aria-hidden="true" />
                      {flags.join('；')}
                    </p>
                  )}
                  <ol className="close-cockpit-nodes">
                    {item.nodes.map((node) => {
                      const destination = revoked ? null : cockpitNodeDestination(node);
                      const summaryText = cockpitNodeSummary(node);
                      const content = (
                        <>
                          <span className="close-cockpit-node-label">{node.label}</span>
                          <span className={`close-cockpit-node-status is-${node.status}`}>
                            {node.status_label ?? cockpitStatusLabels[node.status]}
                          </span>
                          <span className="close-cockpit-node-summary">{summaryText}</span>
                          {destination && <ArrowUpRight size={14} aria-hidden="true" />}
                        </>
                      );
                      return (
                        <li key={node.key} data-node={node.key} data-status={node.status}>
                          {destination ? (
                            <button
                              type="button"
                              className="close-cockpit-node"
                              aria-label={`${item.company_name} ${node.label}：${node.status_label ?? cockpitStatusLabels[node.status]}，${summaryText}，打开对应工作台`}
                              onClick={() => onOpen(destination)}
                            >
                              {content}
                            </button>
                          ) : (
                            <div className="close-cockpit-node is-static">{content}</div>
                          )}
                        </li>
                      );
                    })}
                  </ol>
                </article>
              );
            })}
          </section>
        )
      ) : null}

      {data?.notes?.length ? (
        <footer className="close-cockpit-notes">
          {data.notes.map((note) => (
            <p key={note}>{note}</p>
          ))}
        </footer>
      ) : null}
    </div>
  );
}
