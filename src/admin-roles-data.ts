export type AdminRoleScope = 'firm' | 'company' | 'book';

export type AdminRoleTone = 'blue' | 'teal' | 'amber' | 'violet' | 'slate' | 'rose';

export type AdminRoleIconKey =
  | 'crown'
  | 'user-cog'
  | 'pencil-line'
  | 'badge-check'
  | 'eye'
  | 'building'
  | 'wallet'
  | 'user-round'
  | 'file-pen';

export type AdminMatrixMark = 'yes' | 'scoped' | 'rule' | 'no';

export interface AdminRoleDefinition {
  key: string;
  name: string;
  tagline: string;
  /** 这个角色能触达的组织范围 */
  scopeNote: string;
  /** 基础角色可以做什么 */
  abilities: string[];
  /** 角色本身不隐含什么、哪些边界需要额外授权 */
  boundaries: string[];
  typical: string;
  icon: AdminRoleIconKey;
  tone: AdminRoleTone;
}

export interface AdminRoleCapabilityRow {
  label: string;
  hint: string;
  marks: Record<string, AdminMatrixMark>;
}

export interface AdminRoleScopeDefinition {
  id: AdminRoleScope;
  tab: string;
  label: string;
  eyebrow: string;
  title: string;
  description: string;
  roles: AdminRoleDefinition[];
  capabilities: AdminRoleCapabilityRow[];
  matrixNote: string;
}

export interface AdminDutyDefinition {
  key: string;
  name: string;
  group: string;
  description: string;
  guard: string;
  tone: AdminRoleTone;
}

export interface AdminDutyPrinciple {
  title: string;
  text: string;
}

/**
 * 角色口径与 AdminMembers 账号开通页的「登录后的权限预览」及
 * 服务端 access.py / duty_roles.py 保持一致。这是内置角色的只读说明，
 * 不是一套可编辑的自定义角色配置。
 */
