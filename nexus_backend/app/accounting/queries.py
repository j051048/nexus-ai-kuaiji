"""Bounded workbench reads. Summaries never load invoice text or all journal lines.

The SQL health flag is a basic accounting summary; approval/export always execute
the full deterministic and intelligence checks against current evidence.
"""

from .domain import AccountingError


def inactive_source_sql(dialect="sqlite", alias="s"):
    if alias not in {"s", "peer", "o"}:
        raise ValueError("Unknown source alias")
    if dialect == "postgres":
        return f"accounting.source_inactive({alias}.book_id,{alias}.id)"
    return f"(EXISTS(SELECT 1 FROM fact_revision_lineage rl WHERE rl.old_book_id={alias}.book_id AND rl.old_source_id={alias}.id) OR EXISTS(SELECT 1 FROM bank_source_dispositions sd WHERE sd.book_id={alias}.book_id AND sd.source_id={alias}.id))"


def page_bounds(limit, offset):
    if (
        type(limit) is not int
        or not 1 <= limit <= 100
        or type(offset) is not int
        or not 0 <= offset <= 1_000_000
    ):
        raise AccountingError("分页须为1–100条，偏移不得超过1000000")


def health_cte(scope_sql, dialect="sqlite", *, single_book=False):
    revision_blocked = (
        "accounting.revision_source_blocked(s.book_id,s.id)"
        if dialect == "postgres"
        else "EXISTS(SELECT 1 FROM fact_revisions fr WHERE fr.old_book_id=s.book_id AND fr.old_source_id=s.id AND fr.state='pending')"
    )
    auxiliary_missing = []
    for key in ("department", "employee", "counterparty", "project"):
        if dialect == "postgres":
            required = f"jsonb_exists(CAST(ac.auxiliary_requirements AS jsonb),'{key}')"
            value = f"jsonb_extract_path_text(CAST(ax.values_json AS jsonb),'{key}')"
        else:
            required = f"EXISTS(SELECT 1 FROM json_each(ac.auxiliary_requirements) r WHERE r.value='{key}')"
            value = f"json_extract(ax.values_json,'$.{key}')"
        auxiliary_missing.append(f"({required} AND trim(COALESCE({value},''))='')")
    auxiliary_missing = " OR ".join(auxiliary_missing)
    mat = "MATERIALIZED " if dialect == "postgres" else ""
    latest_evidence_sql = (
        """SELECT DISTINCT ON (e.book_id,e.source_id) e.book_id,e.source_id,e.evidence_ref
      FROM source_evidence e JOIN visible_books v ON v.id=e.book_id
      ORDER BY e.book_id,e.source_id,e.id DESC"""
        if dialect == "postgres"
        else """SELECT e.book_id,e.source_id,e.evidence_ref
      FROM source_evidence e JOIN visible_books v ON v.id=e.book_id
      WHERE e.id=(SELECT MAX(e2.id) FROM source_evidence e2 WHERE e2.book_id=e.book_id AND e2.source_id=e.source_id)"""
    )
    drafts_from = "drafts d JOIN visible_books v ON v.id=d.book_id"
    lines_from = "draft_lines l JOIN visible_books v ON v.id=l.book_id"
    scoped_drafts = ""
    if single_book and dialect == "postgres":
        # draft_lines is keyed by (draft_id, ordinal). Keep the lookup
        # parameterized by the authorized drafts, so FORCE RLS is not
        # evaluated on every firm's lines for one book. OFFSET 0 keeps PG
        # from flattening the lateral lookup back into a full table join.
        scoped_drafts = f"book_drafts AS MATERIALIZED (SELECT d.* FROM {drafts_from}),"
        drafts_from = "book_drafts d"
        lines_from = """book_drafts target CROSS JOIN LATERAL (
          SELECT l.* FROM draft_lines l
          WHERE l.draft_id=target.id AND l.book_id=target.book_id OFFSET 0
        ) l"""
    return f"""WITH visible_books AS {mat}({scope_sql}),
    {scoped_drafts}
    bank_accounts AS {mat}(
      SELECT DISTINCT ar.book_id,ar.code
      FROM account_roles ar JOIN visible_books v ON v.id=ar.book_id
      WHERE ar.role='bank'
    ), totals AS {mat}(
      SELECT l.draft_id,l.book_id,COUNT(*) AS line_count,SUM(l.debit_cents) AS debit,
        SUM(l.credit_cents) AS credit,
        SUM(CASE WHEN ba.code IS NOT NULL THEN l.debit_cents ELSE 0 END) AS bank_debit,
        SUM(CASE WHEN ba.code IS NOT NULL THEN l.credit_cents ELSE 0 END) AS bank_credit,
        SUM(CASE WHEN ac.active=1 AND (l.debit_cents>0 AND l.credit_cents=0 OR l.credit_cents>0 AND l.debit_cents=0) THEN 0 ELSE 1 END) AS invalid_lines
        ,SUM(CASE WHEN ac.auxiliary_requirements='[]' THEN 0 WHEN {auxiliary_missing} THEN 1 ELSE 0 END) AS missing_auxiliaries
      FROM {lines_from}
      LEFT JOIN bank_accounts ba ON ba.book_id=l.book_id AND ba.code=l.account_code
      LEFT JOIN accounts ac ON ac.book_id=l.book_id AND ac.code=l.account_code
      LEFT JOIN draft_line_auxiliaries ax ON ax.draft_id=l.draft_id AND ax.book_id=l.book_id AND ax.ordinal=l.ordinal
      GROUP BY l.draft_id,l.book_id
    ), latest_evidence AS {mat}(
      {latest_evidence_sql}
    ), inactive_sources AS {mat}(
      SELECT rl.old_book_id AS book_id,rl.old_source_id AS source_id
      FROM fact_revision_lineage rl JOIN visible_books v ON v.id=rl.old_book_id
      UNION
      SELECT sd.book_id,sd.source_id
      FROM bank_source_dispositions sd JOIN visible_books v ON v.id=sd.book_id
    ), linked_bank_sources AS {mat}(
      SELECT DISTINCT bl.book_id,bl.bank_source_id
      FROM ai_bank_links bl JOIN visible_books v ON v.id=bl.book_id
    ), known_bank_books AS {mat}(
      SELECT DISTINCT kb.book_id
      FROM bank_import_keys kb JOIN visible_books v ON v.id=kb.book_id
    ), open_case_tasks AS {mat}(
      SELECT ct.book_id,ct.source_id,ct.draft_id,ct.event_id
      FROM case_tasks ct
      WHERE ct.state<>'closed'
    ), health AS {mat}(
      SELECT d.*,s.date AS source_date,s.amount_cents,s.direction,s.counterparty,
        CASE WHEN ins.source_id IS NOT NULL THEN 1 ELSE 0 END AS source_inactive,
        s.source_kind,s.description AS source_description,s.external_id,
        COALESCE(le.evidence_ref,s.evidence_ref) AS evidence_ref,
        CASE WHEN d.status<>'draft' THEN 0
          WHEN trim(COALESCE(le.evidence_ref,s.evidence_ref))=''
          OR COALESCE(t.line_count,0)<2 OR COALESCE(t.debit,0)<>s.amount_cents
          OR COALESCE(t.credit,0)<>s.amount_cents OR COALESCE(t.invalid_lines,0)>0
          OR COALESCE(t.missing_auxiliaries,0)>0
          OR {revision_blocked}
          OR (s.source_kind='bank' AND (COALESCE(t.bank_debit,0)<>CASE WHEN s.direction='income' THEN s.amount_cents ELSE 0 END
            OR COALESCE(t.bank_credit,0)<>CASE WHEN s.direction='expense' THEN s.amount_cents ELSE 0 END))
          OR lbs.bank_source_id IS NOT NULL
          OR (kb.book_id IS NOT NULL AND s.source_kind='bank' AND EXISTS(SELECT 1 FROM bank_import_keys marker JOIN sources peer ON peer.book_id=marker.book_id AND peer.id<>s.id
            LEFT JOIN bank_import_keys own_identity ON own_identity.source_id=s.id AND own_identity.book_id=s.book_id
            LEFT JOIN bank_import_keys peer_identity ON peer_identity.source_id=peer.id AND peer_identity.book_id=peer.book_id
            WHERE marker.book_id=s.book_id AND (marker.source_id=s.id OR marker.source_id=peer.id)
              AND peer.source_kind='bank'
              AND peer.date=s.date AND peer.amount_cents=s.amount_cents AND peer.direction=s.direction AND peer.counterparty=s.counterparty
              AND NOT EXISTS(SELECT 1 FROM bank_source_dispositions iso WHERE iso.book_id=peer.book_id AND iso.source_id=peer.id)
              AND (own_identity.source_id IS NULL OR peer_identity.source_id IS NULL OR own_identity.bank_account=peer_identity.bank_account)
              AND NOT EXISTS(SELECT 1 FROM bank_duplicate_decisions dc WHERE dc.book_id=s.book_id
                AND dc.source_id=CASE WHEN s.id<peer.id THEN s.id ELSE peer.id END
                AND dc.other_source_id=CASE WHEN s.id<peer.id THEN peer.id ELSE s.id END)))
          OR EXISTS(SELECT 1 FROM open_case_tasks ct WHERE
            (ct.source_id=s.id AND ct.book_id=s.book_id OR ct.draft_id=d.id AND ct.book_id=d.book_id
             OR ct.event_id IN (SELECT bm.event_id FROM business_mappings bm WHERE bm.source_id=s.id AND bm.book_id=s.book_id)))
          THEN 1 ELSE 0 END AS basic_exception
      FROM {drafts_from}
      JOIN sources s ON s.id=d.source_id AND s.book_id=d.book_id
      LEFT JOIN totals t ON t.draft_id=d.id AND t.book_id=d.book_id
      LEFT JOIN inactive_sources ins ON ins.book_id=s.book_id AND ins.source_id=s.id
      LEFT JOIN latest_evidence le ON le.book_id=s.book_id AND le.source_id=s.id
      LEFT JOIN linked_bank_sources lbs ON lbs.book_id=s.book_id AND lbs.bank_source_id=s.id
      LEFT JOIN known_bank_books kb ON kb.book_id=s.book_id
    ), summaries AS (
      SELECT v.*,COALESCE(SUM(CASE WHEN h.status='draft' AND h.source_inactive=0 THEN 1 ELSE 0 END),0) AS pending_count,
        COALESCE(SUM(CASE WHEN h.status IN ('approved','exported') THEN 1 ELSE 0 END),0) AS approved_count,
        COALESCE(SUM(CASE WHEN h.status='draft' AND h.source_inactive=0 THEN h.basic_exception ELSE 0 END),0) AS exception_count
      FROM visible_books v LEFT JOIN health h ON h.book_id=v.id
      GROUP BY v.id,v.name,v.period,v.purpose,v.company_id,v.company_name,v.period_status,v.book_role,v.company_role,
        v.voucher_maker,v.voucher_reviewer,v.funds_duty,v.accounting_duty,v.archive_duty,v.archive_managed
    ) """


def book_filter(name, search):
    if (
        name not in {"all", "pending", "exception", "approved"}
        or not isinstance(search, str)
        or len(search) > 120
    ):
        raise AccountingError("待办筛选参数无效")
    condition = {
        "all": "1=1",
        "pending": "pending_count>0",
        "exception": "exception_count>0",
        "approved": "approved_count>0",
    }[name]
    escaped = search.strip().lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return (
        condition
        + " AND (LOWER(name) LIKE ? ESCAPE '\\' OR LOWER(company_name) LIKE ? ESCAPE '\\')",
        ["%" + escaped + "%", "%" + escaped + "%"],
    )
