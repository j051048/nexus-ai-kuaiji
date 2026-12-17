import { mkdirSync } from 'node:fs';
import { expect, test, type APIRequestContext, type Page } from '@playwright/test';
import { checked, formalFixture } from './formal-fixtures';
import { openAccounting, openBookSettings } from './ui-navigation';

const SHOTS = 'tmp_test/fsc-opt/20261216-opt12-memory-governance/screenshots';
mkdirSync(SHOTS, { recursive: true });

type Headers = { Authorization: string };
type Rule = {
  id: string;
  rule_key: string;
  title: string;
  status: string;
  scope_type: string;
};

async function listRules(
  request: APIRequestContext,
  companyId: string,
  headers: Headers,
): Promise<Rule[]> {
  const data = await checked(
    await request.get(`/api/assistant/rules?company_id=${companyId}`, { headers }),
    200,
  );
  return data.items as Rule[];
}

async function approve(request: APIRequestContext, ruleId: string, headers: Headers) {
  const response = await request.post(`/api/assistant/rules/${ruleId}/approve`, {
    headers,
  });
  expect(response.status(), await response.text()).toBe(200);
}

async function noOverflow(page: Page) {
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1),
  ).toBe(true);
}

async function openLearningUi(page: Page, companyName: string) {
  await page.goto('/');
  await openAccounting(page);
  await page.getByLabel('搜索企业名称').fill(companyName);
  await page.getByRole('listitem').filter({ hasText: companyName }).click();
  await openBookSettings(page);
  await page.getByRole('button', { name: '审核样例与规则', exact: true }).click();
  const panel = page.getByRole('region', { name: '受控记忆治理' });
  await expect(panel.getByRole('heading', { name: '受控记忆与企业规则治理' })).toBeVisible({
    timeout: 30_000,
  });
  return panel;
}

async function assertFiveMemories(panel: ReturnType<Page['getByRole']>) {
  await expect(panel.getByLabel('记忆治理摘要')).toBeVisible();
  for (const name of ['任务上下文', '个人偏好', '企业规则', '集团政策', '历史案例']) {
    await expect(panel.getByRole('region', { name, exact: true })).toBeVisible();
  }
  await expect(panel.getByRole('region', { name: '任务上下文', exact: true })).toContainText(
    '没有长期留存项',
  );
  await expect(panel.getByRole('region', { name: '个人偏好', exact: true })).toContainText(
    '不参与金额、结论与权限',
  );
  await expect(panel.getByRole('region', { name: '企业规则', exact: true })).toContainText(
    '规则只承载路由与提示',
  );
  await expect(panel.getByRole('region', { name: '集团政策', exact: true })).toContainText(
    '仅对已授权、未撤销、未过期且不冲突的目标企业生效',
  );
  await expect(panel.getByRole('region', { name: '历史案例', exact: true })).toContainText(
    '仅作为建议参考',
  );
}

