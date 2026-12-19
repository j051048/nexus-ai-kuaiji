import { useMemo } from 'react';
import { useSearchParams } from 'react-router-dom';
import {
  ArrowRight,
  BadgeCheck,
  Building2,
  Check,
  CheckCircle2,
  ChevronRight,
  CircleDot,
  Crown,
  Eye,
  FilePenLine,
  History,
  Info,
  MapPin,
  Minus,
  PencilLine,
  ShieldAlert,
  ShieldCheck,
  UserCog,
  UserRound,
  Users,
  WalletCards,
  type LucideIcon,
} from 'lucide-react';
import type { Session } from './types';
import {
  adminDutyPrinciples,
  adminDutyRoles,
  adminRoleScopes,
  adminRoleScopeMap,
  adminRoleTotal,
  type AdminMatrixMark,
  type AdminRoleIconKey,
  type AdminRoleScope,
} from './admin-roles-data';

const scopeOrder: AdminRoleScope[] = ['firm', 'company', 'book'];

const roleIcons: Record<AdminRoleIconKey, LucideIcon> = {
  crown: Crown,
  'user-cog': UserCog,
  'pencil-line': PencilLine,
  'badge-check': BadgeCheck,
  eye: Eye,
  building: Building2,
  wallet: WalletCards,
  'user-round': UserRound,
  'file-pen': FilePenLine,
};

const markMeta: Record<AdminMatrixMark, { label: string; icon: LucideIcon }> = {
  yes: { label: '默认具备', icon: Check },
  scoped: { label: '限授权范围', icon: CircleDot },
  rule: { label: '按规则授权', icon: Info },
  no: { label: '不具备', icon: Minus },
};

const markOrder: AdminMatrixMark[] = ['yes', 'scoped', 'rule', 'no'];

function readScope(value: string | null): AdminRoleScope {
  return value === 'company' || value === 'book' ? value : 'firm';
}

