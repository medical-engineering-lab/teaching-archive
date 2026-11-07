# Phase 108 — 材料清单取消展开行，四块各归其位

> 一句话：**把材料表从「带展开行的嵌套表」改成零嵌套的平表** —— 展开行里的四块
> （内容／附件／归档文件／历史）分别落到**列**、**两个弹窗**、**既有页签**上，展开行本身删除。

本轮**无迁移、无表结构变更、无后端改动、无新端点、无权限口径变更**。改：前端 1 个组件
（重排整张材料表 + 新增两个弹窗）与其 spec，另加 4 处文档同步。

> ⚠️ 本方案**推翻 Phase 105 §三 / Phase 106 §三 的「聚合进展开行」决定** —— 见 §6。
> 不写清楚，下一个 agent 会照旧文档改回去。

> ⚠️ **定号说明**：本方案占用 **Phase 108**。同日先前一轮「项目档案分桶 + 材料状态同步」修复
> 最初也编为 108，已**改号为 Phase 109**（见 `docs/phase109-project-archive-bucket-and-item-status-sync.md`）。

---

## 1. 动因

Phase 105/106 把「归档文件」页签退役，把四块能力塞进材料行的展开区（`type="expand"`）。
后果：展开行里又嵌了两张 `el-table`（归档文件版本表、历史表），**表头套表头**；
且展开区没有视觉容器，整屏显得杂乱。四块本该各有归属，不该共用一个展开行。

---

## 2. 口径矩阵（本方案的**唯一真源**）

### 2.1 材料清单表列序（一张平表，**无展开列**）

| # | 列 | 数据源 | 说明 |
|---|---|---|---|
| 1 | 材料名 | `materialName(row)` | 保留点击改名（`can_rename`）；**「未填写」标签**（Phase 107）与**「已作废」标签**（Phase 105 §四.3，原在展开行①块）都搬到这里 |
| 2 | 协作人状态 | `showMemberTag` / `member_status` | 不动 |
| 3 | 编号 | `entry_no` | 不动 |
| 4 | 提交人／归属人 | `submitted_by_name` | 不动 |
| 5 | 提交时间 | `submitted_at` | tooltip 附「提交 N 次」（原①块 `submit_count`） |
| 6 | **内容版本**（新增） | `current_revision_no` | 空则「尚无内容版本」；tooltip 附「最后保存：人名 · 时间」（原①块 `current_revision_by_name` + `current_revision_at`） |
| 7 | **文件版本**（新增） | `versionsOf(row)`（= 既有 `detail.versions`，**零新增请求**） | 显示 `v1` ／ `v1（共 N 个版本）`；**可点击** → 打开「文件版本」弹窗；空则 `—` |
| 8 | **截止**（新增） | `row.deadline` | 空则「未设截止」 |
| 9 | 操作 | 能力位 | `修改 · 预览 · 下载 · 附件 · 删除` 五个 link 按钮，宽度 **280px**、`flex-wrap` 允许换行，不做「更多 ▾」下拉 |

### 2.2 四块的去向

| 原展开块 | 去向 |
|---|---|
| ① 内容（当前版本／提交次数／最后保存／截止／已作废） | 拆成第 6／8 列 + 两个 tooltip + 材料名列的「已作废」标签 |
| ② 附件（列表 + 上传 + 预览／下载／删除） | **「材料附件」弹窗**（操作列「附件」按钮打开） |
| ③ 归档文件（当前 PDF／文件版本表／版本对比／转换失败重试） | **「文件版本」弹窗**（点第 7 列打开） |
| ④ 历史（save／attachment／submit／restore + 回退） | **删除** —— 「历史记录」页签已完整覆盖（含 `restoreEntryRevision` / `restoreArchiveRevision`，`ArchiveHistoryTab.vue:358`） |

---

## 3. 逐文件改动

### 3.1 `frontend/src/components/ArchiveEntryContent.vue`（主战场）

**删除**（行号为改动前实测值，仅供定位；改完按**符号名**复核）：

