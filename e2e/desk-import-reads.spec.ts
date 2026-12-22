import { expect, test } from '@playwright/test';
import { pinPersona } from './n04-tax-fixtures';
import { seedBookId } from './seed-book';

test('已选账套失去编辑权限时不切到其他账套，也不打开导入表单', async ({ page, request }) => {
  const id = await seedBookId(request);
  await pinPersona(page, 'accountant');
  await page.route(/\/api\/workbench\?/, async (route) => {
    const response = await route.fetch();
    const body = await response.json();
    const selected = body.books.find((b: { id: string }) => b.id === id);
    expect(selected).toBeTruthy();
    selected.permissions.edit = false;
    await route.fulfill({ response, json: body });
  });
  await page.goto('/workspace/workbench?desk=import&book=' + id);
  const center = page.getByRole('region', { name: '资料导入中心' });
  await expect(center.getByRole('alert')).toContainText('该账套不在当前授权范围');
  await expect(center.getByLabel('办理账套')).toHaveValue('');
  await expect(center.getByLabel('本方账号')).toHaveCount(0);
});

for (const width of [1400, 390]) {
  test(
    '已选账套直达资料导入只读一次授权选项，不启动隐藏待办，返回后再取待办 ' + width,
    async ({ page, request }) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 910 });
      const id = await seedBookId(request);
      await pinPersona(page, 'accountant');
      const reads: string[] = [];
      page.on('request', (req) => {
        const u = new URL(req.url());
        if (
          ['/api/workbench', '/api/workspace/tasks', '/api/documents/todos'].includes(u.pathname)
        ) {
          reads.push(u.pathname + u.search);
        }
      });
      await page.goto('/workspace/workbench?desk=import&book=' + id);
      const center = page.getByRole('region', { name: '资料导入中心' });
      await expect(center.getByLabel('本方账号')).toBeVisible({ timeout: 15000 });
      await expect(center.getByLabel('办理账套')).toHaveValue(id);
      const rail = page.getByLabel('选择单位、账套和月份', { exact: true });
      await expect(rail).toHaveValue(id);
      expect(reads).toEqual(['/api/workbench?limit=100&offset=0&choices_only=true']);
      await center.getByRole('button', { name: '我的工作', exact: true }).click();
      await expect
        .poll(() => reads.filter((s) => s.startsWith('/api/workspace/tasks?')).length)
        .toBe(1);
      await expect
        .poll(() => reads.filter((s) => s.startsWith('/api/documents/todos?')).length)
        .toBe(1);
    },
  );
}
