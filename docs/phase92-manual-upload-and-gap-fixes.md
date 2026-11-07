# Phase 92（定稿）：手动上传改为「新建空档案 + 标准完成流程」及一批缺口修复

> **本文档已并入 `docs/phase92-backlog-fix.md`（§1~§4 / §A / §B / §C），保留为决策底稿，
> 不再单独维护 —— 权威口径以后者为准。**
> 后续追加的「§7 项目档案填表型材料改用 + 新增材料」也已并入权威文档 **`phase92-backlog-fix.md` §D**
> （含实施偏差与门禁实值），本文件不再单独记录。
> 再追加的「有表项目档案『看得见 + 填得进去』」（原 §3.3-b / §3.3-c）并入 **同文档 §E**（2026-10-08）。

> 落档：2026-10-07 | 来源：用户本日多次实测 + 生产库/日志实证 | 状态：**已并入**
> **无数据库迁移** | 关联：phase90 / phase91 / phase91b

## 0. 一句话

**把「手动上传」从"一次性上传并归档"改成「新建空档案 → 按教师填报同一套流程完成」**，
并顺带修掉 6 个已证实缺口（外键冲突 / 看不到文件 / has_form 判据 / 上传权限分级 / 错误叠弹 / 可选的模拟数据）。

## 1. 已证实的事实（不要重新论证）

| # | 事实 | 证据 |
|---|---|---|
| 1 | 删历史版本 → 409「数据约束冲突」 | 生产日志：`DELETE /api/v1/archive-entries/224/revisions/72` → `ForeignKeyViolationError: archive_version_file_id_fkey`（`archive_version` 仍引用 `archive_file(id=182)`） |
| 2 | 手动上传的档案在「附件」页签与「审核弹窗」都看不到文件 | 库：`archive_form_attachment` 行数 = **0**；文件落在 `archive_version`。两处都只读前者 |
| 3 | 「有材料却没有『材料清单』页签」 | 库：id=244 `series_key` 为空 → `has_form=false`；但它 `maintenance_item` = **1** |
| 4 | 手动上传建的维护档案筛不到 | 库：id=244 `status=draft`，而系统生成的维护档案是 `archived`（登记态）→ 筛「已归档」= 0 条 |
| 5 | 协作人「确认」在条件不满足时会点了才 400 | 已修一半（能力位 + reason）；UI 侧仍可能触发叠弹 |

## 2. 需求 → 决策（用户已拍板，勿再翻）

| 项 | 决策 |
|---|---|
| 手动上传的形态 | **新建空档案**，之后**按教师填报同一套流程**完成（加材料/传附件 → 提交 → 审核 → 归档） |
| 建档时能否带文件 | **能，但不强制**（文件可选） |
| 手动上传能否建**维护档案** | **不能**（维护档案只由维护链生成），只保留「项目档案 / 手工档案」 |
| 建档后落点 | **停在档案详情页**，右上主操作 =「继续填写 / 上传文件·材料」；**不自动提交** |
| 空档案的 `has_form` | 有配置表 **或** 已有材料 → 视为"有表"；都没有 → 仅附件型（附件页签直接上传即建材料） |
| 归档后的附件上传 | 超管/学院 → **直接传**；教研 → **走审核**（必须处于「修改中」）；教师 → 只能传自己 |
| 档案文件可见性 | 维护档案的**附件页签**与**审核弹窗**都要有只读区块「档案文件（上传的版本）」 |
| 删除历史版本 | **先解链再删**；当前版本拒绝删除 |

## 3. 逐条规格

### 3.1 删除历史版本不再撞外键（必修）

**位置**：`backend/app/api/v1/endpoints/archive_entries.py` 的 `delete_entry_revision`（约 :407）→ `archive_entry_service` 对应 service。

**改法**（删之前先解链）：
1. 若 `revision.pdf_version_id` 非空 → 取对应 `archive_version` 行；
2. 该 version 是 `archive.current_version_id` → **400「当前版本不能删除」**（明确文案，别让它撞外键）；
3. 否则先删 `archive_version` 行（并把 `archive.current_version_id` 清空，若指向它），**再**删 revision；
4. `archive_file` 只在**没有任何 `archive_version` 再引用同一 file_id** 时才删；仍被引用则保留文件，只删 revision；
5. 审计 `operation_log`（`action=delete_entry_revision`，detail 带 `entry_id/revision_id/revision_no/pdf_version_id/file_deleted`）。