export const adminRoleScopes: AdminRoleScopeDefinition[] = [
  {
    id: 'firm',
    tab: '事务所团队',
    label: '事务所 / 共享中心',
    eyebrow: '第一层 · 事务所团队',
    title: '事务所内部角色',
    description:
      '决定成员属于本所哪一类协作者：能否进入管理后台、维护成员，以及具备哪类账套业务资格。全部角色都只作用于当前事务所。',
    matrixNote:
      '管理身份不自动等于账套复核或导出权；开启“管理复核分离”后，管理员需另行取得对应授权。',
    roles: [
      {
        key: 'owner',
        name: '负责人',
        tagline: '共享中心的第一责任人，统筹组织、人员与风险。',
        scopeNote: '覆盖本事务所名下全部企业、成员与账套，不跨事务所。',
        abilities: [
          '进入管理后台，管理本所企业档案、服务状态与成员授权',
          '维护事务所成员及其角色，统筹企业与账套的权限分配',
          '查看操作记录，调整影响全员的管理与规则配置',
        ],
        boundaries: [
          '负责人账号不能被普通入口撤销或改派，避免共享中心失管',
          '不因管理身份自动获得资金支付、付款审批等独立业务授权',
          '开启管理复核分离后，不能以管理员身份直接承担复核',
        ],
        typical: '事务所发起人 / 共享中心总负责人',
        icon: 'crown',
        tone: 'blue',
      },
      {
        key: 'admin',
        name: '管理员',
        tagline: '受负责人委托，负责共享中心的日常运营与授权。',
        scopeNote: '覆盖本事务所名下全部企业、成员与账套，不跨事务所。',
        abilities: [
          '进入管理后台，维护本所企业档案、成员与账套授权',
          '查看行业档案和核算规则，查看并跟进操作记录',
          '统筹交付分工，在规则允许范围内处理日常管理事项',
        ],
        boundaries: [
          '不能通过普通入口变更负责人或变更、撤销自己的成员身份',
          '管理复核分离开启时，不自动获得复核职责与出档权限',
          '付款审批、单据复核等动作仍需显式业务授权，不由管理员身份隐含',
        ],
        typical: '共享中心运营管理员 / 交付主管',
        icon: 'user-cog',
        tone: 'teal',
      },
      {
        key: 'operator',
        name: '经办会计',
        tagline: '已分配账套中的日常经办主力，对资料与草稿负责。',
        scopeNote: '仅限被分配的企业与账套，不自动触达全所数据。',
        abilities: [
          '进入共享财务工作台，处理已分配账套的经办工作',
          '整理资料、录入单据、编制凭证草稿并提交复核',
          '按账套另授职责，可承担核算、资金或税务经办岗位',
        ],
        boundaries: [
          '不自动进入管理后台，不能维护成员、授权或核算规则',
          '经办与复核不得由同一账号兼任，不能审核自己提交的内容',
          '付款审批与档案导出不由经办会计基础角色隐含',
        ],
        typical: '核算会计 / 共享中心经办会计',
        icon: 'pencil-line',
        tone: 'amber',
      },
      {
        key: 'reviewer',
        name: '复核会计',
        tagline: '已分配账套中的独立复核人，把住入账与交付质量。',
        scopeNote: '仅限被分配的企业与账套；复核资格不随基础角色扩展到全所。',
        abilities: [
          '进入共享财务工作台，处理已分配账套的凭证复核',
          '在规则允许时导出审核通过的资料或账套档案',
          '可按规则另授复核主管、独立复核人或档案管理职责',
        ],
        boundaries: [
          '不自动进入管理后台或管理其他成员',
          '开启管理复核分离后，事务所管理员不具备默认复核资格',
          '账套设置档案管理岗后，导出与出档改由该岗及管理者控制',
        ],
        typical: '复核会计 / 项目质控人员',
        icon: 'badge-check',
        tone: 'violet',
      },
      {
        key: 'viewer',
        name: '只读成员',
        tagline: '用于查阅与协作观察，不参与任何账套写入动作。',
        scopeNote: '仅查看被分配账套中的资料与办理进度。',
        abilities: [
          '进入工作空间，只读查看已授权范围内的资料与进度',
          '用于交接核对、外部审阅或临时查看等协作场景',
          '不产生写入、复核或审批动作',
        ],
        boundaries: [
          '不授予录入、编辑、复核、审批或导出能力',
          '不能进入管理后台，也不能维护成员与职责授权',
          '如需经办或复核，应由负责人调整为基础业务角色',
        ],
        typical: '只读协作者 / 临时查阅成员',
        icon: 'eye',
        tone: 'slate',
      },
    ],
    capabilities: [
      {
        label: '进入管理后台',
        hint: '查看并操作共享中心配置台',
        marks: { owner: 'yes', admin: 'yes', operator: 'no', reviewer: 'no', viewer: 'no' },
      },
      {
        label: '维护事务所成员与角色',
        hint: '邀请、调整或撤销成员授权',
        marks: { owner: 'yes', admin: 'yes', operator: 'no', reviewer: 'no', viewer: 'no' },
      },
      {
        label: '管理本所企业与账套授权',
        hint: '维护企业档案、成员分工与规则',
        marks: { owner: 'yes', admin: 'yes', operator: 'no', reviewer: 'no', viewer: 'no' },
      },
      {
        label: '查看本所企业与操作记录',
        hint: '查看企业列表、企业详情与审计记录',
        marks: { owner: 'yes', admin: 'yes', operator: 'no', reviewer: 'no', viewer: 'no' },
      },
      {
        label: '进入共享财务工作台',
        hint: '工作台内实际可见的数据仍按授权范围计算',
        marks: { owner: 'yes', admin: 'yes', operator: 'yes', reviewer: 'yes', viewer: 'yes' },
      },
      {
        label: '经办或复核已分配账套',
        hint: '受账套分工、管理复核分离与服务端规则共同约束',
        marks: { owner: 'yes', admin: 'yes', operator: 'scoped', reviewer: 'scoped', viewer: 'no' },
      },
      {
        label: '可被授予账套职责岗位',
        hint: '还需具备对应账套的读写资格，且不得违反职责分离',
        marks: { owner: 'rule', admin: 'rule', operator: 'rule', reviewer: 'rule', viewer: 'no' },
      },
    ],
  },
  {
    id: 'company',
    tab: '企业成员',
    label: '客户企业',
    eyebrow: '第二层 · 客户企业',
    title: '企业侧基础角色',
    description:
      '决定成员在所属企业内部的身份：能否管理本企业、对接财务或提交本人事项。企业身份本身不授予账套权限。',
    matrixNote: '企业管理员身份不替代账套复核授权；账套权限必须在“账套分工”中单独分配。',
    roles: [
      {
        key: 'owner',
        name: '负责人',
        tagline: '企业侧第一责任人，统筹本企业的人员、部门与资料协作。',
        scopeNote: '仅作用于所负责的单个企业，不自动触达本所其他企业或账套。',
        abilities: [
          '进入本企业管理视图，维护企业资料、人员与部门',
          '配置本企业的资料协作与审批分工，统筹业务事项',
          '具备账套分配资格，可按分工成为经办、复核或只读成员',
        ],
        boundaries: [
          '不自动获得其他企业的管理权限或事务所层面的角色',
          '不自动获得账套复核、付款审批或资金支付权限',
          '不能通过企业入口授予事务所成员企业身份或改派企业负责人',
        ],
        typical: '客户企业总经理 / 企业财务负责人',
        icon: 'building',
        tone: 'blue',
      },
      {
        key: 'admin',
        name: '管理员',
        tagline: '企业侧日常管理员，维护人员、部门与资料协作。',
        scopeNote: '仅作用于当前企业，不扩展至事务所或其他企业。',
        abilities: [
          '进入本企业管理视图，维护本企业人员、部门和资料协作',
          '配合负责人配置本企业的协作流程与日常管理事项',
          '具备账套分配资格，可按分工参与账套业务',
        ],
        boundaries: [
          '不自动获得其他企业权限，也不自动具备事务所管理资格',
          '不自动获得账套复核授权或全部账套数据',
          '不能授予企业所有者身份，也不能修改或撤销自己的企业角色',
        ],
        typical: '客户企业行政 / 财务管理员',
        icon: 'user-cog',
        tone: 'teal',
      },
      {
        key: 'finance',
        name: '企业财务',
        tagline: '企业侧的财务对接人，核验业务、处理财务待办并移交会计。',
        scopeNote: '当前企业的财务工作台；可访问的账套仍需逐本分配。',
        abilities: [
          '核验本企业业务与票据，处理财务待办并移交会计',
          '具备账套分配资格，可被分配为经办、复核或只读成员',
          '可按规则成为账套职责岗位的授予对象',
        ],
        boundaries: [
          '不是事务所复核人员，不能因此获得事务所层的复核角色',
          '账套经办、复核与导出权限必须在“账套分工”中另行分配',
          '不自动具备企业成员、部门管理或全所数据权限',
        ],
        typical: '客户企业财务经理 / 财务对接专员',
        icon: 'wallet',
        tone: 'violet',
      },
      {
        key: 'employee',
        name: '员工',
        tagline: '企业业务一线成员，在本人事项与指定流程中协作。',
        scopeNote: '默认仅处理本人事项；部门审批等职责由企业另行配置。',
        abilities: [
          '按企业提交模式填报报销、采购费用、日常收支等本人事项',
          '上传票据、补充材料并跟进本人事项的审批进度',
          '被指定为部门审批人后，可处理授权范围内的审批',
        ],
        boundaries: [
          '不进入账套，不能被分配账套角色或职责岗位',
          '不能查看其他部门或全员数据，也不自动具备管理权限',
          '企业采用集中提交时，普通员工不能直接提交业务事项',
        ],
        typical: '企业报销人 / 业务部门成员',
        icon: 'user-round',
        tone: 'slate',
      },
    ],
    capabilities: [
      {
        label: '进入本企业管理视图',
        hint: '管理当前企业的基础配置与协作',
        marks: { owner: 'yes', admin: 'yes', finance: 'no', employee: 'no' },
      },
      {
        label: '维护本企业成员与部门',
        hint: '管理企业归属、部门与成员身份',
        marks: { owner: 'yes', admin: 'yes', finance: 'no', employee: 'no' },
      },
      {
        label: '财务核验与资料移交',
        hint: '核验业务票据、处理财务待办并移交会计',
        marks: { owner: 'no', admin: 'no', finance: 'yes', employee: 'no' },
      },
      {
        label: '具备账套分配资格',
        hint: '可被分配账套角色，具体权限仍按账套分工计算',
        marks: { owner: 'yes', admin: 'yes', finance: 'yes', employee: 'no' },
      },
      {
        label: '可被授予账套职责岗位',
        hint: '还须具备对应账套资格并符合职责分离约束',
        marks: { owner: 'rule', admin: 'rule', finance: 'rule', employee: 'no' },
      },
    ],
  },
  {
    id: 'book',
    tab: '账套分工',
    label: '单本账套',
    eyebrow: '第三层 · 账套分工',
    title: '账套内的基础角色',
    description:
      '成员被分配到某本账套后获得的基础身份，决定其能经办、复核还是只读查看。一本账套对应一个会计期间（账期），但账套授权不会随月份结束自动失效。',
    matrixNote:
      '角色分工是起点：实际能否复核、导出或付款，还会叠加职责岗位、资金与凭证授权及“管理复核分离”“档案管理岗”等规则。',
    roles: [
      {
        key: 'editor',
        name: '经办员',
        tagline: '账套内的日常执行者，负责资料整理、录入与草稿准备。',
        scopeNote: '仅在当前这一本账套内生效，不自动扩展到其他账套。',
        abilities: [
          '查看本账套，整理资料、录入单据并编制凭证草稿',
          '提交复核、跟进退回补正并继续完善经办内容',
          '按规则另授职责后，可承担核算、资金或税务经办岗位',
        ],
        boundaries: [
          '默认不具独立复核、付款审批或档案导出权限',
          '不得与复核职责兼任，不得审核本人提交的内容',
          '账套成员与授权由事务所或企业管理者统一维护',
        ],
        typical: '核算会计 / 助理会计',
        icon: 'file-pen',
        tone: 'blue',
      },
      {
        key: 'reviewer',
        name: '复核会计',
        tagline: '账套内的独立审核人，对经办结果进行复核把关。',
        scopeNote: '仅在当前这一本账套内生效；复核须基于被分配的事务所复核身份。',
        abilities: [
          '查看本账套，独立复核单据、凭证与复核待办',
          '未设档案管理岗时，可按规则导出审核通过的资料或档案',
          '按规则另授复核主管、独立复核人或档案管理职责',
        ],
        boundaries: [
          '档案管理岗设立后，不再由复核基础角色默认导出或出档',
          '事务所正式复核仅可授予事务所复核人员，客户财务使用经办或只读',
          '开启管理复核分离后，事务所管理员不能授予自己或其他管理员复核资格',
        ],
        typical: '事务所复核会计 / 项目复核人',
        icon: 'badge-check',
        tone: 'violet',
      },
      {
        key: 'viewer',
        name: '只读成员',
        tagline: '只查看本账套的资料与进度，不参与编辑、复核或审批。',
        scopeNote: '仅在当前这一本账套内生效，不能查看其他未分配账套。',
        abilities: [
          '查看本账套资料、单据与办理进度',
          '用于交接核对、协作查阅或审计调阅等只读场景',
          '如需参与具体办理，应由管理者调整账套基础角色',
        ],
        boundaries: [
          '不授予整理资料、编制草稿、复核、审批或导出能力',
          '不能被授予事务所正式复核资格',
          '不会因账套归属自动获得成员管理或授权权限',
        ],
        typical: '协作查阅人员 / 交接期只读成员',
        icon: 'eye',
        tone: 'slate',
      },
    ],
    capabilities: [
      {
        label: '查看本账套资料',
        hint: '只读查看资料、单据与办理进度',
        marks: { editor: 'yes', reviewer: 'yes', viewer: 'yes' },
      },
      {
        label: '整理资料与编制草稿',
        hint: '基础分工下由经办员承担录入与草稿准备',
        marks: { editor: 'yes', reviewer: 'no', viewer: 'no' },
      },
      {
        label: '独立复核单据与凭证',
        hint: '还需具备对应事务所复核资格，且受职责分离约束',
        marks: { editor: 'no', reviewer: 'yes', viewer: 'no' },
      },
      {
        label: '导出 / 出档',
        hint: '未设档案管理岗时复核可按规则导出；设岗后归档案管理岗与管理者',
        marks: { editor: 'no', reviewer: 'rule', viewer: 'no' },
      },
      {
        label: '可被授予额外职责岗位',
        hint: '须已具备本账套基础资格，且不得与现有权限冲突',
        marks: { editor: 'rule', reviewer: 'rule', viewer: 'rule' },
      },
      {
        label: '管理账套成员与分配',
        hint: '由事务所管理者、企业负责人/管理员或获授管理权限的成员操作',
        marks: { editor: 'no', reviewer: 'no', viewer: 'no' },
      },
    ],
  },
];

