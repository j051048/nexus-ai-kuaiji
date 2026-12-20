import { describe, expect, it } from 'vitest';
import { parseLookupNumber, documentJump } from './document-lookup';

describe('快速查找业务单据', () => {
  it('完整单号可直接粘贴，支持数字键盘与全角横线', () => {
    expect(parseLookupNumber(' 记-202610-0001 ')).toBe('记-202610-0001');
    expect(parseLookupNumber('202610-0001')).toBe('记-202610-0001');
    expect(parseLookupNumber('记－202610－10000')).toBe('记-202610-10000');
  });
  it('不把局部序号、无效月份或部门名称当作跨单位查询', () => {
    for (const value of ['0001', '202610-123', '记-202613-0001', '记-202610-00%', '公司']) {
      expect(parseLookupNumber(value)).toBeNull();
    }
  });
  it('绑定到原单位原账套原版本，不通过单号猜测目标', () => {
    expect(
      documentJump({
        document_id: 'd',
        document_no: '记-202610-0001',
        book_id: 'b',
        book_name: '甲',
        company_id: 'c',
        company_name: '单位',
        version: 7,
        period: '2026-10',
        type_label: '付款台账',
        status_label: '待复核',
      }),
    ).toEqual({
      bookId: 'b',
      companyId: 'c',
      period: '2026-10',
      documentId: 'd',
      version: '7',
      section: 'documents',
    });
  });
});
