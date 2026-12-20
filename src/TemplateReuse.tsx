import { useState } from 'react';
import type { AuxiliaryDimension, CatalogTemplateInput } from './catalog-types';
import { auxiliaryLabels, businessTypeLabels } from './catalog-helpers';
import './template-reuse.css';

type Rule = Pick<
  CatalogTemplateInput,
  'business_type' | 'category' | 'direction' | 'payment_status'
>;

export type Difference = Rule & {
  status: 'new' | 'existing' | 'blocked';
  codes: string[];
  issues: string[];
};

export type Review = {
  status: 'pending' | 'rejected' | 'legacy';
  own: boolean;
  can_review: boolean;
  accounts: { code: string; name: string; auxiliary: AuxiliaryDimension[] }[];
  issues: string[];
  reason?: string;
};

const expenseLabels = {
  travel: '差旅',
  office: '办公',
  rent: '租赁',
  communication: '通讯',
  other: '其他',
};

export function ruleLabel(rule: Rule) {
  return [
    businessTypeLabels[rule.business_type],
    rule.direction === 'income' ? '收入' : '支出',
    rule.category ? expenseLabels[rule.category] : '全部费用类别',
    rule.payment_status === 'paid'
      ? '已付款'
      : rule.payment_status === 'unpaid'
        ? '未付款'
        : '全部付款状态',
  ].join(' · ');
}

export function CopyDifferences({ rows }: { rows: Difference[] }) {
  if (!rows.length) return null;
  return (
    <section aria-label="模板差异" className="copy-differences">
      {rows.map((row, index) => (
        <div key={index}>
          <b>{{ new: '将新增', existing: '已有相同规则', blocked: '暂不能复制' }[row.status]}</b> ·{' '}
          {ruleLabel(row)}
          <div>科目 {row.codes.join('、')}</div>
          {row.issues.map((issue) => (
            <div className="form-error" key={issue}>
              {issue}
            </div>
          ))}
        </div>
      ))}
      <small>逐家核对科目和辅助核算。只复制停用规则，须由目标账套另一人审核。</small>
    </section>
  );
}

export function CopyReview({
  review,
  busy,
  onDecide,
}: {
  review: Review;
  busy: boolean;
  onDecide: (approve: boolean, reason: string) => void;
}) {
  const [reason, setReason] = useState('');
  const disabled = busy || reason.trim().length < 3;
  return (
    <section aria-label="复用模板审核" className="template-copy-review">
      {review.status === 'rejected' ? (
        <span>已退回 {review.reason}</span>
      ) : review.status === 'pending' ? (
        <b>
          {review.own
            ? '不能审核本人复制的模板，请交另一名复核人办理。'
            : '待独立审核 · 尚未用于制单'}
        </b>
      ) : null}
      {review.accounts.map((account) => (
        <div key={account.code}>
          {account.code} {account.name} · 辅助核算{' '}
          {account.auxiliary.map((key) => auxiliaryLabels[key]).join('、') || '无'}
        </div>
      ))}
      {review.issues.map((issue) => (
        <span className="form-error" key={issue}>
          {issue}
        </span>
      ))}
      {review.can_review && (
        <>
          <label>
            审核意见
            <input
              value={reason}
              maxLength={200}
              disabled={busy}
              onChange={(event) => setReason(event.target.value)}
              placeholder="核对结果或退回原因，至少 3 个字"
            />
          </label>
          <div className="catalog-heading-actions">
            <button
              type="button"
              className="button primary small"
              disabled={disabled || review.issues.length > 0}
              onClick={() => onDecide(true, reason.trim())}
            >
              审核并启用
            </button>
            <button
              type="button"
              className="button secondary small"
              disabled={disabled}
              onClick={() => onDecide(false, reason.trim())}
            >
              退回
            </button>
          </div>
        </>
      )}
    </section>
  );
}