export const adminDutyRoles: AdminDutyDefinition[] = [
  {
    key: 'accounting_operator',
    name: '核算经办',
    group: '经办岗',
    description: '录入、编辑、提交会计单据并编制凭证草稿，不承担复核。',
    guard: '不得由具备复核权限或复核岗位的账号担任。',
    tone: 'blue',
  },
  {
    key: 'funds_operator',
    name: '资金经办',
    group: '经办岗',
    description: '办理资金经办事项；付款动作还须按资金模式取得独立授权。',
    guard: '与出纳、复核岗、资金审批及档案岗相互分离。',
    tone: 'blue',
  },
  {
    key: 'tax_operator',
    name: '税务经办',
    group: '经办岗',
    description: '维护计提摊销、税务台账及相关单据，不承担复核。',
    guard: '不得由具备复核权限或复核岗位的账号担任。',
    tone: 'blue',
  },
  {
    key: 'review_supervisor',
    name: '复核主管',
    group: '复核岗',
    description: '负责账套内的复核组织与审核把关。',
    guard: '仅向事务所非管理复核员或企业财务授予；管理复核分离开启时，事务所管理者不可授予。',
    tone: 'violet',
  },
  {
    key: 'independent_reviewer',
    name: '独立复核人',
    group: '复核岗',
    description: '按制度承担独立复核，与经办、管理职责相分离。',
    guard: '与复核主管适用同一授予范围，并不得兼任经办或资金岗位。',
    tone: 'violet',
  },
  {
    key: 'archive_manager',
    name: '档案管理',
    group: '交付岗',
    description: '集中负责账套的导出与出档；设岗后复核不再隐含导出权。',
    guard: '仅向具备出档资格的复核员或企业财务授予，且不得兼经办、复核、资金或凭证岗位。',
    tone: 'slate',
  },
];

