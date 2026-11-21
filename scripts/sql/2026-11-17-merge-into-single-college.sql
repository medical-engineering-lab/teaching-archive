-- 2026-11-17：组织树合并为单一学院「医学信息学系」
--
-- 现状：2 个学院（1=计算机学院 / 3=电子工程学院），每院 2 个教研室。
-- 目标：保留 1 个学院（id=1，改名为「医学信息学系」），把 3 号学院下的两个教研室
--       （5=生物信息教研室 / 6=数理教研室）挂到 1 号下，3 号学院软删除。
--
-- 只改**归属**与**名称**，不动编码（C-JX / R-* 是脚本、账号矩阵、导入模板的定位键，
-- 改编码会连带断一大批引用；编码在界面上只是内部标识）。
--
-- 幂等：可重复执行（所有 UPDATE 都带 WHERE 条件，第二次执行为 0 行）。
-- 备份：/opt/tams/backup/org-before-merge-20261117.sql
SET client_encoding = 'UTF8';
BEGIN;

-- 1) 学院改名
UPDATE department
   SET name = '医学信息学系', updated_at = now()
 WHERE id = 1 AND type = 'COLLEGE';

-- 2) 两个教研室改挂到 1 号学院
UPDATE department
   SET parent_id = 1, updated_at = now()
 WHERE id IN (5, 6) AND type = 'ROOM';

-- 3) 业务数据归属：college_id 3 → 1
UPDATE archive                            SET college_id = 1 WHERE college_id = 3;
UPDATE archive_annual_task                SET college_id = 1 WHERE college_id = 3;
UPDATE archive_category_annual_requirement SET college_id = 1 WHERE college_id = 3;
UPDATE archive_form_instance              SET college_id = 1 WHERE college_id = 3;
UPDATE annual_task_preset                 SET college_id = 1 WHERE college_id = 3;
UPDATE department_task                    SET college_id = 1 WHERE college_id = 3;
UPDATE task_batch                         SET college_id = 1 WHERE college_id = 3;
UPDATE maintenance_item                   SET college_id = 1 WHERE college_id = 3;
UPDATE sys_user                           SET college_id = 1 WHERE college_id = 3;

-- 4) 学院级审核授权 org_id 3 → 1（子级授权 org_id 是教研室 id，不受影响）
UPDATE review_grant SET org_id = 1 WHERE org_id = 3 AND target_type IN ('COLLEGE', 'BOTH');

-- 5) 软删除 3 号学院
UPDATE department
   SET deleted_at = now(), status = 0, updated_at = now()
 WHERE id = 3 AND type = 'COLLEGE' AND deleted_at IS NULL;

COMMIT;

-- 核对
SELECT id, parent_id, type, code, name, status, (deleted_at IS NULL) AS alive
  FROM department
 ORDER BY COALESCE(parent_id, 0), sort_order, id;
