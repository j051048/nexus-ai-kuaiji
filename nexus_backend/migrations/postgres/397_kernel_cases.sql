-- compatibility: incremental
ALTER TABLE accounting.kernel_runs DROP CONSTRAINT kernel_runs_goal_check,
 ADD CONSTRAINT kernel_runs_goal_check CHECK(goal IN ('delivery_blocker','settlement','tplus_receipt','tplus_report')),
 ADD COLUMN selectors TEXT NOT NULL DEFAULT '{}';
GRANT SELECT(goal) ON accounting.kernel_runs TO accounting_worker;
