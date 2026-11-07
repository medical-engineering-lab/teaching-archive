# TAMS API 设计

> 文档状态：Phase 0 评审基线  
> API 前缀：`/api/v1`  
> 协议：HTTPS + JSON；上传使用 `multipart/form-data`；文件内容支持流式响应和 Range

## 1. 通用约定

### 1.1 认证

- 除登录、刷新、健康检查和文件预览票据下载外，均要求 `Authorization: Bearer <access_token>`。
- Access Token 用于 API 鉴权，短期有效。
- Refresh Token 放入 `HttpOnly + Secure + SameSite=Lax` Cookie；刷新时轮换。
- 写请求要求 `Origin` 校验和双提交 CSRF Token。
- 文件预览先调用票据接口，再使用短期签名 URL 获取内容；长期 Access Token 不放入 URL。

### 1.2 统一响应

成功：

```json
{"code": 0, "message": "success", "data": {}}
```

失败：

```json
{"code": 40001, "message": "无权限访问", "data": null}
```

分页：

```json
{"code": 0, "message": "success", "data": {"items": [], "total": 100, "page": 1, "page_size": 20}}
```

文件下载、PDF 内容、健康探针可使用原始响应；其错误仍尽量返回统一 JSON 错误结构。

### 1.3 分页、排序和筛选

- `page` 默认 1，`page_size` 默认 20，最大 100。
- `sort_by`、`sort_order` 只接受服务端白名单。
- 列表筛选采用查询参数；复杂档案搜索也支持 `POST /archives/search` 的兼容设计，但首版优先使用 GET 查询参数。
- 多选使用重复参数或逗号分隔，进入 Service 前统一解析并限制最大数量。

### 1.4 状态码与错误码

| HTTP | 业务码 | 场景 |
|---:|---:|---|
| 400 | 40000-40099 | 请求参数或业务状态错误 |
| 401 | 40100-40199 | 未认证、令牌过期、登录失败 |
| 403 | 40300-40399 | 权限不足、数据范围越权、CSRF 失败；**Phase 69 起**：改学院已锁定的项目配置字段也返回 403（此前为 400） |
| 404 | 40400-40499 | 资源不存在或不可见 |
| 409 | 40900-40999 | 唯一冲突、并发版本冲突 |
| 422 | 42200-42299 | Pydantic 校验失败 |
| 500 | 50000-50099 | 未预期服务端错误 |

文件错误使用稳定子码：

- `41001 FILE_TOO_LARGE`
- `41002 FILE_TYPE_NOT_ALLOWED`
- `41003 FILE_MIME_MISMATCH`
- `41004 FILE_HEADER_INVALID`
- `41005 FILE_NOT_FOUND`
- `41006 FILE_STORAGE_ERROR`
- `41007 FILE_HASH_MISMATCH`
- `41008 FILE_CONVERSION_FAILED`
- `41009 PREVIEW_TICKET_INVALID_OR_EXPIRED`
- `41010 VERSION_CONFLICT`

## 2. 端点清单

### 2.1 Auth（5）

| 方法 | 路径 | 说明 | 权限 |
|---|---|---|---|
| POST | `/auth/login` | 用户名密码登录，返回 Access Token、用户摘要、权限码 | 匿名 |
| POST | `/auth/refresh` | 轮换 Refresh Token 并签发新 Access Token | 有效 Refresh Cookie |
| POST | `/auth/logout` | 撤销 Refresh Token，记录退出 | 已认证 |
| GET | `/auth/me` | 当前用户、组织、角色、权限、数据范围 | 已认证 |
| PUT | `/auth/password` | 修改本人密码并撤销其他会话 | 已认证 |

### 2.2 Organization（17）

| 方法 | 路径 | 说明 | 权限 |
|---|---|---|---|
| GET | `/colleges` | 学院分页/搜索/启停筛选 | `department:view` |
| POST | `/colleges` | 新增学院 | `department:create` |
| GET | `/colleges/{college_id}` | 学院详情 | `department:view` |
| PUT | `/colleges/{college_id}` | 编辑学院 | `department:update` |
| DELETE | `/colleges/{college_id}` | 软删除学院 | `department:delete` |
| PATCH | `/colleges/{college_id}/status` | 启用/禁用 | `department:update` |
| PATCH | `/colleges/{college_id}/sort` | 排序 | `department:update` |
| GET | `/rooms` | 教研室分页/搜索，可按学院筛选 | `department:view` |
| POST | `/rooms` | 新增教研室 | `department:create` |
| GET | `/rooms/{room_id}` | 教研室详情 | `department:view` |
| PUT | `/rooms/{room_id}` | 编辑教研室 | `department:update` |
| DELETE | `/rooms/{room_id}` | 软删除教研室 | `department:delete` |
| PATCH | `/rooms/{room_id}/status` | 启用/禁用 | `department:update` |
| PATCH | `/rooms/{room_id}/sort` | 排序 | `department:update` |
| GET | `/departments/tree` | 按权限返回学院/教研室树 | `department:view` |
| GET | `/departments/{org_id}/positions` | 组织岗位（填报人/初审人/复审人） | `department:view` |
| PUT | `/departments/{org_id}/positions` | 整体替换组织岗位 | `department:update` |

> **组织编码规则（Phase 23 阶段四 4.2）**：`POST/PUT /colleges`、`POST/PUT /rooms` 的 `code` 须
> **字母开头、2–50 位、仅限字母/数字/下划线/连字符**（`^[A-Za-z][A-Za-z0-9_-]{1,49}$`，如 `C-JX-01`），
> 否则 **400**；活动数据内唯一。**删除限制**：有子节点/人员/档案/任务/年度要求任一非零 → **409**（只能停用）。
> 单表 `department` 树（`type=COLLEGE|ROOM`）——不引入 SCHOOL 层级。

### 2.3 Users（14）

| 方法 | 路径 | 说明 | 权限 |
|---|---|---|---|
| GET | `/users` | 分页、搜索、组织/状态/角色筛选 | `user:view` |
| POST | `/users` | 新增人员 | `user:create` |
| GET | `/users/{user_id}` | 人员详情 | `user:view` |
| PUT | `/users/{user_id}` | 编辑人员 | `user:update` |
| DELETE | `/users/{user_id}` | 软删除人员 | `user:delete` |
| PATCH | `/users/{user_id}/status` | 启用/禁用 | `user:update` |
| POST | `/users/import` | Excel 导入并返回行级错误 | `user:import` |
| GET | `/users/import/template` | 下载导入模板 | `user:import` |
| GET | `/users/export` | 按当前筛选导出 | `user:export` |
| PUT | `/users/{user_id}/roles` | 替换角色集合 | `user:assign_role` |
| POST | `/users/{user_id}/password/reset` | 管理员重置密码并强制修改 | `user:reset_password` |
| GET | `/users/{user_id}/effective-permissions` | 有效权限预览（角色并集 + 数据范围 + 有效审核授权） | `user:view` |
| GET | `/users/{user_id}/scopes` | 数据范围（推导 + 例外） | `user:view` |
| PUT | `/users/{user_id}/scopes` | 整体替换数据范围例外 | `user:update` |

> **写操作统一数据范围（Phase 23 阶段四 4.1）**：`编辑/启停/删除/分配角色/重置密码` 一律先过
> `_ensure_user_manage_scope`（超管=全部；学院管理员=本学院及其下所有教研室成员；教研室管理员=本教研室；
> 教师=仅自己）。**提权防护**：不能修改自己的角色/状态（防自我提权）；不能操作权限高于自己的人员（含超管，
> 按**权限集合**判定，同权限平级可互管）；只能授予「权限集合 ⊆ 自己权限集合」的角色（含自定义角色）。
> **删除保护（Phase 31 文案）**：不能删自己 / 超管；名下有未完成任务项，或**草稿、审核中、
> 已退回**档案 → **409** 提示先交接（软删除，历史归属保留）。
> 「未归档」是派生口径（`draft+submitted+rejected`），不作为一个可流转档案状态存在；
> 档案状态只有 `draft / submitted / rejected / archived / void`
> （详见 [docs/archive-status-rework.md](archive-status-rework.md)）。

### 2.4 Roles and Permissions（8）

| 方法 | 路径 | 说明 | 权限 |
|---|---|---|---|
| GET | `/roles` | 角色列表 | `role:view` |
| POST | `/roles` | 新增角色 | `role:create` |
| GET | `/roles/{role_id}` | 角色详情 | `role:view` |
| PUT | `/roles/{role_id}` | 编辑角色和数据范围 | `role:update` |
| DELETE | `/roles/{role_id}` | 删除非系统角色 | `role:delete` |
| GET | `/roles/{role_id}/permissions` | 查看角色权限 | `role:view` |
| PUT | `/roles/{role_id}/permissions` | 替换角色权限 | `role:assign_permission` |
| GET | `/permissions` | 权限目录 | `role:view` |

### 2.5 Archive Categories（13）

| 方法 | 路径 | 说明 | 权限 |
|---|---|---|---|
| GET | `/archive-categories/tree` | 档案栏目树 | `archive_category:view` |
| GET | `/archive-categories` | 平铺列表，可按父子/状态筛选 | `archive_category:view` |
| POST | `/archive-categories` | 新增栏目 | `archive_category:create` |
| GET | `/archive-categories/{category_id}` | 栏目详情 | `archive_category:view` |
| PUT | `/archive-categories/{category_id}` | 编辑栏目、必交、扩展名 | `archive_category:update` |
| DELETE | `/archive-categories/{category_id}` | 软删除空栏目 | `archive_category:delete` |
| PATCH | `/archive-categories/{category_id}/move` | 移动并检查循环 | `archive_category:move` |
| PATCH | `/archive-categories/{category_id}/sort` | 同层排序 | `archive_category:update` |
| PATCH | `/archive-categories/{category_id}/status` | 启用/禁用 | `archive_category:update` |
| GET | `/archive-categories/{category_id}/responsibles` | 查看负责人 | `archive_category:view` |
| PUT | `/archive-categories/{category_id}/responsibles` | 替换主/协同负责人 | `archive_category:assign_responsible` |
| GET | `/archive-categories/{category_id}/annual-requirements` | 查看年度要求 | `archive_category:view` |
| PUT | `/archive-categories/{category_id}/annual-requirements/{year}` | 创建/更新年度要求 | `archive_category:update` |

### 2.6 Annual Tasks（15）

| 方法 | 路径 | 说明 | 权限 |
|---|---|---|---|
| GET | `/archive-tasks` | 管理员按学年/**学期(`term`)**/组织/栏目/**主题(6.4 `topic_id`)**/负责人/逾期/状态筛选 | `task:view` |
| GET | `/archive-tasks/my` | 当前用户任务和待办 | `task:view` |
| POST | `/archive-tasks/publish` | **发布任务（8.5 向导，6.5）**：主题×组织建任务（幂等键 年+学期+主题+组织），按成员生成任务项；主题须为顶层栏目 | `task:publish` |
| POST | `/archive-tasks/trigger` | **人工触发 `on_change`/`first` 类任务**（周期生成不产生这两类） | `task:generate` |
| GET | `/archive-tasks/{task_id}` | 任务汇总详情 | `task:view` |
| PATCH | `/archive-tasks/{task_id}` | 编辑截止日期、状态等汇总属性 | `task:manage` |
| POST | `/archive-tasks/{task_id}/recalculate` | 幂等重算汇总 | `task:manage` |
| GET | `/archive-tasks/{task_id}/items` | 任务项和缺失明细 | `task:view` |
| POST | `/archive-tasks/{task_id}/items` | 新增任务项并指定负责人 | `task:manage` |
| POST | `/archive-task-items/{item_id}/submit` | **提交任务项进入审核**（提交 ≠ 完成） | `task:view`（服务层校验：负责人本人或 `task:manage`） |
| GET | `/archive-tasks/required-form-presets` | 清单预设（历史绑表清单按指纹聚合去重；先过滤再分页，使用次数排序，8.12 增补） | `task:publish` |
| GET | `/archive-tasks/{task_id}/required-forms` | 任务的应提交清单（6.8② 供发布向导导入/查看） | `task:view` + 任务数据范围 |
| GET | `/archive-task-items/{item_id}/required-forms` | 任务项的应提交清单（每项含 done 完成状态，6.6） | `task:view` + 任务数据范围 |
| PUT | `/archive-tasks/{task_id}/required-forms` | 替换应提交清单（已有实例的项不可删；写审计） | `task:manage` |
| POST | `/archive-task-items/{item_id}/withdraw` | **撤回任务项（6.4 层级管理）**：仅 submitted/reviewing 可撤回 → pending；管理动作（区别于审核退回） | `task:manage` |
| POST | `/archive-task-items/{item_id}/review` | **审核任务项**：受理 / 通过 / 退回（退回必填原因） | `task:review` |
| PUT | `/archive-task-items/{item_id}` | 编辑标题、负责人、截止日期、豁免 | `task:manage` |
| POST | `/archive-task-items/assign` | 按学年/组织/栏目批量分配或改派负责人 | `task:manage` |
| DELETE | `/archive-task-items/{item_id}` | 删除任务项并重算 | `task:manage` |
| GET | `/archive-tasks/export` | 按筛选导出任务 | `task:view` + `statistics:export` |

### 2.7 Archives（19）

