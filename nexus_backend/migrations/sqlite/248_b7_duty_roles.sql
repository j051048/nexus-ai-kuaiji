-- compatibility: incremental
-- B7 岗位职责分离：账套级职责岗位（核算经办/资金经办/税务经办/复核主管/独立复核人/档案管理）。
-- 岗位与账套读写权限正交；撤销只改状态，不删除历史授权；角色冲突由服务层拒绝并由唯一约束兜底。

CREATE TABLE IF NOT EXISTS book_duty_roles(
  id TEXT PRIMARY KEY,
  firm_id TEXT NOT NULL REFERENCES firms(id),
  company_id TEXT NOT NULL REFERENCES companies(id),
  book_id TEXT NOT NULL REFERENCES books(id),
  user_id TEXT NOT NULL REFERENCES users(id),
  role TEXT NOT NULL CHECK(role IN(
    'accounting_operator','funds_operator','tax_operator',
    'review_supervisor','independent_reviewer','archive_manager'
  )),
  state TEXT NOT NULL DEFAULT 'active' CHECK(state IN('active','revoked')),
  reason TEXT NOT NULL CHECK(length(trim(reason)) BETWEEN 3 AND 1000),
  granted_by TEXT NOT NULL REFERENCES users(id),
  granted_at TEXT NOT NULL,
  revoked_by TEXT REFERENCES users(id),
  revoked_at TEXT,
  CHECK(state='active' OR (revoked_by IS NOT NULL AND revoked_at IS NOT NULL)),
  UNIQUE(book_id,user_id,role)
);
CREATE INDEX IF NOT EXISTS book_duty_roles_actor
  ON book_duty_roles(book_id,user_id,state);

CREATE TRIGGER IF NOT EXISTS book_duty_roles_no_delete
 BEFORE DELETE ON book_duty_roles
BEGIN SELECT RAISE(ABORT,'duty role grants are revoked, never deleted'); END;
