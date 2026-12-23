import { test, expect, type Page } from '@playwright/test';
import { mkdirSync } from 'node:fs';
import { choosePersona, openNavigation } from './ui-navigation';

test.setTimeout(300_000);
const out = 'tmp_test/fsc-opt/20261216-opt09-ui/after';
mkdirSync(out, { recursive: true });

const ledgerNav = (page: Page) => page.getByRole('navigation', { name: '台账分区', exact: true });
const documentsHeading = (page: Page) =>
  page.getByRole('heading', { name: '业务单据', exact: true });

async function settle(page: Page, ms = 900) {
  await page.waitForLoadState('domcontentloaded');
  await page.waitForTimeout(ms);
}

async function areaLabels(page: Page): Promise<string[]> {
  return ledgerNav(page)
    .getByRole('group')
    .evaluateAll((nodes) => nodes.map((node) => node.getAttribute('aria-label') ?? ''));
}

async function tabLabels(page: Page): Promise<string[]> {
  const labels = await ledgerNav(page).getByRole('button').allTextContents();
  return labels.map((label) => label.replace(/\s+/g, ' ').trim());
}

async function openTab(page: Page, label: string) {
  const tab = ledgerNav(page).getByRole('button', { name: label, exact: true });
  await tab.click();
  await expect(tab).toHaveAttribute('aria-pressed', 'true');
  await expect(documentsHeading(page)).toBeVisible();
}

async function openAccounting(page: Page, persona: string) {
  await page.goto('/workspace/documents', { waitUntil: 'domcontentloaded' });
  await choosePersona(page, persona);
  const heading = documentsHeading(page);
  try {
    await expect(heading).toBeVisible({ timeout: 8000 });
  } catch {
    // 复核主管登录后落在复核工作台，需要从主导航进入业务单据。
    if ((page.viewportSize()?.width ?? 1366) > 740) {
      await openNavigation(page);
      await page
        .getByRole('navigation', { name: '主导航', exact: true })
        .getByRole('button', { name: '业务单据', exact: true })
        .click();
    } else {
      await openNavigation(page);
      await page
        .getByRole('dialog', { name: '工作空间导航', exact: true })
        .getByRole('button', { name: '业务单据', exact: true })
        .click();
    }
    await expect(heading).toBeVisible({ timeout: 30_000 });
  }
  await settle(page);
}

async function openPerspective(page: Page, label: string) {
  await page.goto('/workspace/workbench', { waitUntil: 'domcontentloaded' });
  const chip = page.getByRole('button', { name: label, exact: true });
  await expect(chip).toBeVisible({ timeout: 30_000 });
  await chip.click();
  await expect(chip).toHaveAttribute('aria-pressed', 'true');
}

