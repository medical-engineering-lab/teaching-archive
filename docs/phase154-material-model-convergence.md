# Phase 154 · 材料模型收敛（去附件 + 审核中冻结 + 文件材料下游闭环）

> **状态：已实施**（2026-10-18 收口）
> 前置：`docs/phase154-file-material-downstream.md`（计划稿，**只作背景**）
> 现行口径：`docs/当前口径.md` §7「材料模型：两类材料」
> 相关 DR：[DR-008](decisions/DR-008-archive-artifact-rendered-view.md)（部分取代）·
> [DR-009](decisions/DR-009-amend-new-material.md)（补记，裁决不变）

---

## 0. 一句话

档案里的材料**只有两类** —— **在线表格材料**（`form_id` 非空）与**文件材料**
（`form_id IS NULL` + **一条** active `archive_form_attachment`）。原来的「材料 + 多附件」
模型整体下线，连带「任务附件」section、成员附件通道、行内多附件 UI 一起删干净。
**同时**补上一条硬规则：材料进了审核（`submitted` / `reviewing`）后，**全链路只读**，
后端强制、不靠前端置灰。

---

## 1. 为什么必须收敛

| 旧模型的病 | 后果 |
|---|---|
| 一份材料可以挂 N 个附件，另有一套 `archive_member_attachment` | 「这份材料到底交没交」有两个真源，谁都能算，谁都能算错 |
| 同一份东西既能进「任务附件」又能进「材料清单」 | 用户看到两份、只交了一份；审核人看到的是第三份 |
| 附件能力位 `can_manage_attachments` 与内容编辑权耦合 | 归档后「能改附件不能改内容」这类中间态无法表达 |
| 审核期间仍可写 | 申请人提交后再改，审核人看到的内容与最终生效的内容**不是同一份** |

收敛的判据是**「一份材料 = 一个交付物」**：在线表格材料的交付物是「填好的表」，
文件材料的交付物是「那一个文件」。没有第三个交付物，也就不需要第二张附件表。

---

## 2. 数据形态

```
maintenance_item
├── form_id IS NOT NULL  → 在线表格材料
│     └── 内容 = archive_form_instance 的字段值（含表格内的附件字段）
└── form_id IS NULL      → 文件材料
      └── 正文 = archive_form_attachment 中**恰好一条** active 行
                 (maintenance_item_id = item.id AND deleted_at IS NULL)
```

- `archive_form_attachment` 表**保留** —— 它现在是文件材料的**正文存储 + 版本快照来源**，
  不再是「材料的附件列表」。
- `archive_member_attachment` 表**保留只读、不再新写**（历史数据仍要能读）。
- `archive_entry.attachment_manifest_json` **不回写**（历史归档产物照原样可读）。

---

## 3. 端点契约

### 3.1 新增 / 保留（`backend/app/api/v1/endpoints/archive_entries.py`）

| 方法 | 路径 | 用途 |
|---|---|---|
| `POST` | `/archives/{archive_id}/entries/upload` | **上传即建一条文件材料**（唯一入口，`upload_archive_entry_with_file`） |
| `POST` | `/archive-entries/{entry_id}/file` | **替换**文件材料的正文（`replace_material_file`） |
| `GET` | `/archive-entries/{entry_id}/material-file?inline=true\|false` | 文件材料正文（预览 / 下载同一份字节） |

### 3.2 已删除（不要再加回来）

- `GET /archives/{archive_id}/attachments`（附件聚合）
- `POST /archive-entries/{entry_id}/attachments`、`DELETE .../attachments/{id}`（行内多附件）
- `GET /maintenance/projects/{id}/attachments`、`POST` / `DELETE` 成员附件三条
- 前端「任务附件」section、`ArchiveAttachmentsTab.vue`、行内附件弹窗（`.attach-dialog-body`）

**守卫**：`backend/tests/test_phase154_removed_attachment_routes.py::test_no_attachment_routes_anywhere`
（遍历全站路由表，确认上述路径**一条都不存在**）。

---

## 4. 审核中全链路冻结

- **判据**：`archive_entry_service.archive_in_review(archive)` → 档案处于 `submitted` / `reviewing`。
- **后端强制**：保存 / 提交材料 / 作废 / 取消确认 / 新增材料 / 归档写入 / 替换文件，
  **全部**在函数入口抛 `archive_in_review`。
- **前端映射**：错误码 `READONLY_ARCHIVE_REVIEWING` → 「档案审核中，暂时只读」；
  按钮同时置灰，但**置灰不是保障**（端点直调同样拦）。
- **为什么**：「提交 ≠ 归档」只说了「没归档不能改」；审核期间能改才是真正的问题 ——
  审核人核对的是快照，申请人改了，审核通过的那一刻写回去的是**别的**内容。

---

## 5. `ATTACHMENT_ONLY` 下游闭环（本 Phase 的真 P0）

任务下发 `ATTACHMENT_ONLY`（**枚举值不改**，界面显示「**仅文件**」）：

| 环节 | 口径 |
|---|---|
| 成员「确认」 | 本人**至少 1 份有效文件材料**才放行；否则 400「请先上传文件材料再确认」 |
| 负责人提交 | 每个非 OWNER 成员都要有 ≥1 份（**实时**复核，不只看 `member.status`） |
| 看板列 | `attachment_count` → 前端列名「文件」 |
| 单一真源 | `maintenance_chain_service._member_file_material_counts` |

**计数口径**（唯一）：`archive_id` 符合 + `user_id` = 成员 + `form_id IS NULL` +
`status != 'cancelled'` + 存在 active `archive_form_attachment`。

### 5.1 「作废不复活」

`mark_member_ready` / `unconfirm_project_member` 的 items 查询**必须**带
`MaintenanceItem.status != "cancelled"`。少了这一条：

