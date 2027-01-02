import { expect, test } from '@playwright/test';
import { pinPersona } from './n04-tax-fixtures';
import { checked, formalFixture } from './formal-fixtures';

for (const width of [1366, 390]) {
  test(
    '跨单位按摘要、分位金额查到正式凭证，清空时不保留明细 ' + width,
    async ({ page, request }) => {
      test.setTimeout(90_000);
      await page.setViewportSize({ width, height: 844 });
      await pinPersona(page, 'accountant');
      const f = await formalFixture(request, false, '跨单位查数');
      const key = 'PRJ' + f.tag.slice(-8);
      const csv = Buffer.from(
        '日期,单号,项目编号,客户,开始月份,结束月份,金额,本期成本,本期开票,本期回款\n2026-10-03,AD1,' +
          key +
          ',甲单位,2026-08,2026-10,100.00,10.00,90.00,50.00\n合计,,,,,,100.00,,,',
      );
      const upload = async (confirm_fingerprint = '') =>
        checked(
          await request.post('/api/fsc/books/' + f.book.id + '/original-sheet', {
            headers: f.headers,
            multipart: {
              recipe: 'media_schedule',
              confirm_fingerprint,
              file: { name: 'schedule.csv', mimeType: 'text/csv', buffer: csv },
            },
          }),
          200,
        );
      await upload((await upload()).fingerprint);
      await page.goto('/workspace/insights?period=2026-10');
      await page.getByRole('button', { name: '跨单位查数', exact: true }).click();
      const panel = page.getByRole('region', { name: '跨单位查数' });
      await panel.getByRole('button', { name: '最近办理' }).click();
      await expect(panel.getByRole('button', { name: /合同原额/ }).first()).toBeVisible();
      await expect(panel).toContainText('仅列本人');
      const keyword = panel.getByPlaceholder(/供应商/);
      await keyword.fill(f.tag);
      await panel.getByLabel('最低金额').fill('100.01');
      const search = panel.getByRole('button', { name: '查询', exact: true });
      await search.click();
      await expect(panel).toContainText('未找到');
      await panel.getByLabel('最低金额').fill('100.00');
      const requestSearch = page.waitForResponse((r) => r.url().endsWith('/api/fsc/group-query'));
      await search.click();
      const res = await requestSearch;
      expect(res.ok()).toBe(true);
      expect(res.headers()['cache-control']).toContain('no-store');
      await panel.getByRole('button', { name: /真实接口正式凭证/ }).click();
      const entries = panel.getByRole('complementary', { name: '已记账凭证' });
      await expect(entries).toContainText(f.tag);
      await expect(entries).toContainText('未关联可查原件');
      expect(await panel.evaluate((el) => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
      await page.screenshot({
        path: 'tmp_test/soe-p1-query/query-' + width + '.png',
        fullPage: true,
      });
      await keyword.clear();
      await expect(entries).toHaveCount(0);
      await expect(panel).not.toContainText(f.tag);
      await keyword.fill(key);
      await search.click();
      const schedule = panel.getByRole('button', { name: /合同原额/ });
      await expect(schedule).toContainText('100.00');
      await schedule.click();
      await expect(panel).toContainText('本期分摊 33.34 元');
      expect(await panel.evaluate((el) => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
      const question = panel.getByLabel('中文问数', { exact: true });
      await question.fill('本月项目' + key + '有哪些原表？');
      await panel.getByRole('button', { name: '查一下', exact: true }).click();
      await expect(panel.getByRole('region', { name: '问数结果' })).toContainText('1 条');
      await expect(schedule).toContainText('100.00');
      await schedule.click();
      await expect(panel).toContainText('本期分摊 33.34 元');
      await question.fill('帮我过账');
      await expect(schedule).toHaveCount(0);
      await panel.getByRole('button', { name: '查一下', exact: true }).click();
      await expect(panel.getByRole('alert')).toContainText('只支持');
      await question.blur();
      await page.keyboard.press('Control+k');
      const palette = page
        .getByRole('dialog')
        .filter({ has: page.getByLabel('查找企业或工作入口') });
      await palette.getByRole('button', { name: '查凭证、合同与最近办理' }).click();
      await expect(palette.getByRole('button', { name: '最近办理' })).toBeVisible();
      await palette.getByRole('button', { name: '关闭查找' }).click();
      expect(await panel.evaluate((el) => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
      if (width < 600) await page.getByRole('button', { name: '打开工作空间导航' }).click();
      const picker = page.getByRole('combobox', { name: '选择单位、账套和月份' });
      await picker.selectOption({ label: '2026-10 · ' + f.tag });
      await expect(panel).toHaveCount(0);
      await expect(page.getByRole('button', { name: '跨单位查数', exact: true })).toHaveCount(0);
    },
  );
}
