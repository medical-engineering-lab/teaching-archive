-- Phase: 清除所有档案 的回滚脚本（2026-10-06 19:52:47）
-- 用法：docker exec -i tams-prod-postgres-1 psql -U tams -d tams < restore_archives.sql
BEGIN;
UPDATE archive SET deleted_at = NULL WHERE id IN (104,105,125,142,199,202,208,210,213,214,215);
UPDATE maintenance_item SET status = 'pending'   WHERE id = 174;
UPDATE maintenance_item SET status = 'archived'  WHERE id = 180;
UPDATE maintenance_item SET status = 'draft'     WHERE id BETWEEN 182 AND 189;
COMMIT;