**测试**：删非当前版本 → 成功；删当前版本 → 400 明确文案；同一 file 被两个版本引用 → 文件保留、revision 删除成功。

### 3.2 手动上传 = 新建空档案 + 标准完成流程（核心）

**位置**：前端 `frontend/src/views/ArchivesView.vue` 的 `submitUpload()`（约 :418-466）；后端 `backend/app/services/archive_service.py` 的 `create_archive()`（约 :1796-1811）。

**改法**：
1. **文件改为可选**：`submitUpload` 的「不选文件 → warning + return」分支删掉（保留"选了就带上"）；
   后端 `create_archive` 的 `file is None and form_id is None and not allow_plain → 400` 改为：
   **手工建档也允许"两者都缺"**（即 `allow_plain=True`），但**只对 `archive_type in (PROJECT, 手工)` 生效**；
2. **去掉「维护档案」选项**：对话框（`ArchivesView.vue` 上传弹窗）的 `档案类型` 只留「项目档案 / 手工档案」；
   后端再加一道**兜底**：`create_archive(..., archive_type=MAINTENANCE)` 时**报 400**
   「维护档案请通过维护流程创建」（防止绕过前端）；
3. **不自动提交**：建档成功后**不再**调 `submitUpload(true)` 那条链；直接关闭弹窗 + 提示「已建档，请继续填写」；
4. **落点**：跳到该档案的详情页（`/archives?archive_id={id}` 或现有详情抽屉入口），主操作按能力位给
   「继续填写 / 上传文件」；
5. **完成路径与教师完全一致**：详情 → 材料清单「+新增材料 / 上传文件」或附件「上传附件」→ 提交 → 审核 → 归档
   —— **复用现成入口，不新造**；
6. **存量补数脚本**（一次性，`scripts/fix_manual_maintenance_archives.py`）：
   把"手动上传建出来的维护档案"（特征：`archive_type=MAINTENANCE` 且 `series_key IS NULL`）
   补成 `status=archived`（登记态）+ 按 MAINT 规则补 `series_key` + `lifecycle_status=active`；
   带 `--dry-run`（默认）与 `--apply`；**先备份**。

**测试**：不选文件 → 建档成功且 `status=draft`、无 version；选文件 → 建档案 + 一个 version；
       选「维护档案」→ 前端不出现该选项、直调后端 400；建档后主操作是「继续填写」而不是「提交/查看归档文件」。

### 3.3 `has_form` 判据补齐

**位置**：后端 `_archive_has_form`（`archive_service.py`，与 `has_online_form` 同处）。

**改法**：`has_form = 有配置表（series_key 的 :form=N） 或 该档案下已有 maintenance_item`。
**测试**：series_key 空 + 1 条材料 → `has_form=true` 且「材料清单」页签出现；真·空档案 → 仍 false。

### 3.4 档案文件在「附件页签 + 审核弹窗」可见

**位置**：`frontend/src/components/ArchiveAttachmentsTab.vue`；`frontend/src/views/TaskCenterView.vue` 的 `openArchiveReview()`（`reviewAttachments = await listArchiveAttachments(item.id)`）。

**改法**：新建只读小组件 `ArchiveFileVersions.vue`（列 = 文件名/上传人/上传时间 + **预览·下载**，**不给删除**），
数据源 = `getArchive(id).versions`（**不新增接口**）；
- 附件页签：**仅 `MAINTENANCE`** 时在附件表下方渲染，标题「档案文件（上传的版本）」；顶部说明改写；
- 审核弹窗：把「附件 暂无附件」那一段改成两块 ——「材料级附件」（现状）+「档案文件（上传的版本）」；
- 项目 / 手工档案**不加**（已有「归档文件」页签）。

**测试**：维护档案有 version 无材料级附件 → 两处都能看到并能预览/下载；两者都无 → 「暂无附件」+ 区块不渲染；项目档案回归不变。

### 3.5 归档后「附件上传」分级

**位置**：后端 `maintenance_chain_service.upload_member_attachment`（约 :5858）；前端 `ArchiveAttachmentsTab.vue`。