export const adminDutyPrinciples: AdminDutyPrinciple[] = [
  {
    title: '经办与复核分离',
    text: '核算、资金、税务经办不得与复核主管、独立复核人由同一账号兼任；已具基础复核权限的账号不得授予经办岗。',
  },
  {
    title: '管理与复核分离',
    text: '开启“管理复核分离”后，事务所管理员不能授自己或其他管理员复核资格；临时复核委托也受同一规则约束。',
  },
  {
    title: '出档归口档案管理',
    text: '账套设置档案管理岗后，导出与出档仅由该岗及管理者执行，复核权限不再默认带出导出能力。',
  },
  {
    title: '资金与凭证单独授权',
    text: '出纳、资金审批、付款制单/审批、单据凭证制单/复核是独立授权轴，不随基础角色自动获得，关键岗位不得相互兼任。',
  },
];

export const adminRoleScopeMap: Record<AdminRoleScope, AdminRoleScopeDefinition> = {
  firm: adminRoleScopes[0],
  company: adminRoleScopes[1],
  book: adminRoleScopes[2],
};

export const adminRoleCountByScope: Record<AdminRoleScope, number> = {
  firm: adminRoleScopes[0].roles.length,
  company: adminRoleScopes[1].roles.length,
  book: adminRoleScopes[2].roles.length,
};

export const adminRoleTotal = adminRoleScopes.reduce(
  (total, scope) => total + scope.roles.length,
  0,
);
