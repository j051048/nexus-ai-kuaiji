-- OPT02 付款来源与资金授权：稳定业务来源键、来源/结算状态、在途占用、
-- 显式资金授权账套。已付来源不得重新开放为可付款；付款指令在数据库层校验来源与余额。
CREATE TABLE payment_sources (
  id TEXT PRIMARY KEY,
  firm_id TEXT NOT NULL,
  company_id TEXT NOT NULL,
  book_id TEXT NOT NULL REFERENCES books(id),
  source_key TEXT NOT NULL,
  source_type TEXT NOT NULL CHECK (source_type IN ('oa_paid_list', 'payment_request', 'manual')),
  source_ref TEXT NOT NULL DEFAULT '',
  approval_status TEXT NOT NULL CHECK (approval_status IN ('approved', 'unapproved', 'unknown')),
  source_status TEXT NOT NULL CHECK (source_status IN ('payable', 'already_paid', 'manual_review', 'closed')),
  settlement_status TEXT NOT NULL CHECK (settlement_status IN ('unpaid', 'partial', 'paid', 'refunded', 'unknown')),
  approved_amount_cents INTEGER NOT NULL CHECK (approved_amount_cents >= 0),
  paid_amount_cents INTEGER NOT NULL DEFAULT 0 CHECK (paid_amount_cents >= 0),
  supplier_name TEXT NOT NULL DEFAULT '',
  payee_account TEXT NOT NULL DEFAULT '',
  oa_event_id TEXT NOT NULL DEFAULT '',
  oa_snapshot_id TEXT,
  review_reason TEXT NOT NULL DEFAULT '',
  version INTEGER NOT NULL DEFAULT 1,
  created_by TEXT NOT NULL REFERENCES users(id),
  created_at TEXT NOT NULL,
  updated_by TEXT NOT NULL REFERENCES users(id),
  updated_at TEXT NOT NULL,
  UNIQUE (book_id, source_key)
);
CREATE INDEX idx_payment_sources_lookup
  ON payment_sources (book_id, supplier_name, payee_account, settlement_status);

ALTER TABLE payment_ledger_entries ADD COLUMN funding_source_id TEXT;
ALTER TABLE payment_orders ADD COLUMN funding_source_id TEXT;

CREATE TABLE book_funding_policies (
  book_id TEXT PRIMARY KEY REFERENCES books(id),
  firm_id TEXT NOT NULL,
  company_id TEXT NOT NULL,
  mode TEXT NOT NULL DEFAULT 'legacy' CHECK (mode IN ('legacy', 'explicit')),
  reason TEXT NOT NULL DEFAULT '',
  updated_by TEXT NOT NULL REFERENCES users(id),
  updated_at TEXT NOT NULL
);

CREATE TABLE book_funding_authorizations (
  id TEXT PRIMARY KEY,
  firm_id TEXT NOT NULL,
  company_id TEXT NOT NULL,
  book_id TEXT NOT NULL REFERENCES books(id),
  user_id TEXT NOT NULL REFERENCES users(id),
  auth_role TEXT NOT NULL CHECK (auth_role IN ('payment_maker', 'payment_approver')),
  state TEXT NOT NULL DEFAULT 'active' CHECK (state IN ('active', 'revoked')),
  reason TEXT NOT NULL CHECK (length(trim(reason)) BETWEEN 3 AND 1000),
  granted_by TEXT NOT NULL REFERENCES users(id),
  granted_at TEXT NOT NULL,
  revoked_by TEXT REFERENCES users(id),
  revoked_at TEXT,
  CHECK (state = 'active' OR (revoked_by IS NOT NULL AND revoked_at IS NOT NULL)),
  UNIQUE (book_id, user_id, auth_role)
);
CREATE INDEX idx_book_funding_authorizations_actor
  ON book_funding_authorizations (book_id, user_id, state);

CREATE TRIGGER book_funding_policies_no_delete
BEFORE DELETE ON book_funding_policies
BEGIN
  SELECT RAISE(ABORT, 'funding policies are never deleted');
END;

CREATE TRIGGER book_funding_authorizations_no_delete
BEFORE DELETE ON book_funding_authorizations
BEGIN
  SELECT RAISE(ABORT, 'funding grants are revoked, never deleted');
END;

CREATE TRIGGER book_funding_authorizations_maker_ne_approver
BEFORE INSERT ON book_funding_authorizations
WHEN NEW.state = 'active' AND EXISTS (
  SELECT 1 FROM book_funding_authorizations a
  WHERE a.book_id = NEW.book_id AND a.user_id = NEW.user_id
    AND a.state = 'active' AND a.auth_role <> NEW.auth_role
)
BEGIN
  SELECT RAISE(ABORT, 'payment maker and approver must be different people');
END;

CREATE TRIGGER book_funding_authorizations_maker_ne_approver_u
BEFORE UPDATE ON book_funding_authorizations
WHEN NEW.state = 'active' AND EXISTS (
  SELECT 1 FROM book_funding_authorizations a
  WHERE a.book_id = NEW.book_id AND a.user_id = NEW.user_id
    AND a.state = 'active' AND a.auth_role <> NEW.auth_role AND a.id <> NEW.id
)
BEGIN
  SELECT RAISE(ABORT, 'payment maker and approver must be different people');
END;

