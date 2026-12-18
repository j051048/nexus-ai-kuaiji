import { useEffect, useRef, useState } from 'react';
import { api, errorMessage } from './api';
import type { Session } from './types';

/**
 * 集团合并底稿（正式合并口径，OPT06）。
 *
 * 与 FirmInsights 里的「管理合并试算」不同：这里展示的是基于合并范围版本、
 * 科目映射版本、已复核/已发布正式报表与已批准抵销调整生成并冻结来源清单的
 * 合并底稿。底稿一旦冻结，后续来源变化不会改写旧稿，只标记失效并给出差异
 * 责任人与「重新生成底稿」入口；范围不完整时明确标注「不代表全集团」。
 */

export interface WorkpaperResponsible {
  user_id: string;
  role: string;
}

export interface WorkpaperFreshnessReason {
  code: string;
  label: string;
  responsible?: WorkpaperResponsible[];
  details?: Record<string, unknown>;
}

export interface WorkpaperFreshnessAction {
  kind: string;
  method: string;
  path: string;
  label: string;
  steps: string[];
}

export interface WorkpaperFreshness {
  applicable: boolean;
  fresh: boolean;
  state: string;
  code?: string | null;
  reasons: WorkpaperFreshnessReason[];
  action?: WorkpaperFreshnessAction | null;
  regenerate?: {
    group_id: string;
    period: string;
    current_scope_version?: number | null;
    request?: { period: string; note?: string };
  } | null;
}

export interface WorkpaperSummary {
  assets_cents?: number;
  liabilities_cents?: number;
  equity_cents?: number;
  unclosed_profit_cents?: number;
  revenue_cents?: number;
  expense_cents?: number;
  profit_cents?: number;
  minority_net_assets_cents?: number;
  minority_profit_cents?: number;
  checks_passed?: boolean;
  redacted?: boolean;
  available?: boolean;
  reason?: string;
}

export interface WorkpaperRedaction {
  applied: boolean;
  readable_entity_count?: number;
  restricted_entity_count?: number;
  excluded_restricted_count?: number;
  aggregate_available?: boolean;
  notice?: string;
}

export interface WorkpaperManifest {
  manifest_version: number;
  reports?: { company_id: string; company_name?: string; report_version?: number }[];
  adjustments?: { id: string; description?: string }[];
  excluded_adjustments?: { id: string; reason?: string | null }[];
  vouchers?: { voucher_id: string; company_id: string; adjustment_id?: string }[];
  ledger_books?: { company_id: string; book_id: string; digest: string }[];
  completeness?: {
    complete: boolean;
    included?: { company_id: string; company_name?: string }[];
    excluded?: { company_id: string; company_name?: string }[];
  };
}

export interface GroupWorkpaper {
  id: string;
  group_id: string;
  period: string;
  version: number;
  status: string;
  scope_id: string;
  scope_version: number;
  scope_sha256: string;
  mapping_id?: string | null;
  mapping_version?: number | null;
  content_sha256: string;
  manifest_sha256?: string | null;
  freeze_version?: number | null;
  frozen_at?: string | null;
  frozen: boolean;
  freshness: WorkpaperFreshness;
  scope_complete: boolean;
  full_group: boolean;
  disclaimer: string;
  report_label: string;
  published: boolean;
  published_by?: string | null;
  published_at?: string | null;
  publish_note?: string | null;
  created_by: string;
  created_at: string;
  reviewed_by?: string | null;
  reviewed_at?: string | null;
  summary?: WorkpaperSummary | null;
  manifest?: WorkpaperManifest | null;
  redaction?: WorkpaperRedaction | null;
  can_review?: boolean;
}

export interface GroupConsolidationGroup {
  id: string;
  name: string;
  target_standard: string;
  target_standard_label?: string;
  active_scope?: {
    id: string;
    version: number;
    content_sha256: string;
    entity_count: number;
  } | null;
  latest_workpaper?: { id: string; period: string; version: number; status: string } | null;
}

export interface GroupConsolidationOverview {
  groups: GroupConsolidationGroup[];
  counts?: Record<string, number>;
}

function shortDigest(value?: string | null): string {
  if (!value) return '未冻结';
  return value.length > 16 ? `${value.slice(0, 12)}…${value.slice(-4)}` : value;
}

