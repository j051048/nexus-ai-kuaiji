// Dedicated synthetic GoTrue/PG rehearsal. Run after --sheet on the same T81 fixture.
const fs = require('node:fs/promises');
const { createHash } = require('node:crypto');

module.exports = async function industryGate({ open, url, live, expect, info, out }) {
  const issued = new Set();
  for (const [width, index] of [
    [1400, 2],
    [390, 3],
  ]) {
    const book = live[index];
    const path = url('workbench', book, '&desk=import');
    const period = book.period;
    const month = (offset) => {
      const value = new Date(period + '-01T00:00:00Z');
      value.setUTCMonth(value.getUTCMonth() + offset);
      return value.toISOString().slice(0, 7);
    };
    const source = (end) =>
      Buffer.from(
        [
          '日期,单号,项目编号,客户,开始月份,结束月份,金额,本期成本,本期开票,本期回款',
          [
            period + '-05',
            'AD1',
            'PRJ001',
            '甲单位',
            month(-2),
            end,
            '100.00',
            '10.00',
            '90.00',
            '50.00',
          ].join(','),
          [
            period + '-06',
            'AD2',
            'PRJ002',
            '乙单位',
            period,
            month(2),
            '60.00',
            '5.00',
            '0.00',
            '0.00',
          ].join(','),
          '合计,,,,,,160.00,,,',
        ].join('\n'),
      );
    const raw = source(period);
    const digest = createHash('sha256').update(raw).digest('hex');
    const pages = [];
    let page;
    const login = async (role, route = path) => {
      page = await open(role, width, route);
      pages.push(page);
      return page;
    };
    const button = (scope, name) => scope.getByRole('button', { name, exact: true });
    const capture = async (mark) => {
      await info(page, 'industry-' + mark + '-' + width);
      expect(
        await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1),
      ).toBeTruthy();
    };
    const panel = async (role) => {
      const p = await login(role);
      await button(p, '原表核对').click();
      const area = p.getByRole('region', { name: '行业原表核对' });
      const recipe = area.getByLabel('表格类型');
      await expect(recipe.locator('option[value="media_schedule"]')).toHaveText('传媒排期与毛利');
      await recipe.selectOption('media_schedule');
      if (role !== 'D') await button(area, '查看本月已登记原表').click();
      return area;
    };
    const checkResults = async (area) => {
      await expect(area.getByText('原表合计相符')).toBeVisible();
      await expect(area.getByText('合计 160.00 元', { exact: true })).toBeVisible();
      const detail = area.getByRole('region', { name: '行业核算明细' });
      await expect(detail).toContainText(/本期确认\s*53\.34/);
      await expect(detail).toContainText(/本期毛利\s*38\.34/);
      return detail;
    };
    try {
      const d = await panel('D');
      const upload = (buffer) =>
        d
          .getByLabel('上传原表')
          .setInputFiles({ name: '合成传媒排期.csv', mimeType: 'text/csv', buffer });
      await upload(source(month(-3)));
      await expect(d.getByRole('alert')).toContainText('结束月份');
      await expect(button(d, '登记核对草稿')).toHaveCount(0);
      await upload(raw);
      await checkResults(d);
      await button(d, '登记核对草稿').click();
      await expect(d.getByText(/已登记核对草稿|已登记过/)).toBeVisible();
      await expect(button(d, '确认原表核对结果')).toHaveCount(0);
      await capture('D');

      const c = await panel('C');
      const detail = await checkResults(c);
      await detail.getByRole('button', { name: /PRJ001/ }).click();
      await expect(detail).toContainText(month(-2));
      await expect(detail).toContainText('33.34');
      await detail.getByRole('button', { name: /PRJ002/ }).click();
      await expect(detail).toContainText(month(2));
      await expect(detail).toContainText('20.00');
      await expect(button(c, '确认原表核对结果')).toHaveCount(0);
      await expect(button(c, '预览汇总凭证')).toHaveCount(0);
      await capture('C');
      await button(c, '跨单位查数').click();
      const query = c.getByRole('region', { name: '跨单位查数' });
      await expect(query.getByLabel('起始期间')).toHaveValue(period);
      await expect(query.getByLabel('截止期间')).toHaveValue(period);
      await query.getByLabel('资料类型').selectOption('sheet');
      await query.getByLabel('查找内容').fill('PRJ001');
      await button(query, '查询').click();
      const match = query.getByRole('button', { name: /合同原额/ }).filter({ hasText: book.name });
      await expect(match).toContainText('100.00');
      await expect(query).not.toContainText('PRJ002');
      await match.click();
      await expect(match).toHaveAttribute('aria-expanded', 'true');
      await expect(query).toContainText('原表第 2 行');
      await expect(query).toContainText('查询金额为合同原额，本期分摊 33.34 元');
      await capture('query-C');
      await button(c, '收起查数').click();
      await expect(query).toHaveCount(0);
      await checkResults(c);
      await expect(detail.getByRole('button', { name: /PRJ002/ })).toHaveAttribute(
        'aria-expanded',
        'true',
      );

      const confirm = await panel('E');
      const e = page;
      await checkResults(confirm);
      const original = e.waitForEvent('download');
      await button(confirm, '下载登记原表').click();
      expect((await fs.readFile(await (await original).path())).equals(raw)).toBeTruthy();
      await confirm.getByLabel('已核对原表归属和金额').check();
      await button(confirm, '确认原表核对结果').click();
      await expect(confirm.getByText(/核对已确认/)).toBeVisible();
      await expect(button(confirm, '预览汇总凭证')).toHaveCount(0);

      const b = await panel('B');
      await checkResults(b);
      await b.getByLabel('借方科目').selectOption('1122');
      await b.getByLabel('贷方科目').selectOption('6001');
      await button(b, '预览汇总凭证').click();
      await expect(b.getByText(/待制单 2 张.*53\.34/)).toBeVisible();
      await expect(button(b, '生成汇总凭证草稿')).toBeDisabled();
      await capture('B');
      await b.getByLabel(/已核对各组科目/).check();
      await button(b, '生成汇总凭证草稿').click();
      await expect(b.getByText(/已生成 2 张凭证/)).toBeVisible();

      page = e;
      await button(confirm, '刷新办理进度').click();
      await confirm.getByRole('link', { name: '去批量审核原表凭证' }).click();
      await expect(e.getByLabel('复核业务类型')).toHaveValue('original_sheet');
      const groups = [
        ['PRJ001', '33.34'],
        ['PRJ002', '20.00'],
      ];
      for (const [i, [project, amount]] of groups.entries()) {
        await button(e, '查看原表明细 · 第 ' + (i + 1) + ' 组')
          .first()
          .click();
        const proof = e.getByRole('dialog', { name: '原表明细' });
        await expect(proof.getByText('第 ' + (i + 2) + ' 行', { exact: true })).toBeVisible();
        await expect(proof).toContainText(project);
        const table = proof.getByRole('table', { name: '原表分组明细' });
        await expect(table.getByRole('columnheader', { name: '本期确认（元）' })).toBeVisible();
        await expect(table.getByRole('cell', { name: amount, exact: true })).toBeVisible();
        await expect(table).toContainText(
          i === 0
            ? /合同额 100\.00 · 前期计划 66\.66 · 剩余 0\.00/
            : /合同额 60\.00 · 前期计划 0\.00 · 剩余 40\.00/,
        );
        await capture('proof-' + project);
        await e.keyboard.press('Escape');
        await expect(proof).toHaveCount(0);
      }
      await e.getByRole('button', { name: /勾选本页同批可复核凭证.*2 张/ }).click();
      await e.getByRole('button', { name: /预览所选凭证/ }).click();
      const preview = e.getByLabel('批量复核预览', { exact: true });
      await expect(button(preview, '确认批量复核')).toBeDisabled();
      await capture('E');
      await preview.getByLabel('确认已核对批量凭证证据与分录').check();
      await button(preview, '确认批量复核').click();
      await e.getByRole('button', { name: /冻结交档案岗.*2 张/ }).click();
      await button(e, '确认冻结交接').click();
      const success = e.getByText(/已冻结 2 张凭证/);
      await expect(success).toBeVisible();
      const filename = (await success.innerText()).match(/[\w-]+\.csv/)[0];
      const a = await login('A', url('workbench', book));
      await button(a, '查看冻结凭证').click();
      const download = button(a, '下载 ' + filename);
      await expect(download).toBeEnabled();
      await capture('A');
      const received = a.waitForEvent('download');
      await download.click();
      const csv = await received;
      expect(csv.suggestedFilename()).toBe(filename);
      await csv.saveAs(out + '-industry-' + width + '.csv');
      const lines = (await fs.readFile(await csv.path(), 'utf8')).trim().split(/\r?\n/).slice(1);
      expect(lines).toHaveLength(4);
      for (const [project, amount] of groups) {
        const pair = lines.filter((l) => l.includes(project) && l.includes(digest));
        expect(pair).toHaveLength(2);
        expect(pair.filter((l) => l.includes(',1122,' + amount + ',0.00,'))).toHaveLength(1);
        expect(pair.filter((l) => l.includes(',6001,0.00,' + amount + ','))).toHaveLength(1);
        const ids = new Set(pair.map((l) => l.split(',')[0]));
        expect(ids.size).toBe(1);
        const [id] = ids;
        expect(id).toBeTruthy();
        expect(issued.has(id)).toBe(false);
        issued.add(id);
      }
      console.log(
        'industry-flow ok',
        width,
        '2 projects, contract 16000, period revenue 5334, gross margin 3834 cents, matched SHA-256',
      );
    } catch (error) {
      if (page && !page.isClosed()) await info(page, 'industry-error-' + width);
      throw error;
    } finally {
      for (const p of pages) await p.context().close();
    }
  }
};
