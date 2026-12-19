import { describe, expect, it } from 'vitest';
import { taxIdCommand } from './admin-tax';

describe('企业税号变更', () => {
  it('改名绝不回传显示的税号或隐藏输入', () => {
    expect(taxIdCommand('keep', '9133****8899', false)).toEqual({});
    expect(taxIdCommand('keep', 'TS123', true)).toEqual({});
  });
  it('掩码、空值、未确认变更不能提交', () => {
    for (const value of ['', '  ', '9133****8899', '＊＊', '91••']) {
      expect(taxIdCommand('replace', value, true)).toBeNull();
    }
    expect(taxIdCommand('replace', 'TS123', false)).toBeNull();
    expect(taxIdCommand('clear', 'TS123', false)).toBeNull();
  });
  it('确认清空和确认修改为独立的命令', () => {
    expect(taxIdCommand('replace', ' TS123 ', true)).toEqual({
      tax_id_action: 'replace',
      tax_id: 'TS123',
      confirm_tax_id: true,
    });
    expect(taxIdCommand('clear', 'TS123', true)).toEqual({
      tax_id_action: 'clear',
      confirm_tax_id: true,
    });
  });
});
