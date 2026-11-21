SELECT d.name AS 教研室,
       count(*) AS 合计,
       count(*) FILTER (WHERE a.name LIKE '台账-%') AS 台账,
       count(*) FILTER (WHERE a.archive_type = 'MAINTENANCE') AS 维护,
       count(*) FILTER (WHERE a.archive_type = 'PROJECT' AND a.name NOT LIKE '台账-%') AS 其他项目,
       count(DISTINCT a.responsible_user_id) AS 涉及教师数
  FROM archive a
  JOIN department d ON d.id = a.department_id
 WHERE a.deleted_at IS NULL
 GROUP BY d.name
 ORDER BY 合计 DESC;

-- 台账按教研室的实际分布（每份台账归属哪个室）
SELECT d.name, count(*) AS 台账份数
  FROM archive a JOIN department d ON d.id = a.department_id
 WHERE a.deleted_at IS NULL AND a.name LIKE '台账-%'
 GROUP BY d.name ORDER BY 2 DESC;

-- 各室教师（负责人）画像
SELECT d.name AS 教研室, count(DISTINCT u.id) AS 教师数
  FROM sys_user u JOIN department d ON d.id = u.department_id
 WHERE u.deleted_at IS NULL AND u.status = 1
 GROUP BY d.name ORDER BY 2 DESC;
