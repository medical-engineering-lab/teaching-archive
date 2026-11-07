# Phase 75：维护档案详情整改（查看信息 · 整档提前提交 · 材料四操作 · 附件/历史按材料）

> ⚠️ §2.1「无改权限 → 「查看信息」只读弹窗」旧口径已被 **2026-10-13 用户裁决**推翻：**没有编辑权限就不给入口**（按钮不渲染，也没有只读弹窗）。见 [当前口径.md](当前口径.md)。

> 落档日期：2026-10-07 | 需求来源：`整改建议.docx`（4 图）
> 状态：**定稿，可直接实施** —— §6 口径已并入正文；**端点（新建专用端点）与三布尔已于 2026-10-07 拍板**

## 0. 一句话

普通教师**只能查看**档案信息；主操作「提交新材料」→「**提前提交**」且改为**整档提交**（有表格材料时要求每份都有内容版本，**仅附件型**看附件）；
材料操作列收敛为 **修改 · 预览 · 下载 · 删除**（**改名走「材料名」列点击**）；
附件/历史都**按材料**维度展示与操作。

## 1. 需求 → 决策 → 落点

| # | 需求（原文） | 落点 |
|---|---|---|
| 1 | 普通教师不能修改信息，只能查看信息，把**编辑信息**改为**查看信息** | §2.1 |
| 2 | 「提交新材料」位置变为**提前提交**，提前提交是**整个档案**提交 | §2.2 |
| 3 | 材料列表**只留** 修改 · 预览 · 下载 · 删除 | §2.3 |
| 4 | 附件显示**所属材料名**；本界面能**按材料上传 / 预览 / 删除**附件 | §2.4 |
| 5 | 历史记录能看到**每个材料的不同版本**，能**删除记录**，能**回退** | §2.5 |

## 2. 逐项规格

### 2.0 端点清单：新建 vs 复用（开工前先看这张，**别以为已有**）

| 端点 / 服务 | 状态 |
|---|---|
| `POST /archives/{archive_id}/submit-maintenance` | **新建**（§2.2） |
| `GET /archives/{archive_id}/entry-attachments` | **新建**（§2.4） |
| `DELETE /archive-entries/{entry_id}/revisions/{revision_id}` | **新建**（§2.5） |
| `POST /archive-entries/{entry_id}/attachments?field_key=<key>` | 复用（已存在） |
| `DELETE /archive-attachments/{attachment_id}` | 复用（软删，已存在） |
| `POST /archive-entries/{entry_id}/revisions/{revision_id}/restore` | 复用（回退，已存在） |
| `record_entry_revision(change_type='submit')` | 复用（phase72 已有） |

- **三个新端点**必须同时落 §3 汇总表 + §4 测试清单（**三处齐**）；其余为**复用**，别重复造接口。

### 2.1 概览：「编辑信息」→ 普通教师显示「查看信息」

- `frontend/src/components/ArchiveOverviewTab.vue`：右上角按钮文案按权限切换
  - 有改权限（后端能力位 `can_edit_metadata === true`）→ 「**编辑信息**」（保持现有弹窗，可改）
  - 无改权限（普通教师）→ 「**查看信息**」（**只读弹窗**：同样的字段，全部 disabled，只有关闭）
- 落点：`ArchiveDetailDrawer.vue` 的 `openEditInfo()`（约 `:270`）与编辑弹窗（约 `:562`）：
  增加 `readonly` 模式（`el-form :disabled="readonlyMode"`），按钮文案由 `can_edit_metadata` 决定。
- ⚠️ **2026-10-13 用户裁决推翻本节**：无改权限时**不渲染任何信息入口** —— 既没有「查看信息」，也没有只读弹窗；`can_edit_metadata` 为 false 时整条入口不渲染。上文 §2.1 的「文案切换」设计作废。

### 2.2 主操作：「提交新材料」→「提前提交」= 整档提交

- 文案与语义：`frontend/src/utils/archiveActions.ts` 的 `resolvePrimaryAction()` 维护档案主操作
  「提交新材料」→「**提前提交**」；动作 = **整个维护档案提交**（不是单条材料）。
- **端点（2026-10-07 拍板）**：**新建** `POST /archives/{archive_id}/submit-maintenance`。
  **不复用** `PATCH /archives/{archive_id}` —— 那条是项目档案的**状态流转闸门**（`_REVIEW_GATED_STATUSES`
  已封堵直改 `archived`）；硬塞维护档案分支会把「状态直改」与「整档提交」两种语义混进同一个入口。
