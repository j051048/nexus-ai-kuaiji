-- compatibility: incremental
-- OPT02 付款来源与资金授权（镜像 268_opt02_funding_sources.sql）：
-- 稳定业务来源键、来源/结算状态、在途占用与显式资金授权在数据库写路径上生效。
SET LOCAL search_path=accounting,pg_catalog;

CREATE TABLE IF NOT EXISTS accounting.payment_sources(
  id TEXT PRIMARY KEY,
  firm_id TEXT NOT NULL,
  company_id TEXT NOT NULL,
  book_id TEXT NOT NULL REFERENCES accounting.books(id),
  source_key TEXT NOT NULL,
  source_type TEXT NOT NULL CHECK(source_type IN('oa_paid_list','payment_request','manual')),
  source_ref TEXT NOT NULL DEFAULT '',
  approval_status TEXT NOT NULL CHECK(approval_status IN('approved','unapproved','unknown')),
  source_status TEXT NOT NULL CHECK(source_status IN('payable','already_paid','manual_review','closed')),
  settlement_status TEXT NOT NULL CHECK(settlement_status IN('unpaid','partial','paid','refunded','unknown')),
  approved_amount_cents BIGINT NOT NULL CHECK(approved_amount_cents >= 0),
  paid_amount_cents BIGINT NOT NULL DEFAULT 0 CHECK(paid_amount_cents >= 0),
  supplier_name TEXT NOT NULL DEFAULT '',
  payee_account TEXT NOT NULL DEFAULT '',
  oa_event_id TEXT NOT NULL DEFAULT '',
  oa_snapshot_id TEXT,
  review_reason TEXT NOT NULL DEFAULT '',
  version INTEGER NOT NULL DEFAULT 1,
  created_by TEXT NOT NULL REFERENCES accounting.users(id),
  created_at TEXT NOT NULL,
  updated_by TEXT NOT NULL REFERENCES accounting.users(id),
  updated_at TEXT NOT NULL,
  UNIQUE(book_id, source_key)
);
CREATE INDEX IF NOT EXISTS payment_sources_lookup
  ON accounting.payment_sources(book_id, supplier_name, payee_account, settlement_status);

ALTER TABLE accounting.payment_ledger_entries ADD COLUMN IF NOT EXISTS funding_source_id TEXT;
ALTER TABLE accounting.payment_orders ADD COLUMN IF NOT EXISTS funding_source_id TEXT;

