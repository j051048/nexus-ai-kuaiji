import { useCallback, useEffect, useRef } from 'react';
import {
  useBlocker,
  useLocation,
  useNavigate,
  useNavigationType,
  type BlockerFunction,
} from 'react-router-dom';
import type { WorkspaceHistoryVisit } from './workspace-progress';
import {
  emptyWorkspaceRoute,
  readWorkspaceRoute,
  workspaceRouteKey,
  workspaceRouteUrl,
  type WorkspaceRoute,
} from './workspace-route';

// BrowserRouter commits history before React's transition updates useLocation.
// A late book response in the old render must not replace the user's new entry.
function isCurrentEntry(key: string) {
  return (window.history.state?.key ?? 'default') === key;
}

export function useWorkspaceRoute({
  scope,
  value,
  metadata,
  onRestore,
  onRecordEntry,
  locked,
  canDiscard,
  allowNavigation,
}: {
  scope?: string;
  value: WorkspaceRoute;
  metadata?: { companyId?: string; period?: string };
  onRestore: (route: WorkspaceRoute, visit: WorkspaceHistoryVisit) => void;
  onRecordEntry: (route: WorkspaceRoute, key: string) => void;
  locked: boolean;
  canDiscard: boolean;
  /** Permit state-only route updates that stay inside the current shell. */
  allowNavigation?: (
    currentLocation: { pathname: string; search: string },
    nextLocation: { pathname: string; search: string },
  ) => boolean;
}) {
  const location = useLocation(),
    navigate = useNavigate(),
    navigationType = useNavigationType();
  const restore = useRef(onRestore);
  restore.current = onRestore;
  const record = useRef(onRecordEntry);
  record.current = onRecordEntry;
  const activeScope = useRef<string>();
  const firstScope = useRef(true);
  const lastLocation = useRef('');
  const ownNavigation = useRef('');
  const bypassBlock = useRef(false);
  const restoring = useRef<string | null>(null);
  const latestLocked = useRef(locked);
  latestLocked.current = locked;
  const latestAllowNavigation = useRef(allowNavigation);
  latestAllowNavigation.current = allowNavigation;
  // React Router registers this predicate in a passive effect. Keep that
  // registered function stable and read the current render's lock immediately.
  const shouldBlock = useCallback<BlockerFunction>(
    ({ currentLocation, nextLocation }) =>
      !bypassBlock.current &&
      latestLocked.current &&
      !latestAllowNavigation.current?.(currentLocation, nextLocation) &&
      (currentLocation.key !== nextLocation.key ||
        currentLocation.pathname + currentLocation.search !==
          nextLocation.pathname + nextLocation.search),
    [],
  );
  const blocker = useBlocker(shouldBlock);
  const key = workspaceRouteKey(value);

  useEffect(() => {
    if (!scope || !isCurrentEntry(location.key)) return;
    if (activeScope.current !== scope) {
      activeScope.current = scope;
      const target = firstScope.current
        ? readWorkspaceRoute(location.pathname, location.search)
        : { ...emptyWorkspaceRoute };
      firstScope.current = false;
      restoring.current = workspaceRouteKey(target);
      lastLocation.current = location.key;
      ownNavigation.current = '';
      restore.current(target, { key: location.key, action: 'POP' });
      return;
    }
    if (lastLocation.current === location.key) return;
    lastLocation.current = location.key;
    const path = location.pathname + location.search;
    const target = readWorkspaceRoute(location.pathname, location.search);
    if (navigationType !== 'POP' && ownNavigation.current === path) {
      ownNavigation.current = '';
      record.current(target, location.key);
      return;
    }
    ownNavigation.current = '';
    restoring.current = workspaceRouteKey(target);
    restore.current(target, { key: location.key, action: navigationType });
  }, [scope, location.key, location.pathname, location.search, navigationType]);

  useEffect(() => {
    if (!scope || activeScope.current !== scope || !isCurrentEntry(location.key)) return;
    if (restoring.current !== null) {
      if (restoring.current !== key) return;
      restoring.current = null;
    }
    const path = workspaceRouteUrl(value, metadata, location.search);
    if (path === location.pathname + location.search) return;
    // State can settle over several renders before React Router exposes the
    // first navigation. Do not enqueue the same destination more than once.
    if (ownNavigation.current === path) return;
    const previous = readWorkspaceRoute(location.pathname, location.search);
    // Enrich authenticated metadata or update search without filling history.
    const replace =
      location.pathname === '/' ||
      workspaceRouteKey(previous) === key ||
      (previous.view === value.view &&
        previous.bookId === value.bookId &&
        previous.draftId === value.draftId &&
        previous.reviewDraftId === value.reviewDraftId);
    ownNavigation.current = path;
    bypassBlock.current = true;
    void navigate(path, { replace });
    bypassBlock.current = false;
  }, [
    scope,
    key,
    metadata?.companyId,
    metadata?.period,
    location.key,
    location.pathname,
    location.search,
    value,
    navigate,
  ]);

  useEffect(() => {
    const unload = (event: BeforeUnloadEvent) => {
      if (!latestLocked.current) return;
      event.preventDefault();
      event.returnValue = '';
    };
    window.addEventListener('beforeunload', unload);
    return () => window.removeEventListener('beforeunload', unload);
  }, []);
  return {
    blocked: blocker.state === 'blocked',
    canDiscard,
    cancel: () => {
      if (blocker.state === 'blocked') blocker.reset();
    },
    proceed: () => {
      if (canDiscard && blocker.state === 'blocked') {
        blocker.proceed();
      }
    },
  };
}
