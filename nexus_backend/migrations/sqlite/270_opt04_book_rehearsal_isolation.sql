-- compatibility: incremental
-- OPT04 演练与正式账套隔离：
-- 账套新增用途标识（formal 正式 / rehearsal 演练）。历史账套与未标识账套一律为 formal，
-- 按正式口径拒绝合成工资来源流入；只有创建时明确标识的演练账套可完整运行演练链路并标识输出。
ALTER TABLE books ADD COLUMN purpose TEXT NOT NULL DEFAULT 'formal' CHECK (purpose IN ('formal', 'rehearsal'));
