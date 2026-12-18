import { readFileSync } from 'node:fs';
import { checked } from './formal-fixtures';
import type { taxFullFixture } from './n04-tax-fixtures';
type FormalFixture = Awaited<ReturnType<typeof taxFullFixture>>;

const file = readFileSync('e2e/fixtures/tax06-fee.xlsx').toString('base64');

export async function prepare(request: Parameters<typeof taxFullFixture>[0], f: FormalFixture) {
  await checked(
    await request.post('/api/opening/accounts', {
      headers: f.headers,
      data: {
        ledger_id: f.ledger.id,
        code: '1122',
        name: '虚构驾驶员应收',
        category: 'asset',
        normal_balance: 'debit',
        effective_from: '2026-01',
        effective_to: '2026-12',
        reason: '规费批次专用应收科目',
      },
    }),
  );
  const subjects: Record<string, { id: string }> = {};
  for (const [kind, external, name] of [
    ['driver', 'D1', '张师傅'],
    ['driver', 'D2', '李师傅'],
    ['vehicle', 'V1', '京A1'],
    ['vehicle', 'V2', '京A2'],
  ]) {
    const created = await checked(
      await request.post(`/api/books/${f.book.id}/ledger/transport/subjects`, {
        headers: f.headers,
        data: { kind, external_id: external, display_name: name },
      }),
    );
    subjects[external] = created;
    const auxiliary = await checked(
      await request.post(`/api/books/${f.book.id}/ledger/entities`, {
        headers: f.headers,
        data: {
          kind: kind === 'driver' ? 'counterparty' : 'project',
          code: `FEE-${external}`,
          name: `规费辅助-${name}`,
        },
      }),
    );
    await checked(
      await request.post(`/api/books/${f.book.id}/ledger/transport/relations`, {
        headers: f.headers,
        data: {
          subject_id: created.id,
          target_id: auxiliary.id,
          contract_external_id: 'C1',
          operating_right: '虚构试点规费辅助映射',
          valid_from: '2026-10-01',
          valid_to: null,
        },
      }),
    );
  }
  for (const [driver, vehicle] of [
    ['D1', 'V1'],
    ['D2', 'V2'],
  ]) {
    await checked(
      await request.post(`/api/books/${f.book.id}/ledger/transport/assignments`, {
        headers: f.headers,
        data: {
          vehicle_id: subjects[vehicle].id,
          driver_id: subjects[driver].id,
          shift: 'full',
          contract_external_id: 'C1',
          valid_from: '2026-10-01',
          valid_to: '2026-10-03',
        },
      }),
    );
  }
  await checked(
    await request.post(`/api/books/${f.book.id}/imports`, {
      headers: f.headers,
      data: {
        source_name: '虚构规费到账银行文件',
        rows: [
          {
            external_id: 'FEE-BANK-UI-1',
            date: '2026-10-10',
            description: '张师傅规费到账',
            counterparty: '规费辅助-张师傅',
            amount: '90.00',
            direction: 'income',
            evidence_ref: '虚构规费到账回单，仅验证分配',
          },
          {
            external_id: 'FEE-BANK-UI-2',
            date: '2026-10-10',
            description: '李师傅规费到账',
            counterparty: '规费辅助-李师傅',
            amount: '100.00',
            direction: 'income',
            evidence_ref: '虚构李师傅规费到账回单',
          },
          {
            external_id: 'FEE-BANK-UI-3',
            date: '2026-10-11',
            description: '多收规费退款',
            counterparty: '规费辅助-李师傅',
            amount: '50.00',
            direction: 'expense',
            evidence_ref: '虚构退款银行回单',
          },
        ],
      },
    }),
    200,
  );
  await checked(
    await request.post(`/api/books/${f.book.id}/suggestions`, { headers: f.headers }),
    200,
  );
  await checked(
    await request.post(`/api/tax/books/${f.book.id}/sources`, {
      headers: f.headers,
      data: {
        filename: '规费.xlsx',
        content_base64: file,
        source_system: '客户运输台账',
        external_id: 'S-FEE-UI',
        version: 1,
        sheet_name: '运输明细',
        rule_version: 'tax-source-v1',
        column_map: {
          external_id: '行ID',
          date: '日期',
          description: '摘要',
          amount: '金额',
          quantity: '数量',
          target_id: '目标',
          driver_external_id: '驾驶员编号',
          vehicle_external_id: '车辆编号',
          discount: '优惠减免',
          adjustment: '调整',
          adjustment_reason: '调整原因',
        },
      },
    }),
  );
}
