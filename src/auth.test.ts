import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { Session } from './types';

const sdk = vi.hoisted(() => ({ getSession: vi.fn(), stopAutoRefresh: vi.fn(), init: vi.fn() }));
vi.mock('@supabase/supabase-js', () => ({
  AuthClient: class {
    constructor(options: unknown) {
      sdk.init(options);
    }
    getSession = sdk.getSession;
    stopAutoRefresh = sdk.stopAutoRefresh;
  },
}));

import { AuthTokenError, configureAuth, currentAccessToken } from './auth';

const session: Session = {
  mode: 'supabase',
  token: 'previous-access-token',
  user_id: 'test-user',
  user_name: '虚构用户',
  firm_id: 'firm-a',
  firm_name: '虚构事务所',
  role: 'owner',
  scope_key: 'test-scope',
};

beforeEach(() => {
  vi.clearAllMocks();
  configureAuth({
    mode: 'supabase',
    supabase_url: 'https://auth.example.invalid',
    publishable_key: 'fictional-public-key',
  });
});

describe('access token failure classification', () => {
  it('uses the latest SDK token instead of replaying the login token', async () => {
    sdk.getSession.mockResolvedValue({
      data: { session: { access_token: 'refreshed-access-token' } },
      error: null,
    });
    await expect(currentAccessToken(session)).resolves.toBe('refreshed-access-token');
  });

  it('keeps a temporary provider failure recoverable', async () => {
    sdk.getSession.mockResolvedValue({
      data: { session: null },
      error: { name: 'AuthRetryableFetchError', status: 503 },
    });
    await expect(currentAccessToken(session)).rejects.toMatchObject({
      name: 'AuthTokenError',
      terminal: false,
    });
  });

  it('does not turn a thrown network failure into a signed-out identity', async () => {
    sdk.getSession.mockRejectedValue(new TypeError('fictional network failure'));
    await expect(currentAccessToken(session)).rejects.toMatchObject({ terminal: false });
  });

  it.each([400, 401, 403, 422])(
    'marks rejected refresh credentials (%s) terminal',
    async (status) => {
      sdk.getSession.mockResolvedValue({
        data: { session: null },
        error: { name: 'AuthApiError', status },
      });
      await expect(currentAccessToken(session)).rejects.toMatchObject({ terminal: true });
    },
  );

  it('requires a real active SDK session', async () => {
    sdk.getSession.mockResolvedValue({ data: { session: null }, error: null });
    await expect(currentAccessToken(session)).rejects.toBeInstanceOf(AuthTokenError);
    await expect(currentAccessToken(session)).rejects.toMatchObject({ terminal: true });
  });

  it('uses local sessions without contacting the SDK', async () => {
    await expect(currentAccessToken({ ...session, mode: 'local' })).resolves.toBe(session.token);
    expect(sdk.getSession).not.toHaveBeenCalled();
  });
});

it('只初始化登录客户端，保留子路径、项目隔离和内存会话设置', () => {
  const config = {
    mode: 'supabase' as const,
    supabase_url: 'https://sub.example.invalid/app/',
    publishable_key: 'fictional',
  };
  const before = sdk.stopAutoRefresh.mock.calls.length;
  configureAuth(config);
  expect(sdk.stopAutoRefresh).toHaveBeenCalledTimes(before + 1);
  expect(sdk.init).toHaveBeenLastCalledWith(
    expect.objectContaining({
      url: 'https://sub.example.invalid/app/auth/v1',
      storageKey: 'sb-sub-auth-token',
      headers: expect.objectContaining({ apikey: 'fictional', Authorization: 'Bearer fictional' }),
      autoRefreshToken: true,
      persistSession: false,
      detectSessionInUrl: false,
    }),
  );
  expect(() => configureAuth({ ...config, supabase_url: 'file:///tmp/' })).toThrow();
});