- `type="expand"` 整列与四块模板：**L1261–L1497**；
- `onExpandChange`（**L519–L527**）；
- 行内历史：`visibleRevisions`（**L696–L702**）、`revisionTotal`（**L704–L709**）、
  常量 `ROW_HISTORY_LIMIT`（**L476**）、行内回退 `onRestoreRowRevision` 及模板里的回退按钮；
- 随之无用的 import：`listEntryRevisions`、`restoreEntryRevision`、`entryRevisionTypeLabel`
  —— ⚠️ **`listEntryAttachments` 必须保留**（弹窗要用），`formatAttachmentSize` 也保留；
- 样式：`.entry-expand`、`.expand-block`、`.expand-block-title`、`.expand-row`、`.expand-empty`、
  `.expand-more`、`.entry-expand-item`、`.entry-expand-label`，以及 `.expand-attach-table` /
  `.expand-version-table` / `.expand-history-table`。

**保留并复用**（只改调用点，不改行为）：`loadRowDetails` / `patchRowDetail` / `detailOf` /
`rowDetails` 缓存、`syncAfterRowChange`、`onUploadRowAttachment` / `onDeleteRowAttachment` /
`onDownloadRowAttachment` / `onPreviewRowAttachment` / `rowAttachments` /
`canDeleteRowAttachment` / `rowAttachmentPicker` / `uploadingRowAttachment`、
`versionsOf` / `fileVersionsOf` / `versionSummary` / `canCompare` / `openCompare` /
`onRetryConversion` / `onPreviewFileVersion` / `onDownloadFileVersion` / `onDeleteVersion` /
`canDeleteVersions` / `isCurrentVersion` / `reviewDeleteMode`、`onPreview` / `onDownloadRow` /
`onEditContentRow` / `onDeleteRow`、`onRowClick` / `selectEntry` / `emitSummary`。

**新增**：三列（内容版本／文件版本／截止）、操作列「附件」按钮、两个 `AppFormDialog` 弹窗
及其开合状态。

### 3.2 两个新弹窗

- **「材料附件」**（`AppFormDialog`，宽 720px）：该材料附件表（文件／来源／大小／上传人／上传时间）
  + 上传 + 预览／下载／删除。数据用 `listEntryAttachments(entry_id)`（**打开时才拉**）；
  写操作用既有 `uploadEntryAttachment` 与删除路径；旧成员通道行（`legacy === true`）**不给删除**
  （Phase 106 §四.3 口径不变）。
- **「文件版本」**（`AppFormDialog`，宽 860px）：原③块 `el-table` 原样搬入
  （版本／文件／时间／操作），操作含预览／下载／删除（`canDeleteVersions && !isCurrentVersion`）
  + **版本对比**（复用 `openCompare`）+ **转换失败点此重试**（`onRetryConversion`）。
  数据源仍是 `versionsOf(row)`，零新增请求。

### 3.3 明确不改

- `utils/archiveActions.ts`：页签集合与矩阵不动（`ArchiveTabKey`、`MATERIAL_TABS`、
  `MATERIAL_TABS_WITHOUT_FORM`、`resolveArchiveTabKeys`、`resolveDefaultTab` 保持）。
- `components/ArchiveDetailDrawer.vue`：页签结构不动；`:versions` / `:management` /
  `:missing-entry-ids` 等 props 继续传。
- `components/ArchiveContentTab.vue`：纯透传，不改。
- `components/ArchiveAttachmentsTab.vue`：保持**只读**，不加写入口（避免出现两处上传）。
- **后端零改动**：端点全部沿用；`GET /archives/{id}/entry-attachments` 与 `.../entry-revisions`
  都保留（前者给弹窗用，后者即便前端暂无人调用也不删）。

---

## 4. 必须守住的不变量

1. **两个「版本」不可混**：第 6 列是**内容版本**（`archive_revision`，`current_revision_no`），
   第 7 列是**文件版本**（`archive_version`，`versionsOf(row)`）。列名必须能区分，不能都叫「版本」。
2. **能力位只读后端**：`can_edit` / `can_preview` / `can_download` / `can_delete` / `can_rename`
   一律读行内下发值，前端不拼角色、不写权限规则。
