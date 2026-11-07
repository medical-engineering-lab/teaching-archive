# Phase 79：弹窗点击遮罩关闭 · 学院「项目档案」界面整改（下发改按钮 + 弹窗）

> 落档日期：2026-10-07 ｜ 来源：用户 1 图 + 口头拍板
> **范围已定死**：**(b) 全站表单类弹窗统一 → 抽 `AppFormDialog` 组件**（不再逐个加属性）+ **守卫测试**（防复发）。
> 状态：**已拍板，待实施** ｜ **无数据库迁移**、**无后端改动**（纯前端）

## 0. 一句话

**所有表单类弹窗**统一走新组件 `AppFormDialog`（内部固定不点遮罩关、不 ESC 关，防填一半丢数据），
并加**守卫测试**防复发；学院「项目档案」**去掉子页签**、**常规直接显示项目进度**、「项目下发」抽成**按钮 + 弹窗**。

## 1. 需求 → 决策

| # | 需求 | 决策 |
|---|---|---|
| 1 | 弹窗点空白会直接关闭 | ✅ **(b) 全站表单类统一** —— **抽 `AppFormDialog`**（内部固定 `close-on-click-modal=false` / `close-on-press-escape=false`）+ **守卫测试** |
| 2 | 院系界面：常规显示**项目进度** | ✅ 删子页签，直接渲染进度表格 |
| 3 | 「项目下发」做成**按键**，不再是单独一页 | ✅ 进度卡片右上角 `+ 项目下发` 按钮 |
| 4 | 点击出现**弹窗** | ✅ 下发表单整块搬进 `AppFormDialog` |
| 5 | 发布后行为 | ✅ 关闭弹窗 + **刷新进度列表**（改掉"发布后自动跳到项目进度"文案） |

## 2. 弹窗修复（范围 b：全站表单类）

### 2.1 根因

Element Plus `el-dialog` 默认 `close-on-click-modal = true`（且 `close-on-press-escape = true`）→ 点遮罩 / 按 ESC 即
`update:modelValue(false)`；项目里绝大多数弹窗**未显式关闭**。

### 2.2 解法：抽 `AppFormDialog.vue`（新建，**定死**）

**为什么存在**：把「不点遮罩关、不 ESC 关」固化成组件默认值，用法与 `el-dialog` 一致（换标签名即可）。

```vue
<script setup lang="ts">
/**
 * 表单类弹窗外壳（Phase 79）。
 * 固定 close-on-click-modal = false / close-on-press-escape = false，其余 props / slots 全透传，
 * 用法与 el-dialog 一致（把标签名替换成 AppFormDialog 即可）。
 */
defineOptions({ inheritAttrs: false })

const props = withDefaults(defineProps<{
  modelValue: boolean
  title?: string
  width?: string | number
  /** 需要「点遮罩可关」的场景显式传 true（默认一律不关） */
  closeOnClickModal?: boolean
  closeOnPressEscape?: boolean
}>(), {
  width: '560px',
  closeOnClickModal: false,
  closeOnPressEscape: false,
})

const emit = defineEmits<{ 'update:modelValue': [value: boolean] }>()
</script>

<template>
  <el-dialog
    v-bind="$attrs"
    :model-value="props.modelValue"
    :title="props.title"
    :width="props.width"
    :close-on-click-modal="props.closeOnClickModal"
    :close-on-press-escape="props.closeOnPressEscape"
    @update:model-value="emit('update:modelValue', $event)"
  >
    <slot />
    <template v-if="$slots.header" #header><slot name="header" /></template>
    <template v-if="$slots.footer" #footer><slot name="footer" /></template>
  </el-dialog>
</template>
```

要点：
- `v-bind="$attrs"` 在前、两个属性在后 → **显式属性优先**，调用方顺手的 `:close-on-click-modal="true"` 会被 props 覆盖（要开走 `closeOnClickModal` prop）。
- `defineOptions({ inheritAttrs: false })` 避免 attrs 同时落到根节点。

**迁移方式（每个文件）**：
`import AppFormDialog from '@/components/AppFormDialog.vue'`，再把 `<el-dialog` / `</el-dialog>` **成对**替换为 `<AppFormDialog` / `</AppFormDialog>`（**注意别漏闭合标签**）。

### 2.3 迁移清单（**已全库重扫：21 文件 / 42 处**）

> 原文档写的「7 文件 / 20 处」**作废** —— 它只扫了 `components/`，**漏掉了整个 `views/`**，也漏了 `TeacherArchiveTabs` / `ProjectConfigPanel`。
> 下表为**全量重扫结果**（`<el-dialog` 逐处按「是否表单类」分类）。**表单类一律换 `AppFormDialog`；纯展示类保留默认。**