CREATE TABLE IF NOT EXISTS accounting.book_funding_policies(
  book_id TEXT PRIMARY KEY REFERENCES accounting.books(id),
  firm_id TEXT NOT NULL,
  company_id TEXT NOT NULL,
  mode TEXT NOT NULL DEFAULT 'legacy' CHECK(mode IN('legacy','explicit')),
  reason TEXT NOT NULL DEFAULT '',
  updated_by TEXT NOT NULL REFERENCES accounting.users(id),
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS accounting.book_funding_authorizations(
  id TEXT PRIMARY KEY,
  firm_id TEXT NOT NULL,
  company_id TEXT NOT NULL,
  book_id TEXT NOT NULL REFERENCES accounting.books(id),
  user_id TEXT NOT NULL REFERENCES accounting.users(id),
  auth_role TEXT NOT NULL CHECK(auth_role IN('payment_maker','payment_approver')),
  state TEXT NOT NULL DEFAULT 'active' CHECK(state IN('active','revoked')),
  reason TEXT NOT NULL CHECK(length(trim(reason)) BETWEEN 3 AND 1000),
  granted_by TEXT NOT NULL REFERENCES accounting.users(id),
  granted_at TEXT NOT NULL,
  revoked_by TEXT REFERENCES accounting.users(id),
  revoked_at TEXT,
  CHECK(state='active' OR (revoked_by IS NOT NULL AND revoked_at IS NOT NULL)),
  UNIQUE(book_id, user_id, auth_role)
);
CREATE INDEX IF NOT EXISTS book_funding_authorizations_actor
  ON accounting.book_funding_authorizations(book_id, user_id, state);

ALTER TABLE accounting.payment_sources ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.payment_sources FORCE ROW LEVEL SECURITY;
ALTER TABLE accounting.book_funding_policies ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.book_funding_policies FORCE ROW LEVEL SECURITY;
ALTER TABLE accounting.book_funding_authorizations ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.book_funding_authorizations FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS payment_sources_read ON accounting.payment_sources;
CREATE POLICY payment_sources_read ON accounting.payment_sources
  FOR SELECT TO accounting_app
  USING (firm_id = accounting.actor_firm()
    AND (accounting.book_allowed(book_id) OR accounting.book_payment_member(book_id)));
DROP POLICY IF EXISTS payment_sources_insert ON accounting.payment_sources;
CREATE POLICY payment_sources_insert ON accounting.payment_sources
  FOR INSERT TO accounting_app
  WITH CHECK (firm_id = accounting.actor_firm() AND accounting.book_allowed(book_id, true)
    AND created_by = accounting.actor_user());
DROP POLICY IF EXISTS payment_sources_update ON accounting.payment_sources;
CREATE POLICY payment_sources_update ON accounting.payment_sources
  FOR UPDATE TO accounting_app
  USING (firm_id = accounting.actor_firm() AND accounting.book_allowed(book_id, true))
  WITH CHECK (firm_id = accounting.actor_firm() AND accounting.book_allowed(book_id, true));

DROP POLICY IF EXISTS book_funding_policies_read ON accounting.book_funding_policies;
CREATE POLICY book_funding_policies_read ON accounting.book_funding_policies
  FOR SELECT TO accounting_app
  USING (firm_id = accounting.actor_firm() AND accounting.book_allowed(book_id));
DROP POLICY IF EXISTS book_funding_policies_insert ON accounting.book_funding_policies;
CREATE POLICY book_funding_policies_insert ON accounting.book_funding_policies
  FOR INSERT TO accounting_app
  WITH CHECK (firm_id = accounting.actor_firm()
    AND accounting.book_allowed(book_id)
    AND (accounting.firm_manager(firm_id) OR accounting.company_manager(company_id))
    AND updated_by = accounting.actor_user());
DROP POLICY IF EXISTS book_funding_policies_update ON accounting.book_funding_policies;
CREATE POLICY book_funding_policies_update ON accounting.book_funding_policies
  FOR UPDATE TO accounting_app
  USING (firm_id = accounting.actor_firm()
    AND accounting.book_allowed(book_id)
    AND (accounting.firm_manager(firm_id) OR accounting.company_manager(company_id)))
  WITH CHECK (firm_id = accounting.actor_firm()
    AND accounting.book_allowed(book_id)
    AND (accounting.firm_manager(firm_id) OR accounting.company_manager(company_id))
    AND updated_by = accounting.actor_user());

DROP POLICY IF EXISTS book_funding_authorizations_read ON accounting.book_funding_authorizations;
CREATE POLICY book_funding_authorizations_read ON accounting.book_funding_authorizations
  FOR SELECT TO accounting_app
  USING (firm_id = accounting.actor_firm()
    AND (accounting.book_allowed(book_id) OR accounting.book_payment_member(book_id)));
DROP POLICY IF EXISTS book_funding_authorizations_insert ON accounting.book_funding_authorizations;
CREATE POLICY book_funding_authorizations_insert ON accounting.book_funding_authorizations
  FOR INSERT TO accounting_app
  WITH CHECK (firm_id = accounting.actor_firm()
    AND accounting.book_allowed(book_id)
    AND (accounting.firm_manager(firm_id) OR accounting.company_manager(company_id))
    AND granted_by = accounting.actor_user()
    AND state = 'active');
DROP POLICY IF EXISTS book_funding_authorizations_update ON accounting.book_funding_authorizations;
CREATE POLICY book_funding_authorizations_update ON accounting.book_funding_authorizations
  FOR UPDATE TO accounting_app
  USING (firm_id = accounting.actor_firm()
    AND accounting.book_allowed(book_id)
    AND (accounting.firm_manager(firm_id) OR accounting.company_manager(company_id)))
  WITH CHECK (firm_id = accounting.actor_firm()
    AND accounting.book_allowed(book_id)
    AND (accounting.firm_manager(firm_id) OR accounting.company_manager(company_id))
    AND (state = 'active' OR revoked_by = accounting.actor_user()));

REVOKE ALL ON accounting.payment_sources, accounting.book_funding_policies,
  accounting.book_funding_authorizations
  FROM PUBLIC, accounting_worker, accounting_system, accounting_projection;
GRANT SELECT, INSERT, UPDATE ON accounting.payment_sources TO accounting_app;
GRANT SELECT, INSERT, UPDATE ON accounting.book_funding_policies TO accounting_app;
GRANT SELECT, INSERT, UPDATE ON accounting.book_funding_authorizations TO accounting_app;

CREATE OR REPLACE FUNCTION accounting.funding_grants_no_delete() RETURNS trigger AS $$
BEGIN
  RAISE EXCEPTION 'funding grants are revoked, never deleted';
END;
$$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS book_funding_policies_no_delete ON accounting.book_funding_policies;
CREATE TRIGGER book_funding_policies_no_delete BEFORE DELETE ON accounting.book_funding_policies
  FOR EACH ROW EXECUTE FUNCTION accounting.funding_grants_no_delete();
DROP TRIGGER IF EXISTS book_funding_authorizations_no_delete ON accounting.book_funding_authorizations;
CREATE TRIGGER book_funding_authorizations_no_delete BEFORE DELETE ON accounting.book_funding_authorizations
  FOR EACH ROW EXECUTE FUNCTION accounting.funding_grants_no_delete();

CREATE OR REPLACE FUNCTION accounting.book_funding_authorizations_maker_ne_approver() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,accounting,pg_temp AS $$
BEGIN
  IF NEW.state = 'active' AND EXISTS (
    SELECT 1 FROM accounting.book_funding_authorizations a
    WHERE a.book_id = NEW.book_id AND a.user_id = NEW.user_id AND a.state = 'active'
      AND a.auth_role <> NEW.auth_role AND a.id <> NEW.id
  ) THEN
    RAISE EXCEPTION 'payment maker and approver must be different people';
  END IF;
  RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS book_funding_authorizations_maker_ne_approver ON accounting.book_funding_authorizations;
CREATE TRIGGER book_funding_authorizations_maker_ne_approver
 BEFORE INSERT OR UPDATE ON accounting.book_funding_authorizations
 FOR EACH ROW EXECUTE FUNCTION accounting.book_funding_authorizations_maker_ne_approver();

CREATE OR REPLACE FUNCTION accounting.payment_sources_paid_immutable() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,accounting,pg_temp AS $$
BEGIN
  IF OLD.source_status = 'already_paid'
     AND NEW.source_status NOT IN ('already_paid', 'manual_review') THEN
    RAISE EXCEPTION 'already paid funding source cannot be reopened for payment';
  END IF;
  RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS payment_sources_paid_immutable ON accounting.payment_sources;
CREATE TRIGGER payment_sources_paid_immutable
 BEFORE UPDATE ON accounting.payment_sources
 FOR EACH ROW EXECUTE FUNCTION accounting.payment_sources_paid_immutable();

-- 来源围栏：行锁串行化同源并发，重新计算在途占用后校验余额。
CREATE OR REPLACE FUNCTION accounting.payment_orders_source_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,accounting,pg_temp AS $$
DECLARE src RECORD; reserved BIGINT; unknown_exists BOOLEAN;
BEGIN
  IF NEW.funding_source_id IS NULL THEN
    RETURN NEW;
  END IF;
  IF TG_OP = 'UPDATE' THEN
    IF NEW.funding_source_id IS DISTINCT FROM OLD.funding_source_id THEN
      RAISE EXCEPTION 'payment order funding source cannot be changed';
    END IF;
    IF NEW.status IN ('succeeded', 'failed', 'bounced') THEN
      RETURN NEW;
    END IF;
  END IF;
  SELECT * INTO src FROM accounting.payment_sources
   WHERE id = NEW.funding_source_id AND book_id = NEW.book_id
     AND firm_id = NEW.firm_id AND company_id = NEW.company_id
   FOR UPDATE;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'funding source does not belong to the book';
  END IF;
  IF src.source_status <> 'payable' THEN
    RAISE EXCEPTION 'funding source is not payable';
  END IF;
  IF src.settlement_status NOT IN ('unpaid', 'partial') THEN
    RAISE EXCEPTION 'funding source is already settled';
  END IF;
  SELECT EXISTS(
    SELECT 1 FROM accounting.payment_orders o
    WHERE o.funding_source_id = NEW.funding_source_id AND o.status = 'bank_unknown'
      AND o.id <> NEW.id
  ) INTO unknown_exists;
  IF unknown_exists THEN
    RAISE EXCEPTION 'funding source has an unknown bank result';
  END IF;
  SELECT COALESCE(SUM(o.amount_cents), 0) INTO reserved
    FROM accounting.payment_orders o
   WHERE o.funding_source_id = NEW.funding_source_id AND o.id <> NEW.id
     AND o.status IN ('draft','pending_approval','approved','queued_for_bank','submitted','bank_unknown');
  IF NEW.amount_cents > src.approved_amount_cents - src.paid_amount_cents - reserved THEN
    RAISE EXCEPTION 'payment exceeds available funding source balance';
  END IF;
  RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS payment_orders_source_insert ON accounting.payment_orders;
CREATE TRIGGER payment_orders_source_insert
 BEFORE INSERT ON accounting.payment_orders
 FOR EACH ROW EXECUTE FUNCTION accounting.payment_orders_source_guard();
DROP TRIGGER IF EXISTS payment_orders_source_update ON accounting.payment_orders;
CREATE TRIGGER payment_orders_source_update
 BEFORE UPDATE ON accounting.payment_orders
 FOR EACH ROW EXECUTE FUNCTION accounting.payment_orders_source_guard();

-- 显式资金授权账套围栏。
CREATE OR REPLACE FUNCTION accounting.payment_orders_explicit_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,accounting,pg_temp AS $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM accounting.book_funding_policies p
    WHERE p.book_id = NEW.book_id AND p.mode = 'explicit'
  ) THEN
    RETURN NEW;
  END IF;
  IF TG_OP = 'INSERT' THEN
    IF NEW.funding_source_id IS NULL THEN
      RAISE EXCEPTION 'explicit funding book requires a funding source';
    END IF;
    IF NOT EXISTS (
      SELECT 1 FROM accounting.book_funding_authorizations a
      WHERE a.book_id = NEW.book_id AND a.firm_id = NEW.firm_id AND a.user_id = NEW.maker_user_id
        AND a.auth_role = 'payment_maker' AND a.state = 'active'
    ) THEN
      RAISE EXCEPTION 'payment maker lacks explicit funding authorization';
    END IF;
  END IF;
  IF NEW.status = 'approved' AND (TG_OP = 'INSERT' OR OLD.status <> 'approved') THEN
    IF NOT EXISTS (
      SELECT 1 FROM accounting.book_funding_authorizations a
      WHERE a.book_id = NEW.book_id AND a.firm_id = NEW.firm_id AND a.user_id = NEW.approver_user_id
        AND a.auth_role = 'payment_approver' AND a.state = 'active'
    ) THEN
      RAISE EXCEPTION 'payment approver lacks explicit funding authorization';
    END IF;
    IF NEW.approver_user_id = NEW.maker_user_id THEN
      RAISE EXCEPTION 'payment maker cannot approve their own order';
    END IF;
  END IF;
  RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS payment_orders_explicit_guard ON accounting.payment_orders;
