import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { FormalEntries } from './FormalEntries';
import { approvalBody, canRecheck, type ReviewResponsibilityData } from './review-policy';

const formal = {
  fingerprint: 'a'.repeat(64),
  needs_review: true,
  posted: false,
  evidence_ref: '发票附件',
  lines: [
    {
      source_code: '6602.02',
      code: '2202',
      name: '应付账款',
      account_version: 3,
      debit_cents: 30,
      credit_cents: 0,
      mapped_by: 'mapper',
      archives: { project: { name: '项目甲', code: 'XM01' } },
    },
  ],
};
const reviewed: ReviewResponsibilityData = {
  state: 'reviewed',
  draft_version: 4,
  maker_user_id: 'maker',
  maker_name: '制单甲',
  content_revision: 2,
  policy_version: 3,
  mode: 'independent',
  label: '独立复核',
  independent: true,
  can_review: false,
  blocked_reason: '已审核',
  reviewer_user_id: 'reviewer',
  reviewer_name: '复核乙',
  reviewed_version: 3,
};

describe('正式分录与原凭证复核分开', () => {
  it('展示正式科目、原科目、方向、金额及已绑定档案', () => {
    const html = renderToStaticMarkup(createElement(FormalEntries, { value: formal }));
    for (const word of [
      '正式分录',
      '6602.02',
      '2202',
      '应付账款',
      '借',
      '0.30',
      '项目甲',
      'XM01',
      '重新复核',
    ]) {
      expect(html).toContain(word);
    }
  });
  it('制单人和映射维护人不得重新复核，已入账不开放补核', () => {
    expect(canRecheck(formal, reviewed, 'reviewer')).toBe(true);
    expect(canRecheck({ ...formal, posted: true }, reviewed, 'reviewer')).toBe(false);
    for (const who of ['maker', 'mapper']) expect(canRecheck(formal, reviewed, who)).toBe(false);
    expect(approvalBody(reviewed, 4, 'reviewer', '', formal)).toMatchObject({
      expected_version: 4,
      expected_policy_version: 3,
      expected_posting_fingerprint: formal.fingerprint,
    });
    expect(() => approvalBody(reviewed, 4, 'maker', '', formal)).toThrow();
    expect(() =>
      approvalBody(reviewed, 4, 'reviewer', '', { ...formal, needs_review: false }),
    ).toThrow();
  });
});