**`components/`（10 文件）**

| 文件 | 处（标题） | 分类 |
|---|---|---|
| `ArchiveAttachmentsTab.vue` | 附件（含上传） | **表单 → 换** |
| `ArchiveDetailDialog.vue` | 档案详情 | 纯展示 → 保留 |
| `ArchiveEntryContent.vue` | 新增材料 / 修改信息 | **表单 → 换** |
| `ArchiveOutcomeTab.vue` | 版本对比 | 纯展示 → 保留 |
| `ProjectArchiveBoard.vue` | 新增项目档案 / 改派负责人 | **表单 → 换** |
| `ProjectConfigPanel.vue` | 添加教师到本项目 | **表单 → 换** |
| `MaintenanceConfigPanel.vue` | 新增 / 改派 / 修改配置 | **表单 → 换**；详情 → 保留 |
| `MyMaintenancePanel.vue` | 新增 / 修改配置 / 选择预设表格 / 我的附件 | **表单 → 换**；**详情 ×2 → 保留** |
| `ArchiveDetailDrawer.vue` | 编辑信息 / 审核档案 / 申请修改 / 选表 | **全表单 → 换** |
| `TeacherArchiveTabs.vue` | 维护项详情（保留）/ 项目档案附件（换） | 混合 |

> **修正 1（原文档标错）**：`MyMaintenancePanel.vue` 里被标成「附件弹窗内有上传 → 必改」的那处，**实际是「详情」弹窗（纯展示）**；
> 真正的附件弹窗是另一处（title「我的附件（项目档案）」）。**逐个以 title 与内容为准，别照抄旧清单**。
>
> ⚠️ **2026-10-13**：本表里 `MyMaintenancePanel.vue` 的三处弹窗（详情 / 档案详情 / 我的附件）已**整块退役**
> （操作列整列下线 → 唯一入口是行点击进档案详情抽屉），故 `详情 ×2 → 保留` 那格随之失效。
>
> **修正 2（实施时按内容重判）**：`ArchiveAttachmentsTab.vue` 那处（title 动态 `previewTitle`）**实际是「预览」弹窗（`PdfViewer`）**，
> 上传是**行内**（材料下拉 + 上传按钮），并非弹窗 → **保留 `el-dialog`**，不改 `AppFormDialog`。
>
> **修正 3**：`ArchiveOutcomeTab.vue`「版本对比」含两个版本 `el-select` → 会被守卫命中，但它属**纯展示**（A/B 预览）；
> 处置 = **保留 `el-dialog` + 显式 `:close-on-click-modal="false"`**（守卫允许的两条出路之一），避免误关丢失当前对比选择。
> `ArchiveDetailDrawer.vue`「选择要编辑的表格」（无输入控件）按原表**照迁移**（该文件 4 处统一）。
>
> **实施后实况（2026-10-07）**：42 处 = **迁移 31 处**（17 文件）＋ **保留 11 处**（10 处纯展示 `el-dialog` ＋ 1 处显式关遮罩）；
> 全库 `el-dialog` 仅剩 12 个（含 `AppFormDialog.vue` 自身那个外壳）。

**`views/`（11 文件，原文档整段漏掉）**

| 文件 | 处（标题） | 分类 |
|---|---|---|
| `ArchivesView.vue` | 上传档案 | **表单 → 换** |
| `AcademicYearsView.vue` | 编辑 / 新增学年与学期 | **表单 → 换**（**已显式 `:close-on-click-modal="false"`**，可作参照写法） |
| `ConfigCenterView.vue` | 表格预览（保留）/ 编辑主题（换） | 混合 |
| `FormFillView.vue` | 新增一份表格 | **表单 → 换** |
| `UsersView.vue` | 编辑/新增人员 / 分配角色 / Excel 导入 / 数据扩充（换）；有效权限预览（保留） | 混合 |
| `TaskCenterView.vue` | 审核项目档案（换）/ 原件与修改件对比（保留） | 混合 |
| `SystemConfigsView.vue` | 编辑配置 | **表单 → 换** |
| `RolesView.vue` | 编辑角色 | **表单 → 换** |
| `ReviewGrantsView.vue` | 编辑审核配置 | **表单 → 换** |
| `OrganizationView.vue` | 编辑（`dialogTitle`）/ 岗位 | **表单 → 换** |
| `LogsView.vue` | 操作日志详情 | 纯展示 → 保留 |