| 方法 | 路径 | 说明 | 权限 |
|---|---|---|---|
| GET | `/archives` | 普通/高级搜索，分页 | `archive:view` |
| POST | `/archives` | 新建档案并上传首个版本（multipart） | `archive:create` |
| GET | `/archives/archive-no/check` | 档案编号格式与唯一性即时校验 | `archive:create` 或 `archive:update` |
| GET | `/archives/{archive_id}` | 档案详情、当前版本、任务项摘要；**Phase 74：`ArchiveDetail` 新增 `deadline`（维护档案 = 该档案材料 `max(deadline)`，项目档案可 null）与 `can_add_entry`；**Phase 76 §2.1/§2.3：再增 `can_attempt_submit_maintenance`（能否**尝试**整档「提交」—— 维护档案 + 未归档 + 本人/管理员；**同步、零额外查询**，不设截止、不做三布尔前置）与 `has_form`（该档案是否配置在线表格：维护档案按 `series_key` 的 `:form=N`，项目档案沿用 `has_online_form`）；并**废弃移除** P75 那个**从未装配**的 `can_submit_maintenance`** | `archive:view` |
| GET | `/archives/{archive_id}/review-materials` | **Phase 154 新增：审核弹窗材料清单** —— 一条材料一行，`material_type` 只有 `FORM` / `FILE` 两类；`change_type` = `ADDED` / `MODIFIED` / `DELETED` / `UNCHANGED` | `archive:view` |
| PUT | `/archives/{archive_id}` | 编辑档案元数据（**不得直改 `submitted`/`archived`**，须走提交/审核） | `archive:update` |
| POST | `/archives/{archive_id}/submit` | 提交档案进入审核（`draft → submitted`）。**2026-10-17 修订（DR-010）：审核人解析为空 → **一律免审直通归档**（原「非超管 400」已废止）；「无有效版本」豁免判据看实际内容（`_has_any_material_content`：材料有版本 / 未软删附件 / 归档 PDF 任一即放行，仅附件材料档案不再被误拦）** | `archive:update` |
| POST | `/archives/{archive_id}/submit-maintenance` | **Phase 75 §2.2 新增：维护档案「整档提交」** —— 逐条材料生成 `submit` 版本 + 归档 PDF，档案 → `archived`（写 `archived_at`）。**幂等**（已归档 → 200 + 当前详情，不重复生成）；**三布尔前置**（有表格材料需每份都有内容版本；仅附件型需有附件；空档案拒绝 —— 项目档案同口径）；写审计 `submit_maintenance` + 推事件 `maintenance_submitted`。**不复用** `PATCH /archives/{archive_id}`（那条是项目档案状态闸门） | `maintenance:self:edit` / `maintenance:configure` / `maintenance:override`（任一；终判由服务层 `can_submit_maintenance()` 做） |
| ~~POST~~ | ~~`/archives/{archive_id}/archive`~~ | ~~归档确认~~ —— **Phase 31 已下线**：审核通过即归档，不存在「待归档」状态 | — |
| POST | `/archives/{archive_id}/review` | 审核档案（`approve → archived` / `reject → rejected`，退回须填原因） | `archive:review` |
| GET | `/archives/{archive_id}/timeline` | 流转时间轴（读审计，由旧到新；可见性同档案） | `archive:view` |
| DELETE | `/archives/{archive_id}` | 软删除档案 | `archive:delete` |
| POST | `/archives/{archive_id}/discard-draft` | **Phase 96 §4 新增（甲方案）：物理删除「从未提交」的草稿档案（不留记录）** —— 与软删 `DELETE /archives/{archive_id}` 刻意分离，也不放宽 `archive:purge`。**三条护栏**全绿方可删（`status == draft` + 无 `archive_version` + 无 `change_type='submit'` 的 `archive_revision`），任一不满足 → 400「该档案已提交、已归档，不能舍弃」；**仅超管 / 建档人本人**（否则 403）；真删材料 → 清授权 → 删档案行，写一条审计 `action='discard_draft_archive'`。详情能力位 `can_discard_draft` 与护栏同源 | `archive:create`（终判由服务层 `_can_discard_draft()` + `_discard_guard_reason()` 做） |
| POST | `/archives/{archive_id}/restore` | 恢复软删除档案 | `archive:restore` |
| DELETE | `/archives/{archive_id}/purge` | 永久删除**已软删除**档案；学院管理员限本院、超管全局；物理清理对象与数据库记录 | `archive:purge` |
| GET | `/archives/{archive_id}/download` | 下载当前版本 | `archive:download` |
| POST | `/archives/{archive_id}/preview-ticket` | 签发当前 PDF/可预览文件票据 | `archive:preview` |
| POST | `/archives/{archive_id}/print` | 记录打印并返回打印票据 | `archive:print` |
| POST | `/archives/batch-download` | 创建批量 ZIP 任务 | `archive:download` |
| POST | `/archives/batch-delete` | 批量软删除已归档档案（单批最多 50，全部通过才执行） | `archive:delete` |
| POST | `/archives/batch-purge` | 批量永久删除已软删除档案（单批最多 50，全部通过才执行） | `archive:purge` |
| GET | `/archives/export` | 导出档案清单 | `archive:view` + `statistics:export` |
| GET | `/archive-responsibilities` | 负责人责任视图 | `archive:view` |

> **Phase 8 交付范围**：上表 13 个端点（`GET/POST /archives`、`archive-no/check`、详情、编辑、软删除、恢复、永久删除、下载当前版本、导出、责任视图、授权 GET/PUT）。`preview-ticket`、`print`、`batch-download` 依赖 PDF 转换与票据链路，随 Phase 10/11 交付，不在 Phase 8 注册路由。
> 永久删除在 Phase 8 于请求内按「版本引用 → PDF → 原文件 → 数据库记录」顺序同步清理本地对象；接入 Celery 后（Phase 10）改为入队异步执行，返回清理任务 ID。
> **Phase 11 交付范围**：`preview-ticket`、`print`、`batch-download`（同步小批量 + 上限，见 Q20）在本阶段注册路由。
> **Phase 23 阶段三（档案审核闭环）**：手工上传通道新增 `submit` / `review` 两端点，状态机
> `draft →(提交) submitted →(通过) archived`，`submitted →(退回) draft`（记录退回原因于 REVIEW 审计）。
> 新增权限码 `archive:review`（能力位，SUPER/COLLEGE/DEPARTMENT 管理员持有）；实际「该我审」由
> `review_grant(ARCHIVE)` 解析（三条件：持码 + 组织数据范围 + 在审核人集合内且非上传人/负责人）。
> 设计见 [phase23-stage3-archive-review.md](phase23-stage3-archive-review.md)。
> **Phase 67（档案详情 IA v2）**：`GET /archives/{archive_id}` 返回体新增 4 个**档案级能力位**
> `can_edit_metadata` / `can_submit_project` / `can_manage_archive` / `can_review_archive`
> （布尔，默认 `false`），前端按钮只读这些字段、不再拼权限码。其中
> `can_submit_project` = 项目档案 + 非超管 + 可编辑；
> `can_review_archive` **仅在 `status=submitted` 且持 `archive:review` 时**才真正查审核人集合
> （成本控制），其余状态恒 `false`；`can_manage_archive`（作废 / 恢复）**本轮前端无消费方**，
> 先落契约。**注意**：该 4 个字段只在 `GET /archives/{id}` 装配为真实值，
> 写操作（submit / review / update…）的返回体仍为默认 `false` —— 前端写后统一重拉详情。
> 设计见 [phase67-archive-detail-ia-v2.md](phase67-archive-detail-ia-v2.md) §6.1。

> **Phase 75（维护档案详情 v2，[phase75-maintenance-detail-v2.md](phase75-maintenance-detail-v2.md)）新增 2 条端点**：`POST /archives/{archive_id}/submit-maintenance`（整档提交，见上表）、`DELETE /archive-entries/{entry_id}/revisions/{revision_id}`（删历史记录，见 §2.20）。
> 能力位：`GET /archives/{archive_id}` 增 `can_submit_maintenance`（= 负责人本人 / 管理员，且档案未归档）—— ⚠️ **【Phase 76 更正】该位当年只写在文档里，`ArchiveDetail` 上**从未装配****：前端读恒 `undefined` → 详情顶部主操作**永远**回落「查看内容」（P75 验收 #1 端到端不可通过的根因；P75 spec 用 mock 塞了 `true`，掩盖了未装配）。Phase 76 已**废弃移除**并改装配 `can_attempt_submit_maintenance`（见下方 Phase 76 注）。**无数据库迁移**（附件早已挂 `archive_form_attachment.maintenance_item_id`）。
> 计数：§3 已同步（Archives 30 → 32、Archive Entries 13 → 14、合计 256 → 258）。

> **Phase 76（材料清单 + 配置表自动带入 + 主操作与提交文案，[phase76-material-list-and-config-form.md](phase76-material-list-and-config-form.md)）**：
> ① `GET /archives/{archive_id}` 返回体**新增** `can_attempt_submit_maintenance` + `has_form`，并**移除** `can_submit_maintenance`（从未装配、零消费方）；
> ② `POST /archives/{archive_id}/entries` 的 `form_id` **缺省取该档案配置表**（无配置表 → 400，不再静默建成「仅附件材料」）；
> ③ 提交前置（三布尔）仍留在**提交时**校验（不满足 400，按钮**不消失**）；**无数据库迁移**（两字段均为计算字段）。

> **Phase 77（材料默认截止日期 & 材料清单入口收敛，[phase77-deadline-and-entry-actions.md](phase77-deadline-and-entry-actions.md)）**：
> ① `POST /archives/{archive_id}/entries` 的 `deadline` **留空不再落 NULL** —— 兜底该**档案学年**（`year or archive.year`）的结束日，与派发记录**同一口径**（`maintenance_chain_service.resolve_deadline`）；学年未配置 / 缺结束日期 → **400**（引导去「配置中心 → 学年与周期」）；
> ② `POST /archives/{archive_id}/entries/ensure` 补建材料**同口径兜底但宽松** —— 取不到允许 `deadline=None` + warning，**绝不 400**（不阻断打开详情）；
> ③ **无新增端点、无能力位变更、无数据库迁移**；逾期扫描条件（`deadline IS NOT NULL AND deadline < today`）不变 → `deadline=NULL` 的材料**永不逾期 / 永不自动提交**（Phase 77 已登记为已知行为）。

> **Phase 82（项目档案「对齐维护档案」，[phase82-project-archive-parity.md](phase82-project-archive-parity.md)）**：
> ① **成员读写分权**（`form_service._assert_instance_visible` PROJECT 分支）：项目档案**任何成员**（OWNER / CONTRIBUTOR）都可读任实例；
> 写 = OWNER 全可 / CONTRIBUTOR 仅限 `ArchiveMember.assigned_scope` 里的 `form_id`（范围外 **403**）。
> 实例详情新增只读原因码 **`project_scope_denied`**（`FormInstanceRead.readonly_reason`）。
> ② **能力位**（`GET /archives/{archive_id}`）：`ArchiveDetail` 新增 `can_edit_form`（能否进填报页改至少一张表）与
> `can_delete_version`（§1.1：未归档 → 负责人 / 管理员；已归档 / 作废 → 教研 / 学院 / 超管**且须在「修改中」**）；
> `versions[]` **逐行**新增 `can_edit_form`（协作人同一档案里「这张能改、那张只读」，档案级一个布尔表达不了）。
> ③ 新端点 `DELETE /archives/{archive_id}/versions/{version_id}`（软删 + **强制写审计**；**当前版本不可删** → 400）。
> ④ **无数据库迁移**；路由层闸门复用既有权限码，不新增权限种子。
> 计数：§3 已同步（Versions 6 → 7、合计 258 → 259）。

> **Phase 88（仅附件档案也走「材料 + 详情页」，上传即建材料，[phase88-material-instance-link.md](phase88-material-instance-link.md)）**：
> ① **新端点** `POST /archives/{archive_id}/entries/upload`（multipart）—— 详见 §2.20：一次调用 = 建一份 `form_id=NULL` 材料 + 挂附件 + 落 revision，**不做幂等合并**（条数随上传次数增长是预期）。
> ② **材料链路闸门放宽**（用户 §2.3 拍板）：`archive_entry_service` 原以 `is_maintenance_archive(archive)` 硬拦，现改为 `supports_material_chain(archive)`（**维护档案 ∪ 项目档案**）—— 项目档案可**只读 + 上传**；`can_add_entry` / `can_cancel_entry` 等 `can_*` 系列同步换判据，其中**项目档案写权 = `is_archive_member`**（OWNER / CONTRIBUTOR），**作废（cancel）仍是维护档案专属**。
> ③ ~~**`form_id` 缺省可建成「仅附件材料」**~~ —— **Phase 92 §D 再反转**：`/entries` 自 Phase 92 §D 起只建**表绑型**材料，无配置表 → **400「该档案未配置表格」**；仅附件档案的「上传文件」走 `entries/upload`（下条），不再经本入口建 `form_id=None` 材料。
> ④ **存量补建幂等**：`entry_for_instance(..., backfill=True)` 查不到材料时按需补建（幂等）；`record_entry_revision` 增加无表分支——`form_id=None` 的材料走**附件清单 PDF**（`form_pdf_service.render_attachment_list_docx` / `generate_attachment_pdf_for_revision`），有表仍走原表单 PDF。⚠️ **Phase 129 / DR-008（2026-10-16）**：该「无表分支生成附件清单 PDF」**已废除** —— 两类材料提交都不再产 PDF（见 [decisions/DR-008](decisions/DR-008-archive-artifact-rendered-view.md)）。
> ⑤ **无新增权限种子、无数据库迁移**。
> ⑥ **回填明细端点**（属 Archives 桶）：`POST /archives/{archive_id}/entries/upload`、`POST /archives/{archive_id}/entries/ensure` 见 §2.20。
> ⑦ **§2.6 代传（收口补丁）**：`upload_archive_entry_with_file` 增加可选 `owner_user_id`；传值 = 管理员**代该维护项负责人上传**（材料归负责人、附件上传人记实际操作者），非管理员传值 → 403；缺省行为不变。UI 侧「维护档案配置」页传该参数并提示「上传后将记为**该负责人**的材料」。
> ⑧ **§2.5 版式对齐（收口补丁）**：项目档案「归档文件」页签整体换成维护档案「材料清单」版式（列 = 材料名 / 用户名 / 上传时间 / 操作；行内四操作 修改·预览·下载·删除；右上唯一主按钮 `+ 上传文件` / `+ 新增材料`）—— **接口无变更**：行内「删除」复用既有 `DELETE /archives/{archive_id}/versions/{version_id}`，行内「修改」复用既有实例写闸与 `versions[].can_edit_form`，**未新增/变更任何接口**。
> **顺带修正**：8 条旧断言（Phase 64/65/74/75/76）按新口径更新（项目档案由「400/False」改为「403（非成员）/True（成员）」；无配置表维护档案由「400」改为「建成仅附件材料」）。
> 计数：§3 已同步（Archives 33 → **34**、合计 **262**；见 §3 Phase 88 复核）。§2.5/§2.6 收口**未新增路由**，故计数不变。

> **Phase 89（历史记录「只显示最近 5 条 + 查看更多」，[phase89-history-show-recent-5.md](phase89-history-show-recent-5.md)）**：
> **纯前端展示折叠，后端零改动、无新增/变更接口、无数据库迁移** —— 仅 `ArchiveHistoryTab.vue` 按分组倒序取最近 5 条，组尾「查看更多（N-5）」展开全部、「收起」收回；**绝不物理删除版本**。故本节（API 契约）无接口项变更。

