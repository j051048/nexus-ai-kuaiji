import { returnKey } from './desk-continuity';
import { useEffect, useState, useRef } from 'react';
import { api, errorMessage } from './api';
import type { Session } from './types';
import type { WorkspaceTasks, WorkspaceBucket, WorkspaceTask } from './workspace-types';
import type { WorkPerspectiveId } from './work-perspectives';
import type { DocumentTodoListResponse } from './documents-types';

export type DeskTask = WorkspaceTask | (Omit<WorkspaceTask, 'kind'> & { kind: 'inspection' });
type DeskTasks = Omit<WorkspaceTasks, 'tasks'> & { tasks: DeskTask[]; review_count?: number };
type Queue = WorkspaceBucket | 'documents';
type Position = {
  category?: string;
  queue: Queue;
  offset: number;
  query: string;
  key: string;
  following?: string[];
  index?: number;
  y: number;
};
const pageSize = 8;
const empty: Position = { queue: 'action', offset: 0, query: '', key: '', y: 0 };
const positions = new Map<string, Position>();
export function useDeskQueue(
  session: Session,
  role: WorkPerspectiveId | null,
  company: string,
  period: string,
  revision: number,
  ready: boolean,
  book?: string,
) {
  const scope = JSON.stringify([session.scope_key, role, company, period, book]);
  const [position, setPosition] = useState(() => positions.get(scope) ?? empty);
  const [search, setSearch] = useState(position.query);
  const [tick, setTick] = useState(0);
  const [snapshot, setSnapshot] = useState<{
    tasks: DeskTasks;
    docs?: DocumentTodoListResponse;
  }>();
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const restore = useRef(position.key ? position : null);
  const { queue, offset, query } = position;
  const docsEnabled = role && !['management', 'archive'].includes(role);
  const docTab = queue === 'documents';
  const visibleDocs = docTab || (queue === 'action' && !offset);
  const refresh = () => setTick((t) => t + 1);
  function change(next: Partial<Position>) {
    setSnapshot(undefined);
    setLoading(true);
    setError('');
    setPosition((p) => ({ ...p, category: '', key: '', offset: 0, ...next }));
    refresh();
  }
  function remember(key: string) {
    positions.clear();
    const keys = Array.from(
      document.querySelectorAll<HTMLButtonElement>('.role-workbench [data-desk-key]:enabled'),
      (b) => b.dataset.deskKey!,
    );
    const index = Math.max(keys.indexOf(key), 0);
    positions.set(scope, {
      ...position,
      key,
      following: keys.slice(index + 1),
      index,
      y: window.scrollY,
    });
  }
  useEffect(() => {
    if (!ready) return;
    const controller = new AbortController();
    const options = { signal: controller.signal, force: true };
    setLoading(true);
    setError('');
    setSnapshot(undefined);
    const params = new URLSearchParams({
      limit: String(pageSize),
      offset: String(docTab ? 0 : offset),
    });
    if (role) params.set('perspective', role);
    if (company) params.set('company_id', company);
    if (period) params.set('period', period);
    if (book) params.set('book_id', book);
    if (query) params.set('q', query);
    const docsParams = new URLSearchParams(params);
    docsParams.set('offset', String(docTab ? offset : 0));
    if (!docTab) docsParams.set('limit', '2');
    params.set('bucket', docTab ? 'action' : queue);
    params.set('sort', 'priority');
    Promise.all([
      api<DeskTasks>('/workspace/tasks?' + params, session, options),
      docsEnabled
        ? api<DocumentTodoListResponse>('/documents/todos?' + docsParams, session, options)
        : Promise.resolve(undefined),
    ])
      .then(([tasks, docs]) => {
        if (controller.signal.aborted) return;
        const total = docTab ? (docs?.total ?? 0) : tasks.pagination.total;
        if (offset && offset >= total) {
          setPosition((p) => ({
            ...p,
            offset: Math.max(0, Math.floor((total - 1) / pageSize) * pageSize),
          }));
          return;
        }
        setSnapshot({ tasks, docs });
        setLoading(false);
      })
      .catch((cause) => {
        if (!controller.signal.aborted) {
          restore.current = null;
          positions.delete(scope);
          setError(errorMessage(cause));
          setLoading(false);
        }
      });
    return () => controller.abort();
  }, [
    session,
    role,
    company,
    period,
    book,
    revision,
    ready,
    offset,
    query,
    queue,
    docTab,
    docsEnabled,
    scope,
    tick,
  ]);
  useEffect(() => {
    if (!snapshot || !restore.current) return;
    const pending = restore.current;
    const frame = requestAnimationFrame(() => {
      const actions = Array.from(
        document.querySelectorAll<HTMLButtonElement>('.role-workbench [data-desk-key]:enabled'),
      );
      const next = returnKey(
        actions.map((b) => b.dataset.deskKey!),
        pending.key,
        pending.following ?? [],
        pending.index ?? 0,
      );
      const target =
        pending.key === 'exception-pool'
          ? document.querySelector<HTMLButtonElement>(
              '.role-workbench [data-pool-link="exception-pool"]',
            )
          : actions.find((b) => b.dataset.deskKey === next);
      (
        target ??
        actions[0] ??
        document.querySelector<HTMLButtonElement>('.role-workbench .desk-primary')
      )?.focus({ preventScroll: !!target && pending.key === next });
      if (target && next === pending.key) {
        window.scrollTo(0, pending.y);
        target.scrollIntoView({ block: 'nearest' });
      }
      restore.current = null;
      positions.delete(scope);
    });
    return () => cancelAnimationFrame(frame);
  }, [snapshot, scope]);
  const total = docTab ? snapshot?.docs?.total : snapshot?.tasks.pagination.total;
  return {
    category: position.category ?? '',
    filterCategory: (category: string) => setPosition((p) => ({ ...p, category })),
    queue,
    offset,
    total,
    search,
    setSearch,
    change,
    refresh,
    remember,
    loading,
    error,
    docsEnabled,
    pageSize,
    docsCount: snapshot?.docs?.total,
    docs: visibleDocs ? (snapshot?.docs?.items ?? []) : [],
    tasks: docTab ? [] : (snapshot?.tasks.tasks ?? []),
    counts: snapshot?.tasks.counts,
    reviewCount: snapshot?.tasks.review_count,
    due: snapshot?.tasks.queue_lanes?.due_soon_total,
  };
}