test('桌面：共享中心负责人按五类入口进入台账办理并返回原工作台', async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 900 });
  await openAccounting(page, 'accountant');
  // 默认财务主管视角只含复核区；负责人切到核算会计视角后可见完整台账与集团管理。
  await openPerspective(page, '核算会计');
  await openNavigation(page);
  await page
    .getByRole('navigation', { name: '主导航', exact: true })
    .getByRole('button', { name: '业务单据', exact: true })
    .click();
  await expect(documentsHeading(page)).toBeVisible({ timeout: 30_000 });
  await settle(page);
  await expect(ledgerNav(page)).toBeVisible();
  expect(await areaLabels(page)).toEqual([
    '今日工作',
    '单据处理',
    '资金与对账',
    '核算与月结',
    '集团管理',
  ]);
  expect(await tabLabels(page)).toEqual([
    '业务单据',
    '异常池',
    '欠费结算',
    '付款台账',
    '计提摊销',
    '自动化建议',
    '对账与经营分析',
    '自动化指标',
    '主账设置与 T+ 交接',
    '税务工作台与政策库',
    '印花税闭环',
    '连接器',
    '工资与社保',
    'Agent 评测与运营',
  ]);
  await expect(page.locator('.dw-eyebrow')).toHaveText('单据处理与台账');
  await expect(page.getByText('查看审计依据与流转规则', { exact: true })).toBeVisible();
  const dwText = (await page.locator('.dw').innerText()).replace(/\s+/g, ' ');
  expect(dwText).not.toContain('P1 业务单据');
  expect(dwText).not.toContain('当前登录：');
  expect(dwText).not.toContain('· owner');
  await page.screenshot({ path: `${out}/desktop-accountant-documents.png` });

  await openTab(page, '付款台账');
  await page.screenshot({ path: `${out}/desktop-accountant-payment.png` });
  await openTab(page, '对账与经营分析');
  await openTab(page, '税务工作台与政策库');
  await openTab(page, '连接器');
  await openTab(page, '异常池');
  await openTab(page, '业务单据');

  // 从台账返回我的工作，再经浏览器后退回到原台账。
  await page
    .getByRole('navigation', { name: '常用功能', exact: true })
    .getByRole('button', { name: '我的工作', exact: true })
    .click();
  await expect(
    page.getByRole('heading', { name: '核算会计工作台', exact: true, level: 1 }),
  ).toBeVisible({ timeout: 30_000 });
  await page.screenshot({ path: `${out}/desktop-accountant-workbench.png` });
  await page.goBack();
  await expect(documentsHeading(page)).toBeVisible({ timeout: 30_000 });
  await settle(page);
  expect(await areaLabels(page)).toEqual([
    '今日工作',
    '单据处理',
    '资金与对账',
    '核算与月结',
    '集团管理',
  ]);

  // 旧链接直接打开仍按当前岗位分组展示。
  await page.goto('/workspace/documents', { waitUntil: 'domcontentloaded' });
  await expect(documentsHeading(page)).toBeVisible({ timeout: 30_000 });
  await settle(page);
  // 负责人始终具有集团管理权限；刷新后虽回到默认岗位视角，管理分区仍必须可进入。
  expect(await tabLabels(page)).toHaveLength(14);
});

test('桌面：具备运营权限的负责人切到出纳视角仍可进入集团管理', async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 900 });
  await openAccounting(page, 'accountant');
  await openPerspective(page, '出纳');
  await openNavigation(page);
  await expect(
    page.getByRole('heading', { name: '出纳工作台', exact: true, level: 1 }),
  ).toBeVisible({ timeout: 30_000 });
  await page
    .getByRole('navigation', { name: '主导航', exact: true })
    .getByRole('button', { name: '业务单据', exact: true })
    .click();
  await expect(documentsHeading(page)).toBeVisible({ timeout: 30_000 });
  await settle(page);
  expect(await areaLabels(page)).toEqual(['今日工作', '单据处理', '资金与对账', '集团管理']);
  expect(await tabLabels(page)).toEqual([
    '业务单据',
    '异常池',
    '欠费结算',
    '付款台账',
    '自动化建议',
    '对账与经营分析',
    '连接器',
    '工资与社保',
    'Agent 评测与运营',
  ]);
  await page.screenshot({ path: `${out}/desktop-cashier-documents.png` });
  // 清理视角存储，避免影响后续用例
  await page.evaluate(() => window.localStorage.clear());
});

test('桌面：复核主管只见复核业务分区与业务台账，不见集团管理后台', async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 900 });
  await openAccounting(page, 'reviewer');
  expect(await areaLabels(page)).toEqual(['今日工作', '单据处理', '资金与对账', '核算与月结']);
  expect(await tabLabels(page)).toEqual([
    '业务单据',
    '异常池',
    '欠费结算',
    '对账与经营分析',
    '自动化指标',
    '主账设置与 T+ 交接',
    '税务工作台与政策库',
    '印花税闭环',
  ]);
  const dwText = await page.locator('.dw').innerText();
  expect(dwText).not.toContain('连接器');
  expect(dwText).not.toContain('工资与社保');
  expect(dwText).not.toContain('Agent 评测与运营');
  await page.screenshot({ path: `${out}/desktop-reviewer-documents.png` });
});

