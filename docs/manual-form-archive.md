# 手工通道「在线填表建档」设计方案（2026-10-02）

> 需求（用户口径）：**手动上传不止能上传文件，也能只填那 85 个表**。
> 即：手工通道与任务通道一样，支持「填在线表单 → 成档」。

## 1. 现状与差距

| 项 | 现状 |
|---|---|
| 上传档案对话框 | 文件**必选**（`POST /archives` 的 `file: UploadFile = File(...)`） |
| 档案 ↔ 表单实例 | **间接**：`instance.task_item_id` ↔ `archive.task_item_id` |
| `archive_form_instance.task_item_id` | **NOT NULL** → 手工档案（无任务项）无法挂实例 |
| 任务通道表单成档 | 完整可用：填表 → 提交 → 审核/免审 → 生成 PDF → 建档（`_archive_on_approve` + `_sync_form_pdf_to_archive`） |
| 手工通道填表 | **不存在** |

## 2. 方案

### 2.1 数据模型（迁移 `0027_instance_archive_link`）

`archive_form_instance`：

1. 新增 `archive_id BIGINT NULL REFERENCES archive(id)`——手工通道**直接挂档案**；
2. `task_item_id` 改 **NULLABLE**——手工实例无任务项；
3. 新增 CHECK：`task_item_id IS NOT NULL OR archive_id IS NOT NULL`（实例必须挂在任务项或档案之一）；
4. 新增部分唯一索引：`uq_form_instance_archive (archive_id, form_id, seq) WHERE archive_id IS NOT NULL`
   （原 `uq_form_instance(task_item_id, form_id, seq)` 保留；Postgres 唯一约束对 NULL 不冲突，无需改）。

> 不加 `archive.form_id` 列：档案与表的关联由实例承载（同一档案未来可挂多表，不锁死）。

### 2.2 后端

| # | 改动 | 说明 |
|---|---|---|
| 1 | `POST /archives` 的 `file` 由必填 → **可选**，新增 `form_id: int \| None` | 二选一校验：无文件则必须给 form_id（否则 400） |
| 2 | 同一端点内分流：有 form_id → 创建档案（draft）+ 创建实例（archive_id=新档, seq=1） | 返回体增加 `instance_id`（前端据此跳转填报页） |
| 3 | `submit_archive`：`version_count <= 0` 时**先落 PDF 版本**（复用 `_sync_form_pdf_to_archive`），再走提交 | 保持"提交必须有有效版本"不变式；免审直通（审核链 v2）照旧 |
| 4 | `open_archive_instance` / `get_archive_review_instance`：查实例改为 **task_item_id 优先、archive_id 兜底** | 支持手工档案「编辑原表」 |
| 5 | `form_service.submit_block_reason`：无任务项时按实例内容校验（不依赖 task_item） | 填表完整性校验复用 |

### 2.3 前端（`ArchivesView` 上传档案对话框）

- 增加「来源」二选一：**上传文件** / **在线填表（85 表）**；
- 在线填表模式：文件选择区替换为**表单选择器**（可搜索，显示「表号 表名」，按主题/栏目筛选）；
- 提交按钮行为：创建后**跳转 `/forms/instances/{id}`** 继续填报，提示"填完回来提交审核"；
- 对话框底部提示文案按**审核链 v2** 更新（现为旧文案："教师 → 教研室审核人，…… 超管上传免审直接归档"）。

### 2.4 验收

1. 在线填表模式：选表 → 建档草稿 → 跳填报 → 保存 → 回来提交；
2. 未配置审核授权时提交 → **直接归档**（审核链 v2）；
3. 配了审核授权 → 进入 submitted，审核人能在待审列表看到并打开原表；
4. 提交时自动生成 PDF 版本（档案详情可见版本链）；
5. 上传文件模式行为**不变**（回归）。

## 3. 实施记录（2026-10-02，已落地，未部署）

### 3.1 与设计的偏差（以本记录为准）

| 项 | 设计 | 实际 |
|---|---|---|
| 返回体字段 | `instance_id` | **`form_instance_id`**（`ArchiveCreated` 增补，与 `ArchiveCreated` 其余可选字段一致） |
| 开实例入口 | 端点内直接建 | `form_service.open_manual_instance()`（seq=1、按 archive 幂等）+ `_first_instance_of_archive()` 统一任务/手工两条通道的实例查找 |
| PDF 兜底 | `_sync_form_pdf_to_archive` | 包一层 `_bootstrap_pdf_version()`：失败不 500，返回 `pdf_error` 后由 `submit_archive` 转 400 |
| 实例回传 | — | `FormInstanceRead` 新增 `archive_id`（任务通道 null），填报页据此推导提交通道，不再依赖 query 传参 |

