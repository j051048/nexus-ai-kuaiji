import { config } from './playwright.config';
const [api, web] = config.webServer as { command: string; env: Record<string, string> }[];
export default {
  ...config,
  timeout: 75000,
  testMatch: [
    '**/fsc-roles.pw.ts',
    '**/t24-desks.pw.ts',
    '**/t19-finance-shell.spec.ts',
    '**/fsc-flow.pw.ts',
    '**/fsc-settle.pw.ts',
    '**/fsc-intake-counts.pw.ts',
    '**/fsc-fleet.pw.ts',
    '**/fsc-month.pw.ts',
    '**/fsc-operations.pw.ts',
  ],
  webServer: [
    {
      ...api,
      env: { ...api.env, FSC_DESK_E2E: '1' },
      command: api.command.replace(
        'app.main:app --app-dir nexus_backend',
        'desk_local:app --app-dir e2e',
      ),
    },
    web,
  ],
};
