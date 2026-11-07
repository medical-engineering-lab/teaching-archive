# Phase 42：表格库新编号（S1-1）+ 统一「先主题后表格」选表

> 需求来源：`C:\Users\27560\Desktop\整改.docx`。
> 复用 Phase 37 既有 `archive_form.theme_code / theme_seq / display_no`，**不新建迁移、不新建第二套编号逻辑**。

## 一、表格库显示新编号（已完成部分）

| 层 | 改动 |
|---|---|
| `backend/app/schemas/forms.py` | `FormRead` 新增 `theme_code` / `theme_seq` / **`display_no`**（`form_no` 保留为内部兼容字段，不删不改） |
| `frontend/src/api/forms.ts` | `FormDef` 同步三个字段（前端**不再自己拼编号**） |
| `frontend/src/views/ConfigCenterView.vue` | 表格库「表号」列由 `form_no` 改为 **`display_no`**（页面主显示 `S1-1`）；列表加载后按 **主题编号 → 主题内序号自然排序**（`S1 < S2 < S10`，不再出现 1、10、2 的字符串序） |

- `display_no` 是 `ArchiveForm` 的 property（`{theme_code}-{theme_seq}`），
  无主题归属的旧表回退 `form_no`，**不伪造 S 编号**；
- 旧 `form_no` 数据**未改、未回溯**，旧档案关联照旧。

## 二、统一选表组件（新增，供各处复用）

新增 `frontend/src/components/FormTopicPicker.vue`：

```text
[ 主题下拉：S1 基本建设 / S2 师资队伍 / S3 课程与教学运行 / 未归类 ]
[ 表格下拉：S1-1 表名  —— 未选主题时禁用（placeholder「请先选择主题」）]
```

- 主题从表列表 `theme_code` 去重得到；**无主题的旧表归「未归类」并显示旧 `form_no`**；
- **未选主题时表格下拉不可用**（不允许先展示全量表再让用户自己找）；
- 表格显示格式统一 `S1-1 表名`（编号取后端 `display_no`）；
- 换主题会清掉不属于新主题的已选表格；外部带值回显时自动定位主题；
- 组件是**唯一实现**，各页面不再各写一套过滤逻辑。

## 三、追加完成（同轮补齐）

- **表格库按主题分组**：`ConfigCenterView` 用 `formGroups` 分组渲染 —— 每组一个表格 + 标题
  `S1 基本建设（N 张）`，无主题归属的旧表进「未归类」，无匹配时显示空态；
- **搜索支持编号**：改为**本地过滤**（`filteredForms`），关键词同时匹配
  `display_no`（`S1-1`）、`theme_code`（`S1`）、旧 `form_no`、表名；数据一次拉全量，
  不再依赖后端 keyword（后端只按表号/表名匹配，盖不到新编号）。

## 四、接入档案中心（已完成）

`frontend/src/views/ArchivesView.vue`（手动上传弹窗的「在线填表建档」选表）：

- 「在线表格」搜索框 → **「先选主题」下拉**（从表列表 `theme_code` 去重，含「未归类」）；
- 「选择表格」下拉：**未选主题时 `disabled`**，placeholder 提示「请先选择主题」；
- 选项 label 与展示统一为 **`S1-1 表名`**（取后端 `display_no`，右侧小字标主题/未归类）；
- 换主题时，若已选表格不属于新主题则自动清空；
- 空态分两种文案：「请先选择主题，再选择表格」/「该主题下暂无可选表格」。

> 说明：档案中心用的是**同规则的内联实现**（该弹窗的表单结构已成型，直接用组件会牵动
> 整个 form-item 区块）；`FormTopicPicker.vue` 作为**标准组件**留给后续新页面
> （维护档案配置等）复用，两者规则一致（主题去重口径、未选主题禁用、`display_no` 展示）。

## 五、教研室项目配置接入「先主题后表格」（2026-10-04 完成）

`frontend/src/components/ProjectConfigPanel.vue`：

- 新增**主题下拉** `selectedTheme`（`S1 基本建设` / `S2 …`，「未归类」排最后，标签取 `form.topics[0].name`）；
- `themeForms` = 当前主题下的表格；**未选主题时为空**（不再"先给全量再自己找"）；
- 表格 chips 只在选定主题后渲染，编号显示 **`display_no`（`S1-1`）**，旧 `form_no` 仅兼容回退；
- 搜索框在未选主题时**禁用**；关键词同时匹配 `display_no` / `form_no` / 表名；
- 换主题 `onThemeChange()` 丢掉不属于新主题的已勾选表格（**同主题内改选不受影响**；跨主题配置只需按主题分多次保存——`configureProject` 后端幂等，不重复生成）；
- 头部显示「可用表格（N 张）」随主题变化，并提示「已选 N 张」。

> 口径与 `MaintenanceConfigPanel.vue` / `ArchivesView.vue` 的在线建档一致：**先选主题 → 表格按主题过滤 → 编号统一 `display_no`**。

## 六、仍未做

| 事项 | 说明 |
|---|---|
| 项目配置闭环（学院只下发 / 教研室配人配表） | Phase 36/38-1 遗留主体：`archive_mode` 三态、逐表逐人分配、成员维度附件 |

## 四、测试与门禁

- 本轮无新增单测（组件为纯 UI 组合，等接入页面后补交互断言）；
- 后端：ruff `All checks passed`；pytest **9 failed / 452 passed / 10 skipped**
  （9 条仍为本机无 PostgreSQL 的环境类 `ConnectionRefusedError`）；
- 前端：vue-tsc **0** / eslint **0** / vitest **18 files · 98 tests 全绿** / build **14.77s**。
