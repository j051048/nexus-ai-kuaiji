import { readFileSync } from 'node:fs';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { TaxWorkbench } from './TaxWorkbench';
import { ledgerSections } from './ledgers-types';
import {
  basisStatusLabels,
  effectiveAsOfLabels,
  effectiveRangeText,
  filingCycleLabels,
  linesJsonText,
  newReceiptIdempotencyKey,
  parseTemplateLines,
  policyAsOfText,
  policyEffectiveTone,
  policyKindLabels,
  policyKinds,
  policyRefsToIds,
  policyStatusLabels,
  qaResultLabel,
  qaTone,
  receiptCsvSample,
  receiptTypeLabels,
  returnStatusLabels,
  taxBoundaryNotes,
  taxKindLabels,
  taxKinds,
  taxPolicyBoundaryText,
  taxQaBoundaryText,
  taxQuery,
  taxpayerTypeLabels,
  varianceStatusLabels,
  varianceTone,
} from './tax-workbench-types';
import type { Book, Session } from './types';

const session: Session = {
  token: 'offline-test',
  mode: 'local',
  firm_name: '虚构共享财务中心',
  user_name: '测试用户',
  firm_id: 'firm-1',
  user_id: 'user-1',
  role: 'reviewer',
  scope_key: 'firm-1:user-1',
};

const book: Book = {
  id: 'book-1',
  name: '2026年11月账套',
  period: '2026-11',
  pending_count: 0,
  exception_count: 0,
  approved_count: 0,
  company_id: 'company-1',
  company_name: '合成租赁有限公司',
  permissions: {
    edit: true,
    review: true,
    export: true,
    manage: true,
    pay: false,
  },
};

describe('E1 税务工作台类型与边界文案', () => {
  it('税种、状态、回执类型与政策类型常量完整', () => {
    expect(taxKinds).toEqual(['vat', 'surtax']);
    expect(taxKindLabels.vat).toBe('增值税');
    expect(taxKindLabels.surtax).toBe('附加税费');
    expect(returnStatusLabels.draft).toBe('草稿');
    expect(returnStatusLabels.confirmed).toContain('不代表已报送');
    expect(basisStatusLabels.active).toBe('生效中');
    expect(basisStatusLabels.closed).toBe('已关闭');
    expect(receiptTypeLabels.filing).toBe('申报回执');
    expect(receiptTypeLabels.payment).toBe('缴款回执');
    expect(filingCycleLabels.monthly).toBe('按月申报');
    expect(filingCycleLabels.quarterly).toBe('按季申报');
    expect(policyKinds).toEqual([
      'vat_output',
      'surtax',
      'culture_fee',
      'agriculture_deduction',
      'cit_prepayment',
      'stamp_duty',
    ]);
    expect(policyKindLabels.vat_output).toContain('增值税');
    expect(policyStatusLabels.superseded).toContain('替代');
    expect(policyStatusLabels.retired).toBe('已停用');
    expect(taxpayerTypeLabels.small_scale).toBe('小规模纳税人');
    expect(taxpayerTypeLabels.general).toBe('一般纳税人');
    expect(effectiveAsOfLabels.effective).toBe('所选期间生效');
    expect(effectiveAsOfLabels.expired).toContain('过期');
    expect(varianceStatusLabels.differences).toContain('阻断');
  });

  it('边界声明明确不连接电子税局、不代申报、不伪造回执、不计算税额', () => {
    const boundary = taxBoundaryNotes.join('\n');
    expect(boundary).toContain('不连接电子税局');
    expect(boundary).toContain('不自动申报');
    expect(boundary).toContain('不生成或伪造回执');
    expect(boundary).toContain('模型不参与税额或金额计算');
    expect(boundary).toContain('不代表已向税务机关报送');
    expect(taxPolicyBoundaryText).toContain('不连接电子税局');
    expect(taxPolicyBoundaryText).toContain('不计算任何税额');
    expect(taxPolicyBoundaryText).toContain('过期或不适用于所选期间的条目不会按现行政策回答');
    expect(taxQaBoundaryText).toContain('明确拒答');
    expect(taxQaBoundaryText).toContain('模型不选择税率、不编造政策、不计算税额');
  });

  it('查询串与纯函数辅助', () => {
    expect(taxQuery({ book_id: 'book-1', kind: 'tax' })).toBe('book_id=book-1&kind=tax');
    expect(taxQuery({ book_id: 'book-1', kind: '', period: null })).toBe('book_id=book-1');
    expect(newReceiptIdempotencyKey()).toMatch(/^tax-receipt-/);
    expect(effectiveRangeText('2026-01', null)).toBe('2026-01 起');
    expect(effectiveRangeText('2026-01', '2026-10')).toBe('2026-01 至 2026-10');
    expect(policyAsOfText(null)).toContain('未指定查询期间');
    expect(policyAsOfText('2026-11')).toContain('2026-11');
    expect(policyEffectiveTone('effective')).toBe('ok');
    expect(policyEffectiveTone('expired')).toBe('danger');
    expect(policyEffectiveTone('not_yet')).toBe('danger');
    expect(policyEffectiveTone(null)).toBe('muted');
    expect(varianceTone('clean')).toBe('ok');
    expect(varianceTone('differences')).toBe('danger');
    expect(qaTone('grounded')).toBe('ok');
    expect(qaTone('refused')).toBe('danger');
    expect(qaResultLabel('policy_grounded')).toBe('已按政策库条目回答');
    expect(qaResultLabel('policy_not_calculation')).toBe('拒答：不计算税额');
    expect(qaResultLabel('policy_missing_basis')).toBe('拒答：缺少计税依据');
    expect(qaResultLabel('policy_not_effective')).toContain('不生效');
    expect(qaResultLabel('unknown')).toBe('unknown');
    expect(qaResultLabel(null)).toBe('—');
    expect(policyRefsToIds('id-1, id-2\nid-3；id-4')).toEqual(['id-1', 'id-2', 'id-3', 'id-4']);
    expect(policyRefsToIds('  ')).toEqual([]);
  });

  it('模板行 JSON 解析与示例回执 CSV', () => {
    const parsed = parseTemplateLines(
      JSON.stringify([{ code: '1', label: '应纳税额', source: 'tax_cents', sign: 1 }]),
    );
    expect(parsed.error).toBe('');
    expect(parsed.lines).toEqual([
      { code: '1', label: '应纳税额', source: 'tax_cents', sign: 1 },
    ]);
    expect(parseTemplateLines('not-json').error).toContain('合法 JSON');
    expect(parseTemplateLines('[]').error).toContain('至少包含 1 行');
    expect(parseTemplateLines('[{"code":"1"}]').error).toContain('code 或 label');
    expect(linesJsonText(parsed.lines)).toContain('"tax_cents"');
    const csv = receiptCsvSample('return-1', '2026-11-15');
    const lines = csv.split('\n');
    expect(lines[0]).toBe('return_id,receipt_type,external_ref,occurred_at,amount,note');
    expect(lines[1]).toContain('return-1,filing,SYN-FILING-0001,2026-11-15,30.00');
    expect(lines[2]).toContain('return-1,payment,SYN-PAY-0001,2026-11-15,30.00');
  });
});

