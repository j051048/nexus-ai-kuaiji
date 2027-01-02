import { useCallback, useEffect, useRef, useState } from 'react';
import {
  ArrowDownLeft,
  ArrowRight,
  ArrowUpRight,
  Building2,
  CheckCircle2,
  ChevronRight,
  ClipboardCheck,
  Download,
  FileText,
  FolderOpen,
  LoaderCircle,
  Paperclip,
  Plus,
  Receipt,
  RotateCcw,
  Send,
  ShieldCheck,
  TriangleAlert,
  Upload,
  X,
} from 'lucide-react';
import { api, apiBlob, ApiError, errorMessage } from './api';
import { attachmentForm, prepareDirectUpload } from './upload-client';
import { formatMoney } from './csv';
import { directUploadLimitLabel } from './transport-limits';
import {
  BUSINESS_CATEGORIES,
  BUSINESS_TEMPLATES,
  initialBusinessScope,
  validateAttachment,
} from './business-forms';
import type {
  BusinessContext,
  BusinessEvent,
  BusinessPayload,
  BusinessScope,
  BusinessStatus,
  BusinessTemplate,
} from './business-types';
import type { Book, Pagination, Session } from './types';
import { BusinessOrganization } from './BusinessOrganization';
import { BusinessPreparation } from './BusinessPreparation';
import { BusinessContextCard, type BusinessFocusTarget } from './BusinessContextCard';
import { useBusinessTaskMemory } from './useBusinessTaskMemory';
import type { TaskMemory } from './business-task-memory';
import { IntelligencePanel } from './IntelligencePanel';
import { QueueBatchDialog } from './QueueBatchDialog';
import { IntakeWizard } from './IntakeWizard';
import { ReturnedBusinessNotice } from './ReturnedBusinessNotice';
import { WorkflowGuide } from './WorkflowGuide';
import { businessGuidance, businessHandoffNotice, businessStatusLabel } from './business-guidance';
import { BusinessRecordLinks } from './BusinessRecordLinks';
import { BusinessOriginalPreview } from './BusinessOriginalPreview';
import { TermHelp } from './TermHelp';
import { businessListEmpty, readRecovery, type ReadRecovery } from './workspace-recovery';
import { assertBusinessSelection, nextBusinessItem } from './business-selection';
import { parseOaRef } from './fsc-triage';
import './intake.css';
import './business-record.css';
import './workspace-help.css';
import './review-focus.css';

const statusLabels: Record<BusinessStatus, string> = {
  draft: '草稿',
  submitted: '待审批 / 会计接收',
  department_approved: '待财务核验',
  finance_approved: '待交接会计',
  handed_off: '已交接会计',
  returned: '已退回',
};
const scopeLabels: Record<BusinessScope, string> = {
  own: '本人事项',
  department: '部门审批',
  company: '企业财务',
  accounting: '会计接收',
};
const actionLabels: Record<string, string> = {
  department: '部门审批',
  finance: '财务核验',
  handoff: '交接会计',
  return: '退回修改',
  submitted: '提交审批',
  submit: '提交审批',
};
const encoded = encodeURIComponent;
function Spinner() {
  return <LoaderCircle className="spinner" size={16} />;
}
function Empty({ title, text }: { title: string; text: string }) {
  return (
    <div className="empty-state">
      <div className="empty-icon">
        <FolderOpen size={26} />
      </div>
      <strong>{title}</strong>
      <p>{text}</p>
    </div>
  );
}
type CompanyBook = Pick<
  Book,
  'id' | 'name' | 'period' | 'period_status' | 'company_id' | 'permissions'
>;
type CompanyBooksPage = { books: CompanyBook[]; pagination: Pagination };