function stateTone(freshness: WorkpaperFreshness): string {
  if (freshness.state === 'fresh') return 'fresh';
  if (freshness.state === 'legacy') return 'legacy';
  if (freshness.state === 'superseded') return 'superseded';
  return 'stale';
}

function stateLabel(freshness: WorkpaperFreshness): string {
  if (freshness.state === 'fresh') return '来源适用（已冻结）';
  if (freshness.state === 'legacy') return '历史底稿（未冻结来源清单，不得补造）';
  if (freshness.state === 'superseded') return '已被新版本替代';
  return '来源已失效（旧稿保留，不得复核/发布/导出）';
}

function formatCents(cents?: number | null): string {
  if (cents === null || cents === undefined) return '—';
  const negative = cents < 0;
  const absolute = Math.abs(cents);
  const yuan = Math.floor(absolute / 100);
  const fen = String(absolute % 100).padStart(2, '0');
  return `${negative ? '-' : ''}${yuan.toLocaleString('en-US')}.${fen}`;
}

function freshnessDetails(details?: Record<string, unknown>): string {
  if (!details) return '';
  return Object.entries(details)
    .map(([key, value]) => {
      if (value === null || value === undefined) return `${key}=—`;
      if (typeof value === 'object') return `${key}=${JSON.stringify(value)}`;
      return `${key}=${String(value)}`;
    })
    .join('；');
}

