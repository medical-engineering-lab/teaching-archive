# Phase 67：档案详情信息架构 v2（去掉「更多」，顶部单一主操作）

> 上游：Phase 66 `docs/phase66-archive-detail-ia-rework.md`（拆出详情页壳 + 6 页签）。
> 本轮把 Phase 66 遗留的「主操作 + 更多 ▾」继续收敛为**顶部只有一个主操作**，
> 并把散落的读写入口按「职责唯一」重新归位。
>
> 一句话：**去掉「更多」，顶部只留一个主操作；编辑信息进概览，编辑内容进年度内容，
> 附件进附件页，历史进历史页，维护档案彻底去掉成果页。**

---

## 1. 现状（Phase 66 之后）

```text
ArchiveDetailDrawer（861 行）
  ├─ 顶部：ArchiveActionBar = [主操作] [更多 ▾]
  │       更多 = 查看详情 / 附件 / 历史版本 / 成果 / 下载最新 PDF / 预览 / 打印 / 对比版本
  │              + 作废档案 / 恢复档案（危险）
  ├─ 页签 维护：概览 │ 年度内容 │ 附件 │ 历史版本 │ 成果 │ 流转记录（默认年度内容）
  │   页签 项目：概览 │ 附件 │ 成果 │ 流转记录（默认概览）
  └─ 弹窗：编辑档案 / 审核 / 申请修改 / 选表 / 附件预览 / 版本对比
```

遗留问题（本轮要解决的）：

1. **「更多」把导航项与读写动作混在一个下拉里**，用户找不到；同一个动作（预览 / 打印 /
   下载）在「更多」与页签里各有一份入口。
2. **概览页挂着「授权」块**（`archive:grant:manage` 才显示），与「概览 = 只读元数据」的定位冲突。
3. **年度内容页签没有「编辑内容」入口** —— 只能在附件 / 历史页签之间跳，**根本进不去在线表格**。
   这是本轮最实质的功能缺口。
4. **没有档案级能力字段**：`ArchiveDetail` 只有 `has_online_form`，按钮显隐靠前端拼权限码
   （`utils/archiveActions.ts` + 抽屉里 8 个 computed），与 Phase 65「能力位驱动」口径不一致。
5. **维护档案多了一个「成果」页签**（文件 / PDF 版本），与「历史记录」（内容版本）并列，
   用户侧无法理解两者差别。
6. 任务中心（`TaskCenterView.vue`）已有「待我审核档案」，详情里的「审核」是**冗余入口**。

---

## 2. 目标信息架构

```text
┌ 档案编号 + 名称 ────────────────────────────┐
│ 档案类型 · 状态                              │
│                                  [一个主操作] │
├ 页签 ───────────────────────────────────────┤
```

维护档案：

```text
概览 | 年度内容 | 附件 | 历史记录 | 流转记录        （默认「年度内容」）
```

项目档案：

```text
概览 | 附件 | 归档文件 | 流转记录                  （默认「概览」）
```

口径：

- 维护档案**不再有「成果」页签**（文件 / PDF 版本对维护档案不展示文案上的独立入口）；
- 项目档案的「成果」页签**显示名改为「归档文件」**，`tab key` 仍是 `outcome`
  （见 §7 差异表第 1 条：不改 key，避免波及 `ArchiveTabKey` 类型与全部引用）；
- 维护档案的「历史版本」页签**显示名改为「历史记录」**（内容 = `archive_revision` 内容版本）。

---

## 3. 顶部：只有一个主操作

顶部结构（`ArchivePrimaryAction.vue`）：

```text
档案类型标签 · 状态标签 · 档案编号            [主操作]
```

**不再有**：`更多 ▾` / 预览 / 打印 / 下载 / 申请修改 / 编辑信息 / 编辑表格 / 作废。

主操作解析（`utils/archiveActions.ts` → `resolvePrimaryAction`）：

| 档案类型 | 状态 | 主操作 | 动作码 → 行为 |
|---|---|---|---|
| 维护 | 当前年度 `draft` 且可编辑且已绑在线表 | **继续填写** | `fill_content` → 直接打开在线表格 |
| 维护 | 其余（`finalized` / `locked` / `cancelled` / 无年度 / 未绑表） | **查看内容** | `view_content` → 切到「年度内容」页签 |
| 项目 | `draft` 且 `can_submit_project` | **提交项目** | `submit_archive` → 二次确认后提交 |
| 项目 | 修改中（`review_kind=ARCHIVE_AMEND_DRAFT`）且 `can_submit_project` | **提交修改** | `submit_amend` → 提交学院审核 |
| 项目 | `submitted` 且 `can_review_archive` | **审核** | `review` → 打开审核弹窗 |
| 项目 | `submitted` 且不可审核 | **查看审核进度** | `view_timeline` → 切到「流转记录」页签 |
| 项目 | 其余（`archived` / `rejected` / `void`） | **查看归档文件** | `view_outcome` → 切到「归档文件」页签 |

