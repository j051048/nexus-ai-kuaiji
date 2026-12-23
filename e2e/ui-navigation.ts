import { expect, type Page, type Response, type Locator } from '@playwright/test';
import { presentationRole, workSurface } from '../src/workspace-presentation';

/** Choose an explicit authorized company, never assume a multi-company default. */
export async function selectIntakeCompany(dialog: Locator, name = '杭州青屿空间设计有限公司') {
  const company = dialog.getByLabel('事项客户企业', { exact: true });
  await expect(company).toBeVisible();
  if (await company.evaluate((node) => node.tagName === 'SELECT')) {
    await company.selectOption({ label: name });
    await expect(company.locator('option:checked')).toHaveText(name);
  } else {
    await expect(company).toHaveText(name);
  }
}

export async function openNavigation(page: Page) {
  const opener = page.getByRole('button', { name: '打开工作空间导航', exact: true });
  if ((page.viewportSize()?.width ?? 1280) <= 740) {
    await expect
      .poll(
        async () =>
          (await page.locator('.client-portal').isVisible()) || (await opener.isVisible()),
      )
      .toBe(true);
    if (await page.locator('.client-portal').isVisible()) return;
    await expect(opener).toBeVisible();
    if ((await opener.getAttribute('aria-expanded')) !== 'true') await opener.click();
    await expect(page.getByRole('dialog', { name: '工作空间导航', exact: true })).toBeVisible({
      timeout: 30_000,
    });
  }
  // Finance sidebar keeps the former primary navigation in a collapsed group.
  // Wait for the workspace navigation shell: the page heading can paint first.
  const shell = page.locator('.finance-rail, .client-portal:visible, .admin-shell');
  const present = await shell
    .first()
    .waitFor({ state: 'attached', timeout: 30_000 })
    .then(() => true)
    .catch(() => false);
  if (!present || (await page.locator('.client-portal:visible, .admin-shell').count()) > 0) return;
  const details = page.locator('details.finance-more');
  if ((await details.count()) > 0 && (await details.getAttribute('open')) === null) {
    await details.locator(':scope > summary').click();
  }
}

export async function choosePersona(page: Page, persona: string) {
  await openNavigation(page);
  const chooser = page.getByLabel('切换验证身份');
  await expect(chooser).toBeVisible();
  // A restored local persona does not trigger React onChange when reselected.
  if ((await chooser.inputValue()) === persona) {
    const close = page.getByRole('button', { name: '关闭导航', exact: true });
    if (await close.isVisible()) await close.click();
    return;
  }
  // A direct-page reload can briefly render a generic firm shell before the
  // newly signed-in employee's profile arrives. Observe that identity's real
  // profile response; do not add a hidden extra API read or guess from its name.
  const profiles: Response[] = [];
  const observe = (response: Response) => {
    if (
      ['/api/workspace/bootstrap', '/api/workspace/profile'].includes(
        new URL(response.url()).pathname,
      )
    )
      profiles.push(response);
  };
  page.on('response', observe);
  try {
    const [session] = await Promise.all([
      page.waitForResponse((response) => {
        const url = new URL(response.url());
        return url.pathname === '/api/session' && url.searchParams.get('persona') === persona;
      }),
      page.getByLabel('切换验证身份').selectOption(persona),
    ]);
    expect(session.ok()).toBe(true);
    const { token } = await session.json();
    const selectedProfile = () =>
      profiles.find(
        (response) =>
          response.request().headers().authorization === `Bearer ${token}` && response.ok(),
      );
    await expect.poll(() => !!selectedProfile(), { timeout: 30_000 }).toBe(true);
    const result = await selectedProfile()!.json();
    const profile = result.profile ?? result;
    expect(typeof profile.can_accounting).toBe('boolean');
    const surface = workSurface(presentationRole(profile));
    await expect(
      page.locator(
        surface === 'client'
          ? '.client-portal'
          : surface === 'admin'
            ? '.admin-shell'
            : '.agent-sidebar',
      ),
    ).toBeVisible({ timeout: 30_000 });
    await expect(page.getByLabel('切换验证身份')).toHaveValue(persona);
  } finally {
    page.off('response', observe);
  }
  // A persona change remounts the finance sidebar and closes its 更多功能 group.
  // Re-expand it on desktop so tests that inspect the role's 主导航 see the new role's menu.
  // On mobile the opener would leave the slide-out sidebar covering the page.
  if ((page.viewportSize()?.width ?? 1280) > 740) await openNavigation(page);
}