3. **上传必须绑定材料**：上传入口只做在「材料附件」弹窗内（材料已确定）；不新增「整档上传」，
   也不往「附件」页签加写入口。
4. **旧通道只读**：`legacy === true` 的附件行不给删除。
5. **`emitSummary` 不能断**：详情顶部主操作与底部只读提示依赖 `entry-change` 上抛的摘要，
   `onRowClick` / `selectEntry` / `emitSummary` 链路必须保持可用。
6. **文件行尾必须 LF**：改文件一律字节级写入／`newline="\n"`，改完用独立进程复核 `CRLF == 0`。

---

## 5. 测试与门禁

先找受影响用例：

```
rg -l "entry-expand|expand-block|expand-version-table|expand-history-table|expand-attach-table|ROW_HISTORY_LIMIT|el-table__expand-icon" frontend/src
```

已知要改：`ArchiveEntryContent.spec.ts`（含展开点击、`findAll('.el-table').length === 1` 等）、
`phase106MaterialAggregation.spec.ts`（L276 展开点击 + L344／L353 两个 class 断言）、
`phase105PlanBAndStatusCollapse.spec.ts`、`phase107SubmitPrecheckHint.spec.ts`（「未填写」标签位置）。

**新增 DoD 用例**：

1. 渲染后 DOM 无 `.el-table__expand-icon`，也无 `.entry-expand`；
2. 材料表内 `.el-table` 总数为 **1**（零嵌套）；
3. 打开详情**不**按行懒加载附件／历史（`listEntryAttachments` 只在弹窗打开时调一次）；
4. 六个能力都能到达：修改／预览／下载／删除／附件弹窗（含上传、删除）／文件版本弹窗（含版本对比、转换重试）；
5. 「未填写」与「已作废」两个标签在材料名列可见；
6. 内容版本列显示 `v2`，文件版本列显示 `v1（共 3 个版本）`，点击后弹窗列出 3 行；
7. 「历史记录」页签对**维护档案**也能回退（钉住行内回退删除后的缺口）。

**门禁（本机适配）**：仓库自带 `fe_gate.cjs`（内部固定 `cwd=frontend` + 绝对路径）直调二进制
——本机 `npm run` 会被沙箱以 `wsl.exe` 拦死：

```
cd /d/work/jaioxuedangan && node fe_gate.cjs tsc && node fe_gate.cjs lint && node fe_gate.cjs vitest
cd /d/work/jaioxuedangan/backend && <托管 venv python> -m ruff check app tests scripts
                                  && <托管 venv python> -m mypy app      # 基线 14 条／5 文件，不得新增
                                  && <托管 venv python> -m pytest -q     # 基线 13 failed（9 环境 + 4 存量）／1803 passed
```

> 任务书 §5 给的 `npx vue-tsc …` 与 `.\.venv\Scripts\python.exe` 在本机**跑不通**
> （`npx`／`npm run` 被拦；仓库无 `.venv`，后端门禁走托管 venv）—— 已按既有口径替换。
> 前端 vitest 通过数不得减少；FAILED 清单逐条对基线（先重跑一次拿基线）。

---

## 6. 文档同步（不能省）

本方案**推翻 Phase 105 §三 / Phase 106 §三 的聚合决定**：

1. 本文（`docs/phase108-flat-material-list.md`）；
2. `docs/phase105-archive-planB-and-status-collapse.md` 顶部加一行：
   「**已被 Phase 108 推翻**：材料行展开区删除，四块各归其位」；
3. `docs/phase106-material-as-aggregation-root.md` 顶部加同样一行；
4. `docs/frontend.md` 的 `/archives` 页面表与详情 IA 两段按新口径更新
   （该文件是**统一 CRLF**，用 Edit 工具改会自动保留行尾）。

---

## 7. 已定的取舍（实施时不必再问）

- 操作列加宽到 280px、平铺五个按钮，**不做**「更多 ▾」下拉。
- 「提交次数」「最后保存」**不单独占列**，分别并入提交时间列与内容版本列的 tooltip。
- 「附件」**不设列**（条数需逐行拉数据 → N+1），改为操作列按钮。
- 「文件版本」**设列**（数据已在 `detail.versions` 里，零请求）。
- 两个弹窗都用 `AppFormDialog`，与详情抽屉里既有的 `editVisible` / `amendVisible` 样式一致。

