import { useEffect, useRef, useState } from 'react';
import { apiBlob, errorMessage } from './api';
import type { FormalVoucher, OriginalFile } from './formal-books-types';
import type { Session } from './types';

export function originalPath(book: string, file: OriginalFile) {
  const [b, owner, id] = [book, file.owner_id, file.id].map((part) => {
    if (!part || part === '.' || part === '..' || /[\\/]/.test(part))
      throw new Error('原件编号有误，请刷新后查看');
    return encodeURIComponent(part);
  });
  switch (file.kind) {
    case 'industry_sheet':
      if (!/^[0-9a-f]{32}$/.test(id)) throw new Error('原表编号有误，请刷新后查看');
      return '/fsc/books/' + b + '/original-sheet/' + id + '/file';
    case 'bank':
      return '/books/' + b + '/import-wizard/files/' + id;
    case 'business':
      return '/business/attachments/' + id + '/content';
    case 'source':
      return '/tax/books/' + b + '/sources/' + owner + '/originals/' + id;
    case 'document':
      return '/books/' + b + '/documents/' + owner + '/attachments/' + id + '/content';
  }
}
const names = {
  business: '业务附件',
  bank: '银行文件',
  source: '来源附件',
  document: '单据附件',
  industry_sheet: '行业原表',
};

export function VoucherOriginals({ session, detail }: { session: Session; detail: FormalVoucher }) {
  const active = useRef<AbortController>();
  const [busy, saving] = useState('');
  const [error, fail] = useState('');
  useEffect(() => () => active.current?.abort(), [session.scope_key, detail.voucher.id]);
  if (!detail.originals) return null;
  if (!detail.originals.length) return <small>未关联可查原件</small>;
  async function download(file: OriginalFile) {
    if (active.current) return;
    const request = new AbortController();
    active.current = request;
    saving(file.id);
    fail('');
    try {
      const blob = await apiBlob(originalPath(detail.voucher.book_id, file), session, {
        signal: request.signal,
      });
      if (request.signal.aborted) return;
      const link = document.createElement('a'),
        url = URL.createObjectURL(blob);
      link.href = url;
      link.download = file.name;
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 2000);
    } catch (error) {
      if (!request.signal.aborted) fail(errorMessage(error));
    } finally {
      if (!request.signal.aborted) {
        saving('');
        active.current = undefined;
      }
    }
  }
  return (
    <div aria-label="关联原件" role="group">
      {detail.originals.map((file) => (
        <button
          type="button"
          className="button text"
          disabled={!!busy}
          key={file.kind + file.id}
          onClick={() => void download(file)}
        >
          {busy === file.id ? '下载中…' : '下载' + names[file.kind]} · {file.name}
        </button>
      ))}
      {error && <p role="alert">{error}</p>}
    </div>
  );
}
