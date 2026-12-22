import { expect, test } from 'vitest';
import { bankFile } from './bank-file';

test('保留 GB18030 原始字节，预览能读中文，UTF-8 原件不丢 BOM', () => {
  const gb = bankFile(new Uint8Array([0xd2, 0xf8, 0xd0, 0xd0]));
  expect(gb.text).toBe('银行');
  expect(gb.content).toBe('data:text/csv;base64,0vjQ0A==');
  const bom = bankFile(new TextEncoder().encode('\uFEFF银行'));
  expect(bom.text).toBe('银行');
  expect(bom.content).toBe('\uFEFF银行');
  expect(() => bankFile(new Uint8Array([0x81]))).toThrow(/编码/);
});