维护档案「继续填写」`fill_content` 的边界：

- `entry.form_instance_id` 有值 → 走 `openArchiveEntryForm()` 打开
  `/forms/instances/{id}?archive_id={archiveId}`；
- 为空 → **不跳空白页**，提示「该年度尚未绑定在线表格」并切到「年度内容」页签。

---

## 4. 各页签职责（唯一入口）

### 4.1 概览

只读元数据（编号 / 类型 / 栏目 / 学年 / 负责人 / 上传人 / 状态 / 最近更新 / 最新 PDF / 说明）。
右上角**唯一**次级入口：

```text
[编辑信息]        ← 仅 can_edit_metadata 为真时渲染
```

「编辑信息」只改**档案元数据**（名称 / 编号 / 学年 / 负责人 / 说明），
不碰年度内容 / 表格 / 附件 / PDF / 历史版本。

**移除**：授权块（`grants` / `grantsVisible` / `grant` 事件）。授权的前端维护入口本轮下线
（后端 `GET|PUT /archives/{id}/grants` 保留不动，前端不再调用）。

### 4.2 年度内容（仅维护档案）

```text
[2025] [2026] [2027] [+ 新增年度]
状态 · 当前内容版本 · 当前 PDF · 附件数 · 截止时间

[编辑内容 / 继续填写] [保存（生成新版本）] [确认完成] [作废年度] [重新开放]
[下载当前 PDF] [打印]
管理附件（N）→        查看历史版本（vN）→
```

- **「编辑内容 / 继续填写」是本轮新增的实质入口**（现状缺失）：按 `form_instance_id`
  跳 `/forms/instances/{id}?archive_id={archiveId}`，复用 `FormFillView.vue` 的富文本与保存能力，
  **不重做表单编辑器**。
- 「保存」仍是**基于当前内容生成一个内容版本**（`PUT /archive-entries/{id}` 快照在线表格）；
  真正的文字编辑在 `FormFillView` 完成。
- 「下载当前 PDF」「打印」为**决策 4 的补充**（见 §6）：维护档案没有「归档文件」页签，
  所以把这两个只读动作挂在年度内容摘要区，避免功能丢失。
- 附件表 / 历史版本表**仍在各自页签**，这里只保留数量与跳转入口（Phase 66 口径不变）。
- 年度级危险动作（作废年度 / 重新开放）**留在本页签**，不上移顶部（Phase 66 §7 差异表第 3 条不变）。

### 4.3 附件（全档案唯一附件入口）

查看 / 上传 / 删除 / 下载 + 预览。用「来源」列区分年度附件与档案附件，
**不做两个标题区块**（Phase 66 口径不变）。

### 4.4 历史记录（仅维护档案）

`archive_revision` 内容版本：预览 / 版本对比 / 恢复（新增版本，历史保留）/「当时 PDF」下载。
**不含**文件版本。

### 4.5 归档文件（仅项目档案）

原「成果」页签，显示名改为「归档文件」：

- 表格清单（`detail.versions` 按 `form_instance_id` 去重）+ 文件版本预览 / 对比 / 下载 / 打印；
- 转换失败可重试（不阻断）；
- **新增**本页签内的次级入口（承接顶部「更多」删除后的动作，见决策 1）：
  - `[编辑表格]` ← 仅 `has_online_form && canOpenFormEdit` 时渲染；
  - `[申请修改]` ← 仅 `canRequestAmend && !canOpenFormEdit` 时渲染（与「编辑表格」互斥）。

### 4.6 流转记录

创建 / 编辑 / 保存 / 确认 / 作废 / 恢复 / 下载 / 审核 / 提交。
时间统一 `YYYY-MM-DD HH:mm`（Phase 66 已实现，本轮不变）。

---

## 5. 删除的动作与去向