> **Phase 90（档案删除分级 · 教师列表对齐 · 审核只对改过的表 · 学院锁修正 · 内容删除分级，[phase90-archive-delete-list-parity-review-diff.md](phase90-archive-delete-list-parity-review-diff.md)）**：
> ① **档案删除分级**（§2.1）：`archive_service.delete_or_request` 的直删判据由 `principal.is_super` 换成既有的
> `can_delete(principal, ctx)`（**超管 ∪ `data_scope=COLLEGE` 且同院**）→ 学院由「转删除审核」改为**直接删**；
> 教研 / 教师仍走 `REVIEW_KIND_DELETE` 审核链；**响应体结构不变**（`deleted` / `review_requested`）。
> ② **删版本口径放宽**（§2.7）：`can_delete_project_version` 的 `is_admin` 拆成**学院档**（超管 / 学院 /
> `maintenance:project:dispatch`）与**教研档**（`override` / `configure` 且本组织范围）→ 已归档 / 作废时
> **学院档免「修改中」直接删**，教研档仍须 `ARCHIVE_AMEND_DRAFT`。
> ③ **附件删除闸门换口径**（§2.7，**Phase 154 起该端点已下线**）：`DELETE /archive-attachments/{attachment_id}` 原由「写权」`can_write_entry`
> 换成**删除权** `can_delete_maintenance_material`；归档态 Phase 81 闸门**只对项目档案的学院档跳过**。
> ④ **能力位同向**（§2.7）：`GET /archives/{archive_id}/entries` 的 `entries[].can_delete` 新增 `_delete_capability` 装配
> —— 已归档**项目档案**里学院档 / 「修改中」申请人以外一律 `false`（**响应结构不变**，只收敛取值）。
> ⑤ **审核只列改过的表**（§2.5）：`GET /archives/{archive_id}/review-form-instances` **新增查询参数
> `only_changed`（默认 `true`）** —— 只返回 `ArchiveFormData.updated_at >` 本次修改起始时间的实例；起始时间按
> 「最近一条 `amend_draft`/`amend_submit` 记录 → `archived_at` → 最新 `archive_version`」三级回落；传 `false` 保留全量。
> ⑥ **学院锁修正**（§2.6，落地 phase86 方案 B）：`maintenance_chain_service._can_override_config` 的放行集合
> **移除 `maintenance:override`**（只留 `is_super` + `maintenance:project:dispatch`）→
> `PATCH /maintenance/projects/{archive_id}/config` 改学院已锁字段：教研 **403**、能力位 `can_edit_*=false`；
> 连带 `config_source_for_principal` 同源（教研写入记 `DEPARTMENT`，**不自锁**）。
> ⑦ **顺带修正** `_settle_amend_products` 的死查询字面量 `"amend_request"` → `"amend_draft"`（§7-1）。
> ⑧ **截止日期变更必通知**（§2.10）：维护档案配置去掉 `submitted_at` 前提（**待维护的行改截止也发通知**）；项目配置把 `deadline` **落库到 `TaskBatch.deadline`** 并通知**项目负责人**；两条链**共用** `maintenance_chain_service._notify_deadline_changed`。
> **无新增端点、无删端点、无数据库迁移、无权限种子变更**；§2.5 只加查询参数，故 §3 计数不变。

### 2.8 Versions（7）

| 方法 | 路径 | 说明 | 权限 |
|---|---|---|---|
| GET | `/archives/{archive_id}/versions` | 历史版本列表 | `archive:version:view` |
| POST | `/archives/{archive_id}/versions` | 上传新版本（multipart） | `archive:version:create` |
| **DELETE** | **`/archives/{archive_id}/versions/{version_id}`** | **删版本（软删；Phase 82 §2.4）** | `archive:version:create` / `archive:update` / `archive:delete`（任一）+ **服务层 `can_delete_project_version`** |
| GET | `/archive-versions/{version_id}` | 版本详情 | `archive:version:view` |
| GET | `/archive-versions/{version_id}/download` | 下载指定原始版本 | `archive:download` + 版本可见 |
| POST | `/archive-versions/{version_id}/preview-ticket` | 指定版本预览票据 | `archive:preview` + 版本可见 |
| POST | `/archive-versions/{version_id}/print` | 指定版本打印审计与票据 | `archive:print` + 版本可见 |

> **Phase 9 交付范围**：`GET /archives/{archive_id}/versions`、`POST /archives/{archive_id}/versions`、`GET /archive-versions/{version_id}`、`GET /archive-versions/{version_id}/download` 四个端点。`preview-ticket` 与 `print` 依赖 PDF 转换与票据链路，随 Phase 11 交付（不在 Phase 9 注册路由）。
> 新版本上传使用档案行锁计算 `version_no`，冲突返回 409 `VERSION_CONFLICT`；旧版本对象**永不覆盖**，`current_version_id` 指向最新有效版本。上传响应额外返回 `duplicate_hint`（同 SHA-256 的既有文件提示），**仅提示不阻断**保存。
> **Phase 11 交付范围**：`POST /archive-versions/{version_id}/preview-ticket` 与 `POST /archive-versions/{version_id}/print` 在本阶段注册路由。

### 2.9 File Content and Conversion（3）

| 方法 | 路径 | 说明 | 权限/凭证 |
|---|---|---|---|
| GET | `/files/{file_id}/conversion` | 转换状态和错误摘要 | 资源可见 + `archive:preview` |
| POST | `/files/{file_id}/conversion/retry` | 重试失败转换 | `archive:update` 或管理权限 |
| GET | `/files/{file_id}/content` | 流式读取文件；支持 Range | 有效预览/打印票据或 `archive:download` + 资源可见 |

> **分期**：`GET /files/{file_id}/conversion` 与 `POST /files/{file_id}/conversion/retry` 在 **Phase 10** 交付（转换状态机与队列）。`GET /files/{file_id}/content` 在 **Phase 11** 交付：支持票据（`?ticket=`）或 `archive:download` + 资源可见双路径；PDF/图片支持 `Range`（206/416）；服务端在每次内容请求时重查档案未删除。
> 重试接口在队列不可用时返回 **503** `DEPENDENCY_UNAVAILABLE`，提示「转换暂不可用」；上传接口不受队列状态影响（仅把转换状态置为 `pending`）。

### 2.10 Archive Grants（2）

| 方法 | 路径 | 说明 | 权限 |
|---|---|---|---|
| GET | `/archives/{archive_id}/grants` | 查看档案授权 | `archive:view` + `archive:grant:manage` |
| PUT | `/archives/{archive_id}/grants` | 替换授权集合 | `archive:grant:manage` |

### 2.11 Statistics（9）

| 方法 | 路径 | 说明 | 权限 |
|---|---|---|---|
| GET | `/statistics/overview` | 核心指标卡 | `statistics:view` |
| GET | `/statistics/trends` | 年度趋势 | `statistics:view` |
| GET | `/statistics/colleges` | 学院档案数量/完成率 | `statistics:view` |
| GET | `/statistics/departments` | 教研室档案数量/完成率 | `statistics:view` |
| GET | `/statistics/categories` | 栏目档案数量/完成率 | `statistics:view` |
| GET | `/statistics/file-types` | 文件类型分布 | `statistics:view` |
| GET | `/statistics/completion` | 年度/组织/栏目完成率 | `statistics:view` |
| GET | `/statistics/missing` | 缺失档案明细 | `statistics:view` |
| GET | `/statistics/export` | 导出统计数据集 | `statistics:export` |

统计端点的 `year` 参数一律为**学年起始年**，与 `academic_year.start_year` 对齐；缺失明细与完成率按任务项计数。

### 2.12 Dashboard（4）

| 方法 | 路径 | 说明 | 权限 |
|---|---|---|---|
| GET | `/dashboard/summary` | 总档案、本年度、待补、完成率、组织人员数量 | 已认证 + 动态菜单 |
| GET | `/dashboard/todos` | 本人待办/管理员预警 | 已认证 |
| GET | `/dashboard/recent-activity` | 最近活动摘要 | `log:view` 或本人活动 |
| GET | `/dashboard/workbench` | **工作台聚合（Phase 16.7）**：指标 + `due_soon_count`（7 天内到期）+ 我的待办任务项 + 最近提交 + 最近退回 + 最近上传 + 最新通知，**一次请求** | 已认证 |

工作台聚合的口径：**不用审计日志做用户侧列表**（教师无 `log:view`）——「最近提交/退回」直接读任务项的持久化状态（`submitted_at` / `status=rejected` 按 `reviewed_at` 倒序），「最近上传」复用档案可见性子句，「最新通知」读本人通知（未读优先）。

### 2.13 Archive Forms（14，Phase 18/20/22.6 表单引擎、PDF 归档与附件 + 阶段六 6.1 表格库主题）

在线表单（方案见 [archive-forms.md](archive-forms.md)）。**不新增权限码**：目录全员可读；填报/保存沿用「负责人本人或 `form:fill`」，查看复用任务数据范围（审核人经 `task:review` 天然在范围内）；可编辑性由**任务项状态**派生（`pending/overdue/rejected` 可改，`submitted/reviewing/completed` 锁定）。

| 方法 | 路径 | 说明 | 权限 |
|---|---|---|---|
| GET | `/archive-forms` | 表单目录（`form_type`/`status` 筛选；每行含 `topics` 主题列表，6.1 批量装配） | `form:view` |
| GET | `/archive-forms/{form_id}/topics` | 表的主题列表（主题 = 栏目树顶层节点，6.1） | `form:view` |
| PUT | `/archive-forms/{form_id}/topics` | 全量替换表的主题集合（校验顶层/未删/去重；写审计） | `archive_category:update` |
| GET | `/archive-forms/{form_id}` | 表单详情 + 当前启用版本 + 字段定义 | 已认证 |
| GET | `/archive-forms/task-items/{task_item_id}/instance` | 打开任务项的表单实例（不存在则**自动创建**并锁定当前启用版本；栏目未配置表单返回 404） | 负责人本人/`task:manage`/`task:review`（复用任务数据范围） |
| PUT | `/archive-forms/instances/{instance_id}/draft` | 保存草稿（宽松校验：类型/选项/行数上限）；锁定状态 409 | 负责人本人/`task:manage` |
| GET | `/archive-forms/instances/{instance_id}` | 读实例 + 内容 + 字段（供审核人查看）；含 `item_status` 与 `can_generate_pdf`（`task:review` + 任务项已通过 + 非本人负责项，供前端渲染「生成归档 PDF」重试按钮；⚠️ **Phase 129 / DR-008**：该按钮已从填报页移除 → 改「预览归档 PDF」；字段与 POST 端点保留供回退） | 同任务数据范围 |

> **`readonly_reason`（Phase 71）**：实例读 / 存返回体新增 `readonly_reason: str \| null`（`null` = 可编辑），
> 前端**只渲染不推断**。取值：`task_item_locked`（任务环节已锁）/
> `maintenance_cancelled`（年度记录已作废）/ `archive_status`（项目或手工档案状态闸门）。
> 维护档案可编辑性只看 `maintenance_item.status`（draft/finalized 可编辑、cancelled 不可）+
> `lifecycle_status`（closed 不可）—— `archive.status=archived` 对维护档案是**登记态**不是归档锁
> （见 `docs/phase71-maintenance-archive-editable-gate.md`）。
>
> **`entry_id`（Phase 73 补丁，2026-10-07）**：实例读返回体新增 `entry_id: int | null` ——
> 维护档案的**材料**（`maintenance_item`）id，填报页据此**直接** `POST /archive-entries/{entry_id}/submit`，
> **不必**再回查 `GET /archives/{id}/entries` 后按 `form_instance_id` 匹配（一个档案挂多份材料，回查易错配）。
> 项目 / 手工 / 任务通道实例恒为 `null`（`entry_for_instance` 只认维护档案）。
> 服务层在 `_instance_read` 里**只反查一次**，同时复用于可编辑性判定，不增加查询次数。
| POST | `/archive-forms/instances/{instance_id}/pdf` | **生成归档 PDF（Phase 20 引擎）**：任务项须已 `completed`（审核通过）；同 `(instance, version)` 幂等返回已有成果，不重复落盘 | `task:review` + 任务数据范围（不得对本人负责项生成） |
| GET | `/archive-forms/instances/{instance_id}/pdf` | 实例的 PDF 成果列表（最新在前；含编号/版本/哈希/大小/生成人） | 同任务数据范围 |
| GET | `/archive-forms/pdfs/{pdf_id}/download` | 流式下载 PDF（`file_name` 为档案化命名，经 `Content-Disposition` 下发） | 同任务数据范围 |
| GET | `/archive-forms/instances/{instance_id}/pdf/render` | **按当前内容即时渲染归档 PDF（Phase 129 / DR-008）**：内联返回，**不落盘**；Redis 缓存 24h + 进程内并发闸 1 | 同任务数据范围 |
| GET | `/archive-forms/instances/{instance_id}/pdf/download` | **按当前内容即时渲染并流式下载**（`Content-Disposition: attachment`，与 `/pdf/render` 同源同字节） | 同任务数据范围 |
| GET | `/archive-forms/revisions/{revision_id}/pdf/render` | **按该版本内容快照即时渲染历史版本 PDF（Phase 134）**：内联返回，**不落盘**；材料级 revision 单段渲染，档案级（聚合）revision 逐实例分段后**在 DOCX 层合并**、只转一次 soffice；缓存 24h + 并发闸同 Phase 129 | 材料级 `can_read_entry`、档案级 `_archive_revision_read_ok`（沿用既有一族判据，**不新造权限码**） |

**PDF 管线（Phase 20）**：模板来源两档——版本已上传 `template_path`（原版 docx）时**填模板**（追加行到模板表格）；否则**合成标准版式**（标题 + 学年/学期/组织基本信息 + 字段表格 + 填表人落款）。填充用 python-docx；`conversion_engine.convert_office`（LibreOffice headless，同 Phase 10 基础设施）转 PDF；`validate_pdf` 校验后经 `StorageDriver` 落盘（`form-pdf/…` 对象键），`archive_form_pdf` 登记 **`PDF-{学年}-{表号}-{序号}`** 唯一编号 + sha256。**PDF 不可变**：重生成仅在模板版本变化时产生新行，旧成果永不覆盖；下载需任务数据范围（审核人/负责人/组织范围）。

> ⚠️ **Phase 129 / DR-008（2026-10-16）**：本段「提交/审核生成 PDF、PDF 不可变」的产物口径**已改** —— 归档件改为**按当前内容即时渲染的视图**（上表 `/pdf/render`、`/pdf/download`），**提交与审核不再落盘 PDF**（`archive_revision.pdf_version_id` 对新数据恒 `null`）。`GET /pdf` 默认返回 1 条**虚拟视图项**（`?include_history=1` 追加存量）；老 POST/GET `/pdf` 与 `/pdfs/{pdf_id}/download` **保留**供存量回溯 / 回退。`can_generate_pdf` 字段与 POST 端点保留，但填报页「生成归档 PDF」按钮已改为「预览归档 PDF」。见 [decisions/DR-008](decisions/DR-008-archive-artifact-rendered-view.md)。

