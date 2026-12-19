import { useEffect, useState } from 'react';
import { RefreshCw } from 'lucide-react';
import { api, errorMessage } from './api';
import { EmptyState, PageControls, Spinner } from './AppPrimitives';
import type { Session } from './types';
import {
  allowedAction,
  auditActionLabel,
  auditChanges,
  auditReason,
  auditScopeMatches,
  categories,
  describeAudit,
  type AuditRow,
} from './admin-audit';
import './admin-audit.css';

export { auditActionLabel } from './admin-audit';

interface AuditProps {
  session: Session;
  companyId?: string;
  firmManager?: boolean;
  initialCategory?: string;
}

export function AdminAudit(props: AuditProps) {
  const { session, companyId, initialCategory, firmManager } = props;
  const key = [
    session.firm_id,
    session.user_id,
    session.scope_key,
    companyId,
    initialCategory,
    firmManager,
  ].join('/');
  return <ScopedAudit key={key} {...props} />;
}

function AuditUnit({
  session,
  value,
  select,
}: {
  session: Session;
  value: string;
  select: (id: string) => void;
}) {
  const [search, setSearch] = useState('');
  const [data, setData] = useState<{ companies: { id: string; name: string }[]; total: number }>();
  const [error, setError] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    setError('');
    const timer = window.setTimeout(
      () => {
        void api<NonNullable<typeof data>>(
          '/admin/companies?limit=100&search=' + encodeURIComponent(search.trim()),
          session,
          { signal: controller.signal },
        )
          .then((result) => {
            if (!controller.signal.aborted) setData(result);
          })
          .catch((err) => {
            if (!controller.signal.aborted) setError(errorMessage(err));
          });
      },
      search ? 200 : 0,
    );
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [session, search]);
  return (
    <>
      {(search || (data?.total ?? 0) > 100) && (
        <input
          aria-label="搜索操作记录单位"
          placeholder="输入名称缩小范围"
          maxLength={120}
          value={search}
          onChange={(e) => {
            setSearch(e.target.value);
            select('');
            setData(undefined);
          }}
        />
      )}
      <label className="admin-audit-filter">
        单位
        <select
          aria-label="筛选操作记录单位"
          value={value}
          onChange={(e) => select(e.target.value)}
        >
          <option value="">全部管理范围</option>
          {data?.companies.map((unit) => (
            <option key={unit.id} value={unit.id}>
              {unit.name}
            </option>
          ))}
        </select>
      </label>
      {error && (
        <span role="alert" className="form-error">
          {error}
        </span>
      )}
    </>
  );
}