| 动作 | Phase 66 位置 | Phase 67 位置 |
|---|---|---|
| 更多 ▾ | 顶部 | **删除**（不再有） |
| 查看详情 | 更多 | 点页签「概览」 |
| 查看附件 | 更多 | 点页签「附件」 |
| 历史版本 | 更多 | 点页签「历史记录」 |
| 成果 | 更多 | 点页签「归档文件」（项目） |
| 下载最新 PDF | 更多 | 年度内容摘要区（维护）/ 归档文件（项目） |
| 预览 / 打印（顶部） | 更多 | 归档文件页签内（项目）/ 年度内容摘要区（维护） |
| 编辑信息 | 更多 | **概览右上角** |
| 编辑表格 | 更多 | **归档文件页签内**（项目） |
| 申请修改 | 更多 | **归档文件页签内**（项目） |
| 作废年度 | 年度内容 | 年度内容（不变） |
| 作废档案 / 恢复正常 / 恢复档案 | 更多（危险） | **详情里删除**；列表页本轮不补（决策 2） |
| 授权 | 概览块 | **移除前端入口**（后端接口保留） |
| 审核 | 更多 | 项目 `submitted` 状态的**主操作**（任务中心仍是正式入口） |
| 提交审核 | 更多 | 项目 `draft` 状态的**主操作**「提交项目」 |
| 提交修改 | 更多 | 项目修改中状态的**主操作**「提交修改」 |

---

## 6. 本轮已决事项（用户拍板）

| # | 议题 | 决策 |
|---|---|---|
| 1 | 项目档案的「编辑表格 / 申请修改 / 提交修改 / 审核」放哪 | **「编辑表格」「申请修改」放「归档文件」页签内次级按钮；「提交修改」「审核」升为对应状态的顶部主操作** |
| 2 | 「作废档案 / 恢复正常 / 恢复档案」从详情移除后是否在列表页补入口 | **本轮只移除、不补**。后果：`status=void` 在前端暂无入口，仅后端接口可调（已在此登记为已知缺口） |
| 3 | 后端是否补档案级能力字段 | **本轮落后端**（§6.1） |
| 4 | 维护档案去掉「成果」页签后 PDF / 打印怎么办 | **在年度内容摘要区补「下载当前 PDF」「打印」** |

### 6.1 后端能力字段（`ArchiveDetail`）

按用户方案 §6 新增 3 个，另**补 1 个**（理由见下）：

| 字段 | 语义 | 前端消费方 |
|---|---|---|
| `can_edit_metadata` | 可编辑档案元数据（名称 / 编号 / 学年 / 负责人 / 说明） | 概览右上角「编辑信息」 |
| `can_submit_project` | 项目档案可提交（草稿提交 / 修改中提交） | 顶部主操作「提交项目 / 提交修改」 |
| `can_manage_archive` | 可执行档案级**状态管理**动作（作废 / 恢复正常 / 恢复） | **本轮无消费方**（决策 2），先落契约，供后续管理端使用 |
| `can_review_archive` | 可审核该档案（**补充字段**） | 顶部主操作「审核」 |

**为什么补 `can_review_archive`**：用户方案 §6 只列了 3 个字段，但决策 1 要求「审核」升为
主操作，而审核资格由**审核授权**（`review_grant_service.resolve_reviewers`）决定，
**不能**用 `archive:review` 权限码近似（2026-10-01 起审核权与权限码解耦）。
为满足「前端只读能力字段」，补第 4 个字段。

**计算成本控制**：`can_review_archive` 需要查审核人集合，因此**仅当 `status == submitted`
且 `principal.has_permission("archive:review")`** 时才计算；其余状态恒 `false`，
不增加非审核中详情请求的查询数。

**仍未并入能力字段的动作**：「编辑表格」（`canOpenFormEdit`）与「申请修改」（`canRequestAmend`）
的判定涉及 `has_online_form`、`review_kind`、`maintenance:override|configure` 等，
本轮**沿用 Phase 66 的前端既有口径**（在抽屉里算完以 prop 下发给「归档文件」页签），
未并入本轮后端字段。若后续要彻底去权限码，再补 `can_edit_content` / `can_request_amend`。

---

## 7. 与用户方案的差异表

