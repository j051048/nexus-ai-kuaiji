import { expect, test } from '@playwright/test';

test('部署更换静态资源后自动无缓存重载一次', async ({ page }) => {
  await page.goto('/');
  await expect(page.locator('#root')).toBeVisible();
  const recoveryRequest = page.waitForRequest(
    (request) => request.isNavigationRequest() && request.url().includes('_deploy_reload='),
    { timeout: 15_000 },
  );
  await page.evaluate(() => {
    window.dispatchEvent(new Event('vite:preloadError'));
  });
  await recoveryRequest;
  await expect.poll(() => page.url()).not.toContain('_deploy_reload=');
  await expect(page.locator('#root')).toBeVisible();
});

for (const persistent of [false, true]) {
  test(`首次加载静态模块断连，${persistent ? '持续失败改为手动重试' : '只自动恢复一次并保留原入口'}`, async ({
    page,
  }) => {
    // Record the exact recovery navigation before the app canonicalizes its route.
    await page.addInitScript(() => {
      const initial = new URL(location.href);
      if (!initial.searchParams.has('_deploy_reload')) return;
      initial.searchParams.delete('_deploy_reload');
      sessionStorage.setItem('restored-url', initial.pathname + initial.search + initial.hash);
    });
    let requests = 0;
    const target = /\/(?:src\/pwa-install-trigger\.ts|assets\/(?:main|index)-[\w-]+\.js)(?:\?.*)?$/;
    await page.route(target, (route) => {
      if (route.request().resourceType() !== 'script') return route.continue();
      requests++;
      return persistent || requests === 1 ? route.abort('connectionfailed') : route.continue();
    });
    const url = '/workspace/home?from=queue#review';
    await page.goto(url, { waitUntil: 'commit' });
    if (persistent) {
      const retry = page.getByRole('button', { name: '重新加载工作台' });
      await expect(retry).toBeVisible();
      expect(requests).toBe(2);
      await page.unroute(target);
      await retry.click();
    }
    await expect(page.getByLabel('我的工作概览')).toBeVisible();
    expect(await page.evaluate(() => sessionStorage.getItem('restored-url'))).toBe(url);
    await expect(page).toHaveURL('/workspace/home');
    expect(requests).toBe(2);
  });
}
