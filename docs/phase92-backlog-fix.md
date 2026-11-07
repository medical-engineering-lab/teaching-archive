# Phase 92 · Backlog 整改：删除历史版本撞外键 / 档案文件三处可见 / 归档后上传分级 / 错误提示去重升级 / 手动上传改造 / 项目档案「+ 新增材料」/ 有表项目档案补「材料清单」页签 + 材料绑定实例 / 收口批次（原交办 §A~§G）/ 新批 §G（只建档必须选表）· §H（删除「新增表格」）· §F.F 收口（存量回填）· §I（交办 §1~§5 映射；§3 文案与门槛 + §2(A) 列表可见性落地） · §J（成员确认状态 relocate + 填报页按钮改造）

> ⚠️ §I.9 的「`finalized` 孤儿留人工判断」已被 Phase 97 §5.2 推翻；「手动上传」部分以 [phase92-manual-upload-and-gap-fixes.md](phase92-manual-upload-and-gap-fixes.md) 定稿为准。

- 状态：**§1~§E + §F.A / §F.B / §F.C / §F.F / §F.H + 新批 §G / §H + §F.F 收口（存量回填脚本）+ §I（交办 §1~§5 映射；§3 文案与门槛 · §2(A) 列表可见性 · §I.9 孤儿材料退场脚本 + 生产库 §1 dry-run 实测）+ §J（项目档案「成员确认状态」relocate 到「材料清单」下方 · 填报页删「项目成员进度」块 · 项目档案按钮改「保存并退出」；§C 连带删除经核实已在 §H 完成）已实施 · 门禁全绿；§F.D 已交付只读方案生成器、§F.E 留待下一批 · 未部署**（执行序 §1 → §4 → §3 → §2 → §A → §B → §C → §D → §E → §F → §G → §H → §I → §J）
- 原则：无数据库迁移；不新建表、不改 `bootstrap_data` 权限授予；判据复用同一族
  （`can_delete_project_content_directly` / `_org_scope_ok`），不许各写一份。
- 执行序（按依赖与风险排列）：**§1 → §4 → §3 → §2 → §A → §B → §C**（§D、§E 为追加的
  独立条目，依次在 §C 之后实施：§D 后端 + 按钮口径，§E 补「材料清单」页签使 §D 在 UI 可达；§F 为**收口批次**（原交办 §A~§G，子节 F.A~F.G；其中 F.G + 原 ① 已完成 = §F.H，F.A / F.B / F.C / F.F 已落地，F.D 见其只读方案生成器，F.E 留待下一批，见 §F.Z）。
  （§3.7「三年模拟档案」是**独立任务**、要写生产库，**不在本轮**：待用户给规模后单独出脚本并先 `--dry-run`。）
- 文档里全部口径写死；实施回填见 §9。
- 决策底稿：`docs/phase92-manual-upload-and-gap-fixes.md`（已并入本文档，保留为变更摘要，**不再单独维护**）。

---

## §1 删除历史版本撞外键（必修；生产日志实证）

### 1.1 现象与根因（实证）

- 生产日志：`DELETE /api/v1/archive-entries/224/revisions/72 → 409`
  `ForeignKeyViolationError: update or delete on table "archive_file" violates foreign key
  constraint "archive_version_file_id_fkey" on table "archive_version"`。
- 根因有两层（`delete_entry_revision`，`archive_entry_service.py`）：
  1. **flush 顺序错**：`session.delete(revision)` / `session.delete(version)` 只是**入队**，
     而 `session.execute(delete(ArchiveFile)…)` **立即执行** → 实际落库顺序是
     「先删文件、后删版本」，`archive_version.file_id`（RESTRICT 外键）当场炸；
  2. **共享引用未查**：同一 `archive_file` 可能被**另一条** `archive_version` 引用
     （`file_id` / `pdf_file_id` 两列），即使顺序对了也会撞。
- 既有 docstring「两处外键均为 `ondelete="SET NULL"` → 无解链分支直删」是**误判**：
  `archive_revision.pdf_version_id` 与 `archive.current_version_id` 确实是 SET NULL，
  但 `archive_version.file_id → archive_file.id` 是 **RESTRICT**。

### 1.2 改法（`delete_entry_revision` 内，删之前先解链）

1. 若 `revision.pdf_version_id` 非空 → 取对应 `archive_version` 行（现状已有）；
2. 若 `version.id == archive.current_version_id` → **400**
   「该历史记录对应的文件版本是档案当前版本，不能删除」（明确文案，不撞外键）；
3. 否则：`session.delete(revision)` + `session.delete(version)` 后**先 `flush()`**，
   再处理文件（消除「先删文件后删版本」的错序）；
4. 物理文件 `archive_file` 仅在**没有任何 `archive_version` 再引用**（`file_id` /
   `pdf_file_id` 两列扫一遍）时才删库行 + 删物理文件；仍被引用 → 只删 revision，
   保留文件（避免误删共享对象）；
5. 审计 detail 增加 `file_deleted`（文件是否删除）与 `files_kept`（因仍被引用而保留的
   file_id 列表）；`action=delete_entry_revision`、`entry_id` / `revision_id` /
   `revision_no` / `pdf_version_id` 既有字段逐字保留。
6. 原防御性「`current_version_id` 指向被删版本则置 NULL」的兜底块**删除**：
   第 2 步的 400 使其永不可达（死代码不留，§9.4 记偏差）。
7. docstring 同步改写（删掉「无解链分支，直删」的错误表述），防止后人改回去。

### 1.3 测试

- 删非当前版本（version 非 current_version_id、文件无其他引用）→ 成功，文件删除；
- 删 `pdf_version_id == archive.current_version_id` 的 revision → 400，文案断言；
- 同一 `file_id` 被两条 `archive_version` 引用 → revision 删除成功、文件保留、
  `files_kept` 非空；
- 源码审查：函数体内 `session.delete(version)` 之后、文件 `delete(ArchiveFile)` 之前
  存在 `flush()`（钉住顺序，防回归）。

---

## §2 手动上传的「档案文件（上传的版本）」三处可见

### 2.1 现状（实证）

- 维护档案 id=232/237/240/241 的 `archive_form_attachment` 行数为 0，但档案确有上传的
  图片（落在 `archive_file` + `archive_version`）；附件页签数据源只有
  `archive_form_attachment` → 手动上传的「档案文件」永远不出现。
- 口径写死：手动上传 / 归档生成的 PDF 属「**档案文件（版本）**」，不是材料级附件；
  展示为**只读区块**，不给删除（删除走「历史记录」页签既有通道）。

### 2.2 统一组件 `ArchiveFileVersions.vue`（一处实现，三处消费）

- 新组件 `frontend/src/components/ArchiveFileVersions.vue`，props：
  `archiveId: number | null`；
- 数据源 = `getArchive(archiveId)` 的 `versions`（**不新增接口**），`version_no` 倒序；
- 列 = 文件名（`file_name`）/ 上传人（`uploader_name ?? '—'`）/ 上传时间（`created_at`）/
  操作（**预览 · 下载**，无删除）；
- 预览走 `createVersionPreviewTicket(row.id)`（票据 inline，不落盘；`pending` /
  无 `content_url` 时把后端 `message` 透出 —— 与 `ArchiveHistoryTab` 逐字同口径）；
- 下载走 `downloadArchiveVersion(row.id, 文件名)`；
- 组件内自带预览弹窗（`PdfViewer` / 图片 `<img>`，`isImagePreview` 分流）；
- **空态**：`versions` 为空 → 整个区块不渲染（`v-if` 在最外层）。

### 2.3 三处消费方

| # | 位置 | 挂载点 | 备注 |
|---|---|---|---|
| A | `ArchiveAttachmentsTab.vue` | **仅 `isMaintenance`**：附件表格之后 | 顶部说明文案改为「材料级附件在下方；手动上传的档案文件见下方『档案文件（上传的版本）』」 |
| B | `TaskCenterView.vue` | 审核弹窗「附件」form-item 之后，新增「档案文件」form-item | 审核人可直接核对上传的原件 |
| C | `ArchiveDetailDialog.vue` | 附件区之后 | 与既有「表格清单」并存：表格清单按表实例去重，本区块逐版本列出（手动上传的文件在两处都可见，属刻意设计） |

- 项目 / 手工档案**不加**（它们已有「归档文件」页签，避免重复）。
- **与 §A 的关系**：§A 上线后手动上传不再直接产生「只有版本、没有材料级附件」的增量档案，
  本区块对**增量**可能冗余 —— 但**不删**：存量档案（id=232/237/240/241 等）与维护链生成的
  版本文件仍需这里可见。

### 2.4 测试

- 新组件 spec：有版本 → 渲染行并可预览（票据函数被调）/ 下载；空 versions → 区块不渲染；
- `ArchiveAttachmentsTab` spec：维护档案 → 组件挂载（stub 断言）；项目档案 → 不挂载（回归）；
- 源码审查：三处消费方都 `import ArchiveFileVersions` 且模板中出现 `<ArchiveFileVersions`。

---

## §3 归档后「附件上传」分级：学院直接、教研走审核

### 3.1 口径（写死）

| 身份 | 已提交 / 已归档 / 已作废后能否传 | 挂靠 |
|---|---|---|
| 超管 / 学院档 | **直接传**（不要求是项目成员） | 负责人成员行 |
| 教研档 | 仅 `review_kind == ARCHIVE_AMEND_DRAFT`（「修改中」）可传，传完走 amend 审核 | 负责人成员行 |
| 教师（负责人 / 协作人） | 不可传（现状不变） | 只能传自己那份 |

- 「学院档」判据 = `archive_entry_service.can_delete_project_content_directly`
  （超管 / `maintenance:project:dispatch` / `data_scope=COLLEGE` 同院）——**复用，不新写**；
- 「教研档」判据 = `maintenance:override|configure`（任一）**且** `_org_scope_ok` 本组织范围
  —— 与 `can_delete_project_version` 的 `dept_tier` 同一把尺，**复用，不新写**；
- 两档收敛为 `maintenance_chain_service` 内一个模块级函数
  `_member_upload_admin_tier(principal, archive) -> str | None`（`"college"` / `"dept"` /
  `None`），内部 import 上述两个判据 —— **单一真源**。

### 3.2 后端 `upload_member_attachment` 三道闸（`maintenance_chain_service.py`）

- **① 取档旁路**：`_project_archive_for_member` 对「只持 `maintenance:project:dispatch`」的
  学院管理员**不放行**（它的管理端旁路只有 `_ATTACHMENT_ADMIN_PERMISSIONS` 三码）。
  改法：函数内**先取档案行并算 tier**；tier 非 `None` → 直接用该档案行（不要求成员）；
  tier 为 `None` → 才走 `_project_archive_for_member`（成员 / 既有旁路，行为不变）。
  ⚠️ **不改 `_project_archive_for_member` 本体** —— 它被 list / delete / mark 共用，
  改了会连带放宽「看全部 / 删除 / 确认」的口径（§9.4 记偏差与理由）。
- **② 状态闸**：`_status_text(archive.status) in ("submitted","archived","void")` 时：
  - tier 为 `None`（教师 / 负责人 / 协作人）→ **原文案 400 逐字不变**
    （语义：档案已提交／归档后不能再上传附件；本批不改该文案）；
  - tier == `"college"` → 放行；
  - tier == `"dept"` 且 `review_kind == ARCHIVE_AMEND_DRAFT` → 放行；
  - tier == `"dept"` 且非「修改中」→ 400 新文案
    「档案已归档：教研管理员须先申请修改（进入「修改中」状态）后才能上传附件」（非 500 / 非通用 409）。
- **③ 归属闸**：`if int(member.user_id) != int(principal.user_id) and not is_owner and
  not principal.is_super:` 末尾追加 ` and tier is None`。
  ⚠️ 精确锚点：**只在 `upload_member_attachment` 内改这一处**；`mark_member_ready` /
  `delete_member_attachment` 的同名判断**一律不动**（历史上宽正则替换翻过车）。
- `uploader_id` 仍记**实际操作人**；附件挂在 `member_id` 指向的成员行上
  （管理员代传时前端传**负责人**的 member_id，与 §2.11 代传同口径）。

### 3.3 前端 `ArchiveAttachmentsTab.vue`

- 成员加载处（`loadProjectAttachments`）同时取负责人行存 `ownerMemberId`
  （`owner?.member_id ?? null`，**只从后端拿**）；
- 新增 `uploadTargetMemberId = computed(() => myMemberId.value ?? ownerMemberId.value)`
  （管理员代传 → 挂**负责人**名下；教师 / 负责人 = 自己那份，行为不变）；
- `onPickProjectFile` 改用 `uploadTargetMemberId`；
- `canUpload` 项目档案分支 → `uploadTargetMemberId != null || 管理员档`；前端「管理员档」
  判定 = `authStore.profile.isSuper || authStore.hasAnyPermission('maintenance:project:dispatch',
  'maintenance:override', 'maintenance:configure', 'maintenance:project:config')`
  （前端只渲染、后端终判；跨院边角由后端 403 兜住）；
- 不能传时**入口常显 + 禁用 + tooltip 说明原因**（沿用 phase91b 的 disabled+tooltip 写法）：
  无负责人可挂 → 「该项目暂无负责人成员，无法挂靠上传；请联系管理员配置负责人」；
  非成员教师 → 既有文案「仅项目成员可上传附件…」保留。

### 3.4 测试

- 学院（`maintenance:project:dispatch`，非成员）传 → 成功，附件挂**负责人**成员行、
  `uploader_id` 记管理员本人；
- 教研（`maintenance:configure` 本组织）非「修改中」→ 400 明确文案（非 500 / 非通用 409）；
- 教研在「修改中」（`review_kind=ARCHIVE_AMEND_DRAFT`）→ 成功；
- 教研跨组织（`_org_scope_ok` 不满足）→ 拒绝；
- 教师（协作人）→ 只能传自己（既有行为回归，原文案不变）；
- 学院传但项目无 OWNER 成员 → 404「项目成员不存在」（member_id 无从挂靠，后端兜底）；
- `_member_upload_admin_tier` 纯函数矩阵（超管 / dispatch / COLLEGE 同院 / override 本院 /
  configure 本室 / 无关人）；
- 前端 spec：管理员看传按钮可用（target = 负责人行）；教师非成员 → 禁用 + tooltip。

---

## §4 同一条错误不叠弹：`notifyError` 去重升级

### 4.1 现状与根因

- `frontend/src/utils/notify.ts` 已有去重（phase91b §6），但是**单槽**：只记
  `lastMessage` 一条 —— 交替出现的 A / B / A / B 全部放行 → 实测一次交互叠 4~5 条。

### 4.2 改法（写死）

- 升级为 **`Map<message, timestamp>`**：同一 `message` 在 **2000ms** 窗口内只弹第一条；
  窗口外仍弹；不同文案互不影响；
- `force`（跳过判定但**仍写入去重状态**）与 `__resetNotifyForTest` 语义**逐字保留**
  （`http.ts` 拦截器与既有用例依赖它们）；
- Map 超过 50 条时清理过期项（防长会话内存增长，不改变行为）；
- **不用** `ElMessage` 的 `grouping`：它只合并「当前仍显示」的消息（首条消失后重复触发会
  再弹一条单条消息），实现不了 2000ms 窗口语义，且与 `force` 语义冲突（§9.4 记偏差）。

### 4.3 测试（`notify` 单测，fake timers）

- 同一错误连发 3 次（窗口内）→ `ElMessage.error` 只调 1 次；
- 两条不同错误交替连发 → 各弹 1 条（共 2 条）——单槽时代的漏网场景；
- 窗口外（>2000ms）再发同文案 → 再弹；
- `force: true` → 立即弹且吞掉紧随的同文案普通调用（既有语义回归）。

---

## §5 门禁

- 后端：`ruff check app tests`；`mypy app`（基线 **16 errors / 6 files**，零新增）；
  `pytest -q`（基线 **9 条 WinError 1225**；`test_previews.py::test_ticket_rejects_tampering`
  为伪随机 flaky，隔离跑能过，不算回归）；
- 前端：`node fe_gate.cjs tsc` / `lint` / `vitest` / `build`（`emptyOutDir:false` 临时脚本，
  用完即删再跑 lint）；
- 新增测试：§1 四条、§2 三组、§3 八条、§4 四条；
- 全绿后停下汇报，**不部署**。

## §6 风险与边界

1. §1 改变「删当前文件版本」的既有行为：原来静默 SET NULL 放行，现在 400 ——
   归档 PDF 属档案成果，拒绝直删更安全；真要删走「历史记录」回退后再删其他版本。
2. §3 放宽的是「归档态写入」，教师 / 负责人原文案与错误码**逐字不变**；
   `list_member_attachments` / `delete_member_attachment` / `mark_member_ready` **零改动**
   （学院管理员看全部附件仍受 `_can_view_all_attachments` 既有口径约束，本轮不动）。
3. §2 只读区块不新增接口、不新增删除入口；预览票据复用既有 preview-ticket 链路。
4. §4 去重窗口 1200ms → 2000ms 是行为变更：窗口内**重复的合法提示**（如连续两次保存失败）
   也只弹一条 —— 与「不叠弹」的需求一致。

## §7 强制约束（复核清单）

- 无迁移；不新建表；不改 `bootstrap_data` 权限授予；
- 判据复用 `can_delete_project_content_directly` / `_org_scope_ok`，不许各写一份；
- 源码审查类 spec 断言前先剥注释；el-table 相关 spec 先 `await nextTick()`;
- `mark_member_ready` / `delete_member_attachment` / `list_member_attachments` 零改动；
- 文档与代码零并列选项、零悬置项。

## §9 实施记录（回填，2026-10-07）

### 9.1 逐项落点

- **§1**（先行完成）：`archive_entry_service.delete_entry_revision` 先解链——
  `version.id == archive.current_version_id` → 400「当前版本不能删除」；否则
  `session.delete(revision)` + `session.delete(version)` **先 flush** 再处理文件；
  `archive_file` 仅在无任何 `archive_version` 引用（`file_id` / `pdf_file_id` 两列）时才删，
  仍被引用 → `files_kept` 进审计；原「SET NULL 兜底」死代码删除。
  测试：`test_phase75_maintenance_submit.py` `_stub_delete_env` + 两用例改写。
