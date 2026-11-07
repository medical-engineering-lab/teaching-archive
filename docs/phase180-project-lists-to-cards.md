# Phase 180：三个项目档案列表统一改成卡片

> 范围：**只改展示形态**。不加功能、不改接口、不改权限、不改业务流程、不改数据库。
>
> 输入：用户给的「三个项目档案列表统一改成卡片」方案（截图对应 3 处列表）。
> 本文 = 方案落库版：**先核对了代码**，把方案里与现状不一致的地方对齐，再给出可直接照做的改法。
>
> **本轮只出方案，不改代码**（用户明确要求）。代码改动等确认后再开工。

---

## 0. 代码核查结论（与原始方案的 6 处差异，先对齐）

### 0.1 三张图 = 两个组件 ✅ 成立

| 截图 | 组件 | 位置 |
|---|---|---|
| 项目进度（本院） | `components/CollegeProjectPanel.vue` | `el-table` @ 339–403 |
| 我发布的项目档案 | `components/ProjectArchiveBoard.vue` | 左栏 `el-table` @ 584–636 |
| 学院的项目档案 | 同上 | 右栏 `el-table` @ 644–704 |

两组件都只被 `views/TaskCenterView.vue` 使用（`@ 889` / `@ 896`），没有第二个宿主。

### 0.2 ⚠️ 项目里**已经有**一套统一卡片组件，方案里「新增 ProjectArchiveCard」会是第 5 套视觉

`components/ArchiveCompactRow.vue` 是 **Phase 152（2026-10-17 用户裁决）**定下的「档案列表统一卡片行」，
现在被 4 个页面共用：

```text
views/ArchivesView.vue            管理端档案中心
components/MaintenanceConfigPanel.vue   维护档案配置
components/MyMaintenancePanel.vue        我维护的档案
components/TeacherArchiveTabs.vue        教师端三个页签
```

它已经具备本方案要的全部能力：

| 方案要求 | ArchiveCompactRow 现状 |
|---|---|
| 标题单行省略 + hover 全文 | `.archive-row__name` 已 `text-overflow: ellipsis` + `:title` |
| 状态标签在右上 | `statusText` / `statusTag` 在 `__side` |
| 辅助信息行 | `metaItems: string[]` + `#meta` 插槽，自动补 `·` 分隔、`flex-wrap` |
| 操作区右下 | `#actions` 插槽，容器**已统一 `stopPropagation`** |
| 点卡片打开详情 | `@open`；且自带 `Enter` / `Space` 键盘支持 |
| 点按钮不外溢 | 操作区集中拦截，按钮里不需要逐个写 `.stop` |

→ **推荐复用**（本文 §2 方案 A）。仍按原方案新建独立组件也做得到（方案 B），但会出现
「同样是档案行，档案中心是 68px 一行、项目列表是 4 行大卡」的第五种长法。

### 0.3 「项目进度」的操作列判据**不全是** `project_status`

方案 §3 写的优先级顺序对，但第二档的判据容易被写错：

```text
isProjectEditable(row)                                  → 撤销        （派生状态 editable）
['archived','void'].includes(String(row.status))         → 删除记录    （⚠️ 档案状态 row.status，不是 project_status）
project_status === 'submitted' && 在待审集合            → 去审核
project_status === 'submitted'                          → 「待审核」标签
```

`row.status`（档案状态）与 `row.project_status`（项目派生状态）是两个字段，**不能互换**。
卡片化只搬位置，判据一个字都不能动。

### 0.4 `CollegeProjectPanel` 现在**没有**行点击，卡片必须显式关掉点击

`ArchiveCompactRow` 的 `clickable` **默认 `true`**。项目进度卡片若漏传 `:clickable="false"`，
就会凭空多出「点卡片」交互 —— 违反方案 §3「不要新增卡片点击查看功能」。

### 0.5 「不做两列网格」当前已满足