- **实现约束（三条）**：
  1. **幂等**：`archive.status == 'archived'` 时**不再逐条生成 submit 版本** —— **返回 200 + 当前 `ArchiveDetail`**
     （幂等友好；前端无需处理错误分支）。
  2. **审计 + 事件**：写 `operation_log`（`action=submit_maintenance`，detail 带
     `materials / submitted / rejected` 计数），并推 `archives` 事件。
  3. **返回体**：返回 **`ArchiveDetail`**（前端点完直接刷新 / 关闭，无需二次拉取）。
- 产出：逐条材料 `record_entry_revision(change_type='submit', generate_pdf=True)`；
  `archive.status='archived'`、`archived_at=now`
- 之后：教师**只读**，教研/学院可改且**走 amend 审核**
- ⚠️ **编辑闸门判据优先级**（避免与 phase73 §6.4 的 `can_edit_maintenance_material()` 打架）：
  **先判 `archive.status == 'archived'` ⇒ 教师只读**；**未归档时再看 deadline**。两处判据**不并列**，status 优先于 deadline。

**提交前置（§6.1 定稿口径）** —— 档案级提交服务里**先算三个布尔、再决定放行 / 400**：

| 档案形态 | 判据 | 结论 |
|---|---|---|
| 有表格材料（`has_form_materials`） | `all_have_revision`（每份都 ≥1 内容版本） | **放行** |
| 有表格材料 | 任一份**无**内容版本 | **拒绝** 400「**没有材料无法提交**」（可细化「还有 N 份材料未填写」） |
| **仅附件型**（整档无表格材料） | `has_attachments` | **放行**（不要求依附材料） |
| **仅附件型** | 连附件都没有 | **拒绝**「没有材料也无法提交」 |
| **项目档案** | 同 `has_form_materials` / `has_attachments` 规则 | 仅附件项目档案也可提交 / 进审核 |

- 判定伪码（三布尔齐算）：
  ```
  has_form_materials  → 要求 all_have_revision，否则 400「没有材料无法提交」
  !has_form_materials → 要求 has_attachments，  否则 400「没有材料也无法提交」
  ```
- ⚠️ **不要**改成「仅附件型无条件放行」：那样**空档案（无材料也无附件）也能提交**，会产出
  **零内容归档**（归档清单 / PDF 全空），后续统计与审计都说不清。用户「只交付件的档案不用依附材料也能提交」
  的真实诉求是**「不要因为没有表格材料而被拒」**，**不等于**「没有附件也能提交」。
- ⚠️ **「项目档案同样适用」仅指口径**（仅附件项目档案也能提交 / 进审核）；项目档案仍走既有
  `POST /archives/{archive_id}/submit` + 审核链，**不调**本端点（`submit-maintenance` 只服务维护档案）。
- 前端：点「提前提交」→ 弹确认（沿用 phase73/74 文案：「提交后该维护档案进入归档流程，
  **教师本人将无法再修改**…」）→ 调该端点 → 刷新详情。

### 2.3 材料操作列只留四个（修改 = 改内容；改名走材料名列）

- `frontend/src/components/ArchiveEntryContent.vue` 操作列（现约 `:543`，phase74 已扩到 9 个）
  → **收敛为 4 个**：**修改 · 预览 · 下载 · 删除**
  - **修改 = 改内容**：进 `FormFillView`（按该行 `form_instance_id`）—— 即 phase74「填报」的能力（§6.2 定稿）
  - **改名入口另放**：材料表格的**「材料名」列可点击改名**（hover 显示编辑图标 → 复用现有改名弹窗
    `PATCH /archive-entries/{entry_id}`）
  - **预览** = 有 PDF 打开 PDF；无 PDF 只读预览内容
  - **下载** = `downloadArchiveVersion`（无 PDF 置灰）
  - **删除** = 现有 `DELETE /archive-entries/{entry_id}`（能力位 `can_delete`）
- **去掉**：填报（并入「修改」）· 查看（并入「预览」）· 提前提交（升为档案级，§2.2）·
  附件（→ §2.4）· 历史（→ §2.5）· 作废（本轮不做）。

### 2.4 附件页签：按材料展示与操作

- `frontend/src/components/ArchiveAttachmentsTab.vue`：
  - 列表**新增「所属材料」列**（材料名 / 未命名材料显示 `材料 #id`）
  - 支持**按材料上传**、**预览**、**删除**（软删，现有 `DELETE /archive-attachments/{attachment_id}`）
    - **上传交互（2026-10-07 定）**：**先选材料再上传**（附件必须挂到某条材料，**不做行内上传**）；
      复用现有 `POST /archive-entries/{entry_id}/attachments?field_key=<key>`
