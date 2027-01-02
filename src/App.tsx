import { Suspense, lazy, useCallback, useEffect, useRef, useState } from 'react';
import { ImportBooks, useBookChoices } from './useBookChoices';
import { useLocation, useNavigate } from 'react-router-dom';
import {
  assistantCompanyTarget,
  assistantDeliveryTarget,
  type AssistantDeliveryTarget,
} from './assistant-delivery-target';
import {
  ArrowUpRight,
  CheckCircle2,
  ChevronRight,
  CircleHelp,
  ClipboardCheck,
  FileCheck2,
  LayoutDashboard,
  Search,
  ShieldCheck,
  Sparkles,
  TriangleAlert,
  LogOut,
  X,
} from 'lucide-react';
import { api, errorMessage } from './api';
const AuthScreen = lazy(() =>
  import('./AuthScreen').then((module) => ({ default: module.AuthScreen })),
);
const NoAuthorization = lazy(() =>
  import('./AuthScreen').then((module) => ({ default: module.NoAuthorization })),
);
import { useAccountingAuth } from './useAccountingAuth';
import type { FinanceItem } from './finance-items';
import type { AgentNavigationView } from './AgentNavigation';
import { navigationCurrent } from './workspace-navigation';
import { projectNavigationCapabilities } from './navigation-capabilities';
import {
  activePerspectiveFor,
  allowedPerspectives,
  defaultWorkPerspective,
  isWorkPerspectiveId,
  perspectiveById,
  perspectiveNav,
  type WorkPerspectiveId,
} from './work-perspectives';
import type { AgentRoute } from './agent-workspace-types';
import type {
  AssistantInitialContext,
  AssistantEvidence,
  AssistantActionReceipt,
} from './assistant-types';
import { clearReviewSession } from './review-session';
import { taskDestination } from './workspace-types';
import { taskScope } from './task-scope';
const WorkspaceRouteContent = lazy(() =>
  import('./WorkspaceRouteContent').then((module) => ({ default: module.WorkspaceRouteContent })),
);
const ClientPortalShell = lazy(() =>
  import('./ClientPortalShell').then((module) => ({ default: module.ClientPortalShell })),
);
const AssistantDrawer = lazy(() =>
  import('./AssistantDrawer').then((module) => ({ default: module.AssistantDrawer })),
);
const AgentNavigation = lazy(() =>
  import('./AgentNavigation').then((module) => ({ default: module.AgentNavigation })),
);
const ActivityTimer = lazy(() =>
  import('./ActivityTimer').then((module) => ({ default: module.ActivityTimer })),
);
const AccountIdentity = lazy(() =>
  import('./AccountIdentity').then((module) => ({ default: module.AccountIdentity })),
);
const AccountingHelp = lazy(() => import('./AccountingHelp'));
const IdentityRole = lazy(() =>
  import('./AccountIdentity').then((m) => ({ default: m.IdentityRole })),
);
const WorkspaceContextBar = lazy(() =>
  import('./WorkspaceContextBar').then((module) => ({ default: module.WorkspaceContextBar })),
);
import {
  fscRoleProfile,
  readAssistantDocked,
  readManualMode,
  writeAssistantDocked,
  writeManualMode,
} from './fsc-shell';
import { workspaceExperience } from './workspace-experience';
import {
  presentationRole,
  primaryNav,
  roleHome,
  selectBriefing,
  workSurface,
} from './workspace-presentation';
import type { WorkspaceProfile, WorkspaceTask } from './workspace-types';
import type { BusinessTemplate } from './business-types';
import type { OperationsCompany } from './operations-types';
import type { Book, BookDetail, Draft, Session, Workbench } from './types';

import { EmptyState, Modal, Spinner } from './AppPrimitives';
import type { AssistantDrawerMode } from './AssistantDrawer';
import type { ClientPortalTab } from './ClientPortalShell';
import { useBookWorkspace, type BookFilter, type BookNotice } from './useBookWorkspace';
import { WorkspaceMfaPrompt } from './WorkspaceMfaPrompt';
import { useWorkspaceRoute } from './useWorkspaceRoute';
import { useWorkspaceProgress } from './useWorkspaceProgress';
import { RouteLeaveDialog } from './RouteLeaveDialog';
import {
  readWorkspaceRoute,
  workspaceUsesBook,
  workspaceRouteUrl,
  type WorkspaceRoute,
  type WorkspaceView,
} from './workspace-route';
import type { MonthlyDestination } from './monthly-workbench-types';
import type { DocumentsJumpTarget } from './documents-types';
import type { ServiceJourneyTarget } from './service-journey';
import { workspaceViewLabels } from './workspace-labels';
import {
  AgentCommandPalette,
  AccessManagement,
  NewBookModal,
  ClientAccessTools,
  AccountActivation,
  AccountRecovery,
  AccountingContextAssistant,
  AdminMfaGate,
  AdminWorkspace,
  ChineseImportWizard,
  GlobalAccountingAssistant,
  InlineReviewDrawer,
  ProposalTaskDialog,
} from './workspace-modules';

type Filter = BookFilter;
type ModalName = 'book' | 'import' | 'help' | 'access' | null;
type Notice = BookNotice;

// Let the router restore a task link before starting any book-specific reads.
function initialWorkspaceView(path: { pathname: string; search: string }): WorkspaceView {
  const { view } = readWorkspaceRoute(path.pathname, path.search);
  return ['home', 'workbench', 'review', 'cases'].includes(view) ? view : 'accounting';
}

