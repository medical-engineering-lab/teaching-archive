-- 回滚 2026-11-17「全部已归档 → 草稿」的批量退回。
--
-- 前置：库里还有两张快照表（批量操作前建的）
--   _bak_archive_status_20261117   —— 当时 360 份已归档档案的状态字段
--   _bak_maint_status_20261117     —— 操作前 maintenance_item 全表状态
--
-- 用法：
--   su - postgres -c 'psql -d tams -f "/mnt/h/档案/scripts/sql/rollback_reopen_20261117.sql"'
--
-- 注意：只恢复「当时就是已归档」的那 360 份；期间新建或另外改动过的档案不受影响。
--       回滚后 `archived_at` 也一并还原，统计页的「已归档 / 完成率」会回到退回前的值。

BEGIN;

UPDATE archive a
SET status = b.status,
    archived_at = b.archived_at,
    prev_status = b.prev_status,
    review_kind = b.review_kind,
    review_submitter_id = b.review_submitter_id,
    lifecycle_status = b.lifecycle_status
FROM _bak_archive_status_20261117 b
WHERE a.id = b.id
  AND a.deleted_at IS NULL;

UPDATE maintenance_item m
SET status = b.status,
    submitted_at = b.submitted_at,
    reviewed_at = b.reviewed_at
FROM _bak_maint_status_20261117 b
WHERE m.id = b.id;

-- 校验：应回到 archived 360 / draft 27（含后来新建的）
SELECT status, COUNT(*) FROM archive WHERE deleted_at IS NULL GROUP BY 1 ORDER BY 2 DESC;
SELECT status, COUNT(*) FROM maintenance_item GROUP BY 1 ORDER BY 2 DESC;

COMMIT;