`ProjectArchiveBoard.vue` 的 `.board-columns` 在 Phase 152 已改成 `display: block; width: 100%`
（`archiveListNavigation.spec.ts:37` 还钉着这条）。左右两栏靠 `v-show` 切换，不是并排两列。
→ 方案 §2「卡片宽度 100%，不做两列网格」**无需额外改动**。

### 0.6 有一条既有红可以顺手修掉

`phase158NewDot.spec.ts:269` 断言 `ProjectArchiveBoard.vue` 含 `row.project_status === 'pending_config'`，
但源码在 `f5ea275` 已改成 `projectNeedsConfig(row)`（配置态与归属拆开）。这条**自 `f5ea275` 起就是红的**
（Phase 179 实施记录里也记了）。本轮改这两块模板时顺手把断言改成钉 `projectNeedsConfig`。

---

## 1. 目标

三处项目列表从「横向摊开的表格」改成「紧凑卡片」，做到：

- 项目名 / 状态 / 负责人 / 期限**一眼可见**，不再横向滚动；
- 三个列表的**信息层级与按钮位置一致**（与档案中心的卡片行同一套视觉）；
- 操作按钮的**数量、显示条件、点击结果完全不变**。

不改：项目下发、新增项目档案、搜索、刷新、撤销、改派、配置、删除记录、去审核、子页签、红点、实时刷新、数据来源与接口。

---

## 2. 展示组件选型（**需要拍板**）

### 方案 A（推荐）：复用 `ArchiveCompactRow.vue`，不新增组件

```vue
<!-- 项目进度：不可点击（CollegeProjectPanel 现在也没有行点击） -->
<ArchiveCompactRow
  :name="row.title"
  :status-text="statusMeta(row).label"
  :status-tag="statusMeta(row).tag"
  :meta-items="cardMeta(row)"
  :clickable="false"
/>

<!-- 项目档案两栏：点卡片打开原详情抽屉 -->
<ArchiveCompactRow
  :name="row.title"
  :status-text="statusMeta(row).label"
  :status-tag="statusMeta(row).tag"
  :meta-items="cardMeta(row)"
  @open="openView(row)"
/>
```

字段映射（两个面板各一个纯函数，**只做拼串**）：

```ts
// CollegeProjectPanel
function cardMeta(row: ProjectRow): string[] {
  return [
    termLabel(row.year, row.term ?? 0),                    // 2026-2027 · 全学年
    `截止：${row.deadline ?? '—'}`,
    `负责人：${row.owner_name ?? '待配置'}`,
    progressText(row),                                     // 成员 3 · 已备齐 2 · 已归档 0
  ]
}

// ProjectArchiveBoard（左右栏同一份）
function cardMeta(row: ProjectRow): string[] {
  return [
    termLabel(row.year, row.term ?? 0),
    `截止：${row.deadline ?? '—'}`,
    `立项人：${row.creator_name ?? '—'}`,
    `负责人：${row.owner_name ?? '待配置'}`,
  ]
}
```

- 优点：**零新增组件**；自动获得 hover / 键盘 / 操作区防外溢；与档案中心长一个样；4 个现有宿主页面行为零变化（只加不改）。
- 代价：视觉上是「一行标题 + 一到两行元信息」，不是方案里那种「四行、每行一对字段」。字段**带标签**（`截止：` / `立项人：`）保证不歧义 —— 这与 `MyMaintenancePanel` 里 `立项人：xxx` 的既有写法一致。

### 方案 B：按原方案新建 `components/ProjectArchiveCard.vue`

严格照用户给的 4 行结构与 props 实现，样式另起一套（`border-radius: 6px` / `padding: 12px 14px`）。

- 优点：信息密度按方案排布，字段各自成行。
- 代价：新增第 5 套卡片视觉；要自己实现「点卡片打开 + 操作区防外溢」（方案 §4 已要求按钮写 `@click.stop`）；后续再改档案行样式时两边不同步。

