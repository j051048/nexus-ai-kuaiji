import type { ReactNode } from 'react';

function renderInline(text: string, keyPrefix: string): ReactNode[] {
  const nodes: ReactNode[] = [];
  const pattern = /(\*\*[^*\n]+?\*\*|`[^`\n]+?`)/g;
  let lastIndex = 0;
  let match: RegExpExecArray | null;
  let seq = 0;
  while ((match = pattern.exec(text)) !== null) {
    if (match.index > lastIndex) {
      nodes.push(text.slice(lastIndex, match.index));
    }
    const token = match[0];
    if (token.startsWith('**') && token.endsWith('**')) {
      nodes.push(<strong key={`${keyPrefix}:b:${seq++}`}>{token.slice(2, -2)}</strong>);
    } else if (token.startsWith('`') && token.endsWith('`')) {
      nodes.push(
        <code className="ga-md-code" key={`${keyPrefix}:c:${seq++}`}>
          {token.slice(1, -1)}
        </code>,
      );
    }
    lastIndex = match.index + token.length;
  }
  if (lastIndex < text.length) {
    nodes.push(text.slice(lastIndex));
  }
  return nodes;
}

function splitTableRow(line: string): string[] {
  let trimmed = line.trim();
  if (trimmed.startsWith('|')) trimmed = trimmed.slice(1);
  if (trimmed.endsWith('|')) trimmed = trimmed.slice(0, -1);
  return trimmed.split('|').map((cell) => cell.trim());
}

function isTableDivider(line: string): boolean {
  const trimmed = line.trim();
  if (!trimmed.includes('-')) return false;
  return /^\|?(\s*:?-{2,}:?\s*\|)+\s*:?-{2,}:?\s*\|?$/.test(trimmed);
}

function looksNumericCell(cell: string): boolean {
  return /^[+-]?[¥￥]?\d[\d,.]*(?:\s*(?:元|万元|%|份|条|笔|家))?$/.test(cell.trim());
}

export function AssistantMarkdown({ content }: { content: string }) {
  const lines = (content || '').replace(/\r\n/g, '\n').split('\n');
  const blocks: ReactNode[] = [];
  let i = 0;
  let blockKey = 0;

  while (i < lines.length) {
    const raw = lines[i];
    const trimmed = raw.trim();
    if (!trimmed) {
      i += 1;
      continue;
    }

    // 标题行
    const heading = trimmed.match(/^(#{1,4})\s+(.+)$/);
    if (heading) {
      blocks.push(
        <h4 className="ga-md-heading" key={`h:${blockKey++}`}>
          {renderInline(heading[2], `h:${blockKey}`)}
        </h4>,
      );
      i += 1;
      continue;
    }

    // 表格块（表头 + 分隔行 + 数据行）
    if (trimmed.includes('|') && i + 1 < lines.length && isTableDivider(lines[i + 1])) {
      const header = splitTableRow(trimmed);
      i += 2;
      const rows: string[][] = [];
      while (i < lines.length && lines[i].trim() && lines[i].includes('|')) {
        rows.push(splitTableRow(lines[i]));
        i += 1;
      }
      const keyId = blockKey++;
      blocks.push(
        <div className="ga-md-table-wrap" key={`tbl:${keyId}`}>
          <table className="ga-md-table">
            <thead>
              <tr>
                {header.map((col, idx) => (
                  <th key={`th:${keyId}:${idx}`}>{renderInline(col, `th:${keyId}:${idx}`)}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((row, rIdx) => (
                <tr key={`tr:${keyId}:${rIdx}`}>
                  {header.map((_, cIdx) => {
                    const cell = row[cIdx] ?? '';
                    return (
                      <td
                        key={`td:${keyId}:${rIdx}:${cIdx}`}
                        className={looksNumericCell(cell) ? 'is-num' : undefined}
                      >
                        {renderInline(cell, `td:${keyId}:${rIdx}:${cIdx}`)}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>,
      );
      continue;
    }

    // 无序列表
    if (/^[-*•]\s+/.test(trimmed)) {
      const items: string[] = [];
      while (i < lines.length && /^[-*•]\s+/.test(lines[i].trim())) {
        items.push(lines[i].trim().replace(/^[-*•]\s+/, ''));
        i += 1;
      }
      const keyId = blockKey++;
      blocks.push(
        <ul className="ga-md-list" key={`ul:${keyId}`}>
          {items.map((item, idx) => (
            <li key={`li:${keyId}:${idx}`}>{renderInline(item, `li:${keyId}:${idx}`)}</li>
          ))}
        </ul>,
      );
      continue;
    }

    // 有序列表
    if (/^\d+[.、)]\s+/.test(trimmed)) {
      const items: string[] = [];
      while (i < lines.length && /^\d+[.、)]\s+/.test(lines[i].trim())) {
        items.push(lines[i].trim().replace(/^\d+[.、)]\s+/, ''));
        i += 1;
      }
      const keyId = blockKey++;
      blocks.push(
        <ol className="ga-md-list is-ordered" key={`ol:${keyId}`}>
          {items.map((item, idx) => (
            <li key={`oli:${keyId}:${idx}`}>{renderInline(item, `oli:${keyId}:${idx}`)}</li>
          ))}
        </ol>,
      );
      continue;
    }

    // 普通段落（合并连续普通文本行）
    const paraLines: string[] = [];
    while (i < lines.length) {
      const cur = lines[i].trim();
      if (
        !cur ||
        /^#{1,4}\s+/.test(cur) ||
        /^[-*•]\s+/.test(cur) ||
        /^\d+[.、)]\s+/.test(cur) ||
        (cur.includes('|') && i + 1 < lines.length && isTableDivider(lines[i + 1]))
      ) {
        break;
      }
      paraLines.push(cur);
      i += 1;
    }
    const keyId = blockKey++;
    blocks.push(
      <p className="ga-md-paragraph" key={`p:${keyId}`}>
        {paraLines.map((line, idx) => (
          <span key={`pl:${keyId}:${idx}`}>
            {idx > 0 && <br />}
            {renderInline(line, `pl:${keyId}:${idx}`)}
          </span>
        ))}
      </p>,
    );
  }

  return <div className="ga-md-body">{blocks}</div>;
}
