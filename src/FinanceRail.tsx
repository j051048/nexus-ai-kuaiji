import { createPortal } from 'react-dom';
import { useEffect, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import type { NavigationCapabilities } from './workspace-navigation';
import type { Session, Book } from './types';
import { financeItems, financeUrl, type FinanceItem, type FinanceBridge } from './finance-items';
import { modules } from './desk-collection';
import { bookOptionLabel, deskBooks } from './desk-books';
import { useScopedQuery } from './useScopedQuery';
import './finance-rail.css';

type Props = {
  session: Session;
  caps: NavigationCapabilities;
  state: FinanceBridge;
  locked: boolean;
  close: () => void;
  expand: () => void;
  onHome: () => void;
  onAccess?: () => void;
};
export function FinanceRail({
  session,
  caps,
  state,
  locked,
  close,
  expand,
  onHome,
  onAccess,
}: Props) {
  const location = useLocation(),
    go = useNavigate(),
    params = new URLSearchParams(location.search);
  const options = financeItems(caps);
  const view = location.pathname.split('/').at(-1);
  const active =
    options.find(
      (o) =>
        o.view === view &&
        (!o.panel || o.panel === params.get('desk')) &&
        (!params.get('item') || params.get('item') === o.slot),
    ) ?? options.find((o) => o.view === view && ['accounting', 'review', 'catalog'].includes(view));
  const mount = document.getElementById('finance-open-pages');
  const [section, choose] = useState(active && active.module !== '常用' ? active.module : '总账');
  const [waiting, waitFor] = useState<FinanceItem>();
  const [booksRequested, setBooksRequested] = useState(false);
  const select = useRef<HTMLSelectElement>(null);
  // Home stays a single bootstrap read: only load optional book choices when
  // the user opens the picker, reaches for a book-required action, or is on a
  // finance page that already needs the current book.
  const loadBooks = view !== 'home' || booksRequested || waiting !== undefined;
  const books = useScopedQuery(
    (signal) => (loadBooks ? deskBooks(session, '', '', signal) : Promise.resolve([])),
    loadBooks ? session.scope_key : '',
  );
  const available = books.data ?? [];
  const current = available.find(
    (b) =>
      b.id === state.book &&
      (!state.company || state.company === b.company_id) &&
      (!state.period || state.period === b.period),
  );
  const home = options.find((o) => o.name === '我的工作');
  const scope = [session.scope_key, state.book, state.period, state.company].join('/');
  const [recent, setRecent] = useState<{ scope: string; slots: string[] }>({
    scope: '',
    slots: [],
  });
  const tabs =
    recent.scope === scope
      ? recent.slots
          .map((id) => options.find((o) => o.slot === id))
          .filter((x): x is FinanceItem => !!x)
      : [];
  useEffect(() => {
    waitFor(undefined);
    if (active?.module && active.module !== '常用') choose(active.module);
    const slot = active?.slot;
    if (slot && active.book)
      setRecent((old) => ({
        scope,
        slots: [...(scope === old.scope ? old.slots : []).filter((x) => x !== slot), slot].slice(
          -4,
        ),
      }));
  }, [active?.module, active?.slot, active?.book, scope, location.key]);
  function enter(item: FinanceItem, book = current) {
    if (locked || item.unavailable) return;
    if (item.panel === 'access') {
      close();
      onAccess?.();
      return;
    }
    if (item.book && !book) {
      setBooksRequested(true);
      waitFor(item);
      if (window.innerWidth <= 740) expand();
      requestAnimationFrame(() => select.current?.focus());
      return;
    }
    waitFor(undefined);
    close();
    // Book-required pages need the full accounting context. Company-level
    // pages (insights, archive, monthly, ...) only remember which book the
    // user came from, so returning to a book page does not become a dead end.
    // Company and period stay cleared there to keep their existing aggregate
    // scope semantics.
    void go(
      financeUrl(item, item.book || item === home ? book : current, !item.book && item !== home),
    );
  }
  useEffect(() => {
    if (waiting && current && !locked) {
      enter(waiting, current);
      return;
    }
    if (!state.request || locked) return;
    const target = options.find((i) => i.slot === state.request?.slot);
    state.clear();
    if (target) enter(target);
  });
  function selectBook(id: string) {
    const b = available.find((x) => x.id === id);
    if (b && home) enter(waiting ?? home, b);
  }
  const button = (item: FinanceItem) => (
    <button
      type="button"
      disabled={locked || item.unavailable}
      key={item.slot}
      aria-current={item === active ? 'page' : undefined}
      title={item.note}
      onClick={() => enter(item)}
    >
      {item.name}
      {item.unavailable && '（未启用）'}
    </button>
  );
  return (
    <div className="finance-rail">
      <div className="finance-ribbon">
        <a
          className={'finance-brand' + (locked ? ' is-locked' : '')}
          href="/workspace/home"
          aria-label="衡账，返回工作台"
          aria-disabled={locked || undefined}
          onClick={(event) => {
            event.preventDefault();
            if (!locked) onHome();
          }}
        >
          <i>衡</i>
          <span className="finance-brand-name">衡账</span>
        </a>
        <nav aria-label="财务模块">
          {modules
            .filter((m) => options.some((i) => i.module === m.label))
            .map((m) => (
              <button
                key={m.label}
                type="button"
                aria-pressed={m.label === section}
                onClick={() => choose(m.label)}
              >
                {m.label}
              </button>
            ))}
        </nav>
        <select
          ref={select}
          data-selected={!!current}
          title={current ? bookOptionLabel(current) : undefined}
          value={current?.id ?? ''}
          aria-label="选择单位、账套和月份"
          disabled={locked || books.loading}
          onFocus={() => setBooksRequested(true)}
          onPointerDown={() => setBooksRequested(true)}
          onChange={(e) => selectBook(e.target.value)}
        >
          <option value="" disabled>
            {books.loading
              ? '读取账套…'
              : view === 'insights'
                ? '各单位汇总'
                : state.book && !current
                  ? '请重新选择账套'
                  : '选择单位和账套'}
          </option>
          {available.map((b) => (
            <option key={b.id} value={b.id}>
              {bookOptionLabel(b)}
            </option>
          ))}
        </select>
      </div>
      {books.error ? (
        <button onClick={books.reload}>重新读取账套</button>
      ) : (
        waiting && (
          <div className="finance-book-prompt" role="group" aria-label="选择账套">
            {!books.loading && !available.length ? (
              <p role="status">没有已授权的账套</p>
            ) : (
              <>
                <p role="status">请先选择账套，再打开{waiting.name}</p>
                <p className="finance-book-prompt-hint">选择后将直接打开：{waiting.name}</p>
                <div className="finance-book-choices">
                  {available.map((b) => (
                    <button
                      type="button"
                      key={b.id}
                      disabled={locked}
                      onClick={() => selectBook(b.id)}
                    >
                      {bookOptionLabel(b)}
                    </button>
                  ))}
                </div>
              </>
            )}
          </div>
        )
      )}
      <nav aria-label="常用功能">{options.filter((i) => i.module === '常用').map(button)}</nav>
      <nav aria-label={section + '菜单'}>
        <strong>{section}</strong>
        {options.filter((i) => i.module === section).map(button)}
      </nav>
      {active?.note && <p>{active.note}</p>}
      {!!tabs.length &&
        mount &&
        createPortal(
          <nav aria-label="已打开的页面" className="finance-tabs">
            {tabs.map((o) => (
              <span key={o.slot}>
                {button(o)}
                <button
                  type="button"
                  disabled={locked}
                  aria-label={'关闭' + o.name}
                  onClick={() => {
                    setRecent((old) => ({ ...old, slots: old.slots.filter((x) => x !== o.slot) }));
                    if (active === o && home) enter(tabs.filter((i) => i !== o).at(-1) ?? home);
                  }}
                >
                  ×
                </button>
              </span>
            ))}
          </nav>,
          mount,
        )}
    </div>
  );
}
