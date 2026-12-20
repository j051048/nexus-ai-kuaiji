import { config } from './playwright.config';
const [api, web] = config.webServer as { command: string; env: Record<string, string> }[];
export default {
  ...config,
  // Run all cases in the desk files. The exact gate checks the result identities.
  grep: /.*/,
  timeout: 75000,
  testMatch: [
    '**/fsc-roles.pw.ts',
    '**/t24-desks.pw.ts',
    '**/t25-firm-comparison.spec.ts',
    '**/t19-finance-shell.spec.ts',
    '**/fsc-flow.pw.ts',
    '**/t41-access-scope.spec.ts',
    '**/t42-filing-reliability.spec.ts',
    '**/t44-sources.pw.ts',
    '**/t58-work-observations.pw.ts',
    '**/t62-draft-controls.pw.ts',
    '**/t57-onboarding.spec.ts',
    '**/opt15-five-role-pilot.spec.ts',
    '**/t32-admin-staffing.spec.ts',
    '**/fsc-settle.pw.ts',
    '**/fsc-intake-counts.pw.ts',
    '**/fsc-fleet.pw.ts',
    '**/fsc-month.pw.ts',
    '**/fsc-operations.pw.ts',
  ],
  webServer: [
    {
      ...api,
      // First boot creates the whole SQLite schema and five isolated identities.
      // Allow cold setup its own window without retrying or extending any assertion.
      timeout: 120_000,
      env: { ...api.env, FSC_DESK_E2E: '1' },
      command: api.command.replace(
        'app.main:app --app-dir nexus_backend',
        'desk_local:app --app-dir e2e',
      ),
    },
    { ...web, env: { ...web.env, E2E_DESK_SINGLE_ENTRY: '1' } },
  ],
};