**本阶段新建**：`CollegeProjectPanel.vue` 的「项目下发」弹窗（§3）—— **直接用 `AppFormDialog`**。

### 2.4 防复发：守卫测试（**保留，别砍**）

新增 `frontend/src/components/__tests__/dialogGuard.spec.ts`（用 `fs` 扫源码），规则：

> `src/**/*.vue` 里凡出现 `<el-dialog`，且**同一标签块内含**
> `el-input | el-select | el-textarea | el-upload | el-form | el-checkbox | el-radio`，
> **必须**满足二者之一：① 用 `AppFormDialog`；② 显式写了 `:close-on-click-modal="false"`。
> 否则测试**失败并打印文件名**。

→ 以后有人新增表单弹窗漏了，**CI 直接红**（这正是「一步到位」的关键，不能省）。

**不做（本阶段）**：不做「有未保存内容 → 二次确认」（`before-close` 交互改造，二期再说）。

## 3. 学院「项目档案」界面整改

**现状**（符号名定位：`frontend/src/components/CollegeProjectPanel.vue`）
- 渲染入口：`views/TaskCenterView.vue` 里 `<CollegeProjectPanel v-if="isCollege" />`
- 组件头注释：「学院『项目档案』工作台（Phase 55）：项目下发 + 项目进度」
- 子页签：`tab` 的 `el-radio-group`（`project dispatch` / `project progress`）← **要删**
- 「项目下发」表单区块 ← **搬进弹窗**
- 文案「发布后自动跳到『项目进度』」← **改文案**
- 头注释 ← **同步更新**
- 「项目进度」表格（本院一览：负责人 / 成员·已备齐·已归档 / 状态 / 截止 / 撤销·删除记录）← **保持**

**改法**
1. 删子页签（`el-radio-group`）与 `tab` / `activeView` 相关状态
2. 常规渲染 = **项目进度卡片**
3. 进度卡片头部右上角（与"项目名关键字 / 刷新"同一行）加按钮 **`+ 项目下发`**
4. 点击 → **`AppFormDialog`**，把「项目下发」表单**整块搬进去**
5. 发布成功 → **关闭弹窗 + 重新拉进度列表**（`loadProgress()`），提示改为「发布成功，已刷新进度」
6. 弹窗关闭时若表单有内容 → 本阶段**只做"不误关"**（靠 `AppFormDialog` 的固定属性），不做二次确认
7. 头注释同步更新（去掉"项目下发 + 项目进度"子页签描述）

**验收**
- 学院端「项目管理 → 项目档案」= **直接是项目进度表格**（无「项目下发 / 项目进度」子页签）
- 右上角有「**+ 项目下发**」→ 点开弹窗填表 → 发布 → 弹窗关闭、进度列表刷新出现新项目
- 弹窗里**点空白、按 ESC 都不会关闭**（数据不丢）；只有「取消 / 关闭 / 发布成功」才关

## 4. 测试清单（前端）

- **守卫测试** `__tests__/dialogGuard.spec.ts`：含输入控件的 `<el-dialog` 必须 `AppFormDialog` 或显式关属性（§2.4）
- 弹窗属性断言（逐个组件，VTU）：表单类弹窗 `closeOnClickModal === false`
- `CollegeProjectPanel.spec.ts`：
  - 不再渲染子页签（无「项目下发」radio）
  - 默认渲染 = 项目进度表格
  - 点「+ 项目下发」→ 弹窗打开；发布成功 → 弹窗关闭 + 调用了刷新
- 回归：`ArchiveEntryContent` / `ArchiveDetailDrawer` / `MaintenanceConfigPanel` / `MyMaintenancePanel` 既有用例保持绿

## 5. 门禁

```bash
# 前端（cwd=frontend；直调 node 二进制 —— `npm run …` 被沙箱拦）
node node_modules/vue-tsc/bin/vue-tsc.js --noEmit
node node_modules/eslint/bin/eslint.js .
node node_modules/vitest/vitest.mjs run
node node_modules/vite/bin/vite.js build
```
> 本轮**无后端改动**，后端门禁可只跑 ruff 确认没误改。

## 6. 风险 / 待确认

