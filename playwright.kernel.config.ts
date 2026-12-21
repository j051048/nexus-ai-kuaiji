import config from './playwright.config';
import { e2ePython } from './scripts/e2e_runtime';

if (!Array.isArray(config.webServer)) throw Error('需要隔离测试服务');
const python = process.env.KERNEL_TEST_PYTHON || e2ePython();
const [api, web] = config.webServer;
export default {
  ...config,
  testMatch: [
    '**/investigation.kernel.ts',
    '**/akr-continuity.kernel.ts',
    '**/stage15-global-assistant.spec.ts',
    '**/stage9-delivery.spec.ts',
    '**/assistant-events.spec.ts',
    '**/opt11-investigation.spec.ts',
    '**/finance-navigation-scope.spec.ts',
  ],
  webServer: [
    {
      ...api,
      command: api.command
        .replace('"' + e2ePython() + '"', '"' + python + '"')
        .replace('app.main:app', 'e2e.kernel_local:app'),
    },
    web,
  ],
};
