import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { VoucherOriginals } from './VoucherOriginals';
import { api, apiBlob, ApiError, errorMessage } from './api';
import { requestConfirm } from './confirm-dialog';
import type { Session } from './types';
const ManualVoucherReviewPanel = lazy(() =>
  import('./ManualVoucherReviewPanel').then((module) => ({
    default: module.ManualVoucherReviewPanel,
  })),
);
const FinanceOperationsPanel = lazy(() =>
  import('./FinanceOperationsPanel').then((module) => ({ default: module.FinanceOperationsPanel })),
);
const CashierPaymentDesk = lazy(() =>
  import('./CashierPaymentDesk').then((module) => ({ default: module.CashierPaymentDesk })),
);
import { AuxiliaryPicker } from './AuxiliaryPicker';
import { auxiliaryLabels } from './catalog-helpers';
import { financeSection } from './finance-operations';
import { correctionSeed, type CorrectionSeed } from './voucher-correction';
const LegacyReviewPanel = lazy(() =>
  import('./LegacyReviewPanel').then((module) => ({ default: module.LegacyReviewPanel })),
);
import { AnalysisEvidencePanel } from './AnalysisEvidencePanel';
import { MoneyCell } from './MoneyCell';
import { balanceDirection } from './money';
const CashAllocation = lazy(() => import('./CashAllocation'));
const FormalClosePanel = lazy(() =>
  import('./FormalClosePanel').then((module) => ({ default: module.FormalClosePanel })),
);
const OnboardingSetupWizard = lazy(() =>
  import('./OnboardingSetupWizard').then((module) => ({ default: module.OnboardingSetupWizard })),
);
import {
  FormalBooksRequestGuard,
  formalBooksRead,
  formatFormalCents,
  parseFormalBooks,
  parseFormalVoucher,
} from './formal-books-types';
import type {
  FormalBalanceRow,
  FormalBookData,
  FormalBookKind,
  FormalBookScope,
  FormalEntry,
  FormalOpening,
  FormalVoucher,
} from './formal-books-types';
import { FormalBooksRangePanel } from './FormalBooksRangePanel';
import './formal-books.css';

export interface FormalBooksWorkbenchProps {
  session: Session;
  bookId: string;
  bookName?: string;
  companyId?: string;
  period?: string;
  canDownload?: boolean;
  rehearsal?: boolean;
  canReview?: boolean;
  onBack: () => void;
  onReturnService?: () => void;
}
const bookLabels: Record<FormalBookKind, string> = {
  trial_balance: '科目余额表',
  account_ledger: '科目明细账',
  daily_journal: '现金与银行日记账',
  aux_ledger: '辅助账',
};

export function FormalBooksWorkbench(props: FormalBooksWorkbenchProps) {
  // A new identity renders a new workspace before effects run: old values never
  // flash under a newly selected company, even if a transport ignores abort.
  // Hydrating companyId/period from undefined for the same bookId must not
  // remount the workspace and reset the user's chosen book tab.
  const baseKey = JSON.stringify([
    props.session.scope_key,
    props.session.user_id,
    props.session.firm_id,
    props.bookId,
  ]);
  const [scope, setScope] = useState(() => ({
    baseKey,
    companyId: props.companyId,
    period: props.period,
    epoch: 0,
  }));
  let activeScope = scope;
  if (scope.baseKey !== baseKey) {
    activeScope = {
      baseKey,
      companyId: props.companyId,
      period: props.period,
      epoch: scope.epoch + 1,
    };
    setScope(activeScope);
  } else {
    const companyChanged =
      Boolean(scope.companyId) && Boolean(props.companyId) && scope.companyId !== props.companyId;
    const periodChanged =
      Boolean(scope.period) && Boolean(props.period) && scope.period !== props.period;
    if (companyChanged || periodChanged) {
      activeScope = {
        baseKey,
        companyId: props.companyId,
        period: props.period,
        epoch: scope.epoch + 1,
      };
      setScope(activeScope);
    } else if ((!scope.companyId && props.companyId) || (!scope.period && props.period)) {
      activeScope = {
        baseKey,
        companyId: scope.companyId ?? props.companyId,
        period: scope.period ?? props.period,
        epoch: scope.epoch,
      };
      setScope(activeScope);
    }
  }
  const link = new URLSearchParams(typeof window === 'undefined' ? '' : window.location.search);
  const identity = JSON.stringify([
    activeScope.baseKey,
    activeScope.epoch,
    link.get('desk'),
    link.get('statement'),
    link.get('action'),
  ]);
  return (
    <Suspense fallback={<p role="status">正在打开当前办理内容…</p>}>
      {typeof window !== 'undefined' &&
      new URLSearchParams(window.location.search).get('desk') === 'cash' ? (
        <CashAllocation
          key={identity}
          session={props.session}
          bookId={props.bookId}
          period={props.period}
          onBack={props.onBack}
        />
      ) : (
        <FormalBooksContent key={identity} {...props} />
      )}
    </Suspense>
  );
}