test('手机：核算会计台账分组换行且无横向溢出', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await openAccounting(page, 'accountant');
  await openPerspective(page, '核算会计');
  await openNavigation(page);
  await page
    .getByRole('dialog', { name: '工作空间导航', exact: true })
    .getByRole('button', { name: '业务单据', exact: true })
    .click();
  await expect(documentsHeading(page)).toBeVisible({ timeout: 30_000 });
  await settle(page);
  expect(await areaLabels(page)).toEqual([
    '今日工作',
    '单据处理',
    '资金与对账',
    '核算与月结',
    '集团管理',
  ]);
  expect(await tabLabels(page)).toHaveLength(14);
  const metrics = await page.evaluate(() => {
    const nav = document.querySelector('nav.dw-tabs');
    const width = nav
      ? [...nav.querySelectorAll('.dw-tab-group')].map(
          (group) => group.getBoundingClientRect().width,
        )
      : [];
    return {
      scrollWidth: document.documentElement.scrollWidth,
      clientWidth: document.documentElement.clientWidth,
      groupWidths: width,
      viewport: window.innerWidth,
    };
  });
  expect(metrics.scrollWidth).toBeLessThanOrEqual(metrics.clientWidth + 1);
  expect(metrics.groupWidths.every((value) => value <= metrics.viewport)).toBe(true);
  await page.screenshot({ path: `${out}/mobile-accountant-documents.png`, fullPage: true });
  await openTab(page, '付款台账');
  await openTab(page, '业务单据');
});

test('手机：复核主管业务单据按岗位收敛且可点开分区', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await openAccounting(page, 'reviewer');
  expect(await areaLabels(page)).toEqual(['今日工作', '单据处理', '资金与对账', '核算与月结']);
  expect(await tabLabels(page)).toHaveLength(8);
  expect(await tabLabels(page)).toContain('欠费结算');
  expect(await tabLabels(page)).not.toContain('付款台账');
  expect(await tabLabels(page)).not.toContain('工资与社保');
  await page.screenshot({ path: `${out}/mobile-reviewer-documents.png`, fullPage: true });
  await openTab(page, '印花税闭环');
  await openTab(page, '业务单据');
});

test('桌面与手机：各角色首页实拍与横向溢出核对', async ({ page }) => {
  for (const viewport of [
    { width: 1366, height: 900, prefix: 'desktop' },
    { width: 390, height: 844, prefix: 'mobile' },
  ]) {
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
    for (const persona of ['accountant', 'reviewer', 'finance', 'department', 'employee']) {
      await page.goto('/workspace/home', { waitUntil: 'domcontentloaded' });
      await choosePersona(page, persona);
      await settle(page, 1200);
      const overflow = await page.evaluate(
        () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
      );
      expect(overflow, `${viewport.prefix}-${persona} horizontal overflow`).toBeLessThanOrEqual(1);
      await page.screenshot({ path: `${out}/${viewport.prefix}-home-${persona}.png` });
    }
  }
});

test('桌面：五个岗位视角的分区权限与截图', async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 900 });
  await openAccounting(page, 'accountant');
  const expected: Record<string, { areas: string[]; tabs: string[] }> = {
    出纳: {
      areas: ['今日工作', '单据处理', '资金与对账', '集团管理'],
      tabs: [
        '业务单据',
        '异常池',
        '欠费结算',
        '付款台账',
        '自动化建议',
        '对账与经营分析',
        '连接器',
        '工资与社保',
        'Agent 评测与运营',
      ],
    },
    核算会计: {
      areas: ['今日工作', '单据处理', '资金与对账', '核算与月结', '集团管理'],
      tabs: [
        '业务单据',
        '异常池',
        '欠费结算',
        '付款台账',
        '计提摊销',
        '自动化建议',
        '对账与经营分析',
        '自动化指标',
        '主账设置与 T+ 交接',
        '税务工作台与政策库',
        '印花税闭环',
        '连接器',
        '工资与社保',
        'Agent 评测与运营',
      ],
    },
    税务会计: {
      areas: ['今日工作', '资金与对账', '核算与月结', '集团管理'],
      tabs: [
        '业务单据',
        '异常池',
        '自动化建议',
        '对账与经营分析',
        '自动化指标',
        '税务工作台与政策库',
        '印花税闭环',
        '连接器',
        '工资与社保',
        'Agent 评测与运营',
      ],
    },
    财务主管: {
      areas: ['今日工作', '单据处理', '资金与对账', '核算与月结', '集团管理'],
      tabs: [
        '业务单据',
        '异常池',
        '欠费结算',
        '对账与经营分析',
        '自动化指标',
        '主账设置与 T+ 交接',
        '税务工作台与政策库',
        '印花税闭环',
        '连接器',
        '工资与社保',
        'Agent 评测与运营',
      ],
    },
    档案员: {
      areas: ['今日工作', '资金与对账', '核算与月结', '集团管理'],
      tabs: [
        '业务单据',
        '异常池',
        '对账与经营分析',
        '主账设置与 T+ 交接',
        '连接器',
        '工资与社保',
        'Agent 评测与运营',
      ],
    },
  };
  for (const [label, want] of Object.entries(expected)) {
    await openPerspective(page, label);
    await openNavigation(page);
    await page
      .getByRole('navigation', { name: '主导航', exact: true })
      .getByRole('button', { name: '业务单据', exact: true })
      .click();
    await expect(documentsHeading(page)).toBeVisible({ timeout: 30_000 });
    await settle(page);
    expect(await areaLabels(page), `${label} areas`).toEqual(want.areas);
    expect([...(await tabLabels(page))].sort(), `${label} tabs`).toEqual([...want.tabs].sort());
    await page.screenshot({ path: `${out}/desktop-perspective-${label}-documents.png` });
  }
});