### 补充选项 A+（若坚持 4 行又要单一真源）

给 `ArchiveCompactRow` 加两个**可选、默认空**的 props：`extraLines?: string[]`（每项 = 一行，行内自己用 `·` 拼）
与 `progressText?: string`。默认不传时 4 个现有宿主的渲染**逐字节不变**。
代价：动了共享组件（虽然是纯附加）。

> 本文 §3–§8 的字段映射与测试清单对 A / B **都成立**，只有「渲染层」不同。
> 下面统一用 A 的写法举例，选 B 时把 `<ArchiveCompactRow>` 换成 `<ProjectArchiveCard>` 并按方案 §2 传 props 即可。

---

## 3. 项目进度（本院）—— `CollegeProjectPanel.vue`

### 3.1 保留顶部工具条（不动）

`+ 项目下发`（`:disabled="!canDispatch"`）/ `项目名关键字`（`@keyup.enter="loadProgress"`）/ `刷新`。

### 3.2 表格 → 卡片列表

```vue
<el-card shadow="never" class="tams-card">
  <div v-loading="loading" class="card-list">
    <ArchiveCompactRow
      v-for="row in projects"
      :key="row.archive_id"
      :name="row.title"
      :status-text="statusMeta(row).label"
      :status-tag="statusMeta(row).tag"
      :meta-items="cardMeta(row)"
      :clickable="false"
    >
      <template #actions>
        <!-- 判据与顺序**照抄现有操作列**，只把 v-if 搬到卡片 -->
        <el-button v-if="isProjectEditable(row)" link size="small" type="danger" @click="onCancel(row)">撤销</el-button>
        <el-button
          v-else-if="['archived', 'void'].includes(String(row.status))"
          link size="small" type="danger" @click="onDeleteRecord(row)"
        >删除记录</el-button>
        <el-button
          v-else-if="row.project_status === 'submitted' && reviewArchiveIdSet.has(Number(row.archive_id))"
          link size="small" type="primary" @click="emit('go-review')"
        >去审核</el-button>
        <el-tag v-else-if="row.project_status === 'submitted'" size="small" type="warning">待审核</el-tag>
      </template>
    </ArchiveCompactRow>
    <p v-if="!loading && !projects.length" class="empty-hint">暂无项目</p>
  </div>
</el-card>
```

- `v-loading` 从 `el-table` 移到 `.card-list` 容器（方案 §7）。
- 空态：`<template #empty>暂无项目</template>` → `.empty-hint`（沿用 `MyMaintenancePanel` 的类名与样式）。
- 状态 / 进度 / 学年的口径函数 `statusMeta` / `progressText` / `termLabel` **原样复用**，不重写。

### 3.3 其余逻辑零改动

`loadProgress` / `emitDotState`（红点上报，含 `pendingConfigIds`）/ `reload` / 下发弹窗 / `submitDispatch` 全部不动。

---

## 4. 我发布的项目档案 —— `ProjectArchiveBoard.vue` 左栏

### 4.1 保留顶部

`我发布的项目档案 / 学院的项目档案` 切换 + 左栏 `新增项目档案`（`v-if="canCreate"`）。
**`el-radio-button value="mine"` 的裸文本不能动** —— `phase158NewDot.spec.ts:219` 钉着它。

### 4.2 表格 → 卡片

```vue
<div v-loading="loadingMine" class="card-list">
  <ArchiveCompactRow
    v-for="row in mineProjects"
    :key="row.archive_id"
    :name="row.title"
    :status-text="statusMeta(row).label"
    :status-tag="statusMeta(row).tag"
    :meta-items="cardMeta(row)"
    @open="openView(row)"
  >
    <template #actions>
      <template v-if="isEditable(row)">
        <el-button v-if="canManageProject(row)" link size="small" type="danger" @click="onCancel(row)">撤销</el-button>
        <el-button
          v-if="canManageProject(row) && row.owner_user_id"
          link size="small" type="warning" @click="openEdit(row)"
        >改派</el-button>
      </template>
    </template>
  </ArchiveCompactRow>
  <p v-if="!loadingMine && !mineProjects.length" class="empty-hint">暂无项目</p>
</div>
```

