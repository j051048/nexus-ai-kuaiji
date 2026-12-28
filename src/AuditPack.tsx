import { useEffect, useRef, useState } from 'react';
import { api, apiBlob, errorMessage } from './api';
import { archiveFileName, type ArchiveView } from './archive-types';
import type { Book, Session } from './types';

interface Inspection {
  book_id: string;
  company_id: string;
  archive_id: string;
  archive_sha256: string;
  period: string;
  fingerprint: string;
  original_count: number;
  voucher_count: number;
  missing_count: number;
  missing: { ordinal: number; title: string; reason: string }[];
  scope_note: string;
}

interface Props {
  session: Session;
  book: Book;
  archive: ArchiveView;
}

export function AuditPack({ session, book, archive }: Props) {
  const request = useRef<AbortController | null>(null);
  const [preview, setPreview] = useState<Inspection | null>(null);
  const [pending, setPending] = useState('');
  const [failure, setFailure] = useState('');
  const [downloaded, setDownloaded] = useState(false);
  useEffect(() => () => request.current?.abort(), []);
  if (
    !archive.is_current ||
    !book.permissions?.export ||
    book.company_id !== archive.company_id ||
    archive.period !== book.period ||
    book.id !== archive.book_id
  )
    return null;

  async function handle(download: boolean) {
    if (request.current) return;
    const controller = new AbortController();
    request.current = controller;
    const { signal } = controller;
    const path =
      '/books/' +
      encodeURIComponent(book.id) +
      '/archive/' +
      encodeURIComponent(archive.id) +
      '/audit-pack';
    setFailure('');
    setDownloaded(false);
    setPending(download ? '正在核验并打包…' : '正在检查…');
    try {
      if (!download) {
        const result = await api<Inspection>(path, session, { signal, force: true });
        if (signal.aborted) return;
        if (
          result.book_id !== book.id ||
          result.period !== book.period ||
          result.company_id !== book.company_id ||
          result.archive_id !== archive.id ||
          result.archive_sha256 !== archive.manifest_sha256 ||
          !/^[0-9a-f]{64}$/.test(result.fingerprint)
        )
          throw new Error('迎检资料和当前归档不一致，请刷新后重新检查。');
        setPreview(result);
      } else if (preview) {
        const blob = await apiBlob(path + '/download?fingerprint=' + preview.fingerprint, session, {
          signal,
        });
        if (signal.aborted) return;
        if (blob.type !== 'application/zip' || !blob.size)
          throw new Error('未收到有效的迎检包，请重新检查。');
        const url = URL.createObjectURL(blob);
        const link = document.createElement('a');
        link.href = url;
        link.download = '迎检-' + archiveFileName(book, archive);
        document.body.appendChild(link);
        link.click();
        link.remove();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
        setDownloaded(true);
      }
    } catch (error) {
      if (!signal.aborted) {
        setFailure(errorMessage(error));
        setPreview(null);
      }
    } finally {
      if (!signal.aborted) {
        setPending('');
        request.current = null;
      }
    }
  }

  return (
    <section aria-label="审计迎检资料包" className="ar-audit">
      <div className="ar-detail-head">
        <div>
          <strong>审计迎检资料包</strong>
          <p className="ar-muted">
            {book.company_name} · {book.period} · 本期账簿、凭证、报表与原件
          </p>
        </div>
        <button
          className="ar-button"
          type="button"
          onClick={() => handle(false)}
          disabled={!!pending}
        >
          {pending && !preview ? pending : '检查迎检资料'}
        </button>
      </div>
      {failure && (
        <p role="alert" className="ar-error">
          {failure}
        </p>
      )}
      {preview && (
        <>
          <p>
            凭证 {preview.voucher_count} 张 · 已登记原件 {preview.original_count} 份 · 缺件{' '}
            {preview.missing_count} 项
          </p>
          {preview.missing_count > 0 && (
            <div className="ar-audit-gaps">
              <strong>以下缺件随包列出，请核对后交付</strong>
              <ul>
                {preview.missing.map((item) => (
                  <li key={item.ordinal}>
                    {item.title} · {item.reason}
                  </li>
                ))}
              </ul>
              {preview.missing_count > preview.missing.length && (
                <p>此处列出前 {preview.missing.length} 项，全部缺件见包内 missing.csv。</p>
              )}
            </div>
          )}
          <p className="ar-muted">{preview.scope_note} 下载时逐份校验，校验失败将停止下载。</p>
          <button
            className="ar-button ar-button-primary"
            type="button"
            disabled={!!pending}
            onClick={() => handle(true)}
          >
            {pending || (preview.missing_count ? '下载迎检包（含缺件清单）' : '下载迎检包（ZIP）')}
          </button>
          {downloaded && <span role="status"> 已发起下载，请妥善保管原件。</span>}
        </>
      )}
    </section>
  );
}