export function BusinessWorkspace({
  session,
  onBusyChange,
  onOpenDraft,
  onOpenBatch,
  onOpenCase,
  onOpenRevision,
  onSelectEvent,
  initialEventId = '',
  initialIntakeId = '',
  initialTemplate,
  initialNew = false,
  initialCompanyId = '',
  initialPeriod = '',
}: {
  session: Session;
  books: Book[];
  onBusyChange: (busy: boolean) => void;
  onOpenDraft: (bookId: string, draftId: string) => void;
  onOpenBatch?: (batchId: string) => void;
  onOpenCase?: (target: { eventId: string; title: string }) => void;
  initialEventId?: string;
  onOpenRevision?: (eventId: string, scope?: { companyId: string; period: string }) => void;
  onSelectEvent?: (eventId: string) => void;
  initialIntakeId?: string;
  initialTemplate?: BusinessTemplate;
  initialNew?: boolean;
  initialCompanyId?: string;
  initialPeriod?: string;
}) {
  const [context, setContext] = useState<BusinessContext | null>(null);
  const [contextAttempt, setContextAttempt] = useState(0);
  const [scope, setScope] = useState<BusinessScope>('own');
  const originalsFocus = useRef<HTMLDivElement>(null);
  const actionsFocus = useRef<HTMLDivElement>(null);
  const differencesFocus = useRef<HTMLDivElement>(null);
  const [companyId, setCompanyId] = useState(initialCompanyId);
  const [status, setStatus] = useState('');
  const [events, setEvents] = useState<BusinessEvent[]>([]);
  const [total, setTotal] = useState<number | null>(null);
  const [offset, setOffset] = useState(0);
  const [restoredPeriod, setRestoredPeriod] = useState('');
  const listPeriod = initialPeriod || restoredPeriod;
  const [selected, setSelected] = useState<BusinessEvent | null>(null);
  const [revokedPreview, setRevokedPreview] = useState(false);
  const [loading, setLoading] = useState(true);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailFailure, setDetailFailure] = useState<{ id: string; message: string } | null>(null);
  const [operationBusy, setBusy] = useState('');
  const [intelligenceBusy, setIntelligenceBusy] = useState(false);
  const busy = operationBusy || (intelligenceBusy ? 'intelligence' : '');
  const [error, setError] = useState('');
  const [listHint, setListHint] = useState<ReadRecovery | null>(null);
  const emptyGuide = businessListEmpty(scope, status);
  const [notice, setNotice] = useState('');
  const [completedEvent, setCompletedEvent] = useState('');
  const syncedSelection = useRef('');
  const direct = useRef<{ id: string; epoch: number; response: Promise<BusinessEvent> } | null>(
    null,
  );
  const [editEvent, setEditEvent] = useState<BusinessEvent | null>(null);
  const [intakeOpen, setIntakeOpen] = useState(false);
  const defaultScopeSet = useRef(false);
  const [organizationOpen, setOrganizationOpen] = useState(false);
  const [batchOpen, setBatchOpen] = useState(false);
  const [returnReason, setReturnReason] = useState('');
  const [handoffBookId, setHandoffBookId] = useState('');
  const [companyBooks, setCompanyBooks] = useState<{
    target: string;
    books: CompanyBook[];
    pagination: Pagination | null;
  }>({ target: '', books: [], pagination: null });
  const [booksLoading, setBooksLoading] = useState(false);
  const [booksError, setBooksError] = useState('');
  const lock = useRef(false);
  const active = useRef(true);
  const selectionEpoch = useRef(0);
  const listEpoch = useRef(0);
  const booksEpoch = useRef(0);
  const taskMemory = useBusinessTaskMemory(session, selected, { scope, status, offset });
  const resumeFocus = useRef<BusinessFocusTarget | null>(null);
  const [evidenceRevision, setEvidenceRevision] = useState(0);
  const attachmentInput = useRef<HTMLInputElement>(null);
  const handoffKey = useRef<{ eventId: string; bookId: string; key: string } | null>(null);
  const changeOrganizationBusy = useCallback(
    (value: boolean) => setBusy(value ? 'organization' : ''),
    [],
  );
  const changeIntelligenceBusy = useCallback((value: boolean) => setIntelligenceBusy(value), []);
  // The accounting workbench is paged; its current page is never an authority
  // for a selected business item's available books or existing draft mapping.
  const bookCompanyId = selected?.company_id ?? '';
  const bookPeriod = selected?.payload.occurred_on.slice(0, 7) ?? '';
  const booksTarget =
    selected && (selected.permissions.handoff || selected.mapping)
      ? `${session.scope_key}:${selected.id}:${selected.version}:${bookCompanyId}:${bookPeriod}`
      : '';
  const booksTargetRef = useRef(booksTarget);
  booksTargetRef.current = booksTarget;

  useEffect(() => {
    onBusyChange(!!busy);
    return () => onBusyChange(false);
  }, [busy, onBusyChange]);
  useEffect(() => {
    active.current = true;
    return () => {
      active.current = false;
      selectionEpoch.current += 1;
    };
  }, [session.scope_key]);
  useEffect(() => {
    setRevokedPreview(false);
    const revoke = (event: Event) => {
      if ((event as CustomEvent).detail !== session.scope_key) return;
      selectionEpoch.current += 1;
      listEpoch.current += 1;
      setSelected(null);
      setRevokedPreview(true);
      direct.current = null;
      setEvents([]);
      setTotal(null);
      setCompanyBooks({ target: '', books: [], pagination: null });
      setHandoffBookId('');
      setDetailLoading(false);
      setError('授权已变化，已清空事项资料。请重新确认权限后再办理。');
    };
    window.addEventListener('accounting:forbidden', revoke);
    window.addEventListener('accounting:unauthorized', revoke);
    return () => {
      window.removeEventListener('accounting:forbidden', revoke);
      window.removeEventListener('accounting:unauthorized', revoke);
    };
  }, [session.scope_key]);
  useEffect(() => {
    if (selected && resumeFocus.current) {
      const target = resumeFocus.current;
      resumeFocus.current = null;
      focusBusinessSection(target);
    }
  }, [selected]);
  const loadCompanyBooks = useCallback(
    async (append = false, signal?: AbortSignal) => {
      if (!booksTarget) return;
      const epoch = ++booksEpoch.current;
      const nextOffset =
        append && companyBooks.target === booksTarget && companyBooks.pagination
          ? companyBooks.pagination.offset + companyBooks.pagination.limit
          : 0;
      const current = () =>
        !signal?.aborted &&
        active.current &&
        booksEpoch.current === epoch &&
        booksTargetRef.current === booksTarget;
      setBooksLoading(true);
      setBooksError('');
      try {
        const query = new URLSearchParams({
          period: bookPeriod,
          limit: '100',
          offset: String(nextOffset),
        });
        const result = await api<CompanyBooksPage>(
          `/companies/${encoded(bookCompanyId)}/books?${query}`,
          session,
          { signal },
        );
        if (!current()) return;
        setCompanyBooks((previous) => {
          const rows =
            append && previous.target === booksTarget
              ? [...previous.books, ...result.books]
              : result.books;
          return {
            target: booksTarget,
            books: [...new Map(rows.map((book) => [book.id, book])).values()],
            pagination: result.pagination,
          };
        });
      } catch (failure) {
        if (!current()) return;
        setBooksError(errorMessage(failure));
        if (failure instanceof ApiError && [401, 403, 404].includes(failure.status)) {
          setCompanyBooks({ target: booksTarget, books: [], pagination: null });
          setHandoffBookId('');
        }
      } finally {
        if (current()) setBooksLoading(false);
      }
    },
    [session, booksTarget, bookCompanyId, bookPeriod, companyBooks.target, companyBooks.pagination],
  );
  // Only selection/scope changes start this first page. A later page is an
  // explicit request, so a newly stored pagination cursor does not reset it.
  const loadCompanyBooksRef = useRef(loadCompanyBooks);
  loadCompanyBooksRef.current = loadCompanyBooks;
  useEffect(() => {
    const controller = new AbortController();
    booksEpoch.current += 1;
    setCompanyBooks({ target: booksTarget, books: [], pagination: null });
    setHandoffBookId('');
    setBooksError('');
    setBooksLoading(false);
    if (booksTarget) void loadCompanyBooksRef.current(false, controller.signal);
    return () => {
      controller.abort();
      booksEpoch.current += 1;
    };
  }, [booksTarget]);
  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError('');
    setListHint(null);
    // The event endpoint checks its own authorization. Do not render a prefetched
    // response until the matching session context succeeds.
    if (initialEventId && !context) {
      const response = api<BusinessEvent>(`/business/events/${encoded(initialEventId)}`, session, {
        signal: controller.signal,
      });
      direct.current = { id: initialEventId, epoch: selectionEpoch.current, response };
      void response.catch(() => undefined); // openEvent owns the error display
    }
    void api<BusinessContext>('/business/context', session, { signal: controller.signal })
      .then((data) => {
        if (!controller.signal.aborted) {
          if (!defaultScopeSet.current) {
            defaultScopeSet.current = true;
            const next =
              initialIntakeId || initialNew ? 'own' : initialBusinessScope(data, initialCompanyId);
            setScope(next);
            setStatus(
              initialCompanyId || initialEventId
                ? ''
                : next === 'company'
                  ? 'department_approved'
                  : next === 'department'
                    ? 'submitted'
                    : '',
            );
          }
          setContext(data);
        }
      })
      .catch((failure) => {
        if (!controller.signal.aborted) {
          setError(errorMessage(failure));
          setListHint(readRecovery(failure));
          setLoading(false);
        }
      });
    return () => controller.abort();
  }, [session, contextAttempt]);
  useEffect(() => {
    if (context && (initialIntakeId || initialNew)) {
      setScope('own');
      setStatus('');
      setIntakeOpen(true);
    }
  }, [context, initialIntakeId, initialNew]);

  const loadList = useCallback(
    async (signal?: AbortSignal) => {
      if (!context) return;
      const epoch = ++listEpoch.current;
      setLoading(true);
      setTotal(null);
      setError('');
      setListHint(null);
      const query = new URLSearchParams({ scope, limit: '50', offset: String(offset) });
      if (companyId) query.set('company_id', companyId);
      if (status) query.set('status', status);
      if (listPeriod) query.set('period', listPeriod);
      try {
        const result = await api<{ events: BusinessEvent[]; total: number }>(
          `/business/events?${query}`,
          session,
          { signal },
        );
        if (signal?.aborted || !active.current || epoch !== listEpoch.current) return;
        result.events.forEach((event) =>
          assertBusinessSelection(event, {
            id: event.id,
            firmId: session.firm_id,
            companyId,
            period: listPeriod,
          }),
        );
        setEvents(result.events);
        setTotal(result.total);
      } catch (failure) {
        if (!signal?.aborted && active.current && epoch === listEpoch.current) {
          setEvents([]);
          setTotal(null);
          setError(errorMessage(failure));
          setListHint(readRecovery(failure));
        }
      } finally {
        if (!signal?.aborted && active.current && epoch === listEpoch.current) setLoading(false);
      }
    },
    [context, session, scope, companyId, listPeriod, status, offset],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadList(controller.signal);
    return () => controller.abort();
  }, [loadList]);
  useEffect(() => {
    if (!initialEventId || !context) return;
    if (syncedSelection.current === initialEventId) {
      syncedSelection.current = '';
      return;
    }
    setScope(initialBusinessScope(context, initialCompanyId));
    const prefetched = direct.current;
    direct.current = null;
    void openEvent(
      initialEventId,
      undefined,
      prefetched?.id === initialEventId && prefetched.epoch === selectionEpoch.current
        ? prefetched.response
        : undefined,
    );
  }, [initialEventId, context, initialCompanyId]);

  function changeScope(next: BusinessScope) {
    if (busy || next === scope) return;
    listEpoch.current += 1;
    selectionEpoch.current += 1;
    setSelected(null);
    setDetailFailure(null);
    setDetailLoading(false);
    setEvents([]);
    setScope(next);
    setStatus(
      next === 'company' ? 'department_approved' : next === 'department' ? 'submitted' : '',
    );
    setCompanyId('');
    setRestoredPeriod('');
    setOffset(0);
    setError('');
    setNotice('');
  }
  function changeFilter(kind: 'company' | 'status', value: string) {
    if (busy || (kind === 'company' ? companyId : status) === value) return;
    listEpoch.current += 1;
    selectionEpoch.current += 1;
    setSelected(null);
    setDetailFailure(null);
    setDetailLoading(false);
    setEvents([]);
    setOffset(0);
    setError('');
    setNotice('');
    if (kind === 'company') {
      setCompanyId(value);
      setRestoredPeriod('');
    } else setStatus(value);
  }
  async function openEvent(id: string, resume?: TaskMemory, prefetched?: Promise<BusinessEvent>) {
    if (busy) return;
    const epoch = ++selectionEpoch.current;
    setSelected(null);
    setRevokedPreview(false);
    setDetailLoading(true);
    setDetailFailure(null);
    setCompletedEvent('');
    setError('');
    setNotice('');
    setReturnReason('');
    setHandoffBookId('');
    try {
      const result = await (prefetched ??
        api<BusinessEvent>(`/business/events/${encoded(id)}`, session));
      if (active.current && epoch === selectionEpoch.current) {
        const listed = events.find((event) => event.id === id);
        setSelected(
          assertBusinessSelection(result, {
            id,
            firmId: session.firm_id,
            companyId: resume?.companyId || listed?.company_id || companyId,
            period: resume?.period || listPeriod,
            version: resume?.version ?? listed?.version,
          }),
        );
        if (resume) {
          setScope(context?.scopes[resume.scope] || resume.scope === 'own' ? resume.scope : 'own');
          setCompanyId(resume.companyId);
          setRestoredPeriod(resume.period);
          setStatus(resume.status);
          setOffset(resume.offset);
          resumeFocus.current = resume.focus;
          taskMemory.consumed();
        }
        if (onSelectEvent && id !== initialEventId) {
          syncedSelection.current = id;
          onSelectEvent(id);
        }
      }
    } catch (failure) {
      if (
        active.current &&
        epoch === selectionEpoch.current &&
        !(failure instanceof DOMException && failure.name === 'AbortError')
      ) {
        if (resume) taskMemory.forget();
        setDetailFailure({ id, message: errorMessage(failure) });
        setListHint(readRecovery(failure));
      }
    } finally {
      if (active.current && epoch === selectionEpoch.current) setDetailLoading(false);
    }
  }
  async function run(
    name: string,
    action: () => Promise<BusinessEvent | void>,
    success: string | ((result: BusinessEvent | void) => string),
  ) {
    if (lock.current) return;
    lock.current = true;
    setBusy(name);
    setError('');
    setListHint(null);
    setNotice('');
    setCompletedEvent('');
    const epoch = selectionEpoch.current;
    try {
      const result = await action();
      if (!active.current || epoch !== selectionEpoch.current) return;
      if (result)
        setSelected(
          assertBusinessSelection(result, {
            id: selected?.id ?? result.id,
            firmId: session.firm_id,
            companyId: selected?.company_id ?? companyId,
            version: selected?.version,
          }),
        );
      setNotice(typeof success === 'function' ? success(result) : success);
      if (
        selected &&
        ['department-approve', 'finance-approve', 'return', 'handoff'].includes(name)
      ) {
        setCompletedEvent(selected.id);
      }
      await loadList();
    } catch (failure) {
      if (
        !active.current ||
        epoch !== selectionEpoch.current ||
        (failure instanceof DOMException && failure.name === 'AbortError')
      )
        return;
      let message = errorMessage(failure);
      const uncertain =
        failure instanceof TypeError ||
        (failure instanceof ApiError && [409, 503].includes(failure.status));
      if (uncertain && name !== 'download') {
        if (selected) {
          try {
            const latest = await api<BusinessEvent>(
              `/business/events/${encoded(selected.id)}`,
              session,
            );
            if (!active.current || epoch !== selectionEpoch.current) return;
            setSelected(
              assertBusinessSelection(latest, {
                id: selected.id,
                firmId: session.firm_id,
                companyId: selected.company_id,
                version: selected.version,
              }),
            );
            await loadList();
            message +=
              name === 'save'
                ? ' 已重新读取最新事项；请关闭表单，重新打开后核对再修改。'
                : ' 已重新读取最新事项，请核对当前状态与附件。';
          } catch {
            if (!active.current || epoch !== selectionEpoch.current) return;
            message += ' 最新状态暂未读取成功，请刷新列表并重新点选事项。';
          }
        } else {
          await loadList();
          message +=
            ' 保存结果未返回时，可关闭表单查看本人事项。同样内容再次保存会使用同一请求编号。';
        }
      }
      if (active.current && epoch === selectionEpoch.current) setError(message);
    } finally {
      if (active.current) {
        lock.current = false;
        setBusy('');
      }
    }
  }
  async function transition(
    action: 'submit' | 'department-approve' | 'finance-approve' | 'return',
  ) {
    if (!selected) return;
    await run(
      action,
      () =>
        api<BusinessEvent>(`/business/events/${encoded(selected.id)}/${action}`, session, {
          method: 'POST',
          body: {
            expected_version: selected.version,
            ...(action === 'return' ? { reason: returnReason.trim() } : {}),
          },
        }),
      action === 'submit'
        ? selected?.submission_mode === 'direct'
          ? '资料已提交，等待授权会计接收。'
          : '事项已提交，等待部门审批。'
        : action === 'department-approve'
          ? '部门审批已通过，交由企业财务核验。'
          : action === 'finance-approve'
            ? '财务核验已通过，可交接到账套。'
            : '事项已退回，申请人可修改后重新提交。',
    );
  }
  async function uploadAttachment(file?: File) {
    if (!file || !selected) return;
    const validation = validateAttachment(
      file,
      selected.attachments.length,
      selected.attachments.reduce((sum, attachment) => sum + attachment.size_bytes, 0),
    );
    if (validation) {
      setError(validation);
      return;
    }
    await run(
      'upload',
      async () => {
        const direct = await prepareDirectUpload(session, file, 'event_attachment');
        const data = attachmentForm(file, direct);
        return await api<BusinessEvent>(
          `/business/events/${encoded(selected.id)}/attachments?expected_version=${selected.version}`,
          session,
          { method: 'POST', body: data },
        );
      },
      '附件已上传并保存原始文件，请核对后提交。',
    );
    if (attachmentInput.current) attachmentInput.current.value = '';
  }
  async function downloadAttachment(id: string, filename: string) {
    await run(
      'download',
      async () => {
        const blob = await apiBlob(`/business/attachments/${encoded(id)}/content`, session);
        if (!active.current) return;
        const url = URL.createObjectURL(blob);
        const link = document.createElement('a');
        link.href = url;
        link.download = filename;
        link.click();
        URL.revokeObjectURL(url);
      },
      '原始附件已下载。',
    );
  }
  const currentBooks = companyBooks.target === booksTarget ? companyBooks.books : [];
  const booksReady = companyBooks.target === booksTarget && companyBooks.pagination !== null;
  const currentBooksError = companyBooks.target === booksTarget ? booksError : '';
  const booksHaveMore = companyBooks.target === booksTarget && !!companyBooks.pagination?.has_more;
  const eligibleBooks = currentBooks.filter(
    (book) =>
      book.company_id === bookCompanyId &&
      book.permissions.edit &&
      book.period_status === 'open' &&
      book.period === bookPeriod,
  );
  const mappedBook = currentBooks.find((book) => book.id === selected?.mapping?.book_id);
  const visibleCompanies = context?.companies.filter((company) =>
    scope === 'own'
      ? company.can_submit
      : scope === 'department'
        ? company.approver_department_ids.length > 0
        : scope === 'company'
          ? company.can_finance
          : !!company.ledger_available,
  );
  async function handoff() {
    if (!selected || booksLoading || !eligibleBooks.some((book) => book.id === handoffBookId))
      return;
    if (handoffKey.current?.eventId !== selected.id || handoffKey.current.bookId !== handoffBookId)
      handoffKey.current = {
        eventId: selected.id,
        bookId: handoffBookId,
        key: crypto.randomUUID(),
      };
    const key = handoffKey.current.key;
    await run(
      'handoff',
      async () => {
        const result = await api<{ event: BusinessEvent }>(
          `/business/events/${encoded(selected.id)}/handoff`,
          session,
          {
            method: 'POST',
            body: {
              expected_version: selected.version,
              book_id: handoffBookId,
              idempotency_key: key,
            },
          },
        );
        return result.event;
      },
      businessHandoffNotice,
    );
  }
  async function reloadContext() {
    const result = await api<BusinessContext>('/business/context', session);
    if (active.current) setContext(result);
  }
  async function refreshSelected(fresh?: BusinessEvent) {
    if (!selected) return;
    const epoch = selectionEpoch.current;
    const result =
      fresh ?? (await api<BusinessEvent>(`/business/events/${encoded(selected.id)}`, session));
    if (active.current && epoch === selectionEpoch.current) {
      setSelected(
        assertBusinessSelection(result, {
          id: selected.id,
          firmId: session.firm_id,
          companyId: selected.company_id,
          version: selected.version,
        }),
      );
      setEvidenceRevision((revision) => revision + 1);
      await loadList();
    }
  }

  const financeFocus =
    scope === 'company' ||
    (!!selected &&
      !!context?.companies.some(
        (company) => company.id === selected.company_id && company.can_finance,
      ));
  const nextItem =
    selected && completedEvent === selected.id && notice && !loading && !error && !detailFailure
      ? nextBusinessItem(events, selected, scope)
      : undefined;
  function focusBusinessSection(target: BusinessFocusTarget, issueCode?: string) {
    taskMemory.remember(target);
    const section =
      target === 'originals'
        ? originalsFocus.current
        : target === 'differences'
          ? differencesFocus.current
          : actionsFocus.current;
    const finding = issueCode
      ? Array.from(section?.querySelectorAll<HTMLElement>('[data-finding-code]') ?? []).find(
          (element) => element.dataset.findingCode === issueCode,
        )
      : undefined;
    const element = finding ?? section;
    element?.scrollIntoView({ block: 'start', behavior: 'auto' });
    element?.focus({ preventScroll: true });
  }
  // A selected record replaces the list on phones. Keep feedback beside the
  // active operation instead of rendering it inside the hidden list panel.
  const operationFeedback = (
    <>
      {(detailFailure || error) && (
        <div className="inline-error" role="alert">
          <TriangleAlert size={16} />
          <div>
            <p>{detailFailure?.message || error}</p>
            {listHint && <p className="workspace-recovery-next">{listHint.next}</p>}
            {(!listHint || listHint.action === 'reload') && (
              <button
                className="text-button"
                type="button"
                disabled={!!busy || loading}
                onClick={() => {
                  if (detailFailure) void openEvent(detailFailure.id);
                  else if (context) void loadList();
                  else setContextAttempt((attempt) => attempt + 1);
                }}
              >
                {detailFailure ? '重新读取此事项' : context ? '刷新列表' : '重新读取业务范围'}
              </button>
            )}
          </div>
        </div>
      )}
      {notice && (
        <p className="business-notice" role="status">
          <CheckCircle2 size={16} />
          {notice}
        </p>
      )}
      {nextItem && (
        <button
          className="button secondary"
          type="button"
          disabled={!!busy}
          onClick={() => void openEvent(nextItem.id)}
        >
          继续处理本企业下一件
        </button>
      )}
    </>
  );
  const currentGuide = selected && selected.status !== 'returned' && (
    <WorkflowGuide
      compact={financeFocus}
      collapsed={financeFocus}
      detailsLabel="查看核验步骤与说明"
      label="事项办理引导"
      guide={businessGuidance(selected, {
        busy: !!busy,
        error,
        booksLoading,
        booksError: currentBooksError,
        booksReady,
        hasEligibleBook: eligibleBooks.length > 0,
        selectedBookEligible: eligibleBooks.some((book) => book.id === handoffBookId),
      })}
    />
  );
  return (
    <main className={`business-workspace ${financeFocus ? 'business-finance-focus' : ''}`}>
      <section className="page-heading">
        <div>
          {!financeFocus && <p className="eyebrow">业务协同 · 凭据留痕</p>}
          <h1>{financeFocus ? '财务核验' : '从业务发生，到有据可记。'}</h1>
          <p className="page-description">
            {financeFocus
              ? '核对原件与业务信息，再交给会计。'
              : '员工录入，部门审批，财务核验，再交给会计复核。'}
          </p>
        </div>
        <div className="business-heading-actions">
          {context?.companies.some((company) => company.can_manage_approvers) && (
            <button
              className="button secondary"
              type="button"
              disabled={!!busy}
              onClick={() => setOrganizationOpen(true)}
            >
              <Building2 size={16} />
              部门与企业设置
            </button>
          )}
          <button
            className={financeFocus ? 'button secondary' : 'button primary'}
            type="button"
            disabled={!!busy || !context?.companies.some((company) => company.can_submit)}
            onClick={() => {
              setIntakeOpen(true);
              setError('');
            }}
          >
            <Plus size={16} />
            录入业务事项
          </button>
        </div>
      </section>
      {taskMemory.bookmark &&
        (!initialEventId || initialEventId === taskMemory.bookmark.eventId) &&
        (!initialCompanyId || initialCompanyId === taskMemory.bookmark.companyId) &&
        (!initialPeriod || initialPeriod === taskMemory.bookmark.period) && (
          <div className="business-task-resume" role="region" aria-label="继续办理">
            <span>可回到上次停留的位置，继续时会重新读取当前资料。</span>
            <button
              type="button"
              className="button secondary small"
              disabled={!!busy || !context || detailLoading}
              onClick={() => void openEvent(taskMemory.bookmark!.eventId, taskMemory.bookmark!)}
            >
              继续上次办理
            </button>
            <button type="button" className="text-button" onClick={taskMemory.forget}>
              清除记录
            </button>
          </div>
        )}
      {!financeFocus && (
        <section className="business-intro">
          <div>
            <Receipt size={22} />
            <p>
              每件事项，保留业务全貌。<span>3 个通用模板 · 原始附件 · 分级审批 · 可追溯凭证</span>
            </p>
          </div>
          <p>
            <ShieldCheck size={15} />
            仅显示当前账号获授权的范围
          </p>
        </section>
      )}
      {listPeriod && (
        <p className="field-help" role="status">
          当前按 {listPeriod} 的业务发生月份筛选。可从客户月度进度切换月份。
        </p>
      )}
      <div className={`business-grid ${selected || detailLoading ? 'mobile-detail' : ''}`}>
        <section className="panel business-list-panel">
          <div className="list-tabs">
            <div role="tablist" aria-label="业务事项范围">
              {(['own', 'department', 'company', 'accounting'] as BusinessScope[])
                .filter((value) => value === 'own' || context?.scopes[value])
                .map((value) => (
                  <button
                    key={value}
                    type="button"
                    role="tab"
                    disabled={!!busy}
                    aria-selected={scope === value}
                    className={scope === value ? 'active' : ''}
                    onClick={() => changeScope(value)}
                  >
                    {scopeLabels[value]}
                  </button>
                ))}
            </div>
          </div>
          {events.some((event) => event.permissions.process_intelligence) && (
            <div className="business-batch-toolbar">
              <span>本页已上传附件可按企业批量识别</span>
              <button
                type="button"
                className="button secondary small"
                disabled={
                  !!busy ||
                  loading ||
                  !events.some(
                    (event) => event.permissions.process_intelligence && event.attachments.length,
                  )
                }
                onClick={() => setBatchOpen(true)}
              >
                <Receipt size={14} />
                批量识别本页票据
              </button>
            </div>
          )}
          <div className="business-filters">
            <label>
              <span>客户企业</span>
              <select
                aria-label="筛选业务事项企业"
                value={companyId}
                disabled={!!busy}
                onChange={(event) => changeFilter('company', event.target.value)}
              >
                <option value="">全部获授权企业</option>
                {visibleCompanies?.map((company) => (
                  <option value={company.id} key={company.id}>
                    {company.name}
                  </option>
                ))}
              </select>
            </label>
            <label>
              <span>处理状态</span>
              <select
                aria-label="筛选业务事项状态"
                value={status}
                disabled={!!busy}
                onChange={(event) => changeFilter('status', event.target.value)}
              >
                <option value="">全部状态</option>
                {Object.entries(statusLabels).map(([value, label]) => (
                  <option value={value} key={value}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
          </div>
          {!selected && operationFeedback}
          {loading ? (
            <div className="loading-block">
              <Spinner />
              正在载入业务事项…
            </div>
          ) : events.length ? (
            <div className="business-event-list">
              {events.map((event) => (
                <button
                  key={event.id}
                  type="button"
                  className={`business-event-row ${selected?.id === event.id ? 'selected' : ''}`}
                  disabled={!!busy}
                  onClick={() => void openEvent(event.id)}
                >
                  <span className={`source-direction ${event.payload.direction}`}>
                    {event.payload.direction === 'income' ? (
                      <ArrowDownLeft size={19} />
                    ) : (
                      <ArrowUpRight size={19} />
                    )}
                  </span>
                  <span className="business-event-title">
                    <strong>{event.payload.description}</strong>
                    <span>
                      {event.company_name ??
                        context?.companies.find((company) => company.id === event.company_id)
                          ?.name}{' '}
                      · {event.payload.occurred_on}
                    </span>
                    <small>
                      {
                        BUSINESS_TEMPLATES.find((template) => template.id === event.template_id)
                          ?.name
                      }{' '}
                      · {event.applicant_name || '申请人'}
                    </small>
                  </span>
                  <span className="business-event-summary">
                    <strong>{formatMoney(event.payload.amount)}</strong>
                    <span className={`badge business-status ${event.status}`}>
                      {businessStatusLabel(event)}
                    </span>
                  </span>
                  <ChevronRight size={15} />
                </button>
              ))}
            </div>
          ) : !error ? (
            <>
              <Empty title={emptyGuide.title} text={emptyGuide.text} />
              {emptyGuide.action === 'all-states' && (
                <div className="business-empty-action">
                  <button
                    type="button"
                    className="text-button"
                    disabled={!!busy || loading}
                    onClick={() => changeFilter('status', '')}
                  >
                    查看全部状态
                  </button>
                </div>
              )}
            </>
          ) : null}
          <div className="business-pagination">
            <span>
              {total === null
                ? '事项数量暂不可用'
                : `${total} 件事项${total > 0 ? ` · 第 ${Math.floor(offset / 50) + 1} 页` : ''}`}
            </span>
            <div>
              <button
                className="text-button"
                type="button"
                disabled={!!busy || total === null || offset === 0 || loading}
                onClick={() => {
                  listEpoch.current += 1;
                  selectionEpoch.current += 1;
                  setSelected(null);
                  setDetailLoading(false);
                  setEvents([]);
                  setOffset((value) => Math.max(0, value - 50));
                }}
              >
                上一页
              </button>
              <button
                className="text-button"
                type="button"
                disabled={!!busy || total === null || offset + 50 >= total || loading}
                onClick={() => {
                  listEpoch.current += 1;
                  selectionEpoch.current += 1;
                  setSelected(null);
                  setDetailLoading(false);
                  setEvents([]);
                  setOffset((value) => value + 50);
                }}
              >
                下一页
              </button>
            </div>
          </div>
        </section>
        <aside className="panel business-detail-panel" aria-label="业务事项详情">
          <button
            type="button"
            className="business-mobile-back"
            disabled={!!busy}
            onClick={() => {
              selectionEpoch.current += 1;
              setSelected(null);
              setDetailLoading(false);
            }}
          >
            ← 返回事项列表
          </button>
          <div className="review-panel-header">
            <div className="review-heading">
              <span className="review-icon">
                <ClipboardCheck size={18} />
              </span>
              <div>
                <h2>{financeFocus ? '核验这件事项' : '事项与审批'}</h2>
                {!financeFocus && <p>查看完整业务依据和处理记录</p>}
              </div>
            </div>
            {!financeFocus && <span className="review-step">RECORD</span>}
          </div>
          {detailLoading ? (
            <div className="loading-block">
              <Spinner />
              正在读取事项…
            </div>
          ) : !selected ? (
            revokedPreview ? (
              <section className="inline-evidence" aria-label="同屏原件预览">
                <p className="permission-note" role="alert">
                  当前原件授权已变化，已撤下原件并清空事项资料，请重新核对权限后再读取。
                </p>
              </section>
            ) : (
              <Empty title="选择一件业务事项" text="申请信息、附件与审批依据将在这里展示。" />
            )
          ) : (
            <div className="business-detail-content">
              <div className="business-detail-title">
                <span className={`badge business-status ${selected.status}`}>
                  {businessStatusLabel(selected)}
                </span>
                <span>业务事项</span>
                <h3>{selected.payload.description}</h3>
                <p>
                  {selected.company_name ??
                    context?.companies.find((company) => company.id === selected.company_id)
                      ?.name}{' '}
                  · {selected.department_name || '未分配部门'} ·{' '}
                  {selected.applicant_name || '申请人'}
                </p>
              </div>
              <ReturnedBusinessNotice event={selected}>
                {selected.permissions.edit && (
                  <button
                    type="button"
                    className="button primary"
                    disabled={!!busy}
                    onClick={() => setEditEvent(selected)}
                  >
                    修改并重新提交
                  </button>
                )}
              </ReturnedBusinessNotice>
              {!financeFocus && currentGuide}
              <dl className="business-facts">
                <div>
                  <dt>发生日期</dt>
                  <dd>{selected.payload.occurred_on}</dd>
                </div>
                <div>
                  <dt>交易对方</dt>
                  <dd>{selected.payload.counterparty}</dd>
                </div>
                <div>
                  <dt>{selected.payload.direction === 'income' ? '收入金额' : '支出金额'}</dt>
                  <dd className="business-money">¥ {formatMoney(selected.payload.amount)}</dd>
                </div>
                <div>
                  <dt>收付状态</dt>
                  <dd>{selected.payload.payment_status === 'paid' ? '已收付' : '企业待付款'}</dd>
                </div>
                <div>
                  <dt>事项分类</dt>
                  <dd>{BUSINESS_CATEGORIES[selected.payload.category]}</dd>
                </div>
                {selected.payload.purpose && (
                  <div>
                    <dt>业务用途</dt>
                    <dd>{selected.payload.purpose}</dd>
                  </div>
                )}
                {selected.payload.project && (
                  <div>
                    <dt>所属项目</dt>
                    <dd>{selected.payload.project}</dd>
                  </div>
                )}
              </dl>
              {financeFocus && (
                <BusinessContextCard
                  key={`${session.scope_key}:${selected.id}`}
                  session={session}
                  event={selected}
                  busy={!!busy}
                  revision={evidenceRevision}
                  onFocus={focusBusinessSection}
                  onRefresh={() =>
                    void refreshSelected().catch((failure) => {
                      setSelected(null);
                      setError(errorMessage(failure));
                    })
                  }
                />
              )}
              <BusinessRecordLinks
                event={selected}
                book={mappedBook}
                busy={!!busy}
                onOpenDraft={onOpenDraft}
                onOpenRevision={onOpenRevision}
              />
              <div className="business-evidence" ref={originalsFocus} tabIndex={-1}>
                <h4>
                  <Paperclip size={15} />
                  原始附件<span>{selected.attachments.length} / 10</span>
                </h4>
                <BusinessOriginalPreview
                  key={`${session.scope_key}:${selected.id}:${selected.version}`}
                  event={selected}
                  session={session}
                  busy={!!busy}
                />
                {selected.attachments.map((attachment) => (
                  <div className="business-attachment" key={attachment.id}>
                    <FileText size={16} />
                    <div>
                      <strong>{attachment.filename}</strong>
                      <span>
                        {(attachment.size_bytes / 1024).toFixed(0)} KB · 原件留存
                        {attachment.superseded ? ' · 已被补件替代，原件留存' : ''}
                      </span>
                    </div>
                    <button
                      className="icon-button"
                      type="button"
                      disabled={!!busy}
                      aria-label={`下载附件 ${attachment.filename}`}
                      onClick={() => void downloadAttachment(attachment.id, attachment.filename)}
                    >
                      <Download size={16} />
                    </button>
                  </div>
                ))}
                {!selected.attachments.length && (
                  <p className="field-help">至少上传 1 个原始附件后才能提交审批。</p>
                )}
                {selected.permissions.edit && selected.status !== 'returned' && (
                  <>
                    <input
                      ref={attachmentInput}
                      type="file"
                      accept=".xml,application/xml,text/xml,application/pdf,image/png,image/jpeg,image/webp"
                      aria-label="上传业务事项附件"
                      hidden
                      onChange={(event) => void uploadAttachment(event.target.files?.[0])}
                      disabled={!!busy}
                    />
                    <button
                      className="button secondary small"
                      type="button"
                      disabled={!!busy || selected.attachments.length >= 10}
                      onClick={() => attachmentInput.current?.click()}
                    >
                      {busy === 'upload' ? <Spinner /> : <Upload size={14} />}上传原始附件
                    </button>
                    <p className="field-help">
                      数电票 XML / PDF / PNG / JPEG / WebP，每个不超过 {directUploadLimitLabel()}
                      ，总计不超过 50 MB。支持票据识别与交叉核对，审批人仍须核对原件。
                    </p>
                  </>
                )}
              </div>
              {!selected.mapping && (
                <BusinessPreparation
                  compact={financeFocus}
                  session={session}
                  companyId={selected.company_id}
                  occurredOn={selected.payload.occurred_on}
                  version={selected.version}
                  onRecheck={() => void loadCompanyBooks()}
                />
              )}
              <div className="business-checks" ref={differencesFocus} tabIndex={-1}>
                <IntelligencePanel
                  compact={financeFocus}
                  onOpenBatch={onOpenBatch}
                  key={selected.id}
                  session={session}
                  eventId={selected.id}
                  event={selected}
                  externalBusy={!!operationBusy}
                  onBusyChange={changeIntelligenceBusy}
                  onChanged={refreshSelected}
                  onDismiss={() => {
                    selectionEpoch.current += 1;
                    setSelected(null);
                  }}
                />
              </div>
              <div className="business-actions" ref={actionsFocus} tabIndex={-1}>
                {operationFeedback}
                {onOpenCase &&
                  (selected.permissions.finance_approve ||
                    selected.permissions.handoff ||
                    (selected.mapping && mappedBook?.permissions.review)) && (
                    <button
                      type="button"
                      className="button secondary"
                      disabled={!!busy}
                      onClick={() =>
                        onOpenCase({ eventId: selected.id, title: selected.payload.description })
                      }
                    >
                      <TriangleAlert size={14} />
                      指派异常 / 请求补件
                    </button>
                  )}
                {booksTarget && (
                  <div className="business-handoff">
                    {(booksLoading || (!booksReady && !currentBooksError)) && (
                      <p className="field-help">
                        <Spinner />
                        正在读取本企业、本期间的可访问账套…
                      </p>
                    )}
                    {currentBooksError && (
                      <p className="inline-error" role="alert">
                        {currentBooksError}
                        <button
                          type="button"
                          className="text-button"
                          disabled={!!busy || booksLoading}
                          onClick={() => void loadCompanyBooks()}
                        >
                          重新读取事项账套
                        </button>
                      </p>
                    )}
                    {booksHaveMore && (
                      <button
                        type="button"
                        className="button secondary small"
                        disabled={!!busy || booksLoading}
                        onClick={() => void loadCompanyBooks(true)}
                      >
                        读取更多事项账套
                      </button>
                    )}
                  </div>
                )}
                {selected.permissions.edit && (
                  <button
                    type="button"
                    className="button secondary"
                    disabled={!!busy}
                    onClick={() => setEditEvent(selected)}
                  >
                    修改事项
                  </button>
                )}
                {selected.permissions.submit && selected.status !== 'returned' && (
                  <button
                    type="button"
                    className="button primary"
                    disabled={!!busy || !selected.attachments.length}
                    onClick={() => void transition('submit')}
                  >
                    {busy === 'submit' ? <Spinner /> : <Send size={14} />}提交审批
                  </button>
                )}
                {(selected.permissions.department_approve ||
                  selected.permissions.finance_approve) &&
                  (() => {
                    const oa = parseOaRef(selected.payload.description);
                    return (
                      <div className="fsc-oa-check-card" aria-label="原办公审批单核对">
                        <ShieldCheck size={15} aria-hidden="true" />
                        <div>
                          <strong>
                            原办公审批单核对：
                            {oa.oaRef ? oa.oaRef : '未填写单号（请核对下方审批截图）'}
                          </strong>
                          <small>
                            集团采用极简衔接模式：确认原办公系统已签批且票据真实后，下方一键放行即可。
                          </small>
                        </div>
                      </div>
                    );
                  })()}
                {selected.permissions.department_approve && (
                  <button
                    type="button"
                    className="button primary"
                    disabled={!!busy}
                    onClick={() => void transition('department-approve')}
                  >
                    {busy === 'department-approve' ? <Spinner /> : <CheckCircle2 size={14} />}
                    已核对原审批 · 一键放行
                  </button>
                )}
                {selected.permissions.finance_approve && (
                  <div className="business-finance-approve">
                    <button
                      type="button"
                      className="button primary"
                      disabled={!!busy}
                      onClick={() => void transition('finance-approve')}
                    >
                      {busy === 'finance-approve' ? <Spinner /> : <CheckCircle2 size={14} />}
                      财务核验通过
                    </button>
                    <small className="field-help">通过后可在下一步选择账套并移交共享中心</small>
                  </div>
                )}
                {selected.permissions.return && (
                  <details
                    className="business-return"
                    key={`return:${selected.id}`}
                    open={!financeFocus}
                  >
                    <summary>有问题？退回修改</summary>
                    <label className="field-label" htmlFor="return-reason">
                      退回原因
                    </label>
                    <textarea
                      id="return-reason"
                      value={returnReason}
                      onChange={(event) => setReturnReason(event.target.value)}
                      rows={2}
                      maxLength={1000}
                      disabled={!!busy}
                      placeholder="说明需要补充或修正的业务信息"
                    />
                    <button
                      type="button"
                      className="button secondary small"
                      disabled={!!busy || !returnReason.trim()}
                      onClick={() => void transition('return')}
                    >
                      <RotateCcw size={14} />
                      退回修改
                    </button>
                  </details>
                )}
                {selected.permissions.handoff && (
                  <div className="business-handoff">
                    <label className="field-label" htmlFor="handoff-book">
                      交接到账套
                    </label>
                    <select
                      id="handoff-book"
                      value={handoffBookId}
                      disabled={!!busy || booksLoading || !booksReady}
                      onChange={(event) => setHandoffBookId(event.target.value)}
                    >
                      <option value="">选择同企业、同期间的开放账套</option>
                      {eligibleBooks.map((book) => (
                        <option key={book.id} value={book.id}>
                          {book.name} · {book.period}
                        </option>
                      ))}
                    </select>
                    {booksReady && !booksLoading && !currentBooksError && !eligibleBooks.length && (
                      <p className="field-help">
                        {booksHaveMore
                          ? '本页没有可交接账套，可继续读取本企业该期间的账套。'
                          : '尚无可选择的交接账套，请查看上方“交接准备”的具体原因并重新检查。'}
                      </p>
                    )}
                    <button
                      className="button primary"
                      type="button"
                      disabled={
                        !!busy ||
                        booksLoading ||
                        !eligibleBooks.some((book) => book.id === handoffBookId)
                      }
                      onClick={() => void handoff()}
                    >
                      {busy === 'handoff' ? <Spinner /> : <ArrowRight size={15} />}生成凭证草稿
                    </button>
                    <p className="field-help">交接后仍需会计核对科目、金额及凭据，再审核导出。</p>
                  </div>
                )}
              </div>
              {financeFocus && currentGuide}
              {!!selected.actions.length && (
                <details
                  className="business-history"
                  key={`history:${selected.id}`}
                  open={!financeFocus && selected.status !== 'returned'}
                >
                  <summary>查看审批记录</summary>
                  {selected.actions.map((action, index) => (
                    <div key={index}>
                      <span className="small-dot" />
                      <p>
                        <strong>
                          {actionLabels[action.stage] ?? action.stage}
                          {action.decision === 'return'
                            ? ' · 退回'
                            : action.decision === 'approve'
                              ? ' · 通过'
                              : ''}
                        </strong>
                        {action.reason && <span>{action.reason}</span>}
                        <small>
                          {action.created_at &&
                            new Date(action.created_at).toLocaleString('zh-CN', {
                              timeZone: 'Asia/Shanghai',
                              hour12: false,
                            })}
                          {action.submitted_version
                            ? ` · 审核提交版本 ${action.submitted_version}`
                            : ''}
                        </small>
                      </p>
                    </div>
                  ))}
                </details>
              )}
              {!!selected.versions?.length && (
                <details className="business-versions">
                  <summary>查看提交历史与原件校验</summary>
                  {selected.versions.map((version) => (
                    <details key={version.event_version}>
                      <summary>
                        提交版本 {version.event_version}
                        <span>
                          {version.payload.occurred_on} · ¥ {formatMoney(version.payload.amount)}
                        </span>
                      </summary>
                      <p>
                        {version.payload.description}
                        <br />
                        {version.payload.counterparty}
                        <br />
                        {version.payload.purpose || '未补充用途'}
                      </p>
                      <ul>
                        {version.attachment_snapshot.map((attachment) => (
                          <li key={attachment.id}>
                            <span>{attachment.filename}</span>
                            <details className="business-digest-fold">
                              <summary>原件已存证 · 查看校验码</summary>
                              <code>SHA-256 {attachment.sha256}</code>
                            </details>
                          </li>
                        ))}
                      </ul>
                    </details>
                  ))}
                </details>
              )}
              {(selected.permissions.finance_approve || selected.permissions.handoff) && (
                <TermHelp term="draft" />
              )}
            </div>
          )}
        </aside>
      </div>
      <footer className="workspace-footer">
        <span>衡账 · 企业业务协同</span>
        <span>本人录入 / 授权部门审批 / 企业财务核验 / 会计复核</span>
      </footer>
      {batchOpen && (
        <QueueBatchDialog
          session={session}
          events={events}
          initialCompanyId={companyId}
          onClose={() => setBatchOpen(false)}
          onBusyChange={changeOrganizationBusy}
          onCreated={(batch) => {
            setBatchOpen(false);
            setNotice('识别任务已保存，可在票据处理任务查看进度。');
            onOpenBatch?.(batch.id);
          }}
        />
      )}
      {organizationOpen && context && (
        <OrganizationDialog busy={!!busy} onClose={() => setOrganizationOpen(false)}>
          <BusinessOrganization
            session={session}
            companies={context.companies.filter((company) => company.can_manage_approvers)}
            onChanged={reloadContext}
            onBusyChange={changeOrganizationBusy}
          />
        </OrganizationDialog>
      )}
      {intakeOpen && context && (
        <IntakeWizard
          session={session}
          context={context}
          initialDraftId={initialIntakeId}
          initialTemplate={initialTemplate}
          onBusyChange={changeOrganizationBusy}
          onClose={() => setIntakeOpen(false)}
          onCompleted={(event) => {
            setIntakeOpen(false);
            setSelected(event);
            setScope('own');
            setStatus('');
            setNotice(
              event.status === 'submitted'
                ? '事项与附件已提交，等待部门审批。'
                : '事项与附件已保存，可核对后提交。',
            );
            void loadList();
          }}
        />
      )}
      {editEvent && context && (
        <IntakeWizard
          key={editEvent.id}
          session={session}
          context={context}
          initialEvent={editEvent}
          onAccessLost={() => {
            selectionEpoch.current += 1;
            setSelected(null);
          }}
          onBusyChange={changeOrganizationBusy}
          onClose={() => setEditEvent(null)}
          onCompleted={(event) => {
            setEditEvent(null);
            setSelected(event);
            setNotice(
              event.status === 'submitted'
                ? '事项修改已保存并重新提交，等待后续审批。'
                : '事项修改已保存。',
            );
            void loadList();
          }}
        />
      )}
    </main>
  );
}

function OrganizationDialog({
  busy,
  onClose,
  children,
}: {
  busy: boolean;
  onClose: () => void;
  children: React.ReactNode;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    dialog.current?.showModal();
  }, []);
  return (
    <dialog
      ref={dialog}
      className="modal access-modal"
      aria-labelledby="business-organization-title"
      onCancel={(event) => {
        event.preventDefault();
        if (!busy) onClose();
      }}
    >
      <div className="modal-header">
        <div>
          <h2 id="business-organization-title">部门与企业设置</h2>
          <p>管理获授权企业的部门、审批职责与票据处理设置。</p>
        </div>
        <button
          className="icon-button"
          type="button"
          disabled={busy}
          onClick={onClose}
          aria-label="关闭部门审批配置"
        >
          <X size={20} />
        </button>
      </div>
      <div className="access-content">{children}</div>
      <div className="modal-footer">
        <button className="button secondary" type="button" disabled={busy} onClick={onClose}>
          完成
        </button>
      </div>
    </dialog>
  );
}