CREATE TRIGGER payment_sources_paid_immutable
BEFORE UPDATE ON payment_sources
WHEN OLD.source_status = 'already_paid'
  AND NEW.source_status NOT IN ('already_paid', 'manual_review')
BEGIN
  SELECT RAISE(ABORT, 'already paid funding source cannot be reopened for payment');
END;

CREATE TRIGGER payment_orders_source_insert
BEFORE INSERT ON payment_orders
WHEN NEW.funding_source_id IS NOT NULL AND (
  (SELECT source_status FROM payment_sources
    WHERE id = NEW.funding_source_id AND book_id = NEW.book_id
      AND firm_id = NEW.firm_id AND company_id = NEW.company_id) IS NOT 'payable'
  OR (SELECT settlement_status FROM payment_sources
    WHERE id = NEW.funding_source_id AND book_id = NEW.book_id
      AND firm_id = NEW.firm_id AND company_id = NEW.company_id) NOT IN ('unpaid', 'partial')
  OR EXISTS (
    SELECT 1 FROM payment_orders o
    WHERE o.funding_source_id = NEW.funding_source_id AND o.status = 'bank_unknown'
  )
  OR NEW.amount_cents > COALESCE((
    SELECT approved_amount_cents - paid_amount_cents
      - COALESCE((SELECT SUM(o.amount_cents) FROM payment_orders o
          WHERE o.funding_source_id = NEW.funding_source_id
            AND o.status IN ('draft','pending_approval','approved','queued_for_bank','submitted','bank_unknown')), 0)
      FROM payment_sources
      WHERE id = NEW.funding_source_id AND book_id = NEW.book_id
        AND firm_id = NEW.firm_id AND company_id = NEW.company_id
  ), -1)
)
BEGIN
  SELECT RAISE(ABORT, 'payment order violates funding source controls');
END;

CREATE TRIGGER payment_orders_source_update
BEFORE UPDATE ON payment_orders
WHEN NEW.funding_source_id IS NOT NULL
  AND NEW.status NOT IN ('succeeded', 'failed', 'bounced')
  AND (
    NEW.funding_source_id IS NOT OLD.funding_source_id
    OR (SELECT source_status FROM payment_sources
      WHERE id = NEW.funding_source_id AND book_id = NEW.book_id
        AND firm_id = NEW.firm_id AND company_id = NEW.company_id) IS NOT 'payable'
    OR (SELECT settlement_status FROM payment_sources
      WHERE id = NEW.funding_source_id AND book_id = NEW.book_id
        AND firm_id = NEW.firm_id AND company_id = NEW.company_id) NOT IN ('unpaid', 'partial')
    OR (NEW.status = 'approved' AND OLD.status <> 'approved' AND EXISTS (
      SELECT 1 FROM payment_orders o
      WHERE o.funding_source_id = NEW.funding_source_id AND o.status = 'bank_unknown'
        AND o.id <> NEW.id))
    OR (NEW.status <> 'approved' AND OLD.status <> 'approved' AND NEW.amount_cents > COALESCE((
      SELECT approved_amount_cents - paid_amount_cents
        - COALESCE((SELECT SUM(o.amount_cents) FROM payment_orders o
            WHERE o.funding_source_id = NEW.funding_source_id AND o.id <> NEW.id
              AND o.status IN ('draft','pending_approval','approved','queued_for_bank','submitted','bank_unknown')), 0)
        FROM payment_sources
        WHERE id = NEW.funding_source_id AND book_id = NEW.book_id
          AND firm_id = NEW.firm_id AND company_id = NEW.company_id
    ), -1))
  )
BEGIN
  SELECT RAISE(ABORT, 'payment order update violates funding source controls');
END;

CREATE TRIGGER payment_orders_explicit_source_insert
BEFORE INSERT ON payment_orders
WHEN EXISTS (
  SELECT 1 FROM book_funding_policies p WHERE p.book_id = NEW.book_id AND p.mode = 'explicit'
)
AND (
  NEW.funding_source_id IS NULL
  OR NOT EXISTS (
    SELECT 1 FROM book_funding_authorizations a
    WHERE a.book_id = NEW.book_id AND a.firm_id = NEW.firm_id
      AND a.user_id = NEW.maker_user_id AND a.auth_role = 'payment_maker' AND a.state = 'active'
  )
)
BEGIN
  SELECT RAISE(ABORT, 'explicit funding book requires an authorized maker and funding source');
END;

CREATE TRIGGER payment_orders_explicit_approve
BEFORE UPDATE OF status ON payment_orders
WHEN NEW.status = 'approved' AND OLD.status <> 'approved'
  AND EXISTS (
    SELECT 1 FROM book_funding_policies p WHERE p.book_id = NEW.book_id AND p.mode = 'explicit'
  )
  AND (
    NEW.approver_user_id IS NULL
    OR NEW.approver_user_id = NEW.maker_user_id
    OR NOT EXISTS (
      SELECT 1 FROM book_funding_authorizations a
      WHERE a.book_id = NEW.book_id AND a.firm_id = NEW.firm_id
        AND a.user_id = NEW.approver_user_id AND a.auth_role = 'payment_approver' AND a.state = 'active'
    )
  )
BEGIN
  SELECT RAISE(ABORT, 'explicit funding book requires an authorized approver');
END;
