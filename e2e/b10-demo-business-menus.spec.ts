import { expect, test, type Page } from '@playwright/test';
import { mkdirSync } from 'node:fs';
import { choosePersona, openNavigation } from './ui-navigation';

test.setTimeout(240_000);
const output = process.env.B10_SCREENSHOTS ?? 'tmp_test/b10-demo-business-menus';

function traceApi(page: Page) {
  page.on('response', (response) => {
    if (new URL(response.url()).pathname.startsWith('/api/') && response.status() >= 400) {
      console.log('[B10 api error]', response.status(), response.request().method(), response.url());
    }
  });
  page.on('console', (message) => {
    if (message.type() === 'error') console.log('[B10 console]', message.text());
  });
}

const expectedMenus: [string, string][] = [
  ['收入确认单', '可办理'],
  ['收款核销单', '可办理'],
  ['欠费结算单', '可办理'],
  ['付款台账', '可办理'],
  ['计提摊销台账', '可办理'],
  ['计提摊销字典', '可办理'],
  ['凭证生成', '限部分业务'],
  ['电子凭证归档', '可办理'],
  ['财务报表', '限部分业务'],
  ['科目余额表', '可办理'],
  ['经营报表', '限部分业务'],
];

function demoButton(page: Page, label: string) {
  return page.locator('.dw-demo li button').filter({ hasText: label });
}

async function expandBusiness(page:Page) {
  const menu=page.locator('.dw-demo');
  await expect(menu).toBeVisible();
  if(await menu.getAttribute('open')===null)await menu.locator('summary').click();
}

async function openDocumentsFromNav(page: Page) {
  // 移动端主侧栏折叠在工作空间导航弹窗内；桌面端 openNavigation 为空操作。
  await openNavigation(page);
  const nav = page.getByRole('navigation', { name: '主导航', exact: true });
  await nav.getByRole('button', { name: '单据工作台', exact: true }).click();
  await expect(page.getByRole('heading', { name: '单据工作台', exact: true })).toBeVisible({
    timeout: 30_000,
  });
}

async function waitDocuments(page: Page) {
  await expect(page.getByRole('heading', { name: '单据工作台', exact: true })).toBeVisible({
    timeout: 30_000,
  });
  const book = page.getByLabel('当前账套');
  await expect(book).toBeEnabled({ timeout: 30_000 });
  await expect(book.locator('option')).not.toHaveCount(0);
}

