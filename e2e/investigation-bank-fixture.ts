import { expect, type APIRequestContext } from '@playwright/test';
import { checked, formalFixture } from './formal-fixtures';

const ICBC_RECEIPT_HEADER =
  '回单编号,记账日期,业务类型,付款人户名,付款人账号,收款人户名,收款人账号,金额(小写),摘要,交易用途,合同编号';
const ICBC_STATEMENT_HEADER =
  '交易序号,交易日期,账户户名,账号,对方单位名称,对方账号,借贷标志,发生额,账户余额,摘要,附言,合同编号,关联回单号';

export async function investigationBankFixture(request: APIRequestContext) {
  const f = await formalFixture(request, false, '业务调查');
  const tag = crypto.randomUUID().replace(/-/g, '').slice(0, 8);
  const supplierName = `虚构调查供方-${tag}`;
  const contractNo = `HT-${tag}`;
  const receiptNo = `RC-${tag}`;
  const serialNo = `ST-${tag}`;

  await checked(
    await request.post('/api/subledger/control-accounts', {
      headers: f.headers,
      data: {
        book_id: f.book.id,
        kind: 'payable',
        control_account_id: f.accounts[1].id,
        control_account_version: 1,
        effective_from: '2026-01',
        reason: '虚构应付控制科目配置',
      },
    }),
  );
  const supplier = await checked(
    await request.post(`/api/books/${f.book.id}/ledger/entities`, {
      headers: f.headers,
      data: { kind: 'counterparty', code: `BI-${tag}`, name: supplierName },
    }),
  );
  const bank = await checked(
    await request.post('/api/subledger/bank-accounts', {
      headers: f.headers,
      data: {
        book_id: f.book.id,
        name: `虚构调查基本户-${tag}`,
        currency: 'CNY',
        ledger_account_id: f.accounts[0].id,
        ledger_account_version: 1,
        aux: {},
        reason: '虚构银行账户映射',
      },
    }),
  );
  const item = await checked(
    await request.post('/api/subledger/items', {
      headers: f.headers,
      data: {
        book_id: f.book.id,
        kind: 'payable',
        counterparty_id: supplier.id,
        control_account_id: f.accounts[1].id,
        control_account_version: 1,
        original_date: '2026-10-05',
        due_date: '2026-10-28',
        amount: '1200.00',
        reason: '虚构未结应付款项',
      },
    }),
  );
  await checked(
    await request.post('/api/writeoff/imports', {
      headers: f.reviewer,
      data: {
        book_id: f.book.id,
        bank: 'icbc',
        kind: 'bank_statement',
        filename: `icbc-statement-${tag}.csv`,
        content: [
          ICBC_STATEMENT_HEADER,
          [
            serialNo,
            '2026-10-20',
            f.company.name,
            '622200001234',
            supplierName,
            '622200009999',
            '借',
            '1200.00',
            '8800.00',
            '虚构货款',
            '虚构付款',
            contractNo,
            receiptNo,
          ].join(','),
        ].join('\n'),
        bank_account_id: bank.id,
        idempotency_key: `opt11-e2e-statement-${tag}`,
        reason: '本地浏览器虚构流水导入',
      },
    }),
    200,
  );
  const receiptResp = await checked(
    await request.post('/api/writeoff/imports', {
      headers: f.headers,
      data: {
        book_id: f.book.id,
        bank: 'icbc',
        kind: 'bank_receipt',
        filename: `icbc-receipt-${tag}.csv`,
        content: [
          ICBC_RECEIPT_HEADER,
          [
            receiptNo,
            '2026-10-20',
            '付款',
            f.company.name,
            '622200001234',
            supplierName,
            '622200009999',
            '1200.00',
            '虚构货款',
            '虚构付款',
            contractNo,
          ].join(','),
        ].join('\n'),
        idempotency_key: `opt11-e2e-receipt-${tag}`,
        reason: '本地浏览器虚构回单导入',
      },
    }),
    200,
  );
  const receiptId = receiptResp.created.receipts[0] as string;
  expect(receiptId).toBeTruthy();

  return { f, receiptId, item };
}
