import type { TaxKind, ReceiptType } from './tax-workbench-types';
import type { Book, Session } from './types';

export type HandlingKind = TaxKind | 'stamp_duty' | 'cit';
export type TaxDestination =
  'workpaper' | 'filing' | 'stamp_duty' | 'accrual' | 'receipts' | 'facts' | 'returns';
export type TaxTarget = {
  tab: TaxDestination;
  kind: HandlingKind;
  returnId?: string;
  receiptType?: ReceiptType;
};
export type OpenTax = (target: TaxTarget) => void;

const statusLabels = {
  unexamined: '未检查',
  unregistered: '未登记',
  registered: '已登记待核验',
  verified: '已核验',
  corrected: '更正或作废待核对',
  difference: '差异待核对',
};
const labels: Record<HandlingKind, string> = {
  vat: '增值税',
  surtax: '附加税费',
  cit: '企业所得税',
  stamp_duty: '印花税',
};

export interface TaxFactStage {
  key: string;
  label: string;
  status: string;
  done: boolean;
  evidence_source: string;
  evidence: string;
  reason: string;
  action?: { permission: string; tab: string; label: string };
}

export interface TaxFactReceipt {
  can_verify?: boolean;
  id: string;
  created_by: string;
  registered_by?: string | null;
  superseded?: boolean;
  return_id: string;
  return_version_no: number;
  receipt_type: ReceiptType;
  external_ref: string;
  occurred_at: string;
  amount: string;
  amount_cents: number;
  note: string;
  source: string;
}

export interface TaxFactKind {
  kind: HandlingKind;
  handling?: keyof typeof statusLabels;
  return_id?: string | null;
  label: string;
  supported: boolean;
  supported_items: string[];
  pending_manual: string[];
  stages: Record<string, TaxFactStage>;
  stage_order: string[];
  receipts: TaxFactReceipt[];
  local_confirmed: boolean;
  external_verified: boolean;
  external_state: string;
  external_state_label: string;
  external_reason: string;
  filing_state_label: string;
  paid_state: string;
  paid_state_label: string;
  registered_paid_cents: number;
  verified_paid_cents: number;
  latest_valid: unknown[];
  evidence_sources: unknown[];
}

export interface TaxFacts {
  book_id: string;
  company_id: string;
  period: string;
  as_of: string;
  boundary: Record<string, string>;
  auto_filing: boolean;
  auto_payment: boolean;
  stages: { key: string; label: string }[];
  kinds: Record<string, TaxFactKind>;
  summary: {
    external_verified_kinds: string[];
    local_confirmed_only_kinds: string[];
    not_confirmed_kinds: string[];
    external_filing_verified: boolean;
    pending_manual_kinds: string[];
    supported_kinds: string[];
    auto_filing: boolean;
    auto_payment: boolean;
  };
}

export function handlingLabel(fact?: TaxFactKind) {
  const state = fact?.handling;
  if (!state || !Object.prototype.hasOwnProperty.call(statusLabels, state))
    return statusLabels.unexamined;
  if (state === 'verified' && (!fact.external_verified || !fact.supported || !fact.local_confirmed))
    return statusLabels.unexamined;
  return statusLabels[state];
}

type Access = {
  canEdit: boolean;
  canReview: boolean;
  session: Session;
  openTax: OpenTax;
};

export function isCurrentTaxScope(facts: TaxFacts | null, book: Book): facts is TaxFacts {
  return (
    !!facts &&
    !!book.company_id &&
    !!book.period &&
    !!book.id &&
    facts.book_id === book.id &&
    facts.period === book.period &&
    facts.company_id === book.company_id
  );
}

