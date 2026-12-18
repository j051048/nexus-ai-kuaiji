-- compatibility: incremental
CREATE INDEX audit_draft_posting_review_idx ON audit_events(book_id,object_id,id DESC)
 WHERE action IN ('draft.approve','draft.posting.recheck');