describe('E1/E4 税务工作台挂载与渲染', () => {
  it('单据工作台分区包含税务工作台与政策库，且挂载 TaxWorkbench', () => {
    const ids = ledgerSections.map((item) => item.id);
    expect(ids).toContain('tax');
    expect(ledgerSections.find((item) => item.id === 'tax')?.label).toBe('税务工作台与政策库');
    const source = readFileSync(new URL('./DocumentsWorkbench.tsx', import.meta.url), 'utf8');
    expect(source).toContain("import { TaxWorkbench } from './TaxWorkbench'");
    expect(source).toContain("section === 'tax'");
    expect(source).toContain('<TaxWorkbench session={session} books={books} bookId={bookId}');
  });

  it('静态渲染包含分区入口、边界声明与只读提示，不出现 undefined', () => {
    const emptyHtml = renderToStaticMarkup(
      createElement(TaxWorkbench, {
        session,
        books: [],
        bookId: '',
        onBookChange: () => {},
      }),
    );
    expect(emptyHtml).toContain('税务工作台与政策库');
    expect(emptyHtml).toContain('请选择账套后使用税务工作台');
    expect(emptyHtml).toContain('不连接电子税局');
    expect(emptyHtml).toContain('不自动申报');
    expect(emptyHtml).toContain('不生成或伪造回执');
    expect(emptyHtml).not.toContain('undefined');

    const html = renderToStaticMarkup(
      createElement(TaxWorkbench, {
        session,
        books: [book],
        bookId: book.id,
        onBookChange: () => {},
      }),
    );
    expect(html).toContain('税务工作台与政策库');
    expect(html).toContain('总览');
    expect(html).toContain('模板');
    expect(html).toContain('申报口径');
    expect(html).toContain('申报表');
    expect(html).toContain('回执登记');
    expect(html).toContain('差异复算');
    expect(html).toContain('政策库');
    expect(html).toContain('政策问答');
    expect(html).toContain('不连接电子税局、不自动申报、不代扣缴款、不生成或伪造回执');
    expect(html).toContain('2026年11月账套');
    expect(html).toContain('2026-11');
    expect(html).not.toContain('undefined');
  });

  it('工作台分区配置覆盖 E1/E4 八区且带提示', () => {
    const source = readFileSync(new URL('./TaxWorkbench.tsx', import.meta.url), 'utf8');
    for (const id of [
      'overview',
      'templates',
      'bases',
      'returns',
      'receipts',
      'variance',
      'policy',
      'qa',
    ]) {
      expect(source).toContain(`id: '${id}'`);
    }
    expect(source).toContain('/tax-workbench/templates');
    expect(source).toContain('/tax-workbench/bases');
    expect(source).toContain('/tax-workbench/returns');
    expect(source).toContain('/tax-workbench/receipts');
    expect(source).toContain('/tax-workbench/variances');
    expect(source).toContain('/tax-policy/entries');
    expect(source).toContain('/tax-policy/qa');
    expect(source).toContain('model_used');
    expect(source).toContain('deterministic');
  });
});