**表单附件字段（Phase 22.6 建立 → Phase 154 退役）**：`field_type=attachment` 不再允许新建；`/archive-forms/**/attachments` 的上传 / 列表 / 下载 / 删除端点已全部删除；存量字段由 `backend/scripts/remove_attachment_form_fields.py` 删除（默认 dry-run）。文件改走「上传文件建材料」（`POST /archives/{id}/entries/upload`）或替换（`POST /archive-entries/{id}/file`）。

**矩阵自动计算（Phase 22.6）**：`options.auto_compute=true` 时（表11/19），保存草稿由**服务端重算**——「合计」列 = 同行其余数值列之和；「%」列 = 同组主列（`X-%` ← `X-人数`/`X-学时`）÷「合计」×100（1 位小数）。用户只填基础数字；前端即时预览同规则，服务端为最终准。

**内容结构**（`archive_form_data.content`）：重复表类（`repeating`/`semester_table`）为 `{"rows": [{key: value}, ...]}`（行数上限 200）；矩阵（`matrix`）为 `{row_key__col_key: value}` 网格；其余为 `{key: value}`。服务端校验：草稿宽松（类型/选项），**提交严格**（必填完整，缺项在错误信息里点名）。

**提交前置放宽（Phase 18，对 §4.5c 的唯一口径变更）**：任务项提交时「**已有有效档案**」或「**已填写在线表单实例（内容非空）**」二者满足其一即可；走表单路径时按字段定义做严格校验。

**同档案其他表格实例（Phase 56「新增表格」→ **Phase 80 收口**）**：`GET /archive-forms/instances/{instance_id}/siblings`
返回**同一档案下本人**的全部在线表格实例（含当前这份），填报页据此把同一人的多张表并排展示。
**Phase 80 起：维护档案直接返回 `[]`** —— 材料化之后每份材料都是独立的一等实例，平铺会把
「之前材料」的表与数据混进当前材料页（Phase 56 遗迹）；**项目档案保持原口径**（仍返回全部实例）。
（前端同步：`FormFillView.loadCopies()` 对 `MAINTENANCE` 短路，且不显示「新增表格」按钮。）

### 2.14 Logs（4）

| 方法 | 路径 | 说明 | 权限 |
|---|---|---|---|
| GET | `/operation-logs` | 操作日志分页搜索 | `log:view` |
| GET | `/operation-logs/{log_id}` | 日志详情 | `log:view` |
| GET | `/login-logs` | 登录日志分页搜索 | `log:view` |
| GET | `/logs/export` | 导出日志 | `log:export` |

> **Phase 13 交付范围**：以上 4 个端点全部随 Phase 13 交付。日志查询不做行级数据范围过滤——查询范围由**后端按权限码决定**（`log:view` = 超管/学院/教研室管理员，`log:export` = 仅超管），**不向前端暴露 user_id 查询入口**；操作日志 `detail` 在**写入期**已脱敏（不含密码、令牌、文件绝对路径），查询与导出**共用同一个** `sanitize_detail`（大小写不敏感、递归剥离 password/passwd/token/secret/authorization/credential/cookie 片段）；导出为同步 xlsx（操作日志 + 登录日志双 sheet），**行数上限 5000 超限 400，生成超时 30s 与产物 20MB 双保护**。

### 2.15 System（4）

> **Phase 15 交付说明**：`GET/PUT /system/configs` 与 `PUT /system/configs/{config_key}` 已随 Phase 15 交付（`system:config` 仅超管；未知键 404 阻断敏感值入库；批量更新事务整体成功才提交）；`GET /system/health` 自 Phase 1 起可用。

| 方法 | 路径 | 说明 | 权限 |
|---|---|---|---|
| GET | `/system/configs` | 分组配置列表 | `system:config` |
| PUT | `/system/configs/{config_key}` | 修改单项配置 | `system:config` |
| PUT | `/system/configs` | 事务批量修改配置 | `system:config` |
| GET | `/system/health` | 存活/就绪摘要 | 匿名受限信息 |

### 2.16 Academic Years（5）

学年是档案年度的唯一基准；`{year}` 路径参数为学年起始年。

| 方法 | 路径 | 说明 | 权限 |
|---|---|---|---|
| GET | `/academic-years` | 学年列表，含 `is_current` 与**学期截止配置**（`term1_deadline`/`term2_deadline`） | 已认证 |
| POST | `/academic-years` | 创建学年（可指定学期截止，缺省写默认值） | `system:config` |
| PUT | `/academic-years/{year}` | 编辑展示名、起止日期、**学期截止**、启用/禁用 | `system:config` |
| PATCH | `/academic-years/{year}/current` | 设为当前学年（事务内切换唯一标记） | `system:config` |
| DELETE | `/academic-years/{year}` | 删除无任何引用的学年 | `system:config` |

约束：被年度要求、任务或档案引用的学年只能禁用不能删除；切换当前学年必须在一个事务内完成。

### 2.17 Notifications（5，Phase 16.6 提醒/催办）

站内通知。前四个端点都是**个人资源**：服务层强制 `user_id = 当前用户`，**不设权限码**（与 `/auth/me` 同类，仅需认证）；`/notifications/remind` 是管理动作，复用 `task:manage`。

| 方法 | 路径 | 说明 | 权限 |
|---|---|---|---|
| GET | `/notifications` | 我的通知分页（`is_read` 可选过滤、按下发顺序倒序） | 已认证（限本人） |
| GET | `/notifications/unread-count` | 未读数与按类型分布（含 `review_pending` 待办数） | 已认证（限本人） |
| POST | `/notifications/{id}/read` | 标记单条已读（非本人记录返回 404） | 已认证（限本人） |
| POST | `/notifications/read-all` | 全部标记已读，返回受影响条数 | 已认证（限本人） |
| POST | `/notifications/remind` | **手动催办**：对指定任务项向其负责人发提醒（同一天同一项幂等） | `task:manage` |

通知类型：`item_due`（临近截止，按 `notify.due_reminder_days` 逐档提醒）、`item_overdue`（逾期）、`item_rejected`（审核退回）、`review_pending`（提交待审核，通知范围覆盖的审核人）、`manual_remind`（管理员手动催办）。

### 2.18 Review Grants（7，Phase 23 阶段二 审核授权）

审核授权（`review_grant` 表，第 29 表）独立于数据范围，决定「这件事该由谁审」。查看 `review:grant:view`；建/改/撤 `review:grant:manage`（**仅超级管理员**，服务层 `_ensure_super_admin` 强制）。非超管调用列表只返回**自己**的授权。设计见 [phase23-stage2-review-grant.md](phase23-stage2-review-grant.md)。

| 方法 | 路径 | 说明 | 权限 |
|---|---|---|---|
| GET | `/review-grants` | 授权列表（非超管只见自己） | `review:grant:view` |
| POST | `/review-grants` | 新增授权（同人同组织同对象唯一；有效期自洽） | `review:grant:manage` |
| PUT | `/review-grants/{grant_id}` | 修改授权（开关/有效期/状态/备注） | `review:grant:manage` |
| DELETE | `/review-grants/{grant_id}` | 撤销授权（软删 + 审计） | `review:grant:manage` |
| GET | `/review-grants/mine` | 我的审核范围（超管看全局） | `review:grant:view` |
| GET | `/review-grants/resolve` | 按提交人层级解析审核方与审核人（排查用） | `review:grant:view` |
| GET | `/review-grants/health` | 审核链体检：缺审核人的组织清单 | `review:grant:view` |

解析规则（`resolve_reviewers`）：教师→教研室、教研室管理员→学院、学院管理员→超管池、超管免审；命中后剔除提交人与负责人（禁自审）；节点未配审核人 → 超管兜底 + `review_chain_missing` 告警（绝不静默丢件）。`ReviewTargetType`（TASK_ITEM/ARCHIVE/BOTH）区分审核对象。

### 2.19 Maintenance（52，Phase 24 教师档案维护链路 + Phase 34–51 项目档案 + Phase 69 + Phase 87）

> 下表只列 **Phase 24 教师维护链路**的 19 条；项目档案端点（Phase 34–51）见
> [phase36-project-archive.md](phase36-project-archive.md) §接口清单，Phase 69 字段级配置见 §2.19b。

教师档案维护链路：`form_entry`（表库词条）／`task_batch`（学院任务）→ `department_task`（教研室任务）
→ `maintenance_assignment`（教师维护配置）→ `maintenance_item`（年度记录）→ `archive`（逻辑档案）。
设计见 [maintenance-chain.md](maintenance-chain.md) 与 [phase64-maintenance-archive-rework.md](phase64-maintenance-archive-rework.md)，
表结构见 [database.md](database.md) §3.33–3.38。
**边界**：该链路**不写** `archive_annual_task` / `archive_annual_task_item`，不接完成率与任务统计（D4）。
**Phase 64 起维护档案不再走审核**：权限只负责编辑能力，所有修改写审计日志并生成 `archive_revision`；
`review_grant` / `review_kind` 不再参与维护档案判定（项目档案审核保持不动，只做隔离）。

| 方法 | 路径 | 说明 | 权限 |
|---|---|---|---|
| GET | `/maintenance/form-entries` | 表库词条列表（keyword / active_only，分页 ≤100） | `form_entry:view` |
| POST | `/maintenance/form-entries` | 新增词条（仅超级管理员） | `form_entry:manage` |
| PUT | `/maintenance/form-entries/{entry_id}` | 编辑词条（仅超管） | `form_entry:manage` |
| DELETE | `/maintenance/form-entries/{entry_id}` | 停用词条（软删，仅超管） | `form_entry:manage` |
| POST | `/maintenance/batches` | 新建学院任务（year 存学年起始年，term 0/1/2） | `maintenance:batch:publish` |
| GET | `/maintenance/batches` | 学院任务列表（非超管强制收敛到本人 `college_id`） | `maintenance:batch:view` |
| POST | `/maintenance/batches/{batch_id}/publish` | 发布学院任务：按 `department_ids` 下发教研室（幂等，不可越学院） | `maintenance:batch:publish` |
| GET | `/maintenance/batches/{batch_id}/progress` | 批次进度（教研室维度计数，仅本链路口径） | `maintenance:batch:view` |
| PATCH | `/maintenance/batches/{batch_id}` | 修改未发布/未关闭的批次 | `maintenance:batch:publish` |
| GET | `/maintenance/department-tasks` | 教研室任务列表（按 `department_id` / `college_id` 收敛） | `department_task:view` |
| POST | `/maintenance/department-tasks/{task_id}/accept` | 教研室接受任务（记录 `accepted_at`/`accepted_by`） | `department_task:view` |
| GET | `/maintenance/department-tasks/{task_id}/progress` | 教研室进度（`total_items`/`done_items`/`pending_items`） | `department_task:view` |
| POST | `/maintenance/assignments` | 新增教师维护配置（批量，同配置幂等，发「新增维护项」通知） | `maintenance:assign` |
| GET | `/maintenance/assignments` | 维护配置列表（教研室管理员强制收敛到本人教研室） | `maintenance:view_department` |
| PUT | `/maintenance/assignments/{assignment_id}` | 改配置（期限/份数/启用期/状态）；**改截止日期一律给该材料的教师发通知**（Phase 90 §2.10-A：不再要求「已提交过内容」） | `maintenance:configure` |
| GET | `/maintenance/mine` | **我的维护项**（严格按 `principal.user_id`，不越权） | `maintenance:self:view` |
| GET | `/maintenance/summary` | 我的维护汇总（待办/即将到期/已完成计数） | `maintenance:self:view` |
| GET | `/maintenance/items/{item_id}` | 维护项详情（本人 / 同教研室 / 超管可读） | `maintenance:self:view` |
| POST | `/maintenance/items/{item_id}/submit` | 确认年度记录（`draft → finalized`），生成 revision + PDF，**不进审核** | `maintenance:self:submit` |
| POST | `/maintenance/items/{item_id}/ensure-archive` | **Phase 87 §2.5 孤儿补建**（幂等）：`archive_id` 为空的历史维护项按需补建档案（复用 `get_or_create_archive_series`，靠 `series_key` 去重，连调两次只建一条）；有表项同时补 `form_instance_id`。返回 `{archive_id, form_instance_id, created}`；`cancelled` → 400 | `maintenance:self:edit`（`_self_edit`） |

**Phase 87 §2.1 立项人（发起人）**：`MaintenanceItemRead` 与 `MaintenanceAssignmentRow` 各新增
`initiator_id` / `initiator_name` / `initiator_role`（供列表「立项人」列 + 角色标签），取值优先级 ——
**项目档案**（`archive.project_id` 指向批次）取 `task_batch.created_by`；其余维护档案取
`maintenance_assignment.created_by`；两处都取不到 → 字段为 `null`（前端显示「—」，**不做历史回填**）。
唯一真源 = `maintenance_chain_service.build_initiator_sources`（纯函数），姓名 / 角色**批量解析、无 N+1**。
「要求（`required`）」字段**保留**，只是前端不再有该列。

数据范围全部**后端强制**：`_assert_batch_scope`（超管放行，其余必须 `batch.college_id == principal.college_id`）；
教研室任务与配置按 `department_id` 收敛；教师查看/提交维护项经 `_load_mine` 校验 `item.user_id == principal.user_id`。
年度记录状态机 `draft → finalized`（作废 → `cancelled`，可撤销取消；**Phase 68 起不再有 `locked`** ——
确认只是状态标记、随时可继续编辑，详见 [phase68-maintenance-unlock-and-entry-attachments.md](phase68-maintenance-unlock-and-entry-attachments.md)）；
「即将到期」是派生字段（`is_due_soon`/`is_overdue`，deadline ±7 天）**不落库**。

#### 2.19b 项目档案字段级配置（Phase 69）

学院下发项目时**逐字段**记录来源，教研室只能补学院没设的字段 —— 不再有「整页一把锁」。
设计见 [phase69-project-dispatch-field-config.md](phase69-project-dispatch-field-config.md)，
真源落在 `archive.config_json`（表结构见 [database.md](database.md) §3.14.1）。

| 方法 | 路径 | 说明 | 权限 |
|---|---|---|---|
| GET | `/maintenance/projects/{archive_id}/config` | 返回配置值 + 逐字段来源 `config_sources` + 8 个 `capabilities` + `config_status`；`form_items` / `member_ids` 实时聚合 | `maintenance:project:config` |
| PATCH | `/maintenance/projects/{archive_id}/config` | **只提交要改的字段**（`model_fields_set`）；写被锁字段 → **403 `forbidden`**；收尾委托 `configure_project` 生成成员与维护项（幂等）；**显式提交的 `deadline` 会写回 `TaskBatch.deadline`**、给**项目负责人**发通知、写审计 `config_deadline`（Phase 90 §2.10-B） | `maintenance:project:config` |
| POST | `/maintenance/projects/{archive_id}/config` | **保留的旧全量通道**（字段锁定校验已改为字段级来源，冲突时同样 403）；新前端一律走 PATCH | `maintenance:project:config` |

