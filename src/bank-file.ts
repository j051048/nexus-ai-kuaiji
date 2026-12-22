// Keep the original bytes for review and duplicate checks, even when the user
// sees a decoded preview. Pasted text is a separate UTF-8 submission.
export function bankFile(bytes: Uint8Array) {
  try {
    const content = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(bytes);
    return { text: content.replace(/^\uFEFF/, ''), content };
  } catch {
    let text: string;
    try {
      text = new TextDecoder('gb18030', { fatal: true }).decode(bytes);
    } catch {
      throw new Error('文件编码无法识别，请使用 UTF-8 或 GB18030 编码的 CSV');
    }
    let binary = '';
    for (let i = 0; i < bytes.length; i += 8192) {
      binary += String.fromCharCode(...bytes.subarray(i, i + 8192));
    }
    return { text, content: 'data:text/csv;base64,' + btoa(binary) };
  }
}