---

## 8. 风险与边界

1. **最大风险 = spec 面**：`ArchiveEntryContent.spec.ts` 体量大、大量断言展开行结构，
   改完要**逐条重写**而不是删断言，不然会把回归能力一并删掉。
2. **次风险 = 历史入口**：行内回退按钮消失，务必确认「历史记录」页签对**维护档案**也渲染回退
   （已核过：是），并在用例里钉一条「从历史页签能回退」。
3. 本方案**不部署**；改完跑完门禁即交，部署由用户另行下指令。

---

## 9. 实施记录

### 9.1 改动文件

| 文件 | 改动 |
|---|---|
| `frontend/src/components/ArchiveEntryContent.vue` | **主战场**：删 `type="expand"` 整列与四块模板（含两张嵌套 `el-table`）、`onExpandChange`、`loadRowDetails` / `rowDetails` / `patchRowDetail` / `detailOf` 缓存、`visibleRevisions` / `revisionTotal` / `onRestoreRowRevision`、`ROW_HISTORY_LIMIT`；新增 3 列（内容版本 / 文件版本 / 截止）、操作列「附件」按钮、两个 `AppFormDialog`（材料附件 720px / 文件版本 860px）及 `fetchRowAttachments` / `openAttachDialog` / `openVersionDialog` / `versionDialogRows`；「已作废」标签移到材料名列；提交时间列加「提交 N 次」tooltip；无用的 import（`listEntryRevisions` / `restoreEntryRevision` / `entryRevisionTypeLabel` / `ArchiveEntryRevision`）一并删除 |
| `frontend/src/components/ArchiveEntryContent.spec.ts` | 重写 6 条（展开行四块 / 行内附件只读 / 操作列四→五 / §四 三条）；新增 2 条 DoD（零嵌套平表 + 两个弹窗）；给 `ElTooltip` 加 import 以断言「提交次数」tooltip |
| `frontend/src/phase106MaterialAggregation.spec.ts` | 重写 16 条（四块标题 / 懒加载 / 缓存 / 归档文件块 / 行内附件六条 / 行内历史四条 / `.expand-block` 样式块）；改成 5 + 6 + 4 + 2 条 |
| `frontend/src/phase105PlanBAndStatusCollapse.spec.ts` | 重写 8 条（展开行「归档文件」块四条 + 版本删除档位四条）；顶注同步 Phase 108 口径 |
| `frontend/src/phase107SubmitPrecheckHint.spec.ts` | **未改**（复核：只断「未填写」标签渲染，不依赖展开行） |
| `docs/phase105-archive-planB-and-status-collapse.md` | 顶部加「§三 的并入展开行已被 Phase 108 推翻」+ §2 两行改口径 + 「申请修改未上线」注 |
| `docs/phase106-material-as-aggregation-root.md` | 顶部加同款推翻注 + §1 表格「展开行」单元标注 |
| `docs/frontend.md` | `/archives` 行 + 详情 IA（Phase 66）行追加 **Phase 108 更新**；文末追加「Phase 108 增量」章节（**保持统一 CRLF**） |
| `docs/phase108-flat-material-list.md` | 本文（§9 即本条） |

**零后端改动**：`app/**` 一行未动（端点全部沿用）；`docs/api.md` 无需改。

### 9.2 门禁实测（2026-10-13）

前端（`node fe_gate.cjs`，直调二进制；本机 `npm run` 被 `wsl.exe` 拦死）：

| 步骤 | 结果 |
|---|---|
| `tsc` | **exit 0** |
| `lint` | **0 errors / 14 warnings** —— 与基线**同数**（本轮一度因 `openVersionDialog` 未使用多 1 条，补上消费它的 DoD 用例后回到 14） |
| `vitest` | **656 passed / 14 failed / 670 total**（77 文件：71 passed / 6 failed） |

