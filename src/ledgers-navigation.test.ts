import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { DocumentsWorkbench } from './DocumentsWorkbench';
import {
  ledgerAreas,
  managementSections,
  resolveLedgerSection,
  visibleLedgerAreas,
  visibleLedgerSectionIds,
} from './ledgers-navigation';
import { ledgerSections } from './ledgers-types';
import { workPerspectives } from './work-perspectives';

const session = {
  token: 'offline',
  mode: 'local',
  firm_name: '虚构所',
  user_name: '虚构管理员',
  firm_id: 'firm-a',
  user_id: 'user-a',
  role: 'owner',
  scope_key: 'offline-a',
};

describe('OPT09 会计工作台分区导航', () => {
  it('复核岗从异常池可以回到车队结算原单', () => {
    expect(resolveLedgerSection('arrears', { perspective: 'reviewer' })).toBe('arrears');
  });
  it('五个办理区覆盖全部台账分区且不重复', () => {
    expect(ledgerAreas.map((area) => area.label)).toEqual([
      '今日工作',
      '单据处理',
      '资金与对账',
      '核算与月结',
      '集团管理',
    ]);
    const ids = ledgerAreas.flatMap((area) => area.sections);
    expect([...ids].sort()).toEqual([...ledgerSections.map((section) => section.id)].sort());
    expect(new Set(ids).size).toBe(ids.length);
    expect(managementSections).toEqual(['connectors', 'payroll', 'agent-eval']);
  });

  it('每个岗位视角都能在今日工作看到业务单据，且仅显示本岗位分区', () => {
    for (const perspective of workPerspectives) {
      const areas = visibleLedgerAreas({
        perspective: perspective.id,
        canOpenOperations: true,
      });
      expect(areas[0]?.id).toBe('today');
      expect(
        visibleLedgerSectionIds({ perspective: perspective.id, canOpenOperations: true }),
      ).toContain('documents');
    }
    expect(visibleLedgerSectionIds({ perspective: 'reviewer', canOpenOperations: true })).toEqual([
      'documents',
      'exceptions',
      'arrears',
      'analytics',
      'metrics',
      'tplus',
      'tax',
      'stamp-duty',
      'connectors',
      'payroll',
      'agent-eval',
    ]);
    expect(visibleLedgerSectionIds({ perspective: 'cashier', canOpenOperations: true })).toEqual([
      'documents',
      'exceptions',
      'arrears',
      'payment',
      'automation',
      'analytics',
      'connectors',
      'payroll',
      'agent-eval',
    ]);
  });

  it('集团管理分区仅对具备运营权限的账号开放，无运营权限只显示岗位业务分区', () => {
    for (const perspective of ['cashier', 'accountant', 'tax', 'reviewer', 'archive'] as const) {
      expect(visibleLedgerSectionIds({ perspective, canOpenOperations: true })).toEqual(
        expect.arrayContaining(['connectors', 'payroll', 'agent-eval']),
      );
      expect(
        visibleLedgerAreas({ perspective, canOpenOperations: true }).some(
          (area) => area.id === 'management',
        ),
      ).toBe(true);
      expect(visibleLedgerSectionIds({ perspective, canOpenOperations: false })).not.toContain(
        'connectors',
      );
      expect(visibleLedgerSectionIds({ perspective, canOpenOperations: false })).not.toContain(
        'agent-eval',
      );
    }
    expect(
      visibleLedgerSectionIds({ perspective: 'accountant', canOpenOperations: false }),
    ).toHaveLength(11);
    expect(
      visibleLedgerSectionIds({ perspective: 'management', canOpenOperations: false }),
    ).not.toContain('payroll');
    expect(
      visibleLedgerAreas({ perspective: 'management', canOpenOperations: true }).at(-1)?.sections,
    ).toEqual(['connectors', 'payroll', 'agent-eval']);
  });

  it('不可见分区回退到业务单据，已授权分区原样保留', () => {
    expect(
      resolveLedgerSection('payroll', { perspective: 'reviewer', canOpenOperations: true }),
    ).toBe('payroll');
    expect(
      resolveLedgerSection('payroll', { perspective: 'reviewer', canOpenOperations: false }),
    ).toBe('documents');
    expect(resolveLedgerSection('tax', { perspective: 'reviewer', canOpenOperations: true })).toBe(
      'tax',
    );
    expect(
      resolveLedgerSection('connectors', { perspective: 'management', canOpenOperations: false }),
    ).toBe('documents');
  });

  it('工作台按岗位只渲染可见分区组与按钮', () => {
    const cashier = renderToStaticMarkup(
      createElement(DocumentsWorkbench, {
        session: session as never,
        onNavigate: () => {},
        canOpenOperations: true,
        workPerspective: 'cashier',
      }),
    );
    expect(cashier).toContain('aria-label="台账分区"');
    expect(cashier).toContain('aria-label="今日工作"');
    expect(cashier).toContain('aria-label="单据处理"');
    expect(cashier).toContain('aria-label="集团管理"');
    expect(cashier).toContain('工资与社保');
    expect(cashier).toContain('Agent 评测与运营');
    expect(cashier).toContain('查看审计依据与流转规则');

    const reviewer = renderToStaticMarkup(
      createElement(DocumentsWorkbench, {
        session: session as never,
        onNavigate: () => {},
        canOpenOperations: false,
        workPerspective: 'reviewer',
      }),
    );
    expect(reviewer).toContain('aria-label="核算与月结"');
    expect(reviewer).toContain('aria-label="单据处理"');
    for (const [visible, hidden] of [
      ['>欠费结算</button>', '>付款台账</button>'],
      ['value="arrears"', 'value="payment"'],
      ['>欠费结算单</span>', '>付款台账</span>'],
    ]) {
      expect(reviewer).toContain(visible);
      expect(reviewer).not.toContain(hidden);
    }
    expect(reviewer).not.toContain('aria-label="集团管理"');

    const management = renderToStaticMarkup(
      createElement(DocumentsWorkbench, {
        session: session as never,
        onNavigate: () => {},
        canOpenOperations: true,
        workPerspective: 'management',
      }),
    );
    expect(management).toContain('aria-label="集团管理"');
    expect(management).toContain('连接器');
    expect(management).toContain('工资与社保');
  });
});
