# Phase 47：项目配置闭环 ①后端（`archive_mode` 三态 + 逐表逐人）

> 状态：**实施中**。文档先行（铁律「先 docs 后代码」）。
> 需求来源：`docs/phase36-project-archive.md` §3.2 / §3.4（R6 已拍板三态）+ Phase 38-1【一】。
> 本轮**只做后端**，把 Phase 36 主体拆成三个小闭环：
>
> 1. **①（本轮）** `archive_mode` 三态 + **逐表逐人** `form_items` + 负责人/协作人指定 + 幂等；
> 2. ② 成员维度附件（新表 `archive_member_attachment` + 端点）；
> 3. ③ 前端面板接入（`ProjectConfigPanel` / `MyProjectsPanel` / `TeacherArchiveTabs`）。
>
> 这样拆是为了避免"一次动五个面"留下半成品（Phase 36 曾整体回滚一次）。

## 1. 目标（本轮验收口径）

| 需求 | 本轮实现 |
|---|---|
| 档案模式三态（在线填表 / 仅附件 / 两者） | `archive.archive_mode` + 迁移 0036 |
| 逐表逐人：每张表可指定给负责人或某个协作人 | `ProjectConfig.form_items[{form_id,user_id,...}]` → 每人 `assigned_scope` 只含分给自己的表 |
| 可只选部分表（不要求 82 张全选） | 天然支持，无 82 张校验 |
| 一张表都不选、只用附件 | `ATTACHMENT_ONLY` 时 `form_items=[]` **合法**（旧实现强制"至少一张表"已放开） |
| 指定负责人 / 添加协作人 | `ProjectConfig.owner_user_id` + `member_ids` |
| 重复保存幂等 | 用 `repo.assignment_exists(department_task_id=None, …)` 判重，命中则 **跳过**（旧实现会重复生成，本轮修掉） |
| 教师端无项目配置入口 | 已满足（教师菜单无「项目配置」，Phase 41 已删「手动上传」），不改 |
| 权限后端强制 | OWNER/CONTRIBUTOR 判定沿用既有 `_get_project_archive` / `list_project_members` 过滤（本轮回填 OWNER 角色） |

**不在本轮**：成员附件（②）、前端面板（③）、`metric_basis`/`archive_metric_daily`（Phase 36 §3.1 R2，暂缓）、
成员状态两态收敛（Phase 36 §3.2.1，暂缓——保持 `pending/draft/ready/returned` 不动）。

## 2. 迁移 0036（唯一新增迁移）

| 对象 | 变更 | 备注 |
|---|---|---|
| `archive.archive_mode` | `VARCHAR(20)` NOT NULL，`server_default='FORM_AND_ATTACHMENT'` | **存量行全部落 `FORM_AND_ATTACHMENT`**（老项目行为零变化，不会突然被禁附件） |
| `ck_archive_mode` | `IN ('FORM_ONLY','ATTACHMENT_ONLY','FORM_AND_ATTACHMENT')` | 三态 |
| `ix_archive_mode` | `(archive_type, archive_mode)` | 便于按模式筛选/统计 |

- **新建项目档案**由 `create_project` 显式写 **`FORM_ONLY`**（需求 R6：新建默认在线填表）；
  **维护档案**不写该列，取 `server_default`（`FORM_AND_ATTACHMENT`，模式对维护档案无意义）。
- 不新增第二套模式字段（**不用 `need_forms`/`allow_attachment` 两个布尔**，两个真源会打架）。

## 3. 后端改动

### 3.1 `models/archive.py` / `models/enums.py`
- `Archive.archive_mode` + CHECK + 索引；新增 `ArchiveMode` StrEnum（三态）。
- `server_default` 与 `default` 一致，ORM 与迁移两边都写，避免"模型与库不一致"。

### 3.2 `schemas/maintenance.py`
```python
class ProjectConfigFormItem(BaseModel):
    form_id: int = Field(ge=1)
    user_id: int = Field(ge=1)
    entry_id: int | None = None
    required: bool | None = None      # 缺省沿用整单默认
    copies: int | None = Field(default=None, ge=1)

class ProjectConfig(BaseModel):
    archive_mode: str | None = None   # 三态；不传则沿用当前档案值
    owner_user_id: int | None = None  # 首次指定 / 改派负责人
    member_ids: list[int] = []        # 协作人（不含 OWNER）
    form_items: list[ProjectConfigFormItem] = []
    # 旧口径（笛卡尔，兼容保留）
    form_ids: list[int] = []
    user_ids: list[int] = []
    entry_id / year / term / copies / required / deadline  # 整单默认值
```
- `form_ids` / `user_ids` 改为**可选**（Phase 46 起前端已不再只用这两个），
  内部展开为 `form_items`：`form_ids × user_ids`。