export default function App() {
  const location = useLocation();
  const assistantNavigationLocation = useRef(location.key);
  const assistantNavigationRequest = useRef(0);
  assistantNavigationLocation.current = location.key;
  const routerNavigate = useNavigate();
  const adminMode = /^\/admin(?:\/|$)/.test(location.pathname);
  const activationMode = location.pathname === '/account-activation';
  const recoveryMode = location.pathname === '/account-recovery';
  const [adminBusy, setAdminBusy] = useState(false);
  const [routeView, setRouteView] = useState<WorkspaceView>(() => initialWorkspaceView(location));
  const [commandOpen, setCommandOpen] = useState(false);
  const [globalAssistant, setGlobalAssistant] = useState<AssistantInitialContext | null>(null);
  const [assistantMode, setAssistantMode] = useState<AssistantDrawerMode>('global');
  const [manualMode, setManualMode] = useState<boolean>(() => readManualMode());
  const [assistantDocked, setAssistantDocked] = useState<boolean>(() => readAssistantDocked());
  const [assistantTarget, setAssistantTarget] = useState<{
    bookId: string;
    draftId: string;
    version: number;
  } | null>(null);
  const [storedProfile, setProfile] = useState<WorkspaceProfile | null>(null);
  const [profileError, setProfileError] = useState('');
  const [workspaceRevision, setWorkspaceRevision] = useState(0);
  const [workCompany, setWorkCompany] = useState('');
  const [workPeriod, setWorkPeriod] = useState('');
  const [workBook, setWorkBook] = useState('');
  const [financeRequest, requestFinance] = useState<FinanceItem>();
  const [briefingPicker, setBriefingPicker] = useState(false);
  const [monthlyDirty, setMonthlyDirty] = useState(false);
  const [acceptedDiscardEpoch, setAcceptedDiscardEpoch] = useState(0);
  const changeMonthlyDirty = useCallback((value: boolean) => setMonthlyDirty(value), []);
  const [intakeTarget, setIntakeTarget] = useState('');
  const [intakeTemplate, setIntakeTemplate] = useState<BusinessTemplate | undefined>();
  const [newIntake, setNewIntake] = useState(false);
  const [initialCaseId, setInitialCaseId] = useState('');
  const [materialTarget, setMaterialTarget] = useState('');
  const [deliveryTarget, setDeliveryTarget] = useState('');
  const [feeVarianceTarget, setFeeVarianceTarget] = useState('');
  const [writeoffTarget, setWriteoffTarget] = useState('');
  const [integrationFocus, setIntegrationFocus] = useState('');
  const [proposalTarget, setProposalTarget] = useState('');
  const inlineContext = useRef<{
    scope: string;
    queue: { book_id: string; draft_id: string }[];
    onChanged: (bookId: string, draft: Draft) => void;
    onClose: () => void;
  } | null>(null);
  const taskReturn = useRef<{
    scrollY: number;
    companyId: string;
    period: string;
    restoreQueue?: () => void;
  } | null>(null);
  const [inlineTarget, setInlineTarget] = useState<{ bookId: string; draftId: string } | null>(
    null,
  );
  const [caseTarget, setCaseTarget] = useState<
    { eventId?: string; bookId?: string; draftId?: string; title?: string } | undefined
  >();
  const [operationsCompanies, setOperationsCompanies] = useState<OperationsCompany[]>([]);
  const [operationsTarget, setOperationsTarget] = useState('');
  const [operationsAlert, setOperationsAlert] = useState('');
  const [taskVersion, setTaskVersion] = useState('');
  const [queueTarget, setQueueTarget] = useState('');
  const [queueJobTarget, setQueueJobTarget] = useState('');
  const [documentsTarget, setDocumentsTarget] = useState<DocumentsJumpTarget | undefined>();
  const [businessTarget, setBusinessTarget] = useState('');
  const [migrationTarget, setMigrationTarget] = useState('');
  const [businessBusy, setBusinessBusy] = useState(false);
  const changeBusinessBusy = useCallback((value: boolean) => setBusinessBusy(value), []);
  const [modal, setModal] = useState<ModalName>(null);
  const [notice, setNotice] = useState<Notice>(null);
  const bookResetRef = useRef<() => void>(() => undefined);
  const hadWorkspaceIdentity = useRef(false);
  const loginLocation = useRef(location);
  loginLocation.current = location;

  const clearWorkspace = useCallback(() => {
    setBriefingPicker(false);
    setCommandOpen(false);
    setAssistantTarget(null);
    setGlobalAssistant(null);
    inlineContext.current = null;
    clearReviewSession();
    setRouteView(
      hadWorkspaceIdentity.current ? 'home' : initialWorkspaceView(loginLocation.current),
    );
    setMigrationTarget('');
    setOperationsTarget('');
    setOperationsAlert('');
    setTaskVersion('');
    setProfile(null);
    setProfileError('');
    setIntakeTarget('');
    setIntakeTemplate(undefined);
    setNewIntake(false);
    setInitialCaseId('');
    setMaterialTarget('');
    setDeliveryTarget('');
    setFeeVarianceTarget('');
    setWriteoffTarget('');
    setIntegrationFocus('');
    setProposalTarget('');
    setInlineTarget(null);
    setWorkspaceRevision(0);
    setWorkCompany('');
    setWorkPeriod('');
    setWorkBook('');
    requestFinance(undefined);
    setMonthlyDirty(false);
    bookResetRef.current();
    setQueueTarget('');
    setQueueJobTarget('');
    setDocumentsTarget(undefined);
    setOperationsCompanies([]);
    setBusinessTarget('');
    setBusinessBusy(false);
    setCaseTarget(undefined);
    setNotice(null);
    setModal(null);
  }, []);
  const loginRoute = readWorkspaceRoute(location.pathname, location.search);
  const auth = useAccountingAuth(
    clearWorkspace,
    routeView === 'home' &&
      loginRoute.view === 'home' &&
      !loginRoute.companyId &&
      !adminMode &&
      !activationMode &&
      !recoveryMode,
  );
  const { me } = auth;
  // Keep one authenticated identity while unmounting all accounting selections
  // and suppressing workspace fetches in the separate administration surface.
  const session = adminMode || activationMode || recoveryMode ? null : auth.session;
  const progress = useWorkspaceProgress(session?.scope_key);
  if (session) hadWorkspaceIdentity.current = true;
  const homeBootstrap =
    session && auth.homeBootstrap?.scope_key === session.scope_key ? auth.homeBootstrap : null;
  const profile = storedProfile ?? homeBootstrap?.profile ?? null;
  const [workPerspective, setWorkPerspective] = useState<WorkPerspectiveId | null>(null);
  // scope_key 只在单次页面加载内有效（每次初始化随机生成），刷新后要继续保留岗位视角，
  // 必须用稳定的「环境+事务所+用户」作为本地存储键。
  const perspectiveStorageKey = useCallback((current: Session) => {
    const who = current.user_id || current.user_name || current.scope_key;
    return `nexus:work-perspective:${current.mode}:${current.firm_id ?? 'nofirm'}:${who}`;
  }, []);
  useEffect(() => {
    if (!session || !profile) {
      setWorkPerspective(null);
      return;
    }
    const role = presentationRole(profile);
    const fallback = defaultWorkPerspective(role);
    let stored: string | null = null;
    try {
      stored = window.localStorage.getItem(perspectiveStorageKey(session));
    } catch {
      stored = null;
    }
    setWorkPerspective(isWorkPerspectiveId(stored) ? stored : fallback);
  }, [
    session?.scope_key,
    session?.firm_id,
    session?.user_id,
    profile?.role,
    profile?.display_role,
  ]);
  const changeWorkPerspective = useCallback(
    (id: WorkPerspectiveId) => {
      setWorkPerspective(id);
      if (!session) return;
      try {
        window.localStorage.setItem(perspectiveStorageKey(session), id);
      } catch {
        /* storage may be unavailable in private browsing; perspective still applies */
      }
    },
    [session, perspectiveStorageKey],
  );
  const defaultLandingFor = useRef('');
  const entryPath = useRef(location.pathname);
  // 代账包干制：模型费用与运行监控是事务所内部的生产资料，客户企业侧不展示；
  // can_operations 仅保留给接口兼容，导航与工作区渲染都以事务所管理层能力位为准。
  const canFirmOperations = profile?.can_firm_operations ?? !!me?.permissions.manage_firm;
  const bootstrapProfile = useRef<{
    scope_key: string;
    profile: WorkspaceProfile | null;
  } | null>(null);
  // The child consumes task data in its mount effect. Preserve this scope's
  // profile until the parent has applied it, including React's effect replay.
  if (homeBootstrap)
    bootstrapProfile.current = {
      scope_key: homeBootstrap.scope_key,
      profile: homeBootstrap.profile,
    };
  if (bootstrapProfile.current?.scope_key !== session?.scope_key) bootstrapProfile.current = null;
  const restoredRouteScope = useRef('');
  useEffect(() => {
    if (adminMode || activationMode || recoveryMode) {
      clearWorkspace();
      if (auth.session) auth.consumeHomeBootstrap(auth.session.scope_key);
    }
  }, [
    adminMode,
    activationMode,
    recoveryMode,
    clearWorkspace,
    auth.session,
    auth.consumeHomeBootstrap,
  ]);
  useEffect(() => {
    if (routeView !== 'home' && homeBootstrap) auth.consumeHomeBootstrap(homeBootstrap.scope_key);
  }, [routeView, homeBootstrap, auth.consumeHomeBootstrap]);
  const routeUsesBook = workspaceUsesBook(routeView);

  const sessionScope = useRef<string | null>(null);
  sessionScope.current = session?.scope_key ?? null;
  const bookWorkspace = useBookWorkspace({
    session,
    sessionScope,
    routeView,
    routeUsesBook,
    businessBusy,
    setRouteView,
    setNotice,
  });
  const clearProtectedBookData = bookWorkspace.clearProtectedData;
  useEffect(() => {
    const onForbidden = (event: Event) => {
      if (!session || (event as CustomEvent<string>).detail !== session.scope_key) return;
      // Resource denial is not logout. Clear cached evidence while keeping the page/selection.
      clearProtectedBookData();
      bootstrapProfile.current = null;
      auth.consumeHomeBootstrap(session.scope_key);
      // Keep only the client's presentation identity. Revoked capabilities and
      // cached company/report names must disappear without switching to the
      // accountant shell or repeating the denied request.
      setProfile((current) =>
        current && !current.can_accounting
          ? {
              role: current.role,
              display_role: current.display_role,
              can_submit: false,
              can_approve: false,
              can_finance: false,
              can_review: false,
              can_accounting: false,
              can_manage: false,
              can_operations: false,
              can_firm_operations: false,
              companies: [],
              briefings: [],
              book_count: 0,
            }
          : null,
      );
      setProfileError('权限不足或授权已变更，请确认权限后刷新。');
      setOperationsCompanies([]);
      setCommandOpen(false);
      setBriefingPicker(false);
      setAssistantTarget(null);
      setGlobalAssistant(null);
      inlineContext.current = null;
      clearReviewSession();
      setInlineTarget(null);
      setProposalTarget('');
      setModal(null);
    };
    window.addEventListener('accounting:forbidden', onForbidden);
    return () => window.removeEventListener('accounting:forbidden', onForbidden);
  }, [session, clearProtectedBookData, auth.consumeHomeBootstrap]);
  const {
    acceptMutatedDraft,
    activeDraft,
    approveDraft,
    approvedDraftIds,
    bookError,
    bookId,
    bookLoading,
    bookOffset,
    bootError,
    bootLoading,
    busy,
    changeIntelligenceBusy,
    changeReviewDirty,
    chooseBook,
    detail,
    draftError,
    draftId,
    draftLoading,
    draftOffset,
    drafts,
    exportDrafts,
    exportHistory,
    filter,
    filteredBooks,
    focusBookRef,
    generateSuggestions,
    historyError,
    historyLoading,
    initialize,
    intelligenceBusy,
    listTab,
    openDraftInBook,
    operationBusy,
    pendingReview,
    refresh,
    reset: resetBookWorkspace,
    reviewDirty,
    reviewNavigationLoading,
    runAction,
    saveDraft,
    search,
    selectedIds,
    setBookId,
    setBookError,
    setBookOffset,
    setDetail,
    setDraftId,
    setDraftOffset,
    setFilter,
    setListTab,
    setSearch,
    setSelectedIds,
    setSourceOffset,
    setReviewDirty,
    setWorkbench,
    sourceOffset,
    stats,
    workbench,
  } = bookWorkspace;
  const storedDetail = detail;
  bookResetRef.current = resetBookWorkspace;
  useEffect(() => {
    setNotice(null);
  }, [routeView, bookId]);
  useEffect(() => {
    const handle = (event: KeyboardEvent) => {
      if (!(event.ctrlKey || event.metaKey) || event.key.toLowerCase() !== 'k' || !session?.firm_id)
        return;
      if (busy || businessBusy || reviewDirty || inlineTarget || proposalTarget || modal) return;
      event.preventDefault();
      setCommandOpen(true);
    };
    window.addEventListener('keydown', handle);
    return () => window.removeEventListener('keydown', handle);
  }, [session?.scope_key, busy, businessBusy, reviewDirty, inlineTarget, proposalTarget, modal]);
  useEffect(() => {
    if (!modal && !commandOpen) return;
    setGlobalAssistant(null);
    setAssistantTarget(null);
  }, [modal, commandOpen]);
  const profileEpoch = useRef(0);
  const loadProfile = useCallback(
    async (signal?: AbortSignal, useBootstrap = false) => {
      if (!session?.firm_id) return;
      const epoch = ++profileEpoch.current,
        scope = session.scope_key;
      if (useBootstrap && bootstrapProfile.current?.scope_key === scope) {
        setProfile(bootstrapProfile.current.profile);
        setProfileError('');
        return;
      }
      try {
        const value = await api<WorkspaceProfile>('/workspace/profile', session, { signal });
        if (!signal?.aborted && sessionScope.current === scope && epoch === profileEpoch.current) {
          setProfile(value);
          setProfileError('');
        }
      } catch (error) {
        if (!signal?.aborted && sessionScope.current === scope && epoch === profileEpoch.current) {
          setProfile(null);
          setProfileError(errorMessage(error));
        }
      }
    },
    [session],
  );
  useEffect(() => {
    const controller = new AbortController();
    void loadProfile(controller.signal, true);
    return () => {
      controller.abort();
      profileEpoch.current++;
    };
  }, [loadProfile]);

  useEffect(() => {
    setOperationsCompanies([]);
    // A current capability bit controls navigation. Load the company list only
    // in its own workspace, so it cannot compete with the home inbox for DB slots.
    if (
      !canFirmOperations ||
      routeView !== 'operations' ||
      !session?.firm_id ||
      sessionScope.current !== session.scope_key
    )
      return;
    const controller = new AbortController();
    void api<{ companies: OperationsCompany[] }>('/operations/companies', session, {
      signal: controller.signal,
    })
      .then((value) => {
        if (!controller.signal.aborted) setOperationsCompanies(value.companies);
      })
      .catch(() => {
        if (!controller.signal.aborted) setOperationsCompanies([]);
      });
    return () => controller.abort();
  }, [session, routeView, canFirmOperations]);

  useEffect(() => {
    if (!notice || notice.kind === 'error') return;
    const timeout = window.setTimeout(() => setNotice(null), 6500);
    return () => window.clearTimeout(timeout);
  }, [notice]);

  const navItems: { id: Filter; label: string; icon: typeof LayoutDashboard; count?: number }[] = [
    { id: 'all', label: '会计工作台', icon: LayoutDashboard },
    { id: 'pending', label: '待审核凭证', icon: ClipboardCheck, count: stats?.pending_count },
    { id: 'exception', label: '异常处理', icon: TriangleAlert, count: stats?.exception_count },
    { id: 'approved', label: '审核与导出', icon: FileCheck2, count: stats?.approved_count },
  ];

  const [drawerDirty, setDrawerDirty] = useState(false);
  useEffect(() => {
    const changed = (event: Event) => setDrawerDirty(!!(event as CustomEvent<boolean>).detail);
    window.addEventListener('accounting:review-dirty', changed);
    return () => window.removeEventListener('accounting:review-dirty', changed);
  }, []);
  const workspaceRoute: WorkspaceRoute = {
    view: routeView,
    documentId: routeView === 'documents' ? documentsTarget?.documentId : '',
    documentVersion: routeView === 'documents' ? documentsTarget?.version : '',
    ledgerTab: routeView === 'documents' ? documentsTarget?.section : '',
    bookId: routeUsesBook ? bookId : workBook,
    companyId: workCompany,
    period: workPeriod,
    draftId: routeView === 'accounting' ? draftId : '',
    filter,
    listTab,
    search,
    eventId: businessTarget,
    intakeId: intakeTarget,
    caseId: initialCaseId,
    batchId: queueTarget,
    jobId: queueJobTarget,
    migrationId: migrationTarget,
    deliveryId: deliveryTarget,
    writeoffId: writeoffTarget,
    proposalId: proposalTarget,
    reviewBookId: inlineTarget?.bookId ?? '',
    reviewDraftId: inlineTarget?.draftId ?? '',
    materialId: routeView === 'materials' ? materialTarget : '',
    alertId: routeView === 'operations' ? operationsAlert : '',
    taskVersion,
  };
  const routeGuard = useWorkspaceRoute({
    scope: session?.firm_id ? session.scope_key : undefined,
    value: workspaceRoute,
    metadata:
      routeUsesBook && storedDetail?.book.id === bookId
        ? { companyId: storedDetail.book.company_id, period: storedDetail.book.period }
        : undefined,
    locked:
      adminBusy ||
      !!busy ||
      businessBusy ||
      reviewDirty ||
      drawerDirty ||
      monthlyDirty ||
      modal === 'import',
    // Admin pages keep their filters and detail selection in the URL. Those
    // in-shell updates must not be mistaken for leaving an unfinished operation;
    // navigating away from /admin while adminBusy is still guarded.
    allowNavigation: adminMode
      ? (current, next) =>
          /^\/admin(?:\/|$)/.test(current.pathname) && /^\/admin(?:\/|$)/.test(next.pathname)
      : undefined,
    canDiscard:
      (reviewDirty || drawerDirty || monthlyDirty) &&
      !operationBusy &&
      !intelligenceBusy &&
      !reviewNavigationLoading,
    onRecordEntry: progress.rememberEntry,
    onRestore: (route, visit) => {
      progress.arrived(route, visit);
      // Accepted navigation must discard the editor, including same-URL history entries.
      // Staying on the page never reaches this callback and keeps unsaved input intact.
      if (reviewDirty || drawerDirty || monthlyDirty) setAcceptedDiscardEpoch((epoch) => epoch + 1);
      const initialHome =
        restoredRouteScope.current !== session?.scope_key &&
        bootstrapProfile.current?.scope_key === session?.scope_key &&
        !route.companyId;
      restoredRouteScope.current = session?.scope_key ?? '';
      setRouteView(route.view);
      if (!route.reviewDraftId || route.view !== 'review') {
        inlineContext.current?.onClose();
        inlineContext.current = null;
      }
      setGlobalAssistant(null);
      setAssistantTarget(null);
      setCommandOpen(false);
      setModal(null);
      setReviewDirty(false);
      setDrawerDirty(false);
      setMonthlyDirty(false);
      setWorkCompany(route.companyId);
      setWorkPeriod(route.period);
      // Keep an explicitly selected book across workspace views. Insights,
      // archive and other company-level pages still show which book context
      // the user came from, and book-only shortcuts no longer become dead
      // ends after visiting one of them.
      setWorkBook(route.bookId);
      setBusinessBusy(false);
      setSelectedIds([]);
      setBusinessTarget(route.eventId);
      setIntakeTarget(route.intakeId);
      setInitialCaseId(route.caseId);
      setMaterialTarget(route.materialId);
      setQueueTarget(route.batchId);
      setQueueJobTarget(route.jobId);
      setDocumentsTarget(
        route.view === 'documents'
          ? {
              bookId: route.bookId,
              companyId: route.companyId,
              period: route.period,
              documentId: route.documentId,
              version: route.documentVersion,
              section: route.ledgerTab,
              fromDesk: Boolean(route.documentId || route.ledgerTab),
            }
          : undefined,
      );
      setMigrationTarget(route.migrationId);
      setDeliveryTarget(route.deliveryId);
      setWriteoffTarget(route.writeoffId);
      setProposalTarget(route.proposalId);
      setOperationsTarget(route.view === 'operations' ? route.companyId : '');
      setOperationsAlert(route.view === 'operations' ? route.alertId : '');
      setTaskVersion(route.taskVersion);
      setInlineTarget(
        route.reviewBookId && route.reviewDraftId
          ? { bookId: route.reviewBookId, draftId: route.reviewDraftId }
          : null,
      );
      setFilter(route.filter);
      setListTab(route.listTab);
      setSearch(route.search);
      setCaseTarget(undefined);
      setIntakeTemplate(undefined);
      setNewIntake(false);
      focusBookRef.current = route.bookId;
      pendingReview.current =
        route.bookId && route.draftId ? { bookId: route.bookId, draftId: route.draftId } : null;
      setDraftId(route.draftId);
      setBookOffset(0);
      setDraftOffset(0);
      setSourceOffset(0);
      if (route.bookId && workspaceUsesBook(route.view)) {
        setDetail(null);
        setBookId(route.bookId);
        if (routeUsesBook) void initialize(undefined, route.bookId);
        if (routeUsesBook && route.bookId === bookId)
          void refresh(route.bookId).catch((failure) => setBookError(errorMessage(failure)));
      }
      if (route.view === 'home' && !initialHome) setWorkspaceRevision((value) => value + 1);
    },
  });

  // Role default landing applies only to the bare root login. An explicit
  // /workspace/home (including refresh) is a user target and must be preserved.
  useEffect(() => {
    if (!session || !profile) return;
    if (entryPath.current !== '/') return;
    const key = session.scope_key;
    if (defaultLandingFor.current === key) return;
    const explicit = readWorkspaceRoute(location.pathname, location.search);
    const hasTarget = Boolean(
      explicit.companyId ||
      explicit.bookId ||
      explicit.draftId ||
      explicit.caseId ||
      explicit.eventId ||
      explicit.reviewBookId ||
      explicit.intakeId ||
      explicit.batchId ||
      explicit.jobId ||
      explicit.migrationId ||
      explicit.deliveryId ||
      explicit.writeoffId ||
      explicit.proposalId ||
      explicit.materialId ||
      explicit.search,
    );
    if (explicit.view !== 'home' || hasTarget || adminMode) {
      defaultLandingFor.current = key;
      return;
    }
    const role = presentationRole(profile);
    const target =
      defaultWorkPerspective(role) && role !== 'admin'
        ? 'workbench'
        : roleHome(role, profile).defaultView;
    defaultLandingFor.current = key;
    if (target === 'admin') {
      if (me?.permissions.manage_admin || me?.permissions.manage_firm)
        void routerNavigate('/admin');
      return;
    }
    if (target !== 'home') {
      // Keep route state and URL together. The route hook may normalize '/'
      // in the same commit, so applying only a URL redirect can lose the target.
      setRouteView(target as WorkspaceView);
      // Bare login without a target: route once to the role default. Explicit
      // query/deep links were returned above and are never rewritten.
      void routerNavigate(`/workspace/${target}`, { replace: true });
    }
  }, [session, profile, me, location.pathname, location.search, adminMode, routerNavigate]);

  if (recoveryMode)
    return (
      <Suspense
        fallback={
          <div className="loading-block">
            <Spinner />
            正在打开密码找回…
          </div>
        }
      >
        <AccountRecovery
          key={location.hash || location.key}
          config={auth.config}
          onLogout={auth.logout}
        />
      </Suspense>
    );
  if (activationMode)
    return (
      <Suspense
        fallback={
          <div className="loading-block">
            <Spinner />
            正在打开账号激活…
          </div>
        }
      >
        <AccountActivation
          key={location.hash || location.key}
          config={auth.config}
          session={auth.session}
          loading={auth.loading}
          error={auth.error}
          onLogin={auth.login}
          onRefresh={auth.refreshIdentity}
          onLogout={auth.logout}
        />
      </Suspense>
    );
  if (adminMode && auth.session && me)
    return (
      <Suspense
        fallback={
          <div className="loading-block">
            <Spinner />
            正在打开管理后台…
          </div>
        }
      >
        {routeGuard.blocked && (
          <RouteLeaveDialog
            canDiscard={false}
            onStay={routeGuard.cancel}
            onLeave={routeGuard.proceed}
          />
        )}
        <AdminMfaGate
          key={auth.session.scope_key}
          scopeKey={auth.session.scope_key}
          required={
            (auth.config?.admin_requires_mfa ??
              auth.config?.admin_mfa_enforcement === 'enforce') === true &&
            (me.permissions.manage_admin === true || me.permissions.manage_firm)
          }
          onVerified={auth.refreshIdentity}
          onLogout={auth.logout}
        >
          <AdminWorkspace
            session={auth.session}
            me={me}
            loading={auth.loading}
            onLogout={auth.logout}
            onSwitchFirm={auth.switchFirm}
            onBusyChange={setAdminBusy}
          />
        </AdminMfaGate>
      </Suspense>
    );
  if (!session)
    return (
      <Suspense fallback={<div className="app-loading">正在加载登录页…</div>}>
        <AuthScreen
          admin={adminMode}
          config={auth.config}
          loading={auth.loading}
          error={auth.error}
          onLogin={auth.login}
          onRetry={auth.initialize}
        />
      </Suspense>
    );
  if (!session.firm_id)
    return (
      <Suspense fallback={<div className="app-loading">正在加载…</div>}>
        <NoAuthorization
          name={session.user_name}
          loading={auth.loading}
          error={auth.error}
          onCreate={auth.createFirm}
          onLogout={auth.logout}
          allowCreate={auth.config?.allow_firm_signup === true || auth.config?.mode === 'local'}
        />
      </Suspense>
    );
  const canSeeAccounting =
    profile?.can_accounting ??
    (!!stats?.book_count && !['client_employee', 'client_member'].includes(session.role ?? ''));
  // Capabilities authorize secondary work; the primary job selects the home
  // surface. A finance member with book access stays in the client portal until
  // explicitly opening a professional route, and returns to it on home.
  const primarySurface = workSurface(presentationRole(profile));
  const secondaryAccounting =
    canSeeAccounting &&
    !['home', 'business', 'materials', 'messages', 'briefing'].includes(routeView);
  const clientPortal = !!profile && primarySurface === 'client' && !secondaryAccounting;
  const experience = workspaceExperience(profile);
  const navigationCapabilities = projectNavigationCapabilities(profile, {
    accounting: canSeeAccounting,
    processing: experience.processing,
    operations: canFirmOperations,
    hasBook: !!bookId,
    manageAdmin: !!me?.permissions.manage_admin,
    manageFirm: !!me?.permissions.manage_firm,
  });
  const activeWorkPerspective = profile
    ? activePerspectiveFor(presentationRole(profile), profile.work_perspectives, workPerspective)
    : null;
  const navigationLocked =
    !!busy ||
    businessBusy ||
    reviewDirty ||
    monthlyDirty ||
    !!inlineTarget ||
    !!proposalTarget ||
    modal === 'import';
  const assistantOpen = !!globalAssistant || !!assistantTarget;
  const effectiveAssistantMode: AssistantDrawerMode =
    assistantMode === 'context' && assistantTarget ? 'context' : 'global';
  const assistantContextLabel = assistantTarget
    ? `${detail?.book.id === assistantTarget.bookId ? detail.book.name : '当前凭证'} · v${assistantTarget.version}`
    : undefined;
  function navigate(view: AgentNavigationView, fromAssistant = false, keepJourney = false) {
    if (
      navigationLocked &&
      (!fromAssistant ||
        busy ||
        businessBusy ||
        reviewDirty ||
        monthlyDirty ||
        inlineTarget ||
        proposalTarget ||
        modal)
    )
      return;
    if (view === 'quality' && !bookId) return;
    if (!keepJourney) progress.clearTrail();
    setRouteView(
      [
        'workbench',
        'home',
        'documents',
        'archive',
        'firm',
        'insights',
        'onboarding',
        'inbox',
        'observability',
        'ingestion',
        'runs',
        'business',
        'queue',
        'intelligence',
        'operations',
        'efficiency',
        'review',
        'cases',
        'revision',
        'monthly',
        'materials',
        'messages',
        'portfolio',
        'briefing',
        'quality',
      ].includes(view)
        ? (view as WorkspaceView)
        : 'accounting',
    );
    setBusinessTarget('');
    const preserveDesk =
      view === 'workbench' ||
      view === 'documents' ||
      view === 'materials' ||
      view === 'archive' ||
      view === 'review' ||
      view === 'monthly' ||
      view === 'insights' ||
      (workspaceUsesBook(view as WorkspaceView) && routeUsesBook);
    const active = routeUsesBook && detail?.book.id === bookId ? detail.book : undefined;
    setWorkCompany(preserveDesk ? active?.company_id || workCompany : '');
    setWorkPeriod(
      preserveDesk
        ? active?.period ||
            workPeriod ||
            (view === 'monthly' ? new Date().toISOString().slice(0, 7) : '')
        : '',
    );
    // A book chosen in the ribbon is a workspace context, not only a
    // book-page filter. Keep it when moving to company-level views so the
    // next book-required menu click can use the visible selection.
    setWorkBook(routeUsesBook ? bookId : workBook);
    setMigrationTarget('');
    setIntakeTarget('');
    setNewIntake(false);
    setIntakeTemplate(undefined);
    setQueueTarget('');
    setQueueJobTarget('');
    setDocumentsTarget(
      preserveDesk && view === 'documents'
        ? { companyId: workCompany, period: workPeriod, fromDesk: routeView === 'workbench' }
        : undefined,
    );
    setCaseTarget(undefined);
    setInitialCaseId('');
    setMaterialTarget('');
    setDeliveryTarget('');
    setFeeVarianceTarget('');
    setWriteoffTarget('');
    setIntegrationFocus('');
    if (view === 'accounting') {
      setFilter('all');
      setSearch('');
      focusBookRef.current = '';
      pendingReview.current = null;
    }
    if (view === 'home') setWorkspaceRevision((n) => n + 1);
    // The synchronizer writes the settled selection for menus and workflow jumps.
    // A second bare-URL push here races it and adds duplicate history entries.
  }
  function openWorkspaceTask(task: WorkspaceTask, restoreQueue?: () => void) {
    if (navigationLocked) {
      setNotice({ kind: 'error', text: '请先保存或结束当前办理，再打开这项待办。' });
      return;
    }
    const target = taskDestination(task, primarySurface === 'client');
    if (!target || !target.id || ('bookId' in target && !target.bookId)) {
      setNotice({
        kind: 'error',
        text: '这项待办缺少可办理的原记录，请刷新待办；仍无法打开时联系负责会计核对。',
      });
      return;
    }
    const scope = taskScope(task, { companyId: workCompany, period: workPeriod });
    setTaskVersion(task.object_version ?? '');
    setWorkCompany(scope.companyId);
    setWorkPeriod(scope.period);
    if (scope.notice) setNotice({ kind: 'success', text: scope.notice });
    if (target.type === 'review' && target.bookId) {
      taskReturn.current = {
        scrollY: window.scrollY,
        restoreQueue,
        companyId: workCompany,
        period: workPeriod,
      };
      setInlineTarget({ bookId: target.bookId, draftId: target.id });
      return;
    }
    if (target.type === 'proposal') {
      setProposalTarget(target.id);
      return;
    }
    progress.capture(workspaceRoute, task.key);
    const go = (view: Parameters<typeof navigate>[0]) => {
      navigate(view, false, true);
      // navigate() clears the workspace scope; restore the task's own scope so
      // every target page and URL carries the same company/period.
      setWorkCompany(scope.companyId);
      setWorkPeriod(scope.period);
    };
    if (target.type === 'bank_intake' && target.bookId) {
      go('workbench');
      setWorkBook(target.bookId);
      setIntakeTarget(target.id);
    } else if (target.type === 'material') {
      go('materials');
      setMaterialTarget(target.id);
      setWorkBook(profile?.can_accounting ? (task.book_id ?? '') : '');
      return;
    }
    if (target.type === 'business' || target.type === 'intake') {
      go('business');
      if (target.type === 'intake') setIntakeTarget(target.id);
      else setBusinessTarget(target.id);
    } else if (target.type === 'case') {
      go('cases');
      setWorkBook(task.book_id ?? '');
      setInitialCaseId(target.id);
    } else if (target.type === 'ocr' && target.id) {
      go('queue');
      setQueueTarget(target.id);
      setQueueJobTarget(target.jobId);
    } else if (target.type === 'export' && target.bookId) {
      go('accounting');
      setBookId(target.bookId);
      focusBookRef.current = target.bookId;
      setFilter('approved');
      setListTab('drafts');
      if (routeUsesBook) void initialize(undefined, target.bookId);
    } else if (target.type === 'delivery' && target.bookId) {
      go('accounting');
      setBookId(target.bookId);
      focusBookRef.current = target.bookId;
      setDeliveryTarget(target.id);
      setRouteView('delivery');
      if (routeUsesBook) void initialize(undefined, target.bookId);
    } else if (target.type === 'fee_variance' && target.bookId) {
      go('accounting');
      setBookId(target.bookId);
      focusBookRef.current = target.bookId;
      setDeliveryTarget('');
      setFeeVarianceTarget(target.id);
      setRouteView('delivery');
      if (routeUsesBook) void initialize(undefined, target.bookId);
    } else if (target.type === 'bridge_return' && target.bookId) {
      go('accounting');
      setBookId(target.bookId);
      focusBookRef.current = target.bookId;
      setDeliveryTarget('');
      setIntegrationFocus(target.id);
      setRouteView('integration');
      if (routeUsesBook) void initialize(undefined, target.bookId);
    } else if (target.type === 'writeoff' && target.bookId) {
      go('accounting');
      setBookId(target.bookId);
      focusBookRef.current = target.bookId;
      setWriteoffTarget(target.id);
      setRouteView('writeoff');
      if (routeUsesBook) void initialize(undefined, target.bookId);
    } else if (target.type === 'migration' && target.bookId) {
      go('accounting');
      setBookId(target.bookId);
      focusBookRef.current = target.bookId;
      setMigrationTarget(target.id);
      setRouteView('migration');
      if (routeUsesBook) void initialize(undefined, target.bookId);
    } else if (target.type === 'alert') {
      go('operations');
      setOperationsTarget(task.company_id);
      setOperationsAlert(target.id);
    }
  }
  function openInlineReview(
    target: { book_id: string; draft_id: string },
    queue: { book_id: string; draft_id: string }[],
    onChanged: (bookId: string, draft: Draft) => void,
    onClose: () => void,
  ) {
    inlineContext.current = { scope: session!.scope_key, queue, onChanged, onClose };
    setInlineTarget({ bookId: target.book_id, draftId: target.draft_id });
  }
  function openNewIntake(template: BusinessTemplate) {
    progress.capture(workspaceRoute);
    navigate('business', false, true);
    setIntakeTemplate(template);
    setNewIntake(true);
  }
  function openMonthlyTarget(target: MonthlyDestination) {
    if (navigationLocked) return;
    progress.capture(workspaceRoute);
    if (target.view === 'documents') {
      navigate('documents', false, true);
      setWorkCompany(target.companyId);
      setWorkPeriod(target.period);
      setWorkBook(target.bookId ?? '');
      setDocumentsTarget({
        bookId: target.bookId,
        companyId: target.companyId,
        period: target.period,
        documentType: target.documentType,
      });
      return;
    }
    if (target.view === 'delivery' && target.section === 'tax' && target.bookId) {
      const query = new URLSearchParams({
        book: target.bookId,
        company: target.companyId,
        period: target.period,
        section: 'tax',
      });
      void routerNavigate(`/workspace/delivery?${query.toString()}`);
      return;
    }
    navigate(
      target.view === 'business' || target.view === 'review' || target.view === 'cases'
        ? target.view
        : 'accounting',
      false,
      true,
    );
    setWorkCompany(target.companyId);
    setWorkPeriod(target.period);
    setWorkBook(['review', 'cases', 'business'].includes(target.view) ? (target.bookId ?? '') : '');
    if (target.bookId && workspaceUsesBook(target.view)) {
      setBookId(target.bookId);
      focusBookRef.current = target.bookId;
      if (routeUsesBook) void initialize(undefined, target.bookId);
    }
    if (
      ['delivery', 'closing', 'efficiency', 'balances', 'recurring', 'briefing'].includes(
        target.view,
      )
    )
      setRouteView(target.view as WorkspaceView);
    if (target.filter) setFilter(target.filter);
  }
  function openServicePlan(target: { bookId: string; companyId: string; period: string }) {
    if (navigationLocked) return;
    progress.capture(workspaceRoute);
    navigate('monthly', false, true);
    setRouteView('service');
    setWorkBook(target.bookId);
    setWorkCompany(target.companyId);
    setWorkPeriod(target.period);
  }
  function openServiceStage(target: ServiceJourneyTarget) {
    if (navigationLocked || monthlyDirty) return;
    if (target.view === 'formal-books') {
      progress.capture(workspaceRoute);
      const query = new URLSearchParams({
        book: target.bookId,
        company: target.companyId,
        period: target.period,
        finance: target.finance ?? 'aging',
      });
      void routerNavigate(`/workspace/formal-books?${query}`);
      return;
    }
    if (target.view !== 'materials') {
      openMonthlyTarget({
        view: target.view,
        bookId: target.bookId,
        companyId: target.companyId,
        period: target.period,
      });
      return;
    }
    progress.capture(workspaceRoute);
    navigate('materials', false, true);
    setWorkBook(target.bookId);
    setWorkCompany(target.companyId);
    setWorkPeriod(target.period);
    setRouteView('materials');
  }
  function openFormalBooks(
    target: { bookId: string; companyId?: string; period?: string },
    panel: 'statements' | 'trial-balance' | 'periodic',
  ) {
    if (navigationLocked || monthlyDirty || !target.bookId) return;
    progress.capture(workspaceRoute);
    const query = new URLSearchParams({ book: target.bookId });
    if (target.companyId) query.set('company', target.companyId);
    if (target.period) query.set('period', target.period);
    if (panel === 'periodic') query.set('finance', panel);
    const hash = panel === 'statements' ? '#formal-close' : '';
    void routerNavigate(`/workspace/formal-books?${query.toString()}${hash}`);
  }
  function returnToWork(discarded = false) {
    if (busy || businessBusy || (!discarded && (reviewDirty || drawerDirty || monthlyDirty)))
      return;
    const origin = progress.takeOrigin();
    if (discarded) setMonthlyDirty(false);
    if (origin) {
      const target = workspaceRouteUrl(origin.route);
      if (discarded && monthlyDirty) requestAnimationFrame(() => void routerNavigate(target));
      else void routerNavigate(target);
    } else if (routeView === 'revision') {
      if (businessTarget) setRouteView('business');
      else navigate('home');
    } else {
      const period = workPeriod;
      navigate('monthly');
      setWorkPeriod(period);
    }
  }
  function openRecordRevision(eventId: string, context?: { companyId: string; period: string }) {
    if (navigationLocked) return;
    progress.capture({
      ...workspaceRoute,
      eventId,
      companyId: context?.companyId ?? workCompany,
      period: context?.period ?? workPeriod,
    });
    if (context) {
      setWorkCompany(context.companyId);
      setWorkPeriod(context.period);
    }
    setBusinessTarget(eventId);
    setRouteView('revision');
  }
  function openRecordDraft(targetBook: string, targetDraft: string) {
    if (navigationLocked) return;
    inlineContext.current = null;
    setInlineTarget({ bookId: targetBook, draftId: targetDraft });
  }
  function openClosingIssue(issue: { type: string; id: string; bookId: string }) {
    if (issue.type === 'draft') {
      openDraftInBook(issue.bookId, issue.id);
    } else if (issue.type === 'event') {
      setBusinessTarget(issue.id);
      setRouteView('business');
    } else if (issue.type === 'export') {
      setDeliveryTarget(issue.id);
      setRouteView('delivery');
    } else if (issue.type === 'revision') {
      setBusinessTarget('');
      setRouteView('revision');
    } else if (issue.type === 'case') {
      setCaseTarget(undefined);
      setWorkBook(issue.bookId);
      setInitialCaseId(issue.id);
      setRouteView('cases');
    } else if (issue.type === 'proposal_job') {
      setProposalTarget(issue.id);
    } else if (issue.type === 'ocr_job') {
      void api<{ batch_id: string }>('/intelligence/jobs/' + encodeURIComponent(issue.id), session!)
        .then((job) => {
          if (sessionScope.current !== session?.scope_key) return;
          setQueueTarget(job.batch_id);
          setQueueJobTarget(issue.id);
          setRouteView('queue');
        })
        .catch((error) => setNotice({ kind: 'error', text: errorMessage(error) }));
    } else {
      setRouteView('accounting');
      setFilter('all');
      void refresh(issue.bookId);
    }
  }
  const showBusiness =
    routeView === 'business' || (routeView === 'accounting' && !!profile && !canSeeAccounting);
  async function openAgentRun(route: AgentRoute) {
    const currentSession = session;
    if (navigationLocked || !currentSession) return;
    const started = currentSession.scope_key;
    if (route.type === 'proposal') {
      setProposalTarget(route.job_id);
      return;
    }
    if (route.type === 'migration' && route.book_id) {
      navigate('accounting');
      setBookId(route.book_id);
      focusBookRef.current = route.book_id;
      setMigrationTarget(route.id);
      setRouteView('migration');
      if (routeUsesBook) void initialize(undefined, route.book_id);
      return;
    }
    if (route.type === 'ocr') {
      try {
        const value = await api<{ id: string; batch_id: string }>(
          `/intelligence/jobs/${encodeURIComponent(route.job_id)}`,
          currentSession,
        );
        if (sessionScope.current !== started || value.id !== route.job_id) return;
        navigate('queue');
        setQueueTarget(value.batch_id);
        setQueueJobTarget(value.id);
      } catch (failure) {
        if (sessionScope.current === started)
          setNotice({ kind: 'error', text: errorMessage(failure) });
      }
    }
  }
  function openCommandBook(book: Book, fromAssistant = false) {
    if (
      navigationLocked &&
      (!fromAssistant ||
        busy ||
        businessBusy ||
        reviewDirty ||
        monthlyDirty ||
        inlineTarget ||
        proposalTarget ||
        modal)
    )
      return;
    navigate('accounting', fromAssistant);
    setBookId(book.id);
    focusBookRef.current = book.id;
    if (routeUsesBook) void initialize(undefined, book.id);
  }
  function openGlobalAssistant() {
    if (navigationLocked || modal || commandOpen || assistantOpen) return;
    setAssistantMode('global');
    // 自动带入顶栏当前选中的子公司或账套，打开即可直接聊天，无需再填表建会话。
    setGlobalAssistant(
      routeUsesBook && detail
        ? {
            companyId: detail.book.company_id,
            bookId: detail.book.id,
            draftId: routeView === 'accounting' ? activeDraft?.id : undefined,
          }
        : workCompany
          ? { companyId: workCompany }
          : {},
    );
  }
  function toggleManualMode() {
    setManualMode((prev) => {
      const next = !prev;
      writeManualMode(next);
      setNotice({
        kind: 'success',
        text: next
          ? '已切换为纯手工办理模式：填单、制单、复核与结账均可离线独立完成。'
          : '已恢复智能辅助在线模式：可继续使用智能识别，并可向智能财税助手提问。',
      });
      return next;
    });
  }
  function toggleAssistantDocked() {
    setAssistantDocked((prev) => {
      const next = !prev;
      writeAssistantDocked(next);
      return next;
    });
  }
  function resetCaseSelection() {
    if (routeView !== 'cases') return;
    setInitialCaseId('');
    setCaseTarget(undefined);
    setTaskVersion('');
    setWorkBook('');
  }
  function handleGlobalCompanyChange(nextCompanyId: string) {
    if (nextCompanyId !== workCompany) resetCaseSelection();
    setWorkBook('');
    setWorkCompany(nextCompanyId);
    setOperationsTarget(routeView === 'operations' ? nextCompanyId : '');
    setWorkspaceRevision((n) => n + 1);
    if (nextCompanyId && workbench?.books.length) {
      const matches = workbench.books.filter(
        (item) => item.company_id === nextCompanyId && (!workPeriod || item.period === workPeriod),
      );
      const matchingBook = matches.length === 1 ? matches[0] : undefined;
      setWorkBook(matchingBook?.id ?? '');
      if (matchingBook && matchingBook.id !== bookId) {
        setBookId(matchingBook.id);
        focusBookRef.current = matchingBook.id;
        if (routeUsesBook) void initialize(undefined, matchingBook.id);
      }
    }
  }
  function closeAssistantDrawer() {
    setGlobalAssistant(null);
    setAssistantTarget(null);
  }
  function switchAssistantMode(mode: AssistantDrawerMode) {
    if (mode === 'context' && !assistantTarget) return;
    if (mode === 'global') setGlobalAssistant((current) => current ?? {});
    setAssistantMode(mode);
  }
  function openContextAssistant(
    target: { bookId: string; draftId: string; version: number } | null,
  ) {
    if (!target) {
      setAssistantTarget(null);
      return;
    }
    setAssistantTarget(target);
    setAssistantMode('context');
    setGlobalAssistant(null);
  }
  async function openAssistantBook(targetBookId: string, deliveryTarget?: AssistantDeliveryTarget) {
    if (!session) return;
    const scope = session.scope_key;
    const startedLocation = assistantNavigationLocation.current;
    const request = ++assistantNavigationRequest.current;
    try {
      const value = await api<BookDetail>('/books/' + encodeURIComponent(targetBookId), session);
      if (
        sessionScope.current !== scope ||
        value.book.id !== targetBookId ||
        assistantNavigationLocation.current !== startedLocation ||
        assistantNavigationRequest.current !== request
      )
        return;
      if (
        deliveryTarget &&
        (value.book.company_id !== deliveryTarget.company_id ||
          value.book.period !== deliveryTarget.period ||
          !(value.book.permissions.edit || value.book.permissions.review))
      ) {
        setNotice({ kind: 'error', text: '月结查看范围或权限已变化，请重新选择获授权账套。' });
        return;
      }
      openCommandBook(value.book, true);
      if (value.book.company_id) setWorkCompany(value.book.company_id);
      if (value.book.period) setWorkPeriod(value.book.period);
      if (
        deliveryTarget &&
        !busy &&
        !businessBusy &&
        !reviewDirty &&
        !monthlyDirty &&
        !inlineTarget &&
        !proposalTarget &&
        !modal
      ) {
        setRouteView('formal-books');
        setNotice({
          kind: 'success',
          text: '已打开本月当前账簿，请展开“正式月结与报表发布”。历史诊断需按最新资料重新核对。',
        });
      }
    } catch (failure) {
      if (
        sessionScope.current === scope &&
        assistantNavigationLocation.current === startedLocation &&
        assistantNavigationRequest.current === request
      )
        setNotice({ kind: 'error', text: errorMessage(failure) });
    }
  }
  function openAssistantEvidence(evidence: AssistantEvidence) {
    const keepDocked =
      !clientPortal &&
      assistantDocked &&
      (typeof window === 'undefined' || window.innerWidth >= 1024);
    if (!keepDocked) closeAssistantDrawer();
    if ('delivery_target' in evidence) {
      const target = assistantDeliveryTarget(evidence);
      if (!target) {
        setNotice({ kind: 'error', text: '诊断目标不完整，请重新发起本月交付核对。' });
        return;
      }
      void openAssistantBook(target.book_id, target);
      return;
    }
    if (evidence.book_id && evidence.draft_id) {
      if (evidence.company_id && evidence.company_id !== workCompany) {
        setWorkCompany(evidence.company_id);
      }
      setInlineTarget({ bookId: evidence.book_id, draftId: evidence.draft_id });
      return;
    }
    if (evidence.event_id) {
      if (evidence.company_id && evidence.company_id !== workCompany) {
        setWorkCompany(evidence.company_id);
      }
      navigate('business', true);
      setBusinessTarget(evidence.event_id);
      return;
    }
    if (evidence.book_id) {
      void openAssistantBook(evidence.book_id);
      return;
    }
    if (evidence.company_id) {
      const target = assistantCompanyTarget(evidence, canFirmOperations || !!profile?.can_manage);
      if (!target) return;
      if (target.period) setWorkPeriod(target.period);
      if (target.view === 'onboarding') {
        setWorkCompany(target.companyId);
        setWorkspaceRevision((n) => n + 1);
        navigate('onboarding', true);
        setNotice({
          kind: 'success',
          text: target.period
            ? `已直达对应企业 ${target.period} 账期开账准备，请按权限核对并完成开通。`
            : '已直达对应企业开账准备，请按权限核对并完成开通。',
        });
        return;
      }
      if (target.matchPeriodOnly && target.period) {
        setWorkCompany(target.companyId);
        setWorkspaceRevision((n) => n + 1);
        const exactBook = workbench?.books.find(
          (item) => item.company_id === target.companyId && item.period === target.period,
        );
        if (exactBook && exactBook.id !== bookId) {
          setBookId(exactBook.id);
          focusBookRef.current = exactBook.id;
          void initialize(undefined, exactBook.id);
        }
        navigate('accounting', true);
        setNotice({
          kind: 'success',
          text: exactBook
            ? `已切换到对应企业 ${target.period} 账套。`
            : `已定位到对应企业与 ${target.period} 目标月份；该月暂无账套，请联系管理员开账。`,
        });
        return;
      }
      handleGlobalCompanyChange(target.companyId);
      navigate('accounting', true);
      setNotice({
        kind: 'success',
        text: '已切换到对应企业工作台，可继续核对账套或补建目标账期。',
      });
    }
  }
  function openAssistantTask(receipt: AssistantActionReceipt) {
    closeAssistantDrawer();
    setWorkspaceRevision((value) => value + 1);
    if (receipt.batch_id) {
      navigate('queue', true);
      setQueueTarget(receipt.batch_id);
      return;
    }
    if (receipt.kind === 'proposal_batch' && receipt.jobs[0]) {
      setProposalTarget(receipt.jobs[0].id);
      return;
    }
    if (receipt.kind === 'bank_drafts' && receipt.draft_refs?.[0]) {
      const target = receipt.draft_refs[0];
      setInlineTarget({ bookId: target.book_id, draftId: target.id });
    }
  }
  const quickCommands = {
    navigate,
    openAssistant: () => {
      setAssistantMode('global');
      setGlobalAssistant({});
    },
    canSeeAccounting,
    canReview: !!profile?.can_review,
    processing: experience.processing,
    businessLabel: experience.businessLabel,
  };

  const routeApp = {
    session,
    me,
    routeView,
    routeUsesBook,
    profile,
    profileError,
    homeBootstrap,
    consumeHomeBootstrap: auth.consumeHomeBootstrap,
    loadProfile: () => void loadProfile(),
    workspaceRevision,
    setWorkspaceRevision,
    workPerspective: activeWorkPerspective,
    onWorkPerspectiveChange: changeWorkPerspective,
    navigationLocked,
    showBusiness,
    canSeeAccounting,
    canFirmOperations,
    businessBusy,
    monthlyDirty,
    changeBusinessBusy,
    changeMonthlyDirty,
    workCompany,
    workPeriod,
    workBook,
    businessTarget,
    intakeTarget,
    intakeTemplate,
    newIntake,
    materialTarget,
    deliveryTarget,
    feeVarianceTarget,
    writeoffTarget,
    integrationFocus,
    migrationTarget,
    operationsTarget,
    operationsAlert,
    operationsCompanies,
    queueTarget,
    queueJobTarget,
    documentsTarget,
    onDeskOpen: (target: DocumentsJumpTarget) => {
      if (navigationLocked) return;
      progress.capture(workspaceRoute);
      navigate('documents', false, true);
      setWorkCompany(target.companyId ?? '');
      setWorkBook(target.bookId ?? '');
      setWorkPeriod(target.period ?? '');
      setDocumentsTarget({ ...target, fromDesk: routeView === 'workbench' });
    },
    onDocumentScope: (
      book: import('./types').Book | undefined,
      section: string,
      documentId?: string,
      version?: string,
    ) => {
      setWorkCompany(book?.company_id ?? '');
      setWorkPeriod(book?.period ?? '');
      setWorkBook(book?.id ?? '');
      setDocumentsTarget((prev) =>
        prev?.section === section &&
        prev.documentId === documentId &&
        prev.version === version &&
        prev.bookId === book?.id
          ? prev
          : {
              ...prev,
              taxReceipt:
                prev?.bookId === book?.id && section === 'tax' ? prev?.taxReceipt : undefined,
              bookId: book?.id,
              companyId: book?.company_id,
              period: book?.period,
              section,
              documentId,
              version,
            },
      );
    },
    initialCaseId,
    setInitialCaseId,
    caseTarget,
    setWorkCompany,
    setWorkPeriod,
    setWorkBook,
    setBusinessTarget,
    setQueueTarget,
    setQueueJobTarget,
    setCaseTarget,
    setMigrationTarget,
    setRouteView,
    setNotice,
    reviewNotice: notice,
    setInlineTarget,
    navigate,
    openWorkspaceTask,
    openNewIntake,
    openAgentRun,
    openMonthlyTarget,
    openServicePlan,
    openServiceStage,
    openFormalBooks,
    openRecordRevision,
    openRecordDraft,
    returnToWork,
    progress,
    openClosingIssue,
    openInlineReview,
    openContextAssistant,
    onManageTeam: me?.permissions.manage_firm
      ? () => {
          if (!navigationLocked) void routerNavigate('/admin/members');
        }
      : undefined,
    openBookModal: () => {
      setNotice(null);
      setModal('book');
    },
    openImport: () => {
      setNotice(null);
      setModal('import');
    },
  };
  const portalRouteView: WorkspaceView =
    clientPortal &&
    !['home', 'accounting', 'business', 'materials', 'messages', 'briefing'].includes(routeView) &&
    !(routeView === 'cases' && !!initialCaseId)
      ? 'home'
      : routeView;
  const routeContent = (
    <>
      {progress.origin &&
        !(
          portalRouteView === 'documents' &&
          documentsTarget?.fromDesk &&
          progress.origin.route.view === 'workbench'
        ) &&
        !['home', 'monthly', 'service', 'revision'].includes(portalRouteView) && (
          <div className="workspace-work-return">
            <button
              type="button"
              className="text-button"
              disabled={navigationLocked || monthlyDirty}
              onClick={() => returnToWork()}
            >
              {progress.origin.label}
            </button>
            <span>保留原列表选择，打开时重新核验权限。</span>
          </div>
        )}
      <Suspense
        fallback={
          <div className="loading-block">
            <Spinner />
            正在打开工作台…
          </div>
        }
      >
        <WorkspaceRouteContent
          key={acceptedDiscardEpoch}
          app={
            portalRouteView === routeView
              ? routeApp
              : {
                  ...routeApp,
                  routeView: portalRouteView,
                  showBusiness:
                    portalRouteView === 'business' ||
                    (portalRouteView === 'accounting' && clientPortal),
                }
          }
          book={bookWorkspace}
        />
      </Suspense>
    </>
  );
  const clientPortalTab: ClientPortalTab =
    portalRouteView === 'materials'
      ? 'materials'
      : portalRouteView === 'messages'
        ? 'messages'
        : portalRouteView === 'briefing'
          ? 'briefing'
          : portalRouteView === 'business' || portalRouteView === 'accounting'
            ? 'submit'
            : 'home';

  // Authorized task dialogs are shared by both primary surfaces.
  const taskDialogs = (
    <>
      {inlineTarget && (
        <Suspense
          fallback={
            <div className="loading-block" role="status">
              <Spinner />
              正在打开详情…
            </div>
          }
        >
          {' '}
          <InlineReviewDrawer
            key={`${session.scope_key}:${inlineTarget.bookId}:${inlineTarget.draftId}:${acceptedDiscardEpoch}`}
            session={session}
            bookId={inlineTarget.bookId}
            draftId={inlineTarget.draftId}
            queue={
              inlineContext.current?.scope === session.scope_key
                ? inlineContext.current.queue
                : ['home', 'business'].includes(routeView)
                  ? []
                  : drafts.map((d) => ({ book_id: bookId, draft_id: d.id }))
            }
            onBusyChange={changeBusinessBusy}
            onClose={() => {
              const restore = taskReturn.current;
              taskReturn.current = null;
              inlineContext.current?.onClose();
              inlineContext.current = null;
              setInlineTarget(null);
              setTaskVersion('');
              if (restore) {
                setWorkCompany(restore.companyId);
                setWorkPeriod(restore.period);
                let attempts = 0;
                const restoreScroll = () => {
                  window.scrollTo({ top: restore.scrollY, behavior: 'instant' });
                  attempts += 1;
                  if (attempts < 40 && window.scrollY < restore.scrollY - 2) {
                    window.setTimeout(restoreScroll, 50);
                  }
                };
                if (restore.restoreQueue) restore.restoreQueue();
                else window.setTimeout(restoreScroll, 0);
              }
              setWorkspaceRevision((n) => n + 1);
            }}
            onNavigate={(targetBook, targetDraft) =>
              setInlineTarget({ bookId: targetBook, draftId: targetDraft })
            }
            onChanged={(targetBook, draft) => {
              if (inlineContext.current?.scope === session.scope_key)
                inlineContext.current.onChanged(targetBook, draft);
              acceptMutatedDraft(targetBook, draft);
              setWorkspaceRevision((n) => n + 1);
            }}
          />
        </Suspense>
      )}
      {proposalTarget && (
        <Suspense
          fallback={
            <div className="loading-block" role="status">
              <Spinner />
              正在打开详情…
            </div>
          }
        >
          {' '}
          <ProposalTaskDialog
            key={`${session.scope_key}:${proposalTarget}`}
            session={session}
            jobId={proposalTarget}
            onBusyChange={changeBusinessBusy}
            onClose={() => {
              setProposalTarget('');
              setWorkspaceRevision((n) => n + 1);
            }}
            onChanged={() => setWorkspaceRevision((n) => n + 1)}
            onOpenDraft={(id, targetDraft) => {
              setProposalTarget('');
              setInlineTarget({ bookId: id, draftId: targetDraft });
            }}
          />
        </Suspense>
      )}
    </>
  );

  const activeRole = presentationRole(profile);
  const desks = allowedPerspectives(activeRole, profile?.work_perspectives);
  const activeCompanyName =
    profile?.companies.find((company) => company.id === workCompany)?.name ??
    (workCompany
      ? undefined
      : profile?.companies.length === 1
        ? profile.companies[0].name
        : undefined);
  const currentRoleMeta = fscRoleProfile(activeRole, {
    companyName: activeCompanyName,
    companyCount: profile?.companies.length ?? 0,
  });

  const assistantOverlay = (
    <>
      {assistantOpen ? (
        <Suspense fallback={null}>
          <AssistantDrawer
            mode={effectiveAssistantMode}
            contextAvailable={!!assistantTarget}
            contextLabel={assistantContextLabel}
            scopeBadge={currentRoleMeta.scopeBadge}
            docked={!clientPortal && assistantDocked}
            onToggleDock={clientPortal ? undefined : toggleAssistantDocked}
            onModeChange={switchAssistantMode}
            onClose={closeAssistantDrawer}
          >
            {globalAssistant && (
              <div className="assistant-mode-panel" hidden={effectiveAssistantMode !== 'global'}>
                <Suspense
                  fallback={
                    <div className="loading-block">
                      <Spinner />
                      正在打开智能财税助手…
                    </div>
                  }
                >
                  <GlobalAccountingAssistant
                    key={session.scope_key}
                    session={session}
                    initialContext={globalAssistant}
                    role={activeRole}
                    manualMode={manualMode}
                    activeCompanyId={workCompany}
                    embedded
                    onClose={closeAssistantDrawer}
                    onNavigateEvidence={openAssistantEvidence}
                    onNavigateContext={(context) => {
                      closeAssistantDrawer();
                      if (context.draft && context.books.length === 1)
                        setInlineTarget({
                          bookId: context.books[0].id,
                          draftId: context.draft.id,
                        });
                      else if (context.books.length === 1)
                        void openAssistantBook(context.books[0].id);
                      else if (context.events.length === 1) {
                        navigate('business', true);
                        setBusinessTarget(context.events[0].id);
                      } else navigate('accounting', true);
                    }}
                    onOpenTask={openAssistantTask}
                  />
                </Suspense>
              </div>
            )}
            {assistantTarget && (
              <div className="assistant-mode-panel" hidden={effectiveAssistantMode !== 'context'}>
                <Suspense
                  fallback={
                    <div className="loading-block">
                      <Spinner />
                      正在读取当前凭证依据…
                    </div>
                  }
                >
                  <AccountingContextAssistant
                    key={`${session.scope_key}:${assistantTarget.bookId}:${assistantTarget.draftId}:${assistantTarget.version}`}
                    session={session}
                    bookId={assistantTarget.bookId}
                    draftId={assistantTarget.draftId}
                    draftVersion={assistantTarget.version}
                    actionTypes={['review', 'edit']}
                    embedded
                    onClose={closeAssistantDrawer}
                    onOpenEvidence={() => {
                      setInlineTarget({
                        bookId: assistantTarget.bookId,
                        draftId: assistantTarget.draftId,
                      });
                      closeAssistantDrawer();
                    }}
                    onAction={() => {
                      setInlineTarget({
                        bookId: assistantTarget.bookId,
                        draftId: assistantTarget.draftId,
                      });
                      closeAssistantDrawer();
                    }}
                  />
                </Suspense>
              </div>
            )}
          </AssistantDrawer>
        </Suspense>
      ) : null}
    </>
  );

  if (clientPortal && profile) {
    // The accounting workspace may retain a different book while the client is
    // choosing a company on the home screen. Only use the active route's scope.
    const reportScope = {
      companyId: workCompany,
      bookId: routeUsesBook ? bookId : workBook,
      period: workPeriod,
    };
    const reportChoices = (profile.briefings ?? []).filter(
      (item) => !workCompany || item.company_id === workCompany,
    );
    const openBriefing = (target: NonNullable<WorkspaceProfile['briefings']>[number]) => {
      if (navigationLocked) return;
      setBriefingPicker(false);
      navigate('briefing');
      setWorkCompany(target.company_id);
      setWorkPeriod(target.period);
      setBookId(target.book_id);
      focusBookRef.current = target.book_id;
      if (routeUsesBook) void initialize(undefined, target.book_id);
    };
    return (
      <>
        {routeGuard.blocked && (
          <RouteLeaveDialog
            canDiscard={routeGuard.canDiscard}
            onStay={routeGuard.cancel}
            onLeave={routeGuard.proceed}
          />
        )}
        <Suspense
          fallback={
            <div className="loading-block">
              <Spinner />
              正在打开子公司财税门户…
            </div>
          }
        >
          <ClientPortalShell
            session={session}
            profile={profile}
            me={me}
            identityUnavailable={!!profileError}
            current={clientPortalTab}
            companyId={workCompany}
            onCompanyChange={handleGlobalCompanyChange}
            manualMode={manualMode}
            onToggleManualMode={toggleManualMode}
            onOpenAssistant={openGlobalAssistant}
            assistantOpen={assistantOpen}
            onNavigate={(tab) => {
              if (tab === 'home') navigate('home');
              else if (tab === 'materials') navigate('materials');
              else if (tab === 'messages') navigate('messages');
              else navigate('business');
            }}
            onBriefing={() => {
              if (navigationLocked) return;
              const target = selectBriefing(profile.briefings, reportScope);
              if (!target) {
                setBriefingPicker(true);
                return;
              }
              openBriefing(target);
            }}
            onLogout={() => void auth.logout()}
            onAccounting={canSeeAccounting ? () => navigate('accounting') : undefined}
            onAdmin={
              me?.permissions.manage_admin || me?.permissions.manage_firm
                ? () => {
                    if (!navigationLocked) void routerNavigate('/admin/companies');
                  }
                : undefined
            }
            navigationLocked={navigationLocked}
            persona={auth.persona}
            personas={auth.config?.personas}
            onPersonaChange={(value) => void auth.choosePersona(value)}
          >
            {auth.error && (
              <p className="form-error" role="alert">
                {auth.error}
              </p>
            )}
            {notice && (
              <p className={notice.kind === 'error' ? 'form-error' : 'form-success'} role="alert">
                {notice.text}
              </p>
            )}
            {profileError && routeView !== 'home' && (
              <p className="form-error" role="alert">
                {profileError}
                <button className="text-button" onClick={() => void loadProfile()}>
                  重新读取权限
                </button>
              </p>
            )}
            <WorkspaceMfaPrompt
              key={`mfa:${session.scope_key}`}
              session={session}
              onVerified={auth.refreshIdentity}
              onLogout={auth.logout}
            />
            {routeContent}
            {routeView === 'home' && (
              <Suspense fallback={<p role="status">正在载入签收与部门费用入口…</p>}>
                <ClientAccessTools
                  key={session.scope_key}
                  session={session}
                  canApprove={profile.can_approve}
                />
              </Suspense>
            )}
            {taskDialogs}
            {briefingPicker && (
              <Modal
                title="选择经营财税简报"
                subtitle="按子公司、账套和期间选择。打开时会重新核验报告权限。"
                onClose={() => setBriefingPicker(false)}
              >
                {reportChoices.length ? (
                  <div className="workspace-briefing-links">
                    {reportChoices.map((target) => (
                      <button
                        key={`${target.company_id}:${target.book_id}:${target.period}`}
                        type="button"
                        onClick={() => openBriefing(target)}
                      >
                        {target.company_name} · {target.book_name} · {target.period}
                      </button>
                    ))}
                  </div>
                ) : (
                  <p role="status">当前子公司范围没有可打开的简报。</p>
                )}
              </Modal>
            )}
          </ClientPortalShell>
        </Suspense>
        {assistantOverlay}
      </>
    );
  }

  return (
    <DeskShell
      session={session}
      shareBooks={
        canSeeAccounting &&
        routeView === 'workbench' &&
        ['import', 'stock'].includes(new URLSearchParams(location.search).get('desk') ?? '')
      }
      visit={location.key}
      className={
        'app-shell agent-shell' +
        (['documents', 'workbench'].includes(routeView) ? ' desk-shell' : '') +
        (assistantOpen && assistantDocked ? ' assistant-docked' : '')
      }
    >
      {routeGuard.blocked && (
        <RouteLeaveDialog
          canDiscard={routeGuard.canDiscard}
          onStay={routeGuard.cancel}
          onLeave={routeGuard.proceed}
        />
      )}
      <Suspense fallback={null}>
        <AgentNavigation
          finance={
            canSeeAccounting && primarySurface !== 'client'
              ? {
                  company: workCompany,
                  period: workPeriod,
                  book: routeUsesBook ? bookId : workBook,
                  request: financeRequest,
                  clear: () => requestFinance(undefined),
                }
              : undefined
          }
          session={session}
          current={navigationCurrent(routeView, showBusiness)}
          presentationNav={
            profile
              ? activeWorkPerspective
                ? perspectiveNav(activeWorkPerspective, navigationCapabilities, activeRole)
                : primaryNav(presentationRole(profile), navigationCapabilities)
              : undefined
          }
          presentationLabel={
            profile
              ? activeWorkPerspective
                ? perspectiveById(activeWorkPerspective).title
                : roleHome(presentationRole(profile)).name
              : undefined
          }
          workbenchActive={routeView === 'workbench'}
          onAdmin={
            me?.permissions.manage_admin || me?.permissions.manage_firm
              ? () => {
                  if (!navigationLocked) void routerNavigate('/admin');
                }
              : undefined
          }
          onAccess={
            me?.permissions.manage_firm
              ? () => {
                  if (!navigationLocked) {
                    setNotice(null);
                    setModal('access');
                  }
                }
              : undefined
          }
          capabilities={navigationCapabilities}
          businessLabel={experience.businessLabel}
          locked={navigationLocked || !!modal || commandOpen}
          onNavigate={navigate}
          onAccountingFilter={(value) => {
            navigate('accounting');
            setFilter(value);
          }}
          firmSelector={
            (me?.firms.length ?? 0) > 1 ? (
              <select
                aria-label="切换共享中心"
                value={session.firm_id}
                disabled={navigationLocked || auth.loading || commandOpen}
                onChange={(event) => void auth.switchFirm(event.target.value)}
              >
                {me?.firms.map((firm) => (
                  <option key={firm.id} value={firm.id}>
                    {firm.name}
                  </option>
                ))}
              </select>
            ) : (
              <strong>{session.firm_name}</strong>
            )
          }
          footer={
            <>
              {activeWorkPerspective && (
                <label className="persona-switch desk-switch">
                  <span>工作岗位</span>
                  <select
                    aria-label="工作岗位"
                    title="切换工作台，不改变登录账号和权限"
                    value={activeWorkPerspective}
                    disabled={desks.length < 2 || navigationLocked || auth.loading || commandOpen}
                    onChange={(event) => {
                      const desk = desks.find((item) => item.id === event.target.value);
                      if (!desk || navigationLocked) return;
                      changeWorkPerspective(desk.id);
                      navigate('workbench');
                    }}
                  >
                    {desks.map((desk) => (
                      <option key={desk.id} value={desk.id}>
                        {desk.label}
                      </option>
                    ))}
                  </select>
                </label>
              )}
              <button
                type="button"
                className="help-link"
                disabled={navigationLocked || commandOpen}
                onClick={() => setModal('help')}
              >
                <CircleHelp size={16} />
                使用说明与版本范围
                <ArrowUpRight size={13} />
              </button>
              <div className="user-block">
                <span className="avatar">{session.user_name.slice(0, 1)}</span>
                <div>
                  <strong>{session.user_name}</strong>
                  <span>
                    <IdentityRole
                      desk={activeWorkPerspective}
                      session={session}
                      profile={profile}
                      me={me}
                      unavailable={!!profileError}
                    />
                  </span>
                </div>
                {session.mode === 'supabase' ? (
                  <button
                    type="button"
                    className="icon-button logout-button"
                    aria-label="退出登录"
                    disabled={navigationLocked || auth.loading}
                    onClick={() => void auth.logout()}
                  >
                    <LogOut size={17} />
                  </button>
                ) : (
                  <ShieldCheck size={17} />
                )}
              </div>
              {session.mode === 'local' && !!auth.config?.personas?.length && (
                <label className="persona-switch">
                  <span>本地演示账号</span>
                  <select
                    aria-label="切换验证身份"
                    value={auth.persona}
                    disabled={navigationLocked || auth.loading || commandOpen}
                    onChange={(event) => void auth.choosePersona(event.target.value)}
                  >
                    {auth.config.personas.map((persona) => (
                      <option key={persona.id} value={persona.id}>
                        {persona.label}
                      </option>
                    ))}
                  </select>
                </label>
              )}
            </>
          }
        />
      </Suspense>

      <div className="main-shell">
        {auth.error && (
          <p className="form-error" role="alert">
            {auth.error}
          </p>
        )}
        <WorkspaceMfaPrompt
          key={`mfa:${session.scope_key}`}
          session={session}
          onVerified={auth.refreshIdentity}
          onLogout={auth.logout}
        />
        <header className="topbar">
          <div className="breadcrumbs">
            <span className="breadcrumbs-root">共享中心</span>
            <ChevronRight size={13} />
            <span>
              {routeView === 'accounting' && showBusiness
                ? '报销与收支单'
                : (workspaceViewLabels[routeView] ??
                  navItems.find((item) => item.id === filter)?.label)}
            </span>
          </div>
          <div className="agent-topbar-actions">
            <button
              className="agent-topbar-workbench"
              aria-label="打开我的工作"
              disabled={navigationLocked || !!modal}
              onClick={() => navigate('workbench')}
            >
              <LayoutDashboard size={15} />
              <span>我的工作</span>
            </button>
            <button
              className="agent-topbar-assistant"
              aria-label="打开智能财税助手"
              aria-description={currentRoleMeta.scopeBadge}
              title={currentRoleMeta.scopeBadge}
              disabled={navigationLocked || !!modal || commandOpen || assistantOpen}
              onClick={openGlobalAssistant}
            >
              <Sparkles size={15} />
              <span>智能财税助手</span>
              <small>{currentRoleMeta.scopeBadge}</small>
            </button>
            <button
              className="agent-topbar-command"
              aria-label="查找子公司与工作入口"
              disabled={navigationLocked || !!modal}
              onClick={() => setCommandOpen(true)}
            >
              <Search size={15} />
              <span>查找</span>
              <kbd>Ctrl K</kbd>
            </button>
            <div className="environment">
              <span className="status-dot" />
              {session.mode === 'local' ? '本地验证环境' : '已验证账户'}
              <span className="topbar-separator" />
              人民币账套
            </div>
          </div>
        </header>
        <div id="finance-open-pages">
          {(canFirmOperations || navigationCapabilities.reviewProgress) &&
            new URLSearchParams(location.search).get('from') === 'insights' &&
            routeView !== 'insights' && (
              <button
                type="button"
                className="secondary-button"
                disabled={navigationLocked}
                onClick={() =>
                  void routerNavigate(
                    '/workspace/insights?period=' +
                      encodeURIComponent(workPeriod || loginRoute.period),
                    { replace: true },
                  )
                }
              >
                返回数据看板
              </button>
            )}
        </div>
        <div className="desk-strip" role="region" aria-label="当前子公司、岗位与会计期间">
          <Suspense fallback={null}>
            {routeView !== 'insights' && (
              <WorkspaceContextBar
                session={session}
                companyName={
                  routeUsesBook && detail?.book.id === bookId
                    ? detail.book.company_name || detail.book.name
                    : activeCompanyName
                }
                companies={profile?.companies}
                companyId={workCompany}
                period={
                  routeUsesBook && detail?.book.id === bookId ? detail.book.period : workPeriod
                }
                bookId={routeUsesBook ? bookId : workBook || undefined}
                fixedBook={
                  routeView === 'documents' ||
                  (routeView !== 'cases' &&
                    canSeeAccounting &&
                    primarySurface !== 'client' &&
                    (!!workBook || routeUsesBook))
                }
                scopeManaged={canSeeAccounting && primarySurface !== 'client'}
                combined
                manualMode={manualMode}
                dutySummary={currentRoleMeta.dutySummary}
                onToggleManualMode={toggleManualMode}
                unsavedLabels={[
                  ...(reviewDirty ? ['凭证复核编辑'] : []),
                  ...(drawerDirty ? ['复核抽屉编辑'] : []),
                  ...(monthlyDirty ? ['月度办理说明'] : []),
                ]}
                onCompanyChange={handleGlobalCompanyChange}
                onPeriodChange={(next) => {
                  if (workPeriod !== next) {
                    resetCaseSelection();
                    setWorkBook('');
                  }
                  setWorkPeriod(next);
                }}
                onOpenBooks={() => navigate('accounting')}
              />
            )}
          </Suspense>
          <Suspense fallback={null}>
            <AccountIdentity
              desk={activeWorkPerspective}
              session={session}
              profile={profile}
              me={me}
              unavailable={!!profileError}
            />
          </Suspense>
        </div>
        <Suspense fallback={null}>
          <ActivityTimer
            key={session.scope_key}
            session={session}
            enabled={routeView !== 'home' && routeView !== 'runs' && routeView !== 'efficiency'}
            bookId={workspaceUsesBook(routeView) ? bookId : undefined}
            onOpen={() => {
              if (busy || businessBusy || reviewDirty || monthlyDirty) return;
              setRouteView('efficiency');
            }}
          />
        </Suspense>
        {notice && (
          <div
            className={`toast ${notice.kind}`}
            role={notice.kind === 'error' ? 'alert' : 'status'}
          >
            {notice.kind === 'error' ? <TriangleAlert size={18} /> : <CheckCircle2 size={18} />}
            <span>{notice.text}</span>
            <button
              type="button"
              onClick={() => setNotice(null)}
              className="icon-button"
              aria-label="关闭消息"
            >
              <X size={16} />
            </button>
          </div>
        )}
        {routeContent}
      </div>

      {assistantOverlay}
      {commandOpen && (
        <Suspense
          fallback={
            <Modal title="搜索与快捷操作" onClose={() => setCommandOpen(false)}>
              <p role="status">正在载入搜索…</p>
            </Modal>
          }
        >
          <AgentCommandPalette
            period={routeUsesBook && detail?.book.id === bookId ? detail.book.period : workPeriod}
            finance={
              canSeeAccounting && primarySurface !== 'client'
                ? { caps: navigationCapabilities, select: requestFinance }
                : undefined
            }
            key={session.scope_key}
            searchScope={JSON.stringify([
              session.scope_key,
              workCompany,
              routeUsesBook ? bookId : workBook,
              workPeriod,
              activeWorkPerspective,
            ])}
            session={session}
            context={quickCommands}
            canSearchBooks={canSeeAccounting}
            onOpenBook={openCommandBook}
            onOpenDocument={
              canSeeAccounting && primarySurface !== 'client' && !profileError
                ? (target) => routeApp.onDeskOpen({ ...target, lookupEntry: crypto.randomUUID() })
                : undefined
            }
            onClose={() => setCommandOpen(false)}
          />
        </Suspense>
      )}
      {modal === 'book' && (
        <Suspense
          fallback={
            <Modal title="新建账套" onClose={() => setModal(null)}>
              <p role="status">正在载入开账表单…</p>
            </Modal>
          }
        >
          <NewBookModal
            session={session}
            canCreateCompany={!!me?.permissions.create_company}
            serverError={notice?.kind === 'error' ? notice.text : undefined}
            busy={!!busy}
            onClose={() => setModal(null)}
            onSubmit={async (name, period, companyId) => {
              if (!session) return;
              await runAction('book', async () => {
                const book = await api<Book>('/books', session, {
                  method: 'POST',
                  body: { name, period, company_id: companyId },
                });
                focusBookRef.current = book.id;
                pendingReview.current = null;
                const data = await api<Workbench>(
                  '/workbench?limit=20&focus_book_id=' + encodeURIComponent(book.id),
                  session,
                );
                setDraftOffset(0);
                setSourceOffset(0);
                setWorkbench(data);
                setBookId(book.id);
                setDetail(null);
                setSelectedIds([]);
                setFilter('all');
                setSearch('');
                setModal(null);
                setNotice({ kind: 'success', text: `账套“${book.name}”已创建，可以导入流水。` });
              });
            }}
          />
        </Suspense>
      )}
      {modal === 'access' && me?.permissions.manage_firm && (
        <Suspense
          fallback={
            <div className="loading-block" role="status">
              <Spinner />
              正在读取权限管理…
            </div>
          }
        >
          <AccessManagement
            session={session}
            scope={workspaceRoute}
            onClose={() => setModal(null)}
            onChanged={async () => {
              await initialize();
            }}
          />
        </Suspense>
      )}
      {modal === 'import' && detail && (
        <Suspense
          fallback={
            <div className="loading-block" role="status">
              <Spinner />
              正在打开详情…
            </div>
          }
        >
          {' '}
          <ChineseImportWizard
            key={session.scope_key + ':' + detail.book.id}
            session={session}
            book={detail.book}
            onBusyChange={changeBusinessBusy}
            onClose={() => setModal(null)}
            onImported={async (result) => {
              const id = detail.book.id;
              try {
                await refresh(id);
                if (sessionScope.current !== session.scope_key) return;
                setModal(null);
                bookWorkspace.setStatementImport({ ...result, scopeKey: session.scope_key });
                setListTab('sources');
                setNotice({
                  kind: 'success',
                  text: `成功导入 ${result.imported} 条流水，跳过 ${result.duplicates} 条重复记录。`,
                });
              } finally {
                setBusinessBusy(false);
              }
            }}
          />
        </Suspense>
      )}
      {taskDialogs}
      {modal === 'help' && (
        <Modal
          title="从可靠的第一笔账开始"
          subtitle={
            session.mode === 'local' ? '当前版本 · 本地辅助记账验证' : '当前版本 · 企业试点辅助记账'
          }
          onClose={() => setModal(null)}
        >
          <Suspense fallback={<p role="status">正在读取操作说明…</p>}>
            <AccountingHelp
              local={session.mode === 'local'}
              profile={profile}
              onDone={() => setModal(null)}
            />
          </Suspense>
        </Modal>
      )}
    </DeskShell>
  );
}

function DeskShell({
  session,
  shareBooks,
  visit,
  className,
  children,
}: {
  session: Session;
  shareBooks: boolean;
  visit: string;
  className: string;
  children: React.ReactNode;
}) {
  const books = useBookChoices(session, shareBooks, visit);
  const scope = JSON.stringify([session.scope_key, visit]);
  const [selection, setSelection] = useState<{ scope: string; id: string }>();
  const selectForImport = useCallback(
    (id: string | undefined) => {
      setSelection((old) =>
        id === undefined ? (old?.scope === scope ? undefined : old) : { scope, id },
      );
    },
    [scope],
  );
  return (
    <ImportBooks.Provider
      value={
        shareBooks
          ? {
              ...books,
              selectForImport,
              selectedId: selection?.scope === scope ? selection.id : undefined,
            }
          : null
      }
    >
      <div className={className}>{children}</div>
    </ImportBooks.Provider>
  );
}
