import { readFileSync } from 'node:fs';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { PayrollWorkbench } from './PayrollWorkbench';
import {
  isPayrollDate,
  isPayrollPeriod,
  payrollAccountKeyLabels,
  payrollBoundaryNotice,
  payrollBookIsRehearsal,
  payrollBookPurposeLabel,
  payrollCalcKindLabels,
  payrollCentsToInput,
  payrollCategoryLabels,
  payrollMoneyText,
  payrollPolicyNotice,
  payrollQuery,
  payrollRateText,
  payrollRefusalMessages,
  payrollRequestStatusLabels,
  payrollRunNotice,
  payrollRunStatusLabels,
  payrollSideLabels,
  payrollStatusLabels,
  payrollSyntheticReminder,
  payrollFormalNotice,
  payrollRehearsalNotice,
  payrollTabs,
  payrollVoucherKindLabels,
  payrollVoucherNotice,
  payrollYuanToCents,
} from './payroll-types';
import { ledgerSections } from './ledgers-types';
import type { Book, Session } from './types';

const session: Session = {
  token: 'offline-test',
  mode: 'local',
  firm_name: '虚构共享财务中心',
  user_name: '测试用户',
  firm_id: 'firm-1',
  user_id: 'user-1',
  role: 'reviewer',
  scope_key: 'firm-1:user-1',
};

const book: Book = {
  id: 'book-1',
  name: '2026年10月账套',
  period: '2026-10',
  pending_count: 0,
  exception_count: 0,
  approved_count: 0,
  company_id: 'company-1',
  company_name: '合成客运有限公司',
  permissions: {
    edit: true,
    review: true,
    export: true,
    manage: true,
    pay: false,
  },
};

