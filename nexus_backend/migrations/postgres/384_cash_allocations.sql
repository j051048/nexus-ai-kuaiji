-- compatibility: incremental
-- Line allocation decisions never change the original voucher.
CREATE TABLE IF NOT EXISTS accounting.cash_flow_allocations (
 id TEXT PRIMARY KEY,
 firm_id TEXT NOT NULL,
 company_id TEXT NOT NULL,
 book_id TEXT NOT NULL REFERENCES accounting.books(id),
 voucher_id TEXT NOT NULL REFERENCES accounting.vouchers(id),
 revision INTEGER NOT NULL CHECK(revision>0),
 stage TEXT NOT NULL CHECK(stage IN ('pending','reviewed')),
 actor_id TEXT NOT NULL REFERENCES accounting.users(id),
 source_hash TEXT NOT NULL CHECK(length(source_hash)=64),
 parts_json TEXT NOT NULL,
 reason TEXT NOT NULL,
 created_at TEXT NOT NULL,
 UNIQUE(book_id,voucher_id,revision)
);

ALTER TABLE accounting.cash_flow_allocations ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.cash_flow_allocations FORCE ROW LEVEL SECURITY;
REVOKE ALL ON accounting.cash_flow_allocations FROM PUBLIC,accounting_app,accounting_worker,accounting_projection,accounting_system;
GRANT SELECT,INSERT ON accounting.cash_flow_allocations TO accounting_app;
CREATE POLICY cash_parts_read ON accounting.cash_flow_allocations FOR SELECT TO accounting_app
 USING(firm_id=accounting.actor_firm() AND accounting.book_allowed(book_id));
CREATE POLICY cash_parts_insert ON accounting.cash_flow_allocations FOR INSERT TO accounting_app
 WITH CHECK(firm_id=accounting.actor_firm() AND actor_id=accounting.actor_user() AND (
 accounting.book_review_allowed(book_id) OR (stage='pending' AND accounting.book_allowed(book_id,true)
 AND EXISTS(SELECT 1 FROM accounting.book_duty_roles d WHERE d.book_id=cash_flow_allocations.book_id
    AND d.user_id=accounting.actor_user() AND d.role='accounting_operator' AND d.state='active'))));
CREATE OR REPLACE FUNCTION accounting.check_cash_parts() RETURNS trigger
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,accounting,pg_temp AS $$
DECLARE prev accounting.cash_flow_allocations; payload JSONB;
BEGIN
 PERFORM accounting.lock_company_write(NEW.firm_id,NEW.company_id);
 SELECT * INTO prev FROM accounting.cash_flow_allocations
   WHERE voucher_id=NEW.voucher_id AND book_id=NEW.book_id ORDER BY revision DESC LIMIT 1;
 payload:=NEW.parts_json::jsonb;
 IF NEW.firm_id IS DISTINCT FROM accounting.actor_firm() OR NEW.actor_id IS DISTINCT FROM accounting.actor_user()
 OR NEW.revision<>coalesce(prev.revision,0)+1
 OR NOT EXISTS (SELECT 1 FROM accounting.vouchers v JOIN accounting.periods p ON p.book_id=v.book_id AND p.period=v.period
   WHERE v.id=NEW.voucher_id AND v.book_id=NEW.book_id AND v.firm_id=NEW.firm_id AND v.company_id=NEW.company_id
   AND p.status='open' AND v.status='posted' AND NOT EXISTS (
     SELECT 1 FROM accounting.internal_period_locks l WHERE l.book_id=v.book_id AND l.period=v.period))
 OR (NEW.stage='reviewed' AND (prev.stage IS DISTINCT FROM 'pending' OR prev.actor_id=NEW.actor_id
    OR prev.parts_json<>NEW.parts_json OR prev.source_hash<>NEW.source_hash))
 OR jsonb_typeof(payload)<>'array' OR jsonb_array_length(payload) NOT BETWEEN 1 AND 600
 OR EXISTS (SELECT 1 FROM jsonb_array_elements(payload) x
    WHERE coalesce(x->>'category','') NOT IN('operating','investing','financing')
      OR coalesce(x->>'cents','') !~ '^[1-9][0-9]{0,15}$' OR coalesce(x->>'line','') !~ '^[1-9][0-9]{0,5}$')
 OR NOT EXISTS (SELECT 1 FROM accounting.voucher_lines l WHERE l.voucher_id=NEW.voucher_id
    AND left(l.code_snapshot,4) IN('1001','1002'))
 OR EXISTS (
    SELECT 1 FROM (SELECT line_no, debit_cents+credit_cents AS amount
                   FROM accounting.voucher_lines WHERE voucher_id=NEW.voucher_id
                   AND left(code_snapshot,4) NOT IN('1001','1002')) l
    FULL JOIN (SELECT (x->>'line')::integer AS line_no,sum((x->>'cents')::bigint) AS amount
               FROM jsonb_array_elements(payload) x GROUP BY (x->>'line')::integer) a USING(line_no)
    WHERE l.amount IS DISTINCT FROM a.amount) THEN
   RAISE EXCEPTION 'Invalid cash allocation or stale scope' USING ERRCODE='23514';
 END IF;
 RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION accounting.check_cash_parts() FROM PUBLIC,accounting_app,accounting_worker,accounting_system;
DROP TRIGGER IF EXISTS cash_parts_guard ON accounting.cash_flow_allocations;
CREATE TRIGGER cash_parts_guard BEFORE INSERT ON accounting.cash_flow_allocations FOR EACH ROW EXECUTE FUNCTION accounting.check_cash_parts();
DROP TRIGGER IF EXISTS cash_parts_scope ON accounting.cash_flow_allocations;
CREATE TRIGGER cash_parts_scope BEFORE INSERT ON accounting.cash_flow_allocations FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();
DROP TRIGGER IF EXISTS cash_parts_immutable ON accounting.cash_flow_allocations;
CREATE TRIGGER cash_parts_immutable BEFORE UPDATE OR DELETE ON accounting.cash_flow_allocations FOR EACH ROW EXECUTE FUNCTION accounting.delivery_immutable();