- **§4**（先行完成）：`frontend/src/utils/notify.ts` 去重升级 `Map<message, timestamp>`
  2000ms 窗口；`force` / `__resetNotifyForTest` 语义逐字保留；spec 4 例。
- **§3**（先行完成）：`maintenance_chain_service._member_upload_admin_tier()` 单一真源
  （college = `can_delete_project_content_directly` / dept = `override|configure` +
  `_org_scope_ok`）；`upload_member_attachment` 状态闸三态放行、归属闸尾追加 `and tier is None`
  （**只动这一处**，mark / delete / list 零改动）。
- **§2**：新组件 `frontend/src/components/ArchiveFileVersions.vue`（props `archiveId`；
  数据源 `getArchive().versions` 不新增接口、`version_no` 倒序；列 = 文件名 / 上传人
  （`uploader_name ?? '—'`）/ 上传时间 / 预览·下载**无删除**；预览 `createVersionPreviewTicket`
  与 HistoryTab 逐字同口径；下载 `downloadArchiveVersion(row.id, row.file_name)`，注意它在
  `@/api/archiveEntries`；空 versions 整块不渲染）。三处消费：
  ① `ArchiveAttachmentsTab.vue` 仅 `isMaintenance` 附件表后挂载 + 顶部说明改写
  （「材料级附件在下方；手动上传的档案文件见下方…」）；② `TaskCenterView.vue` 审核弹窗
  「附件」后新增「档案文件」form-item；③ `ArchiveDetailDialog.vue` 附件区之后（与表格清单并存）。
- **§A**：
  - 后端端点 `POST /archives` 此前**从不接收** `archive_type`（Phase 39 前端 radio 纯装饰的
    根因，手动上传全落列默认 MAINTENANCE = id=244）→ `archives.py` 增 `archive_type: Form(None)`
    并透传 `ArchiveCreate`；
  - `archive_service.create_archive` 两道闸：显式 `payload.archive_type=MAINTENANCE` →
    **400「维护档案请通过维护流程创建」**（在任何 DB 访问之前，项目建档内部调用 payload
    不带该字段、不受影响）；「两者都缺 → 400」旧闸**整体删除**（空档案起步）；
    `allow_plain` 从此仅影响编号 kind 回落值（P/M）；docstring 同步改写；
  - 前端 `ArchivesView.vue`：`submitUpload()` 重写——删「不选文件 → warning」分支、删
    `alsoSubmit` / `submitArchive` 自动提交链（含教师审核人前置校验）、`submitArchive` import
    下线；成功 → 关弹窗 + 「已建档，请继续填写材料并提交」+ `openDetailById(archiveId)`；
    弹窗 radio 只留「项目档案（PROJECT）/ 手工档案（value=''）」，默认 PROJECT；
    底部「存为草稿 / 上传并提交审核」双按钮合并为单「建档」；
  - `api/archives.ts` `ArchiveCreatePayload.archive_type` → `'PROJECT' | ''`（'' 不 append）。
- **§B**（先行完成）：`_archive_has_form` 改 async——`parse_series_form_id(series_key)` 非空
  **／** 档案下有 `maintenance_item`（`:form=0` 明确仅附件不回落，满足其一即算有表）；`_to_detail` 调用点 await。
- **§C**：`backend/scripts/fix_manual_maintenance_archives.py`——纯函数 `compute_fix()`
  （目标 status=`archived` / `lifecycle_status=active` / `build_series_key(form=0, year=档案自身)`）；
  `--dry-run`（默认）逐条 before/after；`--apply` 启动时打印 pg_dump 备份提醒（不代跑）；
  **无删除操作**。测试 `tests/test_phase92_fix_manual_maintenance_script.py`（7 例矩阵）。

### 9.2 门禁实值（2026-10-07 实测）

- 后端：`ruff check app tests` 全绿；`mypy app` **16 errors / 6 files**（与基线逐条一致，零新增）；
  `pytest -q -p no:warnings` → **1216 passed / 9 failed / 10 skipped**——9 条全部为
  ConnectionRefused（WinError 1225）无本机 PG 基线环境红（test_archives search、test_logs×4、
  test_organization×2、test_tasks、test_users_roles），零新增失败；结尾
  `SAFE_DELETE_BULK_CONFIRM_REQUIRED` + atexit SystemExit(1) 为沙箱临时目录清理噪音。
- 前端：`fe_gate.cjs tsc` exit=0；`lint` exit=0；`vitest` **64 files / 500 passed**；
  build 临时脚本 `BUILD_OK`（pdfjs eval 警告为存量噪音；脚本已删并复核不存在）。
- **未部署**。

### 9.3 测试清单

- §1：`test_phase75_maintenance_submit.py`（非当前版本删成功 / 当前版本 400 / 共享文件保留 /
  源码审查 flush 顺序）；
- §2：`ArchiveFileVersions.spec.ts`（8 例：空态不渲染 / null 不发请求 / 倒序+上传人回落+无删除 /
  预览票据 / pending 透出 / 下载 / 失败清空 / 换档案重拉）+
  `ArchiveAttachmentsTab.spec.ts` 新增 2 例（维护挂载 / 项目不挂）+
  `phase92ManualUpload.spec.ts` §2 源码审查（4 例）；
- §3 / §4：先行完成（测试随各自落点文件）；
- §A：后端 `tests/test_phase92_manual_upload.py`（6 例：MAINTENANCE 400 ×2（无/有文件）/
  空档案起步（status=draft、无 version、kind=M）/ 选文件建一版 / 项目内部建档回归 /
  源码审查 gate 顺序）+ HTTP 级 1 例（`test_archives.py::test_create_rejects_maintenance_type`，
  旧的「上传文件／选择在线表格」并列契约改写）+ 前端 `phase92ManualUpload.spec.ts` §A（6 例）；
- §C：`test_phase92_fix_manual_maintenance_script.py`（7 例）。

### 9.4 偏差表

1. **「手工档案」没有独立 archive_type 值**：DB check constraint
   `archive_type IN ('MAINTENANCE','PROJECT')` 不允许第三类且本轮无迁移 → 实现为
   **前端 value=''（不传该字段、后端落列默认值）**；档案归属按既有「手工通道」判据
   `_is_manual_archive`（无任务项、无维护项）识别。400 闸 = **显式携带** MAINTENANCE 才拒绝
   （文档字面口径）。§C 补数对象口径（MAINTENANCE + series_key IS NULL）与新手工档案的
   落库形态一致，后续如需可复用同一脚本补增量。
2. **「上传文件／选择在线表格」并列闸整体删除**（而非仅对 PROJECT/手工放宽 allow_plain）：
   空档案起步对**所有**建档通道生效；`allow_plain` 从此只影响编号 kind 回落值。
   `test_archives.py` 旧契约用例同步改写为 MAINTENANCE-400。
3. §2 组件下载文件名 = `row.file_name`（§2.2 文档「下载走 downloadArchiveVersion(row.id,
   文件名)」逐字实现，不带档案编号前缀）。
4. 维护档案 403 文案/码、`mark_member_ready` / `delete_member_attachment` /
   `list_member_attachments`、Phase 90 §2.10 通知链——本轮**零改动**（§7 复核清单通过）。
5. 新增路由：**0**（端点数仍 262；`POST /archives` 只加查询参数）。

---

## §A 手动上传 = 新建空档案 + 标准完成流程（核心改造）

> ⚠️ **本节 A.2 / A.3 的三条口径（文件可选、允许空档案起步、建档后停在详情）已被 §G 取代**：
> 现行为「**必须选表**、不给文件控件、建档后**停在列表**并提示去详情「材料清单 → 新增材料」填写」。
> §A.1 的现状实证、A.4 的测试条目仍作历史记录保留。

### A.1 现状（实证）

- 库：手动上传建出来的维护档案 id=244 `series_key` 为空、`status=draft`，而系统生成的
  维护档案是 `archived`（登记态）→ 筛「已归档」= 0 条；
- 前端 `ArchivesView.vue` 的 `submitUpload()`（符号定位，不写行号）：「不选文件 →
  warning + return」，建档即自动提交并归档 —— 「一次性上传并归档」形态。

### A.2 决策（用户已定案）

| 项 | 决策 |
|---|---|
| 手动上传的形态 | **新建空档案**，之后按教师填报同一套流程完成（加材料 / 传附件 → 提交 → 审核 → 归档） |
| 建档时能否带文件 | **能，但不强制**（文件可选） |
| 手动上传能否建**维护档案** | **不能**（维护档案只由维护链生成），只保留「项目档案 / 手工档案」 |
| 建档后落点 | **停在档案详情**，主操作 =「继续填写 / 上传文件·材料」；**不自动提交** |

### A.3 改法

1. **文件可选**（前端）：`submitUpload` 的「不选文件 → warning + return」分支删掉
   （「选了就带上」保留）；建档成功后**不再**走自动提交链：关弹窗 +
   提示「已建档，请继续填写」+ 打开该档案详情（抽屉入口）；
2. **去掉「维护档案」选项**（前端）：上传弹窗「档案类型」只留「项目档案 / 手工档案」；
3. **后端 `create_archive` 兜底两道**：
   - `file is None and form_id is None` 的「两者都缺」**放行**（建档允许空档案起步）；
   - `archive_type=MAINTENANCE` 的手动建档 → **400**「维护档案请通过维护流程创建」
     （防绕过前端）；
4. **完成路径零新造**：详情 → 材料清单「+新增材料 / 上传文件」/ 附件「上传附件」→
   提交 → 审核 → 归档，全部复用现成入口。

### A.4 测试

- 后端：不选文件 + 手工档案 → 建档成功 `status=draft`、无 version；选文件 → 建档 + 一个
  version；`archive_type=MAINTENANCE` 直调 → 400「维护档案请通过维护流程创建」；
  维护链既有建档路径**不受影响**（回归）；
- 前端：弹窗无「维护档案」选项；不选文件可提交；成功后开详情、不再自动提交（源码审查 +
  行为 spec）。

---

## §B `has_form` 判据补齐

### B.1 现状（实证）

库：id=244 `series_key` 为空 → `has_form=false`，但它 `maintenance_item` = 1 ——
「有材料却没有『材料清单』页签」。

### B.2 改法

`_archive_has_form`（`archive_service.py`，与 `has_online_form` 同处）：判据改为
**有配置表（series_key 的 `:form=N`）／该档案下已有 `maintenance_item`**（满足其一即算，
实现为 `has_config_form() or await archive_has_entries(...)` 语义，复用
`archive_entry_service.archive_has_entries`，不新写计数）。

### B.3 测试

- series_key 空 + 1 条材料 → `has_form=true`（纯函数 / 打桩矩阵）；
- 真·空档案（无配置表、无材料）→ 仍 `false`；
- 既有「有配置表」路径回归不变。

---

## §C 手动上传的存量维护档案补数（一次性脚本）

