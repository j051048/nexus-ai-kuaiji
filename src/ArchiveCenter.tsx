import { useEffect, useRef, useState, type FormEvent } from 'react';
import { api, apiBlob, errorMessage } from './api';
import type { Book, Session } from './types';
import { deskBooks } from './desk-books';
import { AuditPack } from './AuditPack';
import {
  ARCHIVE_STATEMENT_FALLBACK,
  archiveCreateBlocker,
  archiveScope,
  archiveFileName,
  archiveStateLabel,
  archiveStatusLabel,
  bookOptionLabel,
  shortDigest,
  type ArchiveDetailData,
  type ArchiveItem,
  type ArchiveListData,
  type ArchiveReadinessData,
  type ArchiveView,
} from './archive-types';
import './archive-center.css';

type ScopeProps = {
  session: Session;
  initialBook?: string;
  company?: string;
  period?: string;
  onSelect?: (book: Book) => void;
};

export function ArchiveCenter(props: ScopeProps) {
  return (
    <ScopedArchive
      key={JSON.stringify([
        props.session.scope_key,
        props.initialBook,
        props.company,
        props.period,
      ])}
      {...props}
    />
  );
}

function ScopedArchive({
  session,
  initialBook = '',
  company = '',
  period = '',
  onSelect,
}: ScopeProps) {
  const [books, setBooks] = useState<Book[]>([]);
  const download = useRef<AbortController | null>(null);
  useEffect(() => () => download.current?.abort(), []);
  const [booksLoading, setBooksLoading] = useState(true);
  const [booksError, setBooksError] = useState('');
  const [bookId, setBookId] = useState('');

  const [list, setList] = useState<ArchiveListData | null>(null);
  const [readiness, setReadiness] = useState<ArchiveReadinessData | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [query, setQuery] = useState('');
  const [appliedQuery, setAppliedQuery] = useState('');
  const [revision, setRevision] = useState(0);

  const [selectedId, setSelectedId] = useState('');
  const [detail, setDetail] = useState<ArchiveDetailData | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState('');
  const [category, setCategory] = useState('');
  const [stateFilter, setStateFilter] = useState('');
  const [detailQuery, setDetailQuery] = useState('');
  const [appliedDetailQuery, setAppliedDetailQuery] = useState('');
  const [detailRevision, setDetailRevision] = useState(0);

  const [reason, setReason] = useState('');
  const [confirmed, setConfirmed] = useState(false);
  const [idempotencyKey, setIdempotencyKey] = useState(makeIdempotencyKey);
  const [creating, setCreating] = useState(false);
  const [downloading, setDownloading] = useState(false);
  const [notice, setNotice] = useState('');
  const [actionError, setActionError] = useState('');

  useEffect(() => {
    const controller = new AbortController();
    setBooksLoading(true);
    deskBooks(session, '', '', controller.signal)
      .then((next) => {
        if (controller.signal.aborted) return;
        setBooks(next);
        const id = archiveScope(next, initialBook, company, period);
        setBooksError(
          !id && (initialBook || company || period)
            ? '当前范围未能唯一定位账套，请核对单位和期间后选择。'
            : '',
        );
        setBookId(id);
      })
      .catch((failure) => {
        if (isAbort(failure)) return;
        setBooksError(errorMessage(failure));
      })
      .finally(() => {
        if (!controller.signal.aborted) setBooksLoading(false);
      });
    return () => controller.abort();
  }, [session, initialBook, company, period]);

  useEffect(() => {
    setSelectedId('');
    setDetail(null);
    setDetailError('');
    setCategory('');
    setStateFilter('');
    setDetailQuery('');
    setAppliedDetailQuery('');
    setNotice('');
    setActionError('');
    setReason('');
    setConfirmed(false);
    setIdempotencyKey(makeIdempotencyKey());
    setQuery('');
    setAppliedQuery('');
  }, [bookId]);

  useEffect(() => {
    if (!bookId) {
      setList(null);
      setReadiness(null);
      return;
    }
    const controller = new AbortController();
    setLoading(true);
    setError('');
    const suffix = appliedQuery ? `?q=${encodeURIComponent(appliedQuery)}` : '';
    Promise.all([
      api<ArchiveListData>(`/books/${encodeURIComponent(bookId)}/archive${suffix}`, session, {
        signal: controller.signal,
        force: true,
      }),
      api<ArchiveReadinessData>(`/books/${encodeURIComponent(bookId)}/archive/readiness`, session, {
        signal: controller.signal,
        force: true,
      }),
    ])
      .then(([listData, readinessData]) => {
        if (controller.signal.aborted) return;
        const selected = books.find((b) => b.id === bookId);
        if (
          !selected ||
          [listData, readinessData].some(
            (x) =>
              x.book.id !== bookId ||
              x.period !== selected.period ||
              x.book.company_id !== selected.company_id,
          )
        )
          throw new Error('档案范围已变化，请重新选择单位和期间。');
        setList(listData);
        setReadiness(readinessData);
      })
      .catch((failure) => {
        if (isAbort(failure)) return;
        setError(errorMessage(failure));
        setList(null);
        setReadiness(null);
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [bookId, appliedQuery, revision, session, books]);

  useEffect(() => {
    if (!bookId || !selectedId) {
      setDetail(null);
      return;
    }
    const controller = new AbortController();
    setDetailLoading(true);
    setDetailError('');
    const params = new URLSearchParams();
    if (category) params.set('category', category);
    if (stateFilter) params.set('state', stateFilter);
    if (appliedDetailQuery) params.set('q', appliedDetailQuery);
    const suffix = params.toString();
    api<ArchiveDetailData>(
      `/books/${encodeURIComponent(bookId)}/archive/${encodeURIComponent(selectedId)}${
        suffix ? `?${suffix}` : ''
      }`,
      session,
      { signal: controller.signal, force: true },
    )
      .then((data) => {
        if (controller.signal.aborted) return;
        if (
          data.archive.id !== selectedId ||
          data.archive.book_id !== bookId ||
          data.archive.period !== list?.period ||
          data.archive.company_id !== list?.book.company_id
        )
          throw new Error('归档包与当前账套不一致，请刷新。');
        setDetail(data);
      })
      .catch((failure) => {
        if (isAbort(failure)) return;
        setDetailError(errorMessage(failure));
        setDetail(null);
      })
      .finally(() => {
        if (!controller.signal.aborted) setDetailLoading(false);
      });
    return () => controller.abort();
  }, [
    bookId,
    selectedId,
    category,
    stateFilter,
    appliedDetailQuery,
    detailRevision,
    session,
    list,
  ]);

  const selectedBook = books.find((book) => book.id === bookId) ?? null;
  const permissions = list?.permissions ?? readiness?.permissions ?? selectedBook?.permissions;
  const rehearsal = list?.rehearsal || selectedBook?.purpose === 'rehearsal';
  const canArchive = Boolean(
    list?.can_archive && readiness?.can_archive && !rehearsal && !list?.synthetic_lineage,
  );
  const latestPackage = list?.latest_package ?? readiness?.latest_package ?? null;
  const blockers = readiness?.blockers ?? [];
  const preview = readiness?.preview ?? null;
  const archiveItems = list?.archives ?? [];
  const createBlocker = readiness
    ? archiveCreateBlocker({
        canArchive,
        rehearsal,
        synthetic: list?.synthetic_lineage,
        hasPackage: Boolean(latestPackage),
        hasBlockers: blockers.length > 0,
        reason,
        confirmed,
      })
    : '';
  const statement = detail?.statement ?? ARCHIVE_STATEMENT_FALLBACK;
  const currentDetail: ArchiveView | null =
    detail?.archive ?? archiveItems.find((item) => item.id === selectedId) ?? null;

  function refresh() {
    setRevision((value) => value + 1);
    if (selectedId) setDetailRevision((value) => value + 1);
  }

  async function createArchive() {
    if (!bookId || loading || !readiness || !canArchive || creating) return;
    if (createBlocker) {
      setActionError(createBlocker);
      return;
    }
    setCreating(true);
    setActionError('');
    setNotice('');
    try {
      const created = await api<ArchiveView>(
        `/books/${encodeURIComponent(bookId)}/archive`,
        session,
        {
          method: 'POST',
          body: { idempotency_key: idempotencyKey, reason: reason.trim() },
        },
      );
      setNotice(
        `已建立归档 ${created.archive_no}（V${created.version}）：${created.item_count} 条已归档，${created.missing_count} 条缺件。`,
      );
      setReason('');
      setConfirmed(false);
      setIdempotencyKey(makeIdempotencyKey());
      setRevision((value) => value + 1);
      setSelectedId(created.id);
      setCategory('');
      setStateFilter('');
      setDetailQuery('');
      setAppliedDetailQuery('');
    } catch (failure) {
      if (!isAbort(failure)) setActionError(errorMessage(failure));
    } finally {
      setCreating(false);
    }
  }

  async function downloadArchive(archive: ArchiveView) {
    if (
      !canArchive ||
      !selectedBook ||
      loading ||
      downloading ||
      archive.id !== selectedId ||
      archive.book_id !== bookId ||
      archive.company_id !== selectedBook.company_id ||
      archive.period !== selectedBook.period
    )
      return;
    download.current?.abort();
    const controller = new AbortController();
    download.current = controller;
    setDownloading(true);
    setActionError('');
    try {
      const blob = await apiBlob(
        `/books/${encodeURIComponent(bookId)}/archive/${encodeURIComponent(archive.id)}/download`,
        session,
        { signal: controller.signal },
      );
      if (controller.signal.aborted) return;
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement('a');
      anchor.href = url;
      anchor.download = archiveFileName(selectedBook, archive);
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      setNotice(`已下载归档包 ${archive.archive_no}（ZIP）。`);
    } catch (failure) {
      if (!isAbort(failure)) setActionError(errorMessage(failure));
    } finally {
      setDownloading(false);
    }
  }

  function openArchive(archiveId: string) {
    setDetail(null);
    setSelectedId(archiveId);
    setCategory('');
    setStateFilter('');
    setDetailQuery('');
    setAppliedDetailQuery('');
  }

  function submitListQuery(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setAppliedQuery(query.trim());
  }

  function submitDetailQuery(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setAppliedDetailQuery(detailQuery.trim());
  }

  return (
    <section className="ar" aria-label="电子凭证档案中心">
      <header className="ar-header">
        <div>
          <p className="ar-eyebrow">D4 · 电子凭证档案中心</p>
          <h1>电子凭证档案中心</h1>
          <p className="ar-sub">
            按月结冻结的交付包建立只增不改的归档版本：生成归档号、缺件清单、指纹与可检索条目，支持下载
            ZIP 归档包；归档记录不可修改或删除，红冲等后续变化通过新版本归档留痕。
          </p>
        </div>
        <div className="ar-header-actions">
          <button
            type="button"
            className="ar-button"
            onClick={refresh}
            disabled={!bookId || loading}
          >
            刷新
          </button>
        </div>
      </header>

      <p className="ar-statement" role="note">
        {statement}
      </p>

      {booksError && (
        <p className="ar-error" role="alert">
          {booksError}
        </p>
      )}

      <div className="ar-layout">
        <aside className="ar-books" aria-label="可归档账套">
          <div className="ar-panel-title">账套</div>
          {booksLoading ? (
            <p className="ar-muted">正在读取账套…</p>
          ) : books.length === 0 ? (
            <p className="ar-muted">
              当前账号没有可访问的账套（需要账套只读权限）。归档建立与下载还要求该账套的导出/归档权限。
            </p>
          ) : (
            <ul className="ar-book-list">
              {books.map((book) => (
                <li key={book.id}>
                  <button
                    type="button"
                    className={`ar-book${book.id === bookId ? ' ar-book-active' : ''}`}
                    aria-pressed={book.id === bookId}
                    disabled={creating || downloading}
                    onClick={() => {
                      if (book.id === bookId) return;
                      if (onSelect) onSelect(book);
                      else {
                        setBooksError('');
                        setList(null);
                        setReadiness(null);
                        setDetail(null);
                        setBookId(book.id);
                      }
                    }}
                  >
                    <span className="ar-book-name">{book.name}</span>
                    <span className="ar-book-meta">{bookOptionLabel(book)}</span>
                    <span
                      className={`ar-book-tag${book.purpose !== 'rehearsal' && book.permissions?.export ? ' ar-tag-ok' : ''}`}
                    >
                      {book.purpose === 'rehearsal'
                        ? '演练 · 仅核对'
                        : book.id === bookId && list?.synthetic_lineage
                          ? '仅核对'
                          : book.permissions?.export
                            ? '可归档/导出'
                            : '只读'}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </aside>

        <main
          className="ar-main"
          data-work-book={selectedBook?.id}
          data-work-source="voucher"
          data-work-activity="review"
        >
          {!bookId ? (
            <p className="ar-muted">请选择账套查看归档。</p>
          ) : (
            <>
              {error && (
                <p className="ar-error" role="alert">
                  {error}
                </p>
              )}
              {notice && (
                <p className="ar-notice" role="status">
                  {notice}
                </p>
              )}
              {actionError && (
                <p className="ar-error" role="alert">
                  {actionError}
                </p>
              )}

              <div className="ar-grid">
                <section className="ar-card">
                  <h2>本期归档依据</h2>
                  {loading && !list ? (
                    <p className="ar-muted">正在读取…</p>
                  ) : (
                    <>
                      <p className="ar-kv">
                        <span>账套</span>
                        <strong>{selectedBook?.name ?? list?.book.name ?? '—'}</strong>
                      </p>
                      <p className="ar-kv">
                        <span>公司 / 期间</span>
                        <strong>
                          {list?.book.company_name ?? selectedBook?.company_name ?? '—'} ·{' '}
                          {list?.period ?? readiness?.period ?? selectedBook?.period ?? '—'}
                        </strong>
                      </p>
                      <p className="ar-kv">
                        <span>最新冻结交付包</span>
                        <strong>
                          {latestPackage
                            ? `V${latestPackage.version} · ${latestPackage.acknowledged ? '客户已签收' : '未签收'}`
                            : '尚无'}
                        </strong>
                      </p>
                      {latestPackage && (
                        <p className="ar-kv">
                          <span>交付包清单指纹</span>
                          <code title={latestPackage.manifest_sha256}>
                            {shortDigest(latestPackage.manifest_sha256, 20)}
                          </code>
                        </p>
                      )}
                      <p className="ar-kv">
                        <span>本期最新归档</span>
                        <strong>
                          {readiness?.latest_archive
                            ? `${readiness.latest_archive.archive_no}（V${readiness.latest_archive.version}）`
                            : '尚无'}
                        </strong>
                      </p>
                    </>
                  )}
                </section>

                <section className="ar-card">
                  <h2>归档条件与缺件预览</h2>
                  {loading && !readiness ? (
                    <p className="ar-muted">正在校验归档条件…</p>
                  ) : (
                    <>
                      {blockers.length > 0 ? (
                        <ul className="ar-blockers">
                          {blockers.map((blocker) => (
                            <li key={blocker.code}>{blocker.message}</li>
                          ))}
                        </ul>
                      ) : (
                        <p className="ar-ok-line">
                          归档条件已满足：存在冻结交付包且当前账号具备归档/导出权限。
                        </p>
                      )}
                      {readiness?.recheck && (
                        <div className="ar-kv" aria-live="polite">
                          <span>对照封存版本 V{readiness.recheck.version}</span>
                          <strong>
                            {readiness.recheck.package_changed ? '交付包已更新 · ' : ''}
                            {readiness.recheck.changed
                              ? `新增 ${readiness.recheck.added}，原清单不再匹配 ${readiness.recheck.removed} · 请复核${readiness.recheck.affected_categories.join('、')}`
                              : '归集清单一致'}
                          </strong>
                        </div>
                      )}
                      {preview && (
                        <>
                          <p className="ar-kv">
                            <span>将归档 / 缺件</span>
                            <strong>
                              {preview.item_count} / {preview.missing_count}
                            </strong>
                          </p>
                          <div className="ar-chips">
                            {preview.categories.map((item) => (
                              <span key={item.key} className="ar-chip">
                                {item.label} {item.captured}/{item.total}
                                {item.missing > 0 ? `（缺 ${item.missing}）` : ''}
                              </span>
                            ))}
                          </div>
                          {preview.missing.length > 0 && (
                            <details className="ar-missing">
                              <summary>缺件清单（{preview.missing_count} 条）</summary>
                              <ul>
                                {preview.missing.map((item) => (
                                  <li key={`${item.category}:${item.ordinal}`}>
                                    <span>
                                      {item.category_label ?? item.category} ·{' '}
                                      {item.title || item.kind}
                                    </span>
                                    <em>{item.missing_reason || '缺件'}</em>
                                  </li>
                                ))}
                              </ul>
                              {preview.missing_truncated && (
                                <p className="ar-muted">
                                  仅展示前 100 条缺件，完整清单以归档版本为准。
                                </p>
                              )}
                            </details>
                          )}
                        </>
                      )}
                    </>
                  )}
                </section>
              </div>

              <section className="ar-card">
                <h2>建立归档版本</h2>
                {!readiness ? (
                  <p className="ar-muted">等待归档条件校验…</p>
                ) : (
                  <>
                    {!permissions?.export ? (
                      <p className="ar-muted">
                        当前账号为只读：可查看归档记录与条目，但建立归档与下载需要该账套的导出/归档权限。
                      </p>
                    ) : (
                      <div className="ar-create">
                        <label htmlFor="ar-reason">归档说明（3–1000 字，进入不可变归档清单）</label>
                        <textarea
                          id="ar-reason"
                          value={reason}
                          maxLength={1000}
                          rows={3}
                          onChange={(event) => {
                            setReason(event.target.value);
                            setIdempotencyKey(makeIdempotencyKey());
                          }}
                          placeholder="例如：2026-11 月结归档，已核对缺件清单"
                        />
                        <label className="ar-check">
                          <input
                            type="checkbox"
                            checked={confirmed}
                            onChange={(event) => {
                              setConfirmed(event.target.checked);
                              setIdempotencyKey(makeIdempotencyKey());
                            }}
                          />
                          我已核对冻结交付包、缺件清单与归档说明，确认建立只增不改的归档版本。
                        </label>
                        <div className="ar-create-row">
                          <button
                            type="button"
                            className="ar-button ar-button-primary"
                            onClick={createArchive}
                            disabled={creating || Boolean(createBlocker)}
                          >
                            {creating
                              ? '正在建立归档…'
                              : readiness.latest_archive
                                ? '建立新版本归档'
                                : '建立归档'}
                          </button>
                          <span className="ar-hint">
                            {createBlocker ||
                              '提交后生成归档号、版本、指纹与缺件清单，归档记录不可修改/删除。'}
                          </span>
                        </div>
                      </div>
                    )}
                  </>
                )}
              </section>

              <section className="ar-card">
                <div className="ar-section-head">
                  <h2>归档记录（{archiveItems.length}）</h2>
                  <form className="ar-search" onSubmit={submitListQuery}>
                    <label htmlFor="ar-query" className="ar-sr">
                      搜索归档号或说明
                    </label>
                    <input
                      id="ar-query"
                      value={query}
                      onChange={(event) => setQuery(event.target.value)}
                      placeholder="搜索归档号 / 说明"
                      maxLength={100}
                    />
                    <button type="submit" className="ar-button">
                      搜索
                    </button>
                  </form>
                </div>
                {archiveItems.length === 0 ? (
                  <p className="ar-muted">
                    {appliedQuery ? '没有匹配的归档记录。' : '本期尚无归档包。'}
                  </p>
                ) : (
                  <ul className="ar-archive-list">
                    {archiveItems.map((archive) => (
                      <li key={archive.id}>
                        <button
                          type="button"
                          className={`ar-archive-row${
                            archive.id === selectedId ? ' ar-archive-active' : ''
                          }`}
                          aria-pressed={archive.id === selectedId}
                          onClick={() => openArchive(archive.id)}
                        >
                          <span className="ar-archive-no">{archive.archive_no}</span>
                          <span
                            className={`ar-badge${archive.is_current ? ' ar-badge-current' : ''}`}
                          >
                            V{archive.version} · {archiveStatusLabel(archive.status)}
                          </span>
                          <span className="ar-archive-meta">
                            已归档 {archive.item_count} · 缺件 {archive.missing_count} ·{' '}
                            {archive.created_at?.slice(0, 16).replace('T', ' ') || '—'}
                          </span>
                          <span className="ar-archive-reason">{archive.reason}</span>
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
              </section>

              <section className="ar-card ar-detail" aria-label="归档详情">
                <h2>归档详情</h2>
                {!selectedId ? (
                  <p className="ar-muted">选择上方一条归档记录查看条目、查筛与下载归档包。</p>
                ) : detailLoading && !detail ? (
                  <p className="ar-muted">正在校验归档清单完整性…</p>
                ) : detailError ? (
                  <p className="ar-error" role="alert">
                    {detailError}
                  </p>
                ) : !detail || !currentDetail ? (
                  <p className="ar-muted">暂无归档详情。</p>
                ) : (
                  <>
                    <div className="ar-detail-head">
                      <div>
                        <p className="ar-detail-title">
                          {detail.archive.archive_no}
                          <span
                            className={`ar-badge${
                              detail.archive.is_current ? ' ar-badge-current' : ''
                            }`}
                          >
                            V{detail.archive.version} · {archiveStatusLabel(detail.archive.status)}
                          </span>
                        </p>
                        <p className="ar-muted">{detail.archive.reason}</p>
                      </div>
                      <div className="ar-header-actions">
                        {canArchive && permissions?.export && (
                          <button
                            type="button"
                            className="ar-button ar-button-primary"
                            onClick={() => downloadArchive(detail.archive)}
                            disabled={downloading}
                          >
                            {downloading ? '正在下载…' : '下载归档包（ZIP）'}
                          </button>
                        )}
                      </div>
                    </div>
                    {canArchive &&
                      permissions?.export &&
                      selectedBook &&
                      selectedId === detail.archive.id && (
                        <AuditPack
                          key={JSON.stringify([
                            session.scope_key,
                            bookId,
                            detail.archive.id,
                            detail.archive.manifest_sha256,
                          ])}
                          session={session}
                          book={selectedBook}
                          archive={detail.archive}
                        />
                      )}
                    <dl className="ar-facts">
                      <div>
                        <dt>归档指纹（manifest_sha256）</dt>
                        <dd>
                          <code title={detail.archive.manifest_sha256}>
                            {detail.archive.manifest_sha256}
                          </code>
                        </dd>
                      </div>
                      <div>
                        <dt>依据指纹（basis_fingerprint）</dt>
                        <dd>
                          <code title={detail.archive.basis_fingerprint}>
                            {detail.archive.basis_fingerprint}
                          </code>
                        </dd>
                      </div>
                      <div>
                        <dt>条目指纹（items_sha256）</dt>
                        <dd>
                          <code title={detail.archive.items_sha256}>
                            {detail.archive.items_sha256}
                          </code>
                        </dd>
                      </div>
                      <div>
                        <dt>来源冻结交付包</dt>
                        <dd>
                          V{detail.archive.source_package_version} ·{' '}
                          <code title={detail.archive.source_manifest_sha256}>
                            {shortDigest(detail.archive.source_manifest_sha256, 20)}
                          </code>
                        </dd>
                      </div>
                      <div>
                        <dt>归档人 / 时间</dt>
                        <dd>
                          {detail.archive.created_by} · {detail.archive.created_at}
                        </dd>
                      </div>
                      <div>
                        <dt>版本替代关系</dt>
                        <dd>
                          {detail.archive.supersedes_id
                            ? `替代 ${archiveItems.find((item) => item.id === detail.archive.supersedes_id)?.archive_no ?? detail.archive.supersedes_id}`
                            : '首版归档'}
                        </dd>
                      </div>
                    </dl>

                    <div className="ar-detail-filters">
                      <label>
                        分类
                        <select
                          value={category}
                          onChange={(event) => setCategory(event.target.value)}
                        >
                          <option value="">全部分类</option>
                          {detail.categories.map((item) => (
                            <option key={item.key} value={item.key}>
                              {item.label}（{item.captured} 已归档 / {item.missing} 缺件）
                            </option>
                          ))}
                        </select>
                      </label>
                      <label>
                        条目状态
                        <select
                          value={stateFilter}
                          onChange={(event) => setStateFilter(event.target.value)}
                        >
                          <option value="">全部状态</option>
                          <option value="captured">已归档</option>
                          <option value="missing">缺件</option>
                        </select>
                      </label>
                      <form className="ar-search" onSubmit={submitDetailQuery}>
                        <label htmlFor="ar-detail-query" className="ar-sr">
                          搜索条目
                        </label>
                        <input
                          id="ar-detail-query"
                          value={detailQuery}
                          onChange={(event) => setDetailQuery(event.target.value)}
                          placeholder="搜索标题 / 单号 / 类型"
                          maxLength={100}
                        />
                        <button type="submit" className="ar-button">
                          筛选
                        </button>
                      </form>
                    </div>

                    <p className="ar-kv">
                      <span>筛选结果</span>
                      <strong>
                        {detail.filtered_count} / {detail.total_count} 条 · 已归档{' '}
                        {detail.archive.item_count} · 缺件 {detail.archive.missing_count}
                      </strong>
                    </p>

                    {detail.items.length === 0 ? (
                      <p className="ar-muted">没有匹配的归档条目。</p>
                    ) : (
                      <div className="ar-table-wrap">
                        <table className="ar-table">
                          <thead>
                            <tr>
                              <th>#</th>
                              <th>分类</th>
                              <th>类型</th>
                              <th>编号</th>
                              <th>标题</th>
                              <th>版本 / 状态</th>
                              <th>条目状态</th>
                              <th>来源哈希 / 缺件原因</th>
                            </tr>
                          </thead>
                          <tbody>
                            {detail.items.map((item) => (
                              <ArchiveItemRow
                                key={`${item.ordinal}:${item.kind}:${item.ref_no}`}
                                item={item}
                                stateLabels={detail.state_labels}
                              />
                            ))}
                          </tbody>
                        </table>
                      </div>
                    )}
                  </>
                )}
              </section>
            </>
          )}
        </main>
      </div>
    </section>
  );
}

function ArchiveItemRow({
  item,
  stateLabels,
}: {
  item: ArchiveItem;
  stateLabels: Record<string, string>;
}) {
  return (
    <tr className={item.state === 'missing' ? 'ar-row-missing' : undefined}>
      <td>{item.ordinal}</td>
      <td>{item.category_label ?? item.category}</td>
      <td>{item.kind}</td>
      <td>{item.ref_no || '—'}</td>
      <td>{item.title || '—'}</td>
      <td>
        {[item.version && `V${item.version}`, item.status].filter(Boolean).join(' · ') || '—'}
      </td>
      <td>
        <span className={`ar-state ar-state-${item.state}`}>
          {stateLabels[item.state] ?? archiveStateLabel(item.state)}
        </span>
      </td>
      <td>
        {item.state === 'missing' ? (
          <span className="ar-missing-reason">{item.missing_reason || '缺件'}</span>
        ) : (
          <code title={item.sha256 ?? ''}>{shortDigest(item.sha256)}</code>
        )}
      </td>
    </tr>
  );
}

function makeIdempotencyKey(): string {
  const random = Math.random().toString(36).slice(2, 12);
  return `archive-${Date.now()}-${random}`;
}

function isAbort(failure: unknown): boolean {
  return failure instanceof DOMException && failure.name === 'AbortError';
}
