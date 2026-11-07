# Phase 93 方案：项目档案「历史记录」沿用维护档案（含回退）

> 落档：2026-10-07 | 来源：用户拍板（"填表的项目档案，像维护档案一样…历史记录沿用维护档案"+"要回退"+"不回填"）
> 状态：**已实施 · 门禁全绿 · 未部署** | **无数据库迁移**（复用既有 `archive_revision`）| 前置 Phase 92 剩余条目：已抽检确认全部收口

## 0. 一句话

把项目档案的「历史记录」从**文件版本**（`archive_version`）换成**内容版本**（`archive_revision`），
支持 **预览 · 回退 · 删除** —— 与维护档案**同一套语义、同一套组件**。

## 1. 口径（写死，勿再翻）

| 项 | 结论 |
|---|---|
| 数据表 | **复用 `archive_revision`** —— 其 `maintenance_item_id` 本就允许为空 = **档案级 revision** |
| **粒度** | **一次保存/提交 = 一条档案级 revision**（`maintenance_item_id = NULL`）；`content_json` = 该档案全部实例内容的**聚合**：`{ "<form_instance_id>": {…content…}, … }` |
| 写入时机 | 保存草稿 → `save`；提交审核 → `submit`（关联生成的归档 PDF）；**回退 → `restore`**；附件增删 → `attachment` |
| **回退语义** | 选任一历史版本 → **新增**一条 `restore`（内容 = 被恢复版本）—— 不覆盖、不删除历史；`v1→v2→v3`，恢复 v1 → 新增 v4（内容=v1） |
| 删除 | **非当前版本可删**；**当前版本不可删**（400 明确文案，不是撞外键） |
| 「归档文件」页签 | **保留不动** —— 文件版本 ≠ 内容版本，两条链并存 |
| **存量数据** | **不回填**（用户拍板）—— 老项目档案历史记录为空，页面加一句「历史记录自 2026-10-08 起产生」 |

## 2. 为什么必须"整档聚合快照"

项目档案是「表 × 人」（一个档案下多张实例、每张可能多人）。若按实例分散成多条 revision：
- **回退不原子**（跨多条一起回，失败即半截）
- 历史列表出现"同一时刻 N 条"噪音

→ **一次动作 = 一条档案级 revision**，快照里带全部实例内容。维护档案仍走 material 维度（`maintenance_item_id` 非空），两者**共用同一张表、同一个写入函数**。

## 3. 后端改动

1. **抽共用写入函数**（维护档案与项目档案都调，不许各写一份）：
   `record_archive_revision(session, archive, *, change_type, content, pdf_version_id=None, title=None, note=None)`
   - 维护档案：`maintenance_item_id` = 该材料（现有行为不变）
   - 项目档案：`maintenance_item_id = NULL`（档案级）
2. **写入点（仅 PROJECT）**：保存草稿 → `save`；提交审核 → `submit`（带 `pdf_version_id`）；**回退 → `restore`**；附件增删 → `attachment`
3. **端点**：**优先复用**维护档案已有的 revision 端点（列表 / 回退 / 删除），把"材料维度"参数**放开为可选**；不新增语义重复的接口（若确需新路径，命名 `…/archive-revisions` 并在 `docs/api.md` 登记）
4. **权限（复用同一族，不新造）**：
   - 预览 = 可读即可
   - **回退 / 删除** = 超管 / 学院 / 教研（**教研必须处于「修改中」**）+ 教师归档后只读
   —— 与 phase92 §3「归档后修改」、§2.7「删除权分级」同一族（`can_delete_project_content_directly` / `_org_scope_ok`）
5. **审计**：回退 / 删除各写一条 `operation_log`（detail 带 revision_id、revision_no、change_type）

## 4. 前端改动

- `frontend/src/components/ArchiveHistoryTab.vue`：**PROJECT 分支数据源从 `detail.versions` 切到 `revisions`**；
  预览走**字段级渲染**（与维护档案同一个渲染），不再走 preview-ticket
- 操作列 = **预览 · 回退 · 删除**（当前版本不可删）
- `ArchiveOutcomeTab.vue`（「归档文件」）**不动**
- 复用现有 `changed` 刷新链（新增材料/上传成功 → 抽屉刷新）
- 历史记录为空时（存量老档案）显示：「历史记录自 2026-10-08 起产生」

## 5. 存量数据

**不回填**（用户拍板）：老项目档案没有 revision → 历史记录页签为空 + 页面提示起始时间。
**不出回填脚本、不动存量数据。**