### 4.3 点击行为（关键）

- 现在：`@row-click="onProjectRowClick"`，函数里靠 `column.label === '操作'` 跳过操作列。
- 改后：`@open="openView(row)"`，**删掉 `onProjectRowClick`**（卡片操作区已统一 `stopPropagation`，不再需要按列名判断）。
- 选方案 B 时：每个按钮必须 `@click.stop`（方案 §4 的要求），否则点「撤销」会同时打开详情。

---

## 5. 学院的项目档案 —— 同一组件右栏

字段与左栏完全一致（`cardMeta` 同一个函数），卡片同样 `@open="openView(row)"`。

操作 = 左栏两项（撤销 / 改派，判据相同）**再加**配置：

```vue
<el-button
  v-if="canConfigureProject(row) && isEditable(row)"
  link size="small" type="success" @click="openConfig(row)"
>{{ configButtonText(row) }}</el-button>
```

文案仍由 `projectConfigButtonText(row)` 决定（`utils/projectStatus.ts`，读 `config_status`，缺失才回落 `project_status`）：

```text
pending_config → 配置    configuring → 继续配置    configured → 调整配置
```

**不许**改回「有没有负责人」的判断。红点逻辑（`pendingConfigIds` / `hasNewIds` / `markCollegeSeen`）整块不动。

---

## 6. 样式（选 A 时几乎不用写）

方案 A：卡片外观全在 `ArchiveCompactRow`，两个面板只需补容器与空态：

```css
.card-list { display: flex; flex-direction: column; gap: 10px; }
.empty-hint { margin: 24px 0; text-align: center; font-size: 13px; color: var(--el-text-color-placeholder); }
```

同时**删除**已无用的表格样式：
`ProjectArchiveBoard.vue` 的 `.board-pane :deep(.el-table)`、`.board-pane :deep(.el-table__body-wrapper .el-table__row)`。

方案 B：按用户给的 `border: 1px solid #e4e7ed; border-radius: 6px; padding: 12px 14px; background: #fff;`
（建议改用 `var(--el-border-color-lighter)` 等变量，与其余页面保持同一主题令牌）。

窄屏：两种方案都是「元信息 `flex-wrap` 换行、操作区靠右换行」，顺序不变。

---

## 7. 必须同步修改的测试（逐文件，含行号）

| 文件 | 现状 | 必改原因 / 改法 |
|---|---|---|
| `components/CollegeProjectPanel.spec.ts:74-84` | 断言 `wrapper.findAll('th')` 含「项目名 / 负责人 / 状态 / 截止」 | 无表格 → 改为「3 条数据 → 3 张卡片」+ 卡片文本含项目名 / 进度文案 / 状态 / 截止 |
| `archiveListNavigation.spec.ts:31-38` | `lists` 里断言 `@row-click="onProjectRowClick"` | 卡片化后该指令不存在 → 改为 `@open="openView(row)"`，并断言 **不含** `onProjectRowClick` |
| `phase158NewDot.spec.ts:268-271` | 断言 `row.project_status === 'pending_config'` | 本就是红的 → 改为钉 `projectNeedsConfig(` + `hasNewIds(` |
| `components/ProjectArchiveBoard.spec.ts` | 只有切换项 / 新增按钮 / 源码契约 | 追加：两栏各 3 条 → 各自 3 张卡片；点卡片调 `getProjectDetail`；配置按钮文案三态 |
| `phase80ProjectScope.spec.ts` | 源码契约（`selectedFormId` / `selectForm` / `form_ids`） | **不用改**（本轮不碰下发与新增表单），仅在跑门禁时确认仍绿 |

