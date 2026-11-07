# Phase 175：学院 / 教研室「配置我的维护档案」单教师三栏配置器

> 2026-10-21 用户裁决：学院管理员与教研室管理员**共用同一个界面、同一个组件**，
> 配置对象固定为当前登录人 —— 只能给自己配置，界面上一律没有「选教师」。
> 组织范围仍由后端按登录人校验，**前端不按角色另造一套范围规则**。

## 1. 要解决的问题

「我维护的档案」里那个旧弹窗是 Phase 53 的产物：

```text
新增我的维护档案
  主题（必选）→ 表格（可多选，可留空 = 仅附件）
  学期 / 截止 / 说明
```

三处不合口径：

1. **选表方式和配置页完全两套** —— 配置页 Phase 171 起是「主题导航 + 表状态 + 已选清单」
   三栏，还带状态四态、搜索、全选；自维护这边仍是「先选主题再选表」的两级下拉，
   老师看不出哪张表现在能不能配；
2. **「不选表格 = 仅附件」** —— 维护档案要求在线填表，仅附件路径在自维护入口没有意义；
3. **学年来自自然年** —— 与配置页 Phase 172 收口后的「只配当前学年」不一致。

## 2. 最终界面

```text
配置我的维护档案
配置对象：张管理（当前登录人，只能给自己配置）   当前学年：2026-2027
学期：全学年 / 第一学期 / 第二学期        截止日期：____（留空则按学期结束日）
说明：____

┌ 主题 ─────────┬ 当前主题的表格 ─────────────┬ 已选清单 ──────┐
│ S1 基本建设   │ ☑ S1-1 发展史    可配置      │ S1-1 发展史     │
│ 可选 2/3      │ ☐ S1-2 历届负责人 维护中     │ S3-1 课程开设   │
│ S3 课程教学   │ ☐ S1-3 教学管理人 不可配置   │                │
└───────────────┴──────────────────────────────┴────────────────┘
[取消]                              至少选择一张表  [预览并提交（2）]
```

预览弹窗：配置对象 / 学年学期 / 截止日期 / 共选择 N 张 + 按主题分组的表清单。
结果弹窗：已新增 / 已存在跳过 / 旧档案挡住 / 失败 四格，挡路的逐条给「表名 + 原因
（档案号 / 当前状态 / 截止）」。

## 3. 下线清单（旧交互）

| 旧东西 | 处理 |
| --- | --- |
| 主题下拉（`selectedTheme`） | 删除，改左栏主题导航 |
| 表格下拉（`themeForms` / `optionLabel`） | 删除，改中栏带状态的行 |
| 「不选表格 = 仅附件」提示 + 逻辑 | 删除（后端兼容路径不动） |
| `form_ids: []` 的提交路径 | 前端不再产生：至少一张表才能提交 |
| 旧弹窗「保存」按钮 | 换成「预览并提交（N）」→ 预览 → 确认提交 |
| 自然年推的 `createForm.year` | 删除，改用 `listAcademicYears()` 的当前学年 |

## 4. 组件拆分

### 4.1 `MaintenanceFormPicker.vue`（新）

从 `MaintenanceConfigPanel.vue` 抽出的三栏选表器，两个父组件共用：

- 输入：`teacherId`（配置对象）/ `year` / `term` / `targetDepartmentId` / `v-model`（form_id 列表）；
- 输出：`update:modelValue` + `change { ids, forms }`（**同一次调用里发**，父级拿到的
  张数与清单永远同源）；
- 自己拉状态快照：`GET /maintenance/assignments/config-options`，四元组
  （教师 × 学年 × 学期 × 教研室）任一变化就重取，在途请求只认最后一次；
- 规则：默认落在第一个还有可选表的主题；切主题 / 搜索不清空已选；全选只勾
  `can_select` 的行；快照变化后已选里不可选 / 不存在的表自动移出。

**边界**：只管「选哪些表」，不碰学年 / 学期 / 截止 / 说明 / 提交 —— 两个父组件的
配置对象和提交接口都不一样。

### 4.2 `useCurrentAcademicYear.ts`（新）

`listAcademicYears()` → `is_current && status === 1`，取不到时回退自然年（`8 月起算`
不在前端重算，直接用后端 `start_year`）。单飞：在途请求复用，失败也只拉一次。
`text` 只读展示 `2026-2027`，`startYear` 用于快照与提交。

### 4.3 `MaintenanceConfigPanel.vue`（改）

改为复用选择器：删掉本地的状态快照 / 主题 / 搜索 / 全选 / 已选逻辑与样式，
只留「预览分组」（用已选表自带的 `theme_name` 拼标题）。**管理端行为不变**。

## 5. 数据来源与状态

```ts
fetchMaintenanceConfigOptions({
  teacher_id: authStore.profile.id,   // 自己
  year: startYear,                    // 当前学年
  term: createForm.term,
  target_department_id: null,         // 自维护不筛教研室
})
```

界面只有四种状态（Phase 172 口径）：**可配置 / 维护中 / 待归档 / 不可配置**。
置灰行显示后端给的 `blocked_reason`；不显示字段 key、JSON、内部十六进制状态。

