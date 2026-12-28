import { createHash } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import { expect, test, type Page } from '@playwright/test';
import { checked, formalFixture } from './formal-books-fixtures';
import { pinPersona } from './n04-tax-fixtures';

for (const width of [1366, 390]) {
  test(width + ' 复核岗核对后交档案岗领取同一批凭证', async ({ page, request, browser }) => {
    test.setTimeout(100000);
    const f = await formalFixture(request, false, '五岗领取');
    const { headers } = f;
    for (const [role, user, duty] of [
      ['viewer', 'desk-archive', 'archive_manager'],
      ['editor', 'desk-registrar', 'accounting_operator'],
    ]) {
      await checked(
        await request.put('/api/books/' + f.book.id + '/members/' + user, {
          headers,
          data: { role },
        }),
        200,
      );
      await checked(
        await request.put('/api/books/' + f.book.id + '/duty-roles/' + user, {
          headers,
          data: { role: duty, reason: '合成分岗复核交接' },
        }),
        200,
      );
    }
    const enter = async (p: Page, user: string) => {
      await p.setViewportSize({ width, height: width === 390 ? 844 : 768 });
      await pinPersona(p, user);
      await p.goto('/workspace/documents');
      await p
        .getByRole('button', { name: '主账设置与 T+ 交接', exact: true })
        .click({ timeout: 20000 });
      await p.locator('.tp select').first().selectOption(f.book.id);
      await p.locator('.tp').getByRole('button', { name: '导出批次', exact: true }).click();
    };
    await checked(
      await request.put('/api/books/' + f.book.id + '/members/desk-reserve', {
        headers,
        data: { role: 'viewer' },
      }),
      200,
    );
    await enter(page, 'reviewer');
    await page.getByRole('button', { name: '核对待交接凭证' }).click({ timeout: 7000 });
    await expect(page.getByText(/预览核对.*借方/)).toBeVisible();
    await page.getByRole('button', { name: '确认复核并交档案岗' }).click();
    await expect(page.getByText(/已交档案岗领取/)).toBeVisible();
    await expect(page.getByLabel('导出文件内容')).toHaveCount(0);
    await page.screenshot({ path: test.info().outputPath('review.png'), fullPage: true });
    await page.getByLabel('交接内容').selectOption('trial_balance');
    await page.getByRole('button', { name: '核对待交接余额表' }).click();
    await expect(page.getByText(/预览核对.*2 行.*借方/)).toBeVisible();
    await page.getByRole('button', { name: '确认复核并交档案岗' }).click();
    await expect(page.getByText(/已交档案岗领取/)).toBeVisible();
    await expect(page.getByLabel('导出文件内容')).toHaveCount(0);
    const a = await browser.newPage();
    try {
      await enter(a, 'desk-archive');
      const created = a.waitForResponse(
        (r) => r.url().endsWith('/api/tplus/export-batches') && r.request().method() === 'POST',
      );
      await a.getByRole('button', { name: '领取已复核凭证' }).click();
      const batch = await checked(await created);
      const download = a.waitForEvent('download');
      await a.getByRole('button', { name: '下载 CSV v1', exact: true }).click();
      const bytes = await readFile(await (await download).path());
      expect(createHash('sha256').update(bytes).digest('hex')).toBe(batch.content.content_sha256);
      expect(await a.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
        width + 1,
      );
      await a.screenshot({ path: test.info().outputPath('archive.png'), fullPage: true });
      await a.getByLabel('交接内容').selectOption('trial_balance');
      const picked = a.waitForResponse(
        (r) => r.url().endsWith('/api/tplus/export-batches') && r.request().method() === 'POST',
      );
      await a.getByRole('button', { name: '领取已复核余额表' }).click();
      const balance = await checked(await picked);
      expect(balance.batch.dataset).toBe('trial_balance');
      expect(balance.batch.id).not.toBe(batch.batch.id);
      const balanceFile = a.waitForEvent('download');
      await a.getByRole('button', { name: '下载 CSV v1', exact: true }).click();
      const raw = await readFile(await (await balanceFile).path());
      expect(createHash('sha256').update(raw).digest('hex')).toBe(balance.content.content_sha256);
      await a.locator('.tp').getByRole('button', { name: '回执登记', exact: true }).click();
      await a.getByLabel('选择导出批次').selectOption(balance.batch.id);
      await a.getByLabel('回执引用').fill('合成余额表回单');
      await a.getByRole('button', { name: '填入空白回执模板' }).click();
      const input = a.getByLabel('回执 CSV 内容');
      const lines = (await input.inputValue()).split('\n');
      expect(lines).toHaveLength(3);
      for (const line of lines.slice(1))
        expect(line.split(',').slice(4)).toEqual(Array(6).fill(''));
      const submit = a.getByRole('button', { name: '提交回执（逐分核对）' });
      await submit.click();
      await expect(a.getByText(/不能直接提交空白模板/)).toBeVisible();
      // Independent synthetic statement: 10,000 opening plus 100 posted.
      const rows = f.accounts.map(({ id }, i) =>
        [
          balance.batch.id,
          1,
          balance.batch.content_sha256,
          id,
          '合成外部报表',
          '',
          '',
          i === 0 ? '10100.00' : '-10100.00',
          '成功',
          '',
        ].join(','),
      );
      await input.fill([lines[0], ...rows].join('\n'));
      await submit.click();
      await expect(a.getByText(/全部 2 项逐分一致/)).toBeVisible();
      await expect(a.getByText('人工登记 · 未与 T+ 直连验证')).toBeVisible();
      await a.screenshot({ path: test.info().outputPath('balance-receipt.png'), fullPage: true });
      const table = a.locator('.tp-receipt table');
      await expect(table).toHaveCount(1);
      const heights = await table
        .locator('tbody tr')
        .evaluateAll((rows) => rows.map((r) => r.clientHeight));
      expect(heights).toHaveLength(2);
      expect.soft(Math.max(...heights)).toBeLessThan(230);
      await expect.soft(table).toContainText('1002 虚构银行存款');
      await expect.soft(table).toContainText('2202 虚构应付账款');
      await expect(a.getByLabel('选择导出批次').locator('option:checked')).toContainText(
        '回执逐项匹配',
      );
      expect(await a.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
        width + 1,
      );
    } finally {
      await a.close();
    }
    await page.getByRole('button', { name: '请假替补' }).click({ timeout: 6000 });
    await page.getByLabel('替补复核人').selectOption('desk-reserve');
    await page.getByLabel('替补事由').fill('复核岗休假交接');
    await page.getByRole('button', { name: '提交替补申请' }).click();
    await expect(page.getByText('待批准', { exact: true })).toBeVisible();
    await expect(page.getByRole('button', { name: '批准替补' })).toHaveCount(0);
    const manager = await browser.newPage();
    try {
      await enter(manager, 'accountant');
      await manager.getByRole('button', { name: '请假替补' }).click();
      await manager.getByRole('button', { name: '批准替补' }).click();
      await expect(manager.getByText('替补生效中', { exact: true })).toBeVisible();
      await expect(manager.locator('.tp-relief')).toContainText('替补专员');
      await expect(
        manager.evaluate(() => document.documentElement.scrollWidth),
      ).resolves.toBeLessThanOrEqual(width + 1);
      await manager.screenshot({ path: test.info().outputPath('leave.png'), fullPage: true });
      await manager.getByLabel('撤销事由').fill('原复核员已返岗');
      await manager.getByRole('button', { name: '撤销替补' }).click();
      await expect(manager.getByText('已撤销', { exact: true })).toBeVisible();
    } finally {
      await manager.close();
    }
  });
}