test('桌面：刷新保持岗位视角，键盘可切换分区且焦点可见', async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 900 });
  await openAccounting(page, 'accountant');
  await openPerspective(page, '税务会计');
  await openNavigation(page);
  await page
    .getByRole('navigation', { name: '主导航', exact: true })
    .getByRole('button', { name: '业务单据', exact: true })
    .click();
  await expect(documentsHeading(page)).toBeVisible({ timeout: 30_000 });
  await settle(page);
  await page.reload({ waitUntil: 'domcontentloaded' });
  await expect(documentsHeading(page)).toBeVisible({ timeout: 30_000 });
  await settle(page);
  expect(await areaLabels(page)).toEqual(['今日工作', '资金与对账', '核算与月结', '集团管理']);
  expect(await tabLabels(page)).toHaveLength(10);
  const tab = ledgerNav(page).getByRole('button', { name: '印花税闭环', exact: true });
  await tab.focus();
  await page.keyboard.press('Enter');
  await expect(tab).toHaveAttribute('aria-pressed', 'true');
  await expect(tab).toBeFocused();
  const outline = await tab.evaluate((node) => {
    const style = window.getComputedStyle(node);
    return { style: style.outlineStyle, width: style.outlineWidth, color: style.outlineColor };
  });
  expect(outline.style).not.toBe('none');
  expect(parseFloat(outline.width)).toBeGreaterThan(0);
  await page.screenshot({ path: `${out}/desktop-tax-keyboard-focus.png` });
});

test('桌面：等效 200% 缩放下台账页无横向溢出', async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 900 });
  await openAccounting(page, 'accountant');
  await openPerspective(page, '核算会计');
  await openNavigation(page);
  await page
    .getByRole('navigation', { name: '主导航', exact: true })
    .getByRole('button', { name: '业务单据', exact: true })
    .click();
  await expect(documentsHeading(page)).toBeVisible({ timeout: 30_000 });
  await settle(page);
  await page.setViewportSize({ width: 683, height: 900 });
  await settle(page, 600);
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(1);
  expect(await ledgerNav(page).getByRole('button').count()).toBe(14);
  await page.screenshot({
    path: `${out}/desktop-accountant-documents-zoom200.png`,
    fullPage: true,
  });
});

test('撤权/非会计岗位深链到业务单据会回到本我的工作且不显示台账', async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 900 });
  for (const persona of ['finance', 'department', 'employee']) {
    await page.goto('/workspace/documents', { waitUntil: 'domcontentloaded' });
    await choosePersona(page, persona);
    await expect(page).toHaveURL(/\/workspace\/home(?:[?#]|$)/, { timeout: 30_000 });
    await settle(page, 600);
    await expect(ledgerNav(page)).toHaveCount(0);
    await expect(documentsHeading(page)).toHaveCount(0);
  }
});