| # | 用户方案 | 本落档 | 理由 |
|---|---|---|---|
| 1 | 「成果」页签改名「归档文件」 | 只改**显示名**，`tab key` 仍是 `outcome` | 改 key 要动 `ArchiveTabKey` 类型与全部引用；方案 §5.2 自己给的项目页签数组也写的 `'outcome'` |
| 2 | §6 建议补 3 个档案级能力字段 | 补 **4** 个（多 `can_review_archive`） | 「审核」升主操作必须有准确闸门；审核资格走审核授权而非权限码 |
| 3 | 「编辑内容」由 `ArchiveDetailDrawer` 负责路由跳转 | 一致，但把跳转抽成 `utils/archiveNavigation.ts` 共用 | 管理端「年度记录」弹窗（`ArchiveEntryPanel`）也内嵌同一个 `ArchiveEntryContent`，**不做第二套** |
| 4 | 「作废档案 → 管理端列表或系统管理页」 | 本轮**只从详情移除，列表不补** | 用户决策 2；已登记为已知缺口 |
| 5 | 维护档案页签 5 个（无成果） | 一致 | — |
| 6 | §3 年度内容按钮只列 4 个 | 增补「下载当前 PDF」「打印」 | 用户决策 4；否则维护档案的 PDF / 打印彻底无入口 |
| 7 | §5.1 删 `ArchiveActionBar` 换 `ArchivePrimaryAction` | 一致（连 spec 一起替换） | — |

---

## 8. 组件职责

| 文件 | 变更 |
|---|---|
| `utils/archiveActions.ts` | 删 `commonMore` / `more` / `dangerItems` / `resolveArchiveActions`；新增 `resolvePrimaryAction`；维护页签 5 个、项目 4 个；`history`→「历史记录」、`outcome`→「归档文件」；动作码收敛为联合类型 `ArchiveActionCode`（`switch` 漏分支能被 `vue-tsc` 抓到） |
| `utils/archiveNavigation.ts` | **新增**：`openArchiveEntryForm(router, {archiveId, formInstanceId})`，抽屉与管理端弹窗共用 |
| `utils/archivePrint.ts` | **新增**：`printArchive(archiveId)`（`iframe` + 一次性打印票据）—— 打印从抽屉顶部下沉后，「年度内容」与「归档文件」两处共用 |
| `components/ArchivePrimaryAction.vue` | **新增**：只渲染一个主操作按钮（emit 类型即 `ArchiveActionCode`） |
| `components/ArchiveActionBar.vue` + `.spec.ts` | **删除**（备份在 `.archive/phase67/`） |
| `components/ArchiveDetailDrawer.vue` | 删操作条 / 授权列表 / `onAction` 大 switch / 顶部预览打印下载 / 作废与恢复；新增 `runPrimaryAction` / `openEditInfo` / `openEditContent`；「归档文件」页签的 `edit-form` / `request-amend` 事件在此分发 |
| `components/ArchiveOverviewTab.vue` | 删 `grants` / `grantsVisible` / 授权表 / `grant` 事件；新增 `[编辑信息]`（`can_edit_metadata` 控制） |
| `components/ArchiveContentTab.vue` | 透传 `edit-content` |
| `components/ArchiveEntryContent.vue` | 新增「编辑内容 / 继续填写」按钮与 `edit-content` 事件；新增「下载当前 PDF」「打印」；「确认」→「确认完成」 |
| `components/ArchiveOutcomeTab.vue` | 显示名「归档文件」；新增 `[编辑表格]` `[申请修改]` `[下载]` `[打印]`；**移除** `defineExpose({preview, compare})`（顶部入口已删，顺带消掉 Phase 66 那个「v-for 内模板 ref 是数组」的隐患） |
| `components/ArchiveEntryPanel.vue` | 接 `edit-content`（管理端弹窗同样能进在线表格） |
| `api/archives.ts` | `ArchiveDetail` 补 4 个能力字段声明 |

---

## 9. 测试清单

前端（vitest）：

- `utils/archiveActions.spec.ts`：页签集 / 默认页签 / **主操作 7 条分支**（维护 draft 有表 / 维护无表 /
  维护已确认 / 项目 draft 可提交 / 项目修改中 / 项目 submitted 可审核 / 项目 submitted 不可审核 /
  项目 archived）。
- `components/ArchivePrimaryAction.spec.ts`：只渲染一个按钮 / `null` 时不渲染 / 点击 emit / busy 置灰。
- `components/ArchiveDetailDrawer.spec.ts`：维护 5 页签默认年度内容、项目 4 页签默认概览、
  懒加载、主操作随 `can_*` 变化、**顶部没有「更多」按钮**、授权块不再渲染、「编辑信息」开弹窗、
  打开失败空态。
- `components/ArchiveEntryContent.spec.ts`：新增「编辑内容 / 继续填写」emit `edit-content`
  （有 `form_instance_id`）/ **无表时不 emit 且提示**、「下载当前 PDF」「打印」按钮、
  附件表与历史版本表仍不在本组件内。
- `components/ArchiveOverviewTab.spec.ts`：**新增**（概览是只读元数据 + 编辑信息按钮 +
  `can_edit_metadata=false` 时不渲染 + 无授权表）。