CREATE TRIGGER payment_orders_explicit_guard
 BEFORE INSERT OR UPDATE ON accounting.payment_orders
 FOR EACH ROW EXECUTE FUNCTION accounting.payment_orders_explicit_guard();

REVOKE ALL ON FUNCTION accounting.funding_grants_no_delete(),
  accounting.book_funding_authorizations_maker_ne_approver(),
  accounting.payment_sources_paid_immutable(),
  accounting.payment_orders_source_guard(),
  accounting.payment_orders_explicit_guard() FROM PUBLIC;

DROP TRIGGER IF EXISTS batch2_company_write_gate ON accounting.payment_sources;
CREATE TRIGGER batch2_company_write_gate
 BEFORE INSERT OR UPDATE OR DELETE ON accounting.payment_sources
 FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();
DROP TRIGGER IF EXISTS batch2_company_write_gate ON accounting.book_funding_policies;
CREATE TRIGGER batch2_company_write_gate
 BEFORE INSERT OR UPDATE OR DELETE ON accounting.book_funding_policies
 FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();
DROP TRIGGER IF EXISTS batch2_company_write_gate ON accounting.book_funding_authorizations;
CREATE TRIGGER batch2_company_write_gate
 BEFORE INSERT OR UPDATE OR DELETE ON accounting.book_funding_authorizations
 FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();
