"""OPT01–OPT16 recovery inventory contract for funding, write-off and governance.

These rows are operational evidence after a restore: a restored environment
must not release its hold while payment sources, funding authorisations,
payment orders, write-off orders/allocations or external verification facts
differ from the source. Free-text fields, accounts and external document keys
are hashed in the inventory report so the release proof never discloses them.
"""

TABLE_FIELDS = {
    "periodic_evidence": (
        "id firm_id company_id ledger_id book_id period stream revision step actor_id asset_id "
        "digest payload_json created_at"
    ),
    "writeoff_proxy_checks": (
        "id firm_id company_id book_id receipt_id item_id document_id version attachment_id "
        "sha256 amount_cents confirmed_by granted_at reason created_at"
    ),
    "connector_imports": (
        "id firm_id company_id book_id channel template_version filename file_sha256 content_text "
        "state total_rows accepted_rows duplicate_rows rejected_rows date_from date_to created_by created_at"
    ),
    "payment_sources": (
        "id firm_id company_id book_id source_key source_type source_ref "
        "approval_status source_status settlement_status approved_amount_cents "
        "paid_amount_cents supplier_name payee_account oa_event_id oa_snapshot_id "
        "review_reason version created_by created_at updated_by updated_at"
    ),
    "book_funding_policies": ("book_id firm_id company_id mode reason updated_by updated_at"),
    "book_funding_authorizations": (
        "id firm_id company_id book_id user_id auth_role state reason "
        "granted_by granted_at revoked_by revoked_at"
    ),
    "payment_orders": (
        "id firm_id company_id book_id period payee payee_account amount_cents "
        "idempotency_key status maker_user_id approver_user_id reviewer_user_id "
        "escalated reason created_at updated_at funding_source_id"
    ),
    "payment_ledger_entries": (
        "id firm_id company_id book_id period source_type source_ref oa_snapshot_id "
        "oa_event_id oa_line_no supplier_name supplier_code payee_account "
        "amount_cents payment_date invoice_status invoice_no invoice_amount_cents "
        "budget_code budget_amount_cents account_code counter_account_code "
        "auxiliary_json status exception_reason dedupe_key duplicate_of document_id "
        "payment_order_id source_url version created_by created_at updated_by "
        "updated_at funding_source_id"
    ),
    "tax_external_verifications": (
        "id firm_id company_id book_id period target_kind return_id receipt_id "
        "receipt_type bank_line_id return_version_no return_fingerprint "
        "receipt_amount_cents amount_cents return_total_cents decision checks_json "
        "failed_json note supersedes_id verified_by verified_at"
    ),
    "month_end_evidence": (
        "id firm_id company_id book_id period kind revision step actor_id created_at "
        "digest source_b64 result_json"
    ),
    "writeoff_intakes": (
        "id firm_id company_id book_id period kind bank filename content bank_account_id "
        "account fingerprint sha256 created_by created_at date_from date_to"
    ),
    "writeoff_bank_files": (
        "id firm_id company_id book_id bank kind filename sha256 idempotency_key "
        "total_rows imported_rows duplicate_rows rejected_rows exception_count "
        "reason created_by created_at"
    ),
    "writeoff_receipts": (
        "id firm_id company_id book_id bank external_key receipt_no trade_date "
        "direction our_name our_account counterparty_name counterparty_account "
        "amount_cents purpose summary contract_no source_file_id source_row state "
        "matched_line_id matched_by matched_at created_by created_at"
    ),
    "writeoff_statement_meta": (
        "line_id firm_id company_id book_id bank our_name our_account serial_no "
        "trade_date direction amount_cents signed_cents balance_cents "
        "counterparty_name counterparty_account summary purpose contract_no "
        "receipt_ref external_key source_file_id source_row created_by created_at"
    ),
    "writeoff_orders": (
        "id firm_id company_id book_id order_no scenario counterparty_name "
        "counterparty_id contract_no source_type receipt_id bank_line_id "
        "existing_voucher_id total_cents allocated_cents unallocated_cents "
        "suggestion_status writeoff_status voucher_status match_status "
        "voucher_review_request_id voucher_id bank_link_voucher_line_id "
        "voucher_spec_json suggestion_json description reason updated_by updated_at "
        "version idempotency_key request_fingerprint created_by created_at "
        "accepted_by accepted_at confirmed_by confirmed_at reversed_by reversed_at "
        "reversal_reason reversal_id"
    ),
    "writeoff_allocations": (
        "id firm_id company_id book_id order_id item_id amount_cents "
        "remaining_before_cents remaining_after_cents subledger_allocation_id "
        "status reversal_id created_by created_at reversed_at"
    ),
    "writeoff_reversals": (
        "id firm_id company_id book_id order_id reason idempotency_key "
        "request_fingerprint reversed_allocations_json created_by created_at"
    ),
    "writeoff_exceptions": (
        "id firm_id company_id book_id kind dedup_key pool_item_id source_type "
        "source_id detail_json created_by created_at"
    ),
    "writeoff_events": (
        "id firm_id company_id book_id order_id file_id kind detail_json actor_id created_at"
    ),
    "assistant_group_policy_grants": (
        "id firm_id company_id policy_id grantor_company_id grantee_company_id "
        "granted_by granted_at expires_at revoked_by revoked_at revocation_reason"
    ),
}