新增断言口径（方案 §8 的 8 条，落到用例）：

1. 三条数据 → 三张卡片（`.archive-row` 计数，或方案 B 的 `.project-card`）；
2. 项目进度卡片含 `成员 X · 已备齐 Y · 已归档 Z`；
3. 状态标签文案与颜色：`projectStatusMeta` 六态全覆盖（`utils/projectStatus.spec.ts` 已有同源断言，卡片侧只验渲染）；
4. 操作按钮逐状态不变：可编辑→撤销 / 已归档·void→删除记录 / 已提交且在待审→去审核 / 已提交不在→待审核；
5. 我发布 / 学院项目卡片点击 → `getProjectDetail(archive_id)` 被调；
6. 配置按钮按 `config_status` 三态；
7. 红点仍走 `archive_id` / `pendingConfigIds`（`emit('dot-state')` 载荷断言）；
8. 不产生新请求：挂载后 `listProjects` 调用次数与改前一致（me / others 各一次），`getProjectDetail` 只在点击后调。

---

## 8. 验收标准

| # | 验收点 |
|---|---|
| 1 | `CollegeProjectPanel` / `ProjectArchiveBoard` 里**不再出现 `el-table`** 用于列表（详情抽屉里的成员表保留） |
| 2 | 每条项目 = 一张卡片，宽度 100%，**无横向滚动** |
| 3 | 项目名、状态、负责人、截止日期在卡片上直接可读 |
| 4 | 表格里的 6 个字段全部保留（项目名 / 学年学期 / 截止 / 立项人 / 负责人 / 状态），进度仅项目进度页 |
| 5 | 项目进度：**点卡片不打开任何详情** |
| 6 | 项目档案两栏：**点卡片空白区打开原详情抽屉**；点撤销 / 改派 / 配置**不**打开详情 |
| 7 | 操作按钮数量与显示条件与改前逐状态一致（含「待审核」标签、`去审核` emit） |
| 8 | 配置按钮文案仍由 `config_status` 决定（配置 / 继续配置 / 调整配置） |
| 9 | 红点、子页签切换、实时刷新、搜索、下发、新增、导出等行为不变 |
| 10 | 无新增接口 / 字段 / 迁移 / 权限变更；`git diff` 里没有后端与 `api/` 目录改动 |
| 11 | 门禁：`vue-tsc` / `eslint --max-warnings 0` / `vitest run` / `vite build` 全绿 |

---

## 9. 明确不做（防止顺手扩大）

- ❌ 不改 `ArchiveCompactRow.vue`（选方案 A 时；选 A+ 只允许新增**可选** props）。
- ❌ 不改 `.board-columns` 布局、不改两栏 `v-show` 切换、不改子页签与红点。
- ❌ 不改 `utils/projectStatus.ts` 的任何判定（`projectStatusMeta` / `isProjectEditable` / `projectConfigButtonText` / `projectNeedsConfig`）。
- ❌ 不改 `CollegeProjectPanel` 的下发表单、`ProjectArchiveBoard` 的新增弹窗 / 改派弹窗 / 详情抽屉 / 配置抽屉内部。
- ❌ 不给项目进度加点击详情、不加分页、不加骨架屏、不加筛选、不加「按学年分组」。
- ❌ 不动后端、不动 `api/maintenance.ts` 类型。
- ❌ 不顺手改 `MyMaintenancePanel` / `MaintenanceConfigPanel` / `TeacherArchiveTabs` / `ArchivesView` 的卡片。

---

## 10. 实施顺序（确认后按此推进，每步跑门禁并停下汇报）