**后端三道闸（都要改，锚点写死）**：
1. `_project_archive_for_member(...)` —— 先读它；若不给管理员旁路，则该处改为"成员校验失败但满足管理员档则继续"；
2. `if _status_text(archive.status) in ("submitted","archived","void"): raise bad_request(...)`
   → 加管理员档豁免：**学院档**（复用 `archive_entry_service.can_delete_project_content_directly`）直接放行；
   **教研档**（`maintenance:override|configure` 本范围）仅 `review_kind == ARCHIVE_AMEND_DRAFT` 放行；
3. 归属校验的**精确锚点**：
   `if int(member.user_id) != int(principal.user_id) and not is_owner and not principal.is_super:`
   → 末尾加 ` and not _admin_tier`。
   ⚠️ **不要**用 `member.user_id != principal.user_id` 这种宽正则在整文件里搜 —— 会命中 `mark_member_ready` 的同名判断（已翻车一次）。

**前端**：成员加载时同时取 `role === 'OWNER'` 存 `ownerMemberId`；新增
`uploadTargetMemberId = myMemberId ?? ownerMemberId`；`canUpload`（约 :198-202）项目档案分支用
`uploadTargetMemberId != null`（+ 管理员档）；不能传时**入口常显 + 禁用 + tooltip 说明原因**（沿用 phase91b「乙」）。

**测试**：学院传 → 成功且材料/附件归**负责人**、uploader 记管理员；教研未在「修改中」→ 明确文案（非通用 409）；
教研在「修改中」→ 成功；教师 → 只能传自己；无负责人可挂 → 禁用并提示。

### 3.6 同一条错误不叠弹

**位置**：`frontend/src/utils/notify.ts` 的 `notifyError`。
**改法**：同文案 2 秒内只弹第一条（`Map<message, timestamp>`）；优先用 `ElMessage` 自带的 grouping，保持实现最小。
**测试**：同一错误连发 3 次 → 只弹 1 条；两条不同错误 → 各弹 1 条。

### 3.7 三年模拟档案（独立任务，写生产库）

**脚本**：`scripts/seed_demo_archives.py`，**幂等**（按 `DEMO-` 前缀 + series_key 判重）+ `--dry-run`（默认）+ `--apply` + `--cleanup`（软删）。
**口径**：3 学年 `2024-2025 / 2025-2026 / 2026-2027`；每学年 **维护档案 3 条 + 项目档案 2 条**；
覆盖 `FORM_ONLY / ATTACHMENT_ONLY / FORM_AND_ATTACHMENT`；项目档案各 **1 负责人 + 2 协作人**（1 已确认 / 1 未确认）；
每学年覆盖 **草稿 / 送审 / 已归档**。
**要求**：跑 `--apply` 前**必须** `pg_dump` 备份；跑完打印清单（编号/类型/状态/负责人）；`--cleanup` 只软删 DEMO- 前缀。
**测试**：`--dry-run` 输出将要创建的清单；`--apply` 后 `--dry-run` 显示 0 待建（幂等）。

## 4. 执行序（给 agent）

1. §3.1 外键冲突（独立、最快见效）
2. §3.6 错误叠弹去重（纯前端、最小）
3. §3.3 `has_form` 补齐（一行判据 + 页签立刻正确）
4. §3.2 手动上传改造（前端 + 后端兜底 + 存量脚本）
5. §3.5 上传分级（后端三道闸 + 前端一处，一次做完）
6. §3.4 档案文件可见性（纯展示，最后做）
7. §3.7 模拟数据（单独跑，先 dry-run）

## 5. 门禁（本机沙箱 npm run 被拦，直调二进制）

后端 `.venv`：`python -m ruff check app tests` / `python -m mypy app`（基线 **16 errors / 6 files**，零新增）/
`python -m pytest -q`（基线 **9 条 WinError 1225**；`test_previews.py::test_ticket_rejects_tampering` 为伪随机 flaky，不算回归）
前端：`npx vue-tsc --noEmit` / `npx eslint .` / `npx vitest run` / `npx vite build`
**全绿后停下汇报，不部署。**

## 6. 强制约束

- **无数据库迁移**；不新建表；不改 `bootstrap_data` 的权限授予
- 判据**复用同一族**（`can_delete_project_content_directly` / `_org_scope_ok`），不许各写一份
- 源码审查类 spec 断言前**先剥注释**；el-table 相关 spec 先 `await nextTick()`
- 文档里不许出现「或 / 二选一 / 待确认」
- 动手前先读目标函数原文，**用精确字符串锚点**再改（本仓已两次因宽正则匹配到隔壁函数而回滚）