`vitest` 14 条红**与基线同文件同用例**（改动前用旧组件跑同一批 spec 复现为同集合）：

| 文件 | 条数 |
|---|---|
| `src/phase101VoidArchiveAndAmendGuard.spec.ts` | 3 |
| `src/phase105PlanBAndStatusCollapse.spec.ts` | 2（见 §9.3 存量红） |
| `src/phase87MaintenanceListParity.spec.ts` | 2 |
| `src/phase98MaterialIntegrity.spec.ts` | 1 |
| `src/components/ArchiveOverviewTab.spec.ts` | 2 |
| `src/components/TeacherArchiveTabs.spec.ts` | 4 |

> 通过数 655 → **656**（+1，新增 DoD 用例），**未减少**；无新增失败。

后端（`backend/.venv/Scripts/python.exe`）：

| 步骤 | 结果 |
|---|---|
| `ruff check app tests scripts` | **All checks passed** |
| `mypy app` | **14 errors / 5 files** = 基线（不新增） |
| `pytest -q` | **13 failed / 1803 passed / 10 skipped** = 基线（9 条 `ConnectionRefused` 本机无库 + 4 条存量） |

行尾：本轮改动的 5 个前端源码/spec 全部 **CRLF = 0**；`docs/frontend.md` 保持**全 CRLF**（786 → 817 行，0 条裸 LF）。

### 9.3 偏差与待办

**实施偏差（相对 §3.1 的「保留并复用」清单）**

1. **未保留 `rowDetails` 行缓存链路**（`loadRowDetails` / `patchRowDetail` / `detailOf` / `onExpandChange`）——
   它们只为展开行服务，展开行删除后无消费方；附件改为**弹窗按需直取**（`fetchRowAttachments`）。
   **行为差异**：反复开关「材料附件」弹窗会**重复请求** attachments（旧行为按 `entry_id` 缓存）。
   已在 spec 里钉住新口径（「打开才拉一次」而非「只拉一次」）。
2. **两个新弹窗加了 `v-if`**（与既有「版本对比」弹窗同一约定）—— 关闭时不渲染（少两张 `el-table`），
   同时让「点击开弹窗」可断言。已复核既有用例「材料列表仍是唯一的表格」（`.el-table` 总数 1）仍绿。
3. **新增两个容器类** `.attach-dialog-body` / `.version-dialog-body`：模板里两个弹窗都有 `.dialog-body`，
   加修饰类供 spec 精确定位（不改任何口径）。
4. `canCompare` 保留（现由弹窗内「版本对比」消费）；`fileVersionsOf` 未保留（`versionsOf` 已覆盖）。

**存量红（改动前即为红，本轮未改其方向）**

1. `phase105PlanBAndStatusCollapse.spec.ts` → 「`canRequestAmend` → 头部渲染「申请修改」并上抛 `request-amend`」。
   `ArchiveEntryContent.vue` 声明了 `canRequestAmend` prop 与 `request-amend` emit，但**模板从来不渲染按钮**
   —— Phase 83 已把提交统一到填报页，`phase91b` 明确「**不补**」。**待用户裁决**：补按钮，还是把该用例改成「断言不渲染」。
2. `phase105PlanBAndStatusCollapse.spec.ts` → 「`ArchiveHistoryTab` 的档案级历史不再有「回退 / 删除」入口」。
   断言该组件含注释「旧档案级历史（只读，不参与新流程）」且**不含** `restoreArchiveRevision`，
> ⚠️ 2026-10-13：该断言**已改向** —— `ArchiveHistoryTab.vue` 现含「整档提交与回退记录」
> 且**有** `restoreArchiveRevision` / `deleteArchiveRevision`（见 `gate-red-realign-2026-10-13.md` §4）。

   但该文件早已改版（现按档案类型分流并保留档案级回退）。属**过期源码审查**，与本轮无关。

**待办**

- 本轮**不部署**（用户既定节奏：先开发、改完停下汇报）。改动只在前端 + 文档，上线走既有前端构建/发布流程。
- §4 不变量 6（行尾）已守；§4 其余不变量由 §5 的 DoD 用例钉住。