1. **组件选型落定**（A / A+ / B）—— 见 §2，需用户拍板。
2. **`CollegeProjectPanel`**：表格 → `.card-list` + 卡片 + 空态；删无用样式；改 `CollegeProjectPanel.spec.ts` 的两条表格断言。
3. **`ProjectArchiveBoard`**：左右两栏同时改；`onProjectRowClick` 删除、`@open="openView(row)"` 接线；删 `.el-table` 相关样式。
4. **测试**：改 `archiveListNavigation.spec.ts`、`phase158NewDot.spec.ts`（顺手修既有红），补 `ProjectArchiveBoard.spec.ts` 的卡片 / 点击 / 配置三态用例。
5. **门禁**：`vue-tsc` → `eslint` → `vitest run`（全量）→ `vite build`。
6. 汇总汇报，**不部署**。

---

## 11. 实施记录（本轮已按 **方案 A** 落地，未部署）

用户裁定：**方案 A（复用 `ArchiveCompactRow`，不新建卡片组件）**。

### 11.1 改了什么

| 文件 | 改动 |
|---|---|
| `components/CollegeProjectPanel.vue` | `el-table` → `.card-list` + `<ArchiveCompactRow :clickable="false">`；新增 `cardMeta()`（学年 / 截止 / 负责人 / 进度）；空态 `<template #empty>` → `.empty-hint`；删表格列与 `.hint` 里的进度 span |
| `components/ProjectArchiveBoard.vue` | 左右两栏同时改卡片；新增共用 `cardMeta()`（学年 / 截止 / 立项人 / 负责人）；删 `onProjectRowClick`（按列名跳操作列的守卫随表格一起消失），改 `@open="openView(row)"`；删 `.board-pane :deep(.el-table*)` 两条样式 |
| `components/CollegeProjectPanel.spec.ts` | 表格表头断言 → 卡片断言；新增「3 条 → 3 张卡」「卡片不可点击」「空态」与五态按钮矩阵 |
| `components/ProjectArchiveBoard.spec.ts` | 新增卡片化 describe：两栏各 3 张、点卡片调 `getProjectDetail`、操作区不外溢、配置三态、红点仍含 `configuring`、空态 |
| `archiveListNavigation.spec.ts` | `@row-click="onProjectRowClick"` → `@open="openView(row)"`，并反向钉住旧标识符已消失 |
| `phase158NewDot.spec.ts` | 陈旧断言 `row.project_status === 'pending_config'` → `projectNeedsConfig(row)`（**修掉一条自 `f5ea275` 起就红的用例**，见 §0.6） |

按钮判据**逐字保留**：项目进度 `isProjectEditable` → 撤销 / `row.status ∈ {archived, void}` → 删除记录 /
`submitted` 且在待审集合 → 去审核 / `submitted` → 待审核标签；两栏 `isEditable` + `canManageProject` +（右栏）`canConfigureProject && isEditable`。

### 11.2 门禁实值

- `vue-tsc --noEmit` exit 0；`eslint --max-warnings 0`（6 个改动文件）0 错；
- 目标 5 个 spec **65 passed**；`ProjectArchiveBoard` 10 / `CollegeProjectPanel` 10；
- 全量 `vitest`：**1397 passed / 2 failed**（119 文件）；`vite build` ✓ 26.22s。

### 11.3 两条红与本轮无关（并行提交引起，别记到本 phase 账上）

`095857e`（19:13，`fix(config): hide revoked maintenance assignments from role panels`）从
`MaintenanceConfigPanel.vue` 删掉了状态筛选（22 行），但只同步了 `MaintenanceConfigPanel.spec.ts`，
漏了两个**源码契约**用例：

```text
phase151MaintenanceCardLayout.spec.ts  期望 { value: 'active', label: '生效中' }
phase153ListPagingAndStatus.spec.ts    期望 status: statusFilter.value || undefined
```

两条都只是 `readFileSync` + `toContain` 的字面量断言，与该面板现在的实现不符 ——
本轮**未触碰** `MaintenanceConfigPanel.vue`（`git status` 可证），修法是删/改这两处断言，
建议由那次改动的作者一并处理，或另行确认后再动。