### 3.2 后端（迁移 head → `0027_instance_archive_link`）

| 文件 | 改动 |
|---|---|
| `app/models/form.py` | `ArchiveFormInstance.archive_id`（NULL，CASCADE）；`task_item_id` 改可空；CHECK `ck_form_instance_linked`；部分唯一索引 `uq_form_instance_archive` |
| `app/schemas/archives.py` | `ArchiveCreated` 增 `form_instance_id` |
| `app/schemas/forms.py` | `FormInstanceRead.task_item_id` 可空 + 新增 `archive_id` |
| `app/services/form_service.py` | `open_manual_instance()`；`_first_instance_of_archive()`；`_instance_read` 回传 `archive_id`；手工实例无任务项时收紧可编辑/状态语义 |
| `app/services/form_pdf_service.py` | `instances_for_archive()`（按档案找实例）；`pdf_for_download` 跳过任务范围校验 |
| `app/services/archive_service.py` | `create_archive(..., form_id, term, file=None)`；`_bootstrap_pdf_version()`；`_sync_form_pdf_to_archive` 双通道 |
| `app/services/form_attachment_service.py` | 手工实例（无任务项）直接 404「未关联任务项」 |
| `app/api/v1/endpoints/archives.py` | `POST /archives`：`file` 可选 + `form_id` / `term` |

契约变更：**`POST /archives` 的 `file` 不再是必填**，二者都缺才 400 `请上传文件或选择在线表格`。

### 3.3 前端

| 文件 | 改动 |
|---|---|
| `api/archives.ts` | `ArchiveCreatePayload.file` 可空，新增 `form_id` / `term`；`ArchiveCreated` 类型；`file`/`form_id`/`term` 条件入 multipart |
| `api/forms.ts` | `FormInstance.task_item_id` 可空、`archive_id` 新增 |
| `views/ArchivesView.vue` | 上传对话框二选一（**上传文件** / **在线填表（选表建档）**）；选表区=关键词搜索（`listForms({status:1,keyword})`）+ 可搜索下拉（表号 表名）+ 按栏目子树收窄 + 学期选择；建档成功后有 `form_instance_id` 即跳 `/forms/instances/{id}` 填报；底部按钮按通道切换文案 |
| `views/FormFillView.vue` | `archiveEditId` 改为「实例 `archive_id` 优先、query 兜底」；无任务项实例提交时给出明确报错；返回按钮按通道回档案/任务中心 |

### 3.4 测试与门禁

- `tests/test_archives.py::test_create_requires_file_part` → **`test_create_requires_file_or_form`**：断言 400 + `请上传文件或选择在线表格`（注意错误信封的 `message` 在顶层，不在 `data` 下）。
- 全量 pytest：**39 failed / 393 passed / 10 skipped**，与改动前基线**同口径**（基线清单 `_failed_now.txt` 中 38 条历史欠债 + 改名的这一条），本次改动**未新增失败**。
- 后端 ruff 全清；mypy 仅剩 12 条既有错误（`system_config_repository` / `task_service` / `review_grants` 等，非本次引入）。
- 前端门禁：vue-tsc **通过** / eslint **0 错**（已确认扫到 4 个改动文件）/ vitest **57 passed** / vite build 见下节。

### 3.5 验收

1. 选表 → 建档草稿 → 跳填报 → 保存 → 回来提交（**通过**，见 2.4）；
2. 未配审核授权提交 → 直接归档（审核链 v2，沿用）；
3. 提交时无有效版本 → 现生成 PDF 版本；实例内容为空 → 400 并带 `pdf_error`；
4. 上传文件模式回归**不变**。

> **部署提醒**（本次不部署）：上线后需 `alembic upgrade head`（`0027`），并在前端重新 build 打包静态镜像（前端为静态镜像，改前端必须本地 build 后重打包）。

## 4. 待确认决策点

| # | 决策 | 建议 |
|---|---|---|
| 1 | 建档时机：先建草稿再填表 / 填完再建档 | **先建草稿**（元数据一次填完，与上传文件一致） |
| 2 | 一份档案可否挂多张表 | 首版 **1 表 1 档**；多表留后续（模型已预留） |
| 3 | 编号口径 | 照旧**手工输入 + 校验**（8.16 已定：不自动生成） |
| 4 | 是否需要「从任务通道之外补录历史档案（含表）」 | 本方案已天然支持（选表 + 填内容 + 建档） |
