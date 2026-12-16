"""L2 automation tasks: document classification, bank matching and invoice vouchers.

Rules only classify, extract literal fields and match templates. All monetary
amounts come from structured input or explicit literal text patterns and are
handled with integer cents by deterministic code; nothing here computes tax,
balances, approvals, write-offs or postings on its own.
"""