- `form_items` 为空且模式非 `ATTACHMENT_ONLY` → 后端报 400（在线填表模式必须至少一张表）。

### 3.3 `services/maintenance_chain_service.py`
- 新增 `ARCHIVE_MODES` 常量与 `mode_flags(archive_mode) -> (allow_online_fill, allow_attachment)`
  （**模式 → 布尔派生的唯一口径**）。
- `create_project`：建档时写 `archive_mode="FORM_ONLY"`（`create_archive` 新增 `archive_mode` 参数）。
- `configure_project` 重写：
  1. 解析模式（`payload.archive_mode` 优先，缺省取档案现值）；
  2. 解析负责人：`payload.owner_user_id` 优先，缺省取现有 OWNER；本次指定的负责人**补写/提升**为 `OWNER` 成员（老 OWNER 降为 `CONTRIBUTOR`）；
  3. 协作人 `member_ids` → `CONTRIBUTOR` 成员；
  4. 逐表逐人：`form_items` 按 `user_id` 归组 → 每人生成 `assignment` + `item`，并写 `assigned_scope`；
     仅 `ATTACHMENT_ONLY` 允许零表；
  5. **幂等**：`repo.assignment_exists(department_task_id=None, user_id, form_id)` 命中即跳过（不再重复生成）；
  6. 未配负责人 → 明确 400「请先指定项目负责人」（配合 Phase 44「学院不再指定负责人」）。
- `list_projects` 返回体加 `archive_mode`（前端 ③ 要显示）。
- `mode_flags` 加入 `__all__`。

## 4. 权限（后端强制，不靠前端隐藏）

| 角色 | 能力 | 落点 |
|---|---|---|
| OWNER | 看全部成员 / 最终提交 | `owner_submit_project`（已有）+ `list_project_members` 不过滤（已有） |
| CONTRIBUTOR | 只看自己、只维护自己被分配的表 | `list_project_members` 按 `member_id` 过滤（已有）+ `assigned_scope`（本轮改为逐表逐人） |

本轮只把 `assigned_scope` 从"全员全表（N×M）"改成"实际分配（逐表逐人）"，权限过滤逻辑不动。

## 5. 测试（离线可跑部分）

`backend/tests/test_phase47_project_config.py`：
- `mode_flags` 三态 → 布尔派生正确、未知值兜底"两者都允许"；
- `ArchiveMode` 三值齐全、与 CHECK 字符串一致；
- `ProjectConfig` 校验：`form_items` 解析、旧 `form_ids/user_ids` 兼容共存、可选字段缺省；
- `Archive.__table__` 有 `archive_mode` 列 + `ck_archive_mode` 约束；
- `create_archive` 形参含 `archive_mode`；`configure_project` 可导入。
- **需真实库验证**（本机无 PG，写不进）：幂等判重、逐表逐人生成、角色提升。

## 6. 实施进展（2026-10-04）

### 已完成

