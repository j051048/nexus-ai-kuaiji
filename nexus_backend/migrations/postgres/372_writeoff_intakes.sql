-- compatibility: incremental
-- Immutable cashier handoff. Registration is derived from the original bank file.
CREATE TABLE IF NOT EXISTS accounting.writeoff_intakes (
 id TEXT PRIMARY KEY,
 firm_id TEXT NOT NULL REFERENCES accounting.firms(id),
 company_id TEXT NOT NULL REFERENCES accounting.companies(id),
 book_id TEXT NOT NULL REFERENCES accounting.books(id),
 period TEXT NOT NULL,
 kind TEXT NOT NULL CHECK (kind IN ('bank_statement','bank_receipt')),
 bank TEXT NOT NULL CHECK (bank IN ('chengdu_bank','icbc')),
 filename TEXT NOT NULL,
 content TEXT NOT NULL,
 bank_account_id TEXT REFERENCES accounting.bank_accounts(id),
 account TEXT NOT NULL,
 fingerprint TEXT NOT NULL,
 sha256 TEXT NOT NULL,
 created_by TEXT NOT NULL REFERENCES accounting.users(id),
 created_at TEXT NOT NULL,
 UNIQUE(book_id,kind,sha256)
);

ALTER TABLE accounting.writeoff_intakes ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounting.writeoff_intakes FORCE ROW LEVEL SECURITY;
REVOKE ALL ON accounting.writeoff_intakes FROM PUBLIC, accounting_worker, accounting_system, accounting_projection, accounting_app;
GRANT SELECT, INSERT ON accounting.writeoff_intakes TO accounting_app;
DROP POLICY IF EXISTS intake_read ON accounting.writeoff_intakes;
CREATE POLICY intake_read ON accounting.writeoff_intakes FOR SELECT TO accounting_app
 USING (firm_id=accounting.actor_firm() AND (accounting.book_allowed(book_id,true) OR (
      accounting.book_allowed(book_id)
      AND accounting.firm_role(firm_id) IN ('operator','reviewer')
      AND EXISTS (SELECT 1 FROM accounting.book_duty_roles d
          WHERE d.book_id=writeoff_intakes.book_id AND d.firm_id=writeoff_intakes.firm_id
          AND d.user_id=accounting.actor_user() AND d.state='active'
          AND d.role IN ('funds_operator','accounting_operator')))));
DROP POLICY IF EXISTS intake_insert ON accounting.writeoff_intakes;
CREATE POLICY intake_insert ON accounting.writeoff_intakes FOR INSERT TO accounting_app
 WITH CHECK (firm_id=accounting.actor_firm() AND (accounting.book_allowed(book_id,true) OR (
      accounting.book_allowed(book_id)
      AND accounting.firm_role(firm_id) IN ('operator','reviewer')
      AND EXISTS (SELECT 1 FROM accounting.book_duty_roles d
          WHERE d.book_id=writeoff_intakes.book_id AND d.firm_id=writeoff_intakes.firm_id
          AND d.user_id=accounting.actor_user() AND d.state='active'
          AND d.role IN ('funds_operator','accounting_operator'))))
    AND created_by=accounting.actor_user()
    AND EXISTS (SELECT 1 FROM accounting.books b WHERE b.id=writeoff_intakes.book_id
      AND b.company_id=writeoff_intakes.company_id AND b.firm_id=writeoff_intakes.firm_id
      AND b.period=writeoff_intakes.period)
    AND (bank_account_id IS NULL OR EXISTS (SELECT 1 FROM accounting.bank_accounts a
      WHERE a.id=writeoff_intakes.bank_account_id AND a.book_id=writeoff_intakes.book_id AND a.active)));
DROP TRIGGER IF EXISTS intake_scope ON accounting.writeoff_intakes;
CREATE TRIGGER intake_scope BEFORE INSERT OR UPDATE OR DELETE ON accounting.writeoff_intakes
 FOR EACH ROW EXECUTE FUNCTION accounting.company_write_table_guard();
