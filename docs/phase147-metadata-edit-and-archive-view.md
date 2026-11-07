# Phase 147 · 删「查看档案」旧入口 + 元数据编辑收紧到管理员 + 编辑只保存不送审

> 状态：**已实施**（2026-10-17）。三条裁决一起做，单笔提交。
> 交办口径见本节「裁决」；代码落点见各节表格；**未部署**（部署后按 §6 验收）。

## 0. 三条裁决（用户 2026-10-17）

| # | 裁决 | 一句话 |
|---|---|---|
| **A1** | 删掉维护档案详情里的「查看档案（含附件与版本）」入口 | 旧弹窗（`ArchiveDetailDialog`）看不到材料、基本全空，属于 Phase 66 起就被 `ArchiveDetailDrawer` 取代的旧壳 |
| **B2** | 档案**元数据**（名称 / 编号 / 学年 / 负责人 / 说明）**只有管理员或被授权人能改** | 教师（含本人负责的档）一律**只读**；元数据属管理动作，教师只维护内容 |
| **§3** | 「编辑信息」**只保存**，不再顺手提交审核 | 送审统一走「提交项目 / 提交修改并审核」 |
| **③** | 元数据修改本身**不进审核队列**（同批裁决，最懒口径） | 直接生效；不做 diff、不加端点、不改审计结构 |

## 1. A1：删「查看档案（含附件与版本）」

**根因**：维护档案配置页的「查看」详情弹窗里挂了一个跳转按钮，点开的是
`ArchiveDetailDialog.vue`（Phase 66 的旧壳）。那个旧壳**不展示材料清单**，维护档案里最有价值的
内容恰恰是材料 —— 打开基本全空，只剩壳。同时它让「档案文件可见」多了一个入口，
与 `ArchiveDetailDrawer` 的新 IA 重复。

| 动作 | 落点 |
|---|---|
| 删「已完成内容」描述项 + 按钮 | `frontend/src/components/MaintenanceConfigPanel.vue`（`el-descriptions-item` 整块） |
| 删 `gotoArchive()` | 同上（删完无引用） |
| 删 `ArchiveDetailDialog` 的 import / 模板使用 / `archiveViewVisible` / `archiveViewId` | 同上（`noUnusedLocals` 会抓残留） |
| **删孤儿组件** | `frontend/src/components/ArchiveDetailDialog.vue` 整体删除（全仓只此一处引用） |
| **保留** | `ArchiveFileVersions.vue`（附件页签 / 审核弹窗仍在用）；维护档案详情的「历史记录」表 |

- 消费方由**三处收窄为两处**：`ArchiveAttachmentsTab.vue`（仅维护）+ `views/TaskCenterView.vue`；
  `phase92ManualUpload.spec.ts` 的「三处消费」断言按新事实改写并**反向钉**「旧组件已不存在」。

## 2. B2：元数据编辑权收紧（两处分叉的根因）

### 2.1 分叉一：能力位与服务端闸门**不同源**

改造前：

- 能力位 `can_edit_metadata` = 「`archive:update` 且（未归档未作废 或 超管）」——**只看权限码，不看数据范围**；
- 服务层 `update_archive()` 的闸门用的是 `can_edit()` —— 它**含「本人（uploader / responsible）」分支**。

于是出现典型的「UI 说不能、API 说能」（或反过来）：能力位没给入口，但教师直接打 API 仍能改；
而只要给 `archive:update`，SELF 范围的教师也能拿到 `can_edit_metadata=true`。

**修法**：抽出纯函数 `archive_service._can_edit_metadata(principal, ctx)`，**能力位与 `update_archive`
同源调用**；函数里**删掉「本人」分支**（B2 的核心），保留「超管 / 被授权（grant=edit）/
`archive:update` 且落在默认数据范围」，并维持「已作废只有超管能改」。

| 落点 | 改动 |
|---|---|
| `backend/app/services/archive_service.py::_can_edit_metadata` | **新增**纯函数（放在 `can_edit` 之后、`can_delete` 之前） |
| `_archive_capabilities()` 的 `can_edit_metadata` | 改为 `_can_edit_metadata(...) and (not archived_or_void or principal.is_super)` |
| `update_archive()` 的闸门 | `can_edit(...)` → `_can_edit_metadata(...)`，文案「无权编辑该档案信息」 |
| `_archive_capabilities` 顶部注释 | 同步到 B2 口径 |
| **不动** | `can_edit` 本身及其它调用点（材料 / 内容编辑仍按原口径，教师照旧能改自己的内容） |

### 2.2 分叉二：`submitArchiveEdit` 顺手提交

`ArchiveDetailDrawer.submitArchiveEdit()` 原来先 `updateArchive({..., status: 'draft'})`，
紧接着 `await submitArchive(current.id)`，并按 `isSuper` 分流提示「已归档 / 已提交审核」。
后果有三：

1. **保存即送审** —— 用户只是想改个编号，档案被直接推进审核流；
2. **偷偷改状态** —— payload 里塞 `status: 'draft'`，把归档态档案的状态改掉；
3. 与「提交统一走主操作」的 Phase 83/91b 口径冲突。

**修法**：只保存 —— 去掉 `submitArchive`、去掉 `status`、提示固定「已保存」、按钮固定「保存」。
`refresh()` + `emit('changed')` 保留（列表要刷新）。

### 2.3 元数据修改**不进审核队列**（最懒口径）

裁决原话：「别为元数据再搞 diff —— 改了直接生效，留痕只靠流转记录里的『修改字段』」。

所以本轮**刻意不做**：