test('B10 Demo 业务菜单：真实状态标注、规划中空态与正式账簿跳转', async ({
  page,
  context,
}) => {
  test.setTimeout(240_000);
  await page.setViewportSize({ width: 1366, height: 1000 });
  traceApi(page);
  mkdirSync(output, { recursive: true });

  await page.goto('/workspace/documents', { waitUntil: 'domcontentloaded' });
  await choosePersona(page, 'accountant');
  await waitDocuments(page);

  // 会计复核（事务所 owner）拥有账套与经营能力：11 项全部可见，状态标签必须真实。
  await expect(page.locator('.dw-demo')).toBeVisible();
  await expect(page.locator('.dw-demo summary')).toContainText('更多业务入口');
  await expect(page.locator('.dw-demo summary')).toContainText('共 11 项');
  await expandBusiness(page);
  const buttons = page.locator('.dw-demo li button');
  await expect(buttons).toHaveCount(expectedMenus.length);
  for (const [label, state] of expectedMenus) {
    const item = demoButton(page, label);
    await expect(item).toHaveCount(1);
    await expect(item.locator('.dw-demo-label')).toHaveText(label);
    await expect(item.locator('em')).toHaveText(state);
  }
  await page.locator('.dw-demo').scrollIntoViewIfNeeded();
  await page.screenshot({ path: `${output}/01-accountant-menu-status.png`, fullPage: true });

  // 电子凭证归档：进入真实电子凭证档案中心（非规划中占位）。
  await demoButton(page, '电子凭证归档').click();
  await expect(page.getByRole('heading', { name: '电子凭证档案中心', exact: true })).toBeVisible({
    timeout: 30_000,
  });
  await expect(page.getByRole('region', { name: '电子凭证档案中心', exact: true })).toContainText(
    'D4 · 电子凭证档案中心',
  );
  await expect(page.locator('.dw-demo-empty')).toHaveCount(0);
  await page.screenshot({ path: `${output}/02-archive-center.png`, fullPage: true });
  await openDocumentsFromNav(page);
  await expandBusiness(page);
  await waitDocuments(page);

  // 财务报表：跳到当前账套正式账簿，并通过 #formal-close 直接打开正式月结与报表发布。
  const selectedBook = await page
    .getByLabel('当前账套')
    .locator('option:checked')
    .getAttribute('value');
  expect(selectedBook).toBeTruthy();
  await demoButton(page, '财务报表').click();
  await expect(page).toHaveURL(/\/workspace\/formal-books\?.*book=/);
  await expect(page).toHaveURL(/#formal-close$/);
  await expect(page.getByRole('heading', { name: '正式账簿', exact: true })).toBeVisible({
    timeout: 30_000,
  });
  const closePanel = page.locator('#formal-close');
  await expect(closePanel).toBeVisible({ timeout: 30_000 });
  await expect(closePanel.getByRole('heading', { name: '正式月结与报表发布' })).toBeVisible();
  await expect(page).not.toHaveURL(new RegExp(`book=${selectedBook}.*finance=`));
  await page.screenshot({ path: `${output}/03-statements-formal-close.png`, fullPage: true });

  // 科目余额表：跳转正式账簿但不带 #formal-close，默认展示科目余额表。
  await openDocumentsFromNav(page);
  await expandBusiness(page);
  await waitDocuments(page);
  await demoButton(page, '科目余额表').click();
  await expect(page).toHaveURL(/\/workspace\/formal-books\?.*book=/);
  await expect(page).not.toHaveURL(/#formal-close/);
  await expect(page.getByRole('heading', { name: '正式账簿', exact: true })).toBeVisible({
    timeout: 30_000,
  });
  await expect(page.locator('#formal-close')).toHaveCount(0);
  await expect(
    page.getByRole('navigation', { name: '账簿类型' }).getByRole('button', { name: '科目余额表' }),
  ).toHaveAttribute('aria-pressed', 'true');
  await page.screenshot({ path: `${output}/04-trial-balance.png`, fullPage: true });
  await context.close();
});

test('B10 Demo 业务菜单：按岗位能力隐藏无权限入口并保持状态真实', async ({ page }) => {
  test.setTimeout(240_000);
  await page.setViewportSize({ width: 1366, height: 1000 });
  traceApi(page);
  mkdirSync(output, { recursive: true });

  // 更多入口与岗位分区一致，保留欠费复核，隐藏未开放的付款和计提入口。
  await page.goto('/workspace/documents', { waitUntil: 'domcontentloaded' });
  await choosePersona(page, 'reviewer');
  // 复核主管切换身份后默认进入复核收件箱，需从主导航进入单据工作台。
  await openDocumentsFromNav(page);
  await expandBusiness(page);
  await waitDocuments(page);
  await expect(page.locator('.dw-demo summary')).toContainText('共 7 项');
  await expect(demoButton(page, '欠费结算单')).toHaveCount(1);
  for (const hidden of ['付款台账', '计提摊销台账', '计提摊销字典']) {
    await expect(demoButton(page, hidden)).toHaveCount(0);
  }
  await expect(demoButton(page, '经营报表')).toHaveCount(0);
  await expect(demoButton(page, '科目余额表')).toHaveCount(1);
  await expect(demoButton(page, '电子凭证归档').locator('em')).toHaveText('可办理');
  await page.locator('.dw-demo').scrollIntoViewIfNeeded();
  await page.screenshot({ path: `${output}/05-reviewer-restricted-menu.png`, fullPage: true });
});

test('B10 Demo 业务菜单：移动端可打开菜单并进入档案中心与正式账簿', async ({ page }) => {
  test.setTimeout(240_000);
  await page.setViewportSize({ width: 390, height: 844 });
  traceApi(page);
  mkdirSync(output, { recursive: true });

  await page.goto('/workspace/documents', { waitUntil: 'domcontentloaded' });
  await choosePersona(page, 'accountant');
  await waitDocuments(page);
  await page.locator('.dw-demo').scrollIntoViewIfNeeded();
  await expect(page.locator('.dw-demo summary')).toContainText('共 11 项');
  await expandBusiness(page);
  await demoButton(page, '电子凭证归档').click();
  await expect(page.getByRole('heading', { name: '电子凭证档案中心', exact: true })).toBeVisible({
    timeout: 30_000,
  });
  await page.getByRole('heading', { name: '电子凭证档案中心', exact: true }).scrollIntoViewIfNeeded();
  await page.screenshot({ path: `${output}/06-mobile-archive-center.png`, fullPage: false });
  await openDocumentsFromNav(page);
  await expandBusiness(page);
  await waitDocuments(page);
  await page.locator('.dw-demo').scrollIntoViewIfNeeded();
  await demoButton(page, '财务报表').click();
  await expect(page).toHaveURL(/#formal-close$/);
  await expect(page.getByRole('heading', { name: '正式账簿', exact: true })).toBeVisible({
    timeout: 30_000,
  });
  await expect(page.locator('#formal-close')).toBeVisible({ timeout: 30_000 });
  await page.locator('#formal-close').scrollIntoViewIfNeeded();
  await page.screenshot({ path: `${output}/07-mobile-formal-close.png`, fullPage: false });
});