| 项 | 说明 |
|---|---|
| ~~待确认~~ | **已拍板**：**抽 `AppFormDialog`**（不再"只加属性"），表单类一律换；守卫测试保留 |
| 风险 1 | 关掉 ESC 关闭后，键盘用户只能点按钮关闭 → 保持「取消 / ×」按钮可见即可 |
| 风险 2 | `CollegeProjectPanel` 去掉子页签后，**实时刷新入口**（`reload()`）仍要挂在进度列表上，别把事件订阅一起删掉 |
| 风险 3 | 下发表单搬进弹窗后，**校验 / 提交逻辑不要重写** —— 复用现有 `submitDispatch()`，只是换个容器 |
| 风险 4 | 迁移 21 文件 / 42 处，**`<el-dialog>` 与 `</el-dialog>` 必须成对替换**；漏一个闭合标签 `vue-tsc` 会报，但**纯展示弹窗被误换**不会报 → 逐处按 title/内容核对（§2.3 已给分类） |

## 7. 实施记录（2026-10-07）

### 7.1 落地清单

- **新增 `components/AppFormDialog.vue`** —— 固定不点遮罩关 / 不 ESC 关，props / slots / `$attrs` 全透传。
- **迁移 31 处表单类弹窗**（17 文件；`<el-dialog>` ↔ `</el-dialog>` 成对替换 + 自动补 `import AppFormDialog`）：
  `ArchiveDetailDrawer`(4)、`ArchiveEntryContent`(2)、`MaintenanceConfigPanel`(3)、`MyMaintenancePanel`(4)、
  `ProjectArchiveBoard`(2)、`ProjectConfigPanel`(1)、`TeacherArchiveTabs`(1)、`AcademicYearsView`(1)、`ArchivesView`(1)、
  `ConfigCenterView`(1)、`FormFillView`(1)、`OrganizationView`(2)、`ReviewGrantsView`(1)、`RolesView`(1)、
  `SystemConfigsView`(1)、`TaskCenterView`(1)、`UsersView`(4)。
- **保留 11 处纯展示 `el-dialog`**（不动；含清单见 §2.3）。
- **`CollegeProjectPanel.vue`**：删子页签（`el-radio-group` / `tab` / `.board-switch`）→ 常规直接渲染**项目进度**卡片；
  头部右上角加「**+ 项目下发**」按钮 → 打开 `AppFormDialog`（下发表单整块搬入，`submitDispatch()` 逻辑不变）；
  发布成功 → 关弹窗 + `loadProgress()`，文案「发布成功，已刷新进度」；`reload()` 实时入口保留。
- **新增守卫测试** `components/__tests__/dialogGuard.spec.ts`（2 例，含探针自检）。
- **新增规格** `components/AppFormDialog.spec.ts`（4 例）、`components/CollegeProjectPanel.spec.ts`（4 例）。

### 7.2 设计决定 / 偏差（相对方案）

1. **`ArchiveAttachmentsTab` 不迁**（见 §2.3 修正 2）：其唯一弹窗是**预览**，非表单；上传在行内。
2. **`ArchiveOutcomeTab` 保留 `el-dialog` + 显式关遮罩**（见 §2.3 修正 3）：含版本 `el-select` 但属纯展示。
3. **`ProjectConfigPanel` 的弹窗补 `width="50%"`**：它原本没写 `width`（`el-dialog` 默认 `50%`），
   而 `AppFormDialog` 默认 `560px` —— 显式补 `50%` 保持原宽度不变。
4. **`AcademicYearsView` 迁后去掉显式 `:close-on-click-modal="false"`**：已成 `AppFormDialog` 默认值，冗余即删。
5. **`CollegeProjectPanel` 的「+ 项目下发」按钮 `:disabled="!canDispatch"`**：保留原权限门槛，不新增可见性变化。
6. **守卫测试的定位方式**：`import.meta.url` 在 vitest 转译下不是 `file:` URL（`fileURLToPath` 会报
   `The URL must be of scheme file`）→ 改为**从 `process.cwd()` 向上找 `src/`**，稳健且不依赖 URL 形式。

### 7.3 门禁（实测）

- **前端**：`vue-tsc` 0 ｜ `eslint` 0 ｜ `vitest` **54 文件 / 376 例** 全过 ｜ `vite build` ✓（4503 modules）。
- **后端**：无改动；`ruff` 通过（确认未误改）。

### 7.4 未做 / 后续

- 「有未保存内容 → 二次确认」（`before-close`）**本阶段不做**（二期）。
- 守卫规则的输入控件清单（`el-input | el-select | el-textarea | el-upload | el-form | el-checkbox | el-radio`）
  **不含自定义封装**（如 `UserSelect`），故守卫对「只有自定义控件的表单弹窗」不强制 —— 已用文档口径兜底
  （`ProjectConfigPanel`「添加教师到本项目」的手动迁移即属此类）。
