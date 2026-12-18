import { useState } from 'react';
import './auth-screen.css';
import { Link } from 'react-router-dom';
import {
  ArrowRight,
  Building2,
  LoaderCircle,
  ShieldCheck,
  Smartphone,
  TriangleAlert,
} from 'lucide-react';
import { isStandalonePwa, openPwaInstallGuide } from './pwa-install-trigger';
import type { AuthConfig } from './types';

export function AuthScreen({
  config,
  loading,
  error,
  onLogin,
  onRetry,
  admin = false,
}: {
  config: AuthConfig | null;
  loading: boolean;
  error: string;
  onLogin: (email: string, password: string) => Promise<void>;
  onRetry: () => Promise<void>;
  admin?: boolean;
}) {
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const isSupabase = config?.mode === 'supabase';
  const capabilities = [
    {
      index: '01',
      title: '多企业统一管理',
      description: '一套平台管理多家企业、多个账套。',
    },
    {
      index: '02',
      title: '分级授权与数据隔离',
      description: '按企业、岗位、账套控制访问范围。',
    },
    {
      index: '03',
      title: '共享中心协同复核',
      description: '共享中心制单复核，子公司在线协同。',
    },
  ];
  return (
    <div className="auth-shell">
      <div className="auth-main">
        <div className="brand auth-brand">
          <span className="brand-mark">
            <span />
            <span />
            <span />
          </span>
          <span className="brand-name">
            衡账<span>集团共享财务中心</span>
          </span>
        </div>
        <div className="auth-hero">
          <p className="auth-kicker">
            <span className="auth-kicker-line" aria-hidden="true" />
            面向集团与多企业组织
          </p>
          <h1>
            <span>多家企业财务</span>
            <span className="auth-hero-accent">一个平台协同</span>
          </h1>
          <p className="auth-hero-lead">
            统一管理多家企业的账套、流程与权限，连接总部、共享中心与各级子公司。
          </p>
        </div>
      </div>
      <section className="auth-capabilities-section" aria-label="平台核心能力">
        <ul className="auth-capabilities">
          {capabilities.map((capability) => (
            <li key={capability.index}>
              <span className="auth-capability-index">{capability.index}</span>
              <div>
                <h2>{capability.title}</h2>
                <p>{capability.description}</p>
              </div>
            </li>
          ))}
        </ul>
      </section>
      <section className="auth-form-side">
        <div className="auth-card">
          <h2>{admin ? '登录管理后台' : '登录工作空间'}</h2>
          <p className="auth-intro">
            {admin
              ? '使用工作账号管理企业档案、岗位分工与审核规则。'
              : '使用岗位账号，进入您获授权的工作空间。'}
          </p>
          {error && (
            <p className="auth-error" role="alert">
              <TriangleAlert size={17} aria-hidden="true" />
              {error}
            </p>
          )}
          {isSupabase ? (
            <form
              onSubmit={(event) => {
                event.preventDefault();
                const submitted = password;
                setPassword('');
                void onLogin(email.trim(), submitted);
              }}
            >
              <div className="auth-field">
                <label className="field-label" htmlFor="login-email">
                  工作邮箱
                </label>
                <input
                  id="login-email"
                  type="email"
                  autoComplete="username"
                  autoCapitalize="none"
                  spellCheck={false}
                  value={email}
                  onChange={(event) => setEmail(event.target.value)}
                  placeholder="you@company.com"
                  disabled={loading}
                  required
                />
              </div>
              <div className="auth-field">
                <div className="auth-label-row">
                  <label className="field-label" htmlFor="login-password">
                    密码
                  </label>
                  <Link className="auth-inline-link" to="/account-recovery">
                    忘记密码
                  </Link>
                </div>
                <input
                  id="login-password"
                  type="password"
                  autoComplete="current-password"
                  value={password}
                  onChange={(event) => setPassword(event.target.value)}
                  placeholder="输入账户密码"
                  disabled={loading}
                  required
                />
              </div>
              <button
                className="button primary auth-submit"
                type="submit"
                disabled={loading || !email.trim() || !password}
                aria-label={admin ? '登录管理后台' : '登录工作空间'}
                aria-busy={loading}
              >
                {loading ? <LoaderCircle className="spinner" size={17} aria-hidden="true" /> : null}
                <span>{loading ? '正在登录…' : admin ? '登录管理后台' : '登录'}</span>
                {!loading ? <ArrowRight size={17} aria-hidden="true" /> : null}
              </button>
              <p className="auth-account-help">
                还没有账户？<span>请联系管理员。</span>
              </p>
            </form>
          ) : (
            <button
              className="button primary auth-submit"
              type="button"
              onClick={() => void onRetry()}
              disabled={loading}
            >
              {loading ? (
                <LoaderCircle className="spinner" size={17} aria-hidden="true" />
              ) : (
                <Building2 size={17} aria-hidden="true" />
              )}
              {loading ? '正在连接…' : '重新连接'}
            </button>
          )}
          <div className="auth-card-footer">
            <div className="auth-bottom-links">
              <Link className="text-button auth-link" to={admin ? '/' : '/admin'}>
                {admin ? '返回工作台登录' : '管理员入口'}
              </Link>
              {!isStandalonePwa() && (
                <button
                  type="button"
                  className="text-button auth-link"
                  onClick={openPwaInstallGuide}
                >
                  <Smartphone size={15} aria-hidden="true" />
                  添加到手机桌面
                </button>
              )}
            </div>
          </div>
        </div>
      </section>
    </div>
  );
}

export function NoAuthorization({
  name,
  loading,
  error,
  onCreate,
  onLogout,
  allowCreate = false,
}: {
  name: string;
  loading: boolean;
  error: string;
  onCreate: (name: string) => Promise<void>;
  onLogout: () => Promise<void>;
  allowCreate?: boolean;
}) {
  const [firmName, setFirmName] = useState('');
  return (
    <div className="access-empty">
      <span className="auth-symbol">
        <ShieldCheck size={30} />
      </span>
      <p className="eyebrow">工作空间访问权限</p>
      <h1>尚未获得集团共享中心或子公司授权</h1>
      <p>
        {name}，请联系集团共享财务中心管理员，将您的登录邮箱加入对应子公司或财务岗位。
        {allowCreate && (
          <>
            <br />
            如果您负责初始化集团共享财务中心，可以在这里创建集团工作空间。
          </>
        )}
      </p>
      {error && (
        <p className="auth-error" role="alert">
          {error}
        </p>
      )}
      {allowCreate && (
        <form
          onSubmit={(event) => {
            event.preventDefault();
            if (firmName.trim()) void onCreate(firmName.trim());
          }}
        >
          <label className="field-label" htmlFor="first-firm-name">
            集团共享中心名称
          </label>
          <input
            id="first-firm-name"
            value={firmName}
            onChange={(event) => setFirmName(event.target.value)}
            maxLength={120}
            placeholder="例如：星海集团共享财务中心"
            disabled={loading}
            required
          />
          <button className="button primary" disabled={loading || !firmName.trim()}>
            {loading ? <LoaderCircle className="spinner" size={16} /> : <Building2 size={16} />}
            创建集团共享中心
          </button>
        </form>
      )}
      <button className="text-button" disabled={loading} onClick={() => void onLogout()}>
        退出登录
      </button>
    </div>
  );
}
