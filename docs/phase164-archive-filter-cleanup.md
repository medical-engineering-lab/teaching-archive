# Phase 164：高级筛选精简 + 已删除权限 + 「已作废」改「已撤销」

> 2026-10-19 用户裁决。纯前端（后端一行没动 —— 教研 `include_deleted=true` 仍然 403）。

## 1. 角色矩阵（最终）

| 角色 | 高级筛选保留 |
|---|---|
| 超管 | 学院、教研室、负责人、状态、档案类型、来源、含已删除（**7**） |
| 学院 | 教研室、负责人、状态、档案类型、来源、含已删除（**6**） |
| 教研室 | 负责人、状态、档案类型、来源（**4**） |
| 教师 | 不显示高级筛选（走 `TeacherArchiveTabs`，本来就没有筛选栏） |

## 2. 下线了什么，为什么

| 下线项 | 为什么 |
|---|---|
| 上传人 | 判据是「谁传的」，与「档案归谁、什么状态」无关；换组织就失效（Phase 145 已经为它改过一次收窄规则） |
| 文件类型 | 档案内部细节，一个档案可以有多种类型的文件 —— 筛它筛的是「含某类文件」还是「全是这类」，语义本就不清 |
| 转换 | 产物阶段，不是业务维度；转换失败的档案该由「转换失败」的运维视图处理，不是档案检索 |
| 创建起 / 创建止 | 几乎没人按创建时间找档案（找档案是按学年 / 栏目 / 人）；而且导出接口不支持，天然会造成「列表筛了导出没筛」 |
| 排序 / 升降序 | 列表已经按业务口径排（`natCompare` + 主题号）；给用户一个自由排序反而让「第几页」不稳定 |

留着它们的真实成本：筛选栏变成一排没人用的下拉，而且 `listQuery.load` 与 `onExport`
的入参越差越远（见 §5）。

## 3. 判据只写一处

```ts
const canFilterCollege = computed(() => authStore.profile.isSuper)
const canFilterDepartment = computed(
  () => authStore.profile.isSuper || authStore.dataScope === 'COLLEGE',
)
const canSeeDeleted = computed(
  () =>
    authStore.profile.isSuper ||
    authStore.dataScope === 'ALL' ||
    authStore.dataScope === 'COLLEGE',
)

const advancedFields = computed(() => [
  { key: 'college', label: '学院', visible: canFilterCollege.value },
  { key: 'department', label: '教研室', visible: canFilterDepartment.value },
  { key: 'responsible', label: '负责人', visible: true },
  { key: 'status', label: '状态', visible: true },
  { key: 'archive_type', label: '档案类型', visible: true },
  { key: 'source', label: '来源', visible: true },
  { key: 'include_deleted', label: '含已删除', visible: canSeeDeleted.value },
])

function showField(key: string): boolean {
  return advancedFields.value.some((f) => f.key === key && f.visible)
}
```

模板里**不散写角色判断**，只调 `showField('xxx')` —— 否则「学院能不能看教研室」
这种规则会在模板里出现第二次，然后两次不一致。

## 4. 已删除：前端兜底 ≠ 后端放开

后端 `_deleted_visibility_allowed` 只放 `ALL / COLLEGE / 超管`；教研室直连
`include_deleted=true` 仍然 403。前端做三道闸，只是**不主动传**，不改变后端判据：

1. 状态下拉的「已删除」项 → `v-if="canSeeDeleted"`；
2. 「含已删除」开关 → `v-if="showField('include_deleted')"`；
3. 查询兜底：

```ts
include_deleted: canSeeDeleted.value
  ? advanced.include_deleted || advanced.status === 'deleted'
    ? true
    : undefined
  : undefined,
status:
  advanced.status === 'deleted' && !canSeeDeleted.value
    ? undefined
    : advanced.status || undefined,
```

`watch(() => advanced.status)` 里连带打开开关那一步也加了同一道闸
（`if (value === 'deleted' && canSeeDeleted.value)`）—— 否则角色切换后残留的
`status='deleted'` 会把人带进一个必然 403 的查询。

`resetFilters()` 仍把 `include_deleted` 复位成 `false`。

## 5. 列表与导出一致