```
删文件材料 → 成员退回 pending → 再点确认
→ 循环把**已作废**的材料置 ready → 又算成「完成了一份」
```

守卫（含 SQLAlchemy 子句求值桩，真筛行而非打桩返回）：
- `backend/tests/test_phase154_attachment_only_project.py::test_mark_member_ready_does_not_revive_cancelled_item`
- `backend/tests/test_phase154_attachment_only_project.py::test_unconfirm_does_not_touch_cancelled_item`
- `backend/tests/test_phase154_attachment_only_project.py::test_both_member_queries_exclude_cancelled`（源码口径双保险）

---

## 6. 替换文件

- 旧 active 行置 `deleted_at`（软删留痕）+ 登记新行 → **恒只有一条 active**。
- 保证：下载永远拿到「当前那份」；历史版本仍能按 revision 的附件快照追溯。
- 「最后一份材料不许删」的老约束**保留** —— 但「换文件」不再需要删材料，缺口就此补上。

---

### 6.1 表单附件字段退役（Phase 154 A）

- `FormFieldType.ATTACHMENT` 不再用于新表单；seed 里 5 个附件字段已删；
- 存量字段用 `backend/scripts/remove_attachment_form_fields.py` 删除（默认 dry-run，`--apply` 需 `--backup`）；
- PDF 对历史 legacy 字段跳过，不再打印「附件：… / 见附件清单」；
- 原文「附××」的材料改用「上传文件建材料」（`POST /archives/{id}/entries/upload`）。
- 存量「一份文件材料挂多个 active 附件」用 `backend/scripts/cleanup_duplicate_material_attachments.py` 清理
  （默认 item 1116；保留 Word，软删其余；默认 dry-run，`--apply` 需 `--backup`）。
- `FormFieldType.ATTACHMENT` 枚举值与 DB `CHECK` 暂留为**墓碑**（历史行兼容）；
  数据清零、确认无残留后，可再发一个 migration 删枚举/约束（本批不做）。

---

## 7. 前端

| 文件 | 改动 |
|---|---|
| `ArchiveEntryContent.vue` | 材料清单**零嵌套平表**；操作列按材料类型分叉（在线表材料 `修改/预览/下载/删除`，文件材料 `修改/预览/替换/下载/删除`） |
| `ArchiveContentTab.vue` | 提示文案「不删版本与**文件**」；「仅文件项目」文案 |
| `ArchiveDetailDrawer.vue` | 页签从 5 个降到 **4 个**（`overview / content / history / timeline`） |
| `FormFillView.vue` | 「任务附件」section 删除，且不再从 API 层引附件函数 |
| `TaskCenterView.vue` | 审核弹窗改「材料清单 + 改动摘要」，不再用「核对 + 档案文件」 |
| 已删除 | `ArchiveAttachmentsTab.vue` 及其全部 mock |

---

## 8. 校验（本条最有价值的部分）

**守卫断言不许删，只能改向**。旧功能真正下线的用例改成**反向守卫**
（「该函数 / 该路由 / 该文案**不存在**」）；行为保留、只是文案或实现变化的，改成**新断言**。

| 原断言 | 处置 | 现断言 |
|---|---|---|
| `test_phase47::test_attachment_service_and_routes_registered` | 反转 | 三条旧函数 / 三条旧路由**不存在** + 三条新路由**存在** |
| `test_phase106` 的两条上传用例 | 反转 | `not hasattr(upload_member_attachment)` + `_member_file_material_counts` 源码里不含 `ArchiveMemberAttachment` |
| `test_phase91`「`ATTACHMENT_ONLY` **不在**提交闸源码里」 | 反转 | **在** —— §2.8 免审仍不看形态，但**内容闸**必须实时复核 |
| `test_phase92` 文案 `请先上传附件再确认` | 改断言 | `请先上传文件材料再确认`（且旧文案**不得**出现） |
| `test_project_assignment_fix` 的 5000 字固定窗口 | 改方法 | `_slice_function(src, name)` 按顶层 def 边界截取（`submit_archive` 变长后旧窗口已截不到内容闸） |
| `phase129`「未绑在线表 → 材料行仍走**附件打包**」 | 改标题 + 改锚点 | 「文件材料走**单文件下载**（不再打包附件）」 |

`phase154_removed_attachment_routes.py` 里的**源码守卫**用 `ast` 剥掉 docstring 再断言 ——
否则「docstring 里写着『为什么不再用 `ArchiveMemberAttachment`』」会让守卫**自我否定**，
守卫变成永真。反向自检：`_strip_docstring` 之后 docstring 里的关键词**必须消失**，
剥不掉就说明守卫等于没钉。

---

## 9. 门禁实值

见提交信息与本文 §4。基线（不以「零」为达标）：

| 门禁 | 基线 |
|---|---|
| `ruff check` | 0 error |
| `mypy` | **15 errors / 6 files**（存量，不新增） |
| `pytest` | 仅允许 **9 条** `ConnectionRefused`（无本地 Redis / 外部依赖） |
| `vue-tsc` / `eslint` | 0 error（eslint 允许 3 warning） |
| `vitest` | 887 passed / 92 files |
| `vite build` | 成功 |
| DR 锚点 | `ok: true`，163 条可达 |

---

## 10. 未做 / 待确认

- **item 1116 的三个 active 附件**：生产数据清理**只出 dry-run 清单**，等确认后再 apply。
  不在此提交内做任何数据写操作。
- `docs/phase154-file-material-downstream.md` 保留为**计划稿**（顶注已声明「不要拿它判断现状」）。
- 交接件 `docs/phase154-handoff.md` 已删除；长期口径以本文为准。