export async function openBusiness(page: Page) {
  await openNavigation(page);
  const portal = page.getByRole('navigation', { name: '子公司财税服务', exact: true });
  const nav = page.getByRole('navigation', { name: '主导航', exact: true });
  const labels =
    /^(我要报销|部门单据|收支核验|待审与单据|报销与收支|子公司单据|业务事项|我的事项|部门事项|客户事项)$/;
  if (await portal.count()) {
    const portalAction = portal.getByRole('button', { name: labels });
    if (await portalAction.count()) {
      await portalAction.click();
      return;
    }
  }
  // 专业岗位默认视角（如财务主管）不含收支入口；业务办理在核算会计视角。
  if ((await nav.getByRole('button', { name: labels }).count()) === 0) {
    await page.goto('/workspace/workbench', { waitUntil: 'domcontentloaded' });
    const perspective = page.getByRole('button', { name: '核算会计', exact: true });
    await expect(perspective).toBeVisible({ timeout: 30_000 });
    await perspective.click();
    await openNavigation(page);
  }
  const action = nav.getByRole('button', { name: labels });
  const more = nav.locator('summary').filter({ hasText: /^更多日常单据与台账$/ });
  await expect
    .poll(async () => (await portal.count()) + (await action.count()) + (await more.count()))
    .toBeGreaterThan(0);
  if (
    !(await action.first().isVisible()) &&
    (await more.count()) > 0 &&
    (await more.locator('..').getAttribute('open')) === null
  ) {
    await more.click();
  }
  await action.first().click();
}

/** 通过共享中心实际菜单选定唯一账套，移动端选定后会自动收起侧栏。 */
export async function openAccountCatalog(page: Page, name: string) {
  await expect(page.getByRole('main', { name: '我的工作' })).toBeVisible();
  await openNavigation(page);
  const picker = page.getByLabel('选择单位、账套和月份');
  // The unscoped workbench deliberately keeps book choices lazy. Trigger the
  // same focus path a keyboard or touch user uses, then wait for the real
  // authorized options; do not replace this with a first-paint prefetch.
  await expect(picker).toBeEnabled();
  await picker.focus();
  await expect(picker.locator('option:not([value=""])').first()).toBeAttached();
  const option = picker.locator('option').filter({ hasText: name });
  await expect(option).toHaveCount(1);
  const id = await option.getAttribute('value');
  expect(id).toBeTruthy();
  await picker.selectOption(id!);
  if ((page.viewportSize()?.width ?? 1280) <= 740) {
    await expect(page.getByRole('dialog', { name: '工作空间导航', exact: true })).toBeHidden();
    await openNavigation(page);
  }
  await expect(picker).toHaveValue(id!);
  await page
    .getByRole('navigation', { name: '财务模块' })
    .getByText('基础设置', { exact: true })
    .click();
  await page.getByLabel('基础设置菜单').getByText('会计科目', { exact: true }).click();
  await expect(page).toHaveURL(/workspace\/catalog/);
  await expect(page).toHaveURL(new RegExp('book=' + id));
  await expect(page.getByLabel('核算设置栏目')).toBeVisible();
}

export async function openAccounting(page: Page) {
  await openNavigation(page);
  const shell = page.locator('details').filter({ has: page.locator('nav[aria-label="主导航"]') });
  await expect(shell).toBeAttached({ timeout: 30_000 });
  if ((await shell.getAttribute('open')) === null) {
    await shell.locator(':scope > summary').filter({ hasText: '更多功能' }).click();
  }
  const nav = page.getByRole('navigation', { name: '主导航', exact: true });
  // 身份尚未返回时导航壳可能是空的：先等真实菜单项出现，再决定主入口。
  const primary = nav.getByRole('button', {
    name: /^(子公司账套|总账与凭证|总账与账簿|客户账套|客户企业)$/,
  });
  const professional = nav.getByRole('button', { name: '会计工作台', exact: true });
  const summary = nav.locator('summary').filter({ hasText: /^总账与凭证快捷入口$/ });
  await expect
    .poll(
      async () => (await primary.count()) + (await professional.count()) + (await summary.count()),
      {
        timeout: 30_000,
      },
    )
    .toBeGreaterThan(0);
  if (await primary.first().isVisible()) {
    await primary.first().click();
  } else {
    if (
      (await summary.count()) > 0 &&
      (await summary.locator('..').getAttribute('open')) === null
    ) {
      await summary.click();
    }
    const target = (await primary.count()) ? primary.first() : professional.first();
    await target.click();
  }
  const picker = page.locator('.books-panel').getByLabel('搜索企业名称', { exact: true });
  const switchBook = page.locator('.book-focus-selector:not([open]) > summary');
  await expect(picker.or(switchBook).first()).toBeVisible({ timeout: 30_000 });
  if (await switchBook.isVisible()) await switchBook.click();
  await expect(picker).toBeVisible({ timeout: 30_000 });
}

