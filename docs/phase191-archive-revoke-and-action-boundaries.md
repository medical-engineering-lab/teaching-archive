# Phase 191：档案撤销唯一入口与操作边界收紧

## 一、目标

把“有查看权就能管理”收敛为：

- 未归档档案：管理角色可只读查看；
- 填写、提交、新增/删除材料：只给实际负责人或当前项目成员；
- 整档删除：全部下线，只保留“撤销档案”；
- 撤销后档案保留只读记录，不再出现“列表可见、详情 404”。

## 二、整档退出规则

可撤销状态：

- draft
- rejected
- 且 review_kind 为空

不可直接撤销：

- submitted
- reviewing
- archived
- void
- 任一有 review_kind 的审核链

权限：

| 身份 | 可撤销范围 |
|---|---|
| 负责人 / 上传人 | 本人负责或上传的未归档档案 |
| 教研管理员 | 本教研室数据范围 |
| 学院管理员 | 本学院数据范围 |
| 超管 | 全校 |

撤销结果：

- archive.status = void；
- review_kind / review_submitter_id / prev_status 清空；
- 维护档案 lifecycle_status = closed；
- 关联 MaintenanceItem.status = cancelled；
- 关联 MaintenanceAssignment.status = cancelled；
- 材料、版本、附件、审核记录与审计全部保留；
- 通知负责人、上传人、材料归属人、项目成员；
- 写 audit action = revoke；
- 推送 archives 实时事件。

新接口：

POST /api/v1/archives/{archive_id}/revoke

请求体：

{
  "reason": "撤销原因，必填，1-500 字"
}

旧 DELETE /archives/{archive_id} 保留路由但固定返回 400：

“档案只能撤销，不能直接删除”

## 三、普通删除与草稿清理

以下普通业务入口已下线：

- DELETE /archives/{id}
- 删除 / 申请删除 / 一键删除
- 永久删除 / 一键永久删除
- DELETE /maintenance/assignments/{id}
- DELETE /maintenance/self/assignments/{id}
- DELETE /maintenance/projects/{id}/record
- POST /archives/{id}/discard-draft
- POST /archives/discard-stale-drafts

关闭普通手工草稿详情时只关闭抽屉，不再物理丢弃；草稿与其它档案一样，需要通过“撤销档案”。

purge 后端能力保留给内部数据修复，不进入普通档案中心 UI。

## 四、材料操作

| 场景 | 负责人 / 材料归属人 | 项目协作人 | 管理员 |
|---|---|---|---|
| 草稿 / 已退回新增材料 | 可以 | 项目成员可以新增自己的材料 | 不能代加 |
| 草稿 / 已退回删除材料 | 只能删自己的材料 | 只能删自己的未确认材料 | 不能代删 |
| 提交 / 审核中 | 禁止增删 | 禁止增删 | 禁止增删 |
| 已归档 | 禁止普通增删 | 禁止普通增删 | 只能登记待删并走修改审核 |

材料版本删除同步收紧：

- draft / rejected：deny；
- archived：管理员只能 review；
- void / submitted / reviewing：deny。

## 五、提交权限

项目档案：

- 只有 responsible_user_id 对应的当前负责人可以提交；
- 管理员不是负责人时不能代提交；
- 协作人不能整档提交。

维护档案：

- 只有维护项实际负责人可以提交；
- 管理员不是实际负责人时不显示、也不能调用整档提交。

## 六、前端变化

档案中心：

- 卡片只保留下载 / 恢复 / 撤销；
- 撤销按钮只读 can_revoke_archive；
- 撤销必须填写原因；
- 批量删除、永久删除、申请删除全部移除。

教师端：

- 未归档卡片按 can_revoke_archive 显示“撤销档案”；
- 已归档卡片只保留下载；
- 不再自动调用 discardStaleDrafts。

维护配置 / 我维护的档案 / 项目档案：

- “撤销”统一改为必填原因；
- 不再显示“删除记录”；
- 提示明确“记录与审计保留”。

详情抽屉：

- 不再接收 beforeCloseAsync / can_discard_draft 宿主回调；
- 普通草稿关闭只关闭抽屉；
- 仅“归档后修改中”仍保留废弃本轮修改的确认。

## 七、主要代码位置

后端：

- backend/app/services/archive_service.py
- backend/app/services/archive_entry_service.py
- backend/app/services/maintenance_chain_service.py
- backend/app/api/v1/endpoints/archives.py
- backend/app/api/v1/endpoints/maintenance.py
- backend/app/schemas/archives.py
- backend/app/schemas/maintenance.py

前端：

- frontend/src/views/ArchivesView.vue
- frontend/src/components/TeacherArchiveTabs.vue
- frontend/src/components/ArchiveDetailDrawer.vue
- frontend/src/components/MaintenanceConfigPanel.vue
- frontend/src/components/MyMaintenancePanel.vue
- frontend/src/components/CollegeProjectPanel.vue
- frontend/src/components/ProjectArchiveBoard.vue
- frontend/src/api/archives.ts
- frontend/src/api/maintenance.ts
- frontend/src/utils/archiveRevoke.ts

测试：

- backend/tests/test_phase191_archive_boundaries.py
- 相关 Phase 64 / 65 / 73 / 78 / 90 / 95 / 97 / 99 / 102 / 126 / 128 / 130 / 137 / 138 / 139 / 141 / 148 / 151 / 152 / 153 / 168 等旧契约同步到 Phase 191 口径。

## 八、门禁实值

| 项目 | 结果 |
|---|---|
| 后端 pytest 全量 | 2977 passed / 9 failed / 10 skipped |
| 9 条失败 | 本机 PostgreSQL ConnectionRefused 基线 |
| backend ruff | All checks passed |
| backend mypy app | 15 条既有基线错误 / 6 文件，零新增 |
| DR 锚点自检 | 9 passed |
| 前端 vue-tsc | 通过 |
| 前端 eslint | 0 error；3 条既有 ArchiveOverviewTab warning |
| 前端 vitest | 476 suites / 1412 tests 全通过 |
| 前端 vite build | 通过，12.11s |
| Phase 191 专项后端测试 | 10 passed |

## 九、部署说明

- 无数据库迁移；
- 前端与后端需要同时部署：旧前端仍可能展示删除按钮，但旧 DELETE 接口会返回 400；
- 建议部署顺序：后端 → 前端；
- 部署后手工验证：
  1. 档案中心未归档档案没有“删除 / 申请删除 / 永久删除”；
  2. 负责人草稿可撤销，非负责人管理员不可撤销；
  3. 撤销后档案出现在“已撤销”，详情可只读打开；
  4. 归档档案不能直接撤销；
  5. 管理员不能替负责人新增、删除或提交材料；
  6. 关闭普通草稿详情不删除任何记录；
  7. 项目 / 维护档案撤销后记录、材料与审计仍可查。

## 十、状态

Phase 191 已完成代码、测试、文档与门禁，尚未部署。
