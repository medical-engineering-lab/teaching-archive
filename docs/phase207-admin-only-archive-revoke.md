# Phase 207：整档撤销收回到管理员配置入口

日期：2026-10-23

## 用户裁决

教师、负责人、协作人不再在档案页撤销整档。撤销只能在维护档案配置 / 项目配置中由管理员执行。

## 规则

### 档案页与教师端

- `can_revoke_archive` 恒为 `false`；
- 不再显示“撤销档案”按钮；
- 直接调用 `POST /api/v1/archives/{id}/revoke` 返回 403；
- 即使超管从档案页调用，也不能绕过配置入口。

### 管理员配置入口

- 维护配置：`POST /api/v1/maintenance/assignments/{assignment_id}/cancel`
- 项目配置：`POST /api/v1/maintenance/projects/{archive_id}/cancel`
- 自助维护记录撤销接口改为 `maintenance:configure` / `maintenance:override` 权限；
- 服务层仍校验默认组织范围：教研本室、学院本院、超管全局；
- 内部调用 `revoke_archive(..., allow_config_admin=True)` 只由上述配置服务传入，不是前端可传参数。

### 撤销语义不变

- 档案状态改为 `void`；
- 材料取消、配置取消；
- 版本、附件、审核记录、审计全部保留；
- 不物理删除档案。

## 涉及文件

- `backend/app/services/archive_service.py`
- `backend/app/services/maintenance_chain_service.py`
- `backend/app/api/v1/endpoints/maintenance.py`
- `backend/tests/test_phase191_archive_boundaries.py`
- `frontend/src/api/maintenance.ts`

## 验证

- 档案页能力位：教师、负责人、管理员、超管全部为 `false`；
- 配置管理员带 `allow_config_admin=True` 且权限/范围匹配时可撤销；
- 无配置权限的教师即使调用内部标志仍返回 403；
- 相关后端定向测试与 ruff 通过。
