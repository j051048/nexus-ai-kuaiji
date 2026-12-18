-- compatibility: incremental
-- Only the insert of an unreviewed preflight changes. Preserve revision and actor checks.
DROP TRIGGER IF EXISTS p0_close_insert_guard;
CREATE TRIGGER p0_close_insert_guard BEFORE INSERT ON internal_close_runs
WHEN (NEW.book_id NOT IN(SELECT id FROM close_reviewable_books) AND NOT EXISTS(
 SELECT 1 FROM books b JOIN users u ON u.id=accounting_actor_user() AND u.active=1
 JOIN companies c ON c.id=b.company_id AND c.status='active'
 JOIN firm_clients fc ON fc.firm_id=b.firm_id AND fc.company_id=b.company_id AND fc.status='active'
 JOIN memberships m ON m.firm_id=b.firm_id AND m.user_id=u.id AND m.role='operator'
 JOIN book_access ba ON ba.book_id=b.id AND ba.firm_id=b.firm_id AND ba.user_id=u.id AND ba.role='editor'
 JOIN book_duty_roles d ON d.book_id=b.id AND d.firm_id=b.firm_id AND d.user_id=u.id
 WHERE b.id=NEW.book_id AND b.firm_id=accounting_actor_firm() AND d.role='accounting_operator' AND d.state='active'))
 OR NEW.status NOT IN('preflight_passed','preflight_failed')
 OR NEW.created_by<>accounting_actor_user() OR NEW.reviewed_by IS NOT NULL OR NEW.reviewed_at IS NOT NULL
 OR NEW.locked_by IS NOT NULL OR NEW.locked_at IS NOT NULL OR NEW.published_by IS NOT NULL OR NEW.published_at IS NOT NULL
 OR NEW.version<1 OR length(NEW.inputs_fingerprint)<>64
 OR NOT coalesce((json_valid(NEW.dependencies_json) AND json_extract(NEW.dependencies_json,'$.version')=1
 AND json_extract(NEW.dependencies_json,'$.book.id')=NEW.book_id
 AND json_extract(NEW.dependencies_json,'$.ledger.id')=(SELECT ledger_id FROM ledger_periods WHERE book_id=NEW.book_id)
 AND NOT EXISTS(SELECT 1 FROM json_each(NEW.dependencies_json) j
  WHERE j.key IN('book','ledger','template') AND json_extract(j.value,'$.revision') IS NOT
   coalesce((SELECT revision FROM close_dependency_revisions WHERE scope_kind=j.key AND scope_id=json_extract(j.value,'$.id')),0))
 AND EXISTS(SELECT 1 FROM report_runs rr JOIN books bb ON bb.id=rr.book_id
  JOIN periods pp ON pp.book_id=bb.id AND pp.period=bb.period
  JOIN report_templates tt ON tt.id=rr.template_id AND tt.version=rr.template_version
  WHERE rr.id=NEW.report_run_id AND rr.book_id=NEW.book_id AND rr.period=NEW.period
   AND bb.period=NEW.period AND pp.status='open' AND rr.status IN('reviewed','published')
   AND tt.active=1 AND json_extract(NEW.dependencies_json,'$.template.id')=rr.template_id)),0)
 OR EXISTS(SELECT 1 FROM internal_period_locks WHERE book_id=NEW.book_id AND period=NEW.period)
BEGIN SELECT RAISE(ABORT,'Current actor must create an unreviewed current preflight'); END;