`capabilities` 八个位：`can_edit_mode` / `can_edit_category` / `can_edit_form_scope` /
`can_edit_form_assignment` / `can_edit_owner` / `can_edit_members` / `can_edit_deadline` / `can_edit_remark`。
两道闸门：①流程闸门 —— `submitted` / `reviewing` / `archived` 一律不可编辑；②来源闸门 ——
`COLLEGE` / `ADMIN` / `OVERRIDE` 锁死（超管与 `is_super` 放行），`DEPARTMENT` / `SYSTEM` 可覆盖。
**前端只按这些位显隐**，不判角色、不拼权限码。

`config_status`：`pending_config` → `configuring` → `configured`（负责人 + 表格范围齐全才置 `configured`）；
与流程维度 `project_status` 并列，**不参与** `_project_status()` 计算。
`SYSTEM` 来源的截止日期（学年周期推算）视为**未配置**，不算齐全。

**Phase 80 修正（锁定「该锁没锁」）**：`configure_project` 的闸门**触发条件**不再依赖业务对象是否存在 ——
`owner_user_id` 去掉「已有 OWNER 行」前置（**首次指定负责人**也要过闸门）、`deadline` 去掉
`project_batch` 存在性前置（batch 缺失视为「变化」）、`form_ids` 补「batch 缺失但来源已锁且**显式带了表格范围**」的
来源闸门。判据 / 放行集合 / 闸门本体**未改**；三个触发条件抽为纯函数
`_owner_value_changed` / `_deadline_value_changed` / `_form_scope_needs_gate`
（详见 [phase80-project-scope-lock-and-deadline.md](phase80-project-scope-lock-and-deadline.md) §2.2）。
另：`POST /maintenance/projects`（新建 / 下发）把 `form_ids` 收紧为**长度 0 或 1** ——
`len(form_ids) > 1` → **400**「一个项目档案只能配置一张表格」；`FORM_ONLY` 且 `form_ids` 为空 → **400**
「在线填表模式必须选择一张表格」（`FORM_AND_ATTACHMENT` 仍允许先建项目、由教研室在「项目配置」选表）。

### 2.20 Archive Entries（20，Phase 64 维护档案年度记录与内容版本；**Phase 72 材料化 / Phase 73 材料列表 / Phase 75 删历史记录 / Phase 77 默认截止日期 / Phase 88 上传即建材料 / Phase 154 材料模型收敛 / Phase 155 文件材料在线预览**）

**一个逻辑档案（`archive`）包含多份材料（`maintenance_item`），每份材料包含多个内容版本（`archive_revision`）。**
设计见 [phase64-maintenance-archive-rework.md](phase64-maintenance-archive-rework.md)、
[phase72-maintenance-material-model.md](phase72-maintenance-material-model.md)。

| 方法 | 路径 | 说明 | 权限 |
|---|---|---|---|
| GET | `/archives/{archive_id}/entries` | 材料列表（含 `title`/`entry_no`/`submit_count`/`readonly_reason`/能力位）。**Phase 91 §2.3/§2.4：`entry_no` 提前到首次落内容即生成（幂等）；`submitted_by`/`submitted_by_name` 未提交时回落材料归属人；新增 `member_id`/`member_name`/`member_status`（协作人状态，维护档案无成员 → 全 null）**。**Phase 92 §D：项目档案（PROJECT）的 `can_submit` / `can_finalize` 恒 false**（材料级提交不提供，闸门同 `/submit` 的 400）；`can_edit` 不受影响 | `archive:view` |
| POST | `/archives/{archive_id}/entries` | **新增一份材料**（**Phase 72：每次新建**，不再按 year/term/form 幂等取旧；不新建 archive；有表时新开一份独立实例）。**Phase 74：路由依赖由 `_entry_add_checker`（仅 configure/override）改挂 `_entry_write_checker`（`maintenance:self:edit` / `configure` / `override` 任一），负责人本人不再在路由层被 403**；终判由服务层 `can_add_entry()` 做。**Phase 76 §2.4：`form_id` 缺省时取该档案**配置的那张表**（维护档案 `series_key` 的 `:form=N`；一个档案只配一张）；无配置表 → **400**（不再静默建成「仅附件材料」）。**Phase 77 §2.1：`deadline` 留空 → 兜底该档案学年结束日（`year or archive.year`）；学年未配置 / 缺结束日期 → 400** | `maintenance:self:edit` / `maintenance:configure` / `maintenance:override`（**Phase 74 放开**）。⚠️ **Phase 92 §D 再反转 Phase 88 §2.4 那次放宽**：本端点只建**表绑型**材料，解析顺序 = 维护 `series_key` → 项目档案 `task_batch.form_ids[0]` → 档案既有实例（`_resolve_archive_form_id`）；都取不到 → **400「该档案未配置表格」**；**项目档案（PROJECT）从此可用本端点**，材料归属 = **操作人本人**（协作人各加自己的、管理员归管理员；维护档案缺省仍归负责人）；仅附件档案的「上传文件」走下条 `entries/upload` |
| POST | `/archives/{archive_id}/entries/upload` | **Phase 88 新增：上传即建材料**（multipart：`file` 必填 + `title` 可空 + `owner_user_id` 可空）—— 一次调用 = 建一份 `form_id=NULL` 的「仅附件材料」（`maintenance_item`）+ 挂附件（`archive_form_attachment.maintenance_item_id`）+ 落一条 revision；**仅附件 / 无表档案的「上传文件」入口走这里**；**每次调用新建一条材料、不做幂等合并**（材料条数随上传次数增长是预期行为）。**Phase 88 §2.3：项目档案（`PROJECT`）也支持**（只读 + 上传），闸门由 `is_maintenance_archive` 放宽为 `supports_material_chain`（维护档案 ∪ 项目档案）；项目档案写权 = `is_archive_member`（OWNER / CONTRIBUTOR） | `maintenance:self:edit` / `maintenance:configure` / `maintenance:override`（服务层按 `supports_material_chain` + 成员身份判）。**Phase 88 §2.6：`owner_user_id` = 管理员「代该负责人上传」** —— 材料归属**该负责人**（`maintenance_item.user_id`），附件 `uploader_id` 仍记**实际操作人**（管理员），管理员可改可删但**不改变归属**；传值者**非管理员 → 403**（否则任何教师都能把材料塞到别人名下）；缺省 = 谁上传谁的材料 |
| POST | `/archives/{archive_id}/entries/ensure` | **幂等补建**当前材料（补 `form_instance` + 初始 revision）；无创建权时只读返回、**不报错**。**Phase 77 §2.1：同口径兜底 `deadline`，但取不到时宽松（`deadline=None` + warning，**绝不 400**，不阻断打开详情）** | `maintenance:self:edit` / `maintenance:configure` / `maintenance:override`（创建权服务层判） |
| GET | `/archive-entries/{entry_id}` | 材料详情（含当前 revision / PDF / `readonly_reason`） | `archive:view` |
| PUT | `/archive-entries/{entry_id}` | **直接保存**（不进审核，生成新 revision；**Phase 72：不出 PDF**） | 材料负责人 / `maintenance:self:edit` / `maintenance:override` / `maintenance:configure` / 超管 |
| PATCH | `/archive-entries/{entry_id}` | **Phase 73 新增：修改信息** —— 只改 `title`（材料名），**不生成 revision、不出 PDF**；写审计 | 同保存的编辑闸门（Phase 73 状态矩阵）；**Phase 81：归档 + 非超管/非「修改中」申请人 → 403** |
| DELETE | `/archive-entries/{entry_id}` | **Phase 73 新增：删除材料（真删，不可恢复）** —— 级联删 revision / 附件 / 归档 PDF / 表单数据 / 实例 / `maintenance_item`，物理文件事务后删；二次确认 + 审计。**Phase 74：材料列表行内「删除」入口重新上线**（按行 `can_delete` 显隐，二次确认后调用；接口与权限口径不变） | **Phase 73 §5.4**：未归档 → 本人或管理员；已归档 → 仅 `maintenance:override` / `maintenance:configure` / 超管（负责人只读不能删） |
| POST | `/archive-entries/{entry_id}/submit` | **Phase 72 新增：提交材料** —— 落 `change_type='submit'` 版本 + **生成一份归档 PDF**，可多次提交；`title` 可留空（后端自动命名 `表名-工号-yyyyMMdd-HHmm` 并生成 `entry_no`）。**Phase 92 §D：项目档案（PROJECT）的材料 → 400「项目档案的材料由负责人整档提交，不能单独提交」**（整档提交由负责人走 `POST /archives/{id}/submit`，闸门 = 协作人全 ready） | 同保存（截止后本人被拒：`deadline_passed`） |
| POST | `/archive-entries/{entry_id}/finalize` | 确认（Phase 72 起为 `submit` 的兼容别名：同样落 submit 版本 + PDF；**Phase 92 §D：对 PROJECT 同一 400 闸**） | 同上 |
| POST | `/archive-entries/{entry_id}/cancel` | 作废材料（`draft/finalized → cancelled`；负责人仅限 `draft`；**只改状态、不写 revision**） | 同上（状态细分在服务层） |
| POST | `/archive-entries/{entry_id}/reopen` | **撤销取消**（Phase 68：只剩 `cancelled → draft`） | `maintenance:override` / `maintenance:configure` / 超管 |
| GET | `/archive-entries/{entry_id}/revisions` | 历史版本列表（`change_type` 含 `submit`） | `archive:view` |
| GET | `/archive-entries/{entry_id}/revisions/{revision_id}` | 单个历史版本（含 content / 附件快照） | `archive:view` |
| POST | `/archive-entries/{entry_id}/revisions/{revision_id}/restore` | 回退（**新增** revision，不删历史） | 可写；**Phase 81：归档态限超管 /「修改中」申请人** |
| DELETE | `/archive-entries/{entry_id}/revisions/{revision_id}` | **Phase 75 §2.5 新增：删除某条历史记录** —— **仅非当前版本**可删（当前版本 = 该材料最新 `revision_no`；要删先回退）；连同其 `pdf_version_id` 对应的 `archive_version` + `archive_file` + 物理文件一并删（两处外键均 `ondelete="SET NULL"` → **无「解链」分支**）；**强制审计** `delete_entry_revision` | **同材料删除口径**：未归档 → 本人 / 管理员；已归档 → 教研 / 学院 / 超管（**Phase 81：属「删除类」，口径不变**） |
| GET | `/archive-entries/{entry_id}/material-file` | 文件材料正文（`inline=true` 预览 / 默认下载）；仅 `form_id IS NULL`。**返回原件**：`application/octet-stream` + `attachment`（或 `inline`）+ 原文件名。**Phase 155 起在线预览改走下一条，本端点只负责下载** | `can_read_entry` |
| GET | `/archive-entries/{entry_id}/material-preview` | **Phase 155 新增：文件材料在线预览（返回 PDF）** —— 把该材料唯一的正文文件转成 PDF：原始 `.pdf` 校验后直传；Office / 图片 / 文本经 `conversion_engine` 转换；其它类型 **415** `FILE_TYPE_NOT_ALLOWED`（「该文件类型不支持在线预览，请下载原件」）；在线表格材料 → **400**；无文件 → **404** `FILE_NOT_FOUND`；转换失败 → **422** `FILE_CONVERSION_FAILED`；超过 `MATERIAL_PREVIEW_MAX_PAGES`（默认 200）→ **422** `PREVIEW_TOO_MANY_PAGES`（「文件页数过多，请下载原件」）；输出过大 → **413** `FILE_TOO_LARGE`。响应 `application/pdf` + `inline; filename*=UTF-8''<材料名>.pdf` + `Cache-Control: private, no-store`。**不产生任何持久化 PDF**，只进 Redis 缓存（24h，key 覆盖 attachment id + 内容快照）。设计见 [phase155-material-preview.md](phase155-material-preview.md) | `can_read_entry`（与上一条同源） |
| POST | `/archive-entries/{entry_id}/file` | 替换文件材料正文（multipart `file`，可选 `title`）；旧 active 软删 + 新 revision | 可写；审核中 / 归档写闸同保存 |

语义铁律（Phase 72 更新，Phase 73 增补）：`PUT` 是**保存**（只落版本、不出 PDF）；`POST .../submit` 是**提交**
（落 submit 版本 + 归档 PDF，可多次）；`restore` 是回退不是删除历史；
文件材料正文不再单独删除（替换 = 旧行软删），而 `DELETE /archive-entries/{id}`（Phase 73）
是材料**真删**（级联物理删，不可恢复）；`DELETE /archive-entries/{entry_id}/revisions/{revision_id}`（Phase 75 §2.5）是**删单条历史记录**（仅非当前版本；连同该版本归档 PDF / 物理文件，不可恢复）；**新增材料不会创建新 archive**
（不同年 = 不同档案，由 `series_key` 带 year 保证）。**Phase 77 §2.1：新增 / 补建材料会兜底「该档案学年」的结束日作为 `deadline`** —— 新增**严格**（学年未配 / 缺结束日 → 400），补建**宽松**（允许 `None` + warning，不阻断打开详情）；`deadline=NULL` 的材料**不进逾期扫描**（永不逾期 / 永不自动提交）。
附件列表一律过滤 `deleted_at IS NULL`。

**能力字段（Phase 65，Phase 68/72/73/74 调整语义）**：材料列表 / 详情每条记录返回
`can_edit` / `can_rename`（**Phase 81 新增**）/ `can_submit` / `can_finalize` / `can_cancel` /
`can_reopen` / `can_restore` / `can_manage_attachments`（兼容位，已无 UI 消费点）/ `can_delete`（Phase 73 新增）/
`attachment_count`（Phase 74 新增，展开行用，单条 grouped 查询回填、无 N+1）与 `readonly_reason`；
`ensure` 额外返回档案级 `can_add_entry`。

