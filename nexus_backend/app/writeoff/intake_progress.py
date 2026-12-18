"""Whole-period intake counts and a bounded, independently paged audit trail."""

from ..connectors.service import ConnectorService

BUSINESS = (
    "chuguan_contract",
    "chuguan_receivable",
    "chuguan_receipt",
    "chuguan_settlement",
    "chuguan_payment",
)
OA = ("weaver_oa_paid", "weaver_oa_approval")


def month_page(conn, db, actor, book, limit, offset):
    allowed = ConnectorService(db).import_channels(conn, actor, book["company_id"], book["id"])
    visible = tuple(
        ch
        for ch in (*BUSINESS, *OA, "tax_invoice_list", "bank_statement", "bank_receipt")
        if ch in allowed
    )
    scope = (book["id"], book["company_id"], book["firm_id"])
    # Every query counts submissions only. Approval, posting and external results
    # have their own versions; they never add to the import denominator.
    marks = ",".join("?" for _ in visible) or "NULL"
    cte = f"""WITH batches AS (
    SELECT id,channel,filename,template_version,state,accepted_rows,rejected_rows,duplicate_rows,total_rows,
        created_by,created_at,finished_at,date_from,date_to,
        CASE WHEN channel IN ('weaver_oa_paid','weaver_oa_approval') THEN 'oa'
        WHEN channel='tax_invoice_list' THEN 'invoice'
        WHEN channel IN ('bank_receipt','bank_statement') THEN 'bank' ELSE 'business' END AS source,
        'connector' AS origin,
        (SELECT COUNT(*) FROM connector_import_rows r WHERE r.import_id=connector_imports.id
          AND r.company_id=connector_imports.company_id AND r.firm_id=connector_imports.firm_id
          AND r.state='accepted' AND r.code='exception') AS exception_rows
    FROM connector_imports WHERE book_id=? AND company_id=? AND firm_id=? AND channel IN ({marks})
    UNION ALL
    SELECT f.id,f.kind,f.filename,NULL,CASE WHEN f.rejected_rows>0 THEN 'partial' ELSE 'completed' END,
        f.imported_rows,f.rejected_rows,f.duplicate_rows,f.total_rows,f.created_by,f.created_at,f.created_at,
        i.date_from,i.date_to,'bank','file',0
    FROM writeoff_bank_files f LEFT JOIN writeoff_intakes i ON i.book_id=f.book_id AND i.company_id=f.company_id
        AND i.firm_id=f.firm_id AND i.sha256=f.sha256 AND i.kind=f.kind
    WHERE f.book_id=? AND f.company_id=? AND f.firm_id=?
    UNION ALL
    SELECT i.id,i.kind,i.filename,NULL,'handoff',0,0,0,0,i.created_by,i.created_at,NULL,i.date_from,i.date_to,'bank','handoff',0
    FROM writeoff_intakes i WHERE i.book_id=? AND i.company_id=? AND i.firm_id=?
        AND NOT EXISTS(SELECT 1 FROM writeoff_bank_files f WHERE f.book_id=i.book_id AND f.kind=i.kind AND f.sha256=i.sha256)
    UNION ALL
    SELECT id,'invoice',filename,NULL,'completed',row_count,0,0,row_count,created_by,created_at,created_at,NULL,NULL,'invoice','invoice',0
    FROM invoice_import_batches WHERE book_id=? AND company_id=? AND firm_id=?
    UNION ALL
    SELECT id,kind,'计提摊销底稿',revision,'recorded',0,0,0,0,actor_id,created_at,created_at,NULL,NULL,'workbook','workbook',0
    FROM month_end_evidence WHERE book_id=? AND company_id=? AND firm_id=? AND kind='workbook' AND step='upload' AND source_b64<>''
    UNION ALL
    SELECT id,CASE WHEN substr(stream,1,6)='stock:' THEN 'stock' ELSE 'asset' END,
        CASE WHEN substr(stream,1,6)='stock:' THEN '收发存核对表' ELSE '资产卡片' END,
        revision,'recorded',0,0,0,0,actor_id,created_at,created_at,NULL,NULL,'register','register',0
    FROM periodic_evidence WHERE book_id=? AND company_id=? AND firm_id=? AND step='submit'
    ) """
    args = (*scope, *visible, *(scope * 5))
    sources = {
        k: dict(batches=0, accepted=0, exceptions=0, rejected=0, duplicates=0, pending=0)
        for k in ("business", "oa", "bank", "invoice", "workbook", "register")
    }
    if not allowed.intersection(BUSINESS):
        sources["business"] = None
    if not allowed.intersection(OA):
        sources["oa"] = None
    for raw in conn.execute(
        cte
        + """
        SELECT source,COUNT(*) AS batches,SUM(accepted_rows) AS accepted,SUM(rejected_rows) AS rejected,
        SUM(duplicate_rows) AS duplicates, SUM(exception_rows) AS exceptions,
        SUM(CASE WHEN state IN ('queued','running','handoff','failed') THEN 1 ELSE 0 END) AS pending
        FROM batches GROUP BY source""",
        args,
    ).fetchall():
        sources[raw["source"]] = {k: int(raw[k]) for k in sources[raw["source"]]}
    rows = conn.execute(
        cte
        + """
        SELECT b.*,u.name AS created_by_name FROM batches b LEFT JOIN users u ON u.id=b.created_by
        ORDER BY b.created_at DESC,b.id DESC LIMIT ? OFFSET ?""",
        (*args, limit, offset),
    ).fetchall()
    return sources, [dict(r, rows=[]) for r in rows]