function ScopedAudit({ session, companyId, firmManager = false, initialCategory }: AuditProps) {
  const [unit, setUnit] = useState(companyId ?? '');
  const groups = categories
    .map((group) => ({
      ...group,
      entries: Object.entries(group.actions).filter(([key]) =>
        allowedAction(key, firmManager, Boolean(unit)),
      ),
    }))
    .filter((group) => group.entries.length);
  const initial = groups.find((group) => group.key === initialCategory)?.key ?? '';
  const [category, setCategory] = useState(initial);
  const [action, setAction] = useState('');
  const [data, setData] = useState<{
    events: AuditRow[];
    total: number;
    limit: number;
    offset: number;
  }>();
  const [offset, setOffset] = useState(0);
  const [query, setQuery] = useState({ unit, action: initial });
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const changed = unit !== query.unit || (action || category) !== query.action;
  function submit() {
    setData(undefined);
    setLoading(true);
    setOffset(0);
    setQuery({ unit, action: action || category });
  }
  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError('');
    setData(undefined);
    const params = new URLSearchParams({
      limit: '25',
      offset: String(offset),
      ...(query.action ? { action: query.action } : {}),
      ...(query.unit ? { company_id: query.unit } : {}),
    });
    void api<NonNullable<typeof data>>('/admin/audit?' + params, session, {
      signal: controller.signal,
      force: true,
    })
      .then((value) => {
        if (controller.signal.aborted) return;
        if (!auditScopeMatches(value.events, session.firm_id, query.unit))
          throw new Error('操作记录与当前管理范围不一致，请刷新。');
        setData(value);
      })
      .catch((failure) => {
        if (!controller.signal.aborted) setError(errorMessage(failure));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [session, offset, query]);
  return (
    <>
      <form
        className="admin-filters audit-filters"
        onSubmit={(e) => {
          e.preventDefault();
          submit();
        }}
      >
        {!companyId && (
          <AuditUnit
            session={session}
            value={unit}
            select={(id) => {
              setUnit(id);
              if (action && !allowedAction(action, firmManager, Boolean(id))) setAction('');
            }}
          />
        )}
        <label className="admin-audit-filter">
          类别
          <select
            aria-label="筛选操作类别"
            value={category}
            onChange={(e) => {
              setCategory(e.target.value);
              setAction('');
            }}
          >
            <option value="">全部类别</option>
            {groups.map((group) => (
              <option key={group.key} value={group.key}>
                {group.label}
              </option>
            ))}
          </select>
        </label>
        <label className="admin-audit-filter">
          操作类型
          <select
            aria-label="筛选操作类型"
            value={action}
            onChange={(e) => setAction(e.target.value)}
          >
            <option value="">全部操作</option>
            {groups
              .filter((group) => !category || category === group.key)
              .map((group) => (
                <optgroup key={group.key} label={group.label}>
                  {group.entries.map(([key, label]) => (
                    <option key={key} value={key}>
                      {label}
                    </option>
                  ))}
                </optgroup>
              ))}
          </select>
        </label>
        <button className="button secondary">查询</button>
        <button type="button" className="icon-button" aria-label="刷新操作记录" onClick={submit}>
          <RefreshCw size={16} />
        </button>
      </form>
      {changed ? (
        <p className="field-help" role="status">
          筛选条件已更改，点击查询查看记录。
        </p>
      ) : error ? (
        <p className="form-error" role="alert">
          {error}
        </p>
      ) : loading ? (
        <div className="loading-block">
          <Spinner />
          正在读取操作记录…
        </div>
      ) : (
        <>
          {data?.events.length ? (
            <div className="admin-audit-list">
              {data.events.map((event) => (
                <AuditEntry key={event.id} event={event} firm={session.firm_name} />
              ))}
            </div>
          ) : (
            <EmptyState title="暂无操作记录">当前管理范围内没有符合条件的操作。</EmptyState>
          )}
          {data && (
            <PageControls
              label="操作记录"
              busy={loading}
              page={{ ...data, has_more: data.offset + data.limit < data.total }}
              onPage={setOffset}
            />
          )}
        </>
      )}
    </>
  );
}

function AuditEntry({ event, firm }: { event: AuditRow; firm: string }) {
  const summary = describeAudit(event);
  const reason = auditReason(event);
  const changes = auditChanges(event);
  return (
    <article className="admin-audit-event">
      <div>
        <strong>{event.user_name || '姓名未记录'}</strong>
        <span className="admin-audit-action">{auditActionLabel(event.action)}</span>
        <time dateTime={event.created_at}>
          {new Date(event.created_at).toLocaleString('zh-CN')}
        </time>
      </div>
      <p className="audit-subject">
        {event.company_id ? event.company_name || '单位名称未记录' : '共享中心 · ' + firm}
        {event.book_name && ' · ' + event.book_name}
        {summary && ' · ' + summary}
      </p>
      {reason && <p className="audit-reason">原因　{reason}</p>}
      <details>
        <summary>
          {changes.length ? '查看变更详情（' + changes.length + ' 项）' : '查看操作详情'}
        </summary>
        {changes.length ? (
          <table className="audit-comparison" aria-label="变更前后对照">
            <thead>
              <tr>
                <th scope="col">变更项</th>
                <th scope="col">变更前</th>
                <th scope="col">变更后</th>
              </tr>
            </thead>
            <tbody>
              {changes.map(([label, oldValue, newValue]) => (
                <tr key={label}>
                  <th scope="row">{label}</th>
                  <td>{oldValue}</td>
                  <td>{newValue}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <p className="field-help">此操作没有可展示的前后快照。</p>
        )}
        <p className="field-help">
          记录编号　{event.id}
          {!reason && '　·　未记录可展示的原因'}
        </p>
      </details>
    </article>
  );
}
