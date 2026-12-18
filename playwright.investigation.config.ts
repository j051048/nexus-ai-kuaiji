import { config } from './playwright.config';
const [api, web] = config.webServer as { command: string; env: Record<string, string> }[];
export default {
  ...config,
  timeout: 100_000,
  testMatch: ['**/investigation-live.pw.ts', '**/investigation-pending.pw.ts'],
  webServer: [
    {
      ...api,
      env: { ...api.env, E2E_LOCAL_ISOLATION: '1' },
      command: api.command.replace(
        'app.main:app --app-dir nexus_backend',
        'investigation_local:app --app-dir e2e',
      ),
    },
    web,
  ],
};