- `components/ArchiveOutcomeTab.spec.ts`：**新增**（显示名「归档文件」、编辑表格 / 申请修改按钮
  按 prop 显隐、`defineExpose({preview, compare})` 仍在）。

后端（pytest）：`tests/test_phase67_archive_capabilities.py`（无 DB 打法）——
`_to_detail` 结果带 4 个字段、`can_review_archive` 仅在 `submitted` 时计算。

E2E：`package.json` 有 `test:e2e` 但无 `@playwright/test` 依赖、`frontend/e2e/` 不存在 →
**本轮仍无法落地教师端 E2E**（Phase 66 已登记）。

---

## 10. 无 PG 环境验收项（真机执行）

1. 维护档案：打开详情 → 默认「年度内容」→ 有「编辑内容」→ 能进 `FormFillView` →
   保存后生成新版本 → 历史记录出现新 `vN` → 无「成果」页签、无「更多」。
2. 项目档案：`draft` 时主操作 = 提交项目；`submitted` 时审核人主操作 = 审核、
   非审核人 = 查看审核进度；归档文件页签能预览 / 对比 / 下载 / 打印。
3. 「编辑信息」改名称 / 编号 / 学年 / 负责人 / 说明后，列表同步刷新。
4. 年度内容「下载当前 PDF」「打印」可用（无 PDF 时给明确提示）。
5. 概览不再出现授权块；`GET /archives/{id}/grants` 仍可被后端调用（接口保留）。
6. `alembic heads` 单头不变（本轮**无迁移**）。

---

## 11. 本机验收结果（2026-10-06）

| 门禁 | 结果 | 对比 Phase 66 |
|---|---|---|
| `vue-tsc --noEmit` | 通过（无输出） | 一致 |
| `eslint .` | 通过（无输出） | 一致 |
| `vitest run` | **303 passed / 47 files** | 279 / 45（+24 条、+2 文件） |
| `vite build` | 通过，`built in 29.45s`，`dist/{assets,index.html,pdf}` | 一致 |
| 后端 `ruff check app tests` | 通过 | 一致 |
| 后端 `mypy app` | **19 条存量、零新增** | 一致 |
| 后端 `pytest -q` | **769 passed / 9 failed / 10 skipped** | 763 / 9 / 10（+6 条新用例；9 条仍是无本机 PG 的 `ConnectionRefusedError` 环境红） |
| `alembic heads` | 单头 `0051_maintenance_archive_rework` | 一致 |

**踩坑记录（可复用）**：前端构建**不要**先 `shutil.rmtree('<前端>/dist')` ——
沙箱对 `dist` 下的 348 个文件的批量删除会触发 `SAFE_DELETE_BULK_CONFIRM_REQUIRED`
并让整条命令链中断（`BUILD=1`）。`vite build` 自身在 outDir 位于 root 内时会
`emptyOutDir`，直接跑即可。（Phase 66 记忆里的「先清 dist」在本机反而不成立。）

**复测佐证（收尾时二次实测，用于排除侥幸）**：

| 操作 | 结果 |
|---|---|
| `dist/` 现状 | 存在，共 **346 个文件**（远超 50 的批量删除阈值） |
| 直接 `await build({root})`（**不清 dist**） | **成功**，`✓ built in 16.64s`，`emptyOutDir` 自行清空，**零守卫提示** |
| 临时脚本是否被打包进产物 | **否**（脚本在 `frontend/` 根目录，不在 `public/`，`dist/` 清单里没有它） |
| Python `shutil.rmtree('frontend/dist')` | 本次被沙箱放行执行（`Sandbox bypassed (escalation-approved)`）；Phase 67 同一操作曾被守卫中断 → **行为不确定，故不要依赖** |

结论：build 步骤**唯一可靠写法**是「临时 JS API 脚本 + 直接 `build()` + 跑完 `os.remove` 脚本」，
**既不预清 `dist`、也不用 CLI `vite.js build`**（CLI 会卡在 `✓ N modules transformed`）。

**未落地 / 已知缺口**：

1. `can_manage_archive` 无前端消费方（决策 2：作废 / 恢复正常 / 恢复档案只从详情移除，
   列表入口本轮不补）→ `status=void` 在前端无入口。
2. 「编辑表格」「申请修改」仍由前端算能力（未并入档案级能力位，见 §6.1 末段）。
3. 教师端 E2E 仍无法落地（无 `@playwright/test` 依赖、`frontend/e2e/` 不存在）。
4. 真机（有 PostgreSQL）验收项见 §10，**本轮未执行**。
5. 本轮**未部署任何东西**。
