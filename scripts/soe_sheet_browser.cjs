// Run with t81_browser_gate.cjs <fresh private T81 host directory> --sheet.
// Only the local identity provider is routed by the parent. Real HTTP/PG and downloads.
const fs = require('node:fs/promises');

module.exports = async function sheetGate({ open, url, live, expect, info, out }, finish) {
  for (const [width, index] of [
    [1400, 2],
    [390, 3],
  ]) {
    const book = live[finish ? index - 2 : index];
    const path = url('workbench', book, '&desk=import');
    const day = book.period;
    const raw = finish
      ? Buffer.from(
          [
            '日期,部门,关联方,金额',
            day + '-11,财务部,乙单位,8.01',
            day + '-12,财务部,乙单位,2.02',
            day + '-13,档案室,甲单位,11.00',
            '合计,,,21.03',
          ].join('\n'),
        )
      : Buffer.from(
          [
            '出租车月收款表',
            '日期,单号,车牌号,金额',
            day + '-04,D1,川A12345,12.01',
            day + '-05,D2,川A12345,0.03',
            day + '-05,D3,川A12346,8.05',
            '合计,,,20.09',
          ].join('\n'),
        );
    const pages = [];
    let page;
    const login = async (role, route = path) => {
      page = await open(role, width, route);
      pages.push(page);
      return page;
    };
    const find = (p) => p.getByRole('region', { name: '行业原表核对' });
    const enter = async (p) => {
      page = p;
      await p.getByRole('button', { name: '原表核对', exact: true }).click();
      const r = find(p);
      await r.getByLabel('表格类型').selectOption(finish ? 'management' : 'taxi');
      return r;
    };
    const history = async (p) => {
      const r = await enter(p);
      await r.getByRole('button', { name: '查看本月已登记原表' }).click();
      await expect(r.getByText('原表合计相符')).toBeVisible();
      await expect(
        r.getByText(finish ? '合计 21.03 元' : '合计 20.09 元', { exact: true }),
      ).toBeVisible();
      return r;
    };
    const capture = async (p, mark) => {
      await info(p, 'sheet-' + mark + '-' + width);
      expect(
        await p.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1),
      ).toBeTruthy();
    };
    try {
      const d = await login('D'),
        receipt = await enter(d);
      const upload = (buffer) =>
        receipt
          .getByLabel('上传原表')
          .setInputFiles({ name: '合成收款.csv', mimeType: 'text/csv', buffer });
      await upload(Buffer.from(raw.toString().replace(finish ? '21.03' : '20.09', '20.08')));
      await expect(receipt.getByRole('alert')).toContainText('差额');
      await expect(receipt.getByText('登记核对草稿')).toHaveCount(0);
      await upload(raw);
      await receipt.getByRole('button', { name: '登记核对草稿' }).click();
      await expect(receipt.getByText(/已登记核对草稿|已登记过/)).toBeVisible();
      await expect(receipt.getByText('确认原表核对结果')).toHaveCount(0);
      await capture(d, 'D');
      const c = await login('C'),
        tax = await history(c);
      await tax
        .getByText(finish ? /财务部/ : '川A12345', { exact: true })
        .first()
        .click();
      await expect(tax.getByText(finish ? '2.02' : '0.03', { exact: true })).toBeVisible();
      await expect(tax.getByText('确认原表核对结果')).toHaveCount(0);
      await expect(tax.getByText('预览汇总凭证')).toHaveCount(0);
      await capture(c, 'C');
      const e = await login('E'),
        confirm = await history(e);
      const file = e.waitForEvent('download');
      await confirm.getByRole('button', { name: '下载登记原表' }).click();
      expect((await fs.readFile(await (await file).path())).equals(raw)).toBeTruthy();
      await confirm.getByLabel('已核对原表归属和金额').check();
      await confirm.getByRole('button', { name: '确认原表核对结果' }).click();
      await expect(confirm.getByText(/核对已确认/)).toBeVisible();
      const b = await login('B'),
        posting = await history(b);
      await posting.getByLabel('借方科目').selectOption(finish ? '6602.02' : '1002');
      await posting.getByLabel('贷方科目').selectOption(finish ? '2241' : '1122');
      await posting.getByRole('button', { name: '预览汇总凭证' }).click();
      await expect(posting.getByText(/待制单 2 张/)).toBeVisible();
      await capture(b, 'B');
      await posting.getByLabel(/已核对各组科目/).check();
      await posting.getByRole('button', { name: '生成汇总凭证草稿' }).click();
      await expect(posting.getByText(/已生成 2 张凭证/)).toBeVisible();
      page = e;
      await confirm.getByRole('button', { name: '刷新办理进度' }).click();
      await confirm.getByRole('link', { name: '去批量审核原表凭证' }).click();
      await expect(e.getByLabel('复核业务类型')).toHaveValue('original_sheet');
      for (const i of [1, 2]) {
        await e
          .getByRole('button', { name: '查看原表明细 · 第 ' + i + ' 组' })
          .first()
          .click();
        const detail = e.getByRole('dialog', { name: '原表明细' });
        await expect(
          detail.getByText(
            finish ? (i === 1 ? '第 2 行' : '第 4 行') : i === 1 ? '第 3 行' : '第 5 行',
            { exact: true },
          ),
        ).toBeVisible();
        await e.keyboard.press('Escape');
        await expect(detail).toHaveCount(0);
      }
      await e.getByRole('button', { name: /勾选本页同批可复核凭证.*2 张/ }).click();
      await e.getByRole('button', { name: /预览所选凭证/ }).click();
      const preview = e.getByLabel('批量复核预览', { exact: true });
      await expect(preview.getByRole('button', { name: '确认批量复核' })).toBeDisabled();
      await capture(e, 'E');
      await preview.getByLabel('确认已核对批量凭证证据与分录').check();
      await preview.getByRole('button', { name: '确认批量复核' }).click();
      await e.getByRole('button', { name: /冻结交档案岗.*2 张/ }).click();
      await e.getByRole('button', { name: '确认冻结交接' }).click();
      const success = e.getByText(/已冻结 2 张凭证/);
      await expect(success).toBeVisible();
      const filename = (await success.innerText()).match(/[\w-]+\.csv/)[0];
      const a = await login('A', url('workbench', book));
      await a.getByRole('button', { name: '查看冻结凭证' }).click();
      const download = a.getByRole('button', { name: '下载 ' + filename, exact: true });
      await expect(download).toBeEnabled();
      await capture(a, 'A');
      const completed = a.waitForEvent('download');
      await download.click();
      const csv = await completed;
      expect(csv.suggestedFilename()).toBe(filename);
      await csv.saveAs(out + '-sheet-' + width + '.csv');
      const lines = (await fs.readFile(await csv.path(), 'utf8')).trim().split(/\r?\n/).slice(1);
      expect(lines.length).toBe(4);
      for (const [plate, amount] of finish
        ? [
            ['财务部', '10.03'],
            ['档案室', '11.00'],
          ]
        : [
            ['川A12345', '12.04'],
            ['川A12346', '8.05'],
          ]) {
        const pair = lines.filter(
          (l) => l.includes(plate) && l.includes(amount) && l.includes('SHA256'),
        );
        expect(pair.length).toBe(2);
        expect(
          pair.filter((l) => l.includes((finish ? '6602.02,' : '1002,') + amount + ',')),
        ).toHaveLength(1);
        expect(
          pair.filter((l) => l.includes((finish ? '2241,0.00,' : '1122,0.00,') + amount)),
        ).toHaveLength(1);
      }
      if (finish) {
        await finish({ a, b, c, d, e, history, book, width, capture, login, raw });
        continue;
      }
      console.log('sheet-flow ok', width, '3 rows, 2 vouchers, 4 lines, 2009 cents');
    } catch (error) {
      if (page && !page.isClosed()) await info(page, 'error-' + width);
      throw error;
    } finally {
      for (const p of pages) await p.context().close();
    }
  }
};