## 6. 测试清单

| # | 用例 | 期望 |
|---|---|---|
| 1 | 保存草稿 | 生成 1 条 `save` |
| 2 | 提交审核 | 生成 1 条 `submit`，`pdf_version_id` 指向归档 PDF |
| 3 | **回退到 v1** | **新增**一条 `restore`（内容=v1）；历史仍含 v1/v2/… |
| 4 | 回退后 | 当前内容 == 被恢复版本（整档一致） |
| 5 | 删除非当前版本 | 成功 |
| 6 | 删除当前版本 | **400** 明确文案 |
| 7 | 附件增删 | 生成 `attachment` revision |
| 8 | 权限 | 教师归档后只读；教研须「修改中」；超管/学院直通 |
| 9 | 存量老档案 | 历史页签为空 + 显示起始时间提示 |
| 10 | 回归 | 维护档案历史不变；「归档文件」页签不变 |

## 7. 风险 / 不做

| | 说明 |
|---|---|
| 风险 1 | `content_json` 聚合快照体积（大表 × 多实例）→ **只存字段值**，不存渲染结果/附件二进制 |
| 风险 2 | **回退不要顺带改归档 PDF** —— 回退只改**内容**；新的归档 PDF 仍由"提交"环节生成（避免产物与内容错配） |
| 不做 | 不改 `archive_version` /「归档文件」语义；不引入迁移；不新建表；不动整档提交闸门（协作人全 ready）；不建回填脚本 |

## 8. 门禁（本机 npm run 被拦，直调二进制）

- 后端：`.venv\Scripts\python.exe -m ruff check app tests` / `-m mypy app`（**基线 16 errors / 6 files，零新增**）/
  `-m pytest -q`（**基线 9 条 WinError 1225**；`test_previews.py::test_ticket_rejects_tampering` 为伪随机 flaky，不算回归）
- 前端：`npx vue-tsc --noEmit` / `npx eslint .` / `npx vitest run` / `npx vite build`
- **全绿后停下汇报，不部署**

---

## 9. 实施记录（2026-10-08 · 已实施 · 门禁全绿 · 未部署）

### 9.1 后端

| 文件 | 改动 |
|---|---|
| `backend/app/services/archive_entry_service.py` | **新增** `record_archive_revision()`（§3.1 共用写入函数，档案级 `maintenance_item_id=NULL`）、`record_archive_attachment_revision()`（写入点 ④，**非 PROJECT 零操作**）、`_next_archive_revision_no()`（**只数** `maintenance_item_id IS NULL` 的行，与材料维度各自独立计数）、`archive_aggregate_content()`（全实例聚合）、`_archive_attachment_manifest()`（附件清单快照）、`can_administer_project_revision()`（§3.4 回退 / 删除权，复用 `can_delete_project_content_directly` / `_org_scope_ok` / `_REVIEW_KIND_AMEND_DRAFT`，**未新造判据族**）、`list_archive_revisions()` / `get_archive_revision()` / `restore_archive_revision()` / `delete_archive_revision()` |
| 同上 · 写入点 | ① `save`（材料保存路径）；② `submit`（`archive_service.submit_archive` 内，`_archive_type == "PROJECT"` 才落，`pdf_version_id = getattr(archive, "current_version_id", None)`，A/B 两通道共用单一钩点）；③ `restore`（回退自身）；④ `attachment`（材料附件增删 + 成员附件增删各一处） |
| `backend/app/api/v1/endpoints/versions.py` | **新增 4 条端点**（`/archives/{archive_id}/archive-revisions[/{revision_id}[/restore]]`），沿用 Phase 82 的「路由层只验权限码、服务层终判」模式：`_rev_view_checker = archive:view`；`_rev_write_checker = override / configure / project:dispatch / archive:update（任一）` |
| `backend/app/services/archive_service.py` | `submit_archive` 落 `submit` revision 钩（**仅 PROJECT**；`getattr` 兜底既有 SimpleNamespace 测试桩） |

### 9.2 前端