- **数据源（维护档案）**：现 `ArchiveAttachmentsTab.vue` 读的是**档案级**附件，而维护档案的附件挂在
  `archive_form_attachment.maintenance_item_id`（**按材料**）—— 不是「加一列」那么简单。
  → **新建** `GET /archives/{archive_id}/entry-attachments`：一次返回全部按材料附件，每条带
    `entry_id` / `entry_title`（`archive_form_attachment` 已挂 `maintenance_item_id`，**无需迁移**）。
  → 维护档案打开本页签时**改读该端点**；**项目档案维持现有档案级附件不变**。
- **删除权限（同 §2.3 材料删除口径）**：未归档 → 本人 / 管理员；已归档 → 教研 / 学院 / 超管。

### 2.5 历史记录页签：按材料分组 + 删除记录 + 回退

- `frontend/src/components/ArchiveHistoryTab.vue`：
  - **按材料分组**展示版本（材料名 + v1/v2/v3…），不再是全档案一条平铺列表
  - 支持**回退**（已有 `POST /archive-entries/{entry_id}/revisions/{revision_id}/restore`）
  - **新增「删除记录」**：删除某条 revision（**新能力**，见下）
- 后端新增：`DELETE /archive-entries/{entry_id}/revisions/{revision_id}`
  - 仅允许删除**非当前版本**（当前版本需先回退到别的版本）
  - ⚠️ **「当前版本」在本节 = 该材料的最新 `revision_no`（`current_revision_no`）**，与
    `archive.current_version_id`（**档案当前文件版本**）**不是一回事**；后者仅在被删版本恰好命中时才需处理，
    而按下一句该情形已被排除。
  - 一并删除其 `pdf_version_id` 对应的 `archive_version` + `archive_file` + 物理文件：
    `archive_revision.pdf_version_id` 是该 `archive_version` 的**唯一**连接点；
    `archive_version.id == archive.current_version_id` 的情形已被上句「当前版本拒删」排除 →
    **无「解链」分支，直删**。
  - ✅ **已核实（2026-10-07）**：`archive_revision.pdf_version_id`（`models/archive.py:458-460`）与
    `archive.current_version_id`（`models/archive.py:74-84`）两处外键**都是 `ondelete="SET NULL"`** →
    删 `archive_version` 会自动置空引用，**不需要「先解链再删」**，上条结论成立。
    且 `pdf_version_id` 本就 `nullable`、**只有 `submit` 类型才非空**（同文件 `:434`），非 submit 版本更直接。
  - **审计（强制）**：写 `operation_log`（`action=delete_entry_revision`，detail 带
    `entry_id / revision_id / revision_no / pdf_version_id`）。
  - **回退 ≠ 反向删除**：回退是**新增**一条 revision（内容快照已独立），故**删除被回退来源的旧版本
    不影响已回退出的新版本** —— **不需要**阻止「被回退引用」的删除（别过度设防）。
  - 权限：与材料删除同口径（未归档→本人/管理员；已归档→教研/学院/超管）

## 3. 接口 / 能力位变更汇总

| 项 | 变更 |
|---|---|
| `ArchiveOverviewTab` 按钮 | 「编辑信息」/「查看信息」按 `can_edit_metadata` 切换（查看模式只读弹窗） |
| 新端点 | `POST /archives/{archive_id}/submit-maintenance`（整档提前提交；**幂等 + 审计/事件 + 返回 `ArchiveDetail`**） |
| 新端点 | `DELETE /archive-entries/{entry_id}/revisions/{revision_id}`（删历史记录） |
| 新端点 | `GET /archives/{archive_id}/entry-attachments`（维护档案**按材料**附件；带 `entry_id` / `entry_title`） |
| 附件响应 | 补 `entry_id` / `entry_title`（所属材料） |
| 历史响应 | 现有 revisions 列表需按 `maintenance_item_id` 分组信息（前端分组即可，若后端已有 `entry_id` 则无需改） |
| 数据库 | **无迁移**（本轮只加接口 + 前端） |

## 4. 测试清单

**后端**
- **整档提前提交前置矩阵（§6.1 三布尔）**：有表格材料 ×（全有内容版本 → 放行；任一份缺 → 400）＋
  仅附件型 ×（有附件 → 放行；无附件 → 400）＋ **空档案**（无材料无附件 → 400）＋ 项目档案同口径
  （含仅附件项目档案）
