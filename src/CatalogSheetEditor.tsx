import { useEffect, useRef, useState } from 'react';
import { downloadCsv, MAX_CSV_BYTES, parseCsv } from './csv';
import {
  encodeSheet,
  headers,
  parseSheet,
  sheetOptions,
  sheetRows,
  toSheet,
  type SheetKind,
} from './catalog-sheet';

const pageSize = 20;
export default function CatalogSheetEditor({
  kind,
  text,
  busy,
  onChange,
}: {
  kind: SheetKind;
  text: string;
  busy: boolean;
  onChange: (value: string) => void;
}) {
  const [initial] = useState(text);
  const [rows, setRows] = useState(() => sheetRows(kind, initial));
  const [problem, setProblem] = useState('');
  const [loading, setLoading] = useState(false);
  const [start, setStart] = useState(0);
  const active = useRef(false);
  useEffect(() => {
    active.current = true;
    return () => {
      active.current = false;
    };
  }, []);
  const template = kind === 'template';
  const offset = template ? 6 : 0;
  const name = template ? '模板' : '科目';
  const columns = headers[kind];
  function update(next: string[][]) {
    setRows(next);
    try {
      const value = parseSheet(kind, encodeSheet([columns, ...next]), initial);
      setProblem('');
      onChange(value);
    } catch (error) {
      setProblem(error instanceof Error ? error.message : '请核对表格内容。');
      onChange('');
    }
  }
  async function load(file: File) {
    setLoading(true);
    setProblem('');
    onChange('');
    try {
      if (file.size > MAX_CSV_BYTES) throw new Error('表格过大，请拆分为不超过 2 MB 的文件。');
      const decoder = new TextDecoder('utf-8', { fatal: true });
      const csv = decoder.decode(await file.arrayBuffer());
      if (!active.current) return;
      const value = parseSheet(kind, csv, initial);
      setRows(
        parseCsv(csv)
          .slice(1)
          .map((row) => row.map((cell) => cell.trim())),
      );
      setStart(0);
      onChange(value);
    } catch (error) {
      if (active.current)
        setProblem(
          error instanceof TypeError
            ? '请选择 UTF-8 编码的 CSV 文件。'
            : error instanceof Error
              ? error.message
              : '表格读取失败，请重新导入。',
        );
    } finally {
      if (active.current) setLoading(false);
    }
  }
  function cell(i: number, j: number) {
    const opts = sheetOptions(columns[j]);
    const props = {
      'aria-label': j < offset ? columns[j] : '第 ' + (i + 1) + ' 行' + columns[j],
      value: rows[i][j],
      onChange: (event: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => {
        update(
          rows.map((row, n) =>
            i === n || j < offset ? row.map((c, k) => (k === j ? event.target.value : c)) : row,
          ),
        );
      },
    };
    return opts.length ? (
      <select {...props}>
        {opts.map((opt) => (
          <option key={opt}>{opt}</option>
        ))}
      </select>
    ) : (
      <input {...props} />
    );
  }
  return (
    <fieldset disabled={busy || loading} className="catalog-sheet">
      <div className="catalog-sheet-tools">
        <button
          type="button"
          className="button secondary"
          onClick={() => downloadCsv(toSheet(kind, initial), name + '表格.csv')}
        >
          下载{name}表格
        </button>
        <label>
          导入{name}表格
          <input
            type="file"
            accept=".csv,text/csv"
            onChange={(event) => {
              const f = event.target.files?.[0];
              event.target.value = '';
              if (f) void load(f);
            }}
          />
        </label>
        <button
          type="button"
          className="button secondary"
          onClick={() => {
            setStart(0);
            update(sheetRows(kind, initial));
          }}
        >
          恢复原表
        </button>
      </div>
      <p className="field-help">
        请使用 UTF-8 CSV，编码列按文本保存。
        {template
          ? '一次导入一份模板。示例按含税 113 元、不含税 100 元、税额 13 元演算。'
          : '辅助核算可填部门、交易对方、人员、项目，多项用顿号隔开。'}
      </p>
      {problem && (
        <p role="alert" className="form-error">
          {problem}
        </p>
      )}
      {loading && <p role="status">正在读取表格…</p>}
      {template && (
        <div className="catalog-sheet-fields">
          {columns.slice(0, offset).map((c, j) => (
            <label key={c}>
              {c}
              {cell(0, j)}
            </label>
          ))}
        </div>
      )}
      <div className="catalog-sheet-scroll">
        <table aria-label={name + '表格内容'}>
          <thead>
            <tr>
              {columns.slice(offset).map((c) => (
                <th key={c}>{c}</th>
              ))}
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            {rows.slice(start, start + pageSize).map((_, r) => {
              const i = start + r;
              return (
                <tr key={i}>
                  {columns.slice(offset).map((c, j) => (
                    <td key={c}>{cell(i, j + offset)}</td>
                  ))}
                  <td>
                    <button
                      type="button"
                      className="button secondary"
                      disabled={rows.length <= (template ? 2 : 1)}
                      onClick={() => {
                        if (rows.length - 1 === start) setStart(start - pageSize);
                        update(rows.filter((_, n) => n !== i));
                      }}
                    >
                      移除
                    </button>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <div className="catalog-sheet-tools">
        <button
          type="button"
          className="button secondary"
          disabled={rows.length >= (template ? 20 : 1000)}
          onClick={() => {
            setStart(Math.floor(rows.length / pageSize) * pageSize);
            update([
              ...rows,
              template
                ? [...rows[0].slice(0, offset), '', '借方', '含税金额']
                : ['', '', '费用', '借方', '启用', ''],
            ]);
          }}
        >
          {template ? '增行' : '添加科目'}
        </button>
        {rows.length > pageSize && (
          <>
            <button
              type="button"
              className="button secondary"
              disabled={!start}
              onClick={() => setStart(start - pageSize)}
            >
              上一页
            </button>
            <button
              type="button"
              className="button secondary"
              disabled={start + pageSize >= rows.length}
              onClick={() => setStart(start + pageSize)}
            >
              下一页
            </button>
          </>
        )}
        <span>
          {rows.length ? start + 1 : 0}–{Math.min(rows.length, start + pageSize)} / 共 {rows.length}{' '}
          行
        </span>
      </div>
    </fieldset>
  );
}