function failureText(failure: unknown): string {
  if (failure instanceof ApiError) {
    if (failure.status === 401) return '登录已失效，请重新登录后返回本账套。';
    if (failure.code === 'admin_mfa_required')
      return '需要完成二次验证；请在管理入口验证后重新读取。';
    if (failure.status === 403)
      return '当前授权不足或已变更。请联系事务所管理员确认本账套权限，再重新读取。';
    if (failure.status === 404) return '指定账簿或凭证当前不可读取，请返回工作台选择获授权账套。';
    if (failure.status === 409)
      return `${failure.message} 请先由会计完成正式期初与账套配置，再重新读取。`;
  }
  return `${errorMessage(failure)} 可重新读取；仍失败时联系本账套会计。`;
}

function FormalBooksContent({
  session,
  bookId,
  bookName,
  companyId,
  period,
  canDownload: exportGranted = false,
  rehearsal = false,
  canReview = false,
  onBack,
  onReturnService,
}: FormalBooksWorkbenchProps) {
  const canDownload = exportGranted && !rehearsal;
  const dest =
    typeof window === 'undefined' ? '' : new URLSearchParams(window.location.search).get('desk');
  const [kind, setKind] = useState<FormalBookKind>(
    dest === 'auxiliary' ? 'aux_ledger' : dest === 'detail' ? 'account_ledger' : 'trial_balance',
  );
  const [legacyOpen, setLegacyOpen] = useState(false);
  const [setupOpen, setSetupOpen] = useState(false);
  const [manualOpen, setManualOpen] = useState(dest === 'manual');
  const initialFinanceTab = financeSection(
    typeof window === 'undefined' ? '' : window.location.search,
    { bookId, companyId, period },
  );
  const closingOnly =
    initialFinanceTab === 'periodic' &&
    new URLSearchParams(window.location.search).get('action') === 'closing';
  const [financeOpen, setFinanceOpen] = useState(!!initialFinanceTab);
  const autoOpenedFinance = useRef(!!initialFinanceTab);
  useEffect(() => {
    if (initialFinanceTab && !autoOpenedFinance.current) {
      autoOpenedFinance.current = true;
      setFinanceOpen(true);
    }
  }, [initialFinanceTab]);
  const [closeOpen, setCloseOpen] = useState(dest === 'reports');
  const hashCloseHandled = useRef(false);
  useEffect(() => {
    if (hashCloseHandled.current || typeof window === 'undefined') return;
    if (window.location.hash !== '#formal-close' || !period) return;
    hashCloseHandled.current = true;
    setCloseOpen(true);
  }, [period]);
  useEffect(() => {
    if (typeof window === 'undefined') return;
    const openCloseFromHash = () => {
      if (window.location.hash === '#formal-close') setCloseOpen(true);
    };
    window.addEventListener('hashchange', openCloseFromHash);
    return () => window.removeEventListener('hashchange', openCloseFromHash);
  }, []);
  const taskOpen = financeOpen || closeOpen || manualOpen || setupOpen || legacyOpen;
  function returnToBooks() {
    setFinanceOpen(false);
    setCloseOpen(false);
    setManualOpen(false);
    setSetupOpen(false);
    setLegacyOpen(false);
    requestAnimationFrame(() => document.getElementById('formal-books-task-menu')?.focus());
  }
  const [accountId, setAccountId] = useState('');
  const [asOf, setAsOf] = useState('');
  const [auxAccount, focusAccount] = useState('');
  const [selectedAux, setSelectedAux] = useState('');
  const [auxKey, setAuxKey] = useState('');
  const [auxValue, setAuxValue] = useState('');
  const [auxFilter, setAuxFilter] = useState<{ key: string; value: string } | null>(null);
  const [catalog, setCatalog] = useState<FormalBalanceRow[]>([]);
  const [resource, setResource] = useState<{ path: string; data: FormalBookData } | null>(null);
  const [confirmedScope, setConfirmedScope] = useState<FormalBookScope | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [revision, setRevision] = useState(0);
  const [revoked, setRevoked] = useState(false);
  const [voucherId, setVoucherId] = useState('');
  const [voucher, setVoucher] = useState<FormalVoucher | null>(null);
  const [original, setOriginal] = useState<unknown>(null);
  const [correction, setCorrection] = useState<CorrectionSeed | null>(null);
  const [voucherError, setVoucherError] = useState('');
  const [voucherLoading, setVoucherLoading] = useState(false);
  const [downloading, setDownloading] = useState(false);
  const [notice, setNotice] = useState('');
  const [range, setRange] = useState(false);
  const reads = useRef(new FormalBooksRequestGuard());
  const details = useRef(new FormalBooksRequestGuard());
  const downloads = useRef(new FormalBooksRequestGuard());
  const boundScope = useRef<FormalBookScope | null>(null);
  const voucherPanel = useRef<HTMLElement | null>(null);
  const voucherTrigger = useRef<HTMLElement | null>(null);
  const scope = JSON.stringify([session.scope_key, session.user_id, session.firm_id, bookId]);
  const liveScope = useRef(scope);
  liveScope.current = scope;
  const expected = useMemo(
    () => ({ bookId, firmId: session.firm_id, companyId, period }),
    [bookId, session.firm_id, companyId, period],
  );
  const query = useMemo(
    () => formalBooksRead(kind, bookId, { accountId, asOf, ...auxFilter }),
    [kind, bookId, accountId, asOf, auxFilter],
  );
  const liveQuery = useRef(query.path);
  liveQuery.current = query.path;
  const data =
    !revoked && !query.catalogOnly && resource?.path === query.path ? resource.data : null;
  const stop = useCallback(() => {
    reads.current.cancel();
    details.current.cancel();
    downloads.current.cancel();
  }, []);
  useEffect(() => {
    function forbidden(event: Event) {
      if ((event as CustomEvent<string>).detail !== session.scope_key) return;
      stop();
      setRevoked(true);
      setSelectedAux('');
      setAuxKey('');
      setAuxValue('');
      setAuxFilter(null);
      setResource(null);
      setCatalog([]);
      setVoucher(null);
      setVoucherId('');
      setLoading(false);
      setDownloading(false);
      setError('当前授权已变更，请联系事务所管理员确认权限后重新读取。');
    }
    window.addEventListener('accounting:forbidden', forbidden);
    return () => {
      window.removeEventListener('accounting:forbidden', forbidden);
      stop();
    };
  }, [session.scope_key, stop]);
  useEffect(() => {
    reads.current.cancel();
    details.current.cancel();
    downloads.current.cancel();
    focusAccount('');
    setResource(null);
    setVoucher(null);
    setVoucherId('');
    setNotice('');
    setDownloading(false);
    if (revoked || !query.path) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setError('');
    const ticket = reads.current.begin(scope);
    void api<unknown>(query.path, session, { signal: ticket.signal })
      .then((raw) => {
        if (!reads.current.accepts(ticket, liveScope.current)) return;
        const binding = boundScope.current;
        const value = parseFormalBooks(query.readKind, raw, {
          ...expected,
          companyId: binding?.company_id ?? expected.companyId,
          period: binding?.period ?? expected.period,
        });
        boundScope.current = value.scope;
        setConfirmedScope(value.scope);
        if (value.kind === 'trial_balance') setCatalog(value.rows);
        if (!query.catalogOnly) setResource({ path: query.path, data: value });
      })
      .catch((failure: unknown) => {
        if (!reads.current.accepts(ticket, liveScope.current)) return;
        setResource(null);
        setError(failureText(failure));
      })
      .finally(() => {
        if (reads.current.accepts(ticket, liveScope.current)) setLoading(false);
      });
    return () => reads.current.cancel();
  }, [query.path, query.readKind, query.catalogOnly, expected, session, scope, revision, revoked]);
  useEffect(() => {
    setVoucher(null);
    setOriginal(null);
    setCorrection(null);
    setVoucherError('');
    if (!voucherId || revoked || !confirmedScope) {
      setVoucherLoading(false);
      return;
    }
    const ticket = details.current.begin(scope);
    voucherPanel.current?.focus();
    setVoucherLoading(true);
    void api<unknown>(`/posting/vouchers/${encodeURIComponent(voucherId)}`, session, {
      signal: ticket.signal,
    })
      .then((raw) => {
        if (!details.current.accepts(ticket, liveScope.current)) return;
        setVoucher(
          parseFormalVoucher(
            raw,
            { ...expected, companyId: confirmedScope.company_id, period: confirmedScope.period },
            voucherId,
          ),
        );
        setOriginal(raw);
      })
      .catch((failure: unknown) => {
        if (details.current.accepts(ticket, liveScope.current))
          setVoucherError(failureText(failure));
      })
      .finally(() => {
        if (details.current.accepts(ticket, liveScope.current)) setVoucherLoading(false);
      });
    return () => details.current.cancel();
  }, [voucherId, confirmedScope, expected, session, scope, revoked]);

  function refresh() {
    setRevoked(false);
    setRevision((value) => value + 1);
  }
  function openAccount(id: string) {
    setAccountId(id);
    setKind('account_ledger');
  }
  async function closeVoucher() {
    if (
      correction &&
      !(await requestConfirm({
        title: '关闭更正办理？',
        description: '关闭前请确认已提交并核对结果。',
        consequence: '未提交的内容不会保存。',
        confirmLabel: '关闭办理',
      }))
    )
      return;
    details.current.cancel();
    setVoucherId('');
    setVoucher(null);
    setOriginal(null);
    setCorrection(null);
    setVoucherError('');
    if (voucherTrigger.current?.isConnected) voucherTrigger.current.focus();
  }
  function openVoucher(id: string) {
    voucherTrigger.current =
      document.activeElement instanceof HTMLElement ? document.activeElement : null;
    setVoucherId(id);
  }
  async function download() {
    if (!data || !canDownload || revoked || downloading) return;
    const ticket = downloads.current.begin(scope);
    const requestedPath = query.path;
    setDownloading(true);
    setNotice('');
    const params = new URLSearchParams({ kind });
    if (kind === 'account_ledger') params.set('account_id', accountId);
    if (kind === 'aux_ledger' && auxFilter) {
      params.set('key', auxFilter.key);
      params.set('value', auxFilter.value);
    }
    if ((kind === 'trial_balance' || kind === 'account_ledger') && asOf) params.set('as_of', asOf);
    try {
      const blob = await apiBlob(
        `/books/${encodeURIComponent(bookId)}/formal-books/export?${params}`,
        session,
        { signal: ticket.signal },
      );
      if (
        !downloads.current.accepts(ticket, liveScope.current) ||
        liveQuery.current !== requestedPath
      )
        return;
      if (!blob.size) throw new Error('下载内容为空。');
      const url = URL.createObjectURL(blob);
      try {
        const anchor = document.createElement('a');
        anchor.href = url;
        anchor.download = `正式账簿-${data.scope.period}-${kind}.csv`;
        document.body.append(anchor);
        anchor.click();
        anchor.remove();
      } finally {
        URL.revokeObjectURL(url);
      }
      setNotice('已下载当前账簿 CSV；这是账簿副本，不代表外部软件已接收。');
    } catch (failure) {
      if (
        downloads.current.accepts(ticket, liveScope.current) &&
        liveQuery.current === requestedPath
      )
        setError(failureText(failure));
    } finally {
      if (downloads.current.accepts(ticket, liveScope.current)) setDownloading(false);
    }
  }
  if (range)
    return (
      <FormalBooksRangePanel
        session={session}
        bookId={bookId}
        bookName={bookName}
        companyId={companyId ?? confirmedScope?.company_id}
        canDownload={canDownload}
        onBack={() => setRange(false)}
      />
    );
  const ledgerPeriod = confirmedScope?.period ?? period;
  const selectionNeeded =
    kind === 'account_ledger' && !accountId
      ? '请先选择科目，或从科目余额表点击“查看明细”。'
      : kind === 'aux_ledger' && !auxFilter
        ? '填写辅助项目和对应值，再查询正式期初与已记账分录。'
        : '';
  return (
    <main className="formal-books-workspace">
      <header className="formal-books-heading">
        <div>
          <p className="eyebrow">已记账数据 / 人民币</p>
          <h1>{rehearsal ? '演练账簿' : '正式账簿'}</h1>
          <p>
            {bookName || '当前账套'}
            {ledgerPeriod && !bookName?.trimEnd().endsWith(ledgerPeriod)
              ? ` · ${ledgerPeriod}`
              : ''}
          </p>
        </div>
        <div className="formal-books-heading-actions">
          <button type="button" className="button secondary" onClick={() => setRange(true)}>
            连续期间账簿
          </button>
          <button
            type="button"
            className="button secondary"
            onClick={initialFinanceTab && onReturnService ? onReturnService : onBack}
          >
            {initialFinanceTab && onReturnService ? '返回本月服务单' : '返回工作台'}
          </button>
        </div>
      </header>
      <p className="formal-books-boundary" hidden={taskOpen}>
        {rehearsal
          ? '演练账套仅供内部核对，不能正式导出、归档或交付。'
          : '余额来自已绑定的正式期初与正式凭证；未审核、未记账草稿不计入余额。查看与下载不会审核或记账。本系统内的正式记账不代表外部财务软件已过账；外部结果需另行核对回执。'}
      </p>
      <div id="formal-books-task-menu" tabIndex={-1}>
        {taskOpen && (
          <button type="button" className="button secondary" onClick={returnToBooks}>
            返回账簿（保留筛选）
          </button>
        )}
      </div>
      {period && companyId && (
        <details
          className="review-section"
          open={setupOpen}
          hidden={taskOpen && !setupOpen}
          onToggle={(event) => setSetupOpen(event.currentTarget.open)}
        >
          <summary>开账准备（核对模板、科目、子账、银行、期初与岗位分工）</summary>
          {setupOpen && (
            <OnboardingSetupWizard
              session={session}
              companyId={companyId}
              bookId={bookId}
              period={period}
            />
          )}
        </details>
      )}
      <details
        className="review-section"
        open={legacyOpen}
        hidden={taskOpen && !legacyOpen}
        onToggle={(event) => setLegacyOpen(event.currentTarget.open)}
      >
        <summary>旧稿补核（保留原历史，重新人工核对当前版本）</summary>
        {legacyOpen && <LegacyReviewPanel session={session} bookId={bookId} />}
      </details>
      <details
        className="review-section"
        open={manualOpen}
        hidden={taskOpen && !manualOpen}
        onToggle={(event) => setManualOpen(event.currentTarget.open)}
      >
        <summary>手工凭证办理（按制单、复核、记账三步办理）</summary>
        {manualOpen && (
          <ManualVoucherReviewPanel
            session={session}
            bookId={bookId}
            companyId={companyId}
            initialCreate={dest === 'manual'}
          />
        )}
      </details>
      {period && (
        <details
          className="review-section"
          open={closeOpen}
          hidden={taskOpen && !closeOpen}
          onToggle={(event) => setCloseOpen(event.currentTarget.open)}
        >
          <summary>正式月结与报表发布（对账、独立复核、锁期）</summary>
          {closeOpen && (
            <FormalClosePanel
              session={session}
              bookId={bookId}
              period={period}
              canReview={canReview}
              canExport={canDownload}
              companyId={companyId}
              accountLabels={Object.fromEntries(
                catalog.map((row) => [row.account_id, `${row.code} ${row.name}`]),
              )}
            />
          )}
        </details>
      )}
      {companyId && period && (
        <details
          className="review-section"
          open={financeOpen}
          hidden={taskOpen && !financeOpen}
          onToggle={(event) => setFinanceOpen(event.currentTarget.open)}
        >
          <summary>
            {closingOnly ? '期间损益结转' : '往来与期末办理（账龄、资产及计提草稿）'}
          </summary>
          {financeOpen && (
            <FinanceOperationsPanel
              session={session}
              companyId={companyId}
              bookId={bookId}
              period={period}
              initialTab={initialFinanceTab}
              closingOnly={closingOnly}
              onVoucher={openVoucher}
              onChanged={() => setRevision((value) => value + 1)}
            />
          )}
        </details>
      )}
      {companyId && period && (
        <details className="review-section" aria-label="出纳付款审批">
          <summary>出纳付款审批（制单 / 资金审批 / 银行回执）</summary>
          <Suspense fallback={<p role="status">正在打开出纳付款审批台…</p>}>
            <CashierPaymentDesk session={session} bookId={bookId} />
          </Suspense>
        </details>
      )}
      <div hidden={taskOpen}>
        <nav className="formal-books-tabs" aria-label="账簿类型">
          {(Object.entries(bookLabels) as [FormalBookKind, string][]).map(([key, label]) => (
            <button
              key={key}
              type="button"
              className="button secondary"
              aria-pressed={kind === key}
              onClick={() => setKind(key)}
            >
              {label}
            </button>
          ))}
        </nav>
        <section className="formal-books-controls" aria-label="账簿查询条件">
          {kind === 'account_ledger' && (
            <label>
              科目
              <select value={accountId} onChange={(event) => setAccountId(event.target.value)}>
                <option value="">请选择科目</option>
                {catalog.map((row) => (
                  <option key={row.account_id} value={row.account_id}>
                    {row.code} · {row.name}
                  </option>
                ))}
              </select>
            </label>
          )}
          {(kind === 'trial_balance' || kind === 'account_ledger') && (
            <label>
              截止日期
              <input type="date" value={asOf} onChange={(event) => setAsOf(event.target.value)} />
              <small>留空查看本期全部正式记录</small>
            </label>
          )}
          {kind === 'aux_ledger' && (
            <>
              {confirmedScope && !revoked && (
                <AuxiliaryPicker
                  key={JSON.stringify([scope, revision])}
                  scope={confirmedScope}
                  session={session}
                  select={(key, value, label) => {
                    setSelectedAux(label);
                    setAuxKey('');
                    setAuxValue('');
                    setAuxFilter({ key, value });
                  }}
                />
              )}
              {selectedAux && (
                <p>
                  已查询档案　<strong>{selectedAux}</strong>
                </p>
              )}
              <form
                onSubmit={(event) => {
                  event.preventDefault();
                  setSelectedAux('');
                  setAuxFilter({
                    key:
                      Object.entries(auxiliaryLabels).find(
                        ([, label]) => label === auxKey.trim(),
                      )?.[0] ?? auxKey.trim(),
                    value: auxValue.trim(),
                  });
                }}
              >
                <label>
                  辅助项目
                  <input
                    value={auxKey}
                    maxLength={40}
                    list="formal-aux-project"
                    placeholder="选择辅助项目或输入编码"
                    onChange={(event) => setAuxKey(event.target.value)}
                    required
                  />
                </label>
                <datalist id="formal-aux-project">
                  {Object.values(auxiliaryLabels).map((label) => (
                    <option key={label} value={label} />
                  ))}
                </datalist>
                <label>
                  辅助值
                  <input
                    value={auxValue}
                    maxLength={200}
                    placeholder="已配置的辅助核算值"
                    onChange={(event) => setAuxValue(event.target.value)}
                    required
                  />
                </label>
                <button className="button" disabled={!auxKey.trim() || !auxValue.trim()}>
                  查询辅助账
                </button>
              </form>
            </>
          )}
          <div className="formal-books-actions">
            <button
              type="button"
              className="button secondary"
              disabled={loading || !query.path}
              onClick={refresh}
            >
              刷新当前账簿
            </button>
            <button
              type="button"
              className="button secondary"
              disabled={!canDownload || !data || loading || downloading || revoked || !!auxAccount}
              onClick={() => void download()}
            >
              下载当前账簿 CSV{downloading ? '…' : ''}
            </button>
          </div>
        </section>
        {!canDownload && !rehearsal && (
          <p className="formal-books-help">
            下载权限由账套授权决定；如需账簿副本，请联系获授权复核会计。
          </p>
        )}
        {query.issue && (
          <p className="formal-books-error" role="alert">
            {query.issue}
          </p>
        )}
        {error && (
          <section className="formal-books-error" role="alert">
            <p>{error}</p>
            {period && companyId && canReview && error.includes('期初') && (
              <button
                type="button"
                className="button secondary"
                onClick={() => {
                  returnToBooks();
                  setSetupOpen(true);
                  requestAnimationFrame(() =>
                    document
                      .getElementById('formal-books-task-menu')
                      ?.scrollIntoView({ block: 'start' }),
                  );
                }}
              >
                核对开账与期初
              </button>
            )}
            <button type="button" className="button secondary" disabled={loading} onClick={refresh}>
              重新读取账簿
            </button>
            <button type="button" className="button text" onClick={onBack}>
              返回选择账套
            </button>
          </section>
        )}
        {notice && <p role="status">{notice}</p>}
        {loading && (
          <p className="formal-books-empty" role="status" aria-live="polite">
            正在读取正式账簿…
          </p>
        )}
        {!loading && selectionNeeded && <p className="formal-books-empty">{selectionNeeded}</p>}
        {data && (
          <section aria-label={bookLabels[data.kind]} aria-busy={loading}>
            <h2>{bookLabels[data.kind]}</h2>
            {data.kind === 'trial_balance' && (
              <>
                <p className="formal-books-help">
                  期末余额按方向列显示借方或贷方，金额为绝对值；父级包含下级，合计仅按末级科目汇总。
                </p>
                {data.rows.length ? (
                  <div
                    className="formal-books-table-wrap"
                    tabIndex={0}
                    role="region"
                    aria-label="科目余额表横向查看"
                  >
                    <table>
                      <caption>本期正式科目余额 · 单位：人民币元</caption>
                      <thead>
                        <tr>
                          <th scope="col">科目</th>
                          <th scope="col">期初余额</th>
                          <th scope="col">本期借方</th>
                          <th scope="col">本期贷方</th>
                          <th scope="col">方向</th>
                          <th scope="col">期末余额</th>
                          <th scope="col">操作</th>
                        </tr>
                      </thead>
                      <tbody>
                        {data.rows.map((row) => (
                          <tr key={row.account_id}>
                            <th scope="row">
                              {row.code} · {row.name}
                              {!row.is_leaf && <small>汇总科目</small>}
                            </th>
                            <td>{formatFormalCents(row.opening_cents)}</td>
                            <td>{formatFormalCents(row.debit_cents)}</td>
                            <td>{formatFormalCents(row.credit_cents)}</td>
                            <td>{balanceDirection(BigInt(row.closing_cents))}</td>
                            <td className="money-cell-table">
                              <MoneyCell
                                cents={
                                  row.closing_cents < 0
                                    ? BigInt(-row.closing_cents)
                                    : BigInt(row.closing_cents)
                                }
                              />
                            </td>
                            <td>
                              {row.is_leaf ? (
                                <button
                                  type="button"
                                  className="text-button"
                                  aria-label={`查看 ${row.code} 明细`}
                                  onClick={() => openAccount(row.account_id)}
                                >
                                  查看明细
                                </button>
                              ) : (
                                '汇总展示'
                              )}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                      <tfoot>
                        <tr>
                          <th scope="row">末级科目合计</th>
                          <td>{formatFormalCents(data.totals.opening_cents)}</td>
                          <td>{formatFormalCents(data.totals.debit_cents)}</td>
                          <td>{formatFormalCents(data.totals.credit_cents)}</td>
                          <td>{balanceDirection(BigInt(data.totals.closing_cents))}</td>
                          <td className="money-cell-table">
                            <MoneyCell
                              cents={
                                data.totals.closing_cents < 0
                                  ? BigInt(-data.totals.closing_cents)
                                  : BigInt(data.totals.closing_cents)
                              }
                            />
                          </td>
                          <td />
                        </tr>
                      </tfoot>
                    </table>
                  </div>
                ) : (
                  <p className="formal-books-empty">
                    本期暂无正式余额。请会计确认正式期初和已记账凭证；草稿不会在这里显示。
                  </p>
                )}
              </>
            )}
            {data.kind === 'account_ledger' && (
              <>
                <p>
                  期初余额 <strong>{formatFormalCents(data.opening_cents)}</strong> · 期末余额{' '}
                  <strong>{formatFormalCents(data.closing_cents)}</strong> 元
                </p>
                <EntryTable entries={data.entries} onVoucher={openVoucher} />
              </>
            )}
            {data.kind === 'daily_journal' && (
              <>
                <p className="formal-books-help">
                  当前口径为现金、银行科目（1001、1002
                  及其下级）；余额按各科目分别累计，不能将不同账户混为一个余额。
                </p>
                <EntryTable entries={data.entries} onVoucher={openVoucher} showAccount />
              </>
            )}
            {data.kind === 'aux_ledger' && (
              <>
                <AuxiliaryBalances
                  opening={data.opening}
                  vouchers={data.vouchers}
                  onSelect={focusAccount}
                  catalog={catalog}
                />
                {auxAccount && (
                  <p>
                    仅列所选科目明细，返回全部后可按权限下载。{' '}
                    <button
                      type="button"
                      className="button secondary"
                      onClick={() => focusAccount('')}
                    >
                      返回全部科目
                    </button>
                  </p>
                )}
                <h3>匹配的正式期初</h3>
                {data.opening.some((row) => !auxAccount || row.account_id === auxAccount) ? (
                  <ul className="formal-books-openings">
                    {data.opening
                      .filter((row) => !auxAccount || row.account_id === auxAccount)
                      .map((row, index) => (
                        <li key={`${row.account_id}:${index}`}>
                          <span>
                            {row.code_snapshot ||
                              catalog.find((account) => account.account_id === row.account_id)
                                ?.code ||
                              row.account_id}{' '}
                            ·{' '}
                            {row.name_snapshot ||
                              catalog.find((account) => account.account_id === row.account_id)
                                ?.name ||
                              '辅助期初'}
                          </span>
                          <strong>{formatFormalCents(row.opening_cents)} 元</strong>
                        </li>
                      ))}
                  </ul>
                ) : (
                  <p>该辅助条件下没有正式期初记录。</p>
                )}
                <h3>匹配的已记账分录</h3>
                <EntryTable
                  entries={data.vouchers.filter(
                    (row) => !auxAccount || row.account_id === auxAccount,
                  )}
                  onVoucher={openVoucher}
                  showAccount
                />
              </>
            )}
          </section>
        )}
      </div>
      {voucherId && (
        <section
          ref={voucherPanel}
          tabIndex={-1}
          className="formal-books-voucher"
          aria-label="正式凭证详情"
        >
          <header>
            <h2>正式凭证详情</h2>
            <button type="button" className="button secondary" onClick={closeVoucher}>
              关闭凭证详情
            </button>
          </header>
          {voucherLoading && <p role="status">正在读取所选原凭证…</p>}
          {voucherError && <p role="alert">{voucherError} 请关闭后重新打开原凭证。</p>}
          {voucher && voucher.voucher.id === voucherId && (
            <>
              <p>
                {voucher.voucher.voucher_date} · {voucher.voucher.voucher_type}-
                {voucher.voucher.voucher_no} · 已记账
              </p>
              <p>{voucher.voucher.description}</p>
              <VoucherOriginals key={voucher.voucher.id} session={session} detail={voucher} />
              <div
                className="formal-books-table-wrap"
                tabIndex={0}
                role="region"
                aria-label="凭证分录横向查看"
              >
                <table>
                  <caption>正式凭证分录 · 单位：人民币元</caption>
                  <thead>
                    <tr>
                      <th scope="col">科目</th>
                      <th scope="col">借方</th>
                      <th scope="col">贷方</th>
                    </tr>
                  </thead>
                  <tbody>
                    {voucher.lines.map((line) => (
                      <tr key={line.line_no}>
                        <th scope="row">
                          {line.code_snapshot} · {line.name_snapshot}
                        </th>
                        <td>{formatFormalCents(line.debit_cents)}</td>
                        <td>{formatFormalCents(line.credit_cents)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <p className="formal-books-help">
                原凭证保持不变。选错类型、金额或科目时，先预览更正影响，再提交独立复核。
              </p>
              {companyId && period && (
                <AnalysisEvidencePanel
                  key={voucherId}
                  session={session}
                  bookId={bookId}
                  companyId={companyId}
                  period={period}
                  targetVoucherId={voucherId}
                />
              )}
              {!correction && (
                <div className="formal-books-actions" aria-label="原凭证更正类型">
                  {(['adjustment', 'reversal'] as const).map((kind) => (
                    <button
                      type="button"
                      className="button secondary"
                      key={kind}
                      onClick={() => {
                        try {
                          setCorrection(correctionSeed(original, expected, kind));
                        } catch (e) {
                          setVoucherError(errorMessage(e));
                        }
                      }}
                    >
                      {kind === 'adjustment' ? '金额或科目差错：准备调整' : '整笔记错：准备冲销'}
                    </button>
                  ))}
                </div>
              )}
              {correction && (
                <ManualVoucherReviewPanel
                  session={session}
                  bookId={bookId}
                  companyId={companyId}
                  correction={correction}
                />
              )}
            </>
          )}
        </section>
      )}
    </main>
  );
}

export function AuxiliaryBalances({
  opening,
  vouchers,
  catalog,
  onSelect,
}: {
  onSelect?: (id: string) => void;
  opening: FormalOpening[];
  vouchers: Pick<
    FormalEntry,
    'account_id' | 'code_snapshot' | 'name_snapshot' | 'debit_cents' | 'credit_cents'
  >[];
  catalog: FormalBalanceRow[];
}) {
  const totals = new Map<
    string,
    { name: string; opening: bigint; debit: bigint; credit: bigint }
  >();
  const accounts = new Map(catalog.map((row) => [row.account_id, row]));
  for (const line of [...opening, ...vouchers]) {
    if (!line.account_id) return <p role="alert">分录缺少科目，无法汇总辅助余额。</p>;
    const id = line.account_id;
    const account = accounts.get(id);
    const row = totals.get(id) ?? { name: id, opening: 0n, debit: 0n, credit: 0n };
    if (row.name === id)
      row.name =
        [line.code_snapshot ?? account?.code, line.name_snapshot ?? account?.name]
          .filter(Boolean)
          .join(' · ') || id;
    if ('opening_cents' in line) row.opening += BigInt(line.opening_cents);
    else {
      row.debit += BigInt(line.debit_cents);
      row.credit += BigInt(line.credit_cents);
    }
    totals.set(id, row);
  }
  if (!totals.size) return <p>未查到相符的期初或发生额。</p>;
  return (
    <div className="formal-books-table-wrap" tabIndex={0} role="region" aria-label="辅助余额表">
      <table>
        <caption>辅助余额表 · 按查询条件和科目汇总，单位元</caption>
        <thead>
          <tr>
            {['科目', '期初余额', '本期借方', '本期贷方', '方向', '期末余额'].map((label) => (
              <th key={label} scope="col">
                {label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {Array.from(totals.entries()).map(([id, row]) => {
            const closing = row.opening + row.debit - row.credit;
            return (
              <tr key={id}>
                <th scope="row">
                  {onSelect ? (
                    <button
                      type="button"
                      className="button text"
                      aria-label={`查看 ${row.name} 辅助明细`}
                      onClick={() => onSelect(id)}
                    >
                      {row.name}
                    </button>
                  ) : (
                    row.name
                  )}
                </th>
                <td>
                  <MoneyCell cents={row.opening} />
                </td>
                <td>
                  <MoneyCell cents={row.debit} />
                </td>
                <td>
                  <MoneyCell cents={row.credit} />
                </td>
                <td>{balanceDirection(closing)}</td>
                <td>
                  <MoneyCell cents={closing < 0n ? -closing : closing} />
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function EntryTable({
  entries,
  onVoucher,
  showAccount = false,
}: {
  entries: FormalEntry[];
  onVoucher: (id: string) => void;
  showAccount?: boolean;
}) {
  if (!entries.length)
    return (
      <p className="formal-books-empty">
        当前条件下暂无已记账分录。可调整查询条件；未记账草稿不会计入账簿。
      </p>
    );
  const hasBalance = entries.some((row) => row.balance_cents !== undefined);
  return (
    <div
      className="formal-books-table-wrap"
      tabIndex={0}
      role="region"
      aria-label="账簿明细横向查看"
    >
      <table>
        <caption>已记账分录 · 单位：人民币元</caption>
        <thead>
          <tr>
            <th scope="col">日期 / 凭证</th>
            {showAccount && <th scope="col">科目</th>}
            <th scope="col">摘要</th>
            <th scope="col">借方</th>
            <th scope="col">贷方</th>
            {hasBalance && <th scope="col">余额</th>}
          </tr>
        </thead>
        <tbody>
          {entries.map((row) => (
            <tr key={`${row.voucher_id}:${row.line_no}`}>
              <td>
                {row.voucher_date}
                <button
                  type="button"
                  className="text-button"
                  aria-label={`查看凭证 ${row.voucher_type}-${row.voucher_no}`}
                  onClick={() => onVoucher(row.voucher_id)}
                >
                  {row.voucher_type}-{row.voucher_no}
                </button>
              </td>
              {showAccount && (
                <td>
                  {row.code_snapshot} · {row.name_snapshot}
                </td>
              )}
              <td>{row.description || '—'}</td>
              <td>{formatFormalCents(row.debit_cents)}</td>
              <td>{formatFormalCents(row.credit_cents)}</td>
              {hasBalance && (
                <td>
                  {row.balance_cents === undefined ? '—' : formatFormalCents(row.balance_cents)}
                </td>
              )}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