**`can_add_entry`（Phase 74 口径变更；Phase 126 再调）**：原仅 `maintenance:configure|override|超管` 为真；
**Phase 74 起放开到负责人本人**；**Phase 126 §1.1 起 `archived`（已归档）对管理员放开** ——
判据 = `维护档案 AND status ∈ {draft, archived} AND lifecycle_status=active`：
`archived` → 仅管理员；`draft` → 管理员 或（负责人本人 AND 未过截止 `deadline IS NULL OR >= 今天`）。
**`void` / `submitted` / `rejected` 对所有人（含超管）一律拒**；负责人**仅 `draft`**。
该函数是**唯一真源**，路由依赖、服务层（`add_archive_entry` / `upload_archive_entry_with_file`）、
能力位三处共用；**只改一处会出现「按钮能点但 403」或「按钮不显示但接口能调」**。
（Phase 126 §1.2 附带：上传建材料的**首附件**改走无闸门的 `register_entry_attachment`，
不再经带 Phase 81 归档写闸的 `upload_entry_attachment` —— 该闸仍守「既有归档产物」的行内附件上传。
见 [decisions/DR-007-admin-add-material-on-archived-archive.md](decisions/DR-007-admin-add-material-on-archived-archive.md)。）
前端**只按这些字段**决定按钮显隐与只读文案，不再用角色名或多个权限码拼判断
（口径见 [phase65-teacher-permission-rework.md](phase65-teacher-permission-rework.md) §7）。

**`readonly_reason`（Phase 71/72/73）**：可编辑时为 `null`；只读时后端下发枚举，前端只渲染不推断 ——
`task_item_locked`（项目任务环节锁定）/ `maintenance_cancelled`（材料已作废）/ `maintenance_archived`
（**Phase 73 新增：材料所属档案已归档，负责人只读**；**Phase 78 §2.3 起**教研 / 学院 / 超管**可直接改**
且改完走审核）/ `archive_status`（项目或手工档案的状态闸门）。
（`deadline_passed` 在 Phase 72 引入；**Phase 73 起不再产生**——编辑闸门改按档案归档状态判，见下表。）

Phase 73 语义变化（[phase73-maintenance-material-list.md](phase73-maintenance-material-list.md) §5，
**替换 Phase 72 §6.4 的截止时间口径**；下表按**Phase 78** 更新「已归档」列）：

| 字段 | 口径（按 `archive.status` 判） |
|---|---|
| `can_edit` | **未归档（draft）** → 材料负责人可编辑（`draft`/`finalized` 均可，提交了也能改）；**已归档（archived）** → 超管 /「修改中」申请人 / 教研 / 学院管理员可编辑（**Phase 78 §2.3 (B)：点「修改」直接改，首次保存进「修改中」，提交走 `amend-submit` 审核**，不再要求先「申请修改」） |
| `can_submit` | 未归档 → 负责人可提交；**已归档 → 恒 `false`**（Phase 78 §8.2-2：材料级提交对**非超管**一律 **403**；**Phase 83 起**改动走**填报页**唯一入口「提交审核」（能力位 `can_submit_amend`），超管沿用免审口径） |
| `can_restore` / `can_manage_attachments`（兼容位） | 未归档 / 超管 /「修改中」申请人 → 照常；**已归档且未进「修改中」的管理员 → `false`**（Phase 78 §8.2-4：回退 / 附件管理会改内容，不得绕过审核）；Phase 154 起 `can_manage_attachments` 已无 UI 消费点 |
| `can_rename` | **Phase 81 新增**：未归档 / 超管 /「修改中」申请人 → 可改名；**已归档且未进「修改中」（含管理员）→ 恒 `false`** —— 归档 PDF 在提交那刻已烙入材料名，改名属「编辑类写入」，须先进「修改中」（与 `can_edit` **解耦**） |
| `can_delete` | **Phase 97 §3.1 取代**：等值 `delete_mode != 'deny'`（超管跨院直删 / 学院本院直删 / 教研本院本室走审核 / 教师 `deny`）—— 矩阵与审核链见文末「Phase 97 增量」 |
| **编辑闸门** | **由档案归档状态决定**（替换 Phase 72 的截止时间判法）；截止时间只影响自动提交时机 |

**Phase 74 小结**（[phase74-maintenance-detail-rework.md](phase74-maintenance-detail-rework.md)）：
① `ArchiveDetail` 增 `deadline` + `can_add_entry`；② 材料列表行项增 `attachment_count`；
③ `POST /archives/{id}/entries` 路由依赖放开（见上表）；④ `DELETE /archive-entries/{id}`
权限口径**已于 Phase 73 达成**，本轮不改（前端重新挂回入口）。**无迁移、无权限码变更。**

**Phase 76 小结**（[phase76-material-list-and-config-form.md](phase76-material-list-and-config-form.md)）：
① `ArchiveDetail` 增 `can_attempt_submit_maintenance` + `has_form`，**移除** P75 的 `can_submit_maintenance`（从未装配）；
② `POST /archives/{id}/entries` 的 `form_id` 缺省取配置表，无表 → 400；
③ 三布尔前置仍留在**提交时**校验。**无迁移、无权限码变更。**

**Phase 78 小结**（[phase78-archived-maintenance-visibility-and-amend.md](phase78-archived-maintenance-visibility-and-amend.md)）：
① `/maintenance/mine` item 与 `FormInstanceRead` 增 `archive_status`（维护档案按 `archive.status` **分流**：
`draft` → 「我维护中的档案」、`archived` → 「已归档」，**只出现一处**）；
② 材料「预览」改走**既有** `POST /archive-versions/{id}/preview-ticket`（内联不落盘），`GET .../download` 不变；
③ 归档 + 管理员开放 `can_edit`（**只此一条路**），首次保存置 `ARCHIVE_AMEND_DRAFT`，
`POST /archives/{id}/amend-submit` **路由放行维护管理员**，审核通过由
`finalize_pending_entries_for_amend()` 补 `submit` 版本 + 归档 PDF（旧版本保留）；
④ `POST /archive-entries/{id}/submit` **归档 + 非超管 → 403**，`can_submit` / `can_restore` / `can_manage_attachments`（兼容位）同步关闭（见上表）。**无迁移、无权限码变更。**

**Phase 81 小结**（[phase81-archived-write-endpoint-guard.md](phase81-archived-write-endpoint-guard.md)）：
**归档态「编辑类写入」在服务层补闸**（Phase 78 §8.4 遗留）——
`POST /archive-entries/{id}/revisions/{rid}/restore`、`POST /archive-entries/{id}/file`、
`PATCH /archive-entries/{id}`（改名）三处在归档下对
**非超管、非「修改中」申请人**一律 **403**（文案按编辑权分流：管理员指路「修改」流程、负责人告知联系管理员）；
材料列表增 `can_rename` 能力位（见上表）；**不改**「删除类」
（`DELETE /archive-entries/{id}` 与 `DELETE .../revisions/{rid}` —— 二者由 `can_delete` 统管，
是 Phase 73 §5.4 的既定口径，未被 Phase 78 波及）。**无迁移、无权限码变更。**

**Phase 83 小结**（[phase83-amend-submit-in-form.md](phase83-amend-submit-in-form.md)）：
归档后修改的**提交入口统一迁到填报页**（维护 / 项目共用），**详情页不再提供「提交修改」**：
① `POST /archives/{id}/amend-submit` 先校验**申请人本人**（否则 **403**「只有修改申请人可以提交审核」），
并支持**无审核人免审直通**（写出 `submit` 版本 + 归档 PDF → `status='archived'`、`review_kind=None`）；
② 响应体由 `ArchiveDetail` 改为 `ArchiveAmendSubmitResult { archive, approved }`
（`approved=true` = 免审已生效 / `false` = 已送审）；
③ **新增能力位 `can_submit_amend`**（`ArchiveDetail` 与 `FormInstanceRead` 均下发，
单一真源 `archive_service.can_submit_amend`）—— 前端**只按此位显隐**，
不再按 `review_kind` 自拼（旧写法**只看状态不看人**，非申请人点了必 403）；
④ 材料级提交 403 文案由「请在档案详情点『提交修改』」改为「请回到填报页点『提交审核』」。
**§1.1 初稿误诊已更正**：403 根因**不是** `_reject_maintenance_review`（它已收窄且抛 400），
而是**能力位缺失** + 前端吞掉 403 原文。**无迁移、无权限码变更。**

**维护档案不再生成手工文件版本**：`POST /archives/{id}/versions` 对
`archive_type=MAINTENANCE` 的档案（含 `series_key` 命中维护系列）一律 400 ——
`archive_version` 只接受**系统生成的 PDF**；非表格文件（Word / Excel / PDF / 图片 / 压缩包）
走「上传文件建材料」（`POST /archives/{id}/entries/upload`）或替换（`POST /archive-entries/{id}/file`）。

### 2.21 Archive Revisions（4，Phase 93 项目档案「历史记录」= 档案级内容版本）

> 设计见 [phase93-project-archive-revision-history.md](phase93-project-archive-revision-history.md)。
> **复用既有 `archive_revision` 表**（`maintenance_item_id` 可空），**无迁移、不新建表**。
>
> **粒度**：一次保存 / 提交 / 回退 / 附件增删 = **一条档案级 revision**（`maintenance_item_id = NULL`），
> `content_json` = 该档案**全部实例内容的聚合** `{ "<form_instance_id>": {…} }` ——
> 整档聚合才能让回退**原子**（一次写回全部实例）；维护档案仍走**材料维度**（`maintenance_item_id` 非空），
> 两者**共用同一张表、同一套回退 / 删除语义**，但**各自独立计数** `revision_no`。
>
> **写入点（仅 `archive_type=PROJECT`）**：保存草稿 → `save`；整档提交 → `submit`
> （`pdf_version_id` 指向 `archive.current_version_id`）；回退 → `restore`；附件增删 → `attachment`。
> 维护档案的材料级附件仍走材料维度，**不受影响**。

| 方法 | 路径 | 说明 | 权限 |
|---|---|---|---|
| GET | `/archives/{archive_id}/archive-revisions` | 档案级历史版本列表（版本号倒序；每行带 `is_current` / `has_content` / `attachment_count`）；响应含能力位 `can_restore` / `can_delete`（前端只读位、不重算） | `archive:view` + 服务层读权（**预览 = 可读即可**：成员 ∪ 负责人 / 上传人 ∪ 管理档 ∪ 超管；越权 → 403 `DATA_SCOPE_DENIED`） |
| GET | `/archives/{archive_id}/archive-revisions/{revision_id}` | 单个档案级版本（含**聚合内容** `content` + 附件清单快照 `attachments`）—— 供**字段级预览**（前端按实例分段渲染，**不走 preview-ticket**） | 同上（读权）；材料维度的行（`maintenance_item_id` 非空）→ **404 `VERSION_NOT_FOUND`** |
| POST | `/archives/{archive_id}/archive-revisions/{revision_id}/restore` | **整档回退**：把聚合快照逐实例写回材料，并**新增**一条 `restore`（内容 = 被恢复版本）—— **不覆盖、不删历史**（`v1→v2→v3`，恢复 v1 → 新增 v4）。**只改内容**：不回滚附件清单、**不动归档 PDF**（新 PDF 仍由「提交」生成）；写 `operation_log`（detail 带 `revision_id` / `revision_no` / `new_revision_no` / `instances_restored`） | 路由层 `_rev_write_checker`（`maintenance:override` / `configure` / `project:dispatch` / `archive:update` 任一）；**终判 = 服务层 `can_administer_project_revision`**（超管 / 学院直通；教研须本组织范围且归档后须「修改中」`ARCHIVE_AMEND_DRAFT`；**教师只读 → 403**）。维护档案 → **400**「按材料维度回退」 |
| DELETE | `/archives/{archive_id}/archive-revisions/{revision_id}` | 删除一条**非当前版本**的档案级历史记录；**当前版本（最大 `revision_no`）→ 400**「当前版本不能删除」明确文案（**不是撞外键**）。该版本 `pdf_version_id` 指向的归档 PDF / 文件版本**保留不动**（「归档文件」是另一条链）；强制审计 `delete_archive_revision` | 同 restore |

**Phase 93 口径要点**：
① **存量不回填**（用户拍板）—— 老项目档案历史为空，前端空态显示「历史记录自 2026-10-08 起产生」；
② 「归档文件」页签（`archive_version`）**保留不动**：文件版本 ≠ 内容版本，两条链并存；
③ 整档提交闸门（协作人全 ready）**未动**；材料级提交对 PROJECT 仍恒 400（Phase 92 §D）。

### 2.22 Uploads（1，Phase 116-(b) 上传策略下发）

> **为什么有这条端点**：扩展名白名单与大小上限**只应有一个真源**（后端配置 / 代码常量）。
> 前端曾各持一份 **11 项编译期快照**做预检；后端白名单一改（Phase 116 A1：11 → 13 项，
> 含 `.gif` / `.jpeg`）就产生**假拒绝** —— 后端本来接受的文件被挡在浏览器里。
> 本端点把判据**按入口下发**，前端取到后即可「与后端同一份」地做预检与 `accept`。
>
> **权限口径**：**登录即可读** —— 形态与 `GET /system/password-policy` 相同
> （先例已在仓，**不是新权限决策**）。**按入口返回**：将来若 Q1b 定「栏目约束材料链」，
> **只改取值、形状不变**。
>
> **前端取不到时一律从宽**（网络 / 权限失败）：不设扩展名过滤（不写 `accept`）、
> 不判扩展名，由服务端做最终准 —— 前端**不得比后端严**（消费侧宽）。

| 方法 | 路径 | 说明 | 权限 |
|---|---|---|---|
| GET | `/uploads/policy` | 按入口返回该入口**真正使用**的上传判据：`?entry=` `material` / `attachment` / `amend` → `{allowed_extensions: [...], max_bytes: N}` | 已认证（登录即可读） |

**入口取值口径**（本批实值；`allowed_extensions` 已规范化为小写、带前导点、排序）：

| `entry` | 对应链 | `allowed_extensions` | `max_bytes` |
|---|---|---|---|
| `material` | `/archives/{id}/entries/upload`、`/archive-entries/{id}/file`（文件材料链，`form_attachment_service`） | 全局 `upload.allowed_extensions`（**13 项**） | `MAX_ATTACHMENT_BYTES` = **20MB**（代码常量，Q2 已裁定两层上限合理） |
| `attachment` | 兼容别名：当前没有独立的表单附件上传端点；与 `material` 同一判据 | 同上 | 同上 |
| `amend` | `POST /archives/{id}/amend-request`（`archive_service.request_amend` → `file_service.store_upload`） | 全局 `upload.allowed_extensions` | 全局 `upload.max_file_size`（缺行回退 `settings.MAX_FILE_SIZE` = **100MB**） |

约束：未知 `entry` → **400 `INVALID_PARAMETER`**（不是 422 —— 走仓内统一错误信封）。

**本批未接线**（边界，非遗漏）：栏目收窄（等 Q1b 拍板）、`ArchiveDetailDrawer` 那条链的前端取用。