自己已有的维护记录会自然显示为「维护中 / 待归档」，避免重复配置。

## 6. 提交

```ts
createSelfAssignments({
  year: startYear,                    // 当前学年 start_year
  term: createForm.term,
  form_ids: selectedForms.map(f => f.form_id),   // 恒非空
  deadline: createForm.deadline || null,
  required: true,
  remark: createForm.remark || null,
})
```

一次请求（不是逐表循环）：后端一次判重、一次落库。结果映射：

| 后端字段 | 界面 |
| --- | --- |
| `created` | 已新增 |
| `skipped` | 已存在跳过（附一句「如需重建请先撤销旧档案」） |
| `blocked` / `blocked_details` | 旧档案挡住：逐条「表名 + 原因（档案号/状态/截止）」；只有计数没明细时回落计数文案 |
| 请求抛错 | 提交失败：逐条列出全部所选表 + 错误信息（一条都没建成，不伪装成功） |
| `repaired` | 「其中 N 张补齐了缺失材料」 |

成功后关弹窗、清勾选、`loadRows()`（内部 `emitDotState()` 重算红点）。

## 7. 学年 / 学期 / 截止

- 学年：只读 `当前学年：2026-2027`，**没有**历史学年下拉；
- 学期：全学年 / 第一学期 / 第二学期（`term` 0/1/2）；
- 截止：留空 = 后端按所选学年 / 学期结束日补默认，日期框下方一行说清三档。

## 8. 涉及文件

| 文件 | 改动 |
| --- | --- |
| `frontend/src/components/MaintenanceFormPicker.vue` | 新增（三栏选表器） |
| `frontend/src/components/MaintenanceFormPicker.spec.ts` | 新增（8 例） |
| `frontend/src/composables/useCurrentAcademicYear.ts` | 新增 |
| `frontend/src/components/MaintenanceConfigPanel.vue` | 改：复用选择器，删本地实现 |
| `frontend/src/components/MyMaintenancePanel.vue` | 改：三栏配置器 + 预览 + 结果 |
| `frontend/src/components/MyMaintenancePanel.spec.ts` | 改：旧「仅附件 / 必填开关」用例下线 |
| `frontend/src/phase175SelfMaintenanceConfig.spec.ts` | 新增（14 例，两个角色各 7 例） |
| `frontend/src/phase172ConfigStatusSemantics.spec.ts` | 改：语义落点从一份文件变三份 |
| `frontend/src/phase165BlockedNotice.spec.ts` | 改：blocked 文案守卫跟着新结构走 |
| `frontend/src/api/maintenance.ts` | 改：`form_ids` 注释改为「恒非空」 |

后端：零改动（`fetchMaintenanceConfigOptions` / `createSelfAssignments` 原样复用，无迁移）。

## 9. 测试与门禁

前端：

```text
vue-tsc --noEmit          ✅ 0 error
eslint src                ✅ 0 error / 3 warning（ArchiveOverviewTab.vue 预存）
vitest run                ✅ 113 文件 / 1298 例（新增 22 例，改 3 处旧断言）
vite build                ✅
```

关键用例（两个角色各跑一遍）：

1. 弹窗标题、配置对象 = 当前登录人、无教师选择、无「仅附件」；
2. 当前学年只读、历史学年不出现；
3. 不选表：按钮禁用 + 直接调用不发请求；
4. 预览张数与分组清单一致；
5. 提交 payload：`form_ids` 非空、`year = start_year`、无 `user_ids`；
6. `blocked` 逐条给表名与原因（含档案号 / 状态）；
7. 请求失败如实报失败。

选择器自身（`MaintenanceFormPicker.spec.ts`）：默认主题、切主题保留已选、搜索跨主题、
全选只选可选行、置灰行不可勾、四态文案、快照变化清掉失效已选、无配置对象不拉快照。

后端：本轮零改动，不跑全量 pytest（上一轮 Phase 174 的 2675 passed / 9 环境失败仍然有效）。

## 10. 手工验收

1. 学院管理员登录 → 项目中心 →「我维护的档案」→「配置我的维护档案」：
   配置对象是自己、学年只读、三栏可选表；
2. 切到教研室管理员登录 → 同一路径、同一个弹窗，只是可配置的表由后端按范围下发；
3. 勾两张不同主题的表 → 预览显示「共选择 2 张」且分组正确 → 确认提交 → 列表刷新；
4. 再打开弹窗：刚配过的表显示「维护中」且不可勾；
5. 整个弹窗里搜不到「仅附件」「配置教师」「历史学年」字样。

## 11. 不做

- 不改后端 `createSelfAssignments` 的判重规则；
- 不新增数据库表、不做迁移；
- 不清库、不动历史档案；
- 不把「我维护的档案」和「维护档案配置」合并成一个页签；
- 不修改宋体字体与 PDF 生成逻辑（`.tams-simsun` 作用域原样保留）。

## 12. 部署

纯前端改动，后端无需重建。发布前端静态资源即可；无迁移、无缓存前缀变化。
**本轮未部署。**
