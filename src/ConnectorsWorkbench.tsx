import { PoolItemLink, type PoolBook } from './PoolItemLink';
import type { PoolTrace } from './pool-types';
import { useEffect, useState } from 'react';
import { api, errorMessage } from './api';
import {
  connectorChannelLabels,
  connectorChannels,
  connectorDateFormatLabels,
  connectorDateFormats,
  connectorErrorActionState,
  connectorErrorStateLabels,
  connectorErrorTone,
  connectorImportStateLabels,
  connectorImportTone,
  connectorResolutionLabels,
  connectorRowStateLabels,
  connectorSyncModeLabels,
  connectorSyncModes,
  connectorsQuery,
  emptyTemplateDraft,
  errorCorrectionText,
  parseCorrectionsJson,
  sampleCsvHeader,
  templateDraftErrors,
  templatePayload,
  type ConnectorAdapter,
  type ConnectorAuditEvent,
  type ConnectorAuditResponse,
  type ConnectorBankMatchesResponse,
  type ConnectorBankMatch,
  type ConnectorChannel,
  type ConnectorChannelView,
  type ConnectorDateFormat,
  type ConnectorError,
  type ConnectorErrorsResponse,
  type ConnectorImport,
  type ConnectorImportDetail,
  type ConnectorImportsResponse,
  type ConnectorOverview,
  type ConnectorRecordsResponse,
  type ConnectorRecord,
  type ConnectorSyncMode,
  type ConnectorTemplate,
  type ConnectorTemplatesResponse,
  type ConnectorTemplateDraft,
} from './connectors-types';
import { newIdempotencyKey, poolTimeText } from './pool-types';
import type { BookChoice, Session } from './types';
import './documents-workbench.css';
import './ledgers-workbench.css';
import './exception-pool.css';
import './connectors.css';

const PAGE_SIZE = 20;
const AUDIT_PAGE_SIZE = 50;

function isAbort(error: unknown): boolean {
  return error instanceof DOMException && error.name === 'AbortError';
}

function bookTitle(book: BookChoice): string {
  return `${book.company_name ? `${book.company_name} · ` : ''}${book.name} · ${book.period}`;
}

type ConnectorTab = 'overview' | 'imports' | 'records' | 'errors' | 'templates' | 'audit';

const connectorTabs: readonly { id: ConnectorTab; label: string; hint: string }[] = [
  {
    id: 'overview',
    label: '通道与概览',
    hint: '通道配置、适配器契约、异常率口径、导入与错误统计',
  },
  {
    id: 'imports',
    label: '导入任务',
    hint: '登记 CSV 导入任务、查看行结果、执行排队任务；到期调度由外部 cron 或操作员调用 run-due 触发（本工作台不内置定时器）',
  },
  {
    id: 'records',
    label: '业务登记与匹配',
    hint: '出管/银行/OA 业务联动登记记录及其原单据关联，银行回单五字段精确匹配关系与待人工项',
  },
  {
    id: 'errors',
    label: '错误处理',
    hint: '接管、更正重试、人工忽略错误行；全部动作写入只追加审计',
  },
  {
    id: 'templates',
    label: '模板登记',
    hint: '按通道版本化登记列映射模板，不连接外部系统',
  },
  { id: 'audit', label: '审计日志', hint: '通道、模板、导入与错误处理全部审计事件' },
];

/** 业务单据内的连接器底座分区：共享当前账套选择，不新增独立路由。 */
export function ConnectorsWorkbench({
  session,
  books,
  bookId,
  onBookChange,
}: {
  session: Session;
  books: BookChoice[];
  bookId: string;
  onBookChange: (bookId: string) => void;
}) {
  const book = books.find((item) => item.id === bookId);
  return (
    <div className="ep cn">
      <div className="ep-head">
        <div>
          <h2>连接器</h2>
          <details>
            <summary>支持的业务与文件</summary>
            统一适配器契约下的模板登记与业务联动通道，支持出管、已付清单、银行回单等 CSV 文件。
          </details>
          <p className="cn-mode">
            当前为模板登记模式，不连接外部系统，不虚构接口回执，不自动审批或过账。
          </p>
        </div>
        <label className="dw-field ep-book-select">
          <span>当前账套</span>
          <select
            value={bookId}
            disabled={books.length === 0}
            onChange={(event) => onBookChange(event.target.value)}
          >
            {books.length === 0 ? <option value="">暂无可访问账套</option> : null}
            {books.map((item) => (
              <option key={item.id} value={item.id}>
                {bookTitle(item)}
              </option>
            ))}
          </select>
        </label>
      </div>
      {!book || !book.company_id ? (
        <p className="dw-empty">尚未选择账套，请先在上方选择可访问的账套。</p>
      ) : (
        <ConnectorPanel key={book.id} session={session} book={book} books={books} />
      )}
    </div>
  );
}

export function ConnectorPanel({
  session,
  book,
  books = [],
  focusError,
  onBusyChange,
}: {
  session: Session;
  book: PoolBook;
  books?: BookChoice[];
  focusError?: PoolTrace;
  onBusyChange?: (busy: boolean) => void;
}) {
  const companyId = book.company_id ?? '';
  const [tab, setTab] = useState<ConnectorTab>('overview');
  const [revision, setRevision] = useState(0);
  const [overview, setOverview] = useState<ConnectorOverview | null>(null);
  const [overviewLoading, setOverviewLoading] = useState(false);
  const [overviewError, setOverviewError] = useState('');

  useEffect(() => {
    const controller = new AbortController();
    setOverviewLoading(true);
    setOverviewError('');
    api<ConnectorOverview>(
      `/connectors/overview?${connectorsQuery({ company_id: companyId })}`,
      session,
      { signal: controller.signal, force: true },
    )
      .then((data) => setOverview(data))
      .catch((failure: unknown) => {
        if (!isAbort(failure)) setOverviewError(errorMessage(failure));
      })
      .finally(() => {
        if (!controller.signal.aborted) setOverviewLoading(false);
      });
    return () => controller.abort();
  }, [session, companyId, revision]);

  const refresh = () => setRevision((value) => value + 1);
  const adapters = overview?.adapters ?? [];
  const canManage = overview?.can_manage === true;

  if (focusError) {
    if (overviewError) return <p role="alert">{overviewError}</p>;
    if (!overview) return <p role="status">正在核对操作权限…</p>;
    return (
      <ConnectorErrorsPanel
        session={session}
        companyId={companyId}
        adapters={adapters}
        canManage={canManage}
        refreshKey={0}
        onRefresh={() => {}}
        focusError={focusError}
        onBusyChange={onBusyChange}
      />
    );
  }

  return (
    <div className="cn-panel">
      <div className="dw-mode-tabs" role="group" aria-label="连接器分区">
        {connectorTabs.map((item) => (
          <button
            key={item.id}
            type="button"
            aria-pressed={tab === item.id}
            className={tab === item.id ? 'dw-chip is-active' : 'dw-chip'}
            onClick={() => setTab(item.id)}
          >
            {item.label}
          </button>
        ))}
      </div>
      <p className="dw-sub">{connectorTabs.find((item) => item.id === tab)?.hint}</p>
      {tab === 'overview' ? (
        <ConnectorOverviewPanel
          session={session}
          companyId={companyId}
          overview={overview}
          loading={overviewLoading}
          error={overviewError}
          onRefresh={refresh}
          onOpenTab={setTab}
        />
      ) : null}
      {tab === 'imports' ? (
        <ConnectorImportsPanel
          session={session}
          companyId={companyId}
          adapters={adapters}
          books={books}
          currentBookId={book.id}
          refreshKey={revision}
          onRefresh={refresh}
        />
      ) : null}
      {tab === 'records' ? (
        <ConnectorRecordsPanel
          session={session}
          companyId={companyId}
          books={books}
          currentBookId={book.id}
          refreshKey={revision}
        />
      ) : null}
      {tab === 'errors' ? (
        <ConnectorErrorsPanel
          books={books}
          session={session}
          companyId={companyId}
          adapters={adapters}
          canManage={canManage}
          refreshKey={revision}
          onRefresh={refresh}
        />
      ) : null}
      {tab === 'templates' ? (
        <ConnectorTemplatesPanel
          session={session}
          companyId={companyId}
          adapters={adapters}
          refreshKey={revision}
          onRefresh={refresh}
        />
      ) : null}
      {tab === 'audit' ? (
        <ConnectorAuditPanel session={session} companyId={companyId} refreshKey={revision} />
      ) : null}
    </div>
  );
}