| 不做 | 原因 |
|---|---|
| 元数据 diff / 逐字段前后值 | 「最懒」：改动小、可回退成本低，不值得为它造一套对比与存储 |
| 新端点（如 `PATCH …/metadata`、`…/metadata-review`） | 既有 `PATCH /archives/{id}` 就是唯一入口，换闸门即可 |
| 改审计结构 | 留痕复用**既有**那条 `UPDATE` 审计：`detail.fields = ["name","year"]` |
| 元数据审核单 / 审核队列 | 送审仍只走「提交项目 / 提交修改并审核」，元数据自身不排队 |
| 前端改动对比表 | 同上 |

**唯一保留的既有标记**：`was_archived` 时写 `review_kind = ARCHIVE_EDIT`（`update_archive` 原有分支，
本轮未改）。它的语义是「这一版需要重出 PDF」，**不是**审核单 —— 别把它误读成「元数据也进审核」。

## 3. 测试清单

**后端**（`backend/tests/`）

- `test_phase147_metadata_edit_gate.py`（新增）
  - `::test_can_edit_metadata_matrix` —— 纯函数矩阵（超管 / 授权 edit / 授权 view / 教研本室 / 学院本院 /
    **本人 SELF** / 已作废）
  - `::test_can_edit_still_allows_owner_for_content` —— `can_edit` 不动（反向钉「别顺手收窄内容权」）
  - `::test_update_archive_forbidden_for_teacher_owner` —— 教师本人负责的档 → **403**
  - `::test_update_archive_forbidden_for_void_archive` —— 作废档连学院管理员也不行
  - `::test_update_archive_allows_admin[教研/学院/超管]` —— 三档仍可改（字段真的写回）
  - `::test_update_archive_allows_granted_editor` —— 被授权人（grant=edit）可改
- `test_phase67_archive_capabilities.py::test_edit_metadata_follows_update_code_and_status`
  —— 旧断言（`archive:update` + SELF → True）**反向钉**成 False，并补 DEPARTMENT / COLLEGE / 超管三档
- `test_phase67_archive_capabilities.py::test_edit_metadata_granted_editor_can_edit`（新增）
- `test_phase67_archive_capabilities.py::test_edit_metadata_teacher_own_archive_is_readonly`（新增）
- `test_phase71_maintenance_editable_gate.py::test_capabilities_metadata_maintenance_follows_lifecycle`
  —— principal 升到 `DEPARTMENT`（同室）保持 True，并补一条 SELF → False

**前端**（`frontend/src/`）

- `components/ArchiveDetailDrawer.spec.ts`（新增 2 例）：
  `submitArchiveEdit` **只调 `updateArchive`**（`submitArchive` `not.toHaveBeenCalled`）、
  payload **不含 `status`**、失败时不送审且不关弹窗
- `phase147MetadataEditAndArchiveView.spec.ts`（新增）：A1 三处文案 / 符号下线、孤儿组件不存在、
  `ArchiveFileVersions` 仍被引用、「历史记录」保留；§3 的 `submitArchive` 调用 / `status: 'draft'` /
  「保存并…」三元 / 按钮文案
- `phase92ManualUpload.spec.ts`：消费方三处 → **两处**，并把「`ArchiveDetailDialog.vue` 不存在」钉住

## 4. 预期影响（**不是回归**）

- **教师从此不能改档案元数据**（名称 / 编号 / 学年 / 负责人 / 说明），**包括自己负责的档** —— 这就是 B2；
- 改负责人**只有管理员**能做；教师强行调 `PATCH /archives/{id}` → **403「无权编辑该档案信息」**；
- 维护档案配置页的「查看」弹窗里**不再有**「查看档案（含附件与版本）」这一行，只剩档案信息 + 历史记录；
- 管理员改完元数据**立刻生效**，档案状态不变、不产生审核单；要查改了什么，看**流转记录**里那条
  `UPDATE` 的「修改字段」（如 `name、year`）—— 这就是全部留痕，没有逐字段前后值。

### 4.1 一处口径差异（**请知悉，未自行扩张**）

交办单 §7 写「教师打开「编辑信息」入口后看到的是**只读**的「查看档案信息」」。实际行为是：
`ArchiveOverviewTab` 在 `can_edit_metadata = false` 时**根本不渲染入口**
（2026-10-13 用户口径：「没编辑权限就不给入口」，已有用例 `ArchiveOverviewTab.spec.ts` 钉住）。
本轮按交办单 §3 的「`ArchiveOverviewTab` 无需改、`editReadonly` 逻辑不动」执行，
**没有**恢复只读入口 —— 因此教师看到的是「没有编辑信息按钮」，而不是「只读弹窗」。
若确实要「只读弹窗」，需另下裁决（会推翻 2026-10-13 那条口径）。

## 5. 不做

- **不删**维护档案详情的「历史记录」表（A1 只删「查看档案」那一行）；
- **不动** `can_edit()`（材料 / 内容编辑权），也不动它在别处的调用点；
- **不动** `ArchiveFileVersions.vue`；
- 不给 `update_archive` 增补「已归档拒绝」的新闸门 —— 那是既有行为，本轮不扩张（B2 只换闸门来源）；
- **不做**元数据 diff / 新端点 / 审计结构改造 / 元数据审核单 / 前端对比表（见 §2.3「最懒」口径）；
- **不动** `review_kind = ARCHIVE_EDIT` 那段既有标记（它不是审核单）。

## 6. 部署后验收

1. **教师**打开自己负责的档案 → 概览**没有**「编辑信息」按钮；直接 `PATCH /archives/{id}` → 403。
2. **管理员**打开同一档案 → 「编辑信息」可改；点「保存」→ 提示「已保存」，档案状态**不变**、
   不出现「已提交审核」；
3. 维护档案配置 → 「查看」详情弹窗：**没有**「查看档案（含附件与版本）」，历史记录仍在。
