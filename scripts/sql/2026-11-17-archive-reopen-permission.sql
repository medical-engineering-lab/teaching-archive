-- 2026-11-17：新增权限码 archive:reopen（「已归档 → 草稿」重新打开）
-- 授予：SUPER_ADMIN（其实由 ALL_PERMISSION_CODES 覆盖，这里显式补一行以防历史库不一致）
--       COLLEGE_ADMIN（学院管理员，可重开本院档案）
-- 幂等：可反复执行。
SET client_encoding = 'UTF8';

INSERT INTO sys_permission (name, code, module, action, description, status, created_at, updated_at)
VALUES (
    '重新打开已归档档案',
    'archive:reopen',
    'archive',
    'reopen',
    '把已归档档案退回草稿以便直接编辑，改完需重新提交审核并归档',
    1,
    now(),
    now()
)
ON CONFLICT (code) DO UPDATE
SET name = EXCLUDED.name,
    module = EXCLUDED.module,
    action = EXCLUDED.action,
    description = EXCLUDED.description,
    status = 1,
    updated_at = now();

INSERT INTO sys_role_permission (role_id, permission_id, created_at)
SELECT r.id, p.id, now()
FROM sys_role r
CROSS JOIN sys_permission p
WHERE p.code = 'archive:reopen'
  AND r.code IN ('SUPER_ADMIN', 'COLLEGE_ADMIN')
ON CONFLICT (role_id, permission_id) DO NOTHING;

-- 核对
SELECT r.code AS role_code, p.code AS perm_code
FROM sys_role_permission rp
JOIN sys_role r ON r.id = rp.role_id
JOIN sys_permission p ON p.id = rp.permission_id
WHERE p.code = 'archive:reopen'
ORDER BY r.code;