/** The firm-owner primary menu has no home item; use its real brand link. */
export async function returnWorkspaceHome(page: Page) {
  await page.getByRole('link', { name: '衡账，返回工作台', exact: true }).click();
  await expect(page).toHaveURL(/\/workspace\/home(?:[?#]|$)/);
}

const navLabelAliases: Record<string, string> = {
  事务所驾驶舱: '各单位进度',
  全所概览: '各单位进度',
  经营洞察: '数据看板',
  数据接入中心: '外部数据接入',
  数据接入: '外部数据接入',
  客户月度进度: '报税与月结',
  月度交付: '报税与月结',
  客户开通: '新增单位',
  异常协调: '异常处理',
  待处理与人员分工: '异常处理',
  运行可观测性: '系统运行诊断',
  费用与运行监控: '智能用量监控',
  后台运行: '后台处理记录',
  票据处理任务: '票据识别队列',
  试点评测: '规则效果评测',
  成员与账套授权: '人员分工与权限',
  事务所管理: '子公司与人员',
  权限分工: '人员分工与权限',
  效率与工作量: '工作量与工时',
  异常与补件: '高风险与补件',
  冲销重做: '冲销与调整',
  消息: '消息通知',
  业务事项: '报销与收支',
};

/** Business shortcuts and technical settings keep their real authorized routes. */
export async function openFirmTool(page: Page, name: string) {
  await openNavigation(page);
  const nav = page.getByRole('navigation', { name: '主导航', exact: true });
  const label = navLabelAliases[name] ?? name;
  const target = nav.getByRole('button', { name: label, exact: true }).first();
  if (await target.isVisible()) {
    await target.click();
    return;
  }
  const escaped = label.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const group = nav.locator('details').filter({
    has: page.locator('button').filter({ hasText: new RegExp(`^${escaped}$`) }),
  });
  await expect(group.first()).toBeVisible({ timeout: 15_000 });
  if ((await group.first().getAttribute('open')) === null) {
    await group.first().locator('summary').click();
  }
  await expect(target).toBeVisible();
  await target.click();
}

async function expand(page: Page, label: string) {
  const mapped =
    (
      {
        设置: '中心配置与运维',
        会计工作区: '总账与凭证快捷入口',
        日常业务: '更多日常单据与台账',
      } as Record<string, string>
    )[label] ?? label;
  if (['中心配置与运维', '总账与凭证快捷入口', '更多日常单据与台账'].includes(mapped)) {
    await openNavigation(page);
  }
  const summary = page.locator('summary').filter({ hasText: new RegExp(`^${mapped}$`) });
  // 财务侧栏把旧的快捷入口收在“更多功能”中，普通导航没有这个折叠层。
  await expect(summary).toBeAttached({ timeout: 30_000 });
  // 目标入口可能位于财务侧栏“更多功能”、窄屏“账套操作与记账流程”等任意嵌套折叠层里；
  // 从最外层未展开的 details 开始逐层打开，直到目标 summary 可见。
  for (let depth = 0; depth < 6; depth += 1) {
    if (await summary.isVisible().catch(() => false)) break;
    const closed = page.locator('details:not([open])').filter({ has: summary });
    const outer = closed.first();
    if (!(await outer.count())) break;
    const outerSummary = outer.locator(':scope > summary').first();
    await expect(outerSummary).toBeVisible({ timeout: 15_000 });
    await outerSummary.click();
  }
  // 本机 vite 首次编译可达数十秒；给首个导航断言充足时间，避免冷启动假失败。
  await expect(summary).toBeVisible({ timeout: 30_000 });
  if ((await summary.locator('..').getAttribute('open')) === null) await summary.click();
}

export async function openBookTools(page: Page) {
  await expand(page, '更多账套操作');
}
export async function openBookSettings(page: Page) {
  await expand(page, '账套设置');
}
export async function openManagement(page: Page) {
  // Client portal deliberately has no firm-management navigation.
  if (await page.getByRole('navigation', { name: '子公司财税服务', exact: true }).count()) return;
  await expand(page, '中心配置与运维');
}

export async function previewPastedStatement(
  page: Page,
  content: string,
  bank = '虚构银行-1234',
  namespace = 'bank-statement',
) {
  await page.getByRole('button', { name: '导入流水', exact: true }).click();
  const dialog = page.getByRole('dialog', { name: '导入原始流水', exact: true });
  await dialog.locator('summary').filter({ hasText: '或直接粘贴中文' }).click();
  await dialog.getByLabel('粘贴流水内容（含表头）', { exact: true }).fill(content);
  await dialog.getByRole('button', { name: '识别粘贴内容', exact: true }).click();
  await expect(dialog.getByRole('button', { name: '确认字段', exact: true })).toBeDisabled();
  await dialog.getByLabel('固定来源标识', { exact: true }).fill(namespace);
  await dialog.getByLabel('银行账号标识（脱敏）', { exact: true }).fill(bank);
  await dialog.getByRole('button', { name: '确认字段', exact: true }).click();
  await dialog.getByRole('button', { name: '预览流水', exact: true }).click();
  await expect(dialog.getByRole('heading', { name: '核对本次导入', exact: true })).toBeVisible();
  return dialog;
}

export async function confirmStatement(page: Page) {
  const dialog = page.getByRole('dialog', { name: '导入原始流水', exact: true });
  await dialog
    .getByLabel('我已核对目标企业、月份、账号、字段和收入支出合计', { exact: true })
    .check();
  await dialog.getByRole('button', { name: '确认导入', exact: true }).click();
  await expect(dialog).toHaveCount(0);
}
