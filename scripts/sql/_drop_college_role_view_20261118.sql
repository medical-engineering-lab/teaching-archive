-- 2026-11-18：撤销学院管理员的 `role:view`（角色权限矩阵是系统级配置，学院不应看到）
-- 找到 COLLEGE_ADMIN 的 role_id 和 role:view 的 permission_id，删掉绑定
DELETE FROM sys_role_permission
WHERE role_id = (SELECT id FROM sys_role WHERE code = 'COLLEGE_ADMIN')
  AND permission_id = (SELECT id FROM sys_permission WHERE code = 'role:view');

-- 确认
SELECT r.code AS role_code, p.code AS perm_code
FROM sys_role_permission rp
JOIN sys_role r ON r.id = rp.role_id
JOIN sys_permission p ON p.id = rp.permission_id
WHERE p.code LIKE 'role:%'
ORDER BY r.code, p.code;