export function GroupConsolidationWorkpaperView({
  workpaper,
  busy = false,
  onRegenerate,
  onPublish,
  onExport,
}: {
  workpaper: GroupWorkpaper;
  busy?: boolean;
  onRegenerate?: () => void;
  onPublish?: () => void;
  onExport?: () => void;
}) {
  const freshness = workpaper.freshness;
  const tone = stateTone(freshness);
  const fresh = freshness.fresh === true;
  const reasons = freshness.reasons ?? [];
  const summary = workpaper.summary ?? null;
  const manifest = workpaper.manifest ?? null;
  const steps = freshness.action?.steps ?? [];
  const regenerateLabel = freshness.action?.label || '重新生成底稿';
  return (
    <div
      className="group-consolidation-workpaper"
      data-workpaper-id={workpaper.id}
      data-version={workpaper.version}
      data-freshness={freshness.state}
    >
      <header className="group-consolidation-head">
        <h3>{workpaper.report_label}</h3>
        <p className="group-consolidation-disclaimer" data-full-group={workpaper.full_group}>
          {workpaper.disclaimer}
        </p>
        <p className="group-consolidation-meta">
          版本 v{workpaper.version} · 状态 {workpaper.status} · 合并范围 v{workpaper.scope_version}
          {workpaper.mapping_version
            ? ` · 科目映射 v${workpaper.mapping_version}`
            : ' · 无需科目映射'}
          {workpaper.published ? ' · 已发布' : ' · 未发布'}
        </p>
        <p className="group-consolidation-freeze" data-frozen={workpaper.frozen}>
          冻结清单 v{workpaper.freeze_version ?? '—'} · 清单摘要{' '}
          <code>{shortDigest(workpaper.manifest_sha256)}</code> · 内容摘要{' '}
          <code>{shortDigest(workpaper.content_sha256)}</code> · 范围摘要{' '}
          <code>{shortDigest(workpaper.scope_sha256)}</code>
          {workpaper.frozen_at ? ` · 冻结于 ${workpaper.frozen_at}` : ''}
        </p>
        <p
          className={`group-consolidation-freshness group-consolidation-freshness-${tone}`}
          role="status"
        >
          {stateLabel(freshness)}
          {freshness.code ? `（${freshness.code}）` : ''}
        </p>
      </header>

      {workpaper.redaction?.applied ? (
        <p className="group-consolidation-redaction" role="status">
          {workpaper.redaction.notice ||
            '已按当前账号的成员企业账套读取权限裁剪底稿内容与来源清单；无权查看的成员企业信息不会展示。'}
          {typeof workpaper.redaction.readable_entity_count === 'number'
            ? ` 可读成员 ${workpaper.redaction.readable_entity_count} 家`
            : ''}
          {typeof workpaper.redaction.restricted_entity_count === 'number'
            ? `，受限成员 ${workpaper.redaction.restricted_entity_count} 家`
            : ''}
        </p>
      ) : null}

      {!workpaper.full_group ? (
        <p className="group-consolidation-partial" role="alert">
          本合并底稿范围不完整，不代表全集团合并结果，不得冒充全集团报表。
        </p>
      ) : null}

      {reasons.length ? (
        <section className="group-consolidation-stale" aria-label="失效差异与责任人">
          <h4>失效差异与责任人</h4>
          <ul>
            {reasons.map((reason, index) => (
              <li key={`${reason.code}-${index}`} data-reason-code={reason.code}>
                <strong>{reason.label}</strong>
                {reason.code ? <span>（{reason.code}）</span> : null}
                {(reason.responsible ?? []).length ? (
                  <span className="group-consolidation-responsible">
                    {' '}
                    责任人：
                    {(reason.responsible ?? [])
                      .map((person) => `${person.role} ${person.user_id}`)
                      .join('、')}
                  </span>
                ) : (
                  <span className="group-consolidation-responsible"> 责任人：未记录</span>
                )}
                {reason.details ? (
                  <div className="group-consolidation-details">
                    {freshnessDetails(reason.details)}
                  </div>
                ) : null}
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      {!fresh ? (
        <section className="group-consolidation-action" aria-label="重新生成底稿">
          {steps.length ? (
            <ol>
              {steps.map((step) => (
                <li key={step}>{step}</li>
              ))}
            </ol>
          ) : null}
          <button type="button" disabled={busy || !onRegenerate} onClick={onRegenerate}>
            {regenerateLabel}
          </button>
          <p className="group-consolidation-guard">
            已失效或历史未冻结的旧稿不会自动改写，也不会补造旧指纹；请重新生成后再独立复核、发布。
          </p>
        </section>
      ) : null}

      {summary ? (
        <section className="group-consolidation-summary" aria-label="汇总">
          <h4>合并汇总（管理口径）</h4>
          {summary.available === false || summary.redacted ? (
            <p role="status">
              {summary.reason ||
                '存在无权查看的成员企业，汇总数已按权限隐藏，避免反推无权成员金额。'}
            </p>
          ) : (
            <dl>
              <div>
                <dt>资产合计</dt>
                <dd>{formatCents(summary.assets_cents ?? 0)} 元</dd>
              </div>
              <div>
                <dt>负债合计</dt>
                <dd>{formatCents(summary.liabilities_cents ?? 0)} 元</dd>
              </div>
              <div>
                <dt>所有者权益合计</dt>
                <dd>{formatCents(summary.equity_cents ?? 0)} 元</dd>
              </div>
              <div>
                <dt>未分配利润</dt>
                <dd>{formatCents(summary.unclosed_profit_cents ?? 0)} 元</dd>
              </div>
              <div>
                <dt>收入合计</dt>
                <dd>{formatCents(summary.revenue_cents ?? 0)} 元</dd>
              </div>
              <div>
                <dt>费用合计</dt>
                <dd>{formatCents(summary.expense_cents ?? 0)} 元</dd>
              </div>
              <div>
                <dt>净利润</dt>
                <dd>{formatCents(summary.profit_cents ?? 0)} 元</dd>
              </div>
              <div>
                <dt>少数股东净资产</dt>
                <dd>{formatCents(summary.minority_net_assets_cents ?? 0)} 元</dd>
              </div>
              <div>
                <dt>少数股东损益</dt>
                <dd>{formatCents(summary.minority_profit_cents ?? 0)} 元</dd>
              </div>
            </dl>
          )}
          {typeof summary.checks_passed === 'boolean' ? (
            <p className="group-consolidation-checks">
              勾稽校验：{summary.checks_passed ? '通过' : '未通过'}
            </p>
          ) : null}
        </section>
      ) : null}

      {manifest ? (
        <section className="group-consolidation-manifest" aria-label="来源清单">
          <h4>冻结来源清单</h4>
          <ul>
            <li>
              成员企业 {manifest.completeness?.included?.length ?? 0} 家
              {manifest.completeness?.excluded?.length
                ? `；未纳入 ${manifest.completeness.excluded
                    .map((item) => item.company_name || item.company_id)
                    .join('、')}`
                : ''}
            </li>
            <li>正式报表 {manifest.reports?.length ?? 0} 份（版本绑定）</li>
            <li>
              已纳入抵销调整 {manifest.adjustments?.length ?? 0} 条；排除{' '}
              {manifest.excluded_adjustments?.length ?? 0} 条
            </li>
            <li>
              来源凭证 {manifest.vouchers?.length ?? 0} 张；账簿凭证摘要{' '}
              {manifest.ledger_books?.length ?? 0} 套
            </li>
          </ul>
          {(manifest.excluded_adjustments ?? []).length ? (
            <ul className="group-consolidation-excluded">
              {(manifest.excluded_adjustments ?? []).map((item) => (
                <li key={item.id} data-excluded-adjustment={item.id}>
                  已排除调整 {item.id}（{item.reason || '未注明原因'}）
                </li>
              ))}
            </ul>
          ) : null}
        </section>
      ) : workpaper.redaction?.applied ? (
        <p className="group-consolidation-legacy-note">
          冻结来源清单已按当前账号权限裁剪或隐藏；无权查看的成员企业来源不会展示。
        </p>
      ) : (
        <p className="group-consolidation-legacy-note">
          该历史底稿没有冻结的来源清单，不补造、不推断历史来源；请重新生成底稿。
        </p>
      )}

      <section className="group-consolidation-permissions" aria-label="鉴权说明">
        <p>
          汇总、成员明细与原始报表/凭证下载分别鉴权：仅有查看权限的成员只能读取汇总；成员明细按纳入范围校验；原始报表与凭证按所属法人及账簿权限单独校验，越权或跨法人请求会被拒绝。
        </p>
      </section>

      <div className="group-consolidation-buttons">
        <button type="button" disabled={busy || !fresh || !onPublish} onClick={onPublish}>
          发布底稿
        </button>
        <button type="button" disabled={busy || !fresh || !onExport} onClick={onExport}>
          导出底稿
        </button>
      </div>
    </div>
  );
}

function idempotencyKey(): string {
  return `gc-${Date.now()}-${Math.random().toString(36).slice(2, 12)}`;
}

export function GroupConsolidationPanel({
  session,
  period: initialPeriod = '',
}: {
  session: Session;
  period?: string;
}) {
  const [open, setOpen] = useState(false);
  const [groups, setGroups] = useState<GroupConsolidationGroup[]>([]);
  const [groupId, setGroupId] = useState('');
  const [workpapers, setWorkpapers] = useState<GroupWorkpaper[]>([]);
  const [detail, setDetail] = useState<GroupWorkpaper | null>(null);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);
  const [period, setPeriod] = useState(initialPeriod);
  const [loadedKey, setLoadedKey] = useState('');
  const [detailKey, setDetailKey] = useState('');
  const currentKey = `${session.scope_key}:${period}:${groupId}`;
  const scopeRef = useRef(currentKey);
  scopeRef.current = currentKey;

  useEffect(() => {
    if (!open) return undefined;
    const scope = `${session.scope_key}:${period}:${groupId}`;
    if (loadedKey === scope) return undefined;
    const controller = new AbortController();
    const load = async () => {
      try {
        setError('');
        setDetail(null);
        setWorkpapers([]);
        setDetailKey('');
        if (!groupId) {
          const overview = await api<GroupConsolidationOverview>(
            '/group-consolidation/overview',
            session,
            { signal: controller.signal },
          );
          if (controller.signal.aborted) return;
          setGroups(overview.groups ?? []);
          setLoadedKey(`${session.scope_key}:${period}:`);
          if (!overview.groups?.length) setWorkpapers([]);
          return;
        }
        const query = period ? `?period=${encodeURIComponent(period)}` : '';
        const listing = await api<{ workpapers: GroupWorkpaper[] }>(
          `/group-consolidation/groups/${encodeURIComponent(groupId)}/workpapers${query}`,
          session,
          { signal: controller.signal },
        );
        if (controller.signal.aborted) return;
        setWorkpapers(listing.workpapers ?? []);
        const latest = listing.workpapers?.[0];
        if (latest) {
          const full = await api<GroupWorkpaper>(
            `/group-consolidation/workpapers/${encodeURIComponent(latest.id)}`,
            session,
            { signal: controller.signal },
          );
          if (controller.signal.aborted) return;
          setDetail(full);
          setDetailKey(scope);
        } else {
          setDetail(null);
          setDetailKey('');
        }
        setLoadedKey(scope);
      } catch (failure: unknown) {
        if (controller.signal.aborted) return;
        setDetail(null);
        setWorkpapers([]);
        setDetailKey('');
        setError(errorMessage(failure));
      }
    };
    void load();
    return () => controller.abort();
  }, [open, session, period, groupId, loadedKey]);

  const regenerate = async () => {
    if (!groupId) return;
    const requestedKey = scopeRef.current;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const created = await api<GroupWorkpaper>(
        `/group-consolidation/groups/${encodeURIComponent(groupId)}/workpapers`,
        session,
        {
          method: 'POST',
          body: {
            period: period || detail?.period || '',
            note: '合并底稿失效后重新生成',
            idempotency_key: idempotencyKey(),
          },
        },
      );
      if (scopeRef.current !== requestedKey) return;
      setDetail(created);
      setDetailKey(requestedKey);
      setWorkpapers((previous) => [created, ...previous.filter((item) => item.id !== created.id)]);
      setNotice(`已重新生成合并底稿 v${created.version}，请重新执行独立复核。`);
    } catch (failure: unknown) {
      if (scopeRef.current === requestedKey) setError(errorMessage(failure));
    } finally {
      setBusy(false);
    }
  };
  const publish = async () => {
    if (!detail) return;
    const requestedKey = scopeRef.current;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const published = await api<GroupWorkpaper>(
        `/group-consolidation/workpapers/${encodeURIComponent(detail.id)}/publish`,
        session,
        {
          method: 'POST',
          body: { expected_version: detail.version, note: '合并底稿发布' },
        },
      );
      if (scopeRef.current !== requestedKey) return;
      setDetail(published);
      setDetailKey(requestedKey);
      setWorkpapers((previous) =>
        previous.map((item) => (item.id === published.id ? published : item)),
      );
      setNotice('合并底稿已发布。');
    } catch (failure: unknown) {
      if (scopeRef.current === requestedKey) setError(errorMessage(failure));
    } finally {
      setBusy(false);
    }
  };
  const exportWorkpaper = async () => {
    if (!detail) return;
    const requestedKey = scopeRef.current;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const exported = await api<{
        workpaper_id: string;
        manifest_sha256: string;
        export_sha256: string;
        disclaimer: string;
      }>(`/group-consolidation/workpapers/${encodeURIComponent(detail.id)}/export`, session, {
        method: 'POST',
      });
      if (scopeRef.current === requestedKey) {
        setNotice(
          `已导出合并底稿（导出版摘要 ${exported.export_sha256.slice(0, 16)}…）：${exported.disclaimer}`,
        );
      }
    } catch (failure: unknown) {
      if (scopeRef.current === requestedKey) setError(errorMessage(failure));
    } finally {
      setBusy(false);
    }
  };

  return (
    <details
      className="group-consolidation-panel"
      onToggle={(event) => setOpen((event.currentTarget as HTMLDetailsElement).open)}
    >
      <summary>集团合并底稿（正式合并口径 · 来源冻结/复核/发布/导出）</summary>
      {open ? (
        <div className="group-consolidation-body">
          <div className="group-consolidation-filters">
            <label>
              合并期间
              <input
                type="month"
                value={period}
                onChange={(event) => {
                  setPeriod(event.target.value);
                  setLoadedKey('');
                  setDetail(null);
                  setDetailKey('');
                }}
              />
            </label>
            <label>
              合并集团
              <select
                value={groupId}
                onChange={(event) => {
                  setGroupId(event.target.value);
                  setLoadedKey('');
                  setDetail(null);
                  setDetailKey('');
                }}
              >
                <option value="">请选择集团</option>
                {groups.map((group) => (
                  <option key={group.id} value={group.id}>
                    {group.name}
                  </option>
                ))}
              </select>
            </label>
          </div>
          {error ? <p className="form-error">{error}</p> : null}
          {notice ? <p className="group-consolidation-notice">{notice}</p> : null}
          {!groupId ? (
            <p className="text-button">
              暂无合并集团或尚未选择集团；集团合并底稿与上方的集团管理合并试算（非经审计法定合并报表）分开管理。
            </p>
          ) : null}
          {workpapers.length && !(detail && detailKey === currentKey) ? (
            <p className="text-button">正在读取合并底稿详情…</p>
          ) : null}
          {detail && detailKey === currentKey ? (
            <GroupConsolidationWorkpaperView
              workpaper={detail}
              busy={busy}
              onRegenerate={() => void regenerate()}
              onPublish={() => void publish()}
              onExport={() => void exportWorkpaper()}
            />
          ) : groupId && loadedKey === currentKey ? (
            <p className="text-button">该合并集团在所选期间还没有合并底稿。</p>
          ) : null}
        </div>
      ) : null}
    </details>
  );
}

export default GroupConsolidationPanel;
