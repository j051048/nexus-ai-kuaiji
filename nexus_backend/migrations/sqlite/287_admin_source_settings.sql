-- compatibility: incremental
-- Unit-specific collection preferences. Never authorizes an import or a connection.
CREATE TABLE admin_source_settings (
    firm_id TEXT NOT NULL REFERENCES firms(id),
    company_id TEXT NOT NULL REFERENCES companies(id),
    mode TEXT NOT NULL CHECK (mode IN ('file','interface','mixed')),
    source TEXT NOT NULL CHECK (source IN ('business','bank','oa','invoice','workbook')),
    frequency TEXT NOT NULL CHECK (frequency IN ('daily','monthly')),
    position TEXT NOT NULL CHECK (position IN ('B','C','D')),
    template TEXT NOT NULL,
    version INTEGER NOT NULL CHECK (version > 0),
    updated_by TEXT NOT NULL REFERENCES users(id),
    updated_at TEXT NOT NULL,
    PRIMARY KEY(firm_id,company_id,source),
    CHECK ((source='bank' AND template IN ('bank_statement','bank_receipt'))
        OR (source='business' AND template IN ('chuguan_contract','chuguan_receivable','chuguan_receipt','chuguan_payment','chuguan_settlement'))
        OR (source='oa' AND template IN ('weaver_oa_paid','weaver_oa_approval'))
        OR (source='invoice' AND template='tax_invoice_list')
        OR (source='workbook' AND template='workbook' AND mode='file' AND frequency='monthly'))
);
