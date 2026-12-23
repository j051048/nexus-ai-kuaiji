import { modules } from './desk-collection';
import {
  navigationParents,
  navigationItem,
  navigationAllowed,
  type NavigationCapabilities as Caps,
} from './workspace-navigation';
import { workspaceUsesBook, type WorkspaceView } from './workspace-route';
import type { BookChoice } from './types';

export type FinanceItem = {
  name: string;
  module: string;
  view: WorkspaceView;
  panel?: string;
  unavailable?: boolean;
  note?: string;
  aliases?: string;
  book: boolean;
  slot?: string;
  legacySlot?: string;
};
type Row = [string, WorkspaceView, string?, string?, string?];
const groups: Row[][] = [
  [
    ['会计科目', 'catalog', 'tree'],
    ['辅助核算档案', 'catalog', 'aux'],
    ['凭证字', 'catalog', 'word'],
    ['科目映射', 'catalog', 'map'],
    ['存货档案', 'workbench', 'stock', '原仓库系统维护物料，导入后核对编码'],
    ['仓库档案', 'workbench', 'stock', '仓库由原系统维护'],
  ],
  [
    ['填制凭证', 'formal-books', 'manual'],
    ['凭证管理', 'accounting', 'vouchers', '查看凭证草稿、审核结果及导出记录'],
    ['凭证审核', 'review', 'review', undefined, '复核收件箱'],
    ['常用凭证', 'recurring'],
    ['现金流量分配', 'formal-books', 'cash', '核对现金流量表及未分类项目'],
    ['期初余额', 'balances'],
    ['科目余额表', 'formal-books', 'trial'],
    ['明细账', 'formal-books', 'detail'],
    ['辅助余额表', 'formal-books', 'auxiliary'],
    ['期间损益结转', 'formal-books', 'periodic', '先核对本期账务，再按主账设置办理结转'],
    ['期末结账', 'closing'],
    ['单据生凭证', 'documents', 'documents'],
    ['凭证模板', 'catalog', 'templates'],
  ],
  [
    ['收款单', 'writeoff'],
    ['付款单', 'documents', 'documents', '核对原审批及实付依据'],
    ['银行对账', 'reconciliation'],
    ['收付款核销', 'settlement'],
  ],
  [
    '资产类别',
    '卡片管理',
    '资产变动',
    '资产处置',
    '资产盘点',
    '工作量录入',
    '计提折旧与摊销',
    '折旧统计表',
    '与总账对账',
  ].map((x): Row => [
    x,
    'formal-books',
    'periodic',
    x === '工作量录入'
      ? '暂未启用工作量法，请先核定折旧政策'
      : '进入固定资产，核对卡片、折旧和总账差异',
  ]),
  [
    '存货期初',
    '其他入库单',
    '其他出库单',
    '调拨单',
    '盘点单',
    '出库成本核算',
    '存货期末处理',
    '收发存汇总表',
    '存货与总账对账',
  ].map((x, i): Row => [
    x,
    'workbench',
    'stock',
    i < 5 ? '原仓库系统填单，在此导入核对' : '核对原仓库记录及复算结果',
  ]),
  [
    ['资产负债表', 'formal-books', 'reports'],
    ['利润表', 'formal-books', 'reports'],
    ['现金流量表', 'formal-books', 'reports'],
    ['经营报表', 'documents', 'analytics'],
    ['报表复核', 'formal-books', 'reports'],
  ],
  [
    ['选项', 'catalog', 'word', '核算政策与账套启用'],
    ['用户与权限', 'workbench', 'access'],
    ['自动处理记录', 'runs'],
    ['消息通知', 'messages'],
  ],
];
const common: Row[] = [
  ['我的工作', 'workbench', undefined, undefined, '岗位工作台'],
  ['数据看板', 'insights', undefined, undefined, '集团经营驾驶舱 经营驾驶舱'],
  ['资料导入', 'workbench', 'import', undefined, '导入资料'],
  ['本月进度', 'monthly', undefined, undefined, '月结驾驶舱'],
  ['T+ 交接', 'documents', 'tplus'],
  ['发票与税务', 'documents', 'tax'],
  ['电子档案', 'archive'],
];
// Permanent identifiers and the original numeric links, independent of menu order.
const targets: Record<string, [string, string]> = {
  我的工作: ['home', '0-0'],
  数据看板: ['board', '0-1'],
  资料导入: ['collect', '0-2'],
  本月进度: ['months', '0-3'],
  'T+ 交接': ['tplus', '0-4'],
  发票与税务: ['tax', '0-5'],
  电子档案: ['archive', '0-6'],
  会计科目: ['accounts', '1-0'],
  辅助核算档案: ['auxiliaries', '1-1'],
  凭证字: ['words', '1-2'],
  科目映射: ['mappings', '1-3'],
  存货档案: ['materials', '1-4'],
  仓库档案: ['warehouses', '1-5'],
  填制凭证: ['entry', '2-0'],
  凭证管理: ['vouchers', '2-1'],
  凭证审核: ['review', '2-2'],
  常用凭证: ['recurring', '2-3'],
  现金流量分配: ['cash', '2-4'],
  期初余额: ['opening', '2-5'],
  科目余额表: ['trial', '2-6'],
  明细账: ['detail', '2-7'],
  辅助余额表: ['aux', '2-8'],
  期间损益结转: ['closing-transfer', '2-9'],
  期末结账: ['close', '2-10'],
  单据生凭证: ['generate', '2-11'],
  凭证模板: ['templates', '2-12'],
  收款单: ['receipts', '3-0'],
  付款单: ['payments', '3-1'],
  银行对账: ['reconcile', '3-2'],
  收付款核销: ['settle', '3-3'],
  资产类别: ['asset-types', '4-0'],
  卡片管理: ['asset-cards', '4-1'],
  资产变动: ['asset-change', '4-2'],
  资产处置: ['asset-retire', '4-3'],
  资产盘点: ['asset-inventory', '4-4'],
  工作量录入: ['asset-usage', '4-5'],
  计提折旧与摊销: ['asset-depreciation', '4-6'],
  折旧统计表: ['asset-stats', '4-7'],
  与总账对账: ['asset-reconcile', '4-8'],
  存货期初: ['stock-opening', '5-0'],
  其他入库单: ['stock-in', '5-1'],
  其他出库单: ['stock-out', '5-2'],
  调拨单: ['stock-transfer', '5-3'],
  盘点单: ['stock-inventory', '5-4'],
  出库成本核算: ['stock-cost', '5-5'],
  存货期末处理: ['stock-close', '5-6'],
  收发存汇总表: ['stock-summary', '5-7'],
  存货与总账对账: ['stock-reconcile', '5-8'],
  资产负债表: ['balance', '6-0'],
  利润表: ['profit', '6-1'],
  现金流量表: ['cashflow', '6-2'],
  经营报表: ['analysis', '6-3'],
  报表复核: ['report-review', '6-4'],
  选项: ['preferences', '7-0'],
  用户与权限: ['users', '7-1'],
  自动处理记录: ['runs', '7-2'],
  消息通知: ['messages', '7-3'],
};
/**
 * Resolve a canonical finance slot or a link saved before slots were renamed.
 * Both forms identify the same feature, not two menu entries.
 */
