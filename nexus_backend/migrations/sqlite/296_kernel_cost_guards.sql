-- compatibility: incremental
CREATE TRIGGER kernel_cost_guard BEFORE UPDATE ON model_costs
 WHEN OLD.kernel_attempt_id IS NOT NULL AND (
 (NEW.state='released' AND OLD.sent_at IS NOT NULL) OR
 (NEW.state='estimated' AND OLD.sent_at IS NULL))
 BEGIN SELECT RAISE(ABORT,'Invalid planner settlement'); END;
CREATE TRIGGER kernel_attempt_no_change BEFORE UPDATE ON kernel_model_attempts
 BEGIN SELECT RAISE(ABORT,'Model attempt is immutable'); END;
CREATE TRIGGER kernel_attempt_no_delete BEFORE DELETE ON kernel_model_attempts
 BEGIN SELECT RAISE(ABORT,'Model attempt is immutable'); END;
