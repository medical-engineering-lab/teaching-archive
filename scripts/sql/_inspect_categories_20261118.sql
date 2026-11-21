\pset pager off
-- 叶栏目（level=2）按父节点分组
SELECT parent_id, count(*) FROM archive_category WHERE deleted_at IS NULL AND level = 2 GROUP BY parent_id ORDER BY parent_id;

-- 前 12 个叶栏目
SELECT id, code, name, parent_id FROM archive_category
WHERE deleted_at IS NULL AND level = 2 ORDER BY code LIMIT 12;

-- 表格与栏目的关联
SELECT f.id, f.form_no, f.name, f.category_id, c.name AS cat_name, f.theme_code, f.theme_seq, f.status
FROM archive_form f LEFT JOIN archive_category c ON c.id = f.category_id
ORDER BY f.id;

-- 栏目树结构（level 1 + level 2 前 20 条）
SELECT a.id, a.code, a.name, a.level, a.parent_id
FROM archive_category a WHERE a.deleted_at IS NULL
ORDER BY a.level, a.code LIMIT 25;
