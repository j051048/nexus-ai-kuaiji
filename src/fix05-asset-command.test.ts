import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import { financeItems } from './finance-items';
import type { NavigationCapabilities } from './workspace-navigation';

const supervisorCaps: NavigationCapabilities = {
  accounting: true,
  monthly: true,
  review: true,
  operations: true,
  quality: true,
  processing: true,
  business: true,
  admin: true,
  access: true,
};

describe('FIX05 反例 F 与反例 G 行为契约', () => {
  it('反例 F：PeriodRegister 收起详情时不得卸载编辑器导致草稿丢失，切换动作遇未保存输入须提示确认', () => {
    const source = readFileSync(new URL('./PeriodRegister.tsx', import.meta.url), 'utf8');
    // 不得用 {open && (<Editor ... />)} 在收起时直接卸载编辑器
    expect(source).not.toMatch(/\{open\s*&&\s*\(\s*<Editor/);
    // 切换动作前必须检查 dirty 并给出确认提示
    expect(source).toContain('confirm(');
  });

  it('反例 G：FinanceRail 展示去重 hideNames 不得吞掉 Ctrl+K 命令路由中的凭证审核', async () => {
    const mod = await import('./FinanceRail');
    const resolve = (
      mod as unknown as {
        resolveFinanceRequest?: (
          caps: NavigationCapabilities,
          slot: string,
        ) => { name: string; view: string } | undefined;
      }
    ).resolveFinanceRequest;
    expect(typeof resolve).toBe('function');
    const reviewItem = financeItems(supervisorCaps).find((item) => item.name === '凭证审核');
    const slot = reviewItem?.slot;
    expect(slot).toBeTruthy();
    if (!slot) throw new Error('缺少凭证审核命令槽位');
    // 即使财务主管侧栏 hideNames 隐藏了“凭证审核”，命令路由仍必须解析出凭证审核目标
    const target = resolve?.(supervisorCaps, slot);
    expect(target?.name).toBe('凭证审核');
    expect(target?.view).toBe('review');
  });
});