## 3. 端点数量核算

> 统计口径：从实际路由表数「方法 × 路径」对，剔除 `/openapi.json`、`/docs`、`/docs/oauth2-redirect`、`/redoc`
> 与 `HEAD`/`OPTIONS`；下表按 `/api/v1/` 后第一段归属统计，各模块明细见 §2。
>
> **Phase 69 复核**：此前本表按「每阶段增量 +N」手工维护，实际已与路由表漂移（尤其 Maintenance 从未回填
> Phase 34–51 的项目档案端点）。本次按实测重算 —— **Phase 69 新增 2 条**
> （`GET/PATCH /maintenance/projects/{archive_id}/config`），Maintenance 实测 **51** 条。
> 复核脚本（无需连库）：设 `JWT_SECRET` / `DATABASE_URL` 后 `from app.main import app`，
> 遍历 `app.routes` 按 `path.split('/')[3]` 分组计数。
>
> **口径提醒**：本节按**路由段一等桶**统计（`/api/v1/archives/...` 全归「Archives」，含挂在 `/archives/{archive_id}/entries*` 的 3 条材料端点）；而 §2.7 / §2.20 括注里的数是**该节表格行数**，两者不同源、不必相等。Phase 75 后：Archives **32** / Archive Entries **14** / 合计 **258**。
>
> **Phase 87 复核（按上脚本实测重算）**：Maintenance **52**
> （+ `POST /maintenance/items/{item_id}/ensure-archive`）/ Archives **33** / Archive Entries **14** /
> **合计 262**。此前表内 Archives 停在 32、合计停在 259 —— Phase 82 的
> `DELETE /archives/{archive_id}/versions/{version_id}` 只加了合计、**未回填 Archives 行**，本轮一并纠正。
>
> **Phase 88 复核（按上脚本实测重算）**：Archives **34**（+ `POST /archives/{archive_id}/entries/upload`，
> 挂 `/archives/...` 故归 Archives 桶）/ Maintenance **52** / Archive Entries **14** / **合计 262**。
> ⚠️ **顺带修正 Phase 87 的合计笔误**：旧表各行为 `Archives 33` 时，逐行相加实为 **261**，
> 文档却写 `262`（多算 1）；本轮实测为 `Archives 34 + 其余 = 262`，即**总数未变、Archives 行 +1**，
> 文档现已与实测一致。
>
> **Phase 93 复核（按上脚本实测重算）**：Archives **38**（+4 条档案级内容版本端点，均在
> `/archives/{archive_id}/archive-revisions*` → 归 Archives 桶）/ Maintenance **52** /
> Archive Entries **14** / **合计 266**。
>
> **Phase 96 复核（按上脚本实测重算）**：Archives **39**（+ `POST /archives/{archive_id}/discard-draft`，
> 挂 `/archives/...` → 归 Archives 桶）/ Maintenance **52** / Archive Entries **14** / **合计 266**。
> ⚠️ **顺带纠正 Archive Forms 行**：旧表写 **22**，实测 `backend/app/api/v1/endpoints/forms.py`
> 共 **21** 条路由装饰器、上脚本按桶统计同为 **21** —— 旧行**多算 1**，本轮修正为 **21**。
> 故本轮 Archives 行 **+1** 与 Archive Forms 行 **−1** 相抵，**合计仍为 266**（与 Phase 93 实测一致）。
>
> **Phase 116-(b) 复核（按上脚本实测重算）**：本批 **+1** —— `GET /uploads/policy`
> （挂 `/uploads/...` → **Uploads** 桶，本表新增该行）。
> ⚠️ **顺带发现：本表在 Phase 96 之后已漂移** —— 旧合计写 **266**，实测 **272**：
> Maintenance **52 → 55**、Archives **39 → 41**、Archive Entries **14 → 15**；其余各桶与旧表一致。
> 本轮**按实测回填数字**（本表口径本就是「实测重算」），但**不逐行标注归属阶段** ——
> 缺逐阶段依据时不臆造归属。加上本批 +1，**合计 273**。
> 各桶实测值（本批改动前 = 272；末尾 uploads 为本批新增）：
> maintenance 55 / archives 41 / archive-forms 21 / archive-entries 15 / archive-tasks 15 /
> users 14 / archive-categories 13 / statistics 11 / archive-task-items 9 / review-grants 9 /
> colleges 7 / roles 7 / rooms 7 / system 6 / academic-years 5 / auth 5 / notifications 5 /
> annual-task-presets 4 / archive-versions 4 / dashboard 4 / departments 3 / files 3 / events 2 /
> operation-logs 2 / archive-attachments 1 / archive-responsibilities 1 / login-logs 1 / logs 1 /
> permissions 1 / **uploads 1（本批）**。
> **Phase 129 / DR-008（2026-10-16）**：归档件改为按当前内容即时渲染 → **Archive Forms +2**（`/pdf/render`、`/pdf/download`，均挂 `/archive-forms/...`）：archive-forms **21 → 23**、**合计 273 → 275**。
> **Phase 134（2026-10-16）**：历史版本预览改「按该版本内容快照即时渲染 PDF」→ **Archive Forms +1**（`GET /archive-forms/revisions/{revision_id}/pdf/render`）：archive-forms **23 → 24**、**合计 275 → 276**。

| 模块 | 数量 |
|---|---:|
| Maintenance（Phase 24 起，含 34–51 项目档案、Phase 69 字段级配置 2 条；Phase 87 +1 孤儿补建） | 55 |
| Archives（Phase 82 后：+整档提交 / +按材料附件 / +DELETE 删版本；**Phase 88 +1 upload**；**Phase 93 +4 archive-revisions**；**Phase 96 +1 discard-draft**） | **41** |
| Archive Forms（**Phase 129** +2：按实例渲染 `/pdf/render`、`/pdf/download`；**Phase 134** +1：历史版本渲染 `/revisions/{id}/pdf/render`） | **24** |
| Annual Tasks | 15 |
| Users | 14 |
| Archive Categories | 13 |
| Statistics | 11 |
| Archive Entries（Phase 64；Phase 73 +PATCH 修改信息 / +DELETE 真删；Phase 75 +DELETE 删历史记录；**Phase 88 的 upload 端点挂 `/archives/...` → 归 Archives 桶，不在此数**） | 15 |
| Archive Task Items | 9 |
| Review Grants | 9 |
| Organization（colleges 7 / rooms 7 / departments 3） | 17 |
| Roles（roles） | 7 |
| System | 6 |
| Auth | 5 |
| Academic Years | 5 |
| Notifications | 5 |
| Annual Task Presets | 4 |
| Versions（Archive Versions） | 4 |
| Dashboard | 4 |
| File Content and Conversion | 3 |
| Logs（operation-logs 2 / login-logs 1 / logs 1） | 4 |
| Events（SSE ticket / stream） | 2 |
| Permissions / Archive Responsibilities | 2 |
| Archive Attachments | 1 |
| **Uploads（Phase 116-(b) 上传策略下发）** | **1** |
| **合计** | **275** |

## 4. 关键请求与响应

### 4.1 登录

`POST /auth/login`

```json
{"username": "teacher01", "password": "********"}
```

`data`：

```json
{
  "access_token": "***",
  "token_type": "bearer",
  "expires_in": 1800,
  "user": {"id": 10, "username": "teacher01", "real_name": "张三"},
  "roles": ["TEACHER"],
  "permissions": ["archive:view", "archive:create"],
  "data_scope": "SELF"
}
```

Refresh Token 通过 `Set-Cookie` 返回，不出现在 JSON。

### 4.2 新建档案

`POST /archives`，`multipart/form-data`：

- `name`：档案名称
- `archive_no`：档案编号
- `category_id`：栏目
- `college_id`、`department_id`：组织
- `year`：年度
- `responsible_user_id`：负责人
- `task_item_id`：可选任务项
- `description`：说明
- `remark`：版本备注
- `file`：文件

成功返回 `archive_id`、`version_id`、`file_id`、`conversion_status: pending`。

### 4.3 档案搜索参数

`GET /archives` 支持：

- `keyword`：名称或编号
- `name`、`archive_no`
- `college_id`、`department_id`、`category_id`
- `year`（学年起始年）、`responsible_user_id`、`uploader_id`
- `file_type`
- `status`
- `created_from`、`created_to`
- `page`、`page_size`、`sort_by`、`sort_order`

所有参数先与当前用户数据范围求交集。

### 4.4 预览票据

`POST /archives/{archive_id}/preview-ticket` 返回：

```json
{"ticket": "***", "content_url": "/api/v1/files/123/content?ticket=***", "expires_in": 120, "file_type": "pdf", "conversion_status": "success"}
```

如果转换尚未完成，返回 `conversion_status: pending`，不签发内容票据。PDF/图片内容使用 Range 响应，避免一次加载完整大文件。

### 4.5 任务生成

`POST /archive-tasks/generate`：

```json
{"year": 2026, "college_ids": [1], "department_ids": [10], "category_ids": [100], "mode": "missing_only", "confirm": true}
```

后端在事务内解析年度要求、生成缺失任务项、重算任务；返回创建数、跳过数、冲突数。重复执行必须幂等，不重复创建已有任务项。目标学年不存在时返回 400，提示先创建学年。

**学期粒度（方案 C 完整版，2026-09-28 拍板口径）**：生成的任务条数由**栏目填报周期** `archive_category.form_frequency` 决定——

| `form_frequency` | 自动生成 | 学期 |
|---|---|---|
| `annual`（默认）/ `na` | 1 条 | `term=0` |
| `semester` | 2 条（两条独立计入年度分母） | `term=1` / `term=2` |
| `on_change` | **不生成**（计入 `skipped` 并在 `details` 说明） | 人工触发 |
| `first` | **不生成**（同上） | 人工触发 |

- 幂等键升级为 `year + term + category_id + college_id + department_id`；
- 截止时间**读学年配置**（`academic_year.term1_deadline` / `term2_deadline`），`term=0` 用年度要求 `deadline`；均缺省回退学年 `end_date`。**代码中不硬编码月日**，校历变化只改学年配置。

`GET /archive-tasks` 支持可选 `term` 过滤（`0/1/2`）；任务读出参增加 `term`（数值）与 `term_name`（`全学年`/`第一学期`/`第二学期`）。栏目写入/读出参数增加 `form_frequency`。

### 4.5b 任务人工触发（`on_change` / `first`）

`POST /archive-tasks/trigger`（权限 `task:generate`）

用于**事件/首次触发型栏目**（填报周期 `on_change`、`first`）——这两类**不会**被周期生成创建，必须由业务事件人工触发。

```json
{
  "year": 2026,
  "category_id": 100,
  "responsible_user_id": 9,
  "title": "负责人变动记录（2026-10 主任变更）",
  "deadline": "2027-01-31",
  "remark": "教研室主任由张三变更为李四",
  "department_id": 10
}
```

| 字段 | 必填 | 说明 |
|---|---|---|
| `year` | 是 | 学年起始年 |
| `category_id` | 是 | 栏目；其 `form_frequency` 必须是 `on_change` 或 `first` |
| `responsible_user_id` | 是 | 填报负责人（受数据范围校验） |
| `title` | 否 | 任务项标题；缺省 `栏目名-教研室名-序号` |
| `deadline` | 否 | 截止时间；缺省取学年 `end_date` |
| `remark` | 否 | **触发原因**（如「负责人由张三变更为李四」），写入任务项 `remark` 留痕 |
| `department_id` | 否 | 缺省取负责人所属教研室；用于确定任务的组织范围（学院由该教研室父级推导） |

规则：

- **周期守卫**：若栏目 `form_frequency` 为 `annual` / `semester` / `na` → 返回 **400**（`INVALID_PARAMETER`），提示应走 `POST /archive-tasks/generate`，**不允许绕过周期规则**造任务。触发类型（`on_change`/`first`）以栏目配置为准，不单独传参。
- **同组织同栏目复用同一任务**：任务按 `(year, term=0, category, college, department)` 找或建；同栏目多次触发 → **同一任务下追加任务项**（每次事件一条），不会重复建任务。因为这两类周期不参与自动生成，不会与周期生成冲突。
- 创建/追加后调用 `recalculate_task` 重算汇总，并写操作日志（`CREATE`，detail 含 `category_id`/`year`/`responsible_user_id`/`remark`）。
- 返回创建的任务项（`TaskItemRead`，含 `task_id`、`item_no`、`deadline`、`remark`）。

### 4.5c 任务项提交与审核（Phase 16.4 审核闭环）

**状态机**：`pending →（提交）submitted →（受理）reviewing →（通过）completed`；`reviewing/submitted →（退回）rejected →（重提）submitted`。`overdue` 为未提交项逾期标记；`waived/cancelled` 为终态。

`POST /archive-task-items/{item_id}/submit`（无请求体）

- 权限：`task:view` 进入，服务层再校验"负责人本人 **或** `task:manage` 且在数据范围内"；否则 403。
- 前置：状态必须是 `pending/overdue/rejected`，且**已有有效档案**（否则 400「请先上传档案再提交」）。
- 效果：状态置 `submitted`，写入首次 `submitted_at`，重算任务汇总，写操作日志 `SUBMIT`。

`POST /archive-task-items/{item_id}/review`（权限 `task:review`）

```json
{"action": "reject", "reject_reason": "缺少 2026-2027 第二学期数据"}
```

| `action` | 前置状态 | 结果 |
|---|---|---|
| `start` | `submitted` / `reviewing` | `reviewing`（审核中） |
| `approve` | `submitted` / `reviewing` | `completed`（清空 `reject_reason`，记录 `reviewed_by`/`reviewed_at`） |
| `reject` | `submitted` / `reviewing` | `rejected`，**`reject_reason` 必填**（空白由 schema 拒绝 → 422），记录审核人/时间 |

- **数据范围两层校验**：API 层 `task:review` + 服务层数据范围（`SELF` 一律 403）；此外**不得审核本人负责的任务项**（403）。
- 每次审核写操作日志 `REVIEW`（detail 含 action/status/reject_reason）；多次退回的历史动作由日志追踪。
- **通过 ≠ 归档**：审核通过只把任务项置为 `completed`，不自动修改 `archive.status`。
- **审核通过自动生成归档 PDF（Phase 21，尽力而为不阻断审核）**：`approve` 成功后查找该任务项的表单实例——有则调用 PDF 引擎（Phase 20）生成并登记成果，结果记入 `REVIEW` 审计 detail（`pdf_generated`/`pdf_no`/`pdf_error`）；生成失败（如 LibreOffice 不可用）**不影响审核通过**，可经 `POST /archive-forms/instances/{id}/pdf` 重试（幂等）。任务项无表单实例（纯档案附件路径）则跳过。
- ⚠️ **Phase 129 / DR-008（2026-10-16）**：本条的「审核通过自动生成归档 PDF」**对新数据已废除** —— `pdf_generated` 恒 `None`、不再有 `pdf_no` / `pdf_error`；归档件改为按当前内容即时渲染（`GET /archive-forms/instances/{id}/pdf/render`）。老 POST `/pdf` 端点保留供存量回溯 / 回退。见 [decisions/DR-008](decisions/DR-008-archive-artifact-rendered-view.md)。
- 计数与读出：任务汇总新增 `completed_count`/`reviewing_count`/`rejected_count`/`overdue_count`；**完成率 = completed / required**（提交 ≠ 完成）。任务项读出新增 `reviewed_by`/`reviewer_name`/`reviewed_at`/`reject_reason`。