export function TaxStageAction({
  fact,
  stage,
  canEdit,
  canReview,
  session,
  openTax,
}: Access & { fact: TaxFactKind; stage?: TaxFactStage }) {
  const action = stage?.action;
  if (!action || stage.done) return null;
  const { kind } = fact;
  if (action.tab === 'filing' && kind !== 'vat' && kind !== 'surtax') return null;
  // Older servers described the filing form as an edit action. It always requires review.
  const reviewRequired = action.tab === 'filing' || action.permission === 'review';
  const allowed = reviewRequired ? canReview : action.permission === 'edit' && canEdit;
  const payment = stage.key === 'payment_registration' || stage.key === 'fund_verification';
  const receiptType = payment ? 'payment' : 'filing';
  let tab: TaxDestination;
  switch (action.tab) {
    case 'accrual':
    case 'stamp_duty':
    case 'filing':
    case 'workpaper':
      tab = action.tab;
      break;
    case 'return':
      tab = 'returns';
      break;
    case 'receipt': {
      if (!fact.local_confirmed || !fact.return_id)
        return <span className="tw-action-note">请先确认本期申报表</span>;
      tab = action.permission === 'review' ? 'facts' : 'receipts';
      if (tab === 'facts') {
        const rows = fact.receipts.filter(
          (row) => row.receipt_type === receiptType && !row.superseded,
        );
        if (!rows.length)
          return <span className="tw-action-note">请先登记{payment ? '缴款' : '申报'}回执</span>;
        if (
          rows.every(
            (row) =>
              row.can_verify === false ||
              row.created_by === session.user_id ||
              row.registered_by === session.user_id,
          )
        )
          return <span className="tw-action-note">请交另一位复核人核验</span>;
      }
      break;
    }
    default:
      return null;
  }
  if (!allowed)
    return (
      <span className="tw-action-note">
        {reviewRequired ? '请交有复核权限的人员' : '请交有编辑权限的人员'}
        {action.label}
      </span>
    );
  return (
    <button
      className="button secondary"
      type="button"
      onClick={() => openTax({ tab, kind, returnId: fact.return_id ?? undefined, receiptType })}
    >
      {action.label}
    </button>
  );
}

export function TaxHandlingRows({ facts, ...access }: Access & { facts: TaxFacts }) {
  return (
    <ul className="tw-list tw-handling">
      {(Object.keys(labels) as HandlingKind[]).map((kind) => {
        const fact = facts.kinds[kind];
        const state = handlingLabel(fact);
        const target = { kind, returnId: fact?.return_id ?? undefined };
        const vatLike = kind === 'vat' || kind === 'surtax';
        const stage = fact?.stages;
        const current =
          stage &&
          ['calculation', 'review', 'local_return', 'external_receipt']
            .map((k) => stage[k])
            .find((s) => s && !s.done);
        return (
          <li className="tw-row" key={kind} data-tax-kind={kind}>
            <strong>{labels[kind]}</strong>
            <span
              className={
                'tw-tag tw-tag-' +
                (state === '已核验' ? 'ok' : state === '未检查' ? 'muted' : 'pending')
              }
            >
              {state}
            </span>
            {fact && fact.kind === kind && (
              <>
                {kind === 'cit' ? (
                  <span className="tw-action-note">仅可核对计提，预缴申报及回执需人工核对</span>
                ) : null}
                {kind === 'stamp_duty' ? (
                  <span className="tw-action-note">按合同核对，申报回执仅作人工登记</span>
                ) : null}
                {vatLike && <span className="tw-action-note">{fact.paid_state_label}</span>}
                {kind === 'stamp_duty' ? (
                  <button
                    className="button secondary"
                    type="button"
                    onClick={() => access.openTax({ tab: 'stamp_duty', kind })}
                  >
                    查看印花税底稿
                  </button>
                ) : (
                  <TaxStageAction {...access} fact={fact} stage={current} />
                )}
                {vatLike &&
                  (stage?.manual_filing?.action &&
                  !['corrected', 'difference', 'verified'].includes(fact.handling ?? '') ? (
                    <TaxStageAction {...access} fact={fact} stage={stage.manual_filing} />
                  ) : (
                    <button
                      className="button secondary"
                      type="button"
                      onClick={() => access.openTax({ ...target, tab: 'filing' })}
                    >
                      核对办理记录
                    </button>
                  ))}
                <button
                  className="button secondary"
                  type="button"
                  onClick={() => access.openTax({ ...target, tab: 'facts' })}
                >
                  查看进度
                </button>
              </>
            )}
          </li>
        );
      })}
    </ul>
  );
}