export default function AdminRoles({
  session,
  busy,
  onNavigate,
}: {
  session: Session;
  busy: boolean;
  onNavigate: (path: string) => void;
}) {
  const [params, setParams] = useSearchParams();
  const scope = readScope(params.get('scope'));
  const definition = adminRoleScopeMap[scope];
  const requestedRole = params.get('role') ?? '';
  const selectedRole = useMemo(
    () => definition.roles.find((role) => role.key === requestedRole) ?? definition.roles[0],
    [definition, requestedRole],
  );
  const SelectedIcon = roleIcons[selectedRole.icon];

  const chooseScope = (next: AdminRoleScope) => {
    if (next === scope) return;
    void setParams({ scope: next }, { replace: true });
  };
  const chooseRole = (key: string) => {
    if (key === selectedRole.key) return;
    void setParams({ scope, role: key }, { replace: true });
  };

  return (
    <section className="admin-roles" aria-labelledby="admin-roles-title">
      <div className="admin-heading admin-roles-heading">
        <div>
          <p className="eyebrow">组织与授权</p>
          <h1 id="admin-roles-title">角色与权限</h1>
          <p>
            按「事务所团队 → 企业成员 →
            账套分工」查看内置角色能做什么、边界在哪里，以及哪些权限必须另行授予。
          </p>
        </div>
        <div className="admin-inline-actions">
          <button
            className="button secondary"
            type="button"
            disabled={busy}
            onClick={() => onNavigate('/admin/members')}
          >
            <Users size={15} />
            管理成员
          </button>
          <button
            className="button secondary"
            type="button"
            disabled={busy}
            onClick={() => onNavigate('/admin/audit')}
          >
            <History size={15} />
            操作记录
          </button>
        </div>
      </div>

      <div className="admin-role-summary">
        <div className="admin-role-summary-copy">
          <span className="admin-role-summary-kicker">
            <ShieldCheck size={15} />
            三层授权模型
          </span>
          <h2>基础角色看范围，具体权限看授权。</h2>
          <p>
            角色由系统内置，本页是只读说明。实际生效的权限，还取决于成员被分配到哪个企业、哪本账套，以及是否另授职责岗位。
          </p>
          <span className="admin-role-summary-firm">
            <Building2 size={14} />
            当前共享中心：{session.firm_name}
          </span>
        </div>
        <dl className="admin-role-summary-stats" aria-label="权限模型摘要">
          <div>
            <dt>授权层级</dt>
            <dd>3</dd>
            <span>事务所 · 企业 · 账套</span>
          </div>
          <div>
            <dt>内置基础角色</dt>
            <dd>{adminRoleTotal}</dd>
            <span>不包含额外职责岗位</span>
          </div>
          <div>
            <dt>另行授权岗位</dt>
            <dd>{adminDutyRoles.length}</dd>
            <span>经办 · 复核 · 交付</span>
          </div>
        </dl>
      </div>

      <div
        className="admin-role-scope-tabs"
        role="tablist"
        aria-label="角色范围"
        onKeyDown={(event) => {
          const direction = event.key === 'ArrowRight' ? 1 : event.key === 'ArrowLeft' ? -1 : 0;
          if (!direction) return;
          event.preventDefault();
          const index = scopeOrder.indexOf(scope);
          const next = scopeOrder[(index + direction + scopeOrder.length) % scopeOrder.length];
          chooseScope(next);
          document.getElementById(`admin-role-scope-tab-${next}`)?.focus();
        }}
      >
        {scopeOrder.map((item, index) => {
          const itemDefinition = adminRoleScopeMap[item];
          const selected = item === scope;
          return (
            <button
              key={item}
              id={`admin-role-scope-tab-${item}`}
              type="button"
              role="tab"
              aria-selected={selected}
              aria-controls="admin-role-scope-panel"
              tabIndex={selected ? 0 : -1}
              className={`admin-role-scope-tab${selected ? ' is-active' : ''}`}
              onClick={() => chooseScope(item)}
            >
              <span className="admin-role-scope-index">0{index + 1}</span>
              <span className="admin-role-scope-text">
                <small>{itemDefinition.label}</small>
                <strong>{itemDefinition.tab}</strong>
              </span>
              <span className="admin-role-scope-count">{itemDefinition.roles.length}</span>
            </button>
          );
        })}
      </div>

      <div
        id="admin-role-scope-panel"
        role="tabpanel"
        aria-labelledby={`admin-role-scope-tab-${scope}`}
        className="admin-role-scope-panel"
      >
        <div className="admin-role-panel-intro">
          <div>
            <span className="admin-role-panel-eyebrow">{definition.eyebrow}</span>
            <h2>{definition.title}</h2>
            <p>{definition.description}</p>
          </div>
          <span className="admin-role-panel-chip">{definition.roles.length} 个内置角色</span>
        </div>

        <div className="admin-role-layout">
          <aside className="admin-card admin-role-list" aria-label={`${definition.label}角色列表`}>
            <div className="admin-role-list-head">
              <h3>选择角色</h3>
              <span>点击查看权限详情</span>
            </div>
            <div className="admin-role-list-items">
              {definition.roles.map((role, index) => {
                const Icon = roleIcons[role.icon];
                const selected = role.key === selectedRole.key;
                return (
                  <button
                    key={role.key}
                    type="button"
                    className={`admin-role-list-item${selected ? ' is-active' : ''}`}
                    aria-label={`查看${role.name}角色`}
                    aria-pressed={selected}
                    onClick={() => chooseRole(role.key)}
                  >
                    <span className={`admin-role-icon tone-${role.tone}`}>
                      <Icon size={18} />
                    </span>
                    <span className="admin-role-list-copy">
                      <span className="admin-role-list-name">
                        {role.name}
                        <small>0{index + 1}</small>
                      </span>
                      <span className="admin-role-list-tagline">{role.tagline}</span>
                    </span>
                    <ChevronRight size={15} aria-hidden="true" />
                  </button>
                );
              })}
            </div>
            <p className="admin-role-list-note">
              <Info size={14} />
              角色的调整通过成员管理完成，不会在本页直接修改授权。
            </p>
          </aside>

          <article
            className="admin-card admin-role-detail"
            aria-label={`${selectedRole.name}角色详情`}
            aria-live="polite"
          >
            <header className="admin-role-detail-head">
              <span className={`admin-role-detail-icon tone-${selectedRole.tone}`}>
                <SelectedIcon size={24} />
              </span>
              <div>
                <span className="admin-role-detail-kicker">{definition.label} · 内置角色</span>
                <h3>{selectedRole.name}</h3>
                <p>{selectedRole.tagline}</p>
              </div>
            </header>

            <div className="admin-role-scope-note">
              <MapPin size={16} />
              <p>
                <strong>作用范围</strong>
                {selectedRole.scopeNote}
              </p>
            </div>

            <div className="admin-role-detail-columns">
              <section>
                <h4>
                  <CheckCircle2 size={16} />
                  可以做什么
                </h4>
                <ul>
                  {selectedRole.abilities.map((item) => (
                    <li key={item}>{item}</li>
                  ))}
                </ul>
              </section>
              <section>
                <h4>
                  <ShieldAlert size={16} />
                  边界与限制
                </h4>
                <ul>
                  {selectedRole.boundaries.map((item) => (
                    <li key={item}>{item}</li>
                  ))}
                </ul>
              </section>
            </div>

            <footer className="admin-role-detail-foot">
              <span>典型成员</span>
              <strong>{selectedRole.typical}</strong>
            </footer>
          </article>
        </div>

        <section
          className="admin-card admin-role-matrix-card"
          aria-labelledby="admin-role-matrix-title"
        >
          <header className="admin-card-head admin-role-card-head">
            <div>
              <h2 id="admin-role-matrix-title">角色能力对比</h2>
              <p>{definition.label}内的基础角色默认口径</p>
            </div>
            <div className="admin-role-legend" aria-label="矩阵图例">
              {markOrder.map((mark) => {
                const item = markMeta[mark];
                const Icon = item.icon;
                return (
                  <span key={mark} className={`admin-role-legend-item mark-${mark}`}>
                    <Icon size={13} />
                    {item.label}
                  </span>
                );
              })}
            </div>
          </header>
          <div className="admin-role-matrix-scroll">
            <table className="admin-role-matrix">
              <thead>
                <tr>
                  <th scope="col">能力 / 边界</th>
                  {definition.roles.map((role) => (
                    <th
                      key={role.key}
                      scope="col"
                      className={role.key === selectedRole.key ? 'is-selected' : ''}
                    >
                      {role.name}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {definition.capabilities.map((capability) => (
                  <tr key={capability.label}>
                    <th scope="row">
                      <strong>{capability.label}</strong>
                      <small>{capability.hint}</small>
                    </th>
                    {definition.roles.map((role) => {
                      const mark = capability.marks[role.key] ?? 'no';
                      const item = markMeta[mark];
                      const Icon = item.icon;
                      return (
                        <td
                          key={role.key}
                          className={role.key === selectedRole.key ? 'is-selected' : ''}
                        >
                          <span className={`admin-role-mark mark-${mark}`}>
                            <Icon size={15} />
                            {item.label}
                          </span>
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="admin-role-matrix-note">
            <Info size={14} />
            {definition.matrixNote}
          </p>
        </section>

        <div className="admin-role-extra-grid">
          <section
            className="admin-card admin-role-duties"
            aria-labelledby="admin-role-duties-title"
          >
            <header className="admin-card-head admin-role-card-head">
              <div>
                <h2 id="admin-role-duties-title">另行授权的职责岗位</h2>
                <p>叠加在基础角色之上，按账套通过“账套分工”或独立授权配置。</p>
              </div>
              <span className="admin-role-panel-chip">{adminDutyRoles.length} 类</span>
            </header>
            <div className="admin-role-duty-grid">
              {adminDutyRoles.map((duty) => (
                <div key={duty.key} className="admin-role-duty-item">
                  <div className="admin-role-duty-head">
                    <span className={`admin-role-duty-dot tone-${duty.tone}`} aria-hidden="true" />
                    <strong>{duty.name}</strong>
                    <small>{duty.group}</small>
                  </div>
                  <p>{duty.description}</p>
                  <span className="admin-role-duty-guard">
                    <ShieldAlert size={13} />
                    {duty.guard}
                  </span>
                </div>
              ))}
            </div>
          </section>

          <section
            className="admin-card admin-role-principles"
            aria-labelledby="admin-role-principles-title"
          >
            <header className="admin-card-head admin-role-card-head">
              <div>
                <h2 id="admin-role-principles-title">职责分离四道红线</h2>
                <p>角色可以叠加，但以下边界由服务端强制校验。</p>
              </div>
            </header>
            <ol className="admin-role-principle-list">
              {adminDutyPrinciples.map((principle, index) => (
                <li key={principle.title}>
                  <span className="admin-role-principle-index">0{index + 1}</span>
                  <div>
                    <h3>{principle.title}</h3>
                    <p>{principle.text}</p>
                  </div>
                </li>
              ))}
            </ol>
          </section>
        </div>

        <div className="admin-role-footnote">
          <ShieldCheck size={17} />
          <p>
            以上为内置角色的基准口径，不替代服务端校验。最终权限按成员所属事务所、企业、被分配账套、职责岗位与规则开关实时计算。
          </p>
          <button
            type="button"
            className="admin-link-button"
            disabled={busy}
            onClick={() => onNavigate('/admin/members')}
          >
            去分配成员
            <ArrowRight size={14} />
          </button>
        </div>
      </div>
    </section>
  );
}