### 4.5d 档案提交与审核（Phase 23 阶段三 · 手工上传通道闭环）

**状态机**（复用既有 4 个状态，不新增枚举）：`draft →（提交）submitted →（通过）archived`；`submitted →（退回）draft`（退回原因记入 `REVIEW` 审计 detail 的 `reject_reason`，可重提）。单级审核，「受理」步骤并入审核动作。

`POST /archives/{archive_id}/submit`（权限 `archive:update`）

- 前置：`can_edit`（上传人/负责人/范围内管理员）**且** 状态为 `draft` **且** 至少一个有效版本；否则 403/400。
- 效果：置 `submitted`，重算所属任务，写日志 `SUBMIT`，通知该由谁审的人（`notify_archive_submitted`）。
- **提交 ≠ 归档**：通过审核才 `archived`。

`POST /archives/{archive_id}/review`（权限 `archive:review`）

```json
{"action": "reject", "reject_reason": "扫描件不清晰"}
```

| `action` | 前置状态 | 结果 |
|---|---|---|
| `approve` | `submitted` | `archived` |
| `reject` | `submitted` | `draft`，**`reject_reason` 必填**（空白由 schema 拒绝 → 422） |

- **审核三条件（缺一不可）**：① 持有 `archive:review`；② 档案落在本人组织数据范围（`_in_org_range`，越界 403）；③ 本人在 `resolve_reviewers(target_type=ARCHIVE)` 集合内，且**非上传人/负责人**（自审 403）。
- 每次审核写日志 `REVIEW`（detail 含 action/status/reject_reason）；退回通知档案负责人（`notify_archive_rejected`）。
- **封堵跳过审核**：`PUT /archives/{archive_id}` 不再接受把 `status` 直改为 `submitted`/`archived`（400），必须走提交/审核端点；`void`（作废）仍为独立管理动作。

`GET /archives/{archive_id}/timeline`（权限 `archive:view`，Phase 23 阶段三 3.3）

- 读审计日志（`module=archive, target_id=档案`），按时间**由旧到新**返回 `{id, operation_type, operator_name, result, detail, created_at}`；
- **可见性同档案 `can_view`**（组织范围/本人/授权/任务项负责人），**不需要 `log:view`**——否则教师看不到自己档案的流转；
- `detail` 经 `log_service.sanitize_detail` 兜底脱敏；`limit` 默认 50（≤200）。

### 4.6 学年创建与学期截止配置

`POST /academic-years`

```json
{
  "start_year": 2026,
  "label": "2026-2027",
  "start_date": "2026-09-01",
  "end_date": "2027-08-31",
  "term1_deadline": "2027-01-31",
  "term2_deadline": "2027-07-31",
  "is_current": true
}
```

- `is_current` 为 true 时在同一事务内清除其他学年的当前标记。
- `term1_deadline` / `term2_deadline` 为**学年配置**：不传则写入默认值（第一学期 = 次年 01-31；第二学期 = 学年 `end_date`）。这是**创建时写的数据**，不是代码里的固定规则。
- `PUT /academic-years/{year}` 可随时调整学期截止（随校历变化）；校验：两项须落在 `[start_date, end_date]` 内，且 `term1_deadline < term2_deadline`，否则 400。
- `GET /academic-years` 的返回项包含这两个字段，供前端展示/编辑。

### 4.7 任务项批量分配负责人

`POST /archive-task-items/assign`

```json
{
  "year": 2026,
  "college_id": 1,
  "department_ids": [10],
  "category_ids": [100],
  "assignments": [
    {"item_ids": [9001, 9002], "responsible_user_id": 55},
    {"item_ids": [9003], "responsible_user_id": 56}
  ],
  "mode": "replace"
}
```

- `mode`：`append` 仅填充无负责人任务项；`replace` 改派指定任务项并覆盖原负责人。
- 目标用户必须在操作者数据范围内、状态启用、且属于该学院/教研室。
- 返回 `updated`、`skipped`（不在范围/已禁用）、`conflicts`（并发改派）并写入 `assigned_by`、`assigned_at` 与操作日志。
- 分配完成后重算受影响任务；一位老师可同时负责多个任务项。

### 4.8 档案编号校验

`GET /archives/archive-no/check?archive_no=DB2026-001&college_id=1&exclude_archive_id=0`

```json
{"available": true, "reason": null}
```

不可用时 `reason` 取 `DUPLICATE`、`INVALID_FORMAT`、`TOO_LONG`、`EMPTY`；`exclude_archive_id` 用于编辑时排除自身。编号由用户手工输入，系统不自动生成。

### 4.9 提醒与催办（Phase 16.6）

**触发时机与收件人**

| 类型 | 触发方式 | 收件人 | 幂等键 |
|---|---|---|---|
| `item_due` | 每日定时扫描：`deadline - today ∈ notify.due_reminder_days`（默认 7/3/1） | 任务项负责人 | `item:{id}:due:{天数}` |
| `item_overdue` | 每日定时扫描：`deadline < today` 且状态仍为 `pending/overdue` | 任务项负责人 | `item:{id}:overdue:{deadline}` |
| `item_rejected` | 事件：审核 `reject` | 任务项负责人 | `item:{id}:rejected:{审核时间戳}` |
| `review_pending` | 事件：任务项被提交 | 数据范围覆盖该任务组织的 `task:review` 持有者（排除提交人本人） | `item:{id}:review:{提交时间戳}` |
| `manual_remind` | 事件：管理员调用 `/notifications/remind` | 任务项负责人 | `item:{id}:manual:{日期}` |

**扫描候选范围**：任务项未删除、任务未删除、`responsible_user_id` 非空、状态属于 `pending/overdue`（即尚未提交）、`deadline` 非空且 `<= today + max(阈值)`。**已提交/待审核/已完成/已豁免/已取消的任务项不提醒**——审核阶段由 `review_pending` 提醒审核人，不重复催促提交人。

**幂等与去重**：所有通知通过 `(user_id, dedup_key)` 部分唯一索引 + `ON CONFLICT DO NOTHING` 保证；**扫描任务重复执行或跨天重跑都不会产生重复通知**。同一任务项改期后会得到新的逾期键（含新 `deadline`），可再次提醒。

**手动催办**：`POST /notifications/remind`

```json
{"item_ids": [101, 102], "note": "请本周内补齐"}
```

- 需 `task:manage` 且任务项在操作者数据范围内，越权任务项整体拒绝（不做部分提交）。
- 一次最多 100 项；同一任务项同一天重复催办不会产生第二条（幂等键含日期）。
- `note` 可选（≤200 字），会拼进通知正文并写入操作日志 `OperationType.REMIND`。

**清理**：每日提醒任务顺带按 `notify.retention_days` 删除**已读**且超期的通知；未读通知不自动删除。扫描与清理本身**不写操作日志**（避免日志放大），仅手动催办写审计。

### 4.10 工作台聚合（Phase 16.7）

`GET /dashboard/workbench` → 一次请求返回首页工作台全部数据：

```json
{
  "metrics": { "…DashboardSummary 全字段…" },
  "due_soon_count": 5,
  "my_items":      [ "…本人负责的未提交任务项，按截止升序，≤8 条…" ],
  "recent_submissions": [ "…范围内最近提交的任务项（按 submitted_at 倒序，≤8 条）…" ],
  "recent_rejections":  [ "…范围内最近被退回的任务项（含退回原因，≤8 条）…" ],
  "recent_uploads":     [ "…可见范围内最近上传的档案（≤8 条）…" ],
  "notifications":      [ "…本人最新通知，未读优先（≤5 条）…" ],
  "generated_at": "2026-09-29T01:00:00+00:00"
}
```

- `due_soon_count`：`deadline` 落在 `[today, today+7]` 且状态仍为 `pending` 的任务项数（已逾期单独计数，不重复算）。
- 列表一律走领域数据而非审计日志（教师无 `log:view` 也能看）：提交/退回读任务项持久化状态，上传复用档案可见性，通知读本人记录。
- 各列表数量上限由服务端固定（默认 8/8/8/8/5），接口不接受 `limit` 入参。

## 5. 并发和事务约定

- 新增版本使用档案行锁或唯一冲突重试；返回 409 `VERSION_CONFLICT` 时前端刷新。
- 删除任务项时若已关联有效档案，默认返回 409；管理员显式 `force=true` 时才解除档案 `task_item_id` 并立即重算，全过程记审计。
- 静态路径 `/archives/archive-no/check`、`/archives/batch-download`、`/archives/export` 必须先于 `/archives/{archive_id}` 注册，避免路径参数吞掉静态段。
- 批量分配任务项负责人在事务内逐条校验数据范围，任一目标用户越权则整批回滚，不做部分提交。
- 任务重算使用原子 SQL 或 `SELECT ... FOR UPDATE`，避免多个上传同时覆盖统计值。
- 永久删除返回异步任务 ID，由 Worker 执行物理清理；API 只确认验证和任务入队。
- 导出接口在超过阈值时返回 `202` 和任务 ID，由 `/tasks/{id}` 轮询；首版可先同步小数据导出，大数据必须异步。
- 上传请求失败不能留下数据库记录；数据库失败不能留下未被记录的正式文件。

## 6. API 验收要求

- 每个写接口都有权限、数据范围、事务和审计测试。
- 所有列表接口都有分页上限和稳定排序。
- 所有文件接口都验证资源可见性和文件归属，不接受客户端路径。
- 统计接口的筛选结果必须与任务重算结果一致。
- OpenAPI 文档在 Phase 1 起由 FastAPI 自动生成，本文件作为 Phase 0 的总体基线。


---

## Phase 97 增量：材料 / 版本删除的分级与审核（[phase97-material-delete-review-and-consistency.md](phase97-material-delete-review-and-consistency.md)）

**单一裁决**：`archive_entry_service.material_delete_mode(principal, archive, item)` → `direct` / `review` / `deny`。
`can_delete_maintenance_material` / `can_delete_project_version` / `_delete_capability` / 行级 `can_delete` /
`ArchiveDetail.can_delete_version` 一律**等值**于它（`!= deny`）—— 前端**不得**另拼规则。

**Phase 130 前置放行（[decisions/DR-009](decisions/DR-009-amend-new-material.md)）**：矩阵**一档不改**；仅在其**之前**加一条判据 —— 命中「**本轮新增材料**」（`maintenance_item.amend_round_id` = 当前 `ARCHIVE_AMEND_DRAFT` 轮锚点，且档案处于「修改中」）即 `draft_direct`（直接删，不经审核）。判据多一个**可选入参** `current_amend_round_id`（由**调用方**用 `archive_entry_service.current_amend_round_id(session, archive)` 算好传入 —— 本函数是**纯函数、不查库**；该入参**仅在** `review_kind=ARCHIVE_AMEND_DRAFT` 时非 `None`）。老材料（`amend_round_id IS NULL`）**恒不命中** ⇒ 既有各档逐字不变。

| 角色 | 材料删除 | 项目档案文件版本删除 |
|---|---|---|
| 超管 | 跨院直接真删（`direct`） | 同左 |
| 学院（`data_scope=COLLEGE`，**本院**） | 直接真删（`direct`）；异院 `deny` | 同左 |
| 教研（`maintenance:configure`，**本院 + 本教研室**） | 走审核（`review`，档案须 `archived`／`void`）；跨院跨室、未归档 `deny` | 同左 |
| 教师 | `deny`（403） | `deny`（403） |

**新增下发字段**（前端**只读**）：
- `GET /archives/{archive_id}/entries` 与材料详情：`entries[].delete_mode`（`direct` / `review` / `deny`）；
- `GET /archives/{archive_id}`：`delete_mode`（档案级，供版本删除与页签判断）；
- 既有布尔位 `can_delete` / `can_delete_version` **保留**且等值 `delete_mode != 'deny'`（旧前端断言不破）。

**`review` 语义**（教研）：点「删除」**只登记**进档案级 `ARCHIVE_AMEND_DRAFT`（写
`maintenance_item.prev_status` = 原状态、`status='cancelled'`，审计 `material_delete_pending`），
随「提交审核档案」整档送审；**通过**后批量真删（`purge_amend_cancelled_materials`，审计
`material_delete_purged`；项目档案另置 `edit_pdf_dirty` 重生成 PDF）；**退回**按 `prev_status`
恢复原状态（`restore_amend_pending_materials`，审计 `material_delete_restore`）——
**历史 `cancelled` 行（`prev_status IS NULL`）不被恢复**。

**直接删除（`direct`）**：`_ensure_not_last_material`（一个档案至少留 1 条未作废材料）→
`_hard_delete_material` → 审计 `material_delete_direct`；项目档案置 `edit_pdf_dirty`。

**项目档案文件版本删除**：复用 `archive_version.deleted_at`（**不新增字段**）——
超管／学院直接真删；教研置 `deleted_at` + `source_ref.pending_delete=true` 标记待删，
审核通过真删、退回清除；**当前版本（`archive.current_version_id`）不可删（400）**。

**`cancel_archive_entry`（作废入口）**：维护档案走同一 `material_delete_mode`（`direct` / `review` 均放行）；
**项目档案不开放作废入口**；作废同样写 `prev_status`。

**迁移**：`0056_item_prev_status` —— `ALTER TABLE maintenance_item ADD COLUMN prev_status VARCHAR(20) NULL`
+ `CHECK (prev_status IS NULL OR prev_status IN ('draft','finalized','cancelled'))`。

**跨院收口**（§3.7）：`can_delete_project_content_directly` 去掉 `maintenance:project:dispatch`
跨院直通（超管任意院 / 学院同院 / 教研同院同室）；`form_service._assert_instance_visible` 同口径。

**端点计数**：Phase 97 **不新增端点**（仅改 `DELETE /archives/{archive_id}/versions/{version_id}`
的说明文案 + 服务层判据），§3 表**合计仍为 266**。