HASHED_FIELDS = {
    "periodic_evidence": ("stream", "payload_json"),
    "writeoff_proxy_checks": ("reason", "sha256"),
    "connector_imports": ("filename", "file_sha256", "content_text"),
    "payment_sources": (
        "source_ref",
        "supplier_name",
        "payee_account",
        "oa_event_id",
        "oa_snapshot_id",
        "review_reason",
    ),
    "book_funding_policies": ("reason",),
    "book_funding_authorizations": ("reason",),
    "payment_orders": ("payee", "payee_account", "idempotency_key", "reason"),
    "payment_ledger_entries": (
        "source_ref",
        "oa_snapshot_id",
        "oa_event_id",
        "supplier_name",
        "supplier_code",
        "payee_account",
        "invoice_no",
        "auxiliary_json",
        "exception_reason",
        "dedupe_key",
        "duplicate_of",
        "source_url",
    ),
    "tax_external_verifications": (
        "return_id",
        "receipt_id",
        "bank_line_id",
        "return_fingerprint",
        "checks_json",
        "failed_json",
        "note",
    ),
    "month_end_evidence": ("source_b64", "result_json", "digest"),
    "writeoff_intakes": ("filename", "content", "account", "fingerprint", "sha256"),
    "writeoff_bank_files": ("filename", "sha256", "idempotency_key", "reason"),
    "writeoff_receipts": (
        "external_key",
        "receipt_no",
        "our_name",
        "our_account",
        "counterparty_name",
        "counterparty_account",
        "summary",
        "purpose",
        "contract_no",
    ),
    "writeoff_statement_meta": (
        "our_name",
        "our_account",
        "serial_no",
        "counterparty_name",
        "counterparty_account",
        "summary",
        "purpose",
        "contract_no",
        "receipt_ref",
        "external_key",
    ),
    "writeoff_orders": (
        "order_no",
        "counterparty_name",
        "contract_no",
        "voucher_spec_json",
        "suggestion_json",
        "description",
        "reason",
        "idempotency_key",
        "request_fingerprint",
        "reversal_reason",
    ),
    "writeoff_reversals": (
        "reason",
        "idempotency_key",
        "request_fingerprint",
        "reversed_allocations_json",
    ),
    "writeoff_exceptions": ("dedup_key", "detail_json"),
    "writeoff_events": ("detail_json",),
    "assistant_group_policy_grants": ("revocation_reason",),
}
