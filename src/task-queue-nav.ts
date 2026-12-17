/**
 * OPT10 presentation helpers for continuing through a task queue.
 * Opening still re-authorizes the task on the server; nothing here confirms or mutates work.
 */
export type QueueRow = { key: string };

/** The row that followed `key` on the page, or '' when the handled item was last. */
export function nextTaskKeyAfter(rows: readonly QueueRow[], key: string): string {
  const index = rows.findIndex((row) => row.key === key);
  if (index < 0) return '';
  return rows[index + 1]?.key ?? '';
}

/** Only continue to a row that is still visible in the reloaded queue. */
export function continueTaskRow<T extends QueueRow>(
  rows: readonly T[],
  nextKey: string,
): T | undefined {
  if (!nextKey) return undefined;
  return rows.find((row) => row.key === nextKey);
}

/** J/K target: move from the focused row, or from the first/last row without a focus. */
export function adjacentTaskKey(
  rows: readonly QueueRow[],
  activeKey: string,
  step: 1 | -1,
): string {
  if (!rows.length) return '';
  const index = rows.findIndex((row) => row.key === activeKey);
  if (index < 0) return step === 1 ? rows[0].key : rows[rows.length - 1].key;
  const next = Math.min(rows.length - 1, Math.max(0, index + step));
  return rows[next].key;
}

const BLOCKING_SELECTOR =
  'input, textarea, select, [contenteditable="true"], [role="textbox"], [role="combobox"], [role="dialog"], [role="alertdialog"], [aria-modal="true"]';

/**
 * Never treat a keystroke as a queue shortcut while typing, composing (IME),
 * holding a modifier, or while any dialog layer is open.
 */
export function queueShortcutAllowed(
  event: {
    key?: string;
    defaultPrevented?: boolean;
    isComposing?: boolean;
    keyCode?: number;
    altKey?: boolean;
    ctrlKey?: boolean;
    metaKey?: boolean;
    target?: unknown;
  },
  root?: { querySelector?: (selector: string) => unknown } | null,
): boolean {
  if (event.defaultPrevented || event.isComposing || event.keyCode === 229) return false;
  if (event.altKey || event.ctrlKey || event.metaKey) return false;
  const target = event.target as { closest?: (selector: string) => unknown } | null | undefined;
  if (target && typeof target.closest === 'function' && target.closest(BLOCKING_SELECTOR))
    return false;
  const scope = root ?? (typeof document !== 'undefined' ? document : null);
  if (scope && typeof scope.querySelector === 'function') {
    if (
      scope.querySelector(
        '[role="dialog"], [role="alertdialog"], [aria-modal="true"], dialog[open], .modal-backdrop',
      )
    )
      return false;
  }
  return true;
}
