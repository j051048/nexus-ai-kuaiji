import { createPortal } from 'react-dom';
import { useEffect, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import type { NavigationCapabilities } from './workspace-navigation';
import type { Session, BookChoice } from './types';
import { financeItems, financeUrl, type FinanceItem, type FinanceBridge } from './finance-items';
import { modules } from './desk-collection';
import { bookOptionLabel } from './desk-books';
import { confirmLeaveIfDirty, hasUnsavedEdits } from './unsaved-guard';
import { useBookChoices } from './useBookChoices';
import './finance-rail.css';

function canOpenBook(item: FinanceItem, book: BookChoice) {
  return (item.panel !== 'import' && item.panel !== 'stock') || book.permissions.edit;
}

type Props = {
  session: Session;
  caps: NavigationCapabilities;
  state: FinanceBridge;
  locked: boolean;
  close: () => void;
  expand: () => void;
  mobileOpen: boolean;
  onHome: () => void;
  onAccess?: () => void;
  /** Labels already owned by the primary workspace navigation. */
  hideNames?: ReadonlySet<string>;
};
export function resolveFinanceRequest(
  caps: NavigationCapabilities,
  slot?: string | null,
): FinanceItem | undefined {
  if (!slot) return undefined;
  return financeItems(caps).find((i) => i.slot === slot || i.legacySlot === slot);
}

export function FinanceRail({
  session,
  caps,
  state,
  locked,
  close,
  expand,
  mobileOpen,
  onHome,
  onAccess,
  hideNames,
}: Props) {
  const location = useLocation(),
    go = useNavigate(),
    params = new URLSearchParams(location.search);
  // 展示去重（hideNames）与命令执行（allOptions）严格分离：
  // 财务主管主导航已有“凭证审核”时，侧栏不重复渲染同名按钮，但 Ctrl+K 命令路由
  // 和待选账状态仍从完整有权清单 allOptions 解析，绝不静默丢弃跳转命令。
  const allOptions = financeItems(caps);
  const options = allOptions.filter((item) => !hideNames?.has(item.name));
  const view = location.pathname.split('/').at(-1);
  const active =
    allOptions.find(
      (o) =>
        o.view === view &&
        (o.panel ?? '') === (params.get('desk') ?? '') &&
        (!params.get('item') ||
          params.get('item') === o.slot ||
          params.get('item') === o.legacySlot),
    ) ??
    allOptions.find((o) => o.view === view && ['accounting', 'review', 'catalog'].includes(view));
  const mount = document.getElementById('finance-open-pages');
  const [section, choose] = useState(active && active.module !== '常用' ? active.module : '总账');
  const scope = [session.scope_key, state.book, state.period, state.company].join('/');
  const origin = scope + '/' + location.key;
  const [pending, waitFor] = useState<{ slot: string; origin: string }>();
  const waiting =
    pending?.origin === origin ? resolveFinanceRequest(caps, pending.slot) : undefined;
  const [booksRequested, setBooksRequested] = useState(false);
  const prompt = useRef<HTMLDivElement>(null);
  // The unscoped task list does not need statistics for every accessible book.
  const deferred = view === 'home' || (view === 'workbench' && !state.book);
  const loadBooks = !deferred || booksRequested || waiting !== undefined;
  const books = useBookChoices(session, loadBooks);
  const available = books.data ?? [];
  const matchesScope = (b: BookChoice) =>
    (!state.company || state.company === b.company_id) &&
    (!state.period || state.period === b.period);
  const current = available.find(
    (b) => b.id === (books.selectedId ?? state.book) && matchesScope(b),
  );
  // Resolve a unique book only for an explicit book-required action. An
  // aggregate view must stay aggregate, and a stale link must not be retargeted.
  const destination =
    current ??
    (!state.book &&
    !books.loading &&
    !books.error &&
    available.length === 1 &&
    matchesScope(available[0])
      ? available[0]
      : undefined);
  const choices = waiting ? available.filter((b) => canOpenBook(waiting, b)) : available;
  const home = options.find((o) => o.name === '我的工作');
  const [recent, setRecent] = useState<{ scope: string; slots: string[] }>({
    scope: '',
    slots: [],
  });
  const tabs =
    recent.scope === scope
      ? recent.slots
          .map((id) => resolveFinanceRequest(caps, id))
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
  function enter(item: FinanceItem, book = item.book ? destination : current) {
    if (locked || item.unavailable) return;
    const proceed = () => {
      if (item.panel === 'access') {
        waitFor(undefined);
        close();
        onAccess?.();
        return;
      }
      if (item.book && (!book || !canOpenBook(item, book))) {
        setBooksRequested(true);
        if (item.slot) waitFor({ slot: item.slot, origin });
        if (window.innerWidth <= 740) expand();
        return;
      }
      waitFor(undefined);
      close();
      const remember = current?.id ?? (books.loading ? state.book || params.get('book') || '' : '');
      void go(financeUrl(item, item.book || item === home ? book : remember));
    };
    const remember = current?.id ?? (books.loading ? state.book || params.get('book') || '' : '');
    const targetUrl =
      item.panel === 'access'
        ? null
        : financeUrl(item, item.book || item === home ? book : remember);
    const currentUrl = location.pathname + location.search;
    if (hasUnsavedEdits() && (!targetUrl || targetUrl !== currentUrl)) {
      void confirmLeaveIfDirty({
        title: `离开当前表单并前往「${item.name}」？`,
        description: '当前页面存在未保存的表单草稿，切换功能页后未保存内容将会丢失。',
        confirmLabel: '放弃草稿并离开',
        cancelLabel: '留在当前页面',
      }).then((ok) => {
        if (ok) proceed();
      });
      return;
    }
    proceed();
  }
  useEffect(() => {
    if (state.request && !locked) {
      const target = resolveFinanceRequest(caps, state.request?.slot);
      state.clear();
      if (target) enter(target);
      return;
    }
    if (!waiting) return;
    if (locked || (!mobileOpen && window.innerWidth <= 740)) {
      waitFor(undefined);
    } else if (destination && canOpenBook(waiting, destination)) {
      enter(waiting, destination);
    }
  });
  useEffect(() => {
    if (!pending) return;
    prompt.current?.focus();
    prompt.current?.scrollIntoView({ block: 'nearest' });
  }, [pending, books.loading, books.error]);
  function selectBook(id: string) {
    const b = choices.find((x) => x.id === id);
    // Rebuild from the menu entry. Never copy a record, preview or action
    // from the previous company's URL to the new book.
    const target = waiting ?? (active?.book && !active.unavailable ? active : home);
    if (b && target) enter(target, b);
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
                onClick={() => {
                  waitFor(undefined);
                  choose(m.label);
                }}
              >
                {m.label}
              </button>
            ))}
        </nav>
        <select
          data-selected={!!current}
          title={current ? bookOptionLabel(current) : undefined}
          value={current?.id ?? ''}
          aria-label="选择单位、账套和月份"
          disabled={locked || books.loading}
          onPointerEnter={() => setBooksRequested(true)}
          onFocus={() => setBooksRequested(true)}
          onPointerDown={() => setBooksRequested(true)}
          onChange={(e) => selectBook(e.target.value)}
        >
          <option value="" disabled>
            {books.loading
              ? '读取账套…'
              : state.book && !current
                ? '请重新选择账套'
                : !state.company && !active?.book && !waiting
                  ? '全部授权单位'
                  : '选择单位和账套'}
          </option>
          {available.map((b) => (
            <option key={b.id} value={b.id} disabled={!!waiting && !canOpenBook(waiting, b)}>
              {bookOptionLabel(b)}
            </option>
          ))}
        </select>
      </div>
      {books.error ? (
        <div
          ref={prompt}
          tabIndex={-1}
          className="finance-book-prompt finance-book-error"
          role="alert"
        >
          <p>
            账套读取失败{waiting ? `，无法打开${waiting.name}` : ''}
            。缺项：已授权账套；责任岗：具备该账套办理权限的财务岗位；下一步：重新读取账套后再选择。
          </p>
          <button type="button" onClick={books.reload}>
            重新读取账套
          </button>
        </div>
      ) : (
        waiting && (
          <div
            ref={prompt}
            tabIndex={-1}
            className="finance-book-prompt"
            role="group"
            aria-label="选择账套"
          >
            {books.loading ? (
              <p role="status">正在读取账套，准备打开{waiting.name}…</p>
            ) : !choices.length ? (
              <p role="status">{available.length ? '没有可编辑的账套' : '没有已授权的账套'}</p>
            ) : (
              <>
                <p role="status">请先选择账套，再打开{waiting.name}</p>
                <div className="finance-book-choices">
                  {choices.map((b) => (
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
            <button type="button" onClick={() => waitFor(undefined)}>
              取消选择
            </button>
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