- 整档提前提交 → 每条材料各生成一条 `submit` 版本 + PDF；`archive.status='archived'`、`archived_at` 写入
- 整档提前提交**幂等**：对已 `archived` 的档案重复调用 → **不新增** submit 版本（**返回 200 + 当前详情**）
- 整档提前提交**审计/事件**：`operation_log` 落 `submit_maintenance` + 计数；`archives` 事件已推
- 删除历史记录 → **非当前版本可删、当前版本（该材料最新 `revision_no`）拒删**；删后 `archive_version` +
  `archive_file` + 物理文件一并清理（**无「解链」分支**）
- 删除历史记录**权限**：未归档 → 本人 / 管理员；已归档 → 教研 / 学院 / 超管
- 删除历史记录**审计**：`operation_log` 落 `delete_entry_revision`（带 `entry_id/revision_id/revision_no/pdf_version_id`）
- 删除历史记录**与回退互不干扰**：删掉被回退来源的旧版本 → 已回退出的新版本仍在
- 附件列表返回 `entry_id` / `entry_title`（经**新端点** `GET /archives/{archive_id}/entry-attachments`）
- 按材料上传 / 删除附件的**权限**：未归档 → 本人 / 管理员；已归档 → 教研 / 学院 / 超管

**前端**
- 概览按钮文案随 `can_edit_metadata` 切换；查看模式弹窗全只读
- 材料操作列**恰好 4 个**（修改 / 预览 / 下载 / 删除）；「修改」进填报页改内容；**材料名列可点击改名**
- 附件列表有「所属材料」列；历史按材料分组

## 5. 验收 / 门禁

- 普通教师打开维护档案：概览右上角是「**查看信息**」，点开只能看不能改；管理员是「编辑信息」可改
- 主操作显示「**提前提交**」；点击弹确认；确认后**整档**进入归档（所有材料都有 submit 版本 + PDF），教师变只读
- **前置口径（§6.1）**：有表格材料但任一份无内容版本 → 提交被拒（提示「**没有材料无法提交**」）；
  **仅附件型**档案（无表格材料、有附件）→ 可直接提交；**空档案**（无材料且无附件）→ 拒绝
- 已归档后再点「提前提交」→ **不产生重复 submit 版本**（幂等）
- 材料操作列只有 **修改 / 预览 / 下载 / 删除**；「修改」进填报页改内容；**改名**点「材料名」列
- 附件页签能看到每条附件**属于哪份材料**，并能**先选材料再上传** / 预览 / 删除
- 历史页签能按材料看版本、能回退、能删除（非当前版本）
- `cd frontend && npm run typecheck && npm run lint && npm run test && npm run build`
  `cd backend && ruff check app tests && mypy <改动文件>（基线零新增）&& pytest -q（允许 9 条 WinError 1225）`

## 6. 变更摘要（2026-10-07）

> 口径**已全部并入正文**，本节**不再保留副本** —— 为避免「同一事实两份拷贝」漂移，
> 原 §6.1 的前置矩阵已删除，**唯一权威在 §2.2**。

| 时间 | 变更 | 落到正文 |
|---|---|---|
| 2026-10-07 | 整档「提前提交」前置口径（有表格材料需每份都有内容版本；仅附件型看附件；项目档案同口径） | **§2.2**（矩阵 + 伪码） |
| 2026-10-07 | 材料「修改」= 进填报页改**内容**；改名改为点「材料名」列 | **§2.3** |
| 2026-10-07 | **端点拍板**：新建 `POST /archives/{archive_id}/submit-maintenance`，不复用 `PATCH /archives/{archive_id}` | **§2.2** |
| 2026-10-07 | **三布尔**：`has_form_materials` / `all_have_revision` / `has_attachments`（四行矩阵齐算） | **§2.2** |
| 2026-10-07 | 幂等 / 审计事件 / 返回 `ArchiveDetail` 三条实现约束 | **§2.2** |
| 2026-10-07 | §2.2 措辞收敛 4 处（幂等定 200 / 闸门优先级 / 项目档案行 / 项目档案不调本端点） | **§2.2** |
| 2026-10-07 | §2.4/§2.5 收口 7 处（上传交互 / 附件数据源新端点 / 删除权限；删版本语义 / 审计 / 回退关系）+ §4 补权限与审计用例 | **§2.4 §2.5 §4** |
| 2026-10-07 | 占位符统一 `{archive_id}`（消 `{id}`/`{rid}` 歧义）+ 新增 §2.0 新建/复用清单 + §2.5 外键 `SET NULL` 核实 | **§2.0 §2.5 §3** |

