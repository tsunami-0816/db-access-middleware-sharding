-- 慢 SQL 优化 · 补索引 DDL（D-52 / T-21 / C22）
-- 适用：ds_a（m0/s0）t_order_0 / t_order_1；ds_b（m1/s1）t_order_2 / t_order_3
-- 由 scripts/slow_sql_opt.py --add-indexes 逐片幂等执行（已存在则跳过）
-- 3 条慢 SQL：
--   S-1  SELECT * FROM t_order WHERE created_at >= '2026-12-20 00:00:00' AND created_at < '2026-12-21 00:00:00'
--   S-2  SELECT id, order_no, amount FROM t_order WHERE status = 'PAID' ORDER BY amount DESC LIMIT 20
--   S-3  SELECT user_id, SUM(amount) FROM t_order WHERE created_at >= '2026-12-01' GROUP BY user_id

-- ===== ds_a.t_order_0 =====
ALTER TABLE t_order_0 ADD INDEX idx_created_at (created_at), ADD INDEX idx_status_amount (status, amount), ADD INDEX idx_created_user (created_at, user_id);
-- ===== ds_a.t_order_1 =====
ALTER TABLE t_order_1 ADD INDEX idx_created_at (created_at), ADD INDEX idx_status_amount (status, amount), ADD INDEX idx_created_user (created_at, user_id);

-- ===== ds_b.t_order_2 =====
ALTER TABLE t_order_2 ADD INDEX idx_created_at (created_at), ADD INDEX idx_status_amount (status, amount), ADD INDEX idx_created_user (created_at, user_id);
-- ===== ds_b.t_order_3 =====
ALTER TABLE t_order_3 ADD INDEX idx_created_at (created_at), ADD INDEX idx_status_amount (status, amount), ADD INDEX idx_created_user (created_at, user_id);

-- 索引与慢 SQL 对应关系：
--   idx_created_at    (created_at)           -> S-1 范围扫描
--   idx_status_amount (status, amount)       -> S-2 等值 + 倒序取 20（覆盖排序，消 filesort）
--   idx_created_user  (created_at, user_id)  -> S-3 范围 + 分组（覆盖扫描）
-- 分片表物理分布：t_order_0/1 在 m0:3311（ds_a），t_order_2/3 在 m1:3312（ds_b）；
-- 从库 s0:3313 / s1:3314 为静态快照（测试读路由用），压测前如走读路径需同样执行本 DDL。