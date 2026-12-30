import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useWorkspaceRoute } from './useWorkspaceRoute';
import { readWorkspaceRoute } from './workspace-route';

// Browser history commits a navigation before React Router exposes the new
// location to the app. Deliver one last old-page render inside that window.
const router = vi.hoisted(() => ({
  location: { key: 'first', pathname: '', search: '' },
  action: 'POP' as 'POP' | 'PUSH' | 'REPLACE',
  navigate: vi.fn(),
  refs: [] as { current: unknown }[],
  cursor: 0,
}));
vi.mock('react', () => ({
  useEffect: (run: () => void) => run(),
  useRef: (initial: unknown) => (router.refs[router.cursor++] ??= { current: initial }),
  useCallback: (fn: unknown) => fn,
}));
vi.mock('react-router-dom', () => ({
  useLocation: () => router.location,
  useNavigationType: () => router.action,
  useNavigate: () => router.navigate,
  useBlocker: () => ({ state: 'unblocked' }),
}));

function RouteProbe(metadata?: { companyId: string; period: string }) {
  router.cursor = 0;
  const onRestore = vi.fn();
  useWorkspaceRoute({
    scope: 'test-firm',
    value: readWorkspaceRoute(router.location.pathname, router.location.search),
    metadata,
    onRestore,
    onRecordEntry: vi.fn(),
    locked: false,
    canDiscard: false,
  });
  return onRestore;
}

const book = { companyId: 'test-company', period: '2026-10' };
describe('workspace navigation while the prior book finishes loading', () => {
  beforeEach(() => {
    router.refs = [];
    router.navigate.mockClear();
    router.action = 'POP';
    vi.stubGlobal('window', { addEventListener: vi.fn(), removeEventListener: vi.fn() });
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });
  it.each([
    ['accounting', 'insights'],
    ['closing', 'inbox'],
  ])('does not overwrite the user navigation from %s to %s', (from, to) => {
    const initial = { key: 'first', pathname: '/workspace/' + from, search: '?book=b' };
    const destination = { key: 'next', pathname: '/workspace/' + to, search: '' };
    router.location = initial;
    Object.assign(window, { location: initial, history: { state: { key: initial.key } } });
    RouteProbe();
    Object.assign(window, { location: destination, history: { state: { key: destination.key } } });
    RouteProbe(book);
    expect(router.navigate).not.toHaveBeenCalled();
    router.action = 'PUSH';
    router.location = destination;
    expect(RouteProbe()).toHaveBeenCalledWith(expect.objectContaining({ view: to, bookId: '' }), {
      key: 'next',
      action: 'PUSH',
    });
  });
  it('still fills in company and period for a settled book', () => {
    router.location = { key: 'default', pathname: '/workspace/accounting', search: '?book=b' };
    Object.assign(window, { location: router.location, history: { state: { idx: 0 } } });
    RouteProbe();
    RouteProbe(book);
    expect(router.navigate).toHaveBeenCalledWith(
      '/workspace/accounting?book=b&company=test-company&period=2026-10',
      { replace: true },
    );
  });
});
