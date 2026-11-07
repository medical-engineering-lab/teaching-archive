# Phase 195：归档后维护能力恢复与已归档删除

> 状态：主体及永久删除补充项均已实施并部署。WorkBuddy 的 Phase 192 材料预览改动保持独立，不纳入本批提交。

## 一、需求

1. 档案中心不再对草稿等业务中档案提供“撤销档案”。
2. 已归档档案恢复单条删除，批量删除只允许已归档档案。
3. 当前不可下载时不渲染禁用按钮；没有可用动作时显示原因提示。
4. 已归档档案的材料恢复修改，改完可以提交修改审核。

## 二、档案中心操作口径

### 单条

- 未删除、`status=archived` 且后端 `can_delete=true` → 显示“删除”；
- `can_download=true` → 显示“下载”，否则不渲染；
- 已删除档案仍按恢复权限显示“恢复”；
- 草稿 / 已退回等业务中档案不显示撤销、下载或删除；
- 无可用动作时显示“暂无可用操作 ⓘ”，悬停解释原因。

### 批量

- 批量下载只处理 `can_download=true` 的选中项；
- 批量删除的前端和后端都要求**全部选中项为已归档档案**；
- 混合草稿、审核中、已撤销等任一项时整批拒绝，不做部分成功；
- 上限 50 份，软删除后可从“含已删除”恢复。

## 三、归档后材料维护恢复

### 维护档案 / 项目档案

- 已归档、未关闭的本组织管理员恢复材料写权：
  - 教研：`maintenance:configure` + 本教研室；
  - 学院：`maintenance:override` + 本学院；
  - 超管：全局。
- 已归档管理员恢复：
  - 在线表格材料修改；
  - 新增材料；
  - 材料改名；
  - 历史版本回退；
  - 替换文件材料正文；
  - 进入本轮“修改中”后管理附件。
- 负责人本人归档后仍只读；未归档档案仍坚持 Phase 191：管理员不能代替负责人填写或新增材料。

### 修改提交

- 当前实际编辑人保存后，`review_submitter_id` 更新为本人；
- 因此 `can_submit_amend=true`，详情页恢复“提交修改并审核 / 提交修改”；
- 覆盖同一轮由 A 起稿、B 继续修改后无法提交的断点。

## 四、后端接口

- 恢复 `DELETE /api/v1/archives/{archive_id}`：仅已归档档案软删除；
- 新增 `POST /api/v1/archives/batch-delete`：仅全部为已归档档案时执行；
- 非归档档案调用删除接口返回 400；
- 已归档但越权返回 403；
- 审计记录保留删除原因、软删标记和对象保留标记。

## 五、主要文件

后端：

- `backend/app/api/v1/endpoints/archives.py`
- `backend/app/schemas/archives.py`
- `backend/app/services/archive_service.py`
- `backend/app/services/archive_entry_service.py`
- `backend/app/services/form_service.py`

前端：

- `frontend/src/views/ArchivesView.vue`
- `frontend/src/api/archives.ts`
- 相关 Phase 78 / 81 / 99 / 102 / 152 / 168 测试同步到 Phase 195 口径

测试：

- `backend/tests/test_phase195_archive_delete_and_amend_claim.py`

## 六、门禁实值

| 项目 | 结果 |
|---|---|
| 后端相关测试 | 297 passed |
| 后端全量 pytest | 3008 passed / 9 failed / 10 skipped |
| 9 条失败 | 本机 PostgreSQL ConnectionRefused 基线 |
| backend ruff | All checks passed |
| backend mypy app | 15 条既有基线错误 / 6 文件，零新增 |
| 前端 vue-tsc | 通过 |
| 前端 eslint | 0 error；3 条既有 `ArchiveOverviewTab.vue` warning |
| 前端 vitest | 122 files / 1419 tests 全通过 |
| 前端 vite build | 通过，11.48s |

## 七、部署影响

- 无数据库迁移；
- 前后端需一起部署；
- 验收：
  1. 草稿项目档案不出现撤销/删除，操作区显示业务处理中提示；
  2. 已归档档案显示下载和删除；
  3. 批量选择混入非归档档案时整批拒绝；
  4. 归档后管理员可修改材料并看到“提交修改并审核”；
  5. 未归档档案的管理员仍不能代负责人填写或新增材料。

## 八、部署记录（2026-10-23）