test('桌面：记忆按企业/账套/期间治理，提议须他人批准，撤销与集团授权可追溯，冲突不自动采用', async ({
  page,
  request,
}) => {
  test.setTimeout(300_000);
  await page.setViewportSize({ width: 1366, height: 900 });
  const f = await formalFixture(request, true, 'opt12-memory');
  const tag = f.company.name;
  const companyId = f.company.id;
  const bookId = f.book.id;
  const rulesPath = `/api/assistant/rules?company_id=${companyId}`;
  void rulesPath;

  // 同一事务所第二家企业：用于验证集团政策仅显式授权后共享。
  const second = await checked(
    await request.post('/api/companies', {
      headers: f.headers,
      data: { name: `第二客户-${tag}`, tax_id: '' },
    }),
  );
  await checked(
    await request.put(`/api/companies/${second.id}/members`, {
      headers: f.headers,
      data: { email: 'reviewer@demo.example.invalid', role: 'admin', department_id: null },
    }),
    200,
  );

  const panel = await openLearningUi(page, tag);
  await assertFiveMemories(panel);
  await expect(panel.getByLabel('记忆治理摘要')).toContainText('生效企业规则');
  await page.screenshot({ path: `${SHOTS}/desktop-memory-overview.png`, fullPage: true });

  // 只读成员能看到治理范围但不能管理。
  const financeOverview = await checked(
    await request.get(
      `/api/assistant/memory/overview?company_id=${companyId}&book_id=${bookId}&period=2026-10`,
      { headers: f.finance },
    ),
    200,
  );
  expect(financeOverview.can_manage).toBe(false);

  // 提议企业规则：自批被拒，换另一名企业管理员批准后生效。
  const ruleForm = panel.getByRole('form', { name: '提议企业规则或集团政策' });
  const companyKey = `ui_company_${tag.replace(/[^a-z0-9]/g, '')}`.slice(0, 50);
  const companyTitle = `UI 到账核对提示 ${tag}`.slice(0, 60);
  await ruleForm.getByLabel('记忆标识').fill(companyKey);
  await ruleForm.getByLabel('规则标题').fill(companyTitle);
  await ruleForm.getByLabel('路由提示').fill('先核对银行回单与流水金额再处理到账');
  await ruleForm.getByLabel('标签（逗号分隔）').fill('银行,到账');
  await ruleForm.getByLabel('匹配关键词').fill('到账');
  await ruleForm.getByRole('button', { name: '提交规则提议' }).click();
  await expect(panel.getByRole('status').filter({ hasText: '企业规则提议已保存' })).toBeVisible();
  const ownCard = panel.locator('.memory-rule-card').filter({ hasText: companyTitle });
  await expect(ownCard).toContainText('待批准');
  await ownCard.getByRole('button', { name: '批准', exact: true }).click();
  await expect(
    panel.getByRole('alert').filter({ hasText: '不能批准自己提议的企业规则' }),
  ).toBeVisible();
  const ownRulesAfterFailure = await listRules(request, companyId, f.headers);
  const ownRule = ownRulesAfterFailure.find((item) => item.rule_key === companyKey);
  expect(ownRule?.status).toBe('proposed');
  await approve(request, ownRule!.id, f.reviewer);
  await panel.getByRole('button', { name: '读取最新记忆状态' }).click();
  await expect(ownCard).toContainText('已批准');
  await expect(ownCard).toContainText('已生效');
  const resolvedAfterApprove = await checked(
    await request.get(
      `/api/assistant/memory/rules/resolve?company_id=${companyId}&book_id=${bookId}&period=2026-10`,
      { headers: f.headers },
    ),
    200,
  );
  expect(resolvedAfterApprove.rules.map((rule: { rule_key: string }) => rule.rule_key)).toContain(
    companyKey,
  );
  await page.screenshot({ path: `${SHOTS}/desktop-memory-rule-approved.png`, fullPage: true });

  // 撤销后立即停止生效，原因保留。
  await ownCard.getByRole('button', { name: '撤销', exact: true }).click();
  await ownCard.getByLabel(`撤销原因 ${companyTitle}`).fill('浏览器核验撤销原因');
  await ownCard.getByRole('button', { name: '确认撤销', exact: true }).click();
  await expect(panel.getByRole('status').filter({ hasText: '已撤销停用' })).toBeVisible();
  await expect(ownCard).toContainText('撤销/失效原因：浏览器核验撤销原因');
  const resolvedAfterRetire = await checked(
    await request.get(
      `/api/assistant/memory/rules/resolve?company_id=${companyId}&book_id=${bookId}&period=2026-10`,
      { headers: f.headers },
    ),
    200,
  );
  expect(
    resolvedAfterRetire.rules.map((rule: { rule_key: string }) => rule.rule_key),
  ).not.toContain(companyKey);
  await expect(
    panel.getByRole('region', { name: '企业规则', exact: true }).locator('details.memory-excluded'),
  ).toContainText(companyTitle);

  // 提议集团政策 → 另一人批准 → 显式授权给第二家企业 → 撤销授权立即失效。
  const groupKey = `ui_group_${tag.replace(/[^a-z0-9]/g, '')}`.slice(0, 50);
  const groupTitle = `UI 集团统一到账政策 ${tag}`.slice(0, 60);
  await ruleForm.getByLabel('规则范围').selectOption('group');
  await ruleForm.getByLabel('记忆标识').fill(groupKey);
  await ruleForm.getByLabel('规则标题').fill(groupTitle);
  await ruleForm.getByLabel('路由提示').fill('集团统一核对到账口径');
  await ruleForm.getByRole('button', { name: '提交规则提议' }).click();
  await expect(panel.getByRole('status').filter({ hasText: '集团政策提议已保存' })).toBeVisible();
  const groupPolicies = await listRules(request, companyId, f.headers);
  const groupPolicy = groupPolicies.find((item) => item.rule_key === groupKey);
  expect(groupPolicy?.scope_type).toBe('group');
  await approve(request, groupPolicy!.id, f.reviewer);
  await panel.getByRole('button', { name: '读取最新记忆状态' }).click();
  const grantForm = panel.getByRole('form', { name: '授权集团政策给目标企业' });
  await expect(grantForm).toBeVisible();
  await grantForm.getByLabel('选择集团政策').selectOption(groupPolicy!.id);
  await grantForm.getByLabel('被授权企业 ID').fill(second.id);
  await grantForm.getByRole('button', { name: '授权给目标企业' }).click();
  await expect(
    panel.getByRole('status').filter({ hasText: '集团政策已授权给目标企业' }),
  ).toBeVisible();
  const grantCard = panel
    .locator('.memory-grant-card')
    .filter({ hasText: groupTitle })
    .filter({ hasText: second.id });
  await expect(grantCard).toContainText('已生效');
  // 第二家企业只获得显式授权内容；未授权前不可见。
  const secondOverview = await checked(
    await request.get(`/api/assistant/memory/overview?company_id=${second.id}&period=2026-10`, {
      headers: f.reviewer,
    }),
    200,
  );
  expect(JSON.stringify(secondOverview)).toContain(groupTitle);
  await page.screenshot({ path: `${SHOTS}/desktop-memory-group-granted.png`, fullPage: true });
  await grantCard.getByRole('button', { name: '撤销授权', exact: true }).click();
  await grantCard.getByLabel(`撤销授权原因 ${groupTitle}`).fill('浏览器核验撤销授权');
  await grantCard.getByRole('button', { name: '确认撤销授权', exact: true }).click();
  await expect(panel.getByRole('status').filter({ hasText: '集团政策授权已撤销' })).toBeVisible();
  await expect(grantCard).toContainText('撤销原因：浏览器核验撤销授权');
  await expect(grantCard).toContainText('授权已撤销');
  const secondAfterRevoke = await checked(
    await request.get(`/api/assistant/memory/overview?company_id=${second.id}&period=2026-10`, {
      headers: f.reviewer,
    }),
    200,
  );
  expect(secondAfterRevoke.categories.group_policies.inbound).toHaveLength(1);
  expect(secondAfterRevoke.categories.group_policies.inbound[0].payload).toBeNull();
  expect(secondAfterRevoke.resolution.rules).toEqual([]);

  // 冲突：第二家企业集团政策授权给第一家企业，与第一家企业同名规则冲突，全部不采用。
  const conflictKey = `ui_conflict_${tag.replace(/[^a-z0-9]/g, '')}`.slice(0, 50);
  const ownConflict = await checked(
    await request.post('/api/assistant/rules', {
      headers: f.headers,
      data: {
        company_id: companyId,
        rule_key: conflictKey,
        title: `本企业冲突口径 ${tag}`.slice(0, 60),
        payload: { note: '本企业口径' },
        scope_type: 'company',
      },
    }),
    200,
  );
  await approve(request, ownConflict.id, f.reviewer);
  const foreignPolicy = await checked(
    await request.post('/api/assistant/rules', {
      headers: f.headers,
      data: {
        company_id: second.id,
        rule_key: conflictKey,
        title: `他企集团口径 ${tag}`.slice(0, 60),
        payload: { note: '他企集团口径' },
        scope_type: 'group',
        source_type: 'group_policy',
      },
    }),
    200,
  );
  await approve(request, foreignPolicy.id, f.reviewer);
  const grantResponse = await request.post('/api/assistant/group-policies/grants', {
    headers: f.headers,
    data: { policy_id: foreignPolicy.id, grantee_company_id: companyId },
  });
  expect([200, 201], await grantResponse.text()).toContain(grantResponse.status());
  await panel.getByRole('button', { name: '读取最新记忆状态' }).click();
  const conflictBox = panel.getByRole('alert').filter({ hasText: '同名规则定义冲突' });
  await expect(conflictBox).toBeVisible();
  await expect(conflictBox).toContainText(conflictKey);
  await expect(conflictBox).toContainText('不按票数或版本自动择优');
  await expect(conflictBox).toContainText('本企业规则');
  await expect(conflictBox).toContainText('授权集团政策');
  const resolvedConflict = await checked(
    await request.get(
      `/api/assistant/memory/rules/resolve?company_id=${companyId}&book_id=${bookId}&period=2026-10`,
      { headers: f.headers },
    ),
    200,
  );
  expect(
    resolvedConflict.rules.some((item: { rule_key: string }) => item.rule_key === conflictKey),
  ).toBe(false);
  expect(
    resolvedConflict.conflicts.some((item: { rule_key: string }) => item.rule_key === conflictKey),
  ).toBe(true);
  await page.screenshot({ path: `${SHOTS}/desktop-memory-conflict.png`, fullPage: true });
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1),
  ).toBe(true);
});

