-- compatibility: incremental
ALTER TABLE writeoff_intakes ADD COLUMN date_from TEXT;
ALTER TABLE writeoff_intakes ADD COLUMN date_to TEXT;
ALTER TABLE connector_imports ADD COLUMN date_from TEXT;
ALTER TABLE connector_imports ADD COLUMN date_to TEXT;
