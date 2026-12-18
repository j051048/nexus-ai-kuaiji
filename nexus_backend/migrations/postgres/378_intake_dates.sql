-- compatibility: incremental
ALTER TABLE accounting.writeoff_intakes ADD COLUMN date_from TEXT;
ALTER TABLE accounting.writeoff_intakes ADD COLUMN date_to TEXT;
ALTER TABLE accounting.connector_imports ADD COLUMN date_from TEXT;
ALTER TABLE accounting.connector_imports ADD COLUMN date_to TEXT;