**旧问题**：两处各拼一份。列表有 `archive_type`，导出没传；导出又多塞了接口不认的
`created_from / created_to / sort`。结果「同一个筛选栏，导出的却是另一份数据」，
而且用户看不出来。

**改法**：抽 `currentQuery()`，列表与导出都调它。

```ts
function currentQuery(): ArchiveQuery { ... }

// 列表
load: () => searchArchives({ ...currentQuery(), page: page.value, page_size: pageSize.value })

// 导出
const blob = await exportArchives(currentQuery())
```

两边只差 `page / page_size`（导出本来就全量）。

## 6. 文案：「已作废」→「已撤销」

| 位置 | 改法 |
|---|---|
| `utils/archiveStatus.ts` | `void: '已作废'` → `void: '已撤销'`（**value 不动**） |
| 档案中心状态下拉 | `label="已撤销" value="void"` |
| 维护档案页面 | 不再出现「作废」入口（Phase 163 已删） |

**为什么不删 `void` 这个状态值**：项目档案的撤销仍在用它。
删值等于凭空造第六个状态，存量数据与后端枚举都对不上。

**别和材料级「已作废」混起来**：`maintenance_item.status = cancelled` 在
`ArchiveEntryContent` 里仍显示「已作废」（那是材料被撤销取消，不是档案状态）。
两者同名不同物，本阶段只动档案状态那一侧。

存量 `void` 档案清理完之后，再评估要不要把这个筛选项彻底移除（Phase 163 §7 的脚本）。

## 7. 测试

`frontend/src/phase164ArchiveFilterCleanup.spec.ts`（19 例）—— 角色矩阵**不是匹配字符串**，
而是把 `advancedFields` 的 `visible` 表达式与三个 `computed` 从源码里取出来求值：

```ts
const expr = computedExpr('canSeeDeleted')   // 括号配对提取，不靠行号
evalExpr(expr, { profile: { isSuper: false }, dataScope: 'DEPARTMENT' })  // → false
```

改判据而没改矩阵，测试直接红；把矩阵改宽了而没改判据，也红。

覆盖：

- 7 项 key 顺序 + 六个下线项一个都不许出现；
- 超管 7 / 学院 6 / 教研室 4 / SELF 4（连「含已删除」都看不到）；
- `canSeeDeleted` 五种角色组合逐条求值；
- `include_deleted` / `status='deleted'` 的两处兜底；
- 列表与导出都走 `currentQuery()`，且导出里不再出现逐字段拼装；
- `archiveStatus` 里 `void` 是「已撤销」且状态值仍在；
- 页面代码里（剥注释后）不再出现「已作废」；
- 教师端 `showAdvanced` 依赖 `!isTeacher`。

既有 spec 改口径（不删断言）：
`phase144UserFilterScope.spec.ts` 的三条「上传人」断言 → 改成「上传人已下线 +
六项一个都不许留」；`phase98MaterialIntegrity.spec.ts` 的终态护栏 → 收窄到项目档案分支。

## 8. 门禁（实值）

| 门禁 | 结果 |
|---|---|
| `vitest run` | **1133 passed（102 files）** |
| `vue-tsc --noEmit` | exit 0 |
| `eslint src` | 0 error / 3 warning（`ArchiveOverviewTab.vue`，既有） |
| `vite build` | exit 0（8.92s） |
| 后端 | 本阶段未改动，沿用 Phase 163 的实值（2444 passed / 9 条 ConnectionRefused 基线） |

## 9. 已知边界

1. `dataScope` 判据用的是前端 store 里的值（登录时由 `/auth/me` 下发）。若后端
   改了角色-范围映射而前端没重新登录，会出现「前端给了入口、后端 403」的窗口 ——
   此时用户看到的是后端文案，不是白屏。
2. 下线五项后，后端 `ArchiveQuery` 仍支持这些参数（`uploader_id` / `file_type` /
   `conversion_status` / `created_from` / `created_to` / `sort_*`）—— 只是前端不再传。
   **不动后端**：别的调用方（脚本、报表）可能还在用。
3. 排序交给列表默认口径（业务排序），用户不能自己改；若后续需要「按创建时间倒序」，
   应在后端定一个稳定的默认值，而不是把排序控件放回来。
4. 教师端的「已删除」本来就是不可见（教师只看自己的档案，删除态不进列表），
   所以本阶段对教师只体现为「连高级筛选都没有」。