| 文件 | 改动 |
|---|---|
| **新增** `migrations/versions/0036_project_archive_mode.py` | `archive.archive_mode`（三态，`server_default='FORM_AND_ATTACHMENT'`）+ `ck_archive_mode` + `ix_archive_mode` |
| `models/archive.py` | `Archive.archive_mode` + CHECK + 索引 |
| `models/enums.py` | 新增 `ArchiveMode` StrEnum（三态） |
| `models/__init__.py` | 导出 `ArchiveMode` |
| `schemas/maintenance.py` | `ProjectConfigFormItem`（逐表逐人）+ `ProjectConfig` 增加 `archive_mode` / `owner_user_id` / `member_ids` / `form_items`，`form_ids`/`user_ids` 改可选（兼容） |
| `services/archive_service.py` | `create_archive` 新增 `archive_mode` 形参，建档时写入 |
| `services/maintenance_chain_service.py` | 新增 `ARCHIVE_MODES` / `mode_flags()` / `_mode_or_default()` / `_normalize_form_items()`；`create_project` 写 `archive_mode="FORM_ONLY"`；**`configure_project` 重写**（模式校验 + 负责人补/改派 + 协作人 + 逐表逐人 + 幂等 + 单 OWNER）；`list_projects` 返回 `archive_mode` |
| `frontend/src/api/maintenance.ts` | `ArchiveMode` 类型；`ProjectConfigPayload` 加 `owner_user_id`/`member_ids`/`archive_mode`；`ProjectRow` 加 `archive_mode` |
| `frontend/src/components/ProjectConfigPanel.vue` | 新增「**项目负责人**」下拉（候选 = 本室教师 + 现有成员；打开项目时由现有 OWNER 带出），保存必填并透传 `owner_user_id`；成功提示带「新增 N 条 / 已有 M 条未重复生成」 |
| **新增** `backend/tests/test_phase47_project_config.py` | 17 条离线单测（模式派生 / 枚举与 CHECK 一致 / 列·约束·索引 / 载荷校验 / 归一化 / `create_archive` 形参） |

**关键修正（顺带修掉一个既有 bug）**：旧 `configure_project` 直接 `assignment_create`，**并不真正幂等**
（`uq_maintenance_assignment` 里 `department_task_id` 为 NULL 时不冲突）→ 重复保存会重复生成。
本轮改为先 `assignment_exists(department_task_id=None, …)` 判重，命中即跳过。

### 为什么本轮先补了「项目负责人」下拉（本属 ③）

Phase 44 起**学院下发不再建 OWNER**，而 `configure_project` 一直要求"已存在负责人"，
否则报 400「请先指定项目负责人」——旧前端没有负责人入口，等于**新项目配不了**。
所以把「指定负责人」这一小块提前到本轮，让链路可用；模式下拉与逐表逐人 UI 仍留 ③。

### 门禁（2026-10-04）

- 后端 ruff `All checks passed`；pytest **9 failed（本机无 PG 的环境类）/ 469 passed / 10 skipped**（较上轮 +17）；
  mypy **19 条（与基线一致，本轮新增 0，均为历史欠债）**。
- 前端 vue-tsc **0** / eslint **0** / vitest **18 files · 98 tests 全绿** / build **9.07s**。

### ② 成员维度附件（同轮完成）

| 文件 | 改动 |
|---|---|
| **新增** `migrations/versions/0037_member_attachments.py` | 新表 `archive_member_attachment`（head） |
| `models/archive.py` | `ArchiveMemberAttachment`（`archive_id`/`member_id`/`file_id`/展示字段/软删）+ 唯一键 + CHECK + 索引 |
| `models/__init__.py` | 导出 `ArchiveMemberAttachment` |
| `schemas/maintenance.py` | `ProjectAttachmentRead` / `ProjectAttachmentList`；`ProjectMemberRead` 加 `attachment_count` |
| `services/maintenance_chain_service.py` | `_member_attachment_counts()` / `_project_archive_for_member()`（**成员通道**：任何成员可访问，不像 `_get_project_archive` 只放负责人）/ `_can_view_all_attachments()` / `list_member_attachments` / `upload_member_attachment` / `delete_member_attachment`；`mark_member_ready` 放开"无表格"（改校验附件）；`owner_submit_project` 加 `ATTACHMENT_ONLY` 硬校验 |
| `api/v1/endpoints/maintenance.py` | 3 个端点 + `_self_or_project_view` / `_self_or_project_write`（`require_all=False` 双路径：教师在 `maintenance:self:*`、管理员在 `maintenance:project:*`） |

权限（后端强制，不靠前端隐藏）：

- 上传/删除：**只能是该成员本人**，或该档案 **OWNER**（管理端旁路仅作兜底）；
- 查看：OWNER / 超管 / 管理端看全部，**CONTRIBUTOR 只看自己**（`member_id` 过滤）；
- 档案 `submitted` / `archived` / `void` → **只读**，拒绝上传与删除；
- `ATTACHMENT_ONLY` 提交前：**每位协作人至少 1 份有效附件**，缺失则 400 并点名（硬拦，不给二次确认）；
- `mark_member_ready`：无表格（附件模式）时改为校验"自己至少 1 份附件"。

