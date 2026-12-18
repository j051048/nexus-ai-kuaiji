import {
  ArrowLeft,
  CheckCircle2,
  RefreshCw,
  ShieldCheck,
  TriangleAlert,
  Undo2,
  XCircle,
} from 'lucide-react';
import {
  DIRECTION_LABELS,
  ITEM_KIND_LABELS,
  MATCH_LABELS,
  SCENARIO_LABELS,
  SOURCE_TYPE_LABELS,
  STAGE_LABELS,
  VOUCHER_LABELS,
  WRITEOFF_LABELS,
  eventSummary,
  factTone,
  formatTime,
  money,
  stageOf,
} from './writeoff-helpers';
import type { StageKey } from './writeoff-helpers';
import type { WriteoffFact, WriteoffOrder } from './writeoff-types';

export type WriteoffActionKind = 'reject' | 'confirm' | 'review' | 'post' | 'reverse';

const BANK_NAMES: Record<string, string> = {
  chengdu_bank: '成都银行',
  icbc: '工商银行',
};

const bankName = (code: string) => BANK_NAMES[code] ?? code;

const FACT_STATUS: Record<string, Record<string, string>> = {
  receipt_statement_match: MATCH_LABELS,
  bank_entry_link: { linked: '已关联银行分录', unlinked: '未关联银行分录' },
  subledger_allocation: WRITEOFF_LABELS,
  voucher_posting: VOUCHER_LABELS,
};

const ALLOCATION_STATUS: Record<string, string> = {
  planned: '计划中（过账时核减）',
  confirmed: '已核销',
  reversed: '已撤销',
};

const ALLOCATION_TONE: Record<string, string> = {
  planned: 'info',
  confirmed: 'ok',
  reversed: 'warn',
};

const STAGE_TONE: Record<StageKey, string> = {
  suggested: 'info',
  confirm: 'warn',
  review: 'warn',
  post: 'warn',
  confirmed: 'ok',
  rejected: 'muted',
  reversed: 'warn',
};

const GUIDANCE: Record<StageKey, string> = {
  suggested: '下一步：接受建议（只确认方案，不改账、不动余额）。接受后仍需确认核销。',
  confirm:
    '下一步：确认核销。已有凭证只关联银行分录并核销往来；新凭证先生成待复核草稿，须经独立复核、过账后才会正式记账并核减余额。',
  review: '下一步：凭证复核（须由独立于制单人的复核人操作）。复核通过后进入待过账。',
  post: '下一步：过账并核销。系统在同一事务内生成正式凭证、关联银行分录并逐分核减往来余额。',
  confirmed:
    '流程已办结：往来余额已按分摊核销；凭证过账、银行分录关联与回单流水配对分别作为独立事实保留。',
  rejected: '建议已拒绝，流程终止：未改动往来余额、凭证或银行分录关联。',
  reversed: '核销已撤销并保留反向记录：往来余额已恢复，原凭证、银行分录关联与回单流水配对不改写。',
};

const factStatus = (fact: WriteoffFact) => FACT_STATUS[fact.key]?.[fact.status] ?? fact.status;