export function financeSlotAlias(raw: string | null | undefined): string | null {
  const key = raw?.trim();
  if (!key) return null;
  for (const [slot, legacy] of Object.values(targets)) {
    if (key === slot || key === legacy) return slot;
  }
  return null;
}
export function financeItems(caps: Caps): FinanceItem[] {
  return [common, ...groups].flatMap((rows, i) =>
    rows.flatMap(([name, view, panel, note, aliases]) => {
      if (
        panel === 'access'
          ? !caps.access
          : panel === 'import' || panel === 'stock'
            ? !caps.accounting
            : !navigationAllowed(navigationItem(navigationParents[view]), caps)
      )
        return [];
      return [
        {
          name,
          unavailable: name === '工作量录入',
          slot: targets[name][0],
          legacySlot: targets[name][1],
          module: i === 0 ? '常用' : modules[i - 1].label,
          view,
          panel,
          note,
          aliases,
          book:
            workspaceUsesBook(view) ||
            panel === 'stock' ||
            panel === 'import' ||
            view === 'documents',
        },
      ];
    }),
  );
}
export function financeUrl(entry: FinanceItem, book?: BookChoice | string) {
  const q = new URLSearchParams();
  if (typeof book === 'string') {
    if (book) q.set('book', book);
  } else if (book) {
    q.set('book', book.id);
    if (book.company_id) q.set('company', book.company_id);
    q.set('period', book.period);
  }
  if (entry.panel) {
    if (entry.slot) q.set('item', entry.slot);
    q.set('desk', entry.panel);
    if (entry.view === 'documents') q.set('ledger_tab', entry.panel);
    if (entry.panel === 'periodic') q.set('finance', 'periodic');
    if (entry.name === '期间损益结转') q.set('action', 'closing');
    const statement = new Map([
      ['资产负债表', 'balance'],
      ['利润表', 'profit'],
      ['现金流量表', 'cash'],
    ]).get(entry.name);
    if (statement) q.set('statement', statement);
  }
  return (
    '/workspace/' +
    entry.view +
    (q.size ? '?' + q.toString() : '') +
    (entry.panel === 'reports' ? '#formal-close' : '')
  );
}
export type FinanceBridge = {
  company: string;
  period: string;
  book: string;
  request?: FinanceItem;
  clear: () => void;
};