- 脚本 `backend/scripts/fix_manual_maintenance_archives.py`（与既有 `scripts/`
  探针同层，**不进 app/**）；
- 对象：`archive_type=MAINTENANCE 且 series_key IS NULL 且 deleted_at IS NULL` 的档案
  （= 手动上传建出来的维护档案）；
- 动作：`status` → `archived`（登记态，与系统生成口径一致）+ 按 MAINT 规则补
  `series_key` + `lifecycle_status=active`；逐条打印 before / after；
- `--dry-run`（**默认**）只打印清单；`--apply` 才写库，且**要求先 `pg_dump` 备份**
  （脚本启动时打印提醒，不代跑）；**不提供删除**；
- 测试：脚本核心逻辑抽纯函数（目标 status / series_key / lifecycle 计算），
  单测矩阵覆盖 dry-run / apply 判定；脚本本身不进 pytest 收集（`scripts/` 不在测试路径）。

---

## §D 项目档案填表型材料改用「+ 新增材料」完成（原 phase92-manual-upload §7，2026-10-07 追加）

> 无数据库迁移 | 归属口径：**操作用户**。§A 管**怎么建档**，§D 管**建完怎么填** ——
> 两条合起来才是完整的项目档案流程。

### D.1 一句话与决策（用户已定案）

让**有表的项目档案**的材料清单与维护档案**完全同款**：`+ 新增材料` → **自动绑定建档时
配置的那张表** → `修改` 进填报页。仅附件型仍走「上传文件」。

| 项 | 结论 |
|---|---|
| 新增材料的**归属** | **当前操作用户本人**（管理员新增也归管理员自己） |
| 谁能新增 | 负责人 / 协作人（各加自己的）+ **管理档**（超管 / 学院 / 教研） |
| 材料级提交 | **不提供**（`can_submit` 对 PROJECT 恒 false）；整档提交仍由**负责人**走，闸门 = 协作人全 ready |
| 与「上传附件」的口径差异 | **保持**（上传附件按其原有「代负责人」口径），二入口在界面上用文案区分：新增材料 →「将记为你的材料」；上传附件 →「将记为 XX 的材料」 |

### D.2 后端改法（`archive_entry_service.py`，全部符号定位）

1. **`_resolve_archive_form_id(session, archive)`（新函数）** —— 档案级配置表解析
   （新增材料时材料尚未建、无 `item` 可用）：

   ```
   ① 维护档案：parse_series_form_id(archive.series_key)                # 保持原样，N>0 才算
   ② 项目档案（学院下发）：archive.project_id → task_batch.form_ids[0]  # 学院已固定的表
   ③ 项目档案（建档时选了表）：该档案下 archive_form_instance 的第一条 form_id
   ④ 都取不到 → 返回 None，调用方 400「该档案未配置表格，无法新增材料」（不静默、不落空材料）
   ```

   既有 `_resolve_entry_form_id`（带 `item` 的 ensure 补建路径）**零改动**。
2. **`add_archive_entry`**：`form_id` 缺省改走 `_resolve_archive_form_id`；
   取不到 → **400**（**再反转 Phase 88 §2.1**：`/entries` 不再建 `form_id=None` 材料 ——
   仅附件档案的「上传文件」走 `/entries/upload`，本入口只建**表绑型**材料）；
   项目档案归属 = **`principal.user_id`**（维护档案沿用「缺省负责人」不变）。
   **不新增端点**（沿用 `POST /archives/{id}/entries`）。
3. **材料级提交闸门**：`_entry_reads` 的 `can_submit` / `can_finalize` 追加
   `and not project_submit_blocked`（`is_project_archive(archive)`）—— 对 PROJECT 恒 false；
   `submit_archive_entry`（`/submit` 与 `/finalize` 别名同一闸门）对 PROJECT →
   **400「项目档案的材料由负责人整档提交，不能单独提交」**（置于 `can_write_entry` 之前）。
   整档提交路径**不动**：`owner_submit_project` / `submit_archive`，闸门 = **协作人全部 ready**。
4. **`can_add_entry` 对 PROJECT 保持 Phase 88 现状（成员 / 管理档即 True）**—— ⚠️ 实施偏差：
   原 §7 草案要求「无配置表 → false」，但 `upload_archive_entry_with_file`
   （`/entries/upload`）**同样调 `can_add_entry`**，若对无表 PROJECT 返回 false 会连带
   关掉「上传文件」按钮（前端 `canAddEntry && attachmentOnly` 才渲染上传）。故表要求
   下沉到 `add_archive_entry` 的 400 闸，`can_add_entry` 维持纯权限闸（见 §D.5）。

### D.3 前端改法

- **按钮口径按 `has_form` 分流 —— Phase 88 §2.4 已就绪，本轮零改动**：
  `hasForm === false` → 「上传文件」（`POST /archives/{id}/entries/upload`）；
  `hasForm === true`（**含项目档案**）→ 「+ 新增材料」（`POST /archives/{id}/entries`，
  **不传 `form_id`** → 后端按 §D.2-2 解析）。
  ⚠️ **但「材料清单」页签当时不在有表项目档案的页签集合里**（`PROJECT_TABS` 缺 `content`）
  → 该入口在 UI 上**不可达**；2026-10-08 由 **§E** 补齐（仅前端 6 文件）。
- 材料行「修改」→ 进填报页（既有 `emit('edit-content')`，复用 `openArchiveEntryForm` +
  逐行 `can_edit`）；材料行**本就无**「提交」按钮（`can_submit` 恒 false 后端兜底）。
- **新增「changed」刷新信号**（Phase 92 §7 本轮新做）：`ArchiveEntryContent` 在
  **新增材料 / 上传文件成功后** `emit('changed')` → `ArchiveContentTab` 透传 →
  `ArchiveDetailDrawer.onChildChanged`（刷新详情 + 外抛）—— 沿用附件 / 历史页签既有
  刷新信号，新增材料可能让 `has_form` 翻转（§B 判据），主按钮文案要跟着变。

### D.4 测试（`tests/test_phase92_project_form_entries.py`，13 例）

| # | 用例 | 期望 |
|---|---|---|
| 1 | `_resolve_archive_form_id` 矩阵（5 例） | 维护 series_key 优先 / 批次 `form_ids[0]` / 批次空落既有实例 / 无批次也查实例 / 都无 → None |
| 2 | 有表项目档案（学院下发）+ 协作人 | `form_id` = 批次第一张表；`user_id` = **协作人自己** |
| 3 | 管理档（configure 本室）新增 | `user_id` = **该管理员**（不是负责人） |
| 4 | 有表项目档案（建档时选了表，批次无表） | `form_id` = 既有实例那张 |
| 5 | 未配置表的项目档案 | **400**「未配置表格」；`create_material` 未被调（captured 为空） |
| 6 | `submit` / `finalize` 对 PROJECT | **400**「整档提交」（两别名同一闸门） |
| 7 | `_entry_reads` PROJECT 材料行 | `can_submit` / `can_finalize` = **False**；`can_edit` **仍 True**（修改入口保留） |
| 8 | `_entry_reads` 维护档案回归 | `can_submit` / `can_finalize` 不受 PROJECT 闸影响 |

另有改写：`test_phase76_material_list_and_form.py` 的
`test_add_entry_attachment_only_when_no_config_table` →
`test_add_entry_rejects_when_no_config_table`（**再反转 Phase 88 §2.1**，无配置表 → 400，
文件头沿革同步改写）。

### D.5 偏差表

1. **`can_add_entry` 对「无配置表 PROJECT」不再返回 false**（推翻原 §7 草案字面）：
   它是 `/entries` 与 `/entries/upload` **两个端点共用的权限闸**，加表判据会连带关掉
   仅附件项目档案的「上传文件」按钮。表要求下沉为 `add_archive_entry` 的 400 闸 ——
   原意图（无表不能建表绑材料）由该闸实现，前端「+ 新增材料」按钮本就按
   `has_form`（`attachmentOnly`）分流，行为面等价。
2. **「无配置表 → 400」对维护档案同样生效**（再反转 Phase 88 §2.1）：仅附件维护档案的
   建材料走 `/entries/upload`，`/entries` 从此只建表绑型材料；既有用例按新口径改写（§D.4）。
3. **新增路由 0 条**（端点数仍 262）；无迁移、无新表。

---

## §E 有表项目档案「看得见 + 填得进去」（原交办 §3.3-b / §3.3-c，2026-10-08 追加）

> **前端 6 文件**（2 处源码 + 4 条 spec）+ **后端 0 文件**（§3.3-c 经实证已由
> `create_material` 承担，仅补**装配回归测试** 4 例）| 无迁移。
> 补的是 §D 的**可达性缺口**：
> - **§3.3-b「看得见」**：§D.2（后端解析配置表 / 归属 / 材料级提交闸门）与 §D.3
>   （`has_form` 按钮分流）都备齐了，但 **`PROJECT_TABS` 里没有 `content`** →
>   **有表项目档案的「材料清单」页签根本不显示**，「+ 新增材料」在 UI 上无从进入；
> - **§3.3-c「填得进去」**：新建的材料**必须**绑定一份 `archive_form_instance`，
>   否则「修改」进填报页**无表可填**。

### E.1 口径（写死）

| 项 | 结论 |
|---|---|
| 有表项目档案页签 | **6 个**：概览 / **材料清单** / 附件 / 归档文件 / 历史记录 / 流转记录 |
| 仅附件项目档案 | **行为不变**（`PROJECT_TABS_WITHOUT_FORM` 原样：含材料清单、**无**历史记录） |
| 「归档文件」页签右上按钮 | **恒为「上传文件」**（不再按 `has_form` 切「+ 新增材料」）——「+ 新增材料」唯一入口归「材料清单」页签 |
| 默认页签 | 有表项目档案仍「**概览**」（`resolveDefaultTab` **不动**） |
| 后端 | **零改动**（配置表解析 / 归属 / 材料级提交闸门全部见 §D） |

### E.2 改动（符号定位）

**源码 2 处**
1. `frontend/src/utils/archiveActions.ts`：`PROJECT_TABS` 在 `'overview'` 之后插入 `'content'`。
   ⚠️ **注释必须写在 `const PROJECT_TABS` 上方** ——
   `phase87MaintenanceListParity.spec.ts` 用**源码字面量 `toContain`** 钉住整个数组，
   往数组元素之间插注释行会让 needle 失配（本仓已因同类宽匹配整体回滚过两次）。
2. `frontend/src/components/ArchiveOutcomeTab.vue`：右上主按钮
   `{{ attachmentOnly ? '上传文件' : '+ 新增材料' }}` → **恒 `上传文件`**；
   `attachmentOnly` **保留**（`canEditRow` / `onEditRow` 的行内「修改」分流仍在用）。

**spec 4 条（旧契约同步改写）**

| 文件 | 改动 |
|---|---|
| `utils/archiveActions.spec.ts` | 「项目档案 5 个页签」→ **6 个**（`expected` 加 `'content'`）；文件头沿革同步 |
| `phase87MaintenanceListParity.spec.ts` | `PROJECT_TABS` 字面量 needle 加 `'content',` |
| `components/ArchiveOutcomeTab.spec.ts` | 「有表 → + 新增材料」反转为「**恒上传文件**」；仅附件用例保留（钉「文案不再分叉」） |
| `components/ArchiveDetailDrawer.spec.ts` | 「项目档案 5 个页签」→ **6 个**；文件头沿革同步 |

**未改**：`ArchiveEntryContent.vue`（Phase 88 §2.4 的 `hasForm` 分流形态本就直接覆盖项目档案）、
`ArchiveAttachmentsTab.vue`、`phase88AttachmentOnlyMaterial.spec.ts`（它测的是
`ArchiveEntryContent`，与 `ArchiveOutcomeTab` 无关）。

### E.3 后端（§3.3-c）核实与测试 —— **零代码改动**

**核实结论（读穿调用链 + 装配回归实证）**：`create_material`（`archive_entry_service.py`）
在 `form_id` 非空且未传 `form_instance_id` 时**已经**开实例并回填：

```text
create_material(item)  → session.add(item) / flush
  → if form_id is not None and item.form_instance_id is None:
        instance = form_service.open_manual_instance(
            archive_id=archive.id, form_id=form_id, year=item.year, term=item.term,
            college_id=item.college_id, department_id=item.department_id,
            created_by=principal.user_id, member_user_id=item.user_id)
        item.form_instance_id = int(instance.id)                      # ← 回填
        item.form_version_id  = instance.version_id or form_version_id
```

`add_archive_entry` 的 PROJECT 分支**确实没传** `form_instance_id`（传的是
`principal / archive / user_id / form_id / form_version_id / title / deadline / year / term / meta`）
→ 该分支必然跑到。`open_manual_instance` 只吃 `archive_id`（**与档案类型无关**），
故 PROJECT 无障碍 —— 这是「**零代码改动**」的依据。

**口径定死（回应原交办括号里的「有实例就复用」设想）**：**每份材料一份独立实例，不复用** ——
依据 Phase 72 §6.3 与 2026-10-05 决策（`open_manual_instance` docstring：
「不再『同表已存在就复用』：同一档案、同一成员、同一张表可以有多份」）。
「复用既有实例」会让两份材料共享同一份内容 = **倒退**，故不采纳（见 E.6 偏差 1）。

**新增装配回归测试 4 例**（`tests/test_phase92_project_form_entries.py`，**13 → 17**）：

| # | 用例 | 期望 |
|---|---|---|
| 1 | `create_material`（PROJECT，未传实例） | `item.form_instance_id == 777`；`open_manual_instance` 入参 `archive_id` / `form_id` / `member_user_id` = **归属人** / `created_by` = 操作人 / `year` / `term` 正确 |
| 2 | `create_material` 传了 `form_instance_id=888` | 保持 888，且 **`open_manual_instance` 未被调用**（幂等） |
| 3 | `open_manual_instance` 直调（PROJECT 语境） | 行内 `archive_id` / `form_id` / `member_user_id` / `version_id` / `year` 正确、`seq == 1`（`max(seq)+1`） |
| 4 | **端到端**：`add_archive_entry`（PROJECT → 管理档）走**真实** `create_material` | 建出的 `MaintenanceItem`：`form_id=7`、**`form_instance_id=777`**、`user_id` = 操作人 |

⚠️ 这 4 条**刻意不打桩 `create_material`** —— 原有 13 例打桩了它，只验 `form_id` / 归属，
**证明不了实例真被创建**（本仓教训：mock 会把「未装配」掩盖掉，见 §7.2「能力位三处对齐」）。

### E.4 门禁实测（2026-10-08）

- 前端：`node fe_gate.cjs tsc` exit=0；`lint` exit=0；`vitest` **64 files / 507 passed**；
  `vite build` 成功（pdfjs eval 警告为存量噪音；build 前先删 `dist`）。
- 后端：`ruff check app tests` **All checks passed**；`mypy app` **16 errors / 6 files**
  （与基线逐条一致，零新增）；`pytest -q -p no:warnings` → **1252 passed / 9 failed / 10 skipped**
  （9 条全为 `ConnectionRefused`（WinError 1225）无本机 PG 基线；复跑一次稳定；
  1248 → 1252 = 本轮 §3.3-c 新增 4 例）。
- 端点数 **不变**（无新增路由）；无迁移、无新表。
- **未部署**。

### E.5 实施踩坑（重要，供后人）

1. **`Path.write_text()` 在 Windows 会把 `\n` 翻成 `\r\n`** —— 用 Python 脚本批量改前端源码后，
   6 个文件整体变 CRLF；而 `phase87MaintenanceListParity.spec.ts` 的 `source()` 是
   `fs.readFileSync(utf8)`（**不做换行翻译**）、needle 用 `\n` → 该 spec 立刻红。
   **症状极具误导性**：报错长成「needle 写错了 / 注释位置不对」，实为**行尾被改写**。
   → 铁律：**改源码的脚本一律二进制读写**（`read_bytes()` / `write_bytes()`），
   亦可用 `open(..., newline='')`；写完**用另一个进程**数 `\r\n` 次数确认。
   → 本仓行尾是**混用**的（`utils/entryContent.ts` 是 CRLF，`components/ArchiveEntryContent.vue`
   是 LF）—— **不要**全局统一，**逐文件还原**；权威依据可用
   `D:\work\tams-deploy*.tar.gz` 快照逐条比对（本轮即如此定位）。
2. **页签集合与权限一样是「多处同源」**：常量（`archiveActions.ts`）、渲染
   （`ArchiveDetailDrawer`）、各 spec 的页签断言。且**常量的注释位置也是契约的一部分**
   （phase87 spec 钉的是含缩进的字面量）—— 改常量前先 grep 谁在读它的源码字符串。
3. **「后端 + 按钮都做了」不等于「功能可达」**：§D 把后端备齐并称前端「零改动」，
   但入口所在的**页签没进集合** → 整个功能在 UI 上是死的。判断一个入口是否可达，
   要**从页签集合顺着查到组件模板**，不能只看「按钮口径已就绪」。
4. **`AsyncSession.add()` 是同步方法**（只有 `flush` / `execute` / `scalar` / `get` 才 await）。
   假 session 里把它写成 `async def add(...)` → 对象根本没进 `session.added`，
   服务层随后 `int(item.id)` 直接
   `TypeError: int() argument must be a string, a bytes-like object or a real number, not 'NoneType'`
   （并伴 `coroutine was never awaited` 警告）。→ 假 session 的 `add` 必须写 **`def add(self, obj)`**。
5. **装配回归测试必须「让真实函数跑」**：本轮 §3.3-c 的 4 条用例刻意**不打桩
   `create_material`**（原 13 例打了桩 → 只验 `form_id` / 归属，证明不了实例被创建）。
   判定一个「已经实现」的结论，必须有**至少一条穿过真实函数的用例**兜底，
   否则「读代码觉得有」与「真装配了」之间没有可回归的证据。

### E.6 偏差表

1. **不采纳原交办 §② 括号里的「（若该档案 + 该表 + 该成员 | 无实例）复用」**：
   本仓 Phase 72 §6.3 与 2026-10-05 决策明确「**每份材料一份独立实例，不复用**」
   （`open_manual_instance` docstring 原话）。按字面「有实例就复用」会让两份材料共享
   同一份内容 —— 是**倒退**，故实现为**始终新开**（`seq = max+1`），与原交办
   「`item.form_instance_id = 实例 id`」的**落点一致**。
2. **§3.3-c 未改任何产品代码**：经读穿调用链 + 4 条装配回归用例实证，
   `create_material` 的开实例分支已覆盖 PROJECT。原交办「后端」一节的意图由此实现，
   但**落地形式是测试而非改动**（不为「已经正确的代码」写重复分支）。

## §F Phase 92 收口（原交办 §A~§G，2026-10-08 追加）

> **编号说明**：本文档既有的 §A~§E 已被占用（手动上传 / `has_form` / 补数脚本 / `+ 新增材料` /
> 「材料清单」页签），因此原交办的 §A~§G 在本节内落为**子节 F.A ~ F.G**，字母与交办一一对应，
> 便于对账。**生产库只读调查已于 2026-10-08 跑完**（结果见 §F.0b）；
> §F.B / §F.C / §F.F 与 §F.A 的核实补齐已在本批收尾（见 §F.H / §F.I），§F.D / §F.E 留待下一批。

### F.0 开工前现状核对（**不凭记忆**，逐条给证据）

| # | 交办要核对的问题 | 实测（2026-10-08） | 结论 |
|---|---|---|---|
| 1 | `frontend/src/utils/archiveActions.ts` 的 `PROJECT_TABS` 有没有 `content`？ | **有** —— 现为 6 项 `['overview','content','attachments','outcome','history','timeline']`（上一轮 §3.3-b 已加）；另 `PROJECT_TABS_WITHOUT_FORM`（仅附件型）= `['overview','content','attachments','timeline']`（无 `outcome` / `history`） | **§E 未做** —— 要做的正是**去掉 `attachments`** |
| 2 | `frontend/src/components/ArchiveAttachmentsTab.vue` 里两块表**是否已互斥**？ | **核对时点：未互斥** —— 档案级聚合表 `<el-table :data="rows" border size="small">` **无** `v-if`；成员区块只靠页头 `v-if="!projectMemberChannel"` 把**页头**排除掉。本次已改为互斥（见 F.H） | **§D 的「只渲染材料化附件一块」部分已落地** |
| 3 | `backend/app/services/archive_service.py` 的 `_archive_has_form` **是否已含** `batch_has_form` 参数？ | **已含**（核对时）—— 签名 `_archive_has_form(session, archive, *, has_online_form, batch_has_form=False)`；PROJECT 分支 `return bool(has_online_form or batch_has_form)`；装配点 `_to_detail` 在 `archive_type == PROJECT` 时用 `archive_entry_service._resolve_archive_form_id` 算好传入 | **§F.C 已做（本批）** —— 只删**维护档案**侧的「已有材料」兜底；PROJECT 的 `batch_has_form` **保留**（理由见 §F.C） |

**顺带两条更正（交办里的锚点不准，按符号重定位）**：

1. **§A 的两个上传选项不在 `ArchiveOutcomeTab.vue`** —— 实际在
   `frontend/src/views/ArchivesView.vue`：`const uploadMode = ref<UploadMode>('file')` 与模板里
   `<el-radio-group v-model="uploadMode">`、`v-if="uploadMode === 'file'"` 三处。
2. **§B 的脚本上一批已经实现** —— `backend/scripts/fix_manual_maintenance_archives.py`
   （docstring 即 Phase 92 §C「手动上传的存量维护档案补数」）：对象
   `archive_type='MAINTENANCE' AND series_key IS NULL AND deleted_at IS NULL`，
   动作 = `status→archived` + 按 `build_series_key(..., form_id=None)` 补 `series_key`（即 `form=0`）
   + `lifecycle_status→active`，**严格按 `archive_type == 'MAINTENANCE'` 过滤 → 不会碰项目档案**。
   → **§B 无需新写脚本**，只差在生产库跑一次；本次新增 `survey_phase92_project_form_links.py`
   把 §C / §D 的前置计数一次打全（只读）。

### F.0b 生产库只读调查结果（**已跑**，2026-10-08，据以定 §F.B~§F.E 的开工程度）

只读脚本 `backend/scripts/survey_phase92_project_form_links.py` 已在生产库跑完（容器内临时副本已清）。
关键输出：

| # | 项 | 实测 |
|---|---|---|
| ① | 档案按类型（未删除） | PROJECT **11** · MAINTENANCE **7** · 合计 18 |
| ② | PROJECT 档案 | 总数 11 · 有实例 **5** · 有材料 **10** · 有实例但无材料 0 |
| ③ | 挂 PROJECT 的 `archive_form_attachment`（§F.D 关键计数） | 形态 A（经 `instance_id`）**1 行 / 1 档案** · 形态 B（经 `maintenance_item_id`）**5 行** |
| ④ | `archive_member_attachment`（成员维度链） | PROJECT **5 行 / 3 档案** |
| ⑤ | 维护档案 `series_key` | `IS NULL` **3**（`246` / `242` / `240`，§F.B 目标）· 已含 `:form=` **4** |

③ 明细（已定位的一条）：`attachment#14` → archive `P-…-121243.I`（#222）· `instance=168` ·
`member_user_id=3` · `field=__task_attachment__` · `file=屏幕截图 2026-10-04 222021.png`。

**据此三条判定**（判据见 §F.C / §F.D / §F.E 各节）：

| 子节 | 判据 | 实测 | 开工程度 |
|---|---|---|---|
| **§F.C**（撤 `_archive_has_form` 兜底） | §F.B `--apply` 后 `series_key IS NULL` **归零** | 仍 **3** | ⏸ **先行 §F.B**，归零后再撤 |
| **§F.D**（项目档案附件 → 材料化） | 形态 A / 形态 B **都应为 0** | **A=1、B=5**（另成员链 5 行） | ❌ **≠ 0 → 本批不改代码，先出清零方案** |
| **§F.E**（去 `attachments` 页签、并入 `outcome`） | 依赖 §F.D 的链路切换 | §F.D 未做 | ⏸ **与 §F.D 同批** |

**顺带一条**：②「有材料 10 / 有实例 5」→ **存在「有材料但没实例」的档案**（见 §F.F），
与「新建材料必须带实例」互为「存量 / 新写」两面 —— 这类材料**点「修改」进不去**（无实例可开）。

### F.A 手动上传只建项目档案（**已落地**）

**结论（本批核实）：§A 主批（本文档 §A）早已落地并有测试；本批只补一处 —— 上传弹窗的
「档案类型」再去掉「手工档案」，成为只留「项目档案」。**

- **后端（§A 主批已落）**：`create_archive` 开头即 `archive_type == "MAINTENANCE"` → **400**
  「维护档案请通过维护流程创建」（`archive_service.py`，Phase 92 §A 注释处）。
  测试：`tests/test_archives.py`（§A 专用例）+ `tests/test_phase92_manual_upload.py`
  （含 `MAINTENANCE_400_MSG` 断言与"源码顺序"钉子）。
- **前端（§A 主批已落）**：`ArchivesView.vue#submitUpload` —— 文件**可选**（「不选文件 → warning」
  分支已删）；建档成功 → 关弹窗 + `openDetailById(archiveId)`；**不自动提交**
  （`submitArchive` 引用整体下线）。
- **本批补**：上传弹窗「档案类型」radio **只留「项目档案」**（去掉「手工档案」）。
  ⚠️ 高级搜索筛选器里的 `<el-option label="维护档案" value="MAINTENANCE">`（`advanced.archive_type`）
  **不属于上传弹窗，保持不动** —— 它是列表筛选，不是建档入口。
- **测试同步**：`frontend/src/phase92ManualUpload.spec.ts` 首例改为断言「有 `>项目档案</el-radio>`、
  无 `>手工档案</el-radio>`、无 `>维护档案</el-radio>`」。
- ⚠️ **建档仍必须**落 `archive_type=PROJECT` + 选表那条链（弹窗默认值即为 `'PROJECT'`）。

**存量编号异常（只登记，本批不改数据）**：档案 `247` / `249` 的 `archive_type` 是 `PROJECT`，
但 `archive_no` 以 `M-` 开头（`M` 前缀是**维护档案**的编号规则）→ 类型与编号前缀不一致。
处置留待后续批次（改编号涉及唯一索引与审计）。

### F.B 处置 3 条存量维护档案（**原「补键」路线被生产库实证否决；脚本已改两模式，待你在生产库跑**）

> **修正（2026-10-08，生产库实证）**：这 3 条**不是「缺 `series_key`」**，而是**「撞唯一键的重复 / 空档案」**。
> - 唯一索引 `uq_archive_series_key` = `UNIQUE(series_key) WHERE series_key IS NOT NULL AND deleted_at IS NULL`
>   （`app/models/archive.py`）；
> - 键 `MAINT:college=1:department=3:owner=3:category=1:form=0:year=2026` **已被 `id=253`**
>   （`MAINT-253`「维护档案（仅附件）」，archived，**4 条材料**）占用；
> - `240` / `242`（owner=3）**与 253 同键**；`246`（owner=4）键不冲突；三条 `items` **全 = 0**（空档案）；
> - 原脚本 `--apply` 给 `240` 补键 → `UniqueViolationError` → 事务整体回滚（**数据零损失**，现场已验证）。

**处置口径（写死）**：三条**全部软删** —— `240` / `242` 是与 253 重复的早期残留；`246` 是空壳，无保留价值。

- **脚本（本批已改）**：`backend/scripts/fix_manual_maintenance_archives.py` 支持两模式：
  `--mode soft-delete`（**默认**）：逐条裁定 —— **有材料的行一律 refuse 跳过**（绝不删非空档案）；
  撞键 →「重复异物」、其余空档案 →「统一口径」，**均软删**；
  `--mode backfill`：旧路线（补键），**撞键的行跳过**（不再让一条冲突拖垮整批）。
- **软删走既有删除链**：`archive_repository.soft_delete` + 记 `prev_status`（可恢复），
  并写 `operation_log`（`operation_type=cleanup_dup_maintenance`）；**单行独立事务**，一条失败不影响其它行。
  脚本**不做硬删**（无 `session.delete` / 无 `DELETE`）。
- **跑法**（先 dry-run 看清单，核对无误再 `--apply`；`--apply` 前先 `pg_dump`）：
  `docker compose -f docker-compose.prod.yml exec -T -e PYTHONPATH=/app backend python scripts/fix_manual_maintenance_archives.py`
  （dry-run，默认 soft-delete）→ 核对 3 条清单 → 备份 → 同命令追加 ` --apply` → **复核 `series_key IS NULL` = 0**。
  dry-run 逐条打印原因：`240` / `242` =「与 #253 同 key（重复异物）」；`246` =「空档案」。
- **收尾判据**：`archive_type='MAINTENANCE' AND series_key IS NULL AND deleted_at IS NULL` = **0**
  → 即 §F.C 撤兜底的**硬前置**；软删后**当场满足**。
- **测试（本批 19 例）**：`backend/tests/test_phase92_fix_manual_maintenance_script.py` ——
  `compute_fix` 6 例 + `decide` 两模式矩阵 11 例 + 常量 / 边界 2 例。
- **门禁实测**：ruff 绿；mypy **16 errors / 6 files**（基线一致，新脚本 0 错）；
  pytest **1264 passed / 9 failed / 10 skipped**（9 条全为 WinError 1225 无 PG 基线；复跑稳定）。

### F.C `has_form` 去掉兜底（**已落地**；前置 = §F.B 软删后 `series_key IS NULL` 归零 —— **已满足**）

- **前置已满足**：§F.B `--apply` 后生产库复核
  `archive_type='MAINTENANCE' AND series_key IS NULL AND deleted_at IS NULL` = **0**
  （§F.0b ⑤ 的 3 条已软删，可恢复）。
- **只删一处兜底（本批）**：维护档案的
  `return await archive_entry_service.archive_has_entries(session, int(archive.id))`
  （原 `_archive_has_form` 末行）。删后维护档案判据收敛为 **`series_key` 的 `:form=N` 唯一真源**：
  `parse_series_form_id()` 返回 `N>0` → 有表；返回 `None`（`:form=0`、无 `:form=` 段、`series_key` 为空）
  → 无表。
- **随之改回同步**：该函数的**唯一一处查库**就是这个兜底 → `_archive_has_form` 由 `async` 改回
  **同步纯函数**（去掉 `session` 入参），装配点 `_to_detail` 的 `await` 一并去掉。
- ⚠️ **`batch_has_form` 保留（重要订正）**：上一轮文档曾把它与本节并列写作"两处兜底"，**那是错的** ——
  它是 **PROJECT 专属**的 §3.3「学院下发批次（`task_batch.form_ids`）」修复，**与 `series_key` /
  §F.B 前置无关**；删了会退回「有表项目档案被判成仅附件型」的老 bug。故 `_archive_has_form` 的
  PROJECT 分支 `return bool(has_online_form or batch_has_form)` **原样不动**，装配点那段计算也**保留**。
- **测试同步**：`tests/test_phase76_material_list_and_form.py` 删掉「`series_key` 空 + 已有材料 → 有表」
  的兜底用例与其桩（`_HasEntriesSession` / `_ScalarRow` / `import asyncio`），其余用例改同步直调；
  **新增**一条防回归钉子「项目档案无在线实例但批次里有表 → 仍算有表」（钉住 `batch_has_form`）。

### F.D 项目档案附件 → 材料化（**本批：只读方案生成器；零 `--apply`**）

> **口径修正（2026-10-08，源码复核）**：目标形态是「**附件挂材料**」= `archive_form_attachment`
> 的 `maintenance_item_id` 有值 —— 这正是 `upload_archive_entry_with_file`（"上传文件即建材料"）
> 写附件的方式（`archive_entry_service.py`：`ArchiveFormAttachment(..., maintenance_item_id=int(item.id))`）。
> 因此 **形态 B（挂材料）本身就是目标形态，不是待清零对象**；待清的只有**形态 A**
> （旧「表单字段附件」：只挂 `instance_id`、`maintenance_item_id` 为空；形态定义见
> `app/models/form.py` 的 `archive_form_attachment` 类注释）。

**存量实测（生产库，2026-10-08）**：三类共 **11 行** ——
形态 A **1 行**（`#14`：archive `222` / instance `168` / member `3` / `field=__task_attachment__`）；
形态 B **5 行**（`maintenance_item_id` 指向项目档案的材料）；成员维度 **5 行**（3 个档案）。

**建议处置（写死）**：形态 B → **保留只读**（已是目标形态）；形态 A 且能定位到「同档案 + 同实例」
的材料 → **迁移成材料化附件**（回填 `maintenance_item_id`）；形态 A 且无材料可归属 → **软删**；
成员维度附件 → **保留只读**（只停用**新增**入口，存量保留可见）。

**交付物（本批）**：`backend/scripts/plan_phase92_project_attachment_cleanup.py`
—— **只读**「清零 / 迁移方案生成器」：逐行打印**归属 + 建议处置**并给出汇总计数；
**刻意不含 `--apply`、不含任何写库路径**（结尾显式 `session.rollback()`）。
在生产库跑一次、把输出确认后，下一批再出 `--apply` 版。

**为什么形态 A 全挂在 `archive_form_instance` 上（而不是某条材料）**：形态 A 就是 Phase 68 之前
「项目 / 任务**表单字段附件**」的唯一承载 —— 文件挂**实例**、不对应材料；它是 `maintenance_item_id`
这一列引入（Phase 68，为「仅附件型年度」放宽）**之前**的产物，所以天然没有材料可挂。

- **口径（定案 (a)，已定）**：`POST /archives/{id}/entries/upload` 终判 =
  `维护档案 ∪ 仅附件型项目档案`，**仅「有表」项目档案 400**。理由：本节实质目标是
  「有表项目档案的附件统一材料化」，与 §F.E 不删 `PROJECT_TABS_WITHOUT_FORM` 的指令相容。
  **连动**：最终若改判「项目档案一律 400」，则 §F.E 的 `PROJECT_TABS_WITHOUT_FORM` 中
  `'attachments'` **必须同步删除**（否则该集合成死代码）。
- **清零到位后再改（口径不变）**：`create_archive` 收到 `archive_type=PROJECT` 且 `form_ids`
  为空 → **400**；`POST /archives/{id}/entries/upload` 按上述终判；「按模板新建材料」端点只允许
  `archive_type=PROJECT`；项目档案的成员维度附件链（`archive_form_attachment` +
  `uploadProjectAttachment`）后端 + 前端**停用新增**。
- **前端**：项目档案附件页只渲染「材料化附件」一块（不再两张表；§F.H 已落前半）。
- ⚠️ **语义别混**：本节的「上传附件」= 把**已有文件**挂为表格字段附件（`archive_form_attachment`）；
  与 §F.A「按模板新建材料」（给项目档案**新建材料**）是**两条链**。

### F.E 归档文件 + 附件 合并（**未开工**；**与 §F.D 同批**：依赖其链路切换）

- `PROJECT_TABS` **去掉 `attachments`** → `['overview','content','outcome','history','timeline']`。
- `has_form===false` 那套集合（`PROJECT_TABS_WITHOUT_FORM`）**不动**。
- **归档文件页签补「附件」Section**（`ArchiveOutcomeTab.vue`）：其中「按材料附件」区块的数据源
  必须与维护档案附件页**同一数据源函数**（`archiveEntries.ts` 的既有函数），**不许内联拼 URL**。
- 改后**全仓 grep `PROJECT_TABS`**。

### F.F 新建材料带实例 —— **本批核实结论：已实现，零代码改动**

**"建材料不创建实例"的说法不成立** —— 是 grep 靶子取错了：`ArchiveFormInstance(` 不写在
`archive_entry_service.py` 里，实例的构造在 **`form_service.open_manual_instance()`** 内部。

三问逐条给证据：

1. **`create_material` 是否碰实例？** 碰 —— 在 `form_id is not None` 且 `item.form_instance_id is None`
   时调 `form_service.open_manual_instance(...)`，随即 `item.form_instance_id = int(instance.id)`
   （同一事务内）；实例本体由 `form_service` 里的 `ArchiveFormInstance(...)` 创建。
2. **建材料时能否拿到 `form_id`？** 能 —— `add_archive_entry` 先解析（显式传参优先，否则
   `_resolve_archive_form_id(session, archive)`：维护档案 `series_key` → 项目档案
   `TaskBatch.form_ids[0]` → 档案既有实例）；解析不出就 **400**「该档案未配置表格，无法新增材料」
   → **不存在"静默建一条无表材料"的路径**。
3. **`archive_form_data` 何时创建？** **内容保存时**创建，不在建材料时（`form_service` 里
   `ArchiveFormData(instance_id=..., content=...)` 的那处）—— 与"带实例"是两件事。

**规则已是目标形态**：一条「+ 新增材料」= 一条材料 + 一条**独立实例**（`seq` 自增：
`open_manual_instance` 内部取 `max+1`），**不复用**既有实例。

**存量缺口（只登记，本批不改）**：② 显示 PROJECT 档案「有材料 10 / 有实例 5」→ 存在
「有材料但没实例」的档案（`235` / `247` / `249` / `251` / `252`）。这些材料走的是**仅附件型**的
「上传文件即建材料」（`form_id=None` → 不建实例，**设计如此**）；它们**没有表可填**，
点「修改」进不去属预期。
- **本批（§F.F 收口）已交付回填脚本** —— 但注意目标集**不是**上面这 5 个（它们是**仅附件型**、
  `form_id=None`，**不建实例是设计如此**，不在目标集）。真正的目标是**另一类**：
  `maintenance_item.form_id IS NOT NULL AND form_instance_id IS NULL`。

### F.F.1 §F.F 收口（2026-10-08 第三批）：存量「有表无实例」回填

**新写路径已正确（零产品代码改动）**：`archive_entry_service.create_material` 在
`form_id is not None and item.form_instance_id is None` 时调
`form_service.open_manual_instance(...)` 并回填 `item.form_instance_id`（同事务）——
**本批不动这段代码**，只补存量。

**生产库实证（断点定位）**：材料 `250`（`maintenance_item`，10:11:48）**已有**实例 `195`，
而其前 14 秒的材料 `249`（10:11:34）**没有**实例 —— 说明「建材料带实例」的逻辑恰在这两条
之间上线；`249` 是**上线前**的残留。

**存量计数（写死）**：

| 分类 | 口径 | 条数 | 本批处置 |
|---|---|---|---|
| **目标** | `form_id IS NOT NULL AND form_instance_id IS NULL` 且所属 `archive.deleted_at IS NULL` | **9** | **回填**（开实例 + 回链） |
| 对照·已有实例 | `form_instance_id IS NOT NULL` | 14 | 不动 |
| 对照·仅附件 | `form_id IS NULL` | 29 | 不动（设计如此，无表可填） |

**脚本**：`backend/scripts/backfill_material_instances.py`

- **目标筛选（写死）**：有表 + 无实例 + 所属档案未软删（三者同时满足）；软删档案下的材料**一律跳过**。
- **动作**：逐条 `form_service.open_manual_instance(archive_id, form_id, year=item.year,
  term=item.term, college_id=item.college_id, department_id=item.department_id,
  created_by=<操作人>，member_user_id=item.user_id)` → 回填 `item.form_instance_id`
  （+ `item.form_version_id`）。
- **口径**：一材料一实例（`seq = 该 (档案, 表, 成员) 的 max+1`，**不复用**他人实例）；
  **幂等**（`form_instance_id` 已非空的行不进目标集 → 复跑第二次目标数 = **0**）；
  **逐行独立事务**（一行失败只回滚该行）；**绝不硬删**（只新增实例 + 回链，无 `session.delete`）。
- **审计**：每条写 `operation_log`（`operation_type=backfill_material_instance`，可审计）。
- **CLI**：`--dry-run`（**默认**，只打印清单 + 对照计数，结尾显式 `rollback()`）／`--apply`
  （写库；启动即打印 `pg_dump` 备份提醒，不代跑）；`--created-by` 可选（默认取材料的 `user_id`）。
- **跑法**：
  1. `docker compose -f docker-compose.prod.yml exec -T -e PYTHONPATH=/app backend \
     python scripts/backfill_material_instances.py`（dry-run，核对 **9 条**清单）；
  2. `pg_dump` 备份生产库；
  3. 同命令追加 ` --apply`；
  4. **收尾判据**：`maintenance_item.form_id IS NOT NULL AND form_instance_id IS NULL`（档案未删）
     = **0**。
- **测试（本批 17 例）**：`backend/tests/test_phase92_backfill_material_instances.py` ——
  目标筛选矩阵（含**档案已软删 → 跳过**）／幂等（回填后复跑目标数 = 0）／
  `run()` 级 **dry-run 不写库** 与 **`--apply` 只写一次**（注入假 factory + 打桩）／
  源码边界（只调 `open_manual_instance`、无 `delete`、`--apply` 非默认、dry-run 含显式 `rollback()`）。
- **门禁实测**：后端 `ruff check app tests scripts` 全绿；`mypy app` 与基线一致；
  `pytest -q` 恢复基线（9 条 `WinError 1225` 无 PG 基线；`test_form_routes_registered` 回归已修）。
  前端 `vue-tsc --noEmit` exit=0；`eslint .` exit=0；`vitest run` 全绿；`vite build` 成功。**未部署**。


### F.G 「保存并提交」保存后仍禁用（**本批已完成** → 见 §F.H）

生产库 MAINT-254（`maintenance_item.id=236`）实证：保存已成功落下 2 条 `archive_revision`
（`revision_no=1/2`，`change_type=save`，16:50:11 / 16:50:17，与页面「已保存于 16:50:17」逐秒对上）
→ **后端无问题**；病根是前端 `materialRevisionNo` 保存后没刷新。改法与测试见 §F.H。

**§G 的 4 条硬约束**（本批遵守）：
① 只改前端；② **不删**"保存"按钮、不改其显隐条件；③ 只补 `moduleRevisionNo` 的赋值来源
（用 `PUT` 返回体）；④ 若 `instance` 拿不到存盘号 → 走**既有的"重新拉一次 ensure/详情"路径**（不新造）。

### F.H 本批已落地（§G + ①，2026-10-08，全门禁绿）

| # | 文件 | 改动 |
|---|---|---|
| H.1 | `frontend/src/views/FormFillView.vue` | `performSaveDraft()` 在 `markSaved()` 之后加 `if (result?.revision_no) materialRevisionNo.value = result.revision_no` —— 用**保存接口已返回**的版本号直接赋值（**不新增请求**）；任务通道实例不落 revision（`revision_no` 为 `undefined`）→ 自守卫，无需判档案类型。修「保存成功 → `isDirty` 归 false 而门槛仍为 0 → 按钮**保存完反而变灰**」 |
| H.2 | `frontend/src/components/ArchiveAttachmentsTab.vue` | 档案级聚合附件表加 `v-if="!projectMemberChannel"`；删掉成员区块里那条**无所指**的副标题 `div.sub-title` 与其失效样式。**`projectMemberChannel` = `!isMaintenance && hasForm === true`**（复用既有 computed，未新造）→ 有表项目档案不再渲染该块（= 原交办 ①，也是 §D「只渲染材料化附件一块」的前半） |

**测试**：`frontend/src/phase92FormFillSubmitGate.spec.ts`（**新增 5 例**，**挂载真实 `FormFillView`**
—— 门槛判据都在 `<script setup>` 里，源码审查证明不了「保存后按钮真的可点」）；
`components/ArchiveAttachmentsTab.spec.ts` 追加 3 例（有表项目档案不渲染 / 维护档案回归 / 仅附件型回归）。

**门禁实测**：`vue-tsc` exit=0；`eslint` exit=0；`vitest` **65 files / 515 passed**（基线 64 / 507 →
+1 文件 +8 例）；`vite build` 成功（pdfjs `eval` 警告为存量噪音）。**后端未改一行**；端点数不变；
无迁移、无新表；**未部署**。

**顺带核实（未改）—— 交办里一条误读**：交办称「`:907` 保存按钮
`:disabled="instance.editable && canSubmitMaterial"` 方向疑似反了」。该行**不是按钮，是
`el-tooltip` 的 `:disabled`**（tooltip 的 `disabled` = 「**不显示**提示」，恰是按钮 `:disabled`
的**逆** → 语义**本已正确**）。真正的「保存」按钮是
`<el-button :disabled="!instance.editable || submittingMaterial">`，**不含** `canSubmitMaterial`。
交办建议的 `:disabled="!instance.editable || !isDirty"` **未采纳**（本仓无「无需保存」判据，
按 `isDirty` 收窄会让 Ctrl+S 与「保存」在无改动时被禁用 = 新行为，超出口径）。

### F.I 本批收尾（2026-10-08 第二批）：§F.C 落地 + §F.A 核实补齐 + §F.F 核实

| # | 文件 | 改动 |
|---|---|---|
| I.1 | `backend/app/services/archive_service.py` | `_archive_has_form` 删掉维护档案的 `archive_has_entries` 兜底；由 `async` 改回**同步纯函数**（去掉 `session` 入参）；PROJECT 的 `batch_has_form` **保留**；装配点 `_to_detail` 的 `await` 去掉 |
| I.2 | `backend/tests/test_phase76_material_list_and_form.py` | 删兜底用例 + 其专用桩（`_HasEntriesSession` / `_ScalarRow` / `import asyncio`）；其余用例改同步直调；**新增** `batch_has_form` 防回归钉子。本文件 **18 例全过** |
| I.3 | `frontend/src/views/ArchivesView.vue` | 上传弹窗「档案类型」**只留「项目档案」**（去掉「手工档案」）+ 三处注释同步；筛选器 `advanced.archive_type` **不动** |
| I.4 | `frontend/src/phase92ManualUpload.spec.ts` | 首例改为断言「有 `项目档案` / 无 `手工档案` / 无 `维护档案`」 |
| I.5 | `backend/scripts/plan_phase92_project_attachment_cleanup.py` | **新增**：§F.D 的**只读**「清零 / 迁移方案生成器」（无 `--apply`，结尾 `rollback()`） |
| I.6 | `docs/phase92-backlog-fix.md` | 本节 + §F.0 / §F.A / §F.C / §F.D / §F.F / §F.Z 同步；并订正上一轮把 `batch_has_form` 误列为"待删兜底"的说法 |

**门禁实测（本批）**：后端 `ruff check app tests scripts` **All checks passed**；
`mypy app` **16 errors / 6 files**（与基线一致，改动文件 0 错）；
`pytest -q` **1264 passed / 9 failed / 10 skipped**（9 条全为 `WinError 1225` 无本地 PG 基线；
另 `tests/test_previews.py::test_ticket_rejects_tampering` 为已知 flaky，本批失败集里没有它）。
前端 `vue-tsc --noEmit` exit=0；`eslint .` exit=0；`vitest run` **65 files / 515 passed**；
`vite build` 成功。**未部署**。

### F.Z 待办与阻塞

1. **§F.D 存量方案（下一批）**：本批已交付**只读生成器**
   `backend/scripts/plan_phase92_project_attachment_cleanup.py`（逐行归属 + 建议处置，无 `--apply`）。
   在生产库跑一次并把输出确认，确认后才出 `--apply` 版。
   范围已收窄为**形态 A 的 1 行**（形态 B 5 行 + 成员链 5 行按建议为**保留只读**）。
2. **口径已定（无需再问）**：§F.D 的 `POST /archives/{id}/entries/upload` 终判 = **定案 (a)**
   （维护档案 ∪ 仅附件型项目档案；**仅「有表」项目档案 400**）—— 理由与连动见 §F.D。
3. **§F.E 与 §F.D 同批**（依赖其链路切换）。
4. **§F.F 存量实例缺口** → **本批已交付回填脚本**（`backend/scripts/backfill_material_instances.py`，见 §F.F.1）：目标 = `maintenance_item.form_id IS NOT NULL AND form_instance_id IS NULL` 且档案未删（**9 条**）；待在生产库先 `--dry-run` 核对、再 `--apply`。
5. **编号异常（只登记）**：`247` / `249` 的 `archive_type=PROJECT` 但 `archive_no` 以 `M-` 开头
   —— 类型与编号前缀不一致，处置留后续批次。
6. **§F.B 已完成**：生产库已 `--apply`（3 条软删、`prev_status` 可恢复、已写 `operation_log`），
   复核 `series_key IS NULL` = **0** → §F.C 前置满足。

### F.W 不做 / 边界（本批）

- ❌ 无迁移、不重建任何表；❌ 不动 `series_key` 的 `:form=N` 语义（"该档案该出哪张表"）；
- ❌ 不动整档提交闸门（协作人全 ready → 负责人提交）；❌ 不动权限族判据（复用同一族）；
- ❌ 不回填存量历史版本（Phase 93 已定）；❌ 不改 `bootstrap_data` 权限授予。
---

## §G 手动上传改为「只建档（必须选表）」→ 到详情用「新增材料」填写 —— 新批（2026-10-08 第三批）

> **编号说明**：本节的 `§G` 是**新批编号**（承接本文档的 §A ~ §F），与 §F.H 里提到的
> 「**原交办** §G」（保存按钮 4 条硬约束）**不是一回事**。

### G.1 口径（写死）

手动上传 = **只登记档案**，不再当场填内容：

1. **必须选表**：弹窗里「主题 → 表格 → 学期 → 名称 / 栏目 / 学院 / 负责人 / 学年」填完点
   「**建档**」；不选表 → 就地提示「请选择表格」，不提交；
2. **删除文件控件**：弹窗不再有「上传文件」行（旧的「上传文件／选择在线表格」并列形态下线）；
3. **建档后停在列表**（**不跳转**填报表 / 详情），提示
   「**已建档，请到档案详情 →「材料清单」→「+ 新增材料」开始填写**」；
4. 「栏目」改为**只读回显**（由所选主题派生），不再让用户在下拉里另选。

### G.2 后端改动

- **`archive_service.create_archive` 新增一道闸**（紧随 `MAINTENANCE → 400` 之后）：
  `if file is None and form_id is None and not allow_plain:` → **400「请选择表格」**
  （`INVALID_PARAMETER`）。旧口径「文件与表都缺 → 放行（空档案起步）」**取消**。
- **`allow_plain` 收窄为维护链内部专用**：仅 `maintenance_chain_service.create_project_archive`
  （学院下发的项目档案：表格 / 负责人随后在 `configure_project` 里挂）传 `allow_plain=True`；
  手动通道一律**必须**带 `form_id`。
- `endpoints/archives.py` 该端点的 summary / description 同步改写（「手动通道必须选表」）。
- 建档链**未动**：`create_archive` 收到 `form_id` 后仍走 §A 已落的
  `open_manual_instance`（开实例）+ `archive_entry_service.create_material`（同事务建材料并回链）
  —— **一材料一实例**，见 §F.F。

### G.3 前端改动（`frontend/src/views/ArchivesView.vue`）

- 删 `type UploadMode` / `uploadMode` ref / `onFileChange` / 表单里的 `file` 字段；
  删 `collectCategoryIds` / `categoryIncludes` 两处死代码；`formOptionsFiltered` 收窄为**只按主题过滤**；
- `submitUpload()` 重写：**先** `if (!form.form_id) { ElMessage.warning('请选择表格'); return }`；
  载荷只带 `form_id: form.form_id`（不带文件）；成功后
  `uploadVisible = false` + `ElMessage.success('已建档，请到档案详情 →「材料清单」→「+ 新增材料」开始填写')`
  + `await load()`（**不**走 `router.push({ name: 'form-fill' })`）；
- 模板：删「上传文件 / 选择表格」单选页签、删「文件」表单项与原生 `<input type="file">`；
  「栏目」改为只读回显（`v-if="categoryHint"`）；弹窗底部**只留一个「建档」按钮**
  （删原「选表建档并去填写」）。

### G.4 测试

- 后端 `tests/test_phase92_manual_upload.py`：
  - `test_manual_create_requires_form_or_file` —— 文件与表都缺 → **400「请选择表格」**（取代原
    「允许空档案」用例）；
  - `test_manual_create_with_form_id_opens_instance_and_material` —— 打桩
    `form_service.open_manual_instance` + `archive_entry_service.create_material`，断言
    `created.form_instance_id == 640` 且建材料的 `form_instance_id == 640`、`kind == 'M'`（装配穿透）；
  - `test_source_gate_order` —— 源码钉住「请选择表格」闸排在 `MAINTENANCE → 400` 之后，
    且形如 `if file is None and form_id is None and not allow_plain:`。
- 前端 `frontend/src/phase92ManualUpload.spec.ts`：新增 `describe('Phase 92 §G …')` 4 例 ——
  无「上传文件」页签 / 无「文件」行 / 无 `type="file"` / 无 `uploadMode` / 无 `useForm`；
  含「请选择表格」前置闸；载荷 `form_id: form.form_id`；底部为 `>建档</el-button>`
  （非「选表建档并去填写」）；并把旧「建档成功 → 开详情」断言改写为 §G 的「停在列表 + 提示去新增材料」。

### G.5 与 §A 的关系

§G **取代** §A.2 / §A.3 的三条：`A.2`「建档时文件可选」、`A.3-3`「两者都缺放行（空档案起步）」、
`A.3-1`「建档后打开档案详情」。§A 其余（MAINTENANCE 400、不自动提交、完成路径零新造）**继续有效**。

## §H 删除「新增表格」功能（维护档案 + 有表项目档案）—— 与 §G 同批（2026-10-08）

### H.1 口径（写死）

**一材料一张表**：不再支持「在同一档案下、对同一张表**再开一份副本**」。此口径与 §G 是
**同一条主线**（把旧的「多表格副本」模型收敛成「一材料一张表」）；两批必须同做，**不然**会出现
「建档已不再有表格选项、而填报页还能新增表格」的半截状态。

**保留**（不动）：`maintenance_assignment.copies` 列及其 schema；`/…/instances/{id}/siblings`
端点（任务通道只读查看 `copies>1` 多份仍要用，`form_engine._first_instance_of_archive` 亦依赖）；
「删除这张表」能力。

### H.2 前端

- `views/FormFillView.vue`：删「新增表格」按钮、删预设表弹窗（`AppFormDialog`）、删副本平铺块
  （`<FormInstanceCard v-for="cid in copyInstanceIds">`）；连带删相关状态与函数
  （`addFormVisible` / `addFormSubmitting` / `presetForms` / `presetLoading` / `addFormId` /
  `copyInstanceIds` / `copyCards` / `registerCopyRef` / `openAddForm` / `submitAddForm` /
  `loadPresetForms` / `onCopyDeleted` / `saveAllCopies` / `loadCopies`）与 3 处 import；
  `load()` 去掉 `loadCopies()`、`onMounted` 去掉 `loadPresetForms()`；
  **新增** `const hasForm = computed(() => (instance.value?.fields?.length ?? 0) > 0)`，
  提交门槛改写为 `canSubmitMaterial = hasForm && (isDirty || hasContentVersion)`
  （**无表 → 提交按钮恒灰**）。
  > **偏差**：本仓**没有** `form_schema_snapshot` 字段（原设想判据），故 `hasForm` 取
  > **当前实例的字段定义长度** `instance.fields.length > 0`（实例内容 + 字段定义由
  > `GET /archive-forms/instances/{id}` 一并返回）。
- `api/forms.ts`：删 `addInstanceForm`（**保留** `listForms`）；`listInstanceSiblings` 前端不再引用
  （后端端点**保留**）。

### H.3 后端

- `api/v1/endpoints/forms.py`：删 `POST /archive-forms/instances/{instance_id}/add-form` 端点
  （及其 `InstanceAddFormRequest` import）；`list_instance_siblings` 端点的 description 改写为
  「只读返回本人同档案的全部表实例（供审核端 / 任务项查看 `copies>1` 的多份表）」。
- `services/form_service.py`：删 `add_instance_form()`；`list_instance_siblings()` **保留**
  （docstring 改为只读用途）。
- `schemas/forms.py`：删 `class InstanceAddFormRequest`。

### H.4 测试

- `frontend/src/phase80ProjectScope.spec.ts`（源码审查）：填报页 `FormFillView.vue` 中
  `新增表格` / `新增一份表格` / `copyInstanceIds` / `listInstanceSiblings` / `addInstanceForm` /
  `openAddForm` / `registerCopyRef` / `presetForms` **一律不出现**；并钉住
  `const hasForm = computed(` 与 `hasForm.value && (isDirty.value || hasContentVersion.value)`。
- `frontend/src/phase92FormFillSubmitGate.spec.ts`：`Setup` 增 `hasForm` 字段；新增 2 例 ——
  **无表**（`fields: []`）→ `canSubmitMaterial` 恒灰；**有表**（`fields` 非空）→ 门槛与旧口径一致。
- 后端 `tests/test_form_engine.py::test_form_routes_registered`：期望路由表**去掉**
  `/archive-forms/instances/{instance_id}/add-form`，其后 `methods` 下标整体前移 1
  （本批**回归修复**：§H 删端点后该断言先红，已同步改期望值）。
- 「删除这张表」「`copies>1` 仍可打开 / 保存 / 提交」由既有用例继续覆盖（本批未改其代码路径）。

### H.5 门禁（§G + §H + §F.F 收口 同批）

见 §F.F.1 末尾「门禁实测」与本节 §H.4 的测试清单。

### H.6 遗留（本批只登记，下批清理）

- `frontend/src/components/FormInstanceCard.vue` **已无任何产品代码引用**（仅
  `phase92FormFillSubmitGate.spec.ts` 里一处 `vi.mock` 指向它）→ 建议随下批删除该组件并同步移除桩。
- 后端若干**历史注释**仍含「新增表格」字样（`form_service.py` 两处说明性注释、
  `maintenance_chain_service.py` 配置段注释）—— 均属历史脉络说明，**不影响行为**，本批未清理。

## §I 「材料 / 实例」模块完整整改（交办 §1~§5，2026-10-08 第四批）

> 交办的编号（§1~§5）与本文档既有的编号（§1~§7 为最早一批、§A~§H 为后续批次）**不同源**。
> 本节把交办逐条映射到已有小节 / 本批落地，并给出**两条落点更正**（§3 / §2 各一条，均带实证）。
> 全文仍遵守禁用词约束（因此涉及既有兜底文案时只描述、不逐字引用）。

### I.0 交办 §1~§5 ↔ 本文档映射（先核后做）

| 交办节 | 内容 | 状态 | 落点 |
|---|---|---|---|
| §1 | 存量「有表无实例」回填 | **已完成（生产库 dry-run 已跑）** | = §F.F.1：`backend/scripts/backfill_material_instances.py` + 17 例单测。**dry-run 目标 1 条**（item `255` → archive `263`）；差额 7 条为**孤儿材料**（见 §I.9）；落库待 `pg_dump` 后 `--apply` |
| §3 | 别把「没实例」伪装成「无权限」 | **本批落地** | §I.2（含**落点更正**） |
| §2 | 「我维护的档案」要含我是成员的项目档案材料 | **本批落地（候选 A）** | §I.3（**落点更正 + 定稿口径 + 测试清单**） |
| §4 | 删掉填报页「新增表格」 | **已完成** | = §H（前端产品代码零 `新增表格`；后端 `add_instance_form` 端点已删） |
| §5 | `ON DELETE SET NULL` 孤儿治本 | 只出方案（本批不动代码） | §I.5 |

### I.1 交办 §1 存量回填 —— 已完成（= §F.F.1）

交办给出的**机制根因**（`maintenance_item.form_instance_id` 的外键是 `ON DELETE SET NULL`
→ 实例被删，材料上的指向被清空，材料留存）与 §F.F.1 的**断点证据**（材料 `250`（10:11:48）
有实例 `195`；`249`（10:11:34）无实例 → 逻辑在两条之间上线）**互补**：前者解释「为什么会出现」，
后者证明「新写入路径何时起就不再漏」。收尾判据不变：

```sql
-- 必须归零
SELECT count(*) FROM maintenance_item mi JOIN archive a ON a.id = mi.archive_id
WHERE mi.form_id IS NOT NULL AND mi.form_instance_id IS NULL AND a.deleted_at IS NULL;
```

生产库 dry-run 实测（2026-10-08）：目标 **1 条**（item `255` → archive `263`，reason = 有表无实例 → 开实例并回填）；对照 = 已有实例 22 条、仅附件（无表）30 条。纯 SQL 口径的 8 条里，有 **7 条**是 `archive_id IS NULL` 的**孤儿材料**，被脚本按「所属档案存在」正确排除 —— 明细与处置见 §I.9。

### I.2 交办 §3 文案与门槛 —— 本批落地

#### I.2.1 落点更正（实证，非照抄）

交办把「打开 / 定位材料实例」的路径写在 `archive_entry_service`。**实测该文件没有这条路径**：

- 它只有**补建**实例（`_bind_form_instance`，建失败**返回 `None` 且不报错**）与**读**实例内容
  （`_write_entry_data` / `_current_content`，`form_instance_id is None` 时**静默 `return`**）；
- 「打开 / 定位实例」的唯一路径是 **`form_service.open_archive_instance`**
  （`GET /archives/{archive_id}/form-instance`，前端 `utils/archiveNavigation.openArchiveEntryForm`
  → `api/archives.openArchiveFormInstance`）。

而这条路径**恰好同时**是交办说的「403 / 404 双源」：

| 位置 | 原行为 | 语义 |
|---|---|---|
| 上一层 `archive_service.ensure_can_edit_archive` | 403（`DATA_SCOPE_DENIED`）→ 前端映射「无权限访问该资源」 | **真权限**问题，保留不动 |
| 本函数 `instance is None` | 404「该档案没有可编辑的在线表格」→ 前端映射成**通用 404 兜底文案**（含「无权查看」字样，本批不改其字面） | **状态**问题，被读成权限问题 |

→ **落点更正：`form_service.open_archive_instance`**（不是 `archive_entry_service`）。

#### I.2.2 三处改动（符号定位）

| # | 落点 | 改法 |
|---|---|---|
| 1 | `form_service.open_archive_instance` | `instance is None` → **400 + 文案「该材料尚未生成可填写的表格，请刷新页面重试，必要时联系管理员」**（`ErrorCode.INVALID_PARAMETER`）；删掉旧 404 文案。上层 403 **保留** |
| 2 | `frontend/src/utils/error-message.ts` | 新增「**404 透出后端原文**」（`fallback` 去空白后为空才回落到**既有的通用 404 兜底文案**）；`40300` / `40301` / `40302` 仍收口成「无权限访问该资源」；400 本就透传 `fallback`（回归钉子） |
| 3 | `archive_service._archive_capabilities` + `maintenance_chain_service.mark_member_ready` | `confirm_blocked_reason` **新增一档**（**同一句文案**）；服务层**同口径 400 拒绝** |

#### I.2.3 「三处同源」（本项目的权限 / 门槛铁律）

| 处 | 位置 | 表现 |
|---|---|---|
| ① 能力位 | `_archive_capabilities()` → `confirm_blocked_reason` | 入口**照常显示**，原因下发 |
| ② 服务层闸门 | `mark_member_ready()` | 同口径 **400**（不能只靠前端置灰） |
| ③ 前端动作位 | `resolvePrimaryAction()` → `{ disabled, disabledReason }` | **零改动**：Phase 91b「乙」早已把 `confirm_blocked_reason` 接到 `disabled` / `disabledReason` |

条件与边界（**不误伤**）：

- 新档**只在「已分配到表格」的分支**（`assigned_scope` 非空）里判；**附件模式**仍走原来的
  「请先上传附件再确认」，判据不变。
- 「仅附件」材料（`form_id is None`）**不算**缺实例 —— 闸门只看「**有表却没实例**」。
- **不改**：协作人对**自己**材料的写权；协作人对**别人**材料只读（预览 / 下载）。
- `mark_member_ready()` 的闸门置于「该成员的部分已完成」判定**之后** —— 已完成的部分先报
  「请联系负责人重新开放」，与能力位「成员未 ready 才给入口」同序。

#### I.2.4 测试

- 新增 `backend/tests/test_phase92_material_instance_message.py`（**10 例**）：
  ① 打开实例无实例 → `40001` + 文案（行为）；② 源码回归：旧 404 文案已消失、新文案在；
  ③ 能力位缺实例 → 原因下发；④ 不缺 → 原因为 `None`（不误伤）；⑤ 装配回归（那句话真写在
  `_archive_capabilities` 里）；⑥ `mark_member_ready` 缺实例 → 400 且**未写库**（`flushed is False`）；
  ⑦ 正向对照：有实例时**照常置 `ready` + 推信号**；⑧ 仅附件不算缺实例；⑨ 新档在 `else` 分支
  （附件判据仍在且在前）；⑩ 成员定位仍按 `CONTRIBUTOR`。
- `frontend/src/api/http.spec.ts`：新增 1 例 —— `40001` 与 `40400` 均透出后端原文；
  取不到 message 时回落通用文案；`40300` / `40301` / `40302` 仍收口。
- `frontend/src/utils/archiveActions.spec.ts`：新增 1 个 `describe`（**3 例**）——
  后端下发原因 → 「确认」`disabled: true` + `disabledReason` 原文；原因清空 → 可点、不残留；
  未下发原因 → 可点。

#### I.2.5 门禁

见 §I.6。

### I.3 交办 §2 列表可见性 —— 落点更正 + 两条候选路线（**本批未改代码**）

#### I.3.1 实测（交办的**前半对、后半反了**）

交办写：「`list_my_items()`（`/maintenance/mine`），而 `/maintenance/mine` 是**按派发行投影**的」。
逐条实测：

| 端点 / 函数 | 投影维度 | 结论 |
|---|---|---|
| `GET /maintenance/mine` → `list_my_items()` → `repo.item_page(user_id=...)` | **`MaintenanceItem.user_id`** | **已经是材料维度**。且「+ 新增材料」的归属 = **操作人本人**（`add_archive_entry`：项目档案 `default_owner = principal.user_id`）→ **负责人自己建的材料本来就能看到**；只有「**协作人**建的、而我是负责人」才看不到 |
| `GET /maintenance/self/assignments` → `list_self_assignments()` → `list_assignments(force_user_id=...)` | **`MaintenanceAssignment` 行**（`select(MaintenanceAssignment, MaintenanceItem)` 外连接） | **这才是「按派发行投影」的那条**。`assignment_id IS NULL` 的材料（材料直建的产物）在此**必然看不见** |

**谁在消费**（决定症状落在哪个界面）：

- `frontend/src/components/MyMaintenancePanel.vue`（**「我维护的档案」**面板，挂
  `TaskCenterView`，学院 / 教研室 / 管理端）→ `listSelfAssignments` → `/maintenance/self/assignments`
  = **派发行投影** ← **交办描述的「教研看不到」就是这条**
- `frontend/src/components/TeacherArchiveTabs.vue`（教师端「我维护中的档案」）与
  `DashboardView.vue`（工作台）→ `listMyMaintenanceItems` → `/maintenance/mine` = 材料维度

→ 交办 §2 的**结果集口径是对的**（「① 有 `maintenance_assignment` 的项 ∪ ② 我作为
`archive_member` 的档案下的 `maintenance_item`」正是**派发行列表**的扩充），
**落点标签（`/maintenance/mine`）写错了** —— 按交办 §2 全句看，指的是**同一条列表**。

#### I.3.2 定稿：采纳**候选 A**（用户已定，本批实施）

**为什么不是 B**：症状面板 `MyMaintenancePanel.vue` 消费 `/maintenance/self/assignments`；
B 改的是 `/maintenance/mine`（教师端 / 工作台那条）——**改了但修不到症状**。三方对齐：

| 事实 | 结论 |
|---|---|
| 症状面板 = `MyMaintenancePanel.vue`（项目中心 →「我维护的档案」） | 它消费 `/maintenance/self/assignments` |
| 该端点 `list_assignments` **外连接** `MaintenanceAssignment` | `assignment_id IS NULL` 的材料**天然看不见** |
| 新模型「+ 新增材料」直建的材料**没有派发行** | 这是「教研是负责人也看不见」的**唯一**真因 |
| `/maintenance/mine` 已是**材料维度** | 改它 = 修不到症状（B 无效） |

**口径（写死）**：

| 项 | 定稿 |
|---|---|
| 改哪里 | `list_assignments` 的 **`force_user_id` 分支**：把「**我是成员的项目档案**下、`assignment_id IS NULL`、**未作废**的材料」作为**合成行**并入 |
| 可见范围 | 我 **OWNER** → 该档案**全部**材料；我 **CONTRIBUTOR** → **只我自己那条**（`item.user_id == 我`） |
| 排除 | `item.status == 'cancelled'` **不列**；**已归档**项目档案（`archive.status == 'archived'`）**不进**本面板（沿用现有分桶）；已软删档案（`archive.deleted_at` 非空）跳过 |
| 行字段 | 与现有行对齐；`assignment_id = **null**`；`member_role` 取 `archive_member.role`；`owner_name` 取 `archive.responsible_user_id` |
| 操作列 | `assignment_id == null` 的行 → **隐藏**「撤销 / 删除记录」（两者都按 `assignment_id` 打接口）；**保留**「材料 / 提交记录」「查看」 |
| 去重 | 同一 `item_id` 两路命中 → **只出现一次**（优先保留**有派发行**的那条） |
| 不改 | 派发行的写逻辑、材料归属、归档 / 作废口径 |

**连带（A 的前提，必须同批）**：

1. `MaintenanceAssignmentRow.assignment_id` → **改可空**（`backend/app/schemas/maintenance.py`
   + `frontend/src/api/maintenance.ts` 各一处）；
2. `MyMaintenancePanel.vue` 对 `assignment_id == null` 的行**隐藏**「撤销 / 删除记录」；
3. `onView`（「查看」）对 `assignment_id == null` 的行**跳过** `getSelfAssignmentDetail`
   （该接口按 `assignment_id` 取详情），直接用列表行垫底打开弹窗 —— 不这么做，「查看」点开即报错。

**分页口径**：出现合成行时，该分支改为「派发行取全量 → Python 合并去重 → 再分页」，
`total` = 合并后条数；**无合成行时完全走原路径**（配置页行为零变化）。

**状态过滤口径**（写明，避免歧义）：派发行过滤的是 `maintenance_assignment.status`
（`draft/active/paused/cancelled`）；合成行没有派发行，只有材料状态
（`draft/finalized/cancelled`）。故：请求 `cancelled` → 合成行恒为空（合成行本就排除作废材料）；
请求 `active`（「维护中」）→ 收全部非作废材料（直建材料无派发生命周期，与「派发行保持 active」同序）；
请求其它值 → 按材料状态精确匹配。

#### I.3.3 本批 §2(A) 测试清单

| # | 用例 | 期望 |
|---|---|---|
| 1 | OWNER + 该档案材料**无派发行** | 「我维护的档案」**能看到**（含协作人建的那条） |
| 2 | CONTRIBUTOR | **只看到自己**那条（不含负责人 / 别人的） |
| 3 | 既有派发行的维护项 | 照常出现（回归） |
| 4 | 已作废材料 | 不列出 |
| 5 | 已归档项目档案 | 不进（回归） |
| 6 | `assignment_id == null` 的行 | **无**「撤销 / 删除记录」，但有「材料 / 提交记录 · 查看」 |
| 7 | 同一 item 两路命中 | 只出现一次 |


### I.4 交办 §4 删除「新增表格」—— 已完成（= §H）

复核判据（可随时重跑）：

```bash
# 前端**产品代码**（排除 *.spec.ts）应为 0
grep -rn "新增表格" frontend/src --include=*.vue --include=*.ts | grep -v ".spec.ts"
# 后端端点应为 0（只剩历史注释）
grep -rnE "add_instance_form|InstanceAddFormRequest" backend/app
```

### I.5 交办 §5 治本评估（`ON DELETE SET NULL` 孤儿）—— 只出方案，不动代码

**风险**：删实例 → 材料变「有表无实例」，且**不可察觉** —— 这正是 §1（= §F.F.1）的来源。

**入口**：填报页「删除这张表」（`DELETE /archive-forms/instances/{instance_id}`）。
本批**未核**该端点删前是否校验「仍被材料引用」（属 §5 评估范围，交办要求本步不动代码）。

**三个选项（推荐 a）**：

| 选项 | 做法 | 代价 |
|---|---|---|
| **a（推荐）** | **禁止直接删实例**：删前校验 `maintenance_item.form_instance_id == :instance_id` 且未作废 → 有则 **400**「该表格仍被材料引用，请先删除该材料」；要删表就走「删材料」（连带删实例） | 纯服务层闸门，**零迁移**；与既有「一张表 = 一个材料」的新模型同向 |
| b | 删实例时**连带**软删 / 删材料 | 改 `FK` 行为 → **需要数据库迁移** —— 与「本模块无迁移」约束冲突 |
| c | 不改结构，只在运维脚本里定期扫「有表无实例」并回填（= §1 常态化） | 治标；需要长期跑批 |

**若采纳 a 的交付判据**：`DELETE /archive-forms/instances/{id}` 对「仍被未作废材料引用」的实例
返回 **40001 + 明确文案**；对未被引用的实例维持现有行为（「有内容不能删除」保护不变）。

### I.6 门禁实测（本批 §3 与前端，2026-10-08）

**全绿。** 后端：

| 门禁 | 结果 |
|---|---|
| `ruff check app tests scripts` | **All checks passed**（exit 0） |
| `mypy app` | **16 errors / 6 files**（= 基线，**零新增**；其中 `archive_service.py` 的 2 条在 L2594 / L3351，离本批改动 ~L1711 很远） |
| `pytest` | **9 failed / 1292 passed / 10 skipped**。9 个失败**全是本机无 PostgreSQL 的 `WinError 1225` 基线失败**；passed 较基线（1282）**+10** = 本批新增 `test_phase92_material_instance_message.py` 的 10 例全过 |

前端（`node fe_gate.cjs`，整体 **exit 0**）：

| 步骤 | 结果 |
|---|---|
| `vue-tsc --noEmit` | exit 0 |
| `eslint .` | exit 0 |
| `vitest run` | **65 files / 526 passed**（较基线 522 **+4** = `api/http.spec.ts` +1、`utils/archiveActions.spec.ts` +3） |

本批**未部署**（按硬约束「门禁全绿即停下汇报」）。

### I.7 门禁实测（§2 候选 A，2026-10-08 同批）

**全绿。** 后端：

| 门禁 | 结果 |
|---|---|
| `ruff check app tests scripts` | **All checks passed**（exit 0） |
| `mypy app` | **16 errors / 6 files**（= 基线，**零新增**；本批改动的 `maintenance_chain_service.py` **零报错**） |
| `pytest` | **9 failed / 1311 passed / 10 skipped**。9 条全 `WinError 1225` 无 PG 基线；passed 较本批起点（1292）**+19** = 新增 `test_phase92_member_material_visibility.py` 的 19 例全过 |

前端（`node fe_gate.cjs`，整体 **exit 0**）：

| 步骤 | 结果 |
|---|---|
| `vue-tsc --noEmit` | **exit 0**（首轮 **exit 2**：配置页 `MaintenanceConfigPanel.vue` 有 7 处把 `assignment_id` 当 `number` 用 —— 这是「改可空」的**连带**，已在该页用 `ConfiguredAssignmentRow` **一次性收窄**修掉） |
| `eslint .` | exit 0 |
| `vitest run` | **65 files / 529 passed**（较本批起点 526 **+3** = `MyMaintenancePanel.spec.ts` 新增的 3 例） |

本批**未部署**。

### I.8 §2(A) 交付清单（本批改动文件）

| # | 文件 | 改动 |
|---|---|---|
| 1 | `backend/app/schemas/maintenance.py` | `MaintenanceAssignmentRow.assignment_id` → **可空**（默认 `None`） |
| 2 | `backend/app/services/maintenance_chain_service.py` | 新增 `merge_rows_by_item`（纯函数）/ `list_member_project_materials` / `_member_material_rows`；`list_assignments` 的 `force_user_id` 分支并入合成行 + Python 侧统一分页 |
| 3 | `frontend/src/api/maintenance.ts` | `MaintenanceAssignmentRow.assignment_id` → **可空** |
| 4 | `frontend/src/components/MyMaintenancePanel.vue` | `onView` 对合成行跳过详情接口；`onCancel` / `onDeleteRecord` 加空值护栏；新增 `canOperateAssignment`，模板据此**不渲染**「撤销 / 删除记录」 |
| 5 | `frontend/src/components/MaintenanceConfigPanel.vue` | 新增 `ConfiguredAssignmentRow`（本页行**必有派发行**）并一次性收窄 —— 修「改可空」引发的 7 处 tsc 报错 |
| 6 | `backend/tests/test_phase92_member_material_visibility.py` | **新增 19 例**（纯函数去重 5 + SQL 口径 5 + 状态过滤 4 + 组装 / schema 2 + 装配回归 3） |
| 7 | `frontend/src/components/MyMaintenancePanel.spec.ts` | **新增 3 例**（判定位 / 合成行「查看」不调详情接口 / 合成行「撤销 · 删除记录」不发请求） |

**未动**（按 §I.3.2「不改」）：派发行的写逻辑、材料归属、归档 / 作废口径、`/maintenance/mine`（B 路线不做）。

### I.9 孤儿材料清理（本批新发现，2026-10-08）

#### I.9.1 发现（§1 dry-run 的副产物）

§1 回填脚本在生产库 dry-run 出**目标 1 条**（item `255` → archive `263`），
而非纯 SQL 口径的 8 条。差额 **7 条**是 `archive_id IS NULL` 的**孤儿材料**（不属任何档案）：

| item | archive_id | 状态 | 说明 |
|---|---|---|---|
| `23` / `182` / `183` / `185` / `189` | 空 | `cancelled` | 已作废的历史材料 |
| `209` / `210` | 空 | `draft` | 从未提交、无归属 |

脚本判定 = 「有表无实例 **且** 所属档案存在」——孤儿**无档案**，回填实例无意义
（生成后无处挂靠），排除**正确**。故 §1 目标数由「纯 SQL 8 条」收敛为「可回填 1 条」。

#### I.9.2 「退场」在本项目 = `status='cancelled'`（作废留档，零迁移）

`MaintenanceItem` **没有 `deleted_at`**；退场语义由 `status` 承载
（`draft` = 编辑中 / `finalized` = 已提交过 / `cancelled` = 作废）。
既有产品路径「撤销维护配置」（`maintenance_chain_service` L1646 起）即「**不删记录**，
配置与维护项状态都改 `cancelled`，通知教师并留审计」。孤儿清理**沿用同口径**：
置 `cancelled`，**不硬删**。故本项**零迁移**（不改表结构）。

#### I.9.3 决策（写死）

| 集合 | 判据 | 动作 |
|---|---|---|
| `209` / `210` | `archive_id IS NULL` **且** `status='draft'` | 置 `cancelled`（退场留档） |
| `23` / `182` / `183` / `185` / `189` | `archive_id IS NULL` **且** `status='cancelled'` | **不动**（历史留档） |

`finalized` 的孤儿**不在目标集**：其含已提交内容，退场须人工单独判断，脚本**不自动处理**。

#### I.9.4 脚本与用法

`backend/scripts/retire_orphan_materials.py`（dry-run 默认 / `--apply`；单行独立事务；
写 `operation_log`，`operation_type=retire_orphan_material`）。用法与 §F.F.1 同：

    docker compose -f docker-compose.prod.yml exec -T -e PYTHONPATH=/app backend \
      python scripts/retire_orphan_materials.py          # dry-run（默认，只打印）
    docker compose -f docker-compose.prod.yml exec -T -e PYTHONPATH=/app backend \
      python scripts/retire_orphan_materials.py --apply  # 备份后落库

收尾判据：`archive_id IS NULL AND status='draft'` = **0**。本脚本与 §1 回填**互不干涉**
（本脚本**不改** `form_instance_id`，§1 脚本**不改** `status`）。

#### I.9.5 测试

`backend/tests/test_phase92_orphan_retire.py`：目标筛选矩阵（4 态）、`decide` 次序、
`run()` dry-run 不写库 / `--apply` 只写一次、源码边界（**绝不硬删**、`--apply` 非默认、
显式 `rollback()`）、SQL 条件钉死。

#### I.9.6 落地前的**可见性复核**（2026-10-08，生产 dry-run 后追加）

生产 dry-run 目标 **4 条**（`209` / `210` / `219` / `222`；更正 §I.9.3 的条数口径）。
`--apply` 前**追加一次代码复核**，结论：**「`archive_id IS NULL`」不等于「不可达」**，
故**落地前必须先核 `assignment_id`**。

代码实证（三条，均带行号）：

1. 教师端「我维护的档案」= `list_assignments` 的 `force_user_id` 分支，**只按 `MaintenanceAssignment`
   过滤**（`maintenance_chain_service` L1434-1442），**不按 `maintenance_item.status`、也不按 `archive_id`**；
   §2(A) 新增的合成行则**要求 `archive_id IS NOT NULL`**（L1221）——
   故**无档案材料不经合成行，仍可经派发行出现**。
2. 行的状态列取 `item_status`（`MaintenanceAssignmentRow.item_status`），前端 `isCancelledRow`
   据此把行标为**「已撤销」并给出「删除记录」入口**（`MyMaintenancePanel.vue` L317-319 / L740）——
   退场**会改变教师所见**，并在该行上**多出一个硬删入口**。
3. `archive_id IS NULL` 在本项目是**配置流材料的正常「未建档」态**（L733-736 重置、L6706 revive），
   首次打开会**自动建档**（L2587-2597 / L2711-2715）；而 `status='cancelled'` 的材料**禁止补建**
   （L2666-2667 抛 `已作废的维护项不能补建档案`）—— 退场会把「看得见的行」变成「打不开的行」。

判据（写死）：退场目标 = `archive_id IS NULL` **且** `assignment_id IS NULL` **且** `status='draft'`
（三者同时成立 = 派发行与合成行**都够不到** = **真不可达**）。

落地前先跑这一条只读 SQL 分流：

```sql
SELECT id, user_id, assignment_id, status, created_at
FROM maintenance_item
WHERE archive_id IS NULL AND status = 'draft'
ORDER BY id;
```

- 4 条全为 `assignment_id IS NULL` → 当前脚本即可安全 `--apply`；
- 有 `assignment_id` 非空 → 该条是**教师在用的活行**，**不得退场**；脚本目标集须先加 `assignment_id IS NULL`。

**本批动作：§I.9 脚本已交付但**未 `--apply`**；等上表分流结果再定。**

### I.10 门禁实测（§1 dry-run 实测 + §I.9 孤儿退场，2026-10-08 同批）

| 项 | 结果 |
|---|---|
| `ruff check app tests scripts` | **All checks passed** |
| `mypy app` | **16 errors / 6 files**（= 基线，**零新增**；新脚本在 `scripts/`，不在 mypy 范围） |
| `pytest -q` | **9 failed / 1330 passed / 10 skipped**（9 条为无 PostgreSQL 的 `WinError 1225` 基线失败；passed 较 §2 批 1311 **+19** = 本批新增全过） |
| `fe_gate.cjs` | **exit 0**（tsc 0 / lint 0 / vitest **65 files / 529 passed**；本批未动前端） |

本批**未部署**。

### I.11 本批交付清单（§1 dry-run 实测 + §I.9）

| # | 文件 | 改动 |
|---|---|---|
| 1 | `backend/scripts/retire_orphan_materials.py` | **新增**：孤儿材料退场（`archive_id IS NULL` + `draft` → `cancelled`，作废留档；dry-run 默认；单行独立事务；写审计） |
| 2 | `backend/tests/test_phase92_orphan_retire.py` | **新增 19 例**（目标矩阵 5 + `decide` 4 + `run()` 3 + 常量 / 源码边界 7） |
| 3 | `docs/phase92-backlog-fix.md` | 本节（§I.9 孤儿清理 + §I.10 门禁 + §I.11 清单；§I.0 / §I.1 回填 dry-run 实测） |

**未动**：前端（本批零前端改动）、§1 回填脚本、任何产品写路径。

## §J 项目档案「成员确认状态」 relocate + 填报页按钮改造（2026-10-08 第五批）

交办口径**写死**，本批**只动前端**（交办 C 的连带删除经核实已在 §H 完成，见 J.4）。

### J.1 口径（写死）

| # | 口径 | 落点 |
|---|---|---|
| ① | **项目档案**（**有表 / 无表都**）详情页「材料清单」页签**下方**显示「成员确认状态」：列 = 成员 / 角色 / 状态；状态只显示**已确认（ready）**与**未确认（pending）**；**纯展示，不放操作按钮** | `ArchiveEntryContent.vue` 材料清单底部 |
| ② | 填报页**不再显示**「项目成员进度（负责人可见）」整块（整块删除） | `FormFillView.vue` |
| ③ | **项目档案**填报页去掉「保存并提交审核」，改为「**保存并退出**」；维护档案**保持不变** | `FormFillView.vue` 按钮区 |
| ④ | 填报页「**新增表格**」一并删除（与 §H 同口径） | `FormFillView.vue`（**§H 已完成**，本批仅核实） |

### J.2 改动 A：详情页「成员确认状态」

- **落点**：`frontend/src/components/ArchiveEntryContent.vue` —— 材料清单表格**下方**（只读提示之下）。
- **数据源**：复用 `listProjectMembers(archiveId)`（`api/maintenance.ts`，返回
  `member_id / user_id / name / role / status`），**不新增接口**。
- **渲染条件**：仅 `archiveType === 'PROJECT'` 渲染；维护档案不渲染。
  **有表 / 无表都渲染**（仅附件型项目档案同样显示，`content` 页签在两类下都存在）。
- **列**：成员（`name` 缺省回落 `#user_id`）/ 角色（`OWNER` → 负责人、`CONTRIBUTOR` → 协作人）/
  状态（`ready` → 「已确认」且 `success`，其余 → 「未确认」且 `info`）。
- **prop 传递**：`ArchiveDetailDrawer` 给 `ArchiveContentTab` **补** `:archive-type="detail.archive_type"`；
  `ArchiveContentTab` 透传给 `ArchiveEntryContent`（外壳本就持有 `archiveType`，此前未下传）。

### J.3 改动 B：填报页（`frontend/src/views/FormFillView.vue`）

1. **删「项目成员进度」整块**：模板卡片（含内层 `el-table`）、`projectMembers` ref、
   `loadProjectMembers()`、`load()` 内的调用、`listProjectMembers` import —— 一并删除。
   该请求**不被提交校验使用**（只喂那张卡片），故**连数据一起删**，不是只删渲染。
2. **按钮区按档案类型分流**（新增判定 `isProjectArchive = instance.archive_type === 'PROJECT'`）：
   - 维护档案：`[保存] [保存并提交]` —— **不变**；
   - **项目档案**：`[保存草稿] [保存并退出]` —— 删除原「保存并提交审核」与「确认并提交」两处入口；
   - 任务通道实例（既非维护、也非项目）：**不变**（本批未涉及）；
   - 归档后修改（`can_submit_amend`）：**优先级最高、保持不变**（Phase 83 唯一提交入口）。
3. **「保存并退出」实现** `onSaveAndExit()`：
   - `isDirty` → 先 `performSaveDraft()`（失败即 `notifyError` 并**中断**，不跳转）→ 成功后提示「已保存」；
   - 随后返回来源页 —— 复用既有 `backToList()`（项目档案 → `/archives`，任务通道 → `/task-center`），
     与右上角「返回档案中心」**同口径**；
   - **不做任何提交 / 审核**。

### J.4 改动 C：连带删除 —— **本批核实：已在 §H 完成，零代码改动**

`grep` 实证（本批复核）：

- `frontend/src/api/forms.ts`：**无** `addInstanceForm`（§H 已删，仅存 `listForms`）；
- `backend/app/api/v1/endpoints/forms.py`：**无** `add_instance_form` 端点（只剩 `siblings` 只读列举）；
- `backend/app/services/form_service.py`：**无** `add_instance_form()`（仅历史注释提及）；
- `frontend/src/views/FormFillView.vue`：**无**「新增表格」/ `addInstanceForm` / `copyInstanceIds` /
  `listInstanceSiblings`。

`frontend/src/phase80ProjectScope.spec.ts` 的 §H 用例标题改为**显式**点出
「MAINTENANCE 与 PROJECT 都不显示新增表格」（断言不变）。

### J.5 测试（新增）

| # | 用例 | 期望 |
|---|---|---|
| 1 | 项目档案（有表）→ 材料清单下方出现「成员确认状态」 | 含负责人 + 协作人；已确认 / 未确认标签 |
| 2 | 项目档案（无表，`hasForm=false`） | 同样出现 |
| 3 | 维护档案（`archiveType='MAINTENANCE'`） | **不出现** |
| 4 | 填报页挂载（项目 / 维护） | **无**「项目成员进度」块 |
| 5 | 项目档案填报页 | 有「保存草稿」+「保存并退出」；**无**「保存并提交审核」「新增表格」 |
| 6 | 点「保存并退出」 | 有改动 → 先 `saveFormDraft` 再返回；无改动 → 直接返回（不调保存） |
| 7 | 维护档案填报页（回归） | 仍是 [保存] + [保存并提交] |

### J.6 门禁实测（2026-10-08）

| 项 | 结果 |
|---|---|
| `ruff check app tests scripts` | **All checks passed** |
| `mypy app` | **16 errors / 6 files**（= 基线，**零新增**；本批零后端改动） |
| `pytest -q` | **9 failed / 1330 passed / 10 skipped**（9 条为无 PostgreSQL 的 `WinError 1225` 基线失败；passed 与上批持平 = 零后端改动） |
| `vue-tsc --noEmit` | **exit 0**（0 error） |
| `eslint .` | **exit 0** |
| `vitest run` | **66 files / 539 passed**（较上批 65 files / 529 passed **+1 文件 / +10 例** = 本批新增全过） |
| `vite build` | **exit 0**（**重跑**得到：`frontend/dist` 523 文件、`index.html` 正常、入口 `index-M8gri3HA.js`） |

> `vite build` 的**首轮在本机僵死**：日志停在 `✓ 2405 modules transformed.`（emit 阶段再无任何输出），
> 约 17 分钟后进程被清掉，且 `dist` 已被 `emptyOutDir` 清空而未写出 —— **这是构建环境问题，
> 不是代码问题**（同一份源码、同一条命令，清掉残留进程后重跑即 **exit 0**，十几秒出货）。
> 教训已记入技能 §34。

本批**未部署**（按硬约束「全门禁绿即停下汇报」）。

### J.7 决策登记（偏差与边界）

- **交办 B 的行号已过期**：交办写「新增表格约 `:846-855`、两条 `notifyError` 在 `:159/:192`」——
  §H 之后 `FormFillView.vue` **已无该段**（行号对不上），故 ④ 只核实、不重复删。
- **维护档案按钮文案**：交办写「维护档案 `[保存草稿] [保存并提交]`（不变）」，实测维护档案的
  保存按钮文案是「**保存**」（`isMaintenanceArchive ? '保存' : '保存草稿'`）—— 按「不变」处理，
  **不改维护档案文案**（避免无意改口径）。
- **归档后修改优先级最高**：项目档案若已归档且本人为申请人，填报页仍是「提交审核 / 提交」
  （Phase 83 唯一入口），居 `isProjectArchive` 分流**之前** —— 本批未动。
- **成员确认状态为纯展示**：不提供任何操作按钮（含「重新开放 / 标记完成」），与 ① 一致。

## §K Phase 95 · 材料 / 表格的权限与约束（交办 §0~§6，2026-10-08 第六批）

> 交办写「先把 403 的真实接口写进文档 §J」；§J 已被 Phase 92 第五批（成员确认状态 relocate）占用。
> 本批落 **§K**，在 K.0 给交办 §0~§6 ↔ 本文档映射。全文禁用词四项自检为 0。

### K.0 交办 §0~§6 ↔ 本文档映射（先核后做）

| 交办 | 内容 | 本文档 | 本批状态 |
|---|---|---|---|
| §0 | 四条口径（写死） | K.1~K.4 | 全部落地 |
| §1 | 「新增表格」彻底移除 | K.1 | 前端残留清零（1 处真残留已删 + 5 处改为**符号级**守卫） |
| §2 | 学院「修改」报无权限 | K.2 | **实测定位到真凶接口，已修** |
| §3 | 删除权分级（审核前不动数据） | K.3 | 已落地 |
| §4 | 一个档案至少留 1 条材料 | K.4 | 已落地 |
| §5 | 门禁 | K.6 | 全绿 |
| §6 | 硬约束 | K.8 | 逐条复核 |

### K.1 §1「新增表格」彻底移除 —— 前端残留清零

#### K.1.1 开工前实测（全库扫描，不设任何上限）

交办称「全前端残留 6 处」。实测**正好 6 处**，但性质分两类：

| 文件 | 处数 | 性质 | 处置 |
|---|---|---|---|
| `frontend/src/components/FormInstanceCard.vue` | 1 | **真残留**：§H 删掉入口后它成了**孤儿组件**，全仓只剩一个 `vi.mock` 引用它 | **删除整文件** |
| `frontend/src/phase80ProjectScope.spec.ts` | 2 | 反向守卫（`describe` 名称 1 + `not.toMatch(/新增表格/)` 1） | 改为**符号级**守卫 |
| `frontend/src/phase92MemberStatusRelocate.spec.ts` | 3 | 文件头说明 1 + 用例标题 1 + `not.toContain` 1（另有 1 行 `vi.mock`） | 删 `vi.mock`；标题与 `not.toContain` 保留为反向守卫 |
| `frontend/src/phase92FormFillSubmitGate.spec.ts` | 0 | 无「新增表格」字样，但有 1 行 `vi.mock('@/components/FormInstanceCard.vue')` | 删那 1 行 `vi.mock` |

后端 `form_service.py` 4 处 / `maintenance_chain_service.py` 1 处 / `docs/` 若干处均为**历史注释与变更记录**，
不是功能代码（见 K.9-1）。

#### K.1.2 改法（写死）

1. 删 `frontend/src/components/FormInstanceCard.vue` —— 留着会误导后人以为多开副本入口还在；
2. 删**两处** `vi.mock('@/components/FormInstanceCard.vue', ...)`（`phase92MemberStatusRelocate.spec.ts` 与
   `phase92FormFillSubmitGate.spec.ts` 各 1 行）—— 组件已不存在，留着会让 Vite 解析失败；
3. 两侧 spec 的断言从「锁中文文案」改为「锁**已删符号**」：
   `copyInstanceIds` / `listInstanceSiblings` / `addInstanceForm` / `openAddForm` / `registerCopyRef` /
   `presetForms` / `FormInstanceCard`。与 skill「源码审查 `not.toContain` 要锁代码形态、别锁裸词」同族；
   顺带让前端对「新增表格」字面量的命中数**归零**；
4. 新增一条**防复活**断言（落在 `phase80ProjectScope.spec.ts`）：`components/FormInstanceCard.vue` **文件不存在**
   （按 `process.cwd()` 定位，不用 `import.meta.url`）；同处再断言填报页源码不含该组件引用。

### K.2 §2 学院「修改」报无权限 —— 实测定位（本批核心）

#### K.2.1 症状与调用链（按**行为**追，不按交办给的文件名）

1. 详情页「归档文件」页签（`components/ArchiveOutcomeTab.vue`）行内「修改」→
   `ArchiveDetailDrawer.openFormInstanceForEdit()` → `utils/archiveNavigation.openArchiveEntryForm()` →
   `api/archives.openArchiveFormInstance()` = `GET /archives/{archive_id}/form-instance`；
2. 该调用**成功**（理由见 K.2.3）→ 前端 `router.push('/forms/instances/{id}?archive_id=…')`；
3. 填报页 `FormFillView.load()` 的第一步 = `api/forms.getFormInstance()` =
   **`GET /archive-forms/instances/{instance_id}`**（`endpoints/forms.py`，`summary="读取填报实例"`，
   只挂 `Depends(get_current_principal)`，**没有任何权限码依赖**）；
4. 服务层 `form_service.get_instance()` → **`_assert_instance_visible(for_write=False)`**。

**403 真凶 = `form_service._assert_instance_visible()` 末尾那句**：

```python
raise forbidden("无权访问该表格实例", ErrorCode.DATA_SCOPE_DENIED)   # = 40302
```

前端 `utils/error-message.ts` 把 `40302` 统一改写成「无权限访问该资源」—— 现场看到的正是这句。

#### K.2.2 为什么落在这里（PROJECT 分支只认「成员」）

`_assert_instance_visible` 的 PROJECT 分支（Phase 82 §2.1 写的）只做一件事：

```python
member = await _project_member_row(...)      # 查 archive_member
if member is not None:
    ...（本人 / OWNER / CONTRIBUTOR 范围判定）...
# member is None → 穿透到函数末尾 → 403
```

而项目档案的 `archive_member` 只放 **OWNER / CONTRIBUTOR（教师）**；**学院管理员不是成员** →
`member is None` → 直接落到末尾 403。**读实例被 403，填报页第一步就挂**。

`for_write=True`（`PUT /archive-forms/instances/{id}/draft` → `save_draft`）走**同一分支** →
**保存也会 403**。所以「只修读、不修写」= 「能打开但存不了」，两处必须同批改。

#### K.2.3 交办三条候选逐一排除（带证据）

| 交办候选 | 实测结论 |
|---|---|
| ① 打开 / 定位实例端点的权限码 | `GET /archives/{id}/form-instance` 挂 `_update_checker = require_permissions("archive:update")`；`ensure_can_edit_archive` 的归档锁对 `maintenance:override` **放行**，学院持有该码 → **这条不 403**（交办 §1 的判断成立） |
| ② `project_instance_edit_gate` / `_ensure_archive_instance_editable` 的 `_college_tier` | 两处都调 `can_delete_project_content_directly`，学院命中 → 逐行 `can_edit_form` 为 **true**（「修改」按钮因此**可见**）→ **不是写闸**（交办 §1 的判断成立） |
| ③ 「修改」走 `versions[].can_edit_form` 另一条路 | 逐行能力位由 `project_version_capabilities` → `project_instance_edit_gate` 产出，同上，**不是 403 源** |

**真 403 是一处交办没有点名的函数**：`_assert_instance_visible`（**读可见性**）。
Phase 82 与 Phase 91b 两次加「管理员档」时都只改了**可编辑性**，**漏了读可见性** ——
于是「能力位说能改、后端读却 403」，正是「权限三处同源」里被漏掉的第四处。

#### K.2.4 改法（复用既有族判据，零新规则）

`form_service._assert_instance_visible` 的 PROJECT 分支，在「非成员」情况下补**管理员档**：

```python
# Phase 95 §2：PROJECT 非成员管理员（超管 / 学院 override 本院 / 教研 configure 本室）
# 必须能打开原表 —— 归档后「修改」正是这条路。判据与 project_instance_edit_gate
# 的 _college_tier / _dept_tier 同源，不新造规则。
_college_tier = can_delete_project_content_directly(principal, archive)
_dept_tier = principal.has_permission(
    "maintenance:override", "maintenance:configure", require_all=False
) and _org_scope_ok(
    principal,
    college_id=getattr(archive, "college_id", None),
    department_id=getattr(archive, "department_id", None),
)
```

- **读**（`for_write=False`）：命中管理员档 → `return`（放行）；
- **写**（`for_write=True`）：再调一次 `project_instance_edit_gate` 取 `(editable, reason)` ——
  与逐行能力位**同一个真源**；`editable` 为真才 `_ensure_archive_instance_editable` 后放行，
  不然 `403`。这样「能力位说能改」与「后端真能写」再次对齐；
- **无关人（非成员 + 非管理员）**：落回原 `403`，读也不放行。

#### K.2.5 若为跨院数据

`_dept_tier` 走 `_org_scope_ok`（**同院**才成立）；`_college_tier` 的 `maintenance:project:dispatch`
档是既有口径（学院管理员持该码）。**本次不放宽任何跨院范围**：异院学院管理员仍 403。
上线后若仍复现，按 K.2.6 的 curl 复核，汇报口径写「同院才放行」。

#### K.2.6 复现与回归（部署环境执行）

```bash
# ① 详情页那一步（应 200）
curl -sS -H "Authorization: Bearer $TOKEN" "$BASE/api/v1/archives/$ARCHIVE_ID/form-instance?form_instance_id=$INSTANCE_ID"
# ② 填报页第一步（修复前 40302「无权访问该表格实例」；修复后应 200）
curl -sS -o /tmp/r.json -w '%{http_code}\n' -H "Authorization: Bearer $TOKEN" "$BASE/api/v1/archive-forms/instances/$INSTANCE_ID"
```

#### K.2.7 测试

| # | 用例 | 期望 |
|---|---|---|
| 1 | 学院 → 已归档**项目**档案实例（非成员）`get_instance` | 200（不再 403） |
| 2 | 教研（本室）→ 同上 | 200 |
| 3 | 超管 → 同上 | 200 |
| 4 | 异院学院管理员 → 同上 | 仍 403 |
| 5 | 无关教师（非成员非管理员）→ 同上 | 仍 403 |
| 6 | 学院 → `save_draft`（`for_write=True`）已归档项目档案 | 200（写入真源 = `project_instance_edit_gate`） |
| 7 | 学院 → 未归档但 `submitted` 的项目档案实例写 | 403（与逐行能力位同源） |
| 8 | 维护档案通道回归 | 逐字不变 |

### K.3 §3 删除材料权限分级（审核前不动数据）

#### K.3.1 口径（写死）

| 角色 | `DELETE /archive-entries/{entry_id}` 的行为 |
|---|---|
| 超管 | **直接真删**（级联内容版本 / 附件 / 归档 PDF / 物理文件） |
| 教研（`maintenance:configure` 且**本组织范围**） | 仅当 `archive.review_kind == ARCHIVE_AMEND_DRAFT`（「修改中」）→ **置 `status='cancelled'`（作废留档）**，**不动真数据** |
| 学院（`maintenance:override`） | **拒绝 403** |
| 教师 | **拒绝 403** |

判别键 = **`maintenance:configure`**（学院只持 `maintenance:override`，不持 `configure`；
教研两个都持，故必须用 `configure` 区分）。

#### K.3.2 落点与代码（符号定位）

- `archive_entry_service.can_delete_maintenance_material`：重写为
  「`is_super → True`；`configure` + **本组织范围** + `review_kind == ARCHIVE_AMEND_DRAFT → True`；其余 `False`」；
- `archive_entry_service.can_delete_project_version`：同口径（`owner_user_id` 形参保留，不再参与判定）；
- `archive_entry_service._delete_capability`（前端行内 `can_delete` 能力位）：**直接等值**
  `can_delete_maintenance_material` —— 删掉原先对「已归档项目档案」的额外收窄（那段会让学院档仍 `True`，与新口径相悖）；
- `archive_entry_service.delete_maintenance_material` 三步：
  1. 权限闸（新口径）→ 不过则 `403`「无权限删除该材料；超级管理员可直接删除，教研需在「修改中」提交审核」；
  2. §4「至少留 1 条」闸（见 K.4）；
  3. 分流：**超管** → 抽出的 `_hard_delete_material()`（原级联体逐字保留）；
     **教研** → `_cancel_material_for_amend()`：`status='cancelled'` + 审计
     （`operation_type=UPDATE`、`detail.action='cancel_material'`）→ 返回 `{"cancelled": True, ...}`；
- `archive_service._settle_amend_products`（`settle=True` = 审核通过 / 免审直通）：追加调用
  `archive_entry_service.purge_amend_cancelled_materials()` —— 把**本轮修改中作废**的材料真删。
  「本轮」= `MaintenanceItem.updated_at >= form_service._archive_review_scope_start(archive)`
  （复用既有作用域判据）。**取不到起始时间 → 不删**并记 warning，避免误删历史留档；
  退回分支（`settle=False`）：**不真删、不恢复**（材料保持 `cancelled`）；
- 审计：**作废**写 `action='cancel_material'`；**真删**沿用 `action='delete_material'` —— 两条各写一条 `operation_log`。

#### K.3.3 连带影响面（同一函数族，必须一起看）

| 消费方 | 影响 |
|---|---|
| `delete_entry_revision`（删材料的历史记录） | 与材料删除**同源** → 一并收紧（教师 / 学院不再可删；教研仅「修改中」） |
| `delete_archive_attachment`（**项目档案**分支） | 同上（维护档案分支仍走 `can_write_entry`，Phase 81 契约不动） |
| `_entry_reads` 的行内能力位 `can_delete` | 随之收敛 → 前端按钮**自动隐藏**（前端不重算判据） |
| 前端 `ArchiveEntryContent.onDeleteRow` 的确认文案 + 成功提示 | 按「超管直删 / 教研走审核」两态改文案；成功提示读响应体 `cancelled` |
| `can_delete_project_version` 的调用方（`DELETE /archives/{id}/versions/{vid}`、`ArchiveDetail.can_delete_version`） | 未归档项目档案只剩超管可删（**边界，见 K.9-3**） |

#### K.3.4 测试

| # | 用例 | 期望 |
|---|---|---|
| 1 | 超管删除材料 | 真删（级联数 > 0）+ 审计 `delete_material` |
| 2 | 学院删除材料 | 403 |
| 3 | 教师（本人 / 负责人）删除材料 | 403 |
| 4 | 教研**未**在「修改中」删除 | 403 |
| 5 | 教研**在**「修改中」删除 | 200；`status='cancelled'`；内容 / 版本 / 附件 / 实例**都还在**；审计 `cancel_material` |
| 6 | 审核通过（`_review_amend` approve） | 本轮作废的材料**真删**（`maintenance_item` 行消失） |
| 7 | 审核退回 | 材料**仍 `cancelled`**，数据仍在 |
| 8 | 能力位 `_delete_capability` 矩阵 | 超管 True；学院 / 教师 False；教研仅「修改中」True |

### K.4 §4 一个档案至少留 1 条材料

#### K.4.1 判据与文案（写死）

删除前统计该档案**未作废**材料数（`status != 'cancelled'`），再减去「本次目标若未作废」的那 1 条：
**剩余 < 1 → 400**，文案 =

```
该档案只剩一份材料，不能删除。如需清空，请先作废/停用整个档案
```

（`ErrorCode.INVALID_PARAMETER` = 40001）

- 真删与 §3 的「作废式删除」**两条路径都过本闸**（同一函数入口）；`cancelled` 不计入计数；
- 审核通过时的**内部真删**（`purge_amend_cancelled_materials`）目标本来就是**已 cancelled** 的行 →
  不减少未作废计数，天然满足本闸，故内部路径不重复校验。

#### K.4.2 测试

| # | 场景 | 期望 |
|---|---|---|
| 1 | 未作废 2 条，删 1 条 | 200 |
| 2 | 剩 1 条再删 | 400 + 指定文案 |
| 3 | 该档案未作废 0 条 | 400 |
| 4 | 未作废 1 条 + N 条 `cancelled`，删那 1 条 | 400（`cancelled` 不计入） |
| 5 | 教研「修改中」作废**唯一**一条 | 400（同闸） |

### K.5 变更文件清单

| # | 文件 | 改动 |
|---|---|---|
| 1 | `backend/app/services/form_service.py` | `_assert_instance_visible` 的 PROJECT 分支补**非成员管理员档**（读 / 写分流，K.2.4） |
| 2 | `backend/app/services/archive_entry_service.py` | `can_delete_maintenance_material` / `can_delete_project_version` / `_delete_capability` 重写（K.3）；`delete_maintenance_material` 三步重构 + 抽出 `_hard_delete_material` / `_cancel_material_for_amend` / `_ensure_not_last_material`；新增 `purge_amend_cancelled_materials` |
| 3 | `backend/app/services/archive_service.py` | `_settle_amend_products` 通过分支追加本轮作废材料的真删（K.3.2） |
| 4 | `frontend/src/components/FormInstanceCard.vue` | **删除整文件**（K.1） |
| 5 | `frontend/src/phase80ProjectScope.spec.ts` | 保留既有符号级守卫；**新增** Phase 95 §1 防复活断言（组件文件不存在 + 填报页无引用） |
| 6 | `frontend/src/phase92MemberStatusRelocate.spec.ts` / `phase92FormFillSubmitGate.spec.ts` | 各删 1 行 `vi.mock('@/components/FormInstanceCard.vue')`（组件已删） |
| 7 | `frontend/src/components/ArchiveEntryContent.vue` | 删除确认文案与成功提示按「超管直删 / 教研走审核」两态（K.3.3） |
| 8 | `frontend/src/api/archiveEntries.ts` | `deleteArchiveEntry` 返回体补 `cancelled?: boolean` |
| 9 | `backend/tests/test_phase95_material_permission.py` | **新增**：§2 读 / 写矩阵 + §3 删除权与 amend 真删 + §4 至少留 1 条 |
| 10 | `backend/tests/`（既有契约） | 按 K.7 更新被推翻的断言 |
| 11 | `backend/app/api/v1/endpoints/archive_entries.py` | `DELETE /archive-entries/{id}` 的 summary / description 改为 Phase 95 §3 分级口径 |
| 12 | `backend/app/services/archive_service.py`（文案） | `delete_archive_version` 的 docstring / 403 文案与 `_archive_capabilities` 的注释改 Phase 95 §3 口径 |

### K.6 门禁实测（交办 §5，2026-10-08）

后端解释器 = `backend/.venv/Scripts/python.exe`（实测**存在**且 `pytest` / `mypy` / `ruff` 齐备）。

| 门禁 | 命令 | 结果 |
|---|---|---|
| ruff | `python -m ruff check app tests` | **All checks passed!**（exit 0） |
| mypy | `python -m mypy app` | **16 errors / 6 files = 基线**（本次改动文件零新增） |
| pytest | `python -m pytest -q -p no:cacheprovider`（全量） | **9 failed / 1356 passed / 10 skipped**；9 条失败**全部**是 `ConnectionRefusedError [WinError 1225]`（本机无 PostgreSQL 的既有基线） |
| 前端 tsc | `node_modules/vue-tsc/bin/vue-tsc.js --noEmit` | exit 0 |
| 前端 lint | `node_modules/eslint/bin/eslint.js .` | exit 0 |
| 前端 vitest | `node_modules/vitest/vitest.mjs run` | **66 files / 541 passed**（新增 `test_phase95_material_permission.py` 25 例；`phase80ProjectScope.spec.ts` +2 例防复活断言；539 → 541） |
| 前端 build | `node_modules/vite/bin/vite.js build` | **exit 0 / 24.09s**（首轮僵死在 emit 阶段、`dist` 被清空；按技能 §34 清掉残留进程 + `dist` 已空后重跑即出货） |

- `ruff format --check` **不是**本仓门禁（对全仓 178 个既有文件都报「would reformat」），故只跑 `ruff check`。
- 后端全量 pytest 已**重跑一次**复核（本机文件写入有延迟生效，见 `~/.workbuddy/MEMORY.md`）。

### K.7 被推翻的既有契约（一览表）

| 测试 | 旧契约 | 新契约 | 处置 |
|---|---|---|---|
| `test_phase73_material_ops.py::test_delete_matrix_unarchived` | 未归档：本人可删、教研可删 | 本人不可删；教研未在「修改中」不可删 | 改断言 |
| `test_phase73_material_ops.py::test_delete_matrix_archived` | 负责人不可删、教研可删、超管可删 | 教研未在「修改中」不可删 | 改断言 |
| `test_phase82_project_archive_parity.py`（`can_delete_project_version` 矩阵） | 未归档：负责人 / 学院档 / 教研档可删 | 只剩超管；教研须「修改中」 | 改断言 |
| `test_phase90_delete_and_review_scope.py::test_delete_version_draft_matrix` | 未归档：负责人 / 学院档 / 教研档可删 | 只剩超管 | 改断言 |
| `test_phase90_delete_and_review_scope.py::test_delete_version_archived_matrix` | 学院档免「修改中」可删 | 学院档**不可删** | 改断言 |
| `test_phase90_delete_and_review_scope.py::test_delete_version_void_treated_like_archived` | 学院档可删 | 学院档不可删 | 改断言 |
| `test_phase90_delete_and_review_scope.py::test_delete_capability_converges_for_archived_project` | 已归档项目档案：学院档 True | 学院档 False | 改断言 |
| `test_phase90_delete_and_review_scope.py::test_delete_capability_keeps_maintenance_behaviour` | 维护档案：教研 True | 教研仅「修改中」True | 改断言 |
| `test_phase82_project_archive_parity.py::test_capabilities_assembly_includes_can_delete_version` | 负责人（未归档）`can_delete_version=True` | 只剩超管 | 断言主体改用超管 |
| `test_phase73_material_ops.py::test_delete_material_cascades_and_nulls_current_version` / `..._file_cleanup_failure_does_not_block` | 负责人可触发真删 | 真删仅超管 | 主体改超管；桩补 `session.scalar`（§4 计数） |
| `test_phase73_material_ops.py::test_delete_material_owner_forbidden_when_archived` | 已归档负责人 403 | 负责人**任何状态** 403 | 只改用例说明 |
| `test_phase90_delete_and_review_scope.py::test_attachment_delete_gate_uses_delete_authority` | 源码契约含 `can_delete_project_content_directly` | **无需改**：项目分支本就走删除权；第二闸门的学院档豁免仍在（学院已过不了第一闸） | 保留 |

### K.8 交办 §6 硬约束逐条复核

| 硬约束 | 复核 |
|---|---|
| 无迁移、不新建表 | 零迁移：删除权靠既有 `status` / `review_kind`；「本轮作废」用既有 `updated_at` + `review_record` 判 |
| 不改 `bootstrap_data` 权限授予 | 未动（只读 `maintenance:configure` / `override` 判别键） |
| 判据复用同一族 | §2 复用 `can_delete_project_content_directly` + `_org_scope_ok`；§3 复用 `can_delete_*` 族；§4 复用 `status` 口径 |
| §2 必须先实测 | K.2 给出调用链、真凶接口、响应码与三条候选排除证据 |
| 改前读原文用精确锚点 | 全部按符号名 + 唯一上下文锚点，逐条 `count == 1` 校验后才写盘 |
| 源码审查 spec 先剥注释 | 新增 / 改写的源码契约断言一律先剥 `#` 与 docstring |
| `el-table` spec 先 `await nextTick()` | 前端 spec 用 `await ready()` 提级工厂 |
| 文档禁用词 | 四项自检 = 0 |

### K.9 遗留与边界（本批不做）

1. 后端 `form_service.py`（4 处）与 `maintenance_chain_service.py`（1 处）里的「新增表格」字样属**历史注释**；
   `docs/` 里的属变更记录 —— 保留可追溯，本批不清（清了会丢「为什么删」的脉络）。
2. `DELETE /archive-entries/{id}` 的 §4 闸**只覆盖该端点**；独立的「作废」端点（`cancel_archive_entry`）本批**未加**该闸，登记为下批评估项。
3. **未归档项目档案的文件版本删除**：新口径下只剩超管（教研要求「修改中」，未归档时 `review_kind` 为空）—— 属口径连带；若需放宽请明示。
4. 学院 / 教研对**项目档案附件**的删除权（走同一函数）同步收紧，与 §0-3「删除材料」同尺。
5. 异院管理员仍 403（K.2.5）。
6. `_assert_instance_visible` 的修复**只覆盖 PROJECT**；维护档案与任务通道分支逐字未动。