describe('H1 工资与社保类型、边界文案与工具', () => {
  it('七个分区与关键边界提示完整', () => {
    expect(payrollTabs.map((item) => item.id)).toEqual([
      'overview',
      'policies',
      'items',
      'employees',
      'runs',
      'payments',
      'vouchers',
    ]);
    expect(payrollTabs.map((item) => item.label)).toEqual([
      '工资概览',
      '政策版本',
      '工资项目规则',
      '合成员工',
      '工资批次',
      '发放登记',
      '凭证申请与事件',
    ]);
    expect(payrollBoundaryNotice).toContain('不内置任何法定税率');
    expect(payrollBoundaryNotice).toContain('不连接银行');
    expect(payrollBoundaryNotice).toContain('不代发工资');
    expect(payrollBoundaryNotice).toContain('不替代个人所得税申报');
    expect(payrollBoundaryNotice).toContain('不自动审批或过账');
    expect(payrollBoundaryNotice).toContain('合成数据');
    expect(payrollPolicyNotice).toContain('不内置任何法定数值');
    expect(payrollPolicyNotice).toContain('创建人以外的复核人');
    expect(payrollRunNotice).toContain('逐分');
    expect(payrollRunNotice).toContain('不可修改');
    expect(payrollVoucherNotice).toContain('不审批、不过账');
    expect(payrollVoucherNotice).toContain('必须先登记发放事实');
    expect(payrollVoucherNotice).toContain('不发起银行付款');
    expect(payrollSyntheticReminder).toContain('合成员工');
    expect(payrollSyntheticReminder).toContain('不要录入真实员工身份信息');
  });

  it('标签映射完整且无缺失', () => {
    expect(payrollStatusLabels.draft).toBe('待独立确认');
    expect(payrollStatusLabels.active).toBe('现行生效');
    expect(payrollStatusLabels.superseded).toBe('已被新版本替代');
    expect(payrollRunStatusLabels.draft).toBe('待复核');
    expect(payrollRunStatusLabels.reviewed).toBe('已复核');
    expect(payrollCategoryLabels.earning).toBe('收入项');
    expect(payrollCategoryLabels.deduction).toBe('扣减项');
    expect(payrollCalcKindLabels.fixed).toContain('每期固定金额');
    expect(payrollCalcKindLabels.per_unit).toContain('单位数量');
    expect(payrollCalcKindLabels.percent).toContain('百分比');
    expect(payrollSideLabels.employee).toBe('个人部分');
    expect(payrollSideLabels.employer).toBe('单位部分');
    expect(payrollVoucherKindLabels.accrual).toContain('计提');
    expect(payrollVoucherKindLabels.payment).toContain('发放');
    expect(payrollRequestStatusLabels.pending).toBe('待独立复核');
    expect(payrollRequestStatusLabels.approved).toBe('已批准待过账');
    expect(payrollRequestStatusLabels.rejected).toBe('已驳回');
    expect(payrollRequestStatusLabels.posted).toBe('已过账');
    expect(payrollAccountKeyLabels.expense).toContain('工资费用科目');
    expect(payrollAccountKeyLabels.payable_salary).toContain('应付职工薪酬');
    expect(payrollAccountKeyLabels.payable_social).toContain('单位社保');
    expect(payrollAccountKeyLabels.payable_iit).toContain('个人所得税');
    expect(payrollAccountKeyLabels.receivable_social).toContain('个人社保');
    expect(payrollAccountKeyLabels.other_deductions).toContain('代扣扣减项');
    expect(payrollAccountKeyLabels.bank).toContain('银行存款');
    expect(payrollRefusalMessages.no_policy).toContain('没有已确认的工资政策版本');
    expect(payrollRefusalMessages.no_bracket).toContain('税率档');
  });

  it('查询参数跳过空值并正确编码', () => {
    expect(
      payrollQuery({
        book_id: 'book-1',
        period: '',
        status: undefined,
        page: null,
      }),
    ).toBe('book_id=book-1');
    expect(payrollQuery({ book_id: 'book 1', period: '2026-10' })).toBe(
      'book_id=book+1&period=2026-10',
    );
  });

  it('期间、日期校验与逐分换算确定且不走浮点', () => {
    expect(isPayrollPeriod('2026-10')).toBe(true);
    expect(isPayrollPeriod('2026-13')).toBe(false);
    expect(isPayrollPeriod('2026-1')).toBe(false);
    expect(isPayrollDate('2026-10-31')).toBe(true);
    expect(isPayrollDate('2026-02-29')).toBe(false);
    expect(isPayrollDate('2024-02-29')).toBe(true);
    expect(isPayrollDate('2026-10-3')).toBe(false);
    expect(payrollMoneyText(0)).toBe('0.00');
    expect(payrollMoneyText(605130)).toBe('6,051.30');
    expect(payrollMoneyText(30)).toBe('0.30');
    expect(payrollMoneyText(-300)).toBe('-3.00');
    expect(payrollMoneyText(null)).toBe('—');
    expect(payrollRateText(300)).toBe('3%');
    expect(payrollRateText(25)).toBe('0.25%');
    expect(payrollRateText(100)).toBe('1%');
    expect(payrollYuanToCents('1234.56')).toBe(123456);
    expect(payrollYuanToCents('0.1')).toBe(10);
    expect(payrollYuanToCents('0.01')).toBe(1);
    expect(payrollYuanToCents('0.30')).toBe(30);
    expect(payrollYuanToCents('10000')).toBe(1000000);
    expect(payrollYuanToCents('0')).toBe(0);
    expect(payrollYuanToCents('1,000')).toBeNull();
    expect(payrollYuanToCents('1.234')).toBeNull();
    expect(payrollYuanToCents('-1')).toBeNull();
    expect(payrollYuanToCents('.5')).toBeNull();
    expect(payrollYuanToCents('abc')).toBeNull();
    expect(payrollCentsToInput(123456)).toBe('1234.56');
    expect(payrollCentsToInput(0)).toBe('0.00');
    expect(payrollCentsToInput(5)).toBe('0.05');
  });
});