function ConnectorOverviewPanel({
  session,
  companyId,
  overview,
  loading,
  error,
  onRefresh,
  onOpenTab,
}: {
  session: Session;
  companyId: string;
  overview: ConnectorOverview | null;
  loading: boolean;
  error: string;
  onRefresh: () => void;
  onOpenTab: (tab: ConnectorTab) => void;
}) {
  const [editing, setEditing] = useState('');
  const [enabled, setEnabled] = useState(true);
  const [schedule, setSchedule] = useState('');
  const [clearSchedule, setClearSchedule] = useState(false);
  const [expectedVersion, setExpectedVersion] = useState(0);
  const [saving, setSaving] = useState(false);
  const [actionError, setActionError] = useState('');
  const [notice, setNotice] = useState('');

  function startEdit(channel: ConnectorChannelView) {
    setEditing(channel.channel);
    setEnabled(channel.enabled);
    setSchedule(channel.schedule_minutes ? String(channel.schedule_minutes) : '');
    setClearSchedule(false);
    setExpectedVersion(channel.version);
    setActionError('');
    setNotice('');
  }

  async function saveChannel(channel: string) {
    setActionError('');
    setNotice('');
    const body: Record<string, unknown> = { enabled, expected_version: expectedVersion };
    if (clearSchedule) {
      body.clear_schedule = true;
    } else if (schedule.trim()) {
      const minutes = Number(schedule);
      if (!Number.isInteger(minutes) || minutes < 5 || minutes > 1440) {
        setActionError('调度间隔须为 5–1440 分钟的整数。');
        return;
      }
      body.schedule_minutes = minutes;
    }
    setSaving(true);
    try {
      await api(
        `/connectors/channels/${encodeURIComponent(channel)}?${connectorsQuery({ company_id: companyId })}`,
        session,
        { method: 'PUT', body },
      );
      setNotice(
        `通道「${connectorChannelLabels[channel as ConnectorChannel] ?? channel}」配置已保存。`,
      );
      setEditing('');
      onRefresh();
    } catch (failure) {
      setActionError(errorMessage(failure));
    } finally {
      setSaving(false);
    }
  }

  if (error) {
    return (
      <div className="dw-alert" role="alert">
        {error}
      </div>
    );
  }
  if (!overview) {
    return <p className="dw-empty">{loading ? '正在加载连接器概览…' : '暂无连接器概览数据。'}</p>;
  }

  return (
    <>
      {actionError ? (
        <div className="dw-alert" role="alert">
          {actionError}
        </div>
      ) : null}
      {notice ? (
        <div className="dw-notice" role="status">
          {notice}
        </div>
      ) : null}
      <div className="lw-section">
        <div className="lw-section-head">
          <h3>通道与适配器契约</h3>
          <small className="lw-muted">
            {overview.can_manage
              ? '你可管理本企业连接器配置。'
              : '仅企业财务或管理员可修改通道配置、登记模板、创建导入与处理错误。'}
          </small>
        </div>
        <div className="cn-cards">
          {overview.channels.map((channel) => (
            <article key={channel.channel} className="cn-card">
              <header>
                <strong>{channel.label}</strong>
                <span className={`cn-tag ${channel.enabled ? 'is-ok' : 'is-muted'}`}>
                  {channel.enabled ? '调度启用' : '调度停用'}
                </span>
              </header>
              <p className="lw-sub">{channel.description}</p>
              <dl className="lw-kv">
                <div>
                  <dt>配置状态</dt>
                  <dd>{channel.configured ? `已配置 · 版本 ${channel.version}` : '默认未配置'}</dd>
                </div>
                <div>
                  <dt>到期调度间隔（外部/手动触发）</dt>
                  <dd>
                    {channel.schedule_minutes
                      ? `每 ${channel.schedule_minutes} 分钟`
                      : '未配置到期调度'}
                  </dd>
                </div>
                <div>
                  <dt>模板版本数</dt>
                  <dd>{channel.template_count ?? 0}</dd>
                </div>
                <div>
                  <dt>未解决错误</dt>
                  <dd>{channel.open_errors ?? 0}</dd>
                </div>
                <div>
                  <dt>最近调度</dt>
                  <dd>{channel.last_run_at ? poolTimeText(channel.last_run_at) : '尚未调度'}</dd>
                </div>
                <div>
                  <dt>调度到期时间</dt>
                  <dd>{channel.next_run_at ? poolTimeText(channel.next_run_at) : '—'}</dd>
                </div>
              </dl>
              {overview.can_manage ? (
                <div className="lw-actions">
                  <button type="button" onClick={() => startEdit(channel)}>
                    编辑通道配置
                  </button>
                </div>
              ) : null}
              {editing === channel.channel ? (
                <div className="cn-edit">
                  <label className="lw-check">
                    <input
                      type="checkbox"
                      checked={enabled}
                      onChange={(event) => setEnabled(event.target.checked)}
                    />
                    启用到期调度（仅调度已登记的排队导入任务，不主动拉取外部系统；须由外部 cron
                    或操作员调用 run-due 触发，本项不内置定时器）
                  </label>
                  <div className="lw-form-grid">
                    <label className="dw-field">
                      <span>调度间隔（分钟，5–1440）</span>
                      <input
                        value={schedule}
                        inputMode="numeric"
                        disabled={clearSchedule}
                        placeholder="留空表示不修改"
                        onChange={(event) => setSchedule(event.target.value)}
                      />
                    </label>
                    <label className="lw-check">
                      <input
                        type="checkbox"
                        checked={clearSchedule}
                        onChange={(event) => setClearSchedule(event.target.checked)}
                      />
                      清除到期调度配置
                    </label>
                  </div>
                  <div className="lw-actions">
                    <button
                      type="button"
                      disabled={saving}
                      onClick={() => saveChannel(channel.channel)}
                    >
                      {saving ? '保存中…' : '保存配置'}
                    </button>
                    <button type="button" disabled={saving} onClick={() => setEditing('')}>
                      取消
                    </button>
                  </div>
                </div>
              ) : null}
            </article>
          ))}
        </div>
      </div>

      <div className="lw-section">
        <div className="lw-section-head">
          <h3>导入与错误概览</h3>
          <small className="lw-muted">截止 {poolTimeText(overview.as_of)}</small>
        </div>
        <div className="ep-metrics-grid">
          <article className="ep-metric-card">
            <h4>{overview.exception_rate.label}</h4>
            <strong>{overview.exception_rate.display}</strong>
            <p>
              分子 {overview.exception_rate.numerator} ÷ 分母 {overview.exception_rate.denominator}
            </p>
            <small>{overview.exception_rate.definition}</small>
          </article>
          <article className="ep-metric-card">
            <h4>待处理错误</h4>
            <strong>{overview.pending_error_count}</strong>
            <p>
              待处理 {overview.errors.open} · 已接管 {overview.errors.taken_over} · 已解决{' '}
              {overview.errors.resolved}
            </p>
            <small>未解决的错误行不会静默消失，须经接管并更正重试或人工忽略后进入已解决。</small>
          </article>
          <article className="ep-metric-card">
            <h4>导入任务</h4>
            <strong>{overview.imports.total}</strong>
            <p>
              排队 {overview.imports.by_state.queued ?? 0} · 完成{' '}
              {overview.imports.by_state.completed ?? 0} · 部分{' '}
              {overview.imports.by_state.partial ?? 0} · 失败{' '}
              {overview.imports.by_state.failed ?? 0}
            </p>
            <small>每行结果分为已登记、重复跳过、校验失败；重复行不再次登记。</small>
          </article>
          <article className="ep-metric-card">
            <h4>已处理导入行</h4>
            <strong>{overview.rows.total}</strong>
            <p>
              已登记 {overview.rows.accepted} · 重复跳过 {overview.rows.duplicate} · 校验失败{' '}
              {overview.rows.rejected}
            </p>
            <small>行结果来自导入任务处理事实，不预填任何客户数据。</small>
          </article>
        </div>
      </div>

      <div className="lw-section">
        <div className="lw-section-head">
          <h3>最近导入任务</h3>
          <div className="lw-actions">
            <button type="button" onClick={() => onOpenTab('imports')}>
              前往导入任务
            </button>
          </div>
        </div>
        {overview.recent_imports.length === 0 ? (
          <p className="dw-empty">尚无导入任务。可在“导入任务”分区登记 CSV 导入。</p>
        ) : (
          <div className="lw-table-wrap">
            <table className="lw-table">
              <thead>
                <tr>
                  <th>文件</th>
                  <th>通道</th>
                  <th>状态</th>
                  <th>总行数</th>
                  <th>已登记 / 重复 / 失败</th>
                  <th>创建时间</th>
                </tr>
              </thead>
              <tbody>
                {overview.recent_imports.map((item) => (
                  <tr key={item.id}>
                    <td>{item.filename}</td>
                    <td>
                      {connectorChannelLabels[item.channel as ConnectorChannel] ??
                        item.channel_label ??
                        item.channel}
                    </td>
                    <td>
                      <span className={`cn-tag cn-tone-${connectorImportTone(item.state)}`}>
                        {item.state_label ?? connectorImportStateLabels[item.state] ?? item.state}
                      </span>
                    </td>
                    <td>{item.total_rows}</td>
                    <td>
                      {item.accepted_rows} / {item.duplicate_rows} / {item.rejected_rows}
                    </td>
                    <td>{poolTimeText(item.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <div className="lw-section">
        <div className="lw-section-head">
          <h3>待处理错误</h3>
          <div className="lw-actions">
            <button type="button" onClick={() => onOpenTab('errors')}>
              前往错误处理
            </button>
          </div>
        </div>
        {overview.pending_errors.length === 0 ? (
          <p className="dw-empty">当前没有未解决的错误行。</p>
        ) : (
          <div className="lw-table-wrap">
            <table className="lw-table">
              <thead>
                <tr>
                  <th>通道</th>
                  <th>行号</th>
                  <th>错误代码</th>
                  <th>错误信息</th>
                  <th>状态</th>
                  <th>尝试次数</th>
                </tr>
              </thead>
              <tbody>
                {overview.pending_errors.map((item) => (
                  <tr key={item.id}>
                    <td>
                      {connectorChannelLabels[item.channel as ConnectorChannel] ??
                        item.channel_label ??
                        item.channel}
                    </td>
                    <td>{item.row_number}</td>
                    <td>{item.code}</td>
                    <td>{item.message}</td>
                    <td>
                      <span className={`cn-tag cn-tone-${connectorErrorTone(item.state)}`}>
                        {item.state_label ?? connectorErrorStateLabels[item.state] ?? item.state}
                      </span>
                    </td>
                    <td>{item.attempts}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <div className="lw-section">
        <div className="lw-section-head">
          <h3>适配器契约</h3>
          <small className="lw-muted">
            统一适配器契约：固定字段、必填项与默认选项（connectivity:{' '}
            {overview.definitions.connectivity}）
          </small>
        </div>
        <div className="cn-cards">
          {overview.adapters.map((adapter) => (
            <article key={adapter.channel} className="cn-card">
              <header>
                <strong>{adapter.label}</strong>
                <span className="cn-tag is-muted">{adapter.channel}</span>
              </header>
              <p className="lw-sub">{adapter.description}</p>
              <dl className="lw-kv">
                <div>
                  <dt>必填字段</dt>
                  <dd>
                    {adapter.required_fields
                      .map(
                        (field) =>
                          adapter.fields.find((item) => item.field === field)?.label ?? field,
                      )
                      .join('、')}
                  </dd>
                </div>
                <div>
                  <dt>默认选项</dt>
                  <dd>
                    {Object.entries(adapter.default_options)
                      .map(([key, value]) => `${key}=${String(value)}`)
                      .join('，')}
                  </dd>
                </div>
                <div>
                  <dt>示例表头</dt>
                  <dd className="cn-code">{sampleCsvHeader(adapter)}</dd>
                </div>
              </dl>
            </article>
          ))}
        </div>
      </div>

      <div className="lw-section">
        <div className="lw-section-head">
          <h3>口径说明</h3>
        </div>
        <dl className="lw-kv">
          {Object.entries(overview.definitions).map(([key, value]) => (
            <div key={key}>
              <dt>{key}</dt>
              <dd>{value}</dd>
            </div>
          ))}
        </dl>
      </div>
    </>
  );
}

function ConnectorImportsPanel({
  session,
  companyId,
  adapters,
  books,
  currentBookId,
  refreshKey,
  onRefresh,
}: {
  session: Session;
  companyId: string;
  adapters: ConnectorAdapter[];
  books: BookChoice[];
  currentBookId: string;
  refreshKey: number;
  onRefresh: () => void;
}) {
  const [templates, setTemplates] = useState<ConnectorTemplate[]>([]);
  const [imports, setImports] = useState<ConnectorImport[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [channelFilter, setChannelFilter] = useState<'all' | ConnectorChannel>('all');
  const [stateFilter, setStateFilter] = useState('all');
  const [offset, setOffset] = useState(0);
  const [selectedId, setSelectedId] = useState('');
  const [detail, setDetail] = useState<ConnectorImportDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState('');
  const [busy, setBusy] = useState(false);
  const [formError, setFormError] = useState('');
  const [formChannel, setFormChannel] = useState<ConnectorChannel>('tax_invoice_list');
  const [formBookId, setFormBookId] = useState(currentBookId);
  const [syncMode, setSyncMode] = useState<ConnectorSyncMode>('incremental');
  const [templateId, setTemplateId] = useState('');
  const [filename, setFilename] = useState('');
  const [content, setContent] = useState('');
  const [idempotencyKey, setIdempotencyKey] = useState(() => newIdempotencyKey());
  const [autoRun, setAutoRun] = useState(true);

  useEffect(() => {
    const controller = new AbortController();
    api<ConnectorTemplatesResponse>(
      `/connectors/templates?${connectorsQuery({ company_id: companyId })}`,
      session,
      { signal: controller.signal, force: true },
    )
      .then((data) => setTemplates(data.templates))
      .catch(() => setTemplates([]));
    return () => controller.abort();
  }, [session, companyId, refreshKey]);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError('');
    api<ConnectorImportsResponse>(
      `/connectors/imports?${connectorsQuery({
        company_id: companyId,
        channel: channelFilter === 'all' ? undefined : channelFilter,
        state: stateFilter === 'all' ? undefined : stateFilter,
        limit: PAGE_SIZE,
        offset,
      })}`,
      session,
      { signal: controller.signal, force: true },
    )
      .then((data) => {
        setImports(data.imports);
        setTotal(data.total);
      })
      .catch((failure: unknown) => {
        if (!isAbort(failure)) setError(errorMessage(failure));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [session, companyId, channelFilter, stateFilter, offset, refreshKey]);

  useEffect(() => {
    if (!selectedId) return;
    const controller = new AbortController();
    setDetailLoading(true);
    setDetailError('');
    api<ConnectorImportDetail>(`/connectors/imports/${encodeURIComponent(selectedId)}`, session, {
      signal: controller.signal,
      force: true,
    })
      .then((data) => setDetail(data))
      .catch((failure: unknown) => {
        if (!isAbort(failure)) setDetailError(errorMessage(failure));
      })
      .finally(() => {
        if (!controller.signal.aborted) setDetailLoading(false);
      });
    return () => controller.abort();
  }, [selectedId, session, refreshKey]);

  const channelTemplates = templates.filter((item) => item.channel === formChannel);
  const activeAdapter = adapters.find((item) => item.channel === formChannel);
  const companyBooks = books.filter((item) => item.company_id === companyId);
  const requiresBook = activeAdapter?.requires_book === true;

  async function createImport() {
    setFormError('');
    setNotice('');
    if (!filename.trim().toLowerCase().endsWith('.csv')) {
      setFormError('登记通道当前仅接受 CSV 文件（.csv）。');
      return;
    }
    if (!content.trim()) {
      setFormError('请粘贴 CSV 文本内容（含表头行）。');
      return;
    }
    if (requiresBook && !formBookId) {
      setFormError('该通道的导入任务必须指定账套（book_id）。');
      return;
    }
    setBusy(true);
    try {
      const body: Record<string, unknown> = {
        company_id: companyId,
        channel: formChannel,
        filename: filename.trim(),
        content,
        idempotency_key: idempotencyKey.trim() || undefined,
        auto_run: autoRun,
        sync_mode: syncMode,
      };
      if (templateId) body.template_id = templateId;
      if (requiresBook) {
        body.book_id = formBookId;
      }
      const result = await api<ConnectorImportDetail & { idempotent?: boolean }>(
        '/connectors/imports',
        session,
        { method: 'POST', body },
      );
      setNotice(
        result.idempotent
          ? `幂等键命中，返回已有导入任务：${result.filename}`
          : `导入任务已创建：${result.filename}（${result.state_label ?? result.state}）`,
      );
      setContent('');
      setFilename('');
      setIdempotencyKey(newIdempotencyKey());
      setSelectedId(result.id);
      setDetail(result);
      onRefresh();
    } catch (failure) {
      setFormError(errorMessage(failure));
    } finally {
      setBusy(false);
    }
  }

  async function runSelected() {
    if (!detail) return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const result = await api<ConnectorImportDetail>(
        `/connectors/imports/${encodeURIComponent(detail.id)}/run`,
        session,
        { method: 'POST' },
      );
      setDetail(result);
      setNotice(`导入任务已执行：${result.state_label ?? result.state}`);
      onRefresh();
    } catch (failure) {
      setError(errorMessage(failure));
    } finally {
      setBusy(false);
    }
  }

  async function runDue() {
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const result = await api<{ dispatched: number }>(
        `/connectors/imports/run-due?${connectorsQuery({ company_id: companyId })}`,
        session,
        { method: 'POST' },
      );
      setNotice(`到期调度已执行：本次执行 ${result.dispatched} 个排队导入任务。`);
      onRefresh();
    } catch (failure) {
      setError(errorMessage(failure));
    } finally {
      setBusy(false);
    }
  }

  function selectImport(item: ConnectorImport) {
    setSelectedId(item.id);
    setDetailError('');
  }

  return (
    <>
      {error ? (
        <div className="dw-alert" role="alert">
          {error}
        </div>
      ) : null}
      {notice ? (
        <div className="dw-notice" role="status">
          {notice}
        </div>
      ) : null}

      <div className="lw-section">
        <div className="lw-section-head">
          <h3>登记导入任务</h3>
          <small className="lw-muted">
            仅解析你登记的 CSV
            文本并按通道契约登记；业务联动通道写入对应业务表或登记关联（付款台账、银行流水行、银行回单匹配、出管/OA
            记录与异常池），不连接外部系统，不自动审批或生成凭证。
          </small>
        </div>
        {formError ? (
          <div className="dw-alert" role="alert">
            {formError}
          </div>
        ) : null}
        <div className="lw-form">
          <div className="lw-form-grid">
            <label className="dw-field">
              <span>通道</span>
              <select
                aria-label="通道"
                value={formChannel}
                onChange={(event) => {
                  const next = event.target.value as ConnectorChannel;
                  setFormChannel(next);
                  setTemplateId('');
                  const nextAdapter = adapters.find((item) => item.channel === next);
                  if (nextAdapter?.requires_book) setFormBookId(currentBookId);
                }}
              >
                {connectorChannels.map((channel) => (
                  <option key={channel} value={channel}>
                    {connectorChannelLabels[channel]}
                  </option>
                ))}
              </select>
            </label>
            <label className="dw-field">
              <span>同步方式</span>
              <select
                aria-label="同步方式"
                value={syncMode}
                onChange={(event) => setSyncMode(event.target.value as ConnectorSyncMode)}
              >
                {connectorSyncModes.map((mode) => (
                  <option key={mode} value={mode}>
                    {connectorSyncModeLabels[mode]}
                  </option>
                ))}
              </select>
            </label>
            {requiresBook ? (
              <label className="dw-field">
                <span>账套（该通道必须指定）</span>
                <select
                  aria-label="账套"
                  value={formBookId}
                  onChange={(event) => setFormBookId(event.target.value)}
                >
                  <option value="">请选择账套</option>
                  {companyBooks.map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.name} · {item.period}
                    </option>
                  ))}
                </select>
              </label>
            ) : null}
            <label className="dw-field">
              <span>模板版本</span>
              <select
                aria-label="模板版本"
                value={templateId}
                onChange={(event) => setTemplateId(event.target.value)}
              >
                <option value="">使用内置默认模板</option>
                {channelTemplates.map((template) => (
                  <option key={template.id} value={template.id}>
                    {template.name} · v{template.version}
                    {template.builtin ? ' · 内置' : ''}
                  </option>
                ))}
              </select>
            </label>
            <label className="dw-field">
              <span>文件名（.csv）</span>
              <input
                value={filename}
                placeholder="合成样例.csv"
                onChange={(event) => setFilename(event.target.value)}
              />
            </label>
            <label className="dw-field">
              <span>幂等键（≥8 字；同公司同通道同幂等键返回已有任务）</span>
              <input
                value={idempotencyKey}
                onChange={(event) => setIdempotencyKey(event.target.value)}
              />
            </label>
          </div>
          <label className="dw-field">
            <span>
              CSV 文本内容（含表头行
              {activeAdapter ? `，示例表头：${sampleCsvHeader(activeAdapter)}` : ''}）
            </span>
            <textarea
              rows={5}
              value={content}
              placeholder={activeAdapter ? `${sampleCsvHeader(activeAdapter)}\n...` : ''}
              onChange={(event) => setContent(event.target.value)}
            />
          </label>
          <label className="lw-check">
            <input
              type="checkbox"
              checked={autoRun}
              onChange={(event) => setAutoRun(event.target.checked)}
            />
            创建后立即处理（取消勾选则保持排队，可稍后手动执行；到期调度须由外部 cron 或操作员调用
            run-due）
          </label>
          <div className="lw-actions">
            <button type="button" disabled={busy} onClick={() => void createImport()}>
              {busy ? '处理中…' : '登记导入任务'}
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => setIdempotencyKey(newIdempotencyKey())}
            >
              生成新幂等键
            </button>
            <button
              type="button"
              disabled={busy}
              title="到期调度需外部 cron 或操作员调用 run-due，本项不内置定时器"
              onClick={() => void runDue()}
            >
              执行到期调度
            </button>
          </div>
        </div>
      </div>

      <div className="lw-section">
        <div className="lw-section-head">
          <h3>导入任务列表</h3>
          <div className="lw-filters">
            <label className="dw-field">
              <span>通道</span>
              <select
                value={channelFilter}
                onChange={(event) => {
                  setChannelFilter(event.target.value as 'all' | ConnectorChannel);
                  setOffset(0);
                }}
              >
                <option value="all">全部通道</option>
                {connectorChannels.map((channel) => (
                  <option key={channel} value={channel}>
                    {connectorChannelLabels[channel]}
                  </option>
                ))}
              </select>
            </label>
            <label className="dw-field">
              <span>状态</span>
              <select
                value={stateFilter}
                onChange={(event) => {
                  setStateFilter(event.target.value);
                  setOffset(0);
                }}
              >
                <option value="all">全部状态</option>
                {Object.entries(connectorImportStateLabels).map(([value, label]) => (
                  <option key={value} value={value}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
          </div>
        </div>
        {loading && imports.length === 0 ? (
          <p className="dw-empty">正在加载导入任务…</p>
        ) : imports.length === 0 ? (
          <p className="dw-empty">暂无符合条件的导入任务。</p>
        ) : (
          <div className="lw-table-wrap">
            <table className="lw-table">
              <thead>
                <tr>
                  <th>文件</th>
                  <th>通道</th>
                  <th>同步方式</th>
                  <th>状态</th>
                  <th>总行数</th>
                  <th>已登记 / 重复 / 失败</th>
                  <th>创建时间</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {imports.map((item) => (
                  <tr key={item.id} className={item.id === selectedId ? 'is-selected' : undefined}>
                    <td>{item.filename}</td>
                    <td>
                      {connectorChannelLabels[item.channel as ConnectorChannel] ??
                        item.channel_label ??
                        item.channel}
                    </td>
                    <td>
                      {item.sync_mode_label ??
                        connectorSyncModeLabels[item.sync_mode as ConnectorSyncMode] ??
                        item.sync_mode ??
                        '—'}
                    </td>
                    <td>
                      <span className={`cn-tag cn-tone-${connectorImportTone(item.state)}`}>
                        {item.state_label ?? connectorImportStateLabels[item.state] ?? item.state}
                      </span>
                    </td>
                    <td>{item.total_rows}</td>
                    <td>
                      {item.accepted_rows} / {item.duplicate_rows} / {item.rejected_rows}
                    </td>
                    <td>{poolTimeText(item.created_at)}</td>
                    <td>
                      <button type="button" className="lw-link" onClick={() => selectImport(item)}>
                        查看详情
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <div className="ep-pager">
          <button
            type="button"
            disabled={offset === 0}
            onClick={() => setOffset((value) => Math.max(0, value - PAGE_SIZE))}
          >
            上一页
          </button>
          <span>
            第 {total === 0 ? 0 : offset + 1}–{Math.min(offset + imports.length, total)} 条，共{' '}
            {total} 条
          </span>
          <button
            type="button"
            disabled={offset + imports.length >= total}
            onClick={() => setOffset((value) => value + PAGE_SIZE)}
          >
            下一页
          </button>
        </div>
      </div>

      {selectedId ? (
        <div className="lw-section">
          <div className="lw-section-head">
            <h3>导入任务详情</h3>
            {detail ? (
              <div className="lw-actions">
                {detail.state === 'queued' ? (
                  <button type="button" disabled={busy} onClick={() => void runSelected()}>
                    {busy ? '执行中…' : '执行导入'}
                  </button>
                ) : null}
              </div>
            ) : null}
          </div>
          {detailError ? (
            <div className="dw-alert" role="alert">
              {detailError}
            </div>
          ) : null}
          {detailLoading && !detail ? <p className="dw-empty">正在加载导入详情…</p> : null}
          {detail && detail.id === selectedId ? (
            <>
              <dl className="lw-kv">
                <div>
                  <dt>文件</dt>
                  <dd>
                    {detail.filename}（{detail.file_size} 字节）
                  </dd>
                </div>
                <div>
                  <dt>状态</dt>
                  <dd>{detail.state_label ?? detail.state}</dd>
                </div>
                <div>
                  <dt>通道 / 模板版本</dt>
                  <dd>
                    {connectorChannelLabels[detail.channel as ConnectorChannel] ??
                      detail.channel_label ??
                      detail.channel}{' '}
                    · v{detail.template_version}
                  </dd>
                </div>
                <div>
                  <dt>账套 / 同步方式</dt>
                  <dd>
                    {detail.book_id
                      ? (books.find((item) => item.id === detail.book_id)?.name ?? detail.book_id)
                      : '未指定'}
                    {' / '}
                    {detail.sync_mode_label ??
                      connectorSyncModeLabels[detail.sync_mode as ConnectorSyncMode] ??
                      detail.sync_mode}
                  </dd>
                </div>
                <div>
                  <dt>文件 SHA-256</dt>
                  <dd className="cn-code">{detail.file_sha256}</dd>
                </div>
                <div>
                  <dt>幂等键</dt>
                  <dd className="cn-code">{detail.idempotency_key}</dd>
                </div>
                <div>
                  <dt>创建 / 完成</dt>
                  <dd>
                    {poolTimeText(detail.created_at)} /{' '}
                    {detail.finished_at ? poolTimeText(detail.finished_at) : '尚未完成'}
                  </dd>
                </div>
                {detail.error_message ? (
                  <div>
                    <dt>任务错误</dt>
                    <dd>{detail.error_message}</dd>
                  </div>
                ) : null}
              </dl>
              {detail.rows.length === 0 ? (
                <p className="dw-empty">该导入任务尚未处理或没有数据行。</p>
              ) : (
                <div className="lw-table-wrap">
                  <table className="lw-table">
                    <thead>
                      <tr>
                        <th>行号</th>
                        <th>状态</th>
                        <th>来源键</th>
                        <th>代码</th>
                        <th>信息</th>
                      </tr>
                    </thead>
                    <tbody>
                      {detail.rows.map((row) => (
                        <tr key={row.id}>
                          <td>{row.row_number}</td>
                          <td>
                            <span
                              className={`cn-tag cn-tone-${row.state === 'rejected' ? 'danger' : row.state === 'duplicate' ? 'pending' : 'ok'}`}
                            >
                              {row.state_label ?? connectorRowStateLabels[row.state] ?? row.state}
                            </span>
                          </td>
                          <td className="cn-code">{row.external_key || '—'}</td>
                          <td>{row.code || '—'}</td>
                          <td>{row.message || '—'}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
              {detail.errors.length > 0 ? (
                <div className="cn-subsection">
                  <h4>该导入任务的错误行（{detail.errors.length}）</h4>
                  <div className="lw-table-wrap">
                    <table className="lw-table">
                      <thead>
                        <tr>
                          <th>行号</th>
                          <th>状态</th>
                          <th>错误信息</th>
                          <th>尝试次数</th>
                        </tr>
                      </thead>
                      <tbody>
                        {detail.errors.map((item) => (
                          <tr key={item.id}>
                            <td>{item.row_number}</td>
                            <td>
                              <span className={`cn-tag cn-tone-${connectorErrorTone(item.state)}`}>
                                {item.state_label ??
                                  connectorErrorStateLabels[item.state] ??
                                  item.state}
                              </span>
                            </td>
                            <td>{item.message}</td>
                            <td>{item.attempts}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              ) : null}
            </>
          ) : null}
        </div>
      ) : null}
    </>
  );
}

function ConnectorRecordsPanel({
  session,
  companyId,
  books,
  currentBookId,
  refreshKey,
}: {
  session: Session;
  companyId: string;
  books: BookChoice[];
  currentBookId: string;
  refreshKey: number;
}) {
  const [mode, setMode] = useState<'records' | 'matches'>('records');
  const [channelFilter, setChannelFilter] = useState<'all' | ConnectorChannel>('all');
  const [search, setSearch] = useState('');
  const [bookFilter, setBookFilter] = useState(currentBookId);
  const [statusFilter, setStatusFilter] = useState('all');
  const [offset, setOffset] = useState(0);
  const [records, setRecords] = useState<ConnectorRecord[]>([]);
  const [recordsTotal, setRecordsTotal] = useState(0);
  const [matches, setMatches] = useState<ConnectorBankMatch[]>([]);
  const [matchesTotal, setMatchesTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const companyBooks = books.filter((item) => item.company_id === companyId);

  useEffect(() => {
    if (mode !== 'records') return;
    const controller = new AbortController();
    setLoading(true);
    setError('');
    api<ConnectorRecordsResponse>(
      `/connectors/records?${connectorsQuery({
        company_id: companyId,
        channel: channelFilter === 'all' ? undefined : channelFilter,
        search: search.trim() || undefined,
        limit: PAGE_SIZE,
        offset,
      })}`,
      session,
      { signal: controller.signal, force: true },
    )
      .then((data) => {
        setRecords(data.records);
        setRecordsTotal(data.total);
      })
      .catch((failure: unknown) => {
        if (!isAbort(failure)) setError(errorMessage(failure));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [session, companyId, mode, channelFilter, search, offset, refreshKey]);

  useEffect(() => {
    if (mode !== 'matches') return;
    const controller = new AbortController();
    setLoading(true);
    setError('');
    api<ConnectorBankMatchesResponse>(
      `/connectors/bank-matches?${connectorsQuery({
        company_id: companyId,
        book_id: bookFilter || undefined,
        status: statusFilter === 'all' ? undefined : statusFilter,
        limit: PAGE_SIZE,
        offset,
      })}`,
      session,
      { signal: controller.signal, force: true },
    )
      .then((data) => {
        setMatches(data.matches);
        setMatchesTotal(data.total);
      })
      .catch((failure: unknown) => {
        if (!isAbort(failure)) setError(errorMessage(failure));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [session, companyId, mode, bookFilter, statusFilter, offset, refreshKey]);

  return (
    <>
      <div className="dw-mode-tabs" role="group" aria-label="业务登记与匹配">
        <button
          type="button"
          aria-pressed={mode === 'records'}
          className={mode === 'records' ? 'dw-chip is-active' : 'dw-chip'}
          onClick={() => {
            setMode('records');
            setOffset(0);
          }}
        >
          业务登记记录
        </button>
        <button
          type="button"
          aria-pressed={mode === 'matches'}
          className={mode === 'matches' ? 'dw-chip is-active' : 'dw-chip'}
          onClick={() => {
            setMode('matches');
            setOffset(0);
          }}
        >
          银行回单匹配
        </button>
      </div>
      {error ? (
        <div className="dw-alert" role="alert">
          {error}
        </div>
      ) : null}

      {mode === 'records' ? (
        <div className="lw-section">
          <div className="lw-section-head">
            <h3>业务登记记录</h3>
            <div className="lw-filters">
              <label className="dw-field">
                <span>通道</span>
                <select
                  aria-label="通道"
                  value={channelFilter}
                  onChange={(event) => {
                    setChannelFilter(event.target.value as 'all' | ConnectorChannel);
                    setOffset(0);
                  }}
                >
                  <option value="all">全部通道</option>
                  {connectorChannels.map((channel) => (
                    <option key={channel} value={channel}>
                      {connectorChannelLabels[channel]}
                    </option>
                  ))}
                </select>
              </label>
              <label className="dw-field">
                <span>来源键搜索</span>
                <input
                  aria-label="来源键搜索"
                  value={search}
                  onChange={(event) => {
                    setSearch(event.target.value);
                    setOffset(0);
                  }}
                />
              </label>
            </div>
          </div>
          {loading && records.length === 0 ? (
            <p className="dw-empty">正在加载业务登记记录…</p>
          ) : records.length === 0 ? (
            <p className="dw-empty">暂无符合条件的业务登记记录。</p>
          ) : (
            <div className="lw-table-wrap">
              <table className="lw-table">
                <thead>
                  <tr>
                    <th>通道</th>
                    <th>来源键</th>
                    <th>业务关联</th>
                    <th>状态</th>
                    <th>登记时间</th>
                  </tr>
                </thead>
                <tbody>
                  {records.map((item) => (
                    <tr key={item.id}>
                      <td>
                        {connectorChannelLabels[item.channel as ConnectorChannel] ??
                          item.channel_label ??
                          item.channel}
                      </td>
                      <td className="cn-code">{item.external_key}</td>
                      <td>
                        {item.links.length === 0
                          ? '—'
                          : item.links
                              .map(
                                (link) =>
                                  `${link.engine}${link.entity_type ? `/${link.entity_type}` : ''}:${link.status}`,
                              )
                              .join('；')}
                      </td>
                      <td>{item.engine_status ?? '—'}</td>
                      <td>{poolTimeText(item.created_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <div className="ep-pager">
            <button
              type="button"
              disabled={offset === 0}
              onClick={() => setOffset((value) => Math.max(0, value - PAGE_SIZE))}
            >
              上一页
            </button>
            <span>
              第 {recordsTotal === 0 ? 0 : offset + 1}–
              {Math.min(offset + records.length, recordsTotal)} 条，共 {recordsTotal} 条
            </span>
            <button
              type="button"
              disabled={offset + records.length >= recordsTotal}
              onClick={() => setOffset((value) => value + PAGE_SIZE)}
            >
              下一页
            </button>
          </div>
        </div>
      ) : (
        <div className="lw-section">
          <div className="lw-section-head">
            <h3>银行回单匹配</h3>
            <div className="lw-filters">
              <label className="dw-field">
                <span>账套</span>
                <select
                  aria-label="账套"
                  value={bookFilter}
                  onChange={(event) => {
                    setBookFilter(event.target.value);
                    setOffset(0);
                  }}
                >
                  <option value="">全部账套</option>
                  {companyBooks.map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.name} · {item.period}
                    </option>
                  ))}
                </select>
              </label>
              <label className="dw-field">
                <span>匹配状态</span>
                <select
                  aria-label="匹配状态"
                  value={statusFilter}
                  onChange={(event) => {
                    setStatusFilter(event.target.value);
                    setOffset(0);
                  }}
                >
                  <option value="all">全部状态</option>
                  <option value="matched">精确匹配</option>
                  <option value="manual">待人工处理</option>
                </select>
              </label>
            </div>
          </div>
          {loading && matches.length === 0 ? (
            <p className="dw-empty">正在加载银行回单匹配…</p>
          ) : matches.length === 0 ? (
            <p className="dw-empty">暂无符合条件的银行回单匹配记录。</p>
          ) : (
            <div className="lw-table-wrap">
              <table className="lw-table">
                <thead>
                  <tr>
                    <th>回单来源键</th>
                    <th>流水行</th>
                    <th>金额（元）</th>
                    <th>匹配状态</th>
                    <th>原因 / 异常池</th>
                    <th>登记时间</th>
                  </tr>
                </thead>
                <tbody>
                  {matches.map((item) => (
                    <tr key={item.id}>
                      <td className="cn-code">{item.receipt_external_key}</td>
                      <td>
                        {item.statement_line_id
                          ? `${item.statement_line_date ?? ''} ${item.statement_description ?? ''}`.trim()
                          : '—'}
                      </td>
                      <td>
                        {typeof item.statement_amount_cents === 'number'
                          ? (item.statement_amount_cents / 100).toFixed(2)
                          : '—'}
                      </td>
                      <td>{item.status_label}</td>
                      <td>
                        {item.reason || '—'}
                        {item.exception_item_id && (
                          <PoolItemLink
                            session={session}
                            itemId={item.exception_item_id}
                            book={books.find((b) => b.id === item.book_id)}
                          />
                        )}
                      </td>
                      <td>{poolTimeText(item.created_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <div className="ep-pager">
            <button
              type="button"
              disabled={offset === 0}
              onClick={() => setOffset((value) => Math.max(0, value - PAGE_SIZE))}
            >
              上一页
            </button>
            <span>
              第 {matchesTotal === 0 ? 0 : offset + 1}–
              {Math.min(offset + matches.length, matchesTotal)} 条，共 {matchesTotal} 条
            </span>
            <button
              type="button"
              disabled={offset + matches.length >= matchesTotal}
              onClick={() => setOffset((value) => value + PAGE_SIZE)}
            >
              下一页
            </button>
          </div>
        </div>
      )}
    </>
  );
}

export function ConnectorSourceFields({
  fields,
  raw,
}: {
  fields: ConnectorAdapter['fields'];
  raw: ConnectorError['raw'];
}) {
  const values = fields.filter(({ field }) => Object.prototype.hasOwnProperty.call(raw, field));
  return values.length ? (
    <dl className="ep-meta">
      {values.map(({ field, label }) => (
        <div key={field}>
          <dt>{label}</dt>
          <dd>{raw[field] || '未填写'}</dd>
        </div>
      ))}
    </dl>
  ) : (
    <p className="lw-muted">未匹配导入模板字段，请核对原始文件。</p>
  );
}

export function ConnectorCorrectionFields({
  fields,
  value,
  onChange,
  disabled,
}: {
  fields: ConnectorAdapter['fields'];
  value: string;
  onChange: (value: string) => void;
  disabled?: boolean;
}) {
  // The direct route only receives JSON initialized from the adapter. Keep the
  // same correction parser and retry protocol used by the full import editor.
  const parsed = parseCorrectionsJson(value, undefined);
  if (!parsed.ok) return <p role="alert">{parsed.message}</p>;
  return (
    <div className="lw-form-grid">
      {fields.map(({ field, label }) => (
        <label key={field} className="dw-field">
          <span>更正{label}</span>
          <input
            disabled={disabled}
            value={parsed.value[field] ?? ''}
            onChange={(event) =>
              onChange(JSON.stringify({ ...parsed.value, [field]: event.target.value }))
            }
          />
        </label>
      ))}
    </div>
  );
}

function ConnectorErrorsPanel({
  session,
  books,
  focusError,
  onBusyChange,
  companyId,
  adapters,
  canManage,
  refreshKey,
  onRefresh,
}: {
  session: Session;
  books?: BookChoice[];
  focusError?: PoolTrace;
  onBusyChange?: (busy: boolean) => void;
  companyId: string;
  adapters: ConnectorAdapter[];
  canManage: boolean;
  refreshKey: number;
  onRefresh: () => void;
}) {
  const [errors, setErrors] = useState<ConnectorError[]>([]);
  const [counts, setCounts] = useState<ConnectorErrorsResponse['counts']>({
    open: 0,
    taken_over: 0,
    resolved: 0,
  });
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [stateFilter, setStateFilter] = useState('all');
  const [channelFilter, setChannelFilter] = useState<'all' | ConnectorChannel>('all');
  const [offset, setOffset] = useState(0);
  const [selectedId, setSelectedId] = useState(focusError?.error_id ?? '');
  const [detail, setDetail] = useState<ConnectorError | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState('');
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState('');
  const [takeoverNote, setTakeoverNote] = useState('');
  const [correctionsText, setCorrectionsText] = useState('');
  const [retryNote, setRetryNote] = useState('');
  const [resolveNote, setResolveNote] = useState('');

  useEffect(() => {
    onBusyChange?.(busy);
    return () => onBusyChange?.(false);
  }, [busy, onBusyChange]);

  useEffect(() => {
    if (focusError) return;
    const controller = new AbortController();
    setLoading(true);
    setError('');
    api<ConnectorErrorsResponse>(
      `/connectors/errors?${connectorsQuery({
        company_id: companyId,
        channel: channelFilter === 'all' ? undefined : channelFilter,
        state: stateFilter === 'all' ? undefined : stateFilter,
        limit: PAGE_SIZE,
        offset,
      })}`,
      session,
      { signal: controller.signal, force: true },
    )
      .then((data) => {
        setErrors(data.errors);
        setCounts(data.counts);
        setTotal(data.total);
      })
      .catch((failure: unknown) => {
        if (!isAbort(failure)) setError(errorMessage(failure));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [session, companyId, stateFilter, channelFilter, offset, refreshKey, focusError]);

  useEffect(() => {
    if (!selectedId) return;
    const controller = new AbortController();
    setDetailLoading(true);
    setDetailError('');
    api<ConnectorError>(`/connectors/errors/${encodeURIComponent(selectedId)}`, session, {
      signal: controller.signal,
      force: true,
    })
      .then((data) => {
        if (controller.signal.aborted) return;
        if (
          data.company_id !== companyId ||
          data.id !== selectedId ||
          (focusError &&
            (data.import_id !== focusError.import_id || data.row_number !== focusError.row_number))
        )
          throw new Error('来源已变化，请返回复查。');
        setDetail(data);
        if (focusError)
          setCorrectionsText(
            errorCorrectionText(
              data,
              adapters.find((a) => a.channel === data.channel),
            ),
          );
      })
      .catch((failure: unknown) => {
        if (!controller.signal.aborted && !isAbort(failure)) {
          setDetail(null);
          setDetailError(errorMessage(failure));
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setDetailLoading(false);
      });
    return () => controller.abort();
  }, [selectedId, session, refreshKey, companyId, focusError, adapters]);

  function adapterFor(channel: string): ConnectorAdapter | undefined {
    return adapters.find((item) => item.channel === channel);
  }

  function selectError(item: ConnectorError) {
    setSelectedId(item.id);
    setDetail(item);
    setDetailError('');
    setActionError('');
    setNotice('');
    setTakeoverNote('');
    setRetryNote('');
    setResolveNote('');
    setCorrectionsText(errorCorrectionText(item, adapterFor(item.channel)));
  }

  async function act(kind: 'takeover' | 'retry' | 'resolve') {
    if (!detail) return;
    setActionError('');
    setNotice('');
    if (kind === 'resolve' && resolveNote.trim().length < 2) {
      setActionError('人工忽略须填写不少于 2 个字的说明。');
      return;
    }
    let parsed: { ok: true; value: Record<string, string> } | { ok: false; message: string } = {
      ok: true,
      value: {},
    };
    if (kind === 'retry') {
      parsed = parseCorrectionsJson(correctionsText, adapterFor(detail.channel));
      if (!parsed.ok) {
        setActionError(parsed.message);
        return;
      }
    }
    setBusy(true);
    try {
      if (kind === 'takeover') {
        const updated = await api<ConnectorError>(
          `/connectors/errors/${encodeURIComponent(detail.id)}/takeover`,
          session,
          {
            method: 'POST',
            body: { expected_version: detail.version, note: takeoverNote.trim() },
          },
        );
        setDetail(updated);
        setTakeoverNote('');
        setNotice('已接管该错误行，可在更正字段后重试。');
      } else if (kind === 'resolve') {
        const updated = await api<ConnectorError>(
          `/connectors/errors/${encodeURIComponent(detail.id)}/resolve`,
          session,
          {
            method: 'POST',
            body: {
              expected_version: detail.version,
              resolution_code: 'ignored',
              note: resolveNote.trim(),
            },
          },
        );
        setDetail(updated);
        setResolveNote('');
        setNotice('错误已标记为人工忽略并保留原始证据。');
      } else if (parsed.ok) {
        const retryResult = await api<{
          error: ConnectorError;
          resolved: boolean;
          import: ConnectorImport;
        }>(`/connectors/errors/${encodeURIComponent(detail.id)}/retry`, session, {
          method: 'POST',
          body: {
            expected_version: detail.version,
            corrections: parsed.value,
            note: retryNote.trim(),
          },
        });
        setDetail(retryResult.error);
        setRetryNote('');
        setCorrectionsText(
          errorCorrectionText(retryResult.error, adapterFor(retryResult.error.channel)),
        );
        setNotice(
          retryResult.resolved
            ? `更正成功并已登记（第 ${retryResult.error.attempts} 次尝试）。`
            : `重试仍未通过：${retryResult.error.message}`,
        );
      }
      onRefresh();
    } catch (failure) {
      setActionError(errorMessage(failure));
    } finally {
      setBusy(false);
    }
  }

  const actions = detail ? connectorErrorActionState(detail, canManage) : null;

  return (
    <>
      {error ? (
        <div className="dw-alert" role="alert">
          {error}
        </div>
      ) : null}
      {notice ? (
        <div className="dw-notice" role="status">
          {notice}
        </div>
      ) : null}

      {!focusError && (
        <div className="lw-section">
          <div className="lw-section-head">
            <h3>错误列表</h3>
            <div className="lw-filters">
              <label className="dw-field">
                <span>通道</span>
                <select
                  value={channelFilter}
                  onChange={(event) => {
                    setChannelFilter(event.target.value as 'all' | ConnectorChannel);
                    setOffset(0);
                  }}
                >
                  <option value="all">全部通道</option>
                  {connectorChannels.map((channel) => (
                    <option key={channel} value={channel}>
                      {connectorChannelLabels[channel]}
                    </option>
                  ))}
                </select>
              </label>
              <label className="dw-field">
                <span>状态</span>
                <select
                  value={stateFilter}
                  onChange={(event) => {
                    setStateFilter(event.target.value);
                    setOffset(0);
                  }}
                >
                  <option value="all">全部状态</option>
                  {Object.entries(connectorErrorStateLabels).map(([value, label]) => (
                    <option key={value} value={value}>
                      {label}
                    </option>
                  ))}
                </select>
              </label>
            </div>
          </div>
          <div className="ep-counts">
            <span>待处理 {counts.open}</span>
            <span>已接管 {counts.taken_over}</span>
            <span>已解决 {counts.resolved}</span>
            <span>当前筛选共 {total} 条</span>
          </div>
          {loading && errors.length === 0 ? (
            <p className="dw-empty">正在加载错误列表…</p>
          ) : errors.length === 0 ? (
            <p className="dw-empty">暂无符合条件的错误行。</p>
          ) : (
            <div className="lw-table-wrap">
              <table className="lw-table">
                <thead>
                  <tr>
                    <th>通道</th>
                    <th>行号</th>
                    <th>错误信息</th>
                    <th>状态</th>
                    <th>尝试次数</th>
                    <th>创建时间</th>
                    <th>操作</th>
                  </tr>
                </thead>
                <tbody>
                  {errors.map((item) => (
                    <tr
                      key={item.id}
                      className={item.id === selectedId ? 'is-selected' : undefined}
                    >
                      <td>
                        {connectorChannelLabels[item.channel as ConnectorChannel] ??
                          item.channel_label ??
                          item.channel}
                      </td>
                      <td>{item.row_number}</td>
                      <td>{item.message}</td>
                      <td>
                        <span className={`cn-tag cn-tone-${connectorErrorTone(item.state)}`}>
                          {item.state_label ?? connectorErrorStateLabels[item.state] ?? item.state}
                        </span>
                      </td>
                      <td>{item.attempts}</td>
                      <td>{poolTimeText(item.created_at)}</td>
                      <td>
                        <button type="button" className="lw-link" onClick={() => selectError(item)}>
                          查看并处理
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <div className="ep-pager">
            <button
              type="button"
              disabled={offset === 0}
              onClick={() => setOffset((value) => Math.max(0, value - PAGE_SIZE))}
            >
              上一页
            </button>
            <span>
              第 {total === 0 ? 0 : offset + 1}–{Math.min(offset + errors.length, total)} 条，共{' '}
              {total} 条
            </span>
            <button
              type="button"
              disabled={offset + errors.length >= total}
              onClick={() => setOffset((value) => value + PAGE_SIZE)}
            >
              下一页
            </button>
          </div>
        </div>
      )}

      {selectedId ? (
        <div className="lw-section">
          <div className="lw-section-head">
            <h3>错误处理</h3>
          </div>
          {detailError ? (
            <div className="dw-alert" role="alert">
              {detailError}
            </div>
          ) : null}
          {detailLoading && !detail ? <p className="dw-empty">正在加载错误详情…</p> : null}
          {actionError ? (
            <div className="dw-alert" role="alert">
              {actionError}
            </div>
          ) : null}
          {detail ? (
            <>
              <dl className="lw-kv">
                <div>
                  <dt>通道 / 行号</dt>
                  <dd>
                    {connectorChannelLabels[detail.channel as ConnectorChannel] ??
                      detail.channel_label ??
                      detail.channel}{' '}
                    · 第 {detail.row_number} 行
                  </dd>
                </div>
                <div>
                  <dt>状态 / 版本</dt>
                  <dd>
                    {detail.state_label ?? connectorErrorStateLabels[detail.state] ?? detail.state}{' '}
                    · v{detail.version}
                  </dd>
                </div>
                <div>
                  <dt>错误代码 / 信息</dt>
                  <dd>
                    {detail.code} · {detail.message}
                  </dd>
                </div>
                <div>
                  <dt>尝试次数 / 接管人</dt>
                  <dd>
                    {detail.attempts} 次 · {detail.assignee_name ?? detail.assignee_id ?? '未接管'}
                  </dd>
                </div>
                <div>
                  <dt>处理结果</dt>
                  <dd>
                    {detail.state === 'resolved'
                      ? `${detail.resolution_code_label ?? connectorResolutionLabels[detail.resolution_code ?? ''] ?? detail.resolution_code ?? '已解决'}${detail.resolution_note ? `：${detail.resolution_note}` : ''}（${detail.resolved_by_name ?? detail.resolved_by ?? ''} · ${poolTimeText(detail.resolved_at)}）`
                      : '未解决（原始文件、原始行数据与错误信息保留）'}
                  </dd>
                </div>
              </dl>
              {!focusError && (
                <PoolItemLink
                  session={session}
                  itemId={detail.exception_item_id}
                  book={books?.find((b) => b.id === detail.book_id)}
                />
              )}
              <details className="lw-details" open={!!focusError}>
                <summary>原始行数据</summary>
                {focusError ? (
                  <ConnectorSourceFields
                    fields={adapterFor(detail.channel)?.fields ?? []}
                    raw={detail.raw}
                  />
                ) : (
                  <pre className="cn-json">{JSON.stringify(detail.raw, null, 2)}</pre>
                )}
              </details>
              {actions?.blockedReason ? <p className="lw-muted">{actions.blockedReason}</p> : null}
              {actions?.canTakeover ? (
                <div className="cn-edit">
                  <h4>接管</h4>
                  <div className="lw-form-grid">
                    <label className="dw-field">
                      <span>接管说明（可选）</span>
                      <input
                        value={takeoverNote}
                        maxLength={500}
                        onChange={(event) => setTakeoverNote(event.target.value)}
                      />
                    </label>
                  </div>
                  <div className="lw-actions">
                    <button type="button" disabled={busy} onClick={() => void act('takeover')}>
                      接管该错误
                    </button>
                  </div>
                </div>
              ) : null}
              {actions?.canRetry ? (
                <div className="cn-edit">
                  <h4>更正字段并重试</h4>
                  {focusError && adapterFor(detail.channel)?.fields.length ? (
                    <>
                      <p className="lw-sub">
                        请按原件核对下列字段，只修改有误的值。更正后系统会重新校验并保留原始行。
                      </p>
                      <ConnectorCorrectionFields
                        fields={adapterFor(detail.channel)!.fields}
                        value={correctionsText}
                        onChange={setCorrectionsText}
                        disabled={busy}
                      />
                    </>
                  ) : (
                    <>
                      <p className="lw-sub">
                        更正内容为字段到字符串值的 JSON
                        对象，字段名须属于该通道适配器契约；行数据会按模板重新解析与校验。
                      </p>
                      <label className="dw-field">
                        <span>更正值（JSON 对象）</span>
                        <textarea
                          aria-label="更正值（JSON 对象）"
                          rows={7}
                          value={correctionsText}
                          spellCheck={false}
                          onChange={(event) => setCorrectionsText(event.target.value)}
                        />
                      </label>
                    </>
                  )}
                  <div className="lw-form-grid">
                    <label className="dw-field">
                      <span>重试说明（可选）</span>
                      <input
                        value={retryNote}
                        maxLength={500}
                        onChange={(event) => setRetryNote(event.target.value)}
                      />
                    </label>
                  </div>
                  <div className="lw-actions">
                    <button type="button" disabled={busy} onClick={() => void act('retry')}>
                      {busy ? '重试中…' : '重试并更正'}
                    </button>
                  </div>
                </div>
              ) : null}
              {actions?.canResolve ? (
                <div className="cn-edit">
                  <h4>人工忽略（保留证据）</h4>
                  <div className="lw-form-grid">
                    <label className="dw-field">
                      <span>忽略说明（2–500 字）</span>
                      <input
                        value={resolveNote}
                        maxLength={500}
                        onChange={(event) => setResolveNote(event.target.value)}
                      />
                    </label>
                  </div>
                  <div className="lw-actions">
                    <button type="button" disabled={busy} onClick={() => void act('resolve')}>
                      标记人工忽略
                    </button>
                  </div>
                </div>
              ) : null}
            </>
          ) : null}
        </div>
      ) : null}
    </>
  );
}

function ConnectorTemplatesPanel({
  session,
  companyId,
  adapters,
  refreshKey,
  onRefresh,
}: {
  session: Session;
  companyId: string;
  adapters: ConnectorAdapter[];
  refreshKey: number;
  onRefresh: () => void;
}) {
  const [templates, setTemplates] = useState<ConnectorTemplate[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [draftChannel, setDraftChannel] = useState<ConnectorChannel>('tax_invoice_list');

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError('');
    api<ConnectorTemplatesResponse>(
      `/connectors/templates?${connectorsQuery({ company_id: companyId })}`,
      session,
      { signal: controller.signal, force: true },
    )
      .then((data) => setTemplates(data.templates))
      .catch((failure: unknown) => {
        if (!isAbort(failure)) setError(errorMessage(failure));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [session, companyId, refreshKey]);

  const adapter = adapters.find((item) => item.channel === draftChannel);

  return (
    <>
      {error ? (
        <div className="dw-alert" role="alert">
          {error}
        </div>
      ) : null}
      {notice ? (
        <div className="dw-notice" role="status">
          {notice}
        </div>
      ) : null}

      <div className="lw-section">
        <div className="lw-section-head">
          <h3>登记模板版本</h3>
          <small className="lw-muted">
            同一通道每次登记生成新版本；映射为“字段 → CSV 列名”，内置默认模板始终可用。
          </small>
        </div>
        <div className="dw-mode-tabs" role="group" aria-label="模板通道">
          {connectorChannels.map((channel) => (
            <button
              key={channel}
              type="button"
              aria-pressed={draftChannel === channel}
              className={draftChannel === channel ? 'dw-chip is-active' : 'dw-chip'}
              onClick={() => setDraftChannel(channel)}
            >
              {connectorChannelLabels[channel]}
            </button>
          ))}
        </div>
        {adapters.length === 0 ? (
          <p className="dw-empty">适配器契约尚未加载（请确认连接器概览可访问）。</p>
        ) : adapter ? (
          <TemplateForm
            key={adapter.channel}
            session={session}
            companyId={companyId}
            adapter={adapter}
            onCreated={(name) => {
              setNotice(`模板版本已登记：${name}`);
              onRefresh();
            }}
          />
        ) : (
          <p className="dw-empty">未找到该通道的适配器契约。</p>
        )}
      </div>

      <div className="lw-section">
        <div className="lw-section-head">
          <h3>模板版本列表</h3>
          <small className="lw-muted">共 {templates.length} 个版本</small>
        </div>
        {loading && templates.length === 0 ? (
          <p className="dw-empty">正在加载模板版本…</p>
        ) : templates.length === 0 ? (
          <p className="dw-empty">尚未登记自定义模板版本，将使用内置默认模板。</p>
        ) : (
          <div className="cn-cards">
            {templates.map((template) => (
              <article key={template.id} className="cn-card">
                <header>
                  <strong>
                    {template.name} · v{template.version}
                  </strong>
                  <span className="cn-tag is-muted">
                    {connectorChannelLabels[template.channel as ConnectorChannel] ??
                      template.channel_label ??
                      template.channel}
                  </span>
                  {template.builtin ? <span className="cn-tag is-ok">内置</span> : null}
                </header>
                <p className="lw-sub">
                  {template.note || '无备注'} · 登记人{' '}
                  {template.created_by_name ?? template.created_by} ·{' '}
                  {poolTimeText(template.created_at)}
                </p>
                <div className="lw-table-wrap">
                  <table className="lw-table">
                    <thead>
                      <tr>
                        <th>字段</th>
                        <th>CSV 列名</th>
                        <th>必填</th>
                      </tr>
                    </thead>
                    <tbody>
                      {(template.columns ?? []).map((column) => (
                        <tr key={column.field}>
                          <td>
                            {column.label}（{column.field}）
                          </td>
                          <td>{column.header ?? '—'}</td>
                          <td>{column.required ? '是' : '否'}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <details className="lw-details">
                  <summary>选项与映射 JSON</summary>
                  <pre className="cn-json">
                    {JSON.stringify(
                      { mapping: template.mapping, options: template.options },
                      null,
                      2,
                    )}
                  </pre>
                </details>
              </article>
            ))}
          </div>
        )}
      </div>
    </>
  );
}

function TemplateForm({
  session,
  companyId,
  adapter,
  onCreated,
}: {
  session: Session;
  companyId: string;
  adapter: ConnectorAdapter;
  onCreated: (name: string) => void;
}) {
  const [draft, setDraft] = useState<ConnectorTemplateDraft>(() => emptyTemplateDraft(adapter));
  const [formError, setFormError] = useState('');
  const [busy, setBusy] = useState(false);

  function setMapping(field: string, value: string) {
    setDraft((current) => ({ ...current, mapping: { ...current.mapping, [field]: value } }));
  }

  async function submit() {
    setFormError('');
    const problems = templateDraftErrors(draft, adapter);
    if (problems.length > 0) {
      setFormError(problems.join(' '));
      return;
    }
    setBusy(true);
    try {
      await api('/connectors/templates', session, {
        method: 'POST',
        body: templatePayload(companyId, draft, adapter),
      });
      onCreated(draft.name.trim());
      setDraft((current) => ({ ...current, note: '' }));
    } catch (failure) {
      setFormError(errorMessage(failure));
    } finally {
      setBusy(false);
    }
  }

  function fillDefaults() {
    setDraft((current) => {
      const defaults = emptyTemplateDraft(adapter);
      return { ...current, mapping: defaults.mapping };
    });
  }

  return (
    <div className="lw-form">
      {formError ? (
        <div className="dw-alert" role="alert">
          {formError}
        </div>
      ) : null}
      <div className="lw-form-grid">
        <label className="dw-field">
          <span>模板名称</span>
          <input
            value={draft.name}
            maxLength={80}
            onChange={(event) => setDraft((current) => ({ ...current, name: event.target.value }))}
          />
        </label>
        <label className="dw-field">
          <span>日期格式</span>
          <select
            value={draft.date_format}
            onChange={(event) =>
              setDraft((current) => ({
                ...current,
                date_format: event.target.value as ConnectorDateFormat,
              }))
            }
          >
            {connectorDateFormats.map((value) => (
              <option key={value} value={value}>
                {connectorDateFormatLabels[value]}
              </option>
            ))}
          </select>
        </label>
        <label className="lw-check">
          <input
            type="checkbox"
            checked={draft.allow_grouping}
            onChange={(event) =>
              setDraft((current) => ({ ...current, allow_grouping: event.target.checked }))
            }
          />
          金额允许千分位分组（如 1,234.56）
        </label>
      </div>
      <div className="lw-form-grid">
        {adapter.fields.map((field) => (
          <label key={field.field} className="dw-field">
            <span>
              {field.label}（{field.field}
              {field.required ? '，必填' : ''}）
            </span>
            <input
              value={draft.mapping[field.field] ?? ''}
              maxLength={60}
              placeholder={field.default_header || field.label}
              onChange={(event) => setMapping(field.field, event.target.value)}
            />
          </label>
        ))}
      </div>
      <label className="dw-field">
        <span>备注（可选，≤500 字）</span>
        <input
          value={draft.note}
          maxLength={500}
          onChange={(event) => setDraft((current) => ({ ...current, note: event.target.value }))}
        />
      </label>
      <div className="lw-actions">
        <button type="button" disabled={busy} onClick={() => void submit()}>
          {busy ? '登记中…' : '登记模板版本'}
        </button>
        <button type="button" disabled={busy} onClick={fillDefaults}>
          按契约填充默认映射
        </button>
      </div>
    </div>
  );
}

function ConnectorAuditPanel({
  session,
  companyId,
  refreshKey,
}: {
  session: Session;
  companyId: string;
  refreshKey: number;
}) {
  const [events, setEvents] = useState<ConnectorAuditEvent[]>([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError('');
    api<ConnectorAuditResponse>(
      `/connectors/audit?${connectorsQuery({
        company_id: companyId,
        limit: AUDIT_PAGE_SIZE,
        offset,
      })}`,
      session,
      { signal: controller.signal, force: true },
    )
      .then((data) => {
        setEvents(data.events);
        setTotal(data.total);
      })
      .catch((failure: unknown) => {
        if (!isAbort(failure)) setError(errorMessage(failure));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [session, companyId, offset, refreshKey]);

  return (
    <div className="lw-section">
      <div className="lw-section-head">
        <h3>连接器审计日志</h3>
        <small className="lw-muted">共 {total} 条只追加审计事件</small>
      </div>
      {error ? (
        <div className="dw-alert" role="alert">
          {error}
        </div>
      ) : null}
      {loading && events.length === 0 ? (
        <p className="dw-empty">正在加载审计日志…</p>
      ) : events.length === 0 ? (
        <p className="dw-empty">暂无审计事件。</p>
      ) : (
        <div className="lw-table-wrap">
          <table className="lw-table">
            <thead>
              <tr>
                <th>时间</th>
                <th>动作</th>
                <th>通道</th>
                <th>对象</th>
                <th>操作人</th>
                <th>详情</th>
              </tr>
            </thead>
            <tbody>
              {events.map((event) => (
                <tr key={event.id}>
                  <td>{poolTimeText(event.created_at)}</td>
                  <td>{event.action_label ?? event.action}</td>
                  <td>
                    {event.channel_label ??
                      (event.channel
                        ? (connectorChannelLabels[event.channel as ConnectorChannel] ??
                          event.channel)
                        : '—')}
                  </td>
                  <td className="cn-code">
                    {event.object_type} / {event.object_id.slice(0, 16)}
                  </td>
                  <td>{event.actor_name ?? event.actor_id ?? '系统'}</td>
                  <td className="cn-code">{JSON.stringify(event.detail)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <div className="ep-pager">
        <button
          type="button"
          disabled={offset === 0}
          onClick={() => setOffset((value) => Math.max(0, value - AUDIT_PAGE_SIZE))}
        >
          上一页
        </button>
        <span>
          第 {total === 0 ? 0 : offset + 1}–{Math.min(offset + events.length, total)} 条，共 {total}{' '}
          条
        </span>
        <button
          type="button"
          disabled={offset + events.length >= total}
          onClick={() => setOffset((value) => value + AUDIT_PAGE_SIZE)}
        >
          下一页
        </button>
      </div>
    </div>
  );
}