| 文件 | 改动 |
|---|---|
| `frontend/src/api/archiveEntries.ts` | **新增** `listArchiveRevisions` / `getArchiveRevision` / `restoreArchiveRevision` / `deleteArchiveRevision` + 4 个类型（`ArchiveRevisionRow` / `...ListResult` / `...Detail` / `...RestoreResult` / `...DeleteResult`） |
| `frontend/src/components/ArchiveHistoryTab.vue` | **PROJECT 分支数据源从 `detail.versions`（文件版本）切到档案级 `archive-revisions`**；预览走**字段级渲染**（聚合内容按实例分段，标题取材料名；**不再** `preview-ticket`）；操作列 = **预览 · 当时 PDF · 回退 · 删除**（当前版本不出删除）；沿用 Phase 89「最近 5 条 + 查看更多」（展开 key = `archive-revisions`）；空态提示「历史记录自 2026-10-08 起产生」。**移除** `getArchive` / `createVersionPreviewTicket` / `PdfViewer` / `RoleTag` / `isImagePreview` 相关代码（文件版本归「归档文件」页签，未动） |
| `frontend/src/utils/entryContent.ts` | `entryRevisionTypeLabel` 补 `submit → 提交`（档案级版本有 `submit` 类型） |
| 回归受影响 spec | `components/ArchiveHistoryTab.spec.ts`（原 Phase 87 文件版本 describe → 改写为 Phase 93 档案级内容版本，11 例）；`phase87MaintenanceListParity.spec.ts`（源码断言改为「项目档案走档案级内容版本 + 字段级渲染，且**不再**含 `createVersionPreviewTicket`」）；`phase89HistoryRecent5.spec.ts`（补齐 mock 工厂导出，口径不变） |

### 9.3 测试

- **新增** `backend/tests/test_phase93_project_archive_revision.py`（**19 例**）：共用写入函数（聚合 / 传 content 不聚合 + 深拷贝 / `submit` 带 `pdf_version_id`）、附件 revision（PROJECT 写 / 维护档案零操作）、权限矩阵（超管 / 学院 / 教研未归档 / 教研归档须「修改中」/ 教师 / 跨组织 / 非 PROJECT）、回退（新增 restore + 逐实例写回 + 历史仍在 + 审计）、删除（非当前版本成功 + PDF 保留 / 当前版本 400 / 维护档案 400 / 无权限 403）、列表（`is_current` + 能力位 + 读权 403）、单条（聚合内容 / 材料维度行 404）、**整档提交钩子**（PROJECT 落 `submit` revision 且 `pdf_version_id` 正确 / 非 PROJECT 不落）。
- 前端：`ArchiveHistoryTab.spec.ts` **22 例**（维护档案 11 + 项目档案 11），全量 vitest **64 files / 507 passed**。

### 9.4 门禁实测（本机沙箱 · 直调二进制）

- 后端：`ruff check app tests` **All checks passed**；`mypy app` **16 errors / 6 files**（与基线逐条一致，**零新增**）；`pytest -q` **1248 passed / 9 failed / 10 skipped**（9 条全为 **WinError 1225 / ConnectionRefused** 无本机 PostgreSQL 基线，零新增）。
- 前端：`vue-tsc --noEmit` exit=0；`eslint .` **0 error / 0 warning**；`vitest run` **64 files / 507 passed**；`vite build` 成功（pdfjs `eval` 警告为存量噪音）。
- 端点总数 **262 → 266**（+4，全部落 `/archives/...` → Archives 桶 34 → 38），已回填 `docs/api.md` §3。

### 9.5 与方案的偏差

1. **新增 4 条 `…/archive-revisions` 端点**（方案 §3.3 首选项是「复用材料维度端点、把材料参数放开为可选」）：实证评估后改走**档案级独立路径** —— 材料维度端点的 `entry_id` 是路径必填段、响应体是**单材料**内容，硬放开会让「一次动作 = 一条档案级 revision + 全实例聚合」的粒度在接口层失真（回退无法原子、列表出现「同一时刻 N 条」噪音，正是方案 §2 要避免的）。方案 §3.3 亦预留了该出口（「若确需新路径，命名 `…/archive-revisions` 并在 `docs/api.md` 登记」），已登记 §2.21。
2. **`_resolve_entry_form_id` 未纳入本次改动**：Phase 92 §D 已把「配置表解析」抽到 `_resolve_archive_form_id`，本阶段**未触碰**（§6 边界「不动维护档案的配置表解析」同精神）。
3. **回退不生成 PDF**（遵方案 §7 风险 2）：`restore` revision 的 `pdf_version_id` 恒 `None`；新 PDF 仍由「提交」环节生成。

### 9.6 不做 / 边界（已核对遵守）

无迁移、不新建表、**不回填存量**、不改 `archive_version` 语义、「归档文件」页签未动、
整档提交闸门（协作人全 ready）未动、判据复用同族、维护档案历史口径与组件完全不变。

