import { expect, test } from '@playwright/test';
import { pinPersona } from './n04-tax-fixtures';

import { seedBookId } from './seed-book';
for (const width of [1366, 390]) {
  test(
    'T109 一次勾选只记一次，离开办理区立即停止旧账套计时 ' + width,
    async ({ page, request }) => {
      const id = await seedBookId(request);
      await page.setViewportSize({ width, height: 844 });
      await pinPersona(page, 'accountant');
      await page.goto('/');
      await page.getByRole('button', { name: '导入资料', exact: true }).click();
      const area = page.getByRole('region', { name: '资料导入中心' });
      const book = area.getByLabel('办理账套');
      await book.selectOption(id);
      await area.getByRole('button', { name: /银行网银/ }).click();
      const group = area.locator('[data-work-source=bank]');
      const events: { sequence: number; touches: number; book_id: string; stream: string }[] = [];
      page.on('response', (res) => {
        if (res.url().endsWith('/efficiency/observations') && res.ok())
          events.push(res.request().postDataJSON());
      });
      // Exercise the real delegated listener with a native control and a route
      // unmount without another document click (e.g. browser back).
      await group.evaluate((el) => {
        const input = document.createElement('input');
        const surface = document.createElement('label');
        surface.dataset.workSource = 'bank';
        surface.dataset.workBook = (el as HTMLElement).dataset.workBook;
        surface.textContent = '模拟核对';
        input.type = 'checkbox';
        input.id = 'trial-check';
        surface.append(input);
        el.append(surface);
      });
      await page.locator('#trial-check').check();
      await expect.poll(() => events.length).toBe(1);
      await page.locator('#trial-check').evaluate((el) => el.parentElement!.remove());
      await expect.poll(() => events.length, { timeout: 2500 }).toBe(2);
      expect(events[1]).toMatchObject({
        stream: events[0].stream,
        sequence: 1,
        book_id: await book.inputValue(),
      });
      expect(events.reduce((n, e) => n + e.touches, 0)).toBe(1);
    },
  );
}
