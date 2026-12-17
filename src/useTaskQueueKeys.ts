import { useEffect, useRef } from 'react';
import { adjacentTaskKey, queueShortcutAllowed, type QueueRow } from './task-queue-nav';

/**
 * J/K moves real DOM focus between queue rows; Enter then opens the focused
 * row's native button (no synthetic confirmation). Disabled while locked.
 */
export function useTaskQueueKeys(rows: readonly QueueRow[], enabled: boolean) {
  const rowsRef = useRef(rows);
  rowsRef.current = rows;
  useEffect(() => {
    if (!enabled) return;
    function handle(event: KeyboardEvent) {
      if (!queueShortcutAllowed(event)) return;
      const key = event.key.toLowerCase();
      if (key !== 'j' && key !== 'k') return;
      const list = rowsRef.current;
      if (!list.length) return;
      const active = document.activeElement as HTMLElement | null;
      const activeKey = active?.closest<HTMLElement>('[data-task-key]')?.dataset.taskKey ?? '';
      const nextKey = adjacentTaskKey(list, activeKey, key === 'j' ? 1 : -1);
      if (!nextKey) return;
      const button = document.querySelector<HTMLElement>(
        `[data-task-key="${CSS.escape(nextKey)}"] .task-open-button:not([disabled])`,
      );
      if (!button) return;
      event.preventDefault();
      button.focus();
      button.scrollIntoView({ block: 'nearest' });
    }
    document.addEventListener('keydown', handle);
    return () => document.removeEventListener('keydown', handle);
  }, [enabled]);
}
