import { api } from './api';
import type { Session } from './types';

export const observedSources = {
  bank: '银行资料',
  invoice: '发票',
  business: '业务单据',
  oa: '泛微 OA',
  workbook: '计提摊销',
  assets: '资产与仓储',
  tax: '税务底稿',
  tplus: 'T+ 交接',
  voucher: '凭证',
  exception: '异常处理',
  close: '月结',
};
export const observedActivities = {
  prepare: '经办',
  review: '复核',
  supplement: '退补',
  month_close: '月结检查',
};
export interface WorkObservation {
  source: keyof typeof observedSources;
  activity: keyof typeof observedActivities;
  complexity: 'standard' | 'exception';
}
export interface OfflineWork extends WorkObservation {
  basis: string;
  offline_minutes: number;
  stream: string;
}
interface Totals {
  active_ms: number | null;
  wait_ms: number | null;
  offline_minutes: number | null;
}
export interface ObservedSummary extends Totals {
  groups: (WorkObservation & Totals & { touches: number; book_id: string })[];
}

export function readObserved(value: unknown, books: string[]): ObservedSummary {
  const m = value as ObservedSummary;
  const keys = ['active_ms', 'wait_ms', 'offline_minutes'] as const;
  const count = (n: number | null) => n === null || (Number.isSafeInteger(n) && n >= 0);
  if (
    !Array.isArray(m?.groups) ||
    !m.groups.every(
      (g) =>
        g &&
        books.includes(g.book_id) &&
        Object.keys(observedSources).includes(g.source) &&
        Object.keys(observedActivities).includes(g.activity) &&
        ['standard', 'exception'].includes(g.complexity) &&
        Number.isSafeInteger(g.touches) &&
        g.touches >= 0 &&
        keys.every((k) => count(g[k])),
    ) ||
    !keys.every((k) => {
      const values = m.groups.map((g) => g[k]).filter((n) => n !== null);
      return count(m[k]) && m[k] === (values.length ? values.reduce((a, b) => a + b, 0) : null);
    })
  )
    throw new Error('自动记录与账套范围或明细不符，请刷新核对。');
  return m;
}

export function partitionObservation(
  from: number,
  to: number,
  lastInput: number,
  waiting: boolean,
  visible: boolean,
) {
  const elapsed =
    visible && to - from <= 30_000 ? Math.max(0, Math.min(to, lastInput + 30_000) - from) : 0;
  return { active_ms: waiting ? 0 : elapsed, wait_ms: waiting ? elapsed : 0 };
}

// Only a deliberate input inside a book-bound handling surface opens a stream.
// Never send click targets, typed text, file names, document ids or window titles.
export function observeWork(session: Session, warn: () => void) {
  if (!session.role || !['operator', 'reviewer', 'admin', 'owner', 'viewer'].includes(session.role))
    return;
  let current: ReturnType<typeof open> | null = null;
  let disposed = false;
  const foreground = () => document.visibilityState === 'visible' && document.hasFocus();
  function open(el: HTMLElement) {
    const identity = {
      book_id: el.dataset.workBook,
      source: el.dataset.workSource,
      activity: el.dataset.workActivity ?? 'prepare',
      complexity: el.dataset.workComplexity ?? 'standard',
      stream: crypto.randomUUID().replace(/-/g, ''),
    };
    const stable = () =>
      el.isConnected &&
      identity.book_id === el.dataset.workBook &&
      identity.source === el.dataset.workSource &&
      identity.activity === (el.dataset.workActivity ?? 'prepare') &&
      identity.complexity === (el.dataset.workComplexity ?? 'standard');
    const busy = () => el.dataset.workBusy === 'true' || el.getAttribute('aria-busy') === 'true';
    let since = performance.now(),
      lastInput = since,
      sequence = 0,
      touches = 1;
    let working = 0,
      waiting = 0,
      pending = busy();
    let sending = Promise.resolve(),
      failed = false;
    function sample() {
      const now = performance.now();
      const interval = partitionObservation(since, now, lastInput, pending, true);
      working += interval.active_ms;
      waiting += interval.wait_ms;
      since = now;
      pending = busy();
    }
    function flush() {
      const active_ms = Math.min(30_000, Math.floor(working));
      const wait_ms = Math.min(30_000 - active_ms, Math.floor(waiting));
      if (!touches && !active_ms && !wait_ms) return;
      const body = { ...identity, sequence: sequence++, touches, active_ms, wait_ms };
      working = waiting = touches = 0;
      sending = sending.then(async () => {
        if (failed) return;
        try {
          await api('/efficiency/observations', session, { method: 'POST', body });
        } catch {
          failed = true;
          if (!disposed) warn();
        }
      });
    }
    flush();
    const watch = new MutationObserver(() => {
      if (!stable()) return finish();
      sample();
    });
    watch.observe(el, {
      attributes: true,
      attributeFilter: [
        'data-work-busy',
        'aria-busy',
        'data-work-book',
        'data-work-source',
        'data-work-activity',
        'data-work-complexity',
      ],
    });
    // A route can disappear via browser history without another click.
    // Watch only the ancestor chain, not all table mutations in the document.
    for (let parent = el.parentElement; parent; parent = parent.parentElement)
      watch.observe(parent, { childList: true });
    const timer = window.setInterval(() => {
      if (!stable() || !foreground() || performance.now() - lastInput >= 30_000) return finish();
      sample();
      flush();
    }, 10_000);
    return {
      el,
      stable,
      touch(count: boolean) {
        sample();
        if (count) touches = Math.min(1000, touches + 1);
        lastInput = since;
      },
      close() {
        clearInterval(timer);
        watch.disconnect();
        sample();
        flush();
      },
    };
  }
  function finish() {
    current?.close();
    current = null;
  }
  function input(event: Event) {
    // Checkbox/radio activation already emits a click, including via Space.
    if (
      event.type === 'change' &&
      event.target instanceof HTMLInputElement &&
      ['radio', 'checkbox'].includes(event.target.type)
    )
      return;
    if (
      event.type === 'click' &&
      event.target instanceof Element &&
      event.target.closest('label')?.control?.matches('input[type=checkbox],input[type=radio]') &&
      !event.target.closest('input,select,textarea,button,a')
    )
      return;
    const el =
      event.target instanceof Element && !event.target.closest('[data-work-exclude]')
        ? event.target.closest<HTMLElement>('[data-work-book][data-work-source]')
        : null;
    if (!el?.dataset.workBook || !foreground()) return finish();
    if (!current || current.el !== el || !current.stable()) {
      finish();
      current = open(el);
    } else {
      current.touch(event.type !== 'input');
    }
  }
  function hide() {
    if (!foreground()) finish();
  }
  const inputs = ['click', 'change', 'input'];
  inputs.forEach((type) => document.addEventListener(type, input, true));
  document.addEventListener('visibilitychange', hide);
  window.addEventListener('blur', finish);
  window.addEventListener('pagehide', finish);
  return () => {
    disposed = true;
    finish();
    inputs.forEach((type) => document.removeEventListener(type, input, true));
    document.removeEventListener('visibilitychange', hide);
    window.removeEventListener('blur', finish);
    window.removeEventListener('pagehide', finish);
  };
}