test('手机：390 宽可读五类记忆并提交规则提议，无横向溢出', async ({ page, request }) => {
  test.setTimeout(300_000);
  await page.setViewportSize({ width: 390, height: 844 });
  const f = await formalFixture(request, true, 'opt12-mobile');
  const tag = f.company.name;
  await page.goto(`/workspace/learning?book=${f.book.id}&company=${f.company.id}&period=2026-10`);
  const panel = page.getByRole('region', { name: '受控记忆治理' });
  await expect(panel.getByRole('heading', { name: '受控记忆与企业规则治理' })).toBeVisible({
    timeout: 30_000,
  });
  await assertFiveMemories(panel);
  await page.screenshot({ path: `${SHOTS}/mobile-memory-overview.png`, fullPage: true });
  await noOverflow(page);
  const ruleForm = panel.getByRole('form', { name: '提议企业规则或集团政策' });
  const key = `ui_mobile_${tag.replace(/[^a-z0-9]/g, '')}`.slice(0, 50);
  const title = `手机规则提议 ${tag}`.slice(0, 60);
  await ruleForm.getByLabel('记忆标识').fill(key);
  await ruleForm.getByLabel('规则标题').fill(title);
  await ruleForm.getByLabel('路由提示').fill('手机端仅提示核对来源');
  await ruleForm.getByRole('button', { name: '提交规则提议' }).click();
  await expect(panel.getByRole('status').filter({ hasText: '企业规则提议已保存' })).toBeVisible();
  await expect(panel.locator('.memory-rule-card').filter({ hasText: title })).toContainText(
    '待批准',
  );
  await noOverflow(page);
  await page.screenshot({ path: `${SHOTS}/mobile-memory-rule-proposed.png`, fullPage: true });

  // 手机会话下仍走真实 API 批准并刷新，规则生效且保持无溢出。
  const rules = await listRules(request, f.company.id, f.headers);
  const rule = rules.find((item) => item.rule_key === key);
  expect(rule).toBeTruthy();
  await approve(request, rule!.id, f.reviewer);
  await panel.getByRole('button', { name: '读取最新记忆状态' }).click();
  const card = panel.locator('.memory-rule-card').filter({ hasText: title });
  await expect(card).toContainText('已生效');
  await noOverflow(page);
  await page.screenshot({ path: `${SHOTS}/mobile-memory-rule-approved.png`, fullPage: true });
});