export function WriteoffOrderDetail({
  order,
  busy,
  refreshing,
  onBack,
  onAccept,
  onBeginAction,
  onRefresh,
}: {
  order: WriteoffOrder;
  busy: boolean;
  refreshing: boolean;
  onBack: () => void;
  onAccept: () => void;
  onBeginAction: (kind: WriteoffActionKind) => void;
  onRefresh: () => void;
}) {
  const stage = stageOf(order);
  const facts = Object.values(order.facts);
  const sourceParts = [
    SOURCE_TYPE_LABELS[order.source_type] ?? order.source_type,
    order.receipt
      ? `回单 ${order.receipt.receipt_no}（${order.receipt.trade_date}，${bankName(order.receipt.bank)}）`
      : '',
    order.bank_line
      ? `流水 ${order.bank_line.serial_no}（${order.bank_line.line_date}，${bankName(order.bank_line.bank)}）`
      : '',
  ].filter(Boolean);
  const actions = [
    {
      key: 'accept',
      label: '接受建议',
      icon: <CheckCircle2 size={15} />,
      enabled: order.can_accept,
      primary: stage === 'suggested',
      danger: false,
      onClick: onAccept,
    },
    {
      key: 'reject',
      label: '拒绝',
      icon: <XCircle size={15} />,
      enabled: order.can_reject,
      primary: false,
      danger: false,
      onClick: () => onBeginAction('reject'),
    },
    {
      key: 'confirm',
      label: '确认核销',
      icon: <CheckCircle2 size={15} />,
      enabled: order.can_confirm,
      primary: stage === 'confirm',
      danger: false,
      onClick: () => onBeginAction('confirm'),
    },
    {
      key: 'review',
      label: '凭证复核',
      icon: <ShieldCheck size={15} />,
      enabled: order.can_review_voucher,
      primary: stage === 'review',
      danger: false,
      onClick: () => onBeginAction('review'),
    },
    {
      key: 'post',
      label: '过账并核销',
      icon: <ShieldCheck size={15} />,
      enabled: order.can_post,
      primary: stage === 'post',
      danger: false,
      onClick: () => onBeginAction('post'),
    },
    {
      key: 'reverse',
      label: '撤销核销',
      icon: <Undo2 size={15} />,
      enabled: order.can_reverse,
      primary: false,
      danger: true,
      onClick: () => onBeginAction('reverse'),
    },
  ];
  const visibleActions = actions.filter((action) => action.enabled);

  return (
    <div className="writeoff-detail">
      <div className="writeoff-detail-head">
        <div className="writeoff-detail-title">
          <button type="button" className="button secondary small" disabled={busy} onClick={onBack}>
            <ArrowLeft size={15} />
            返回核销单列表
          </button>
          <div>
            <p className="eyebrow">核销单 · {SCENARIO_LABELS[order.scenario] ?? order.scenario}</p>
            <h2>
              {order.order_no}
              <span className={`writeoff-badge tone-${STAGE_TONE[stage]}`}>
                {STAGE_LABELS[stage]}
              </span>
            </h2>
            <p className="writeoff-muted">
              {order.created_by} 创建于 {formatTime(order.created_at)} · 最近更新{' '}
              {formatTime(order.updated_at)} · 版本 v{order.version}
            </p>
          </div>
        </div>
        <div className="writeoff-detail-actions">
          <button
            type="button"
            className="button secondary small"
            disabled={busy || refreshing}
            onClick={onRefresh}
          >
            <RefreshCw size={15} />
            刷新
          </button>
          {visibleActions.map((action) => (
            <button
              key={action.key}
              type="button"
              className={`button small ${action.primary ? 'primary' : 'secondary'}${
                action.danger ? ' writeoff-danger' : ''
              }`}
              disabled={busy}
              onClick={action.onClick}
            >
              {action.icon}
              {action.label}
            </button>
          ))}
        </div>
      </div>

      {order.period_locked && (
        <p className="inline-error" role="alert">
          <TriangleAlert size={16} />
          当前账期不可操作：{order.period_problem || '账期已关闭或锁定'}
          。历史核销仅可查看；如需更正，请在开放期间按调整或人工纠错流程处理。
        </p>
      )}
      <p className="writeoff-guidance">{GUIDANCE[stage]}</p>
      {!visibleActions.length && !order.period_locked && (
        <p className="writeoff-muted">
          当前账号在「{STAGE_LABELS[stage]}
          」阶段没有可执行的下一步操作：流程已结束，或需要具备对应权限的同事办理。
        </p>
      )}

      {order.proxy_check && (
        <details>
          <summary>代付核实依据 · 收入确认单 v{order.proxy_check.version}</summary>
          <p>
            核实人 {order.proxy_check.confirmed_by} · {formatTime(order.proxy_check.created_at)}
          </p>
          <p style={{ overflowWrap: 'anywhere' }}>
            原单 {order.proxy_check.document_id} · 原件 {order.proxy_check.attachment_id} · 摘要{' '}
            {order.proxy_check.sha256}
          </p>
        </details>
      )}
      <section className="writeoff-facts" aria-label="四种独立事实">
        {facts.map((fact) => (
          <div key={fact.key} className={`writeoff-fact tone-${factTone(fact.key, fact.status)}`}>
            <span>{fact.label}</span>
            <strong>{factStatus(fact)}</strong>
            <small>{fact.detail}</small>
          </div>
        ))}
      </section>

      <section className="writeoff-detail-grid">
        <div className="writeoff-panel">
          <h3>核销内容与来源</h3>
          <dl className="writeoff-kv">
            <div>
              <dt>交易对象</dt>
              <dd>
                {order.counterparty_name}
                {order.counterparty_id ? ` · 对象标识 ${order.counterparty_id}` : ''}
              </dd>
            </div>
            <div>
              <dt>合同号</dt>
              <dd>{order.contract_no || '未填写'}</dd>
            </div>
            <div>
              <dt>来源</dt>
              <dd>{sourceParts.join(' · ')}</dd>
            </div>
            <div>
              <dt>核销金额</dt>
              <dd className="num">{order.total}</dd>
            </div>
            <div>
              <dt>已分摊</dt>
              <dd className="num">{order.allocated}</dd>
            </div>
            <div>
              <dt>未分配金额</dt>
              <dd className="num">{order.unallocated}</dd>
            </div>
            <div>
              <dt>来源剩余合计（核销后）</dt>
              <dd className="num">{order.source_remaining_total_after}</dd>
            </div>
            <div>
              <dt>原因</dt>
              <dd>{order.reason}</dd>
            </div>
            {order.description && (
              <div>
                <dt>说明</dt>
                <dd>{order.description}</dd>
              </div>
            )}
          </dl>
        </div>

        <div className="writeoff-panel">
          <h3>凭证与银行分录</h3>
          <dl className="writeoff-kv">
            <div>
              <dt>记账方式</dt>
              <dd>
                {order.existing_voucher
                  ? '只关联既有凭证（不新增凭证）'
                  : '新凭证（草稿 → 独立复核 → 过账）'}
              </dd>
            </div>
            {order.voucher ? (
              <div>
                <dt>凭证</dt>
                <dd>
                  {order.voucher.voucher_no} · {order.voucher.voucher_date} ·{' '}
                  {order.voucher.description}
                </dd>
              </div>
            ) : order.voucher_review ? (
              <div>
                <dt>凭证状态</dt>
                <dd>
                  {VOUCHER_LABELS[order.voucher_status] ?? order.voucher_status} · 复核请求 v
                  {order.voucher_review.version}（政策版本 v{order.voucher_review.policy_version}）
                </dd>
              </div>
            ) : (
              <div>
                <dt>凭证状态</dt>
                <dd>
                  {order.existing_voucher
                    ? '确认核销时关联既有凭证'
                    : '尚未生成凭证；确认核销时生成待复核草稿'}
                </dd>
              </div>
            )}
            {order.voucher_review && (
              <div>
                <dt>复核留痕</dt>
                <dd>
                  {order.voucher_review.prepared_by} 制单{' '}
                  {formatTime(order.voucher_review.prepared_at)}
                  {order.voucher_review.reviewed_by
                    ? ` · ${order.voucher_review.reviewed_by} 复核 ${formatTime(
                        order.voucher_review.reviewed_at,
                      )}`
                    : ' · 待独立复核'}
                </dd>
              </div>
            )}
            {order.bank_link ? (
              <div>
                <dt>银行分录关联</dt>
                <dd>
                  已关联凭证第 {order.bank_link.line_no} 行 {order.bank_link.code}{' '}
                  {order.bank_link.name}（借 {money(order.bank_link.debit_cents)} / 贷{' '}
                  {money(order.bank_link.credit_cents)}）
                </dd>
              </div>
            ) : (
              <div>
                <dt>银行分录关联</dt>
                <dd>
                  {order.bank_line
                    ? '尚未关联；过账（或确认既有凭证）时关联银行分录'
                    : '无银行流水来源，不涉及银行分录关联'}
                </dd>
              </div>
            )}
            {order.receipt && (
              <div>
                <dt>回单</dt>
                <dd>
                  {order.receipt.receipt_no} · {DIRECTION_LABELS[order.receipt.direction]}{' '}
                  {order.receipt.amount} · {order.receipt.counterparty_name}
                </dd>
              </div>
            )}
            {order.bank_line && (
              <div>
                <dt>银行流水</dt>
                <dd>
                  {order.bank_line.serial_no} · {order.bank_line.line_date} ·{' '}
                  {order.bank_line.counterparty_name} · {order.bank_line.amount}
                </dd>
              </div>
            )}
          </dl>
        </div>
      </section>

      <section className="writeoff-panel">
        <h3>逐项分摊与余额变化（逐分）</h3>
        <div className="writeoff-allocation-list">
          {order.allocations.map((allocation) => (
            <article className="writeoff-allocation-card" key={allocation.id}>
              <header>
                <div>
                  <strong>{allocation.counterparty_name}</strong>
                  <small>
                    {ITEM_KIND_LABELS[allocation.item_kind] ?? allocation.item_kind} · 原到期日{' '}
                    {allocation.due_date} · 事项编号 {allocation.item_id.slice(0, 8)}
                  </small>
                </div>
                <span
                  className={`writeoff-badge tone-${ALLOCATION_TONE[allocation.status] ?? 'muted'}`}
                >
                  {ALLOCATION_STATUS[allocation.status] ?? allocation.status}
                </span>
              </header>
              <div className="writeoff-allocation-grid">
                <div>
                  <span>事项金额</span>
                  <strong>{allocation.item_amount}</strong>
                </div>
                <div>
                  <span>核销前余额</span>
                  <strong>{allocation.remaining_before}</strong>
                </div>
                <div>
                  <span>本次分摊</span>
                  <strong className="writeoff-positive">{allocation.amount}</strong>
                </div>
                <div>
                  <span>核销后余额</span>
                  <strong>{allocation.remaining_after}</strong>
                </div>
                <div>
                  <span>当前实时余额</span>
                  <strong>{allocation.live_remaining}</strong>
                </div>
              </div>
            </article>
          ))}
        </div>
        <div className="writeoff-total-line">
          <span>未分配金额</span>
          <strong>{order.unallocated}</strong>
          <span>凭证/来源剩余合计（核销后）</span>
          <strong>{order.source_remaining_total_after}</strong>
        </div>
      </section>

      <section className="writeoff-panel">
        <h3>操作留痕</h3>
        <ol className="writeoff-timeline">
          {order.events.map((event) => (
            <li key={event.id}>
              <span className="writeoff-timeline-dot" aria-hidden="true" />
              <div>
                <strong>{eventSummary(event)}</strong>
                <small>
                  {formatTime(event.created_at)} · {event.actor_id}
                </small>
              </div>
            </li>
          ))}
        </ol>
      </section>
    </div>
  );
}
