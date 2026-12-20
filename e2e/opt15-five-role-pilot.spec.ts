import { expect, test } from '@playwright/test';
import { openNavigation } from './ui-navigation';

// OPT15 本地合成演练的浏览器侧证据：只用仓库明确虚构的本地身份和示例账套，
// 不接真实客户、不填真实签认。五法人×五岗位×双期的完整业务链路由
// nexus_backend/tests/test_opt15_pilot_dual_period.py 在真实 API/隔离 PG 上执行。
test.setTimeout(120_000);

for (const width of [1440, 390]) {
  test(`OPT15 职责岗位真实页面授权撤销与矩阵 ${width}`, async ({ page, request }) => {
    const session = await (await request.get('/api/session?persona=accountant')).json();
    const headers = { Authorization: `Bearer ${session.token}` };
    const workbench = await (await request.get('/api/workbench?limit=20', { headers })).json();
    const book = workbench.books.find(
      (entry: { permissions: { review?: boolean; manage?: boolean } }) =>
        entry.permissions.review || entry.permissions.manage,
    );
    expect(book, '种子示例账套应可由当前会计复核身份管理').toBeTruthy();
    // 共享库里前置用例可能创建名称更靠前的账套，页面权限矩阵只加载前 20 本。
    // 若被选中的账套还没有吴倩的成员记录，先经真实接口补上复核成员关系，使
    // “已具备编辑权限的复核人不能授予复核主管”规则可稳定验证；结束时精确清理。
    const reviewerSession = await (await request.get('/api/session?persona=reviewer')).json();
    const reviewerMe = await (
      await request.get('/api/me', {
        headers: { Authorization: `Bearer ${reviewerSession.token}` },
      })
    ).json();
    const reviewerId = reviewerMe.user.id as string;
    const membersResponse = await request.get(`/api/books/${book.id}/members`, { headers });
    expect(membersResponse.ok(), '应能读取所选账套的成员').toBe(true);
    const membersPayload = (await membersResponse.json()) as {
      members: Array<{ user_id: string }>;
    };
    const hadReviewerMember = membersPayload.members.some(
      (member) => member.user_id === reviewerId,
    );
    if (!hadReviewerMember) {
      expect(
        (
          await request.put(`/api/books/${book.id}/members/${reviewerId}`, {
            headers,
            data: { role: 'reviewer' },
          })
        ).ok(),
        '为所选账套补充复核成员以验证职责岗位矩阵',
      ).toBe(true);
    }
    // 增加一名无编辑/复核基础权限的事务所复核成员，用于真实页面验证“档案管理”
    // 职责岗位的授予与撤销；吴倩（基础 reviewer，隐含 edit）授予复核主管会按
    // 产品规则返回 409，先在页面验证该拒绝，再切到档案管理岗完成授予/撤销。
    const employeeSession = await (await request.get('/api/session?persona=employee')).json();
    const employeeMe = await (
      await request.get('/api/me', {
        headers: { Authorization: `Bearer ${employeeSession.token}` },
      })
    ).json();
    const archiveMember = {
      user_id: employeeMe.user.id as string,
      name: employeeMe.user.name as string,
      email: employeeMe.user.email as string,
    };
    expect(
      (
        await request.put('/api/firm/members', {
          headers,
          data: { email: archiveMember.email, role: 'reviewer' },
        })
      ).ok(),
    ).toBe(true);
    expect(
      (
        await request.put(`/api/books/${book.id}/members/${archiveMember.user_id}`, {
          headers,
          data: { role: 'viewer' },
        })
      ).ok(),
    ).toBe(true);

    try {
      await page.setViewportSize({ width, height: 900 });
      const workbenchResponse = page.waitForResponse(
        (response) => new URL(response.url()).pathname === '/api/workbench' && response.ok(),
      );
      // 只用使用账套工作台的页面（如总账），确保 App 加载 books 供权限矩阵选择。
      await page.goto('/workspace/ledger');
      const workbenchPayload = await (await workbenchResponse).json();
      expect(workbenchPayload.books.some((entry: { id: string }) => entry.id === book.id)).toBe(
        true,
      );
      await openNavigation(page);
      await page
        .getByRole('navigation', { name: '财务模块' })
        .getByRole('button', { name: '系统管理', exact: true })
        .click();
      await page.getByRole('button', { name: '用户与权限', exact: true }).click();
      await expect(page.getByRole('dialog')).toBeVisible();
      await page.getByRole('tab', { name: '账套分工', exact: true }).click();
      const bookSelect = page.locator('#access-book');
      await expect.poll(() => bookSelect.locator('option').count()).toBeGreaterThan(0);
      await bookSelect.selectOption(book.id);
      page.on('dialog', async (dialog) => {
        expect(dialog.type()).toBe('confirm');
        expect(dialog.message()).toContain(book.period);
        expect(dialog.message()).toContain(book.id.slice(-6));
        await dialog.accept();
      });

      const panel = page.getByRole('region', { name: '岗位职责与权限矩阵' });
      await expect(panel).toBeVisible();
      const matrix = page.getByRole('table', { name: '成员权限与冲突矩阵' });
      await expect(matrix).toBeVisible();
      const memberSelect = panel.getByLabel('职责岗位成员', { exact: true });
      const roleSelect = panel.getByLabel('职责岗位角色', { exact: true });
      const reason = panel.getByLabel('职责岗位变更理由', { exact: true });
      const reviewerOption = memberSelect.locator('option', { hasText: '吴倩' });
      await expect(reviewerOption).toHaveCount(1);
      await memberSelect.selectOption((await reviewerOption.getAttribute('value')) ?? '');
      await roleSelect.selectOption({ label: '复核主管' });
      await reason.fill('OPT15 本地合成双期演练：验证复核主管授予限制');
      const rejectedResponse = page.waitForResponse(
        (response) =>
          response.url().includes('/duty-roles/') && response.request().method() === 'PUT',
      );
      await panel.getByRole('button', { name: '授予岗位职责', exact: true }).click();
      expect((await rejectedResponse).status()).toBe(409);
      await expect(
        panel.getByText('复核职责岗位必须与经办职责分离，不得授予已具备编辑权限或经办岗位的账号'),
      ).toBeVisible();

      const archiveOption = memberSelect.locator('option', { hasText: archiveMember.name });
      await expect(archiveOption).toHaveCount(1);
      await memberSelect.selectOption((await archiveOption.getAttribute('value')) ?? '');
      await roleSelect.selectOption({ label: '档案管理' });
      await reason.fill('OPT15 本地合成双期演练：档案管理岗');
      const grantResponse = page.waitForResponse(
        (response) =>
          response.url().includes('/duty-roles/') && response.request().method() === 'PUT',
      );
      await panel.getByRole('button', { name: '授予岗位职责', exact: true }).click();
      expect((await grantResponse).status()).toBe(200);
      const archiveRow = matrix.locator('tbody tr', { hasText: archiveMember.name });
      await expect(archiveRow.getByText('档案管理', { exact: true })).toBeVisible();
      await expect(
        panel
          .getByRole('list', { name: '职责岗位授权记录' })
          .locator('li[data-state="active"]', { hasText: '档案管理' }),
      ).toHaveCount(1);
      await page.screenshot({
        path: `tmp_test/fsc-opt/20261217-opt15/e2e-duty-role-${width}.png`,
        fullPage: true,
      });

      // 账套权限矩阵刷新后表单选择会重置；重新选中该生效授权再撤销。
      const refreshedArchiveOption = memberSelect.locator('option', {
        hasText: archiveMember.name,
      });
      await expect(refreshedArchiveOption).toHaveCount(1);
      await memberSelect.selectOption((await refreshedArchiveOption.getAttribute('value')) ?? '');
      await roleSelect.selectOption({ label: '档案管理' });
      await reason.fill('OPT15 本地合成双期演练：结束临时职责验证');
      const revokeResponse = page.waitForResponse(
        (response) =>
          response.url().includes('/duty-roles/') &&
          response.url().endsWith('/revoke') &&
          response.request().method() === 'POST',
      );
      await panel.getByRole('button', { name: '撤销所选岗位', exact: true }).click();
      expect((await revokeResponse).status()).toBe(200);
      await expect(
        panel
          .getByRole('list', { name: '职责岗位授权记录' })
          .locator('li[data-state="revoked"]', { hasText: '档案管理' }),
      ).toHaveCount(1);
      await expect(archiveRow.getByText('档案管理', { exact: true })).toHaveCount(0);
    } finally {
      if (!hadReviewerMember) {
        await request.delete(`/api/books/${book.id}/members/${reviewerId}`, { headers });
      }
      await request.delete(`/api/books/${book.id}/members/${archiveMember.user_id}`, {
        headers,
      });
      await request.delete(`/api/firm/members/${archiveMember.user_id}`, { headers });
    }
  });
}
