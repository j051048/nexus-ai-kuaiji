"""Bank handoffs are live in both the projected and direct workspace queries."""

from ..writeoff.intake import RECEIPT_REGISTRAR


def include_bank_handoffs(actor, parts, params):
    # edit_books and review_books are derived from the current principal.
    parts.append(f"""
        SELECT 'bank_intake' AS kind, i.id AS ref, i.company_id, i.book_id,
          NULL AS event_id, NULL AS draft_id, NULL AS batch_id,
          CASE WHEN i.kind='bank_statement' THEN '银行流水待登记' ELSE '银行回单待登记' END AS title,
          i.kind AS state, 2 AS priority, NULL AS due_on, i.created_at AS updated_at,
          'action' AS bucket, '核对登记' AS action_label,
          CASE WHEN i.kind='bank_statement' THEN '复核人' ELSE '核算会计' END AS responsible,
          NULL AS amount_cents
        FROM writeoff_intakes i JOIN edit_books b ON b.id=i.book_id AND b.company_id=i.company_id
          AND b.firm_id=i.firm_id AND b.period=i.period
          JOIN periods p ON p.book_id=b.id AND p.period=b.period AND p.status='open'
          CROSS JOIN (SELECT ? AS uid) me
        WHERE i.created_by<>me.uid
          AND NOT EXISTS (SELECT 1 FROM internal_period_locks l WHERE l.book_id=b.id)
          AND NOT EXISTS (SELECT 1 FROM writeoff_bank_files f
              WHERE f.book_id=i.book_id AND f.sha256=i.sha256 AND f.kind=i.kind)
          AND (i.kind='bank_receipt' AND {RECEIPT_REGISTRAR} OR i.kind='bank_statement'
              AND EXISTS(SELECT 1 FROM review_books r WHERE r.id=b.id))
    """)
    params.append(actor.user_id)
