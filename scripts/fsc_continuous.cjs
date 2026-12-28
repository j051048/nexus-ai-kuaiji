// Local PG17 + GoTrue only. The server prepares zero opening balances and roles,
// never a source, draft, posted voucher, closed month, package or archive.
const fs = require('node:fs/promises');
module.exports = async function continuous(options) {
  const { expect, url, out, info } = options;
  const click = (p, name) => p.getByRole('button', { name, exact: true }).click();
  await require('./soe_sheet_browser.cjs')(
    options,
    async ({ a, b, e, history, book, width, capture, login, raw }) => {
      let current = e;
      async function go(role, view, extra = '') {
        current = await login(role, url(view, book, extra));
        return current;
      }
      async function books(role) {
        const p = await go(role, 'formal-books');
        const r = p.getByRole('region', { name: '正式月结与报表发布', exact: true });
        const title = p.getByText('正式月结与报表发布（对账、独立复核、锁期）', { exact: true });
        await expect(r.or(title).first()).toBeVisible();
        if (!(await r.isVisible())) await title.click();
        await r
          .getByLabel('办理说明（至少 3 字）')
          .fill('核对本月两张合成管理费用凭证合计 21.03 元');
        const select = r.getByLabel('本次报表版本');
        if ((await select.locator('option').count()) === 2) await select.selectOption({ index: 1 });
        return r;
      }
      try {
        e = await go('E', 'workbench', '&desk=import');
        const sheet = await history(e);
        await expect(sheet).toContainText('内部已记账 0 张');
        await sheet.getByLabel(/已核对记账日期和金额/).check();
        await click(sheet, '确认内部记账');
        await expect(sheet).toContainText('内部已记账 2 张');
        await capture(e, 'posted');
        let r = await books('B');
        await click(r, '生成正式报表');
        await click(r, '核验报表勾稽');
        await expect(r).toContainText('待独立复核');
        r = await books('E');
        await click(r, '独立复核报表');
        await expect(r).toContainText('报表已独立复核');
        r = await books('B');
        await click(r, '生成月结预检');
        await expect(r).toContainText('预检通过');
        r = await books('E');
        e = current;
        await click(r, '独立复核月结预检');
        await click(r, '确认正式锁期');
        await e.getByRole('dialog').getByRole('textbox').fill(book.period);
        await click(e.getByRole('dialog'), '确认正式锁期');
        await click(r, '发布正式报表');
        await expect(r).toContainText('正式报表已发布');
        await capture(e, 'published');
        const exportView = async (role) => {
          const p = await go(role, 'documents');
          await click(p, '主账设置与 T+ 交接');
          const panel = p.locator('.tp');
          await panel.locator('select').first().selectOption(book.id);
          await click(panel, '导出批次');
          return p;
        };
        e = await exportView('E');
        await click(e, '核对待交接凭证');
        await expect(e.getByText(/预览核对.*借方/)).toContainText('21.03');
        await click(e, '确认复核并交档案岗');
        await expect(e.getByText(/已交档案岗领取/)).toBeVisible();
        a = await exportView('A');
        const received = a.waitForResponse(
          (res) => res.request().method() === 'POST' && res.url().endsWith('/tplus/export-batches'),
        );
        await click(a, '领取已复核凭证');
        const issued = await (await received).json();
        expect(issued.batch.total_debit_cents).toBe(2103);
        expect(issued.items.map((i) => i.debit_cents).sort()).toEqual([1003, 1100]);
        const [handoff] = await Promise.all([a.waitForEvent('download'), click(a, '下载 CSV v1')]);
        await handoff.saveAs(out + '-handoff-' + width + '.csv');
        await click(a.locator('.tp'), '回执登记');
        await a.getByLabel('选择导出批次').selectOption(issued.batch.id);
        await click(a, '填入空白回执模板');
        const body = a.getByLabel('回执 CSV 内容');
        const [title, ...lines] = (await body.inputValue()).trim().split(/\r?\n/);
        expect(lines.length).toBe(2);
        // Only the identifiers are copied. Amounts are checked against the
        // independent synthetic expense sheet, not populated by the template.
        const proof = lines.map((line, i) => {
          expect(line.endsWith(',,,,,,')).toBeTruthy();
          const item = issued.items.find((x) => line.includes(x.item_key));
          const amount = item.debit_cents === 1003 ? '10.03' : '11.00';
          return [
            line.slice(0, -6),
            '模拟记-' + (i + 1),
            amount,
            amount,
            '',
            '已记账',
            '本机模拟回执',
          ].join(',');
        });
        await body.fill([title, ...proof].join('\n'));
        await a.getByLabel('回执引用', { exact: true }).fill('本机合成回执-' + width);
        await click(a, '提交回执（逐分核对）');
        await expect(a.locator('.tp')).toContainText(/回执登记已记账\s*2\s*\/\s*2/);
        await capture(a, 'handoff');
        e = await go('E', 'delivery');
        const panel = e.getByRole('region', { name: '月度交付包', exact: true });
        const selector = panel.getByLabel('交付报表版本');
        const present = selector.locator('option:not([value=""])');
        await expect(present).toHaveCount(1);
        await selector.selectOption(await present.getAttribute('value'));
        await panel.getByLabel('交付或签收说明', { exact: true }).fill('合成原表签收演练');
        await panel.getByLabel('我已核对本企业、本月份及本次版本').check();
        await click(panel, '生成本月交付包');
        await expect(panel).toContainText('待客户签收');
        const contact = await login('contact-' + book.id, url('briefing', book));
        current = contact;
        const client = contact.getByRole('region', { name: '月度交付包', exact: true });
        await client.getByLabel('签收说明', { exact: true }).fill('本机模拟签收人核对合成凭证');
        await client.getByLabel('我已核对月份与版本，并确认收到本版全部文件').check();
        await click(client, '确认收到第 1 版');
        await expect(client).toContainText('客户已签收');
        await capture(contact, 'recipient');
        a = await go('A', 'archive');
        const region = a.locator('.ar-main');
        await a.getByLabel('可归档账套').getByRole('button').filter({ hasText: book.name }).click();
        await region.getByLabel(/归档说明（3–1000 字/).fill('本机合成原表两张管理凭证归档');
        await region.getByLabel(/我已核对冻结交付包/).check();
        await click(region, '建立归档');
        await expect(region).toContainText('归集清单一致');
        await click(region, '检查迎检资料');
        const [zip] = await Promise.all([
          a.waitForEvent('download'),
          region.getByRole('button', { name: /下载迎检包/ }).click(),
        ]);
        expect(zip.suggestedFilename()).toContain(book.company_id);
        await zip.saveAs(out + '-audit-' + width + '.zip');
        await fs.writeFile(out + '-original-' + width + '.csv', raw);
        await capture(a, 'archive');
        const board = await go('E', 'insights');
        await board.getByLabel('筛选单位').selectOption('');
        await click(board, '集团汇报');
        await expect(board.getByLabel('集团汇报数据')).toContainText(
          '正式账已锁期 ' + (width === 1400 ? 1 : 2) + ' 套',
        );
        await click(board.getByLabel('集团汇报数据'), '查看五岗人效');
        await expect(board.getByRole('dialog', { name: '五岗人效' })).toBeVisible();
        await capture(board, 'workload');
        console.log('continuous archive', book.id, width, 2103);
      } catch (err) {
        await info(current, 'interrupted-' + width);
        throw err;
      }
    },
  );
};
