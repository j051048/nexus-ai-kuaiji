-- compatibility: incremental
-- OPT04 演练与正式账套隔离（镜像 270_opt04_book_rehearsal_isolation.sql）：
-- 账套新增用途标识（formal 正式 / rehearsal 演练）。历史账套保持 formal，不补造演练数据；
-- 只有创建时明确标识的演练账套可完整运行合成工资演练链路并标识输出。
SET LOCAL search_path=accounting,pg_catalog;

ALTER TABLE accounting.books ADD COLUMN IF NOT EXISTS purpose TEXT NOT NULL DEFAULT 'formal' CHECK (purpose IN ('formal', 'rehearsal'));
COMMENT ON COLUMN accounting.books.purpose IS '账套用途：formal 正式账套（默认，含历史未标识）；rehearsal 隔离演练账套（仅非生产环境可创建；合成来源仅在演练账套运行并标识输出）';

-- 长期账套跨期新开账套必须继承来源账套用途，禁止经周期切换把演练账套变成正式账套或反向绕过。
CREATE OR REPLACE FUNCTION accounting.ledger_create_period(target_ledger TEXT,target_book TEXT,source_book TEXT,target_period TEXT,target_name TEXT,inherit_users JSONB)
 RETURNS TEXT LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,accounting,pg_temp AS $$
 DECLARE l RECORD; member RECORD; stamp TEXT; BEGIN
 PERFORM pg_advisory_xact_lock(6420031786281903101);
 IF NOT accounting.ledger_manage(target_ledger) OR NOT accounting.catalog_manage(source_book)
 OR NOT EXISTS(SELECT 1 FROM accounting.ledger_periods WHERE ledger_id=target_ledger AND book_id=source_book)
 THEN RAISE EXCEPTION 'new period requires explicit ledger manager and source reviewer' USING ERRCODE='42501'; END IF;
 IF target_period !~ '^(20[0-9]{2})-(0[1-9]|1[0-2])$' OR length(target_name) NOT BETWEEN 1 AND 120 OR length(target_book) NOT BETWEEN 1 AND 100
 OR jsonb_typeof(inherit_users)<>'array' OR jsonb_array_length(inherit_users)>100
 OR EXISTS(SELECT 1 FROM jsonb_array_elements(inherit_users) item WHERE jsonb_typeof(item)<>'string')
 OR (SELECT count(*) FROM jsonb_array_elements_text(inherit_users))<>(SELECT count(DISTINCT value) FROM jsonb_array_elements_text(inherit_users))
 THEN RAISE EXCEPTION 'invalid period or inheritance selection'; END IF;
 IF EXISTS(SELECT 1 FROM accounting.ledger_periods WHERE ledger_id=target_ledger AND period=target_period)
 THEN RAISE EXCEPTION 'ledger period already exists'; END IF;
 SELECT * INTO STRICT l FROM accounting.ledgers WHERE id=target_ledger;
 stamp:=to_char(clock_timestamp() AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"+00:00"');
 FOR member IN SELECT value AS id FROM jsonb_array_elements_text(inherit_users) LOOP
 IF NOT EXISTS(SELECT 1 FROM accounting.book_access a WHERE a.book_id=source_book AND a.user_id=member.id AND accounting.ledger_member_current(source_book,member.id,a.role))
 THEN RAISE EXCEPTION 'selected member no longer has current source access' USING ERRCODE='42501'; END IF;
 END LOOP;
 INSERT INTO accounting.books(id,firm_id,company_id,name,period,purpose)
 SELECT target_book,l.firm_id,l.company_id,target_name,target_period,COALESCE(sb.purpose,'formal')
 FROM accounting.books sb WHERE sb.id=source_book;
 INSERT INTO accounting.book_access(book_id,firm_id,user_id,role) VALUES(target_book,l.firm_id,accounting.actor_user(),'reviewer');
 INSERT INTO accounting.book_access(book_id,firm_id,user_id,role)
 SELECT target_book,l.firm_id,a.user_id,a.role FROM accounting.book_access a WHERE a.book_id=source_book AND a.user_id IN(SELECT value FROM jsonb_array_elements_text(inherit_users)) AND a.user_id<>accounting.actor_user();
 INSERT INTO accounting.periods(book_id,period,status) VALUES(target_book,target_period,'open');
 INSERT INTO accounting.ledger_periods(ledger_id,book_id,firm_id,company_id,period,linked_by,linked_at)
 VALUES(target_ledger,target_book,l.firm_id,l.company_id,target_period,accounting.actor_user(),stamp);
 RETURN target_book; END $$;
