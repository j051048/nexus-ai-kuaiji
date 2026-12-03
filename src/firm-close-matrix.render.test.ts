import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { buildCloseMatrixCsv, FirmCloseMatrix, type CloseMatrixRow } from './FirmCloseMatrix';

const sampleRows: CloseMatrixRow[] = [
  {
    row_key: 'book:b1',
    company_id: 'c1',
    company_name: '宁波澄光精密科技有限公司',
    book_id: 'b1',
    book_name: '宁波澄光2026年12月账套',
    period: '2026-12',
    owner_name: '张会计',
    due_on: '2026-12-25',
    overdue: false,
    stage_label: '待复核',
    has_blocker: true,
    top_blocker: '待复核 1 笔',
    steps: {
      book: { status: 'done', label: '已建账' },
      sources: { status: 'done', label: '已导 26 条', count: 26 },
      materials: { status: 'done', label: '齐套', count: 0 },
      review: { status: 'pending', label: '待复核 1 笔', count: 1 },
      report: { status: 'pending', label: '已导 10 笔', count: 10 },
      close: { status: 'pending', label: '未关账' },
    },
  },
  {
    row_key: 'company:c2',
    company_id: 'c2',
    company_name: '=危险名称公司',
    book_id: null,
    book_name: null,
    period: '2026-12',
    owner_name: '待安排',
    due_on: null,
    overdue: false,
    stage_label: '本期未建账',
    has_blocker: true,
    top_blocker: '本期尚未建立账套',
    steps: {
      book: { status: 'missing', label: '未建账' },
      sources: { status: 'missing', label: '未导入' },
      materials: { status: 'missing', label: '待建账' },
      review: { status: 'missing', label: '待建账' },
      report: { status: 'missing', label: '未出表' },
      close: { status: 'missing', label: '未关账' },
    },
  },
];

describe('集团子公司月结六步行动矩阵', () => {
  it('正确展示六步节点、未建账提示与去处理直达按钮', () => {
    const html = renderToStaticMarkup(
      createElement(FirmCloseMatrix, {
        rows: sampleRows,
        period: '2026-12',
        onOpenBook: () => {},
      }),
    );
    expect(html).toContain('子公司月结六步行动矩阵');
    expect(html).toContain('宁波澄光精密科技有限公司');
    expect(html).toContain('已导 26 条');
    expect(html).toContain('待复核 1 笔');
    expect(html).toContain('去处理');
    expect(html).toContain('请先新建账套');
  });

  it('导出 CSV 带 UTF-8 BOM 并对公式前缀做安全转义', () => {
    const csv = buildCloseMatrixCsv(sampleRows, '2026-12');
    expect(csv.startsWith('\uFEFF')).toBe(true);
    expect(csv).toContain('"宁波澄光精密科技有限公司"');
    expect(csv).toContain('"\'=危险名称公司"');
    expect(csv).toContain('"待复核 1 笔"');
  });
});
