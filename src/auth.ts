import { AuthClient, type SupabaseClient } from '@supabase/supabase-js';
import type { AuthConfig, Session } from './types';

type LoginClient = Pick<SupabaseClient, 'auth'>;
let supabase: LoginClient | null = null;

export class AuthTokenError extends Error {
  constructor(
    message: string,
    public terminal: boolean,
  ) {
    super(message);
    this.name = 'AuthTokenError';
  }
}

function terminalAuthFailure(error: unknown): boolean {
  if (!error || typeof error !== 'object') return false;
  const failure = error as { name?: unknown; status?: unknown };
  return (
    failure.name === 'AuthSessionMissingError' ||
    (typeof failure.status === 'number' && [400, 401, 403, 422].includes(failure.status))
  );
}

export function configureAuth(config: AuthConfig): LoginClient | null {
  void supabase?.auth.stopAutoRefresh();
  supabase = null;
  if (config.mode === 'local') return null;
  if (!config.supabase_url || !config.publishable_key)
    throw new Error('登录服务配置不完整，请联系管理员。');
  // Only authentication runs in the browser. Preserve the SDK's project namespace
  // and gateway prefix without bundling storage, realtime or database clients.
  const url = config.supabase_url.trim();
  if (!/^https?:\/\//i.test(url)) throw new Error('登录服务地址无效，请联系管理员。');
  const base = new URL(url.endsWith('/') ? url : url + '/');
  const key = config.publishable_key;
  supabase = {
    auth: new AuthClient({
      url: new URL('auth/v1', base).href,
      headers: { apikey: key, Authorization: 'Bearer ' + key },
      storageKey: 'sb-' + base.hostname.split('.')[0] + '-auth-token',
      persistSession: false,
      autoRefreshToken: true,
      detectSessionInUrl: false,
    }),
  };
  return supabase;
}

export function getAuthClient(): LoginClient | null {
  return supabase;
}

export async function currentAccessToken(session: Session): Promise<string> {
  if (session.mode === 'local') return session.token;
  if (!supabase) throw new AuthTokenError('登录已失效，请重新登录。', true);
  try {
    const result = await supabase.auth.getSession();
    if (result.error) {
      const terminal = terminalAuthFailure(result.error);
      throw new AuthTokenError(
        terminal ? '登录已失效，请重新登录。' : '暂时无法刷新登录状态，请检查网络后重试。',
        terminal,
      );
    }
    if (!result.data.session?.access_token)
      throw new AuthTokenError('登录已失效，请重新登录。', true);
    return result.data.session.access_token;
  } catch (failure) {
    if (failure instanceof AuthTokenError) throw failure;
    const terminal = terminalAuthFailure(failure);
    throw new AuthTokenError(
      terminal ? '登录已失效，请重新登录。' : '暂时无法刷新登录状态，请检查网络后重试。',
      terminal,
    );
  }
}

export function loginError(message: string): string {
  if (/invalid login credentials/i.test(message)) return '邮箱或密码不正确。';
  if (/email not confirmed/i.test(message)) return '此邮箱尚未完成验证，请联系管理员。';
  if (/too many|rate limit/i.test(message)) return '登录尝试过于频繁，请稍后重试。';
  if (/fetch|network|timeout/i.test(message)) return '暂时无法连接登录服务，请稍后重试。';
  return '登录失败，请检查账户信息或联系管理员。';
}
