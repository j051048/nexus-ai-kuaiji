import { useScopedQuery } from './useScopedQuery';
import { deskBooks } from './desk-books';
import { useRef, useState } from 'react';
import { modules } from './desk-collection';
import {
  navigationAllowed,
  navigationItem,
  navigationParents,
  type NavigationCapabilities,
  type NavigationId,
} from './workspace-navigation';
import { workspaceUsesBook, type WorkspaceView } from './workspace-route';
import type { Book } from './types';
import type { DocumentsJumpTarget } from './documents-types';
import './finance-modules.css';

const ledgerSteps = [
  ['documents', '核算会计', '核对原单和附件'],
  ['accounting', '制单岗', '编制凭证，提交审核'],
  ['review', '复核岗', '审核已提交的凭证'],
  ['formal-books', '记账岗', '核对记账结果和余额'],
  ['closing', '财务主管', '检查差异，确认结账'],
] as const;
const names: Partial<Record<WorkspaceView, string>> = {
  catalog: '会计科目与辅助核算',
  balances: '期初余额',
  accounting: '凭证处理',
  'formal-books': '正式账簿',
  closing: '期末结账',
  writeoff: '收款核销',
  reconciliation: '银行对账',
  settlement: '往来结算',
};
export default function FinanceModuleBar({
  caps,
  paused,
  onStock,
  team,
  session,
  book: initialBook,
  company,
  period,
  open,
  desk,
  counts,
}: {
  caps: NavigationCapabilities;
  paused?: boolean;
  onStock?: (id: string) => void;
  team?: () => void;
  session: import('./types').Session;
  book?: Book;
  company: string;
  period: string;
  open: (v: WorkspaceView, book?: Book, panel?: 'statements' | 'periodic') => void;
  desk?: (target: DocumentsJumpTarget) => void;
  counts: { action: number | null; waiting: number | null };
}) {
  const [index, select] = useState(-1);
  const [filter, search] = useState('');
  const picker = useRef<HTMLSelectElement | null>(null);
  const trigger = useRef<HTMLButtonElement | null>(null);
  const current = modules[index];
  const match = (s: string) => s.includes(filter.trim());
  const [chosen, choose] = useState(initialBook?.id ?? '');
  const {
    data: options,
    error,
    loading,
  } = useScopedQuery(
    async (signal) => (current ? deskBooks(session, company, period, signal) : []),
    JSON.stringify([session.scope_key, company, period, !!current]),
  );
  const book = options?.find((b) => b.id === chosen);
  const scoped = !!book;
  function close() {
    select(-1);
    search('');
    trigger.current?.focus();
  }
  const actions: { label: string; step?: string; go: () => void | boolean }[] = (
    filter.trim() ? modules : [current]
  )
    .filter(Boolean)
    .flatMap((m) =>
      m.links.flatMap((key) => {
        if (key === 'access')
          return team && match('人员与权限') ? [{ label: '人员与权限', go: team }] : [];
        if (key === 'payroll')
          return onStock && match('存货计价与核对')
            ? [
                {
                  label: '存货计价与核对',
                  go: () => {
                    if (!book) {
                      picker.current?.focus();
                      return false;
                    }
                    onStock(book.id);
                    return true;
                  },
                },
              ]
            : [];
        const parent =
          (navigationParents as Record<string, NavigationId>)[key] ?? (key as NavigationId);
        const item = navigationItem(parent);
        const panel =
          key !== 'formal-books'
            ? undefined
            : m.label === '固定资产'
              ? 'periodic'
              : m.label === '财务报表'
                ? 'statements'
                : undefined;
        const label =
          panel === 'periodic'
            ? '资产卡片与折旧'
            : panel === 'statements'
              ? '月结与报表发布'
              : (names[key] ?? item.label);
        if (!match(label) || !navigationAllowed(item, caps)) return [];
        const needsBook = workspaceUsesBook(key) && !scoped;
        return [
          {
            step: key,
            label: needsBook ? label + '（先选账套）' : label,
            go: () => {
              if (needsBook) {
                picker.current?.focus();
                return false;
              }
              if (key === 'documents' && book && desk) {
                desk({
                  section: 'documents',
                  bookId: book.id,
                  companyId: book.company_id || company,
                  period: book.period,
                });
              } else {
                open(
                  key,
                  workspaceUsesBook(key) || key === 'review' || key === 'monthly'
                    ? book
                    : undefined,
                  panel,
                );
              }
              return true;
            },
          },
        ];
      }),
    );
  return (
    <section
      className="fm-shell"
      onKeyDown={(e) => {
        if (e.key === 'Escape' && current) close();
      }}
    >
      <nav aria-label="财务模块">
        {modules.map(({ label }, i) => (
          <button
            type="button"
            key={label}
            disabled={paused}
            aria-expanded={i === index}
            onClick={(e) => {
              trigger.current = e.currentTarget;
              select(index === i ? -1 : i);
              search('');
            }}
          >
            {label}
          </button>
        ))}
      </nav>
      {current && (
        <section aria-label="模块办理入口" className="fm-panel">
          <div>
            <strong>{current.label}</strong>
            <select
              ref={picker}
              aria-label="模块账套"
              disabled={loading || paused}
              value={book?.id || ''}
              onChange={(e) => choose(e.target.value)}
            >
              <option value="">
                {loading
                  ? '正在读取账套…'
                  : error
                    ? '读取失败，请重新打开'
                    : options?.length
                      ? '选择企业与账期'
                      : '当前范围暂无账套'}
              </option>
              {options?.map((b) => (
                <option key={b.id} value={b.id}>
                  {b.period} · {b.company_name || b.name}
                  {b.company_name && b.company_name !== b.name ? ' · ' + b.name : ''}
                  {b.purpose === 'rehearsal' ? '（演练）' : ''}
                </option>
              ))}
            </select>
            <input
              type="search"
              aria-label="搜索财务功能"
              placeholder="查找功能"
              value={filter}
              onChange={(e) => search(e.target.value)}
            />
            <button type="button" onClick={close}>
              收起
            </button>
          </div>
          {index === 1 && !filter && (
            <p>
              {book && (
                <strong>
                  账套待审核 {book.pending_count} · 异常 {book.exception_count} · 已审核{' '}
                  {book.approved_count}
                  <br />
                </strong>
              )}
              本岗待办 {counts.action ?? '待汇总'}　等待协作 {counts.waiting ?? '待汇总'}
            </p>
          )}
          {index === 1 && !filter ? (
            <ol className="fm-steps" aria-label="总账办理流程">
              {ledgerSteps.map(([key, role, hint], i) => {
                const a = actions.find((x) => x.step === key);
                return (
                  <li key={key}>
                    <strong>
                      {i + 1}　{role}
                    </strong>
                    <span>{hint}</span>
                    {a ? (
                      <button
                        type="button"
                        className="rw-btn"
                        disabled={paused}
                        onClick={() => {
                          if (a.go() !== false) close();
                        }}
                      >
                        {a.label}
                      </button>
                    ) : (
                      <span>由相应岗位办理</span>
                    )}
                  </li>
                );
              })}
            </ol>
          ) : actions.length ? (
            actions.map(({ label, go }) => (
              <button
                className="rw-btn"
                type="button"
                key={label}
                disabled={paused}
                onClick={() => {
                  if (go() !== false) close();
                }}
              >
                {label}
              </button>
            ))
          ) : (
            <p>当前权限内没有匹配的功能</p>
          )}
        </section>
      )}
    </section>
  );
}
