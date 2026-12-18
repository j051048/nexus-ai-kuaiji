import { expect, test } from '@playwright/test';
import { checked, formalFixture } from './formal-fixtures';
import { pinPersona } from './n04-tax-fixtures';

for (const width of [1366, 390]) {
  test(
    width + ' 核对212张回单，定位9笔歧义与2笔错误，另查3笔重复',
    async ({ page, request }, info) => {
      const { company, book, headers, accounts, reviewer } = await formalFixture(
        request,
        true,
        '批量核对',
      );
      const bank = await checked(
        await request.post('/api/subledger/bank-accounts', {
          headers,
          data: {
            book_id: book.id,
            name: '合成银行户',
            ledger_account_id: accounts[0].id,
            ledger_account_version: 1,
            reason: '批量回单匹配核对',
          },
        }),
      );
      const lines = Array.from({ length: 199 }, (_, i) =>
        [
          'LS-' + i,
          '2026-10-15',
          company.name,
          '622200009999',
          '批量客户',
          '622200001111',
          '贷',
          i + 1,
          '90000.00',
          '规费',
          '十月规费',
          'HT-01',
          i === 198 ? '' : 'HX-' + i,
        ].join(','),
      );
      await checked(
        await request.post('/api/writeoff/imports', {
          headers: reviewer,
          data: {
            book_id: book.id,
            bank: 'chengdu_bank',
            kind: 'bank_statement',
            filename: 'statement.csv',
            bank_account_id: bank.id,
            reason: '批量合成银行流水',
            idempotency_key: crypto.randomUUID(),
            content: [
              '交易流水号,交易日期,账户名称,账号,对方户名,对方账号,借贷标志,发生额,账户余额,摘要,附言,关联合同号,关联回单号',
              ...lines,
            ].join('\n'),
          },
        }),
        200,
      );
      const rows = Array.from({ length: 209 }, (_, i) =>
        [
          'HX-' + i,
          i < 207 ? '2026-10-15' : '2026-11-15',
          '收款',
          '批量客户',
          '622200001111',
          company.name,
          '622200009999',
          Math.min(i + 1, 199),
          '规费',
          '十月规费',
          'HT-01',
        ].join(','),
      );
      const csv = [
        '回单编号,交易日期,回单类型,付款人名称,付款人账号,收款人名称,收款人账号,金额,用途,摘要,关联合同号',
        ...rows,
        ...rows.slice(0, 3),
      ].join('\n');
      await page.setViewportSize({ width, height: width === 390 ? 844 : 768 });
      await pinPersona(page, 'accountant');
      await page.goto('/');
      await page.getByRole('button', { name: '导入资料', exact: true }).click({ timeout: 20000 });
      const center = page.getByRole('region', { name: '资料导入中心' });
      await center.getByLabel('办理账套').selectOption(book.id);
      await center.getByLabel('本方账号').fill('622200009999');
      await center.getByLabel('粘贴表格').fill(csv);
      await center.getByRole('button', { name: '一键检查', exact: true }).click();
      const result = center.getByRole('region', { name: '核对结果' });
      await expect(result.getByRole('heading')).toContainText('已核对 212 笔 · 建议匹配 198 笔');
      await result.getByText('查看 11 笔问题').click();
      await expect(result.locator('.fic-row')).toHaveCount(11);
      await expect(result.locator('[data-status="review"]')).toHaveCount(9);
      await expect(result.locator('[data-status="error"]')).toHaveCount(2);
      await expect(result.getByText('确认并交接')).toBeDisabled();
      await result.scrollIntoViewIfNeeded();
      await page.screenshot({ path: info.outputPath('issues.png'), fullPage: true });
      await result.getByText('重复 3 笔').click();
      await expect(result.locator('.fic-row')).toHaveCount(3);
      await expect(result.getByText(/与第 .* 行重复/)).toHaveCount(3);
      await expect(result.getByText('确认并交接')).toBeDisabled();
    },
  );
}