### ③ 前端面板（同轮完成）

| 文件 | 改动 |
|---|---|
| `api/maintenance.ts` | `ProjectConfigFormItem`；`ProjectConfigPayload` 加 `form_items`/`owner_user_id`/`member_ids`/`archive_mode`（`form_ids`/`user_ids` 改可选）；`ArchiveMode`；`ProjectRow.archive_mode`；`ProjectMember.attachment_count`；新增 `ProjectAttachment` + `listProjectAttachments` / `uploadProjectAttachment` / `deleteProjectAttachment` |
| `utils/maintenanceStatus.ts` | `ARCHIVE_MODE_LABELS` + `archiveModeLabel()` |
| `components/ProjectConfigPanel.vue` | **档案模式下拉**（三态）+ **逐表指定归属人**表格（每张已选表一个归属人下拉，可选「全部指定给负责人」）+ 「维护教师」改「协作人」；仅附件模式隐藏表格区并清空已选；提交改走 `form_items` + `member_ids` + `owner_user_id` + `archive_mode` |
| `components/TeacherArchiveTabs.vue` | 项目档案行新增「**我的附件**」按钮 → 弹窗（我是负责人则看全部，否则只看自己；上传/删除；显示负责人姓名与我的角色）⚠️ **该按钮已被 phase90 §2.2 删除，其退役记录见 `frontend.md`（2026-10-13 操作列整列下线）** |
| `components/MyProjectsPanel.vue` | 新增「档案模式」列 |
| `components/ProjectProgressPanel.vue` | 成员表新增「附件」列（`attachment_count`） |

### 门禁（②③ 同轮复跑）

- 后端 ruff `All checks passed`；pytest **9 failed（本机无 PG 环境类）/ 472 passed / 10 skipped**；
  mypy **19 条（新增 0）**；`alembic heads` → 单 head **0037_member_attachments**。
- 前端 vue-tsc **0** / eslint **0** / vitest **19 files · 104 tests 全绿** / build **9.21s**。

### ④ 收尾：教师端列表字段 + 逐表份数/必填（同轮补齐）

| 文件 | 改动 |
|---|---|
| `schemas/maintenance.py` | `MaintenanceItemRead` 加 `project_name` / `member_role` / `owner_name`（维护档案为 `None`） |
| `services/maintenance_chain_service.py` | `_item_read()` 增加三个展示字段；新增 `_archive_names()`（archive_id → name）与 `_project_member_meta()`（archive_id → 我的角色 + 负责人姓名，批量装配避免 N+1）；`list_my_items` 接线 |
| `frontend/src/api/maintenance.ts` | `MaintenanceItem` 加 `project_name` / `owner_name` / `member_role` |
| `frontend/src/components/TeacherArchiveTabs.vue` | 「我维护中的档案」：**表名列改「项目 / 表名」**（项目档案优先显示项目名）+ 新增「负责人」「我的角色」列；「已归档」：档案名称用项目名兜底 + 新增「负责人」列 |
| `frontend/src/components/ProjectConfigPanel.vue` | 逐表配置行加**必填开关**与**份数**（`itemOptionOf`，缺省沿用整单默认，`setItemOption` 打补丁）；提交时逐表带 `required` / `copies` |

后端测试补 2 条：schema 三字段存在 + `_item_read` 透传正确。

### 门禁（④ 同轮复跑）

- 后端 ruff `All checks passed`；pytest **9 failed（本机无 PG 环境类）/ 474 passed / 10 skipped**；mypy **19 条（新增 0）**。
- 前端 vue-tsc **0** / eslint **0** / vitest **19 files · 104 tests 全绿** / build **9.16s**。

## 7. 风险

- 迁移 0036 的 `server_default` 让**存量项目档案**也落 `FORM_AND_ATTACHMENT`（含模式概念尚未启用前的行）——语义上等价"两者都允许"，行为与现状一致，可接受。
- `configure_project` 的负责人"改派"会把原 OWNER 降为 CONTRIBUTOR；若原 OWNER 已有维护项，其 `assigned_scope` 会被本次配置覆盖（与其是否仍被分配有关）——前端 ③ 需给出明确提示。
- 本机无 PostgreSQL：幂等与逐表逐人只能在部署环境端到端验证。