describe('H1 工资与社保挂载与渲染', () => {
  it('单据工作台分区包含工资与社保，且挂载 PayrollWorkbench', () => {
    const ids = ledgerSections.map((item) => item.id);
    expect(ids).toContain('payroll');
    expect(ledgerSections.find((item) => item.id === 'payroll')?.label).toBe('工资与社保');
    const hint = ledgerSections.find((item) => item.id === 'payroll')?.hint ?? '';
    expect(hint).toContain('政策版本');
    expect(hint).toContain('合成');
    expect(hint).toContain('不内置法定税率');
    expect(hint).toContain('不代发工资');
    expect(hint).toContain('不直连个税申报');
    expect(hint).toContain('不自动审批或过账');
    const source = readFileSync(new URL('./DocumentsWorkbench.tsx', import.meta.url), 'utf8');
    expect(source).toContain("import { PayrollWorkbench } from './PayrollWorkbench'");
    expect(source).toContain("section === 'payroll'");
    expect(source).toContain('<PayrollWorkbench');
  });

  it('静态渲染包含分区入口、边界提示与账套选择，不出现 undefined', () => {
    const emptyHtml = renderToStaticMarkup(
      createElement(PayrollWorkbench, {
        session,
        books: [],
        bookId: '',
        onBookChange: () => {},
      }),
    );
    expect(emptyHtml).toContain('工资与社保');
    expect(emptyHtml).toContain('请选择账套后使用工资与社保');
    expect(emptyHtml).toContain('不内置任何法定税率');
    expect(emptyHtml).not.toContain('undefined');

    const html = renderToStaticMarkup(
      createElement(PayrollWorkbench, {
        session,
        books: [book],
        bookId: book.id,
        onBookChange: () => {},
      }),
    );
    expect(html).toContain('工资与社保');
    expect(html).toContain('工资概览');
    expect(html).toContain('政策版本');
    expect(html).toContain('工资项目规则');
    expect(html).toContain('合成员工');
    expect(html).toContain('工资批次');
    expect(html).toContain('发放登记');
    expect(html).toContain('凭证申请与事件');
    expect(html).toContain('合成客运有限公司');
    expect(html).toContain('2026-10');
    expect(html).toContain('不代发工资');
    expect(html).toContain('不自动审批或过账');
    expect(html).toContain('不直连个税申报');
    expect(html).not.toContain('undefined');
  });

  it('工作台覆盖全部工资接口且不含直连银行、自动发薪或自动过账调用', () => {
    const source = readFileSync(new URL('./PayrollWorkbench.tsx', import.meta.url), 'utf8');
    for (const path of [
      '/payroll/overview?',
      '/payroll/policies?',
      '/payroll/policies',
      '/confirm',
      '/payroll/items?',
      '/payroll/items',
      '/payroll/employees?',
      '/payroll/employees',
      '/payroll/runs?',
      '/payroll/runs',
      '/review',
      '/voucher-links',
      '/payroll/payments?',
      '/payroll/payments',
      '/payroll/events?',
    ]) {
      expect(source).toContain(path);
    }
    // 只登记/复核/生成手工凭证申请，不包含直连银行、自动发薪、个税申报或自动过账的调用。
    expect(source).not.toContain('etax');
    expect(source).not.toContain('auto-post');
    expect(source).not.toContain('auto-approve');
    expect(source).not.toContain('http://');
    expect(source).not.toContain('https://');
    expect(source).toContain('独立复核');
    expect(source).toContain('幂等键');
    expect(source).toContain('仅人工登记');
  });

  it('账套用途徽标与演练/正式提示按账套用途渲染，未知用途按正式处理', () => {
    expect(payrollBookIsRehearsal(book)).toBe(false);
    expect(payrollBookIsRehearsal({ purpose: 'unknown' })).toBe(false);
    expect(payrollBookIsRehearsal({ purpose: undefined })).toBe(false);
    expect(payrollBookIsRehearsal({ purpose: 'rehearsal' })).toBe(true);
    expect(payrollBookIsRehearsal(null)).toBe(false);
    expect(payrollBookPurposeLabel({ purpose: 'rehearsal' })).toBe('演练账套');
    expect(payrollBookPurposeLabel({ purpose: 'formal' })).toBe('正式账套');
    expect(payrollBookPurposeLabel({ purpose: 'unknown' })).toBe('正式账套');
    expect(payrollRehearsalNotice).toContain('演练输出仅用于演练与内部核对');
    expect(payrollFormalNotice).toContain('服务端拒绝合成工资数据流入');
    expect(payrollFormalNotice).toContain('只读盘点');
    expect(payrollFormalNotice).toContain('不自动修改');

    const formalHtml = renderToStaticMarkup(
      createElement(PayrollWorkbench, {
        session,
        books: [book],
        bookId: book.id,
        onBookChange: () => {},
      }),
    );
    expect(formalHtml).toContain('正式账套');
    expect(formalHtml).toContain('py-purpose-banner is-formal');
    expect(formalHtml).toContain('服务端拒绝合成工资数据流入');
    expect(formalHtml).toContain('只读盘点');
    expect(formalHtml).not.toContain(payrollRehearsalNotice);
    expect(formalHtml).toContain('仅合成员工数据');

    const rehearsalBook: Book = { ...book, purpose: 'rehearsal' };
    const rehearsalHtml = renderToStaticMarkup(
      createElement(PayrollWorkbench, {
        session,
        books: [rehearsalBook],
        bookId: rehearsalBook.id,
        onBookChange: () => {},
      }),
    );
    expect(rehearsalHtml).toContain('演练账套');
    expect(rehearsalHtml).toContain('py-purpose-banner is-rehearsal');
    expect(rehearsalHtml).toContain(payrollRehearsalNotice);
    expect(rehearsalHtml).not.toContain(payrollFormalNotice);
    expect(rehearsalHtml).not.toContain('undefined');
  });
});
