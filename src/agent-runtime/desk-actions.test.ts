import { it, expect } from 'vitest';
import { deliveryInquiry } from './desk-actions';
it.each([
  '为什么这家公司本月还不能交付？',
  '这家企业本月为什么无法交付？',
  '本期为何不能交付',
  '为什么本月不能交付',
])('只读交付询问 %s', (text) => {
  expect(deliveryInquiry(text)).toBe(true);
});
it.each([
  '上月为什么不能交付',
  '为什么不能交付？直接签收',
  '请签收',
  '为什么无法交付并导出',
  '为什么甲公司本月不能交付',
  '为什么上期不能交付',
])('不代选其他范围、不接手混合命令 %s', (text) => {
  expect(deliveryInquiry(text)).toBe(false);
});
