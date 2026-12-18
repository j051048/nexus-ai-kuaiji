import { expect, test, type Page } from '@playwright/test';

const identityUrl = 'https://synthetic-auth.example.invalid';

async function openSupabaseLogin(page: Page, path = '/') {
  const pageErrors: string[] = [];
  page.on('pageerror', (error) => pageErrors.push(error.message));
  await page.route('**/api/auth/config', (route) =>
    route.fulfill({
      json: {
        mode: 'supabase',
        supabase_url: identityUrl,
        publishable_key: 'synthetic-public-key',
        admin_requires_mfa: false,
      },
    }),
  );
  await page.route(`${identityUrl}/auth/v1/token**`, (route) =>
    route.fulfill({
      status: 400,
      json: {
        error: 'invalid_grant',
        error_description: 'Invalid login credentials',
        msg: 'Invalid login credentials',
        message: 'Invalid login credentials',
      },
    }),
  );
  await page.goto(path);
  return pageErrors;
}

function expectNoHorizontalOverflow(page: Page) {
  return expect
    .poll(() => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1))
    .toBe(true);
}

test('桌面登录页展示集团财务主文案、三项能力与可用登录表单', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  const pageErrors = await openSupabaseLogin(page);

  await expect(page.getByRole('heading', { name: '登录工作空间', exact: true })).toBeVisible();
  await expect(page.locator('.auth-hero h1')).toHaveText('多家企业财务一个平台协同');
  await expect(page.getByText('面向集团与多企业组织', { exact: true })).toBeVisible();
  await expect(
    page.getByText('统一管理多家企业的账套、流程与权限，连接总部、共享中心与各级子公司。', {
      exact: true,
    }),
  ).toBeVisible();
  for (const title of ['多企业统一管理', '分级授权与数据隔离', '共享中心协同复核']) {
    await expect(page.getByRole('heading', { name: title, exact: true })).toBeVisible();
  }

  const body = page.locator('body');
  for (const retired of [
    '一套中台',
    '管好集团五家公司',
    '每笔账清晰可核',
    '正在连接…',
    '智能辅助不可用',
  ]) {
    await expect(body).not.toContainText(retired);
  }
  await expect(page.getByRole('button', { name: '登录工作空间', exact: true })).toBeDisabled();
  await expect(page.getByRole('link', { name: '忘记密码', exact: true })).toHaveAttribute(
    'href',
    '/account-recovery',
  );
  await expect(page.getByRole('link', { name: '管理员入口', exact: true })).toHaveAttribute(
    'href',
    '/admin',
  );
  await expect(page.getByRole('button', { name: '添加到手机桌面', exact: true })).toBeVisible();

  const layout = await page.evaluate(() => {
    const rect = (selector: string) => {
      const bounds = document.querySelector(selector)!.getBoundingClientRect();
      return { top: bounds.top, bottom: bounds.bottom, left: bounds.left, right: bounds.right };
    };
    return {
      hero: rect('.auth-hero'),
      card: rect('.auth-card'),
      capabilities: rect('.auth-capabilities-section'),
      height: innerHeight,
      width: innerWidth,
    };
  });
  expect(layout.hero.left).toBeLessThan(layout.card.left);
  expect(layout.hero.right).toBeLessThan(layout.card.left);
  expect(layout.card.top).toBeLessThan(layout.capabilities.top);
  expect(layout.card.bottom).toBeLessThanOrEqual(layout.height);
  expect(layout.card.left).toBeGreaterThanOrEqual(0);
  expect(layout.card.right).toBeLessThanOrEqual(layout.width);
  await expectNoHorizontalOverflow(page);
  await page.screenshot({ path: 'artifacts/auth-screen-desktop.png', fullPage: true });

  await page.getByLabel('工作邮箱', { exact: true }).fill('synthetic@example.invalid');
  await page.getByLabel('密码', { exact: true }).fill('synthetic-password');
  await expect(page.getByRole('button', { name: '登录工作空间', exact: true })).toBeEnabled();
  await page.getByRole('button', { name: '登录工作空间', exact: true }).click();
  await expect(page.getByRole('alert')).toHaveText('邮箱或密码不正确。');
  await expect(page.getByLabel('密码', { exact: true })).toHaveValue('');
  expect(pageErrors).toEqual([]);
});

test('手机登录页无横向溢出，登录入口优先于平台能力展示', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const pageErrors = await openSupabaseLogin(page);

  await expect(page.getByRole('heading', { name: '登录工作空间', exact: true })).toBeVisible();
  await expectNoHorizontalOverflow(page);
  const positions = await page.evaluate(() => {
    const top = (selector: string) => document.querySelector(selector)!.getBoundingClientRect().top;
    const submit = document.querySelector<HTMLElement>('.auth-submit')!.getBoundingClientRect();
    return {
      intro: top('.auth-hero'),
      card: top('.auth-card'),
      capabilities: top('.auth-capabilities-section'),
      submitHeight: submit.height,
    };
  });
  expect(positions.intro).toBeLessThan(positions.card);
  expect(positions.card).toBeLessThan(positions.capabilities);
  expect(positions.submitHeight).toBeGreaterThanOrEqual(44);
  await page.screenshot({ path: 'artifacts/auth-screen-mobile.png', fullPage: true });
  expect(pageErrors).toEqual([]);
});

test('管理后台登录仅替换说明与返回入口，保留后台按钮语义', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  const pageErrors = await openSupabaseLogin(page, '/admin');

  await expect(page.getByRole('heading', { name: '登录管理后台', exact: true })).toBeVisible();
  await expect(
    page.getByText('使用工作账号管理企业档案、岗位分工与审核规则。', { exact: true }),
  ).toBeVisible();
  await expect(page.getByRole('button', { name: '登录管理后台', exact: true })).toBeDisabled();
  await expect(page.getByRole('link', { name: '返回工作台登录', exact: true })).toHaveAttribute(
    'href',
    '/',
  );
  await expect(page.getByRole('link', { name: '管理员入口', exact: true })).toHaveCount(0);
  await expectNoHorizontalOverflow(page);
  expect(pageErrors).toEqual([]);
});