### 6.1 与 phase74 的差异（明确覆盖）

- phase74 的**材料级**「提前提交」按钮 → **取消**（提前提交升为整档动作）。
- phase74 的「提交新材料」主操作 → **取消**（改为「提前提交」）。
- phase74 操作列的 填报/查看/提前提交/附件/历史/作废 → **收敛为 修改/预览/下载/删除**（改名走材料名点击）。


## 7. 实施记录（2026-10-07 开工批次）

**范围**：§2.1–§2.5 全量落地。后端：3 个新端点 + 服务层 5 个函数 + 34 条新单测；
前端：6 个组件 / 3 个 api+util 改造 + spec 同步。

**与方案的偏差（3 处，均为「方案未写死、必须选一个」）**

1. **§2.4 上传所需的材料清单 → 复用 `GET /archives/{archive_id}/entries`，不新增第 4 个端点。**
   方案 §2.0 只列 3 个新端点，而「先选材料」需要材料名 + 逐材料能力位；`listArchiveEntries`
   一次给全（下拉选项 + `can_manage_attachments` + `can_delete`），故不再开新端点。
2. **§2.4 附件「删除」的前端显隐用逐材料 `can_delete`，比后端更严（已知差异）。**
   前端按方案「同 §2.3 材料删除口径」用 `can_delete`（未归档 → 本人 / 管理员；
   已归档 → 教研 / 学院 / 超管）；但后端 `DELETE /archive-attachments/{attachment_id}` 实际判
   `can_write_entry`（**更宽**：负责人本人只要 `lifecycle_status != closed`，已归档也放行）。
   → 前端比后端**严**，不会造成越权；本轮**未改该端点权限**（方案未要求），**留作已知差异**；
   若要「已归档后负责人也不能删附件」，需另开一轮改后端闸门 + 审计口径。
3. **§2.5「按材料分组」的取数 = 前端 fan-out，不新增端点。**
   方案 §3 写「现有 revisions 列表需按 `maintenance_item_id` 分组信息（前端分组即可）」；
   实际**不存在档案级 revisions 端点**，故前端对每份材料各调一次
   `GET /archive-entries/{entry_id}/revisions` 再分组（材料数少，N 次并行请求）。
   → 若材料数变多，应改为后端开档案级聚合端点，届时**同步 §2.0 / §3 / §4 三处**。

**顺手修掉的既有问题**
- `archive_entry_service.__all__` 中 Phase 74 追加的 `can_add_entry` **排序错位**
  （由本次新增的严格排序测试暴露），已按字典序归位。
- 前端 Phase 74 遗留的 `openAdd` 转发管道随 §2.2 一并删除，避免「已无人调用仍留三层壳」。
- 清理仓库遗留的调试脚本 `frontend/_debug_spec.test.ts`（含 `console.log` 的 scratch，
  本就不在 vitest 收集范围 `src/**/*.spec.ts` 内）与本次产生的全部临时补丁脚本。

**门禁结果（全绿）**

| 门禁 | 命令 | 结果 |
|---|---|---|
| 后端 ruff | `./.venv/Scripts/ruff.exe check app tests` | All checks passed |
| 后端 mypy | `./.venv/Scripts/mypy.exe app` | **16 条 = 已知基线**（改动文件零新增） |
| 后端 pytest | `./.venv/Scripts/pytest.exe -q` | **969 passed / 9 failed / 10 skipped**；9 条全为 `ConnectionRefusedError`（本机无 PostgreSQL），复跑一致 |
| 前端类型 | `node node_modules/vue-tsc/bin/vue-tsc.js --noEmit` | **0 错** |
| 前端 lint | `node node_modules/eslint/bin/eslint.js .` | **0 错** |
| 前端单测 | `node node_modules/vitest/vitest.mjs run` | **49 文件 / 341 例全过** |
| 前端构建 | 先 `python -c "import shutil;shutil.rmtree('dist',ignore_errors=True)"` 再 `vite build` | ✓ built in 16.9s |

**未做 / 待确认**
- **未部署**（按既定「先开发、别着急部署」口径；部署等确认后再做前端 build + 镜像重建）。
- 偏差 2 的「前端严于后端」是否要收口为**后端同级严**，待确认。
- `docs/api.md` §2.7 / §2.20 的括注数原本就与表格行数不符（§2.20 原写 13、表格实为 17 行）：
  本次已将其改为**表格行数**（§2.7 → 19、§2.20 → 18），并把 §3 的桶计数同步为
  Archives 32 / Archive Entries 14 / 合计 258；两者口径不同已在 §3 注明。
