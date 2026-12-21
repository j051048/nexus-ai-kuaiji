// Only redirect a complete question for the current scope. Other requests stay with the intent guard.
const delivery =
  /^(?:请问)?(?:(?:为何|为什么)(?:这家(?:公司|企业))?(?:本月|本期|这个月)?|(?:这家(?:公司|企业))?(?:本月|本期|这个月)?(?:为何|为什么))(?:还)?(?:不能|无法)交付[?。]?$/u;
export function deliveryInquiry(text: string) {
  return delivery.test(text.normalize('NFKC').replace(/[ \t]/g, '').trim());
}
