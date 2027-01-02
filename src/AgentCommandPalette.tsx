import { lazy, Suspense, useCallback, useEffect, useRef, useState } from 'react';
import {
  ArrowUpRight,
  Building2,
  Command,
  CornerDownLeft,
  LoaderCircle,
  Search,
  X,
} from 'lucide-react';
import { api, errorMessage } from './api';
import type { Book, Session, Workbench } from './types';

import { documentJump, parseLookupNumber, type NumberMatch } from './document-lookup';
import type { DocumentsJumpTarget } from './documents-types';
import { buildQuickCommands } from './quick-commands';
import { financeItems, type FinanceItem } from './finance-items';
import type { NavigationCapabilities } from './workspace-navigation';
const GroupQuery = lazy(() => import('./GroupQuery'));
export interface AgentCommand {
  id: string;
  label: string;
  description: string;
  run: () => void;
}

export function AgentCommandPalette({
  session,
  context,
  finance,
  canSearchBooks,
  searchScope,
  period,
  onOpenBook,
  onOpenDocument,
  onClose,
}: {
  session: Session;
  context: Parameters<typeof buildQuickCommands>[0];
  finance?: { caps: NavigationCapabilities; select: (item: FinanceItem) => void };
  canSearchBooks: boolean;
  searchScope: string;
  period?: string;
  onOpenBook: (book: Book) => void;
  onOpenDocument?: (target: DocumentsJumpTarget) => void;
  onClose: () => void;
}) {
  const [lookup, setLookup] = useState('');
  const opened = !!(canSearchBooks && onOpenDocument && lookup && lookup === searchScope);
  const commands = buildQuickCommands(context);
  const [query, setQuery] = useState(''),
    [page, setPage] = useState<{
      scope: string;
      books?: Book[];
      matches?: NumberMatch[];
      more?: boolean;
    }>(),
    [offset, setOffset] = useState(0),
    [loading, setLoading] = useState(false),
    [error, setError] = useState('');
  const number = canSearchBooks && onOpenDocument ? parseLookupNumber(query) : null;
  const numberInput = /^(记[-－]|2[0-9]{5}[-－])/.test(query.trim());
  const current = canSearchBooks && page?.scope === searchScope ? page : undefined;
  const books = current?.books ?? [];
  const matches = current?.matches ?? [];
  const more = current?.more;
  const input = useRef<HTMLInputElement>(null),
    dialog = useRef<HTMLDivElement>(null),
    epoch = useRef(0),
    scope = useRef(searchScope);
  scope.current = searchScope;
  useEffect(() => {
    const before = document.activeElement as HTMLElement | null,
      overflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    input.current?.focus();
    return () => {
      document.body.style.overflow = overflow;
      if (before?.isConnected) before.focus();
      epoch.current++;
    };
  }, []);
  const load = useCallback(
    async (signal: AbortSignal) => {
      const id = ++epoch.current,
        started = searchScope;
      setPage(undefined);
      setError('');
      if (!canSearchBooks || !query.trim() || (numberInput && !number)) {
        setLoading(false);
        return;
      }
      setLoading(true);
      try {
        if (number) {
          const value = await api<{ items: NumberMatch[]; has_more: boolean }>(
            '/documents/lookup',
            session,
            { method: 'POST', body: { number, offset }, signal },
          );
          if (!signal.aborted && id === epoch.current && started === scope.current) {
            setPage({ scope: started, matches: value.items, more: value.has_more });
          }
          return;
        }
        const value = await api<Workbench>(
          '/workbench?' + new URLSearchParams({ search: query.trim(), limit: '10', offset: '0' }),
          session,
          { signal },
        );
        if (!signal.aborted && id === epoch.current && started === scope.current)
          setPage({ scope: started, books: value.books });
      } catch (failure) {
        if (!signal.aborted && id === epoch.current && started === scope.current) {
          setPage(undefined);
          setError(number ? '单据查找失败，请重新查询。' : errorMessage(failure));
        }
      } finally {
        if (!signal.aborted && id === epoch.current && started === scope.current) setLoading(false);
      }
    },
    [query, session, canSearchBooks, number, numberInput, offset, searchScope],
  );
  useEffect(() => {
    const controller = new AbortController();
    const timer = window.setTimeout(() => void load(controller.signal), 180);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
      epoch.current++;
    };
  }, [load]);
  useEffect(() => {
    const revoke = () => {
      epoch.current++;
      setPage(undefined);
      setLoading(false);
      setOffset(0);
      setQuery('');
      setError('授权已更新，请关闭后重新查找。');
    };
    function background() {
      if (document.hidden) {
        revoke();
        setError('');
      }
    }
    document.addEventListener('visibilitychange', background);
    window.addEventListener('accounting:forbidden', revoke);
    window.addEventListener('accounting:unauthorized', revoke);
    return () => {
      document.removeEventListener('visibilitychange', background);
      window.removeEventListener('accounting:forbidden', revoke);
      window.removeEventListener('accounting:unauthorized', revoke);
    };
  }, []);
  function resetResults(nextPage: number) {
    epoch.current++;
    setPage(undefined);
    setOffset(nextPage);
    setLoading(true);
    setError('');
  }
  function key(event: React.KeyboardEvent) {
    if (event.key === 'Escape') {
      event.preventDefault();
      onClose();
    }
    if (event.key === 'Tab' && dialog.current) {
      const elements = Array.from(
        dialog.current.querySelectorAll<HTMLElement>(
          'button:not(:disabled),input:not(:disabled),select:not(:disabled)',
        ),
      ).filter((item) => item.getClientRects().length);
      if (event.shiftKey && document.activeElement === elements[0]) {
        event.preventDefault();
        elements[elements.length - 1]?.focus();
      } else if (!event.shiftKey && document.activeElement === elements[elements.length - 1]) {
        event.preventDefault();
        elements[0]?.focus();
      }
    }
    if (opened) return;
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      const buttons = Array.from(
        dialog.current?.querySelectorAll<HTMLButtonElement>('.agent-command-result') ?? [],
      );
      const index = buttons.findIndex((button) => button === document.activeElement);
      if (buttons.length) {
        event.preventDefault();
        buttons[
          (index + (event.key === 'ArrowDown' ? 1 : -1) + buttons.length) % buttons.length
        ]?.focus();
      }
    }
  }
  const term = query.trim().toLowerCase();
  const items =
    finance && term
      ? financeItems(finance.caps)
          .filter(
            (item) =>
              !item.unavailable && (item.name + (item.aliases ?? '')).toLowerCase().includes(term),
          )
          .map((item) => ({
            id: 'finance-' + item.name,
            label: item.name,
            description: item.note ?? item.module,
            run: () => finance.select(item),
          }))
      : [];
  const filtered = [
    ...items,
    ...commands.filter(
      (command) =>
        !items.some((i) => i.label === command.label) &&
        (command.label + command.description).toLowerCase().includes(term),
    ),
  ];
  return (
    <div
      className="agent-command-overlay"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div
        ref={dialog}
        role="dialog"
        aria-modal="true"
        aria-labelledby="agent-command-title"
        className="agent-command-dialog"
        style={opened ? { width: 1050 } : undefined}
        onKeyDown={key}
      >
        <div className="agent-command-input">
          <Search size={21} />
          <input
            aria-label="查找企业或工作入口"
            ref={input}
            id="agent-command-search"
            placeholder={
              onOpenDocument ? '查单位、业务单号或功能' : '搜索企业名称，或输入“复核”“后台”…'
            }
            aria-describedby={
              onOpenDocument && (!query.trim() || (numberInput && !number))
                ? 'lookup-example'
                : undefined
            }
            maxLength={120}
            value={query}
            onChange={(event) => {
              resetResults(0);
              setLookup('');
              setQuery(event.target.value);
            }}
          />
          <button className="icon-button" onClick={onClose} aria-label="关闭查找">
            <X size={18} />
          </button>
        </div>
        <div className="agent-command-results">
          <h2 id="agent-command-title">快速进入工作</h2>
          {canSearchBooks && onOpenDocument && (
            <button
              className="button secondary small"
              type="button"
              aria-expanded={opened}
              onClick={() => setLookup(opened ? '' : searchScope)}
            >
              {opened ? '返回工作入口' : '查凭证、合同与最近办理'}
            </button>
          )}
          {opened ? (
            <Suspense fallback={<p role="status">正在打开查数…</p>}>
              <GroupQuery
                session={session}
                initialKeyword={query.trim().slice(0, 80)}
                period={period || new Date().toLocaleDateString('sv-SE').slice(0, 7)}
              />
            </Suspense>
          ) : (
            <>
              {onOpenDocument && (!query.trim() || (numberInput && !number)) && (
                <p id="lookup-example">查单请输入完整业务单号，如 记-202610-0001</p>
              )}
              {filtered.map((command) => (
                <button
                  className="agent-command-result"
                  key={command.id}
                  onClick={() => {
                    onClose();
                    command.run();
                  }}
                >
                  <span>
                    <strong>{command.label}</strong>
                    <small>{command.description}</small>
                  </span>
                  <ArrowUpRight size={17} />
                </button>
              ))}
              {loading && (
                <p role="status">
                  <LoaderCircle className="spinner" size={16} />
                  {number ? '正在查找授权单位的业务单据…' : '正在查找授权企业…'}
                </p>
              )}
              {error && (
                <p className="inline-error" role="alert">
                  {error}
                </p>
              )}
              {number && onOpenDocument && matches.length > 0 && (
                <>
                  <h3>授权单位的业务单据</h3>
                  {matches.map((row) => (
                    <button
                      key={row.document_id}
                      className="agent-command-result"
                      onClick={() => {
                        onClose();
                        onOpenDocument(documentJump(row));
                      }}
                    >
                      <span>
                        <strong>
                          {row.company_name}
                          {row.company_name !== row.book_name && ' · ' + row.book_name}
                        </strong>
                        <small>
                          {row.period} · {row.document_no} · {row.type_label} · {row.status_label}
                        </small>
                      </span>
                      <CornerDownLeft size={15} />
                    </button>
                  ))}
                </>
              )}
              {number && offset > 0 && !loading && (
                <button className="text-button" onClick={() => resetResults(offset - 20)}>
                  上一页
                </button>
              )}
              {number && more && (
                <button className="text-button" onClick={() => resetResults(offset + 20)}>
                  下一页
                </button>
              )}
              {books.length > 0 && <h3>当前授权账套</h3>}
              {books.map((book) => (
                <button
                  className="agent-command-result"
                  key={book.id}
                  onClick={() => {
                    onClose();
                    onOpenBook(book);
                  }}
                >
                  <Building2 size={17} />
                  <span>
                    <strong>{book.company_name || book.name}</strong>
                    <small>
                      {book.name} · {book.period} ·{' '}
                      {book.period_status === 'closed' ? '已关期' : '开放期间'}
                    </small>
                  </span>
                  <CornerDownLeft size={15} />
                </button>
              ))}
              {query.trim() &&
                (!numberInput || number) &&
                !loading &&
                !error &&
                !matches.length &&
                !books.length &&
                !filtered.length && (
                  <p className="agent-command-empty">当前工作范围内没有匹配结果。请调整搜索。</p>
                )}
            </>
          )}
        </div>
        <footer>
          <span>
            <Command size={12} /> / Ctrl K 查找
          </span>
          <span>{opened ? 'Esc 关闭查找' : '↑ ↓ 选择 · Enter 打开 · Esc 返回'}</span>
        </footer>
      </div>
    </div>
  );
}