- 发布提交：`d6e6a7d fix(archives): restore archived maintenance and deletion`
- 服务器：`112.124.62.53`
- 生产目录：`/root/tams-prod`
- 后端与 Worker 采用代码更新镜像，复用既有依赖与 LibreOffice 层；
- 前端静态产物单独回填 `frontend/dist` 后重建镜像；
- PostgreSQL、Redis 与数据卷未重建；
- 未执行数据库迁移。

回滚点：

- 源码：`/root/tams-prod-pre-phase195-.tar.gz`
- 数据库：`/root/tams-phase195-pre-.dump`
- 镜像：`tams-backend:pre-phase195` / `tams-worker:pre-phase195` / `tams-frontend:pre-phase195`

部署验收：

- `/api/v1/system/health` 返回 `status=ready`；
- postgres / redis / storage 三项依赖均为 true；
- 首页 HTTP 200；
- backend / worker / beat / frontend / nginx 全部运行；
- 前端产物包含“批量删除”；
- 后端代码包含批量删除接口与“仅已归档档案”删除闸门；
- Worker 已连接 Redis 并 ready。

## 九、补充：已删除档案永久删除与批量永久删除

> 状态：已实施，已于 2026-10-23 部署。线上原“含已删除”列表只有恢复入口，缺少单条永久删除；
> 批量永久删除需要与单条使用同一权限与状态口径。

### 9.1 操作口径

- 单条永久删除只对“已软删除、当前账号有 `archive:purge` 权限且落在本院/全局范围”的档案显示；
- 批量永久删除混入未删除档案、越权档案或超过 50 份时整批拒绝，不做静默跳过；
- 单条与批量都使用二次确认，明确提示“数据库记录与物理文件全部清理，无法恢复”；
- 永久删除成功后从“含已删除”列表消失；软删除后的“恢复”入口保持不变。

### 9.2 能力位与接口

- 列表返回新增 `can_purge`，由 `deleted_at IS NOT NULL && can_purge(principal, ctx)` 装配；
- 单条继续使用 `DELETE /api/v1/archives/{archive_id}/purge`；
- 新增 `POST /api/v1/archives/batch-purge`，请求体为 `{"archive_ids": [...]}`，上限 50；
- 两个接口均要求 `archive:purge`，学院管理员仅能处理本院档案，超管可处理全部档案。

### 9.3 验收

1. “含已删除”卡片出现“永久删除”，并显示在“恢复”旁边；
2. 勾选已删除卡片后顶部“批量永久删除”可执行；
3. 混入未删除或越权档案时前后端均拒绝；
4. 永久删除后列表刷新且记录不再出现；
5. 草稿、审核中、已归档未删除档案不出现永久删除入口。

### 9.4 补充门禁

- 后端定向：`test_phase168_card_capabilities.py` + `test_phase195_archive_delete_and_amend_claim.py`，31 passed；
- 前端定向：4 个档案操作相关 spec，65 passed；
- 后端全量：3008 passed / 9 failed / 10 skipped（9 条均为本机无 PostgreSQL 的 ConnectionRefused 基线）；
- ruff 全通过；mypy 15 条既有基线错误，零新增；
- vue-tsc 通过；eslint 0 error / 3 条既有 warning；
- 前端全量 vitest：122 files / 1419 tests 全通过；vite build 通过。

### 9.5 部署记录（2026-10-23 18:58）

- 发布镜像：`tams-backend:purge-20261023_185441`、`tams-worker:purge-20261023_185441`、`tams-frontend:purge-20261023_185441`；
- 回滚镜像：`tams-backend:pre-purge-20261023_185441`、`tams-worker:pre-purge-20261023_185441`、`tams-frontend:pre-purge-20261023_185441`；
- 数据库快照：`/root/tams-pre-purge-20261023_185441.dump`；
- `.env` 备份：`/root/tams-env-pre-purge-20261023_185441.bak`；
- 部署包 SHA256：`8e8e7df8663b27cf013eeb7d32e79e5fe3bbe9a11669676f36a584b09e627af1`；
- 无数据库迁移，`alembic current` 保持 `0063_pdf_bindings (head)`；
- 仅重建 backend / worker / beat / frontend 并重启 nginx，未重建 PostgreSQL、Redis 与数据卷；
- 验收：首页 200、健康检查 `status=ready`、PostgreSQL/Redis/storage 均 true、前后端资源哈希一致、后端路由与前端“批量永久删除”文案均存在。
